"""F82 (table-structure-reading-v10): a stated total is no payment, and a party named above plain labels owns them.

Every table is synthetic. Counting a total as a payment counts the whole
table's money twice; an account under 对方信息 is never the own account.
"""
import csv
from decimal import Decimal
import io

from openpyxl import Workbook
import pytest

from app import table_import, table_structure_reading

HEAD = ["交易时间", "本方账号", "收支标志", "交易金额", "余额", "摘要", "对方账号", "对方户名", "交易流水号"]


def flows(count=24, balance=True, clock=True):
    rows, left = [], Decimal(1000)
    for number in range(1, count + 1):
        amount, receipt = Decimal(10 + number), number % 3 != 0
        left += amount if receipt else -amount
        rows.append([f"2025-01-{number:02d}" + (f" 10:{number:02d}:00" if clock else ""), "SYN-A1",
                     "收入" if receipt else "支出", str(amount), str(left) if balance else None, "合成往来",
                     f"SYN-B{number}", "合成乙", f"SYN-N{number}"])
    return rows


ROWS = flows()
INCOME = str(sum(Decimal(row[3]) for row in ROWS if row[2] == "收入"))
LAST = ROWS[-1][4]


def total(word, amount="5000.00", balance=None, side="收入", time="2025-01-24 23:59:59", counter=None, number=None):
    return [time, "SYN-A1", side, amount, balance, word, counter, None, number]


def read(rows, merges=(), suffix=".xlsx", version=True):
    if suffix == ".csv":
        text = io.StringIO()
        csv.writer(text).writerows([["" if cell is None else cell for cell in row] for row in rows])
        raw = text.getvalue().encode()
    else:
        book, out = Workbook(), io.BytesIO()
        for row in rows:
            book.active.append(row)
        for span in merges:
            book.active.merge_cells(span)
        book.save(out)
        raw = out.getvalue()
    return table_import.parse(io.BytesIO(raw), _structure_reading=version, _source_name="syn" + suffix, suffix=suffix)


def last(plan):
    return plan["records"][-1]["disposition"], plan["records"][-1]["reason_code"]


@pytest.mark.parametrize("word", ["收入合计", "合计", "本页合计", "本月收入合计", "合计收入", "收入小计", "本年累计", "收入合计:",
                                  "累计", "贷方发生额合计", "合计16笔"])
def test_a_dated_total_that_moves_no_balance_is_never_counted(word):
    equal = read([HEAD, *ROWS, total(word, INCOME)])
    assert (len(equal["rows"]), last(equal)) == (24, ("non_transaction", "total_line"))
    for balance in (None, LAST):
        other = read([HEAD, *ROWS, total(word, balance=balance)])
        assert (len(other["rows"]), last(other)) == (24, ("unresolved", "total_line_pending"))


@pytest.mark.parametrize("word", ["12月货款合计", "合计付款给合成乙", "收入合计多退", "合计科技服务费", "工程款小计三期"])
def test_a_payment_whose_summary_only_mentions_a_total_is_counted(word):
    assert len(read([HEAD, *ROWS, total(word)])["rows"]) == 25


@pytest.mark.parametrize("word", ["收入合计", "合计", "累计"])
def test_a_row_whose_balance_moves_by_its_amount_is_a_payment(word):
    moved = str(Decimal(LAST) + 5000)
    assert len(read([HEAD, *ROWS, total(word, balance=moved)])["rows"]) == 25
    # Even where its amount equals the rows above it.
    assert len(read([HEAD, *ROWS, total(word, INCOME, str(Decimal(LAST) + Decimal(INCOME)))])["rows"]) == 25


def test_a_counterparty_or_a_number_makes_a_payment():
    assert len(read([HEAD, *ROWS, total("合计", counter="SYN-B9")])["rows"]) == 25
    assert len(read([HEAD, *ROWS, total("合计", number="SYN-N99")])["rows"]) == 25


def test_two_totals_close_a_table_together():
    spent = str(sum(Decimal(row[3]) for row in ROWS if row[2] == "支出"))
    plan = read([HEAD, *ROWS, total("收入合计", INCOME), total("支出合计", spent, side="支出")])
    assert [record["reason_code"] for record in plan["records"][-2:]] == ["total_line", "total_line"]
    plan = read([HEAD, *ROWS, total("收入合计"), total("支出合计", "4.00", side="支出")])
    assert len(plan["rows"]) == 24


def test_without_a_balance_a_total_closing_its_table_needs_a_clock_of_its_own():
    head = [name for name in HEAD if name != "余额"]
    drop = lambda row: row[:4] + row[5:]
    rows = [drop(row) for row in flows(balance=False)]
    counted = lambda *more: len(read([head, *rows, *more])["rows"])
    assert counted(drop(total("合计"))) == 24
    assert counted(drop(total("合计", time="2025-01-24"))) == 24
    assert counted(drop(total("合计", time=ROWS[-1][0]))) == 24
    # The earlier ruling: its own time of day makes it a counted, marked payment.
    assert counted(drop(total("合计", time="2025-01-24 16:20:11"))) == 25
    # Not at the end of its table: counted and marked as before.
    assert counted(drop(total("合计", time="2025-01-24")), *[
        [*row[:-1], f"SYN-M{number}"] for number, row in enumerate(rows[:3])]) == 28


