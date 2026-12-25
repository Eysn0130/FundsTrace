"""F82 (table-structure-reading-v10): a stated total is no payment, and a party named above plain labels owns them.

Every table is synthetic. Counting a total as a payment counts the whole
table's money twice; an account under 对方信息 is never the own account.
"""
import csv
from decimal import Decimal
import io
import itertools
import json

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


# Review of f83f867f -----------------------------------------------------

def newest_first():
    """One receipt of 10000, then payments only, printed newest first."""
    rows, left = [["2025-01-01 08:00:00", "SYN-A1", "收入", "10000", "10000", "合成往来", "SYN-B0", "合成乙", "SYN-N0"]], 10000
    for number in range(2, 20):
        left -= number
        rows.append([f"2025-01-{number:02d} 10:00:00", "SYN-A1", "支出", str(number), str(left), "合成往来",
                     f"SYN-B{number}", "合成乙", f"SYN-N{number}"])
    return rows[::-1], left


@pytest.mark.parametrize("word", ["合计", "支出合计", "累计"])
def test_a_closing_balance_below_a_table_printed_newest_first_moves_nothing(word):
    rows, left = newest_first()
    spent = str(10000 - left)
    closing = total(word, spent, str(left), side="支出", time="2025-01-19 23:59:59")
    assert (len((plan := read([HEAD, *rows, closing]))["rows"]), last(plan)) == (19, ("non_transaction", "total_line"))
    # Two rows show no order at all: held, never counted.
    short = [rows[-2], rows[-1]]
    moved = total(word, "2", "9998", side="支出", time="2025-01-02 23:59:59")
    assert (len((plan := read([HEAD, short[1], moved]))["rows"]), last(plan)) == (1, ("unresolved", "total_line_pending"))


def test_a_payment_between_two_named_ends_is_no_total():
    head = ["交易时间", "付款方账号", "付款方户名", "收款方账号", "收款方户名", "收支标志", "交易金额", "摘要"]
    rows = [[f"2025-01-{n:02d} 10:00:00", "SYN-A1", "合成甲", f"SYN-B{n}", "合成乙", "支出", "10.00", "合成往来"]
            for n in range(1, 12)]
    for above in (rows, rows[:1]):
        paid = ["2025-01-12 09:30:00", "SYN-A1", "合成甲", "SYN-B9", "合成丙", "支出", f"{10 * len(above)}.00", "付款合计"]
        assert [read([head, *above, paid], version=version)["records"][-1]["reason_code"] for version in (9, True)] == [
            read([head, *above, [*paid[:-1], "合成往来"]])["records"][-1]["reason_code"]] * 2


@pytest.mark.parametrize("time, reason", [("2025-13-45", "invalid_time"), (None, "missing_time")])
@pytest.mark.parametrize("word", ["收款合计", "交易合计"])
def test_a_total_word_on_a_row_without_a_readable_time_that_moves_its_balance_stays_held(time, reason, word):
    plan = read([HEAD, *ROWS, total(word, "500", str(Decimal(LAST) + 500), time=time)])
    assert last(plan) == ("unresolved", reason)


def test_a_blank_balance_is_no_movement_wherever_the_last_one_stands():
    blank = [*ROWS[-1][:4], None, *ROWS[-1][5:]]
    plan = read([HEAD, *ROWS[:-1], blank, total("合计")])
    assert last(plan) == ("unresolved", "total_line_pending")


def test_one_row_of_the_same_amount_makes_no_total():
    head, drop = [name for name in HEAD if name != "余额"], lambda row: row[:4] + row[5:]
    row = drop(ROWS[0])
    plan = read([head, row, drop(total("收款合计", row[3], time="2025-01-02 16:20:11"))])
    assert last(plan) == ("unresolved", "total_line_pending")
    assert "只与一行流水同额" in str(plan["records"][-1]["details"])


BANKS = ["交易时间", "账号", "户名", "开户行", "账号", "户名", "开户行", "收支标志", "交易金额", "余额", "摘要"]
THREES = [[*row[:3], "合成银行", *row[3:5], "合成银行", *row[5:]] for row in BOTH]


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("rows", [
    [[None, None, "本方信息", None, "对方信息", None, None, None, None], PAIR, *BOTH],
    [[None, None, "本方信息", None, None, "对方信息", None, None, None, None, None], BANKS, *THREES],
    [[None, None, None, "本方信息", None, None, "对方信息", None, None, None, None], BANKS, *THREES]])
