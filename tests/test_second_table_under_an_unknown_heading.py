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
    """The balance runs on, or follows its amounts on the same account, or on a new one while the other party changes.
    Below a heading in words nothing proves them: what it says of the columns nobody has read."""
    head = [UNKNOWN[form]] if UNKNOWN[form] else []
    assert read(HEAD, *ledger(OWN), *head, *ledger(own, start=start, year=2025))[0] == worth(OWN) + worth(own) * (form in ("figures", "none"))


@pytest.mark.parametrize("name", ["丙(万元)", "丙/千元", "丙(美元)", "数额(万元)"])
def test_a_unit_in_an_unknown_heading_is_not_passed_over(name):
    for head in (["甲", "乙", name, "丁", "戊", "己", "庚"], ["账号X", "时刻X", name, "丁", "戊", "己", "结存(万元)"]):
        assert read(HEAD, *ledger(OWN), head, *ledger(OWN, year=2025))[0] == worth(OWN)


@pytest.mark.parametrize("own", [OWN, LATER])
def test_under_a_possible_heading_rows_without_a_balance_wait(own):
    later = ledger(own, year=2025, balance=False)
    assert read(HEAD, *ledger(OWN), UNKNOWN["words"], *later)[0] == worth(OWN)
    # Nothing contradicts the heading where no line parts the rows.
    assert read(HEAD, *ledger(OWN), *later)[0] == worth(OWN) + worth(own)


def test_a_heading_in_known_words_ends_what_waits():
    rows, _ = read(HEAD, *ledger(OWN), UNKNOWN["words"], *ledger(LATER, swap="both"), HEAD, *ledger(LATER, year=2025))
    assert rows == worth(OWN) + worth(LATER)
    # Nor does a line that numbers the columns prove what stands under an unknown heading.
    rows, _ = read(HEAD, *ledger(OWN), UNKNOWN["words"], *ledger(LATER, swap="both"), UNKNOWN["figures"], *ledger(OWN, year=2025, start=8448.58))
    assert rows == worth(OWN)


PART = ledger(OWN)


