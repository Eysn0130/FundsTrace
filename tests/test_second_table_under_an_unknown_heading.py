"""A second table below a good one, under a heading nobody reads or none (2026-12-29).

Read by the columns of the first heading its balance counted as the amount and the other party as the own account,
without a word. All rows here are invented; what each is worth was written down before the program read it."""
from decimal import Decimal
import io

import pytest

from app import table_import
from test_automatic_table_import import preview

HEAD = ["账号", "交易时间", "交易金额", "借贷标志", "对方账号", "对方户名", "账户余额"]
OWN, LATER = "6200990000000000001", "6200990000000000028"
MOVES = [("100.00", "进"), ("40.00", "出"), ("1250.50", "进"), ("7.25", "出"), ("310.40", "出"), ("2000.00", "进"), ("63.17", "出"), ("518.90", "进")]
UNKNOWN = {"words": list("甲乙丙丁戊己庚"), "figures": list("1234567"), "english": [f"F{n}" for n in range(1, 8)], "none": None,
           "known in part": ["甲", "日期", "丙", "丁", "戊", "己", "庚"], "damaged": ["锟斤拷"] * 7}
SWAPS = {"same": (), "money": ((2, 6),), "accounts": ((0, 4),), "both": ((2, 6), (0, 4))}


def ledger(own, start=5000, year=2024, swap="same", moves=MOVES, balance=True):
    left, rows = Decimal(start), []
    for at, (amount, way) in enumerate(moves):
        left += Decimal(amount) * (1 if way == "进" else -1)
        row = [own, f"{year}-03-{at + 5:02d} 09:30:{at:02d}", amount, way, f"60009900000000000{at + 11}", f"虚构{at}公司", f"{left:.2f}" if balance else ""]
        for one, other in SWAPS[swap]:
            row[one], row[other] = row[other], row[one]
        rows.append(row)
    return rows


def read(*lines):
    raw = "\n".join(",".join(line) for line in lines).encode()
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    said = {record["source_row"]: record["reason_code"] for record in plan["records"] if record["disposition"] == "unresolved"}
    return [(row["self_account"], str(row["amount"])) for row in plan["rows"]], said


def worth(own, moves=MOVES):
    return [(own, amount) for amount, _ in moves]


@pytest.mark.parametrize("gap", [0, 1, 3])
@pytest.mark.parametrize("title", [False, True])
@pytest.mark.parametrize("swap", ["money", "accounts", "both"])
@pytest.mark.parametrize("form", list(UNKNOWN))
def test_rows_whose_columns_changed_places_wait(gap, title, swap, form):
    head = [UNKNOWN[form]] if UNKNOWN[form] else []
    rows, said = read(HEAD, *ledger(OWN), *[[""] * 7] * gap, *([["另一份", *[""] * 6]] if title else []), *head, *ledger(LATER, year=2025, swap=swap))
    assert rows == worth(OWN) and list(said.values()).count("ambiguous_region_header") == len(MOVES) + len(head)


@pytest.mark.parametrize("own,start", [(OWN, "7000"), (OWN, "8448.58"), (LATER, "5000")])
@pytest.mark.parametrize("form", list(UNKNOWN))
def test_rows_that_prove_the_old_columns_count(own, start, form):
    """The balance runs on, or follows its amounts on the same account, or on a new one while the other party changes."""
    head = [UNKNOWN[form]] if UNKNOWN[form] else []
    assert read(HEAD, *ledger(OWN), *head, *ledger(own, start=start, year=2025))[0] == worth(OWN) + worth(own)


@pytest.mark.parametrize("own", [OWN, LATER])
def test_under_a_possible_heading_rows_without_a_balance_wait(own):
    later = ledger(own, year=2025, balance=False)
    assert read(HEAD, *ledger(OWN), UNKNOWN["words"], *later)[0] == worth(OWN)
    # Nothing contradicts the heading where no line parts the rows.
    assert read(HEAD, *ledger(OWN), *later)[0] == worth(OWN) + worth(own)


def test_a_heading_in_known_words_ends_what_waits():
    rows, _ = read(HEAD, *ledger(OWN), UNKNOWN["words"], *ledger(LATER, swap="both"), HEAD, *ledger(LATER, year=2025))
    assert rows == worth(OWN) + worth(LATER)
    # The proof is asked anew below each further possible heading.
    rows, _ = read(HEAD, *ledger(OWN), UNKNOWN["words"], *ledger(LATER, swap="both"), UNKNOWN["figures"], *ledger(OWN, year=2025, start=8448.58))
    assert rows == worth(OWN) * 2


PART = ledger(OWN)


@pytest.mark.parametrize("between", [
    HEAD, ["", "", "", "", "", "", ""], ["第1页", "", "", "", "", "", ""], ["合计", "", "4289.72", "", "", "", ""], ["以下空白", "", "", "", "", "", ""],
    ["本页共八笔", "请核对", "谢谢", "", "", "", ""], ["页脚说明", "柜台", "经理", "地址", "", "", ""], ["", "", "", "", "转存说明", "", ""], ["", "", "", "", "20240512", "续前", ""],
    # A payment whose time is damaged or not written is held for that, and parts nothing.
    [OWN, "", "5.00", "进", "", "虚构甲", "8453.58"], [OWN, "2024-13-45", "5.00", "进", "", "虚构甲", "8453.58"]])