def test_labels_centred_over_their_columns_settle_no_account(rows, suffix):
    plan = read(rows, suffix=suffix)
    assert not plan["rows"]
    assert not [name for name in names(plan) if name.startswith(("本方账号", "对方账号"))]


@pytest.mark.parametrize("upper", ["对方客户信息", "对方单位", "对方单位信息", "对方当事人", "交易对方（收/付款方）", "收付款方"])
@pytest.mark.parametrize("merges, suffix", [(("B1:D1",), ".xlsx"), ((), ".csv")])
def test_another_wording_of_the_other_party_is_never_the_own_one(upper, merges, suffix):
    plan = read([[None, upper, None, None, None, None, None, None], PLAIN, *UNDER], merges, suffix)
    assert not plan["rows"]


def test_a_title_over_the_whole_table_groups_nothing():
    title = ["对方往来明细", *[None] * 7]
    assert len(read([title, PLAIN, *UNDER], ("A1:H1",))["rows"]) == len(read([PLAIN, *UNDER])["rows"])


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_party_labels_far_down_are_read_alike(suffix):
    notes = [["合成说明", *[None] * 7]] * 33
    plan = read([*notes, [None, "对方信息", *[None] * 6], PLAIN, *UNDER], suffix=suffix)
    assert names(plan)[1:3] == ["对方账号", "对方户名"]


def test_unreadable_merges_settle_no_account(monkeypatch):
    from app import table_tiered_headers

    def refuse(*_):
        raise ValueError("synthetic")
    monkeypatch.setattr(table_tiered_headers, "xlsx_merge_ranges", refuse)
    assert not read([[None, "对方信息", *[None] * 6], PLAIN, *UNDER], ("B1:D1",))["rows"]


@pytest.mark.parametrize("version", [3, 5, 8, 9])
def test_an_earlier_version_words_a_held_total_as_it_did(version):
    failed = [*ROWS[-1][:3], "坏", *ROWS[-1][4:]]
    plan = read([HEAD, *ROWS[:-1], failed, total("合计")], version=version)
    assert table_structure_reading.TOTAL_UNMOVED_TEXT not in str(plan["records"][-1])
    split = read([["交易时间", "本方账号", "发生额", None, "摘要", "对方账号"], [None, None, "收入", "支出", None, None],
                  ["2025-01-01 10:00:00", "SYN-A1", "5", None, "合成往来", "SYN-B1"]], ("C1:D1",), version=version)
    [noted] = [json.loads(record["details"]["table_structure_basis"]) for record in split["records"]
               if record["reason_code"] == "header_upper_row"]
    assert noted["upper_header"]["labels"] == ["发生额·收入", "发生额·支出"]


FLAT = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", *PAIR[5:]]


@pytest.mark.parametrize("first, second, merges", [
    ([OVER, PAIR, *BOTH], [OVER, PAIR, *BOTH], ()), ([OVER, PAIR, *BOTH], [OVER, PAIR, *BOTH], ("B1:C1", "D1:E1")),
    ([FLAT, *BOTH], [OVER, PAIR, *BOTH], ()), ([OVER, PAIR, *BOTH], [FLAT, *BOTH], ()),
    ([OVER, PAIR, *BOTH[:12]], [OVER, PAIR, *BOTH], ()),
    ([OVER, PAIR, *BOTH], [OVER, PAIR, *BOTH[:12], OVER, PAIR, *BOTH[12:]], ())],
    ids=["same", "merged", "flat first", "flat second", "half first", "printed again"])
def test_the_same_postings_under_party_labels_are_booked_once(client, database, make_case, first, second, merges):
    from test_automatic_table_import import preview
    from test_folder_evidence import complete

    def payload(rows):
        book, out = Workbook(), io.BytesIO()
        for row in rows:
            book.active.append(row)
        for span in merges:
            book.active.merge_cells(span)
        book.save(out)
        return out.getvalue()
    case = make_case("合成两层表头重复案")
    for number, rows in enumerate((first, [*second, ["以下空白", *[None] * 8]])):
        view = preview(client, case, payload(rows), filename=f"parties{number}.xlsx")
        complete(client, case, view, ready=bool(view.get("ready_evidence")), timeout=120)
    booked = database.q_raw("select count(*) n, sum(amount) s from flows where case_id=?", [case])[0]
    assert (booked["n"], booked["s"]) == (24, sum(Decimal(row[3]) for row in ROWS))