def test_an_original_read_by_the_earlier_version_reads_as_it_did():
    assert len(read([HEAD, *ROWS, total("收入合计")], version=9)["rows"]) == 25
    plan = read([[None, "对方信息"], PLAIN, *UNDER], version=9)
    assert plan["rows"][0]["self_account"] == "SYN-B1"


# Party headings ---------------------------------------------------------

PLAIN = ["交易时间", "账号", "户名", "开户行", "收支标志", "交易金额", "余额", "摘要"]
UNDER = [[row[0], row[6], row[7], "合成银行", *row[2:6]] for row in ROWS]
PAIR = ["交易时间", "账号", "户名", "账号", "户名", "收支标志", "交易金额", "余额", "摘要"]
BOTH = [[row[0], row[1], "合成甲", row[6], row[7], *row[2:6]] for row in ROWS]
OVER = [None, "本方信息", None, "对方信息", None, None, None, None, None]


def names(plan):
    return plan["documents"][0]["columns"]


@pytest.mark.parametrize("upper", ["对方信息", "对方", "交易对手信息", "交易对方"])
@pytest.mark.parametrize("merges", [(), ("B1:D1",)])
def test_an_account_under_the_counterparty_is_never_the_own_one(upper, merges):
    plan = read([[None, upper, None, None], PLAIN, *UNDER], merges)
    assert names(plan)[1:4] == ["对方账号", "对方户名", "对方开户行"]
    # Like the flat table, it states no own account.
    flat = read([["交易时间", "对方账号", "对方户名", "对方开户行", *PLAIN[4:]], *UNDER])
    assert [record["reason_code"] for record in plan["records"][1:]] == [
        record["reason_code"] for record in flat["records"]]
    stated = read([["账号：62220000111122223"], [None, upper, None, None], PLAIN, *UNDER],
                  [span.replace("1", "2") for span in merges])
    assert len(stated["rows"]) == 24
    assert {row["self_account"] for row in stated["rows"]} == {"62220000111122223"}


def test_the_counterparty_beside_an_own_column_is_kept():
    head = ["交易时间", "本方账号", "账号", "户名", "收支标志", "交易金额", "余额", "摘要"]
    plan = read([[None, None, "对方信息"], head, *[[row[0], row[1], row[6], row[7], *row[2:6]] for row in ROWS]])
    assert names(plan)[1:4] == ["本方账号", "对方账号", "对方户名"]
    assert {row["self_account"] for row in plan["rows"]} == {"SYN-A1"}


@pytest.mark.parametrize("rows, merges, suffix", [
    ([OVER, PAIR, *BOTH], ("B1:C1", "D1:E1"), ".xlsx"),
    ([OVER, PAIR, *BOTH], (), ".xlsx"),
    ([OVER, PAIR, *BOTH], (), ".csv"),
    ([[None, "本方信息", "本方信息", "对方信息", "对方信息", None, None, None, None], PAIR, *BOTH], (), ".csv"),
    ([["交易时间", "本方", None, "对方", None, "收支标志", "交易金额", "余额", "摘要"],
      [None, "账号", "户名", "账号", "户名", None, None, None, None], *BOTH], ("A1:A2", "B1:C1", "D1:E1"), ".xlsx"),
    ([OVER, PAIR, *BOTH[:12], OVER, PAIR, *BOTH[12:]], (), ".csv")])
def test_two_parties_side_by_side_are_both_read(rows, merges, suffix):
    plan = read(rows, merges, suffix)
    assert len(plan["rows"]) == 24
    assert names(plan)[1:5] == ["本方账号", "本方户名", "对方账号", "对方户名"]
    for row, source in zip(plan["rows"], ROWS):
        ends = (row["payer_account"], row["payee_account"])
        assert ends == ((source[6], "SYN-A1") if source[2] == "收入" else ("SYN-A1", source[6]))


def test_an_account_the_label_may_or_may_not_cover_is_nobodys():
    plan = read([[None, None, "对方信息"], [*PLAIN[:3], *PLAIN[4:]], *[[*row[:3], *row[4:]] for row in UNDER]])
    assert not plan["rows"] and table_structure_reading.PARTY_UNTOLD in names(plan)[1]


@pytest.mark.parametrize("filename", ["parties.csv", "parties.xlsx"])
def test_every_carrier_books_both_parties_and_no_total(client, make_case, filename):
    from test_table_structure_reading import carried, workbook_bytes

    rows = [OVER, PAIR, *BOTH, ["2025-01-24 23:59:59", "SYN-A1", "合成甲", None, None, "收入", INCOME, None, "收入合计"]]
    if filename.endswith(".csv"):
        text = io.StringIO()
        csv.writer(text).writerows([["" if cell is None else cell for cell in row] for row in rows])
        payload = text.getvalue().encode()
    else:
        payload = workbook_bytes([("明细", rows)])
    spent = sum(Decimal(row[3]) for row in ROWS)
    for booked, unresolved, reasons, totals, _flows in carried(client, make_case, filename, payload).values():
        assert (booked, unresolved) == (24, 0)
        assert (reasons["transaction_valid"], reasons["total_line"], reasons["header_upper_row"]) == (24, 1, 1)
        assert {key: Decimal(value) for key, value in totals.items()} == {"CNY": spent}