def test_page_lines_and_remarks_part_nothing(between):
    rows, _ = read(HEAD, *PART, between, *ledger(OWN, start="8448.58", year=2025))
    assert rows == worth(OWN) * 2


@pytest.mark.parametrize("change", ["one balance on every row", "a balance of another order", "no balance"])
def test_after_a_remark_a_balance_that_tells_nothing_makes_no_row_wait(change):
    later = ledger(OWN, year=2025)
    for at, row in enumerate(later):
        row[6] = {"one balance on every row": "9000.00", "a balance of another order": later[at][6] if at % 3 else "17.00", "no balance": ""}[change]
    assert read(HEAD, *PART, ["", "", "", "", "转存说明", "", ""], *later)[0] == worth(OWN) * 2


def test_several_own_accounts_in_order_of_time_count():
    mixed = [row for pair in zip(ledger(OWN, year=2025), ledger(LATER, start=90000, year=2025), ledger("6200990000000000035", start=31, year=2025)) for row in pair]
    assert len(read(HEAD, *PART, *mixed)[0]) == 4 * len(MOVES)


def test_a_table_whose_first_rows_contradict_its_heading_keeps_its_columns():
    """The heading fixes what a column holds: the balances never move the amount."""
    assert len(read(HEAD, *ledger(OWN, swap="money"))[0]) == len(MOVES)


def test_the_upload_holds_the_rows_and_says_which_line_parts_them(client, make_case):
    raw = "\n".join(",".join(line) for line in (HEAD, *PART, UNKNOWN["words"], *ledger(LATER, swap="both"))).encode()
    summary = preview(client, make_case(), raw, filename="a.csv")["table_summary"]
    assert (summary["accepted"], summary["reason_counts"]["ambiguous_region_header"]) == (len(MOVES), len(MOVES) + 1)


PAGE_LINES = {
    "page": ["第 1 页 / 共 3 页"], "page full": ["第1页", "共3页", "打印日期", "2024-05-01", "柜员 001"], "sum": ["本页小计", "", "4289.72"],
    "sum with a count": ["", "本页合计", "4289.72", "", "8笔"], "carried": ["承前页", "", "", "", "", "", "8448.58"], "signed": ["制表人", "张三", "复核", "李四", "主管", "王五"],
    "signed in one": ["制表：张三", "", "复核：李四", "", "主管：王五"], "dashes": ["----"] * 7, "stars": ["***"] * 7, "numbers": list("1234567"), "again": HEAD,
    "spaced": [name[0] + " " + name[1:] for name in HEAD], "with yuan": [name + "(元)" if "额" in name else name for name in HEAD],
    "cut": [*HEAD[:5], "", ""], "cut in front": ["", *HEAD[1:]]}


@pytest.mark.parametrize("balance", [True, False])
@pytest.mark.parametrize("line", list(PAGE_LINES))
def test_a_page_line_or_the_heading_again_parts_nothing(line, balance):
    lines = [HEAD, *ledger(OWN, balance=balance), [*PAGE_LINES[line], *[""] * 7][:7], *ledger(OWN, start="8448.58", year=2025, balance=balance)]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    assert [str(row["amount"]) for row in plan["rows"]] == [amount for amount, _ in MOVES] * 2
    assert all(row["payer_account"] and row["payee_account"] and (row["payer_name"] or row["payee_name"]) for row in plan["rows"])


@pytest.mark.parametrize("balance", [True, False])
@pytest.mark.parametrize("order", [[0, 1, 2, 3, 5, 4, 6], [0, 1, 2, 3, 4, 6, 5]], ids=["number and name", "name and balance"])
@pytest.mark.parametrize("form", ["words", "none"])
def test_rows_whose_name_changed_places_wait(form, order, balance):
    low = [[row[at] for at in order] for row in ledger(OWN, start="8448.58", year=2025, balance=balance)]
    assert read(HEAD, *ledger(OWN), *([UNKNOWN["words"]] if form == "words" else []), *low)[0] == worth(OWN)


@pytest.mark.parametrize("gap", [0, 1])
@pytest.mark.parametrize("form", list(UNKNOWN))
def test_a_table_beside_the_first_one_is_never_left_out_in_silence(client, make_case, gap, form):
    """Neither payment of a line counts while nobody says what the right one's columns are."""
    beside = [left + [""] * gap + right for left, right in zip(ledger(OWN), ledger(LATER, year=2025, swap="money"))]
    lines = [HEAD + [""] * gap + (UNKNOWN[form] or [""] * 7), *beside]
    if form == "known in part":
        lines[0] = HEAD + [""] * gap + ["甲", "乙", "金额", "丁", "戊", "己", "庚"]
    rows, said = read(*lines)
    assert not rows and len(said) == len(MOVES)
    view = preview(client, make_case(), "\n".join(map(",".join, lines)).encode())
    assert view["table_summary"]["unresolved"] == len(MOVES)


def test_further_columns_of_one_payment_are_no_table_beside_it():
    more = [row + ["", f"2024-04-{n + 1:02d}", "备注", "7001"] for n, row in enumerate(ledger(OWN))]
    assert read(HEAD + ["", "甲", "乙", "丙"], *more)[0] == worth(OWN)