# Second review of the reading (2026-12-23) ------------------------------------

def reversed_with_payment(amount, *, balance=None, older=8):
    """Newest first: four receipts, then a receipt 收款合计 of its own time, then older rows."""
    left, rows = Decimal(1000), []
    for number in range(older):
        left += 7
        rows.append([f"2025-01-{number + 1:02d} 09:00:00", "SYN-A1", "收入", "7", str(left), "合成往来", f"SYN-B{number}", "合成乙", f"SYN-N{number}"])
    left += Decimal(amount)
    rows.append(total("收款合计", amount, str(left) if balance is None else balance, time="2025-01-10 11:22:33"))
    for number, value in enumerate((40, 30, 20, 10), 11):
        left += value
        rows.append([f"2025-01-{number} 10:00:00", "SYN-A1", "收入", str(value), str(left), "合成往来", f"SYN-B{number}", "合成乙", f"SYN-N{number}"])
    return rows[::-1]


@pytest.mark.parametrize("amount", ["100", "250"])
def test_a_payment_both_neighbours_prove_is_counted_newest_first(amount):
    rows = reversed_with_payment(amount)
    assert len(read([HEAD, *rows])["rows"]) == 13
    assert len(read([HEAD, *rows[::-1]])["rows"]) == 13


def test_newest_first_a_row_one_neighbour_proves_is_held_and_one_none_proves_is_a_total():
    held = read([HEAD, *reversed_with_payment("100", older=0)])
    assert (len(held["rows"]), last(held)) == (4, ("unresolved", "total_line_pending"))
    assert table_structure_reading.TOTAL_ONE_SIDE_TEXT in json.dumps(held["records"][-1]["details"], ensure_ascii=False)
    none = read([HEAD, *reversed_with_payment("100", balance="55555")])
    assert len(none["rows"]) == 12
    assert [r["reason_code"] for r in none["records"] if r["disposition"] == "non_transaction"][-1] == "total_line"


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("lower, upper", [
    (["交易时间", "账号", "户名", "账号", "开户行", "收支标志", "交易金额"], [None, "本方信息", None, "对方信息"]),
    (["交易时间", "账号", "开户行", "户名", "账号", "收支标志", "交易金额"], [None, "本方信息", None, None, "对方信息"])])
def test_a_name_between_two_party_labels_is_nobodys(lower, upper, suffix):
    cells = {"账号": iter(()), "户名": "合成乙", "开户行": "合成银行"}
    rows = []
    for number in range(1, 25):
        accounts = iter(("SYN-A1", f"SYN-B{number}"))
        rows.append([f"2025-01-{number:02d} 10:00:00" if name == "交易时间" else next(accounts) if name == "账号"
                     else "收入" if name == "收支标志" else str(10 + number) if name == "交易金额" else cells[name] for name in lower])
    plan = read([upper + [None] * (len(lower) - len(upper)), lower, *rows], suffix=suffix)
    assert not plan["mapping"].get("self_name")
    assert all(row.get("self_name") != "合成乙" for row in plan["rows"])


def test_a_name_under_an_unknown_wording_of_the_other_party_is_not_the_owners():
    head = ["交易时间", "本方账号", "户名", "开户行", "收支标志", "交易金额"]
    rows = [[f"2025-01-{n:02d} 10:00:00", "SYN-A1", "合成乙", "合成银行", "收入", str(10 + n)] for n in range(1, 25)]
    plan = read([[None, None, "对方单位", None, None, None], head, *rows])
    assert not plan["mapping"].get("self_name")