@pytest.mark.parametrize("between", [
    HEAD, ["", "", "", "", "", "", ""], ["第1页", "", "", "", "", "", ""], ["合计", "", "4289.72", "", "", "", ""], ["以下空白", "", "", "", "", "", ""],
    ["本页共八笔", "请核对", "谢谢", "", "", "", ""], ["页脚说明", "柜台", "经理", "", "", "", ""], ["", "", "", "", "转存说明", "", ""], ["", "", "", "", "20240512", "续前", ""],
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


def test_columns_behind_an_empty_one_are_named_unless_they_are_a_remark():
    more = [row + ["", f"2024-04-{n + 1:02d}", "备注", "7001"] for n, row in enumerate(ledger(OWN))]
    assert not read(HEAD + ["", "甲", "乙", "丙"], *more)[0]
    assert read(HEAD + ["", "登记日期", "说明", "网点号"], *more)[0] == worth(OWN)
    remarks = [row + ["", ["", "柜面办理", "", "已核对", "客户本人", "", "", ""][n]] for n, row in enumerate(ledger(OWN))]
    assert read(HEAD + ["", ""], *remarks)[0] == worth(OWN)
    # One payment left over under no heading is as much as a table of two.
    amounts = [row + ["", ["", "35.00", "", "", "18.20", "", "", ""][n]] for n, row in enumerate(ledger(OWN))]
    assert len(read(HEAD + ["", ""], *amounts)[0]) == len(MOVES) - 2


# --- money in and money out in two columns -------------------------------------------------------------------

TWO = ["账号", "交易时间", "收入金额", "支出金额", "对方账号", "对方户名", "账户余额"]


def two_sided(own, *, turned=False, debt=False, start="5000", year=2024):
    """``turned``: money out is written before money in; ``debt``: the balance is money owed."""
    rows, left = ledger(own, year=year), Decimal(start)
    for row, (amount, way) in zip(rows, MOVES):
        row[2], row[3] = (amount, "") if (way == "进") != turned else ("", amount)
        left += Decimal(amount) * (1 if (way == "进") != debt else -1)
        row[6] = f"{left:.2f}"
    return rows


@pytest.mark.parametrize("own, start", [(LATER, "5000"), (OWN, "5000"), (OWN, "8448.58")])
@pytest.mark.parametrize("between", [[UNKNOWN["words"]], [[""] * 7], [["另一份", *[""] * 6]], []], ids=["heading", "blank", "title", "nothing"])
def test_money_in_and_out_that_changed_places_wait(between, own, start):
    low = two_sided(own, turned=True, start=start, year=2025)
    assert read(TWO, *two_sided(OWN), *between, *low)[0] == worth(OWN)


@pytest.mark.parametrize("debt", [False, True])
@pytest.mark.parametrize("down", [False, True])
@pytest.mark.parametrize("between", [[UNKNOWN["words"]], [[""] * 7], []], ids=["heading", "blank", "nothing"])
def test_money_in_and_out_that_kept_their_places_count(between, debt, down):
    """Also where the balance is a debt throughout, and where the newest payment stands first."""
    above, below = two_sided(OWN, debt=debt), two_sided(LATER, debt=debt, year=2025)
    if down:
        above, below = above[::-1], below[::-1]
    assert len(read(TWO, *above, *between, *below)[0]) == len(MOVES) * (1 if between == [UNKNOWN["words"]] else 2)


def test_the_other_partys_own_book_printed_the_other_way_round_waits():
    book = ledger(LATER, year=2025)
    for row in book:
        row[0], row[4] = OWN, LATER
    for between in (UNKNOWN["words"], UNKNOWN["figures"], [""] * 7):
        assert read(HEAD, *ledger(OWN), between, *book)[0] == worth(OWN)
    # The balance runs on: it is this account's.
    kept = ledger(OWN, start="8448.58", year=2025)
    for row in kept:
        row[4] = LATER
    for between in (UNKNOWN["figures"], [""] * 7):
        assert read(HEAD, *ledger(OWN), between, *kept)[0] == worth(OWN) * 2


@pytest.mark.parametrize("place", [5, 6], ids=["under the name", "under the balance"])
def test_payments_under_another_column_than_a_zero_wait(client, make_case, place):
    low = ledger(OWN, year=2025)
    for row in low:
        row[place], row[2] = row[2], "0.00"
    raw = "\n".join(",".join(line) for line in (HEAD, *ledger(OWN), UNKNOWN["words"], *low)).encode()
    summary = preview(client, make_case(), raw, filename="a.csv")["table_summary"]
    assert (summary["accepted"], summary["reason_counts"]["ambiguous_region_header"]) == (len(MOVES), len(MOVES) + 1)


def test_amounts_of_nothing_stay_nothing_where_no_unknown_heading_stands():
    low = ledger(OWN, year=2025)
    for row in low:
        row[2], row[6] = "0.00", "8448.58"
    for between in (UNKNOWN["figures"], [""] * 7):
        rows, said = read(HEAD, *ledger(OWN), between, *low)
        assert rows == worth(OWN) and "ambiguous_region_header" not in said.values()


@pytest.mark.parametrize("gap", [[], [[""] * 7]], ids=["nothing", "blank"])
def test_a_balance_that_reaches_nothing_under_the_amount_is_no_zero_row(gap):
    emptied = [("100.00", "进"), ("100.00", "出"), ("50.00", "进"), ("50.00", "出")]
    rows, said = read(HEAD, *ledger(OWN), *gap, *ledger(OWN, year=2025, start=0, moves=emptied, swap="money"))
    assert rows == worth(OWN) and list(said.values()) == ["ambiguous_region_header"] * 4


@pytest.mark.parametrize("gap", [[], [[""] * 8]], ids=["nothing", "blank"])
def test_a_fee_where_the_amount_stood_waits_where_no_balance_follows_any_more(gap):
    fees = [[*row[:2], "1.00", *row[3:], row[2]] for row in ledger(OWN, year=2025)]
    assert read(HEAD + ["备注2"], *[row + [""] for row in ledger(OWN)], *gap, *fees)[0] == worth(OWN)


# --- the table beside --------------------------------------------------------------------------------------

def _pair(left, right, head=None):
    empty = [""] * 7
    return [HEAD + [""] + (head or UNKNOWN["words"]), *((left[n] if n < len(left) else empty) + [""] + (right[n] if n < len(right) else [""] * len(right[0]))
                                             for n in range(max(len(left), len(right))))]


def test_a_table_beside_in_other_forms_is_not_left_out():
    own, other = ledger(OWN), ledger(LATER, year=2025, swap="money")
    whole = [[*row[:2], str(1000 + 37 * n), *row[3:]] for n, row in enumerate(ledger(LATER, year=2025, balance=False))]
    days = [[[*row[:1], row[1][:10], *row[2:]] for row in table] for table in (own, ledger(LATER, swap="money"))]
    no_account = [["", row[1], row[6], row[3], "", row[5], ""] for row in ledger(LATER, year=2025, moves=MOVES[::-1], swap="money")]
    for left, right in ((own, whole), days, (own, no_account)):
        rows, said = read(*_pair(left, right))
        assert not rows and len(said) == len(MOVES)
    rows, said = read(*_pair(own, other[:3]))
    assert rows == worth(OWN)[3:] and len(said) == 3


@pytest.mark.parametrize("names", [["清算时间", "清算金额", "清算账号", "清算流水号"], ["原交易时间", "原交易金额", "原交易账号", "原交易流水号"],
                                   ["开户时间", "注册资金", "结算账号", "客户编号"]])
def test_more_about_the_same_payment_is_no_table_beside_it(names):
    more = [row + [f"2024-04-{n + 1:02d} 10:00:00", "5.00", f"62009900000000{n:05d}", f"SN{n}"]
            for n, row in enumerate(ledger(OWN))]
    assert read(HEAD + names, *more)[0] == worth(OWN)


@pytest.mark.parametrize("line", ["某某银行,对账单,,,", "1,2,3,4,5", "无,无,无,无,无", "（续）,（续）,（续）,（续）,（续）"])
def test_page_lines_of_a_table_without_balance_or_own_account_part_nothing(line):
    cut = lambda table: [row[1:6] for row in table]
    rows, said = read(["账号", OWN, "", "", ""], HEAD[1:6], *cut(ledger(OWN)), line.split(","), *cut(ledger(OWN, year=2025)))
    assert len(rows) == 2 * len(MOVES)


@pytest.mark.parametrize("line", ["以上数据,仅供,参考,,,,", "温馨提示,,本单据,,不作为,,", "操作员,李四,,机构,,,"])
def test_a_remark_over_some_columns_of_a_table_without_balances_parts_nothing(line):
    assert read(HEAD, *ledger(OWN, balance=False), line.split(","), *ledger(OWN, year=2025, balance=False))[0] == worth(OWN) * 2


# --- second review of 9fcc0b4b ---------------------------------------------------------------------------
OTHERS = [row for row in ledger("6200990000000000028", year=2025)]


@pytest.mark.parametrize("names", ["日期2,金额2,名称2,用途2,标志2", "汇出日期,汇出金额,收方名称,汇款用途,方向", "办理时间,办理金额,姓名,事由,类别", "Date2,Amount2,Name2,Memo2,Flag2"])
def test_a_table_behind_an_empty_column_is_named_whatever_its_headings_say(names):
    beside = [[*row, "", line[1], line[2], f"合成{n}号", "货款", line[3]] for n, (row, line) in enumerate(zip(ledger(OWN), OTHERS))]
    rows, said = read(HEAD + ["", *names.split(",")], *beside)
    assert rows == [] and set(said.values()) == {"ambiguous_region_header"}


@pytest.mark.parametrize("names, waits", [("日期2,金额2,名称2,用途2,标志2", True), ("发生日(乙),发生额(乙),名称(乙),用途(乙),标志(乙)", True), ("清算时间,清算金额,清算行名称,清算说明,清算标志", False)])
def test_a_table_right_beside_the_first_is_named_where_its_headings_say_so(names, waits):
    beside = [[*row, line[1], line[2], f"合成{n}号", "货款", line[3]] for n, (row, line) in enumerate(zip(ledger(OWN), OTHERS))]
    assert read(HEAD + names.split(","), *beside)[0] == ([] if waits else worth(OWN))


@pytest.mark.parametrize("cells", [lambda n: [str(n + 1)], lambda n: ["√"], lambda n: ["0101"], lambda n: ["转账", "手机银行"], lambda n: ["*" if n < 2 else ""]])
@pytest.mark.parametrize("before", [True, False])
def test_row_numbers_ticks_and_codes_without_a_heading_are_no_table_beside(cells, before):
    lines = [[*cells(n), *row] if before else [*row, *cells(n)] for n, row in enumerate(ledger(OWN))]
    blank = [""] * len(cells(0))
    assert read([*blank, *HEAD] if before else [*HEAD, *blank], *lines)[0] == worth(OWN)


@pytest.mark.parametrize("between", [[["无交易记录"]], [[""] * 7], [["无交易记录"], [""] * 7]])
def test_words_below_an_empty_first_table_head_a_table_of_their_own(between):
    assert read(HEAD, *between, UNKNOWN["words"], *ledger(OWN, swap="money"))[0] == []


def test_a_second_line_of_the_heading_leaves_its_rows_unless_their_balances_contradict():
    second = ["本方", "年月日时", "单位元", "进出", "对方", "对方", "单位元"]
    assert read(HEAD, second, *ledger(OWN))[0] == worth(OWN)
    assert read(HEAD, second, *ledger(OWN, swap="money"))[0] == []


def test_a_name_that_runs_on_in_the_next_line_is_no_heading():
    lines = ledger(OWN)
    for at in (3, None):
        table = [part for n, row in enumerate(lines, 1) for part in ([row, ["", "", "", "转账", "续", "有限公司", "元"]] if at in (n, None) else [row])]
        assert read(HEAD, *table)[0] == worth(OWN)


@pytest.mark.parametrize("line", ["以上数据,仅供,参考,请妥善,保管,,", "某某银行,营业部,对账单,客户联,,,", "温馨提示,本单据,不作为,收款凭证,,,", "业务专用章,,电子回单,,防伪码,验证,网址",
                                  "已核对,已核对,已核对,已核对,已核对,已核对,已核对", "Prepared by,Zhang,Checked by,Li,,,"])
def test_a_foot_in_plain_words_parts_nothing(line):
    lines = ledger(OWN)
    assert read(HEAD, *lines[:3], line.split(","), *lines[3:])[0] == worth(OWN)


def test_a_shortened_export_is_not_another_table():
    """Every second payment left out: no balance follows, but no other figure of the rows moves it either."""
    lines, long = ledger(OWN), ledger(OWN, year=2025, moves=MOVES * 3)
    assert len(read(HEAD, *lines, *long[1::2])[0]) == len(MOVES) + len(long[1::2])