@pytest.mark.parametrize("merges, suffix", [((), ".csv"), ((), ".xlsx"), (("A1:E1",), ".xlsx")])
@pytest.mark.parametrize("title", ["交易对手明细表", "对手方流水", "合成甲对方往来明细", "含对方信息的流水明细", "对方往来明细（人民币）"])
def test_a_title_speaking_of_the_other_party_holds_no_table(title, merges, suffix):
    head = ["账号", "户名", "交易时间", "对方账号", "对方户名", "收支标志", "交易金额", "余额"]
    left, rows = 1000, []
    for n in range(1, 25):
        left += 10 + n
        rows.append(["SYN-A1", "合成甲", f"2025-01-{n:02d} 10:00:00", f"SYN-B{n}", "合成乙", "收入", str(10 + n), str(left)])
    plan = read([[title] + [None] * 7, head, *rows], merges, suffix)
    assert len(plan["rows"]) == 24 and plan["mapping"]["self_account"] == "账号" and plan["mapping"]["counter_account"] == "对方账号"


@pytest.mark.parametrize("merges, place", [(("A1:B1",), 0), ((), 1), (("B1:C1",), 1)])
def test_a_title_like_label_over_party_columns_alone_stays_their_group(merges, place):
    """对方明细 over 账号 and 户名 only: whose they are is not told, so nothing is booked for them."""
    head = ["账号", "户名", "交易时间", "收支标志", "交易金额"] if place == 0 else ["交易时间", "账号", "户名", "收支标志", "交易金额"]
    cells = {"账号": "SYN-B1", "户名": "合成乙", "收支标志": "收入", "交易金额": "10"}
    rows = [[cells.get(name, f"2025-01-{n:02d} 10:00:00") for name in head] for n in range(1, 25)]
    upper = [None] * 5
    upper[place] = "对方明细"
    assert not read([upper, head, *rows], merges)["rows"]


# Third review (2026-12-23) -----------------------------------------------------

@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("title, place, head", [
    *((title, 0, ["账号", "户名", "交易时间", "收支标志", "交易金额"]) for title in ("对方明细", "交易对手明细表", "对方情况", "对方信息表")),
    ("对方账户明细", 1, ["交易时间", "账号", "开户行", "对方户名", "收支标志", "交易金额"]),
    ("对方账户明细", 0, ["账号", "交易时间", "对方户名", "收支标志", "交易金额"])])
def test_a_title_over_an_account_nobody_claims_books_nothing(title, place, head, suffix):
    cells = {"账号": "SYN-B1", "户名": "合成乙", "对方户名": "合成乙", "开户行": "合成银行", "收支标志": "收入", "交易金额": "10"}
    rows = [[cells.get(name, f"2025-01-{n:02d} 10:00:00") for name in head] for n in range(1, 25)]
    upper = [None] * len(head)
    upper[place] = title
    assert not read([upper, head, *rows], suffix=suffix)["rows"]
    if suffix == ".xlsx" and place == 0:
        assert not read([upper, head, *rows], ("A1:C1",))["rows"]


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_a_name_left_of_a_centred_party_label_is_not_the_owners(suffix):
    head = ["交易时间", "本方账号", "户名", "账号", "开户行", "收支标志", "交易金额"]
    rows = [[f"2025-01-{n:02d} 10:00:00", "SYN-A1", "合成乙", f"SYN-B{n}", "合成银行", "收入", str(10 + n)] for n in range(1, 25)]
    plan = read([[None, None, None, "对方信息", None, None, None], head, *rows], suffix=suffix)
    assert not plan["mapping"].get("self_name") and all(row.get("self_name") != "合成乙" for row in plan["rows"])


@pytest.mark.parametrize("amount", ["100", "250"])
def test_a_payment_both_neighbours_prove_survives_two_rows_printed_the_other_way_round(amount):
    rows = reversed_with_payment(amount)
    rows[1], rows[2] = rows[2], rows[1]
    plan = read([HEAD, *rows])  # one step of either order is no majority: it waits, never left out in silence
    assert [r["reason_code"] for r in plan["records"] if r["disposition"] != "accepted"] == ["total_line_pending"]
    left, newer = Decimal(rows[0][4]), []
    for number in range(15, 21):
        left += number
        newer.append([f"2025-01-{number} 10:00:00", "SYN-A1", "收入", str(number), str(left), "合成往来", f"SYN-B{number}", "合成乙", f"SYN-N{number}"])
    assert len(read([HEAD, *newer[::-1], *rows])["rows"]) == 19


OTHER_SIDE = {"收入": "支出", "支出": "收入"}


def deposit(turned, own="SYN-A1"):
    """Ten postings of one deposit, newest first, its interest in it; ``turned`` writes every flag the other way round."""
    left, rows = Decimal(1000), []
    for number, (side, amount, word) in enumerate((
            ("收入", "300", "工资"), ("支出", "20", "消费"), ("支出", "50", "取现"), ("收入", "7", "转账"), ("支出", "3", "手续费"),
            ("收入", "1.25", "结息"), ("支出", "41", "转账"), ("收入", "0.30", "结息"), ("收入", "0.31", "结息"),
            ("收入", "0.32", "结息")), 1):
        left += Decimal(amount) if side == "收入" else -Decimal(amount)
        rows.append([f"2025-{number:02d}-11 10:{number:02d}:00", own, OTHER_SIDE[side] if turned else side, amount, str(left), word,
                     f"SYN-B{number}", "合成乙", f"{own}-N{number}"])
    return rows[::-1]


def with_totals(turned, extra):
    rows = deposit(turned)
    for place, word, amount, balance in extra:
        near = rows[min(place, len(rows) - 1)]
        rows.insert(place, total(word, amount, near[4] if balance is None else balance,
                                 side="支出" if turned else "收入", time=near[0][:11] + "23:10:09"))
    return rows


def sorted_out(rows):
    out = io.StringIO()
    csv.writer(out).writerows([["" if cell is None else cell for cell in row] for row in [HEAD, *rows]])
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    return ([record["disposition"] for record in plan["records"]],
            sorted((str(row["amount"]), row["payer_account"]) for row in plan["rows"]))


@pytest.mark.parametrize("extra, booked", [
    ([(5, "收入合计", "421.00", None)], 10),       # the balance of the row below it
    ([(10, "本页合计", "421.00", "1194.18")], 10),  # of the first row
    ([(10, "本页合计", "421.00", "1000")], 10),     # the opening one
    ([(10, "本页合计", "421.00", "7.77")], 10),
    ([(10, "收入合计", "421.00", "7.77"), (5, "收入合计", "300.00", "6.66")], None)])
def test_a_total_reads_alike_where_every_flag_stands_against_the_balances(extra, booked):
    right, turned = (sorted_out(with_totals(way, extra)) for way in (False, True))
    assert turned == right
    assert booked is None or right[0].count("accepted") == booked


@pytest.mark.parametrize("turned", [False, True])
def test_a_payment_named_a_total_is_counted_newest_first_whatever_the_flags(turned):
    rows = deposit(turned)
    for row, word in ((rows[3], "付款合计"), (rows[6], "收款合计")):
        row[5], row[6], row[7], row[8] = word, None, None, None
    states, booked = sorted_out(rows)
    assert states == ["accepted"] * 10 and [amount for amount, payer in booked if payer == "SYN-A1"] == ["20.00", "3.00", "41.00", "50.00"]


def test_flags_against_one_account_tell_nothing_of_another():
    first, second = deposit(True), deposit(False, "SYN-A2")
    held = total("本页合计", "421.00", "7.77", time="2025-01-01 23:10:09")
    held[1] = "SYN-A2"
    states, _ = sorted_out([*first, *second, held])
    assert states == ["accepted"] * 20 + ["unresolved"]


@pytest.mark.parametrize("turned", [False, True])
def test_a_total_above_every_posting_is_held(turned):
    assert sorted_out([total("收入合计", "421.00", "1194.18", time="2025-10-11 23:10:09"), *deposit(turned)])[0] == [
        "unresolved", *["accepted"] * 10]


# F87: a total that names the date or page it closes ----------------------

DATED = ["1月份合计", "1月合计", "一月份合计", "2025年1月合计", "2025年1月份收入合计", "25年1月小计", "2025-01合计", "2025.01.01-2025.01.31合计",
         "202501合计", "1月1日至1月31日合计", "截至1月31日累计", "1-3月合计", "第一季度合计", "上半年合计", "2025年度总计", "第1页合计", "第一页小计",
         "合计(1月)", "【1月份合计】", "1月份合计:", "1月份合计16笔", "合计(16笔)", "合计:5000.00", "1 月 份 合 计", "1月份共计", "共计", "1月份合计数",
         "合计(元)", "合计（人民币元）", "1月份合计（元）", "以上年度合计", "合计人民币5000.00元", "合计(CNY)", "合计笔数:16", "第1页共3页小计", "第1/3页小计",
         "年初至今累计", "收入合计5000.00元，支出合计30.00元", "——合计——", "*合计*", "合計", "1月份總計"]


@pytest.mark.parametrize("word", DATED)
def test_a_total_naming_the_period_it_closes_is_read_as_any_total(word):
    equal = read([HEAD, *ROWS, total(word, INCOME)], suffix=".csv")
    assert (len(equal["rows"]), last(equal)) == (24, ("non_transaction", "total_line"))
    for balance in (None, LAST):
        other = read([HEAD, *ROWS, total(word, balance=balance)], suffix=".csv")
        assert (len(other["rows"]), last(other)) == (24, ("unresolved", "total_line_pending"))
    # A row whose balance moves by its own amount is a payment, whatever it says.
    paid = read([HEAD, *ROWS, total(word, balance=str(Decimal(LAST) + 5000))], suffix=".csv")
    assert len(paid["rows"]) == 25


@pytest.mark.parametrize("word", ["1月份货款合计", "1月工资", "1月份", "合成甲1月合计", "房租1月合计", "合计合成甲", "1月合计欠款", "累计积分", "到账合计"])
def test_a_summary_that_says_more_than_a_period_and_a_total_is_counted(word):
    assert len(read([HEAD, *ROWS, total(word)], suffix=".csv")["rows"]) == 25


def test_a_total_word_in_the_name_column_names_nobody():
    for word in ("合计", "1月份合计", "累计"):
        row = total(None, INCOME)
        row[7] = word
        assert (len((plan := read([HEAD, *ROWS, row], suffix=".csv"))["rows"]), last(plan)) == (24, ("non_transaction", "total_line"))
        # Beside a number or an account it is a payment, as before.
        for place in (6, 8):
            named = [*row]
            named[place] = "SYN-X9"
            assert len(read([HEAD, *ROWS, named], suffix=".csv")["rows"]) == 25


def test_every_total_the_version_before_knew_is_still_one():
    scopes = ["", "本页", "本月", "本年", "年度", "全部", "以上", "以上年度", "账户", "人民币", "月"]
    sides = ["", "收入", "支出", "借方", "贷方发生额", "转入", "交易金额", "收付"]
    tails = ["", "金额", "收入", "(元)", "(人民币)", "(人民币元)", "(收入)", "16笔", "共16笔", ":", "(元):"]
    for scope, side, word, tail in itertools.product(scopes, sides, ("合计", "小计", "总计", "累计"), tails):
        text = scope + side + word + tail
        with table_structure_reading.reading(11):
            before = table_structure_reading.total_cell(text), table_structure_reading.running_total_cell(text)
        with table_structure_reading.reading(True):
            assert (table_structure_reading.total_cell(text), table_structure_reading.running_total_cell(text)) == before, text


@pytest.mark.parametrize("mark", ["-", "—", "无", "/", "NULL"])
def test_a_mark_for_no_entry_names_no_counterparty_and_no_number(mark):
    for word in ("合计", "1月份合计"):
        row = total(word, INCOME)
        row[6] = row[7] = row[8] = mark
        assert (len((plan := read([HEAD, *ROWS, row], suffix=".csv"))["rows"]), last(plan)) == (24, ("non_transaction", "total_line"))


def test_dated_totals_of_several_months_each_close_their_own():
    months = [[f"2025-0{1 + number // 8}-{number % 8 + 1:02d} 10:00:00", *row[1:]] for number, row in enumerate(ROWS)]
    sums = [str(sum(Decimal(row[3]) for row in months[start:start + 8] if row[2] == "收入")) for start in (0, 8, 16)]
    rows = [line for month in range(3) for line in (*months[month * 8:month * 8 + 8], total(
        f"{month + 1}月份合计", sums[month], time=f"2025-0{month + 1}-28"))]
    plan = read([HEAD, *rows], suffix=".csv")
    assert len(plan["rows"]) == 24
    assert [record["reason_code"] for record in plan["records"]].count("total_line") == 3


def test_an_original_read_by_v11_keeps_its_dated_totals_as_it_did():
    assert len(read([HEAD, *ROWS, total("1月份合计", INCOME)], suffix=".csv", version=11)["rows"]) == 25
