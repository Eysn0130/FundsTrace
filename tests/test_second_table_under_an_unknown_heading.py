"""A second table below a good one, under a heading nobody reads or none (2026-12-29).

Read by the columns of the first heading its balance counted as the amount and the other party as the own account,
without a word. All rows here are invented; what each is worth was written down before the program read it."""
from decimal import Decimal
import io
import json

import pytest

from app import table_import
from test_automatic_table_import import preview
from test_cross_source_support import register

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


def marked(*lines):
    """(the payments, {line: the columns named beside a counted payment}, the lines that wait)."""
    raw = "\n".join(",".join(line) for line in lines).encode()
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    asked = {int(record["source_row"]): [cell["column"] for cell in json.loads(question)["cells"]] for record in plan["records"]
             if (question := record["details"].get("party_account_question"))}
    return ([(row["self_account"], str(row["amount"])) for row in plan["rows"]], asked,
            {int(record["source_row"]) for record in plan["records"] if record["disposition"] == "unresolved"})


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
    """The good table counts, and each of its payments is marked with the columns beside it."""
    beside = [left + [""] * gap + right for left, right in zip(ledger(OWN), ledger(LATER, year=2025, swap="money"))]
    lines = [HEAD + [""] * gap + (UNKNOWN[form] or [""] * 7), *beside]
    if form == "known in part":
        lines[0] = HEAD + [""] * gap + ["甲", "乙", "金额", "丁", "戊", "己", "庚"]
    rows, asked, waits = marked(*lines)
    if form == "known in part":  # A second 金额: which of the two is the table's own is not told by the rule beside.
        assert not rows and len(waits) == len(MOVES)
        return
    assert rows == worth(OWN) and set(asked) == set(range(2, 2 + len(MOVES))) and not waits
    case = make_case()
    view = preview(client, case, "\n".join(map(",".join, lines)).encode())
    assert view["table_summary"]["accepted"] == len(MOVES)
    register(client, case, ("a.csv", "\n".join(map(",".join, lines)).encode()))
    from app import db, source_ledger
    flows = [row["id"] for row in db.q_raw("select id from flows where case_id=?", [int(case)])]
    assert len(flows) == len(MOVES) and set(map(int, source_ledger.reversal_suspects(int(case), flows))) == set(map(int, flows))
    assert "并排的另一张表" in source_ledger.reversal_suspect_note(int(case), flows[0])


def test_columns_behind_an_empty_one_are_named_unless_they_are_a_remark():
    more = [row + ["", f"2024-04-{n + 1:02d}", "备注", "7001"] for n, row in enumerate(ledger(OWN))]
    assert read(HEAD + ["", "甲", "乙", "丙"], *more)[0] == worth(OWN)
    assert read(HEAD + ["", "登记日期", "说明", "网点号"], *more)[0] == worth(OWN)
    remarks = [row + ["", ["", "柜面办理", "", "已核对", "客户本人", "", "", ""][n]] for n, row in enumerate(ledger(OWN))]
    assert read(HEAD + ["", ""], *remarks)[0] == worth(OWN)
    # One payment left over under no heading is as much as a table of two.
    amounts = [row + ["", *[["", ""], ["2024-04-01", "35.00"], ["", ""], ["", ""], ["2024-04-02", "18.20"], ["", ""], ["", ""], ["", ""]][n]] for n, row in enumerate(ledger(OWN))]
    assert marked(HEAD + ["", "", ""], *amounts) == (worth(OWN), {3: [9, 10], 6: [9, 10]}, set())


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
        rows, asked, waits = marked(*_pair(left, right))
        assert rows == worth(OWN) and len(asked) == len(MOVES) and not waits
    rows, asked, waits = marked(*_pair(own, other[:3]))
    assert rows == worth(OWN) and set(asked) == {2, 3, 4} and not waits
    # The lines that only the other table fills wait.
    rows, asked, waits = marked(*_pair(own[:3], other))
    assert rows == worth(OWN)[:3] and set(asked) == {2, 3, 4} and waits == {5, 6, 7, 8, 9}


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
    rows, asked, waits = marked(HEAD + ["", *names.split(",")], *beside)
    assert rows == worth(OWN) and len(asked) == len(MOVES) and not waits


@pytest.mark.parametrize("names, waits", [("日期2,金额2,名称2,用途2,标志2", True), ("发生日(乙),发生额(乙),名称(乙),用途(乙),标志(乙)", True), ("清算时间,清算金额,清算行名称,清算说明,清算标志", False)])
def test_a_table_right_beside_the_first_is_named_where_its_headings_say_so(names, waits):
    beside = [[*row, line[1], line[2], f"合成{n}号", "货款", line[3]] for n, (row, line) in enumerate(zip(ledger(OWN), OTHERS))]
    rows, asked, _ = marked(HEAD + names.split(","), *beside)
    assert rows == worth(OWN) and len(asked) == (len(MOVES) if waits else 0)


@pytest.mark.parametrize("cells", [lambda n: [str(n + 1)], lambda n: [str(n)], lambda n: ["√"], lambda n: ["0101"], lambda n: [f"{9000 - 35 * n}.25"], lambda n: [f"SN20240301{n:03d}"],
                                   lambda n: ["88001" if n in (2, 5) else ""], lambda n: [f"2024030{n + 1}"], lambda n: ["转账", "手机银行"], lambda n: ["*" if n < 2 else ""]])
@pytest.mark.parametrize("before", [True, False])
def test_row_numbers_ticks_and_codes_without_a_heading_are_no_table_beside(cells, before):
    lines = [[*cells(n), *row] if before else [*row, *cells(n)] for n, row in enumerate(ledger(OWN))]
    blank = [""] * len(cells(0))
    assert marked([*blank, *HEAD] if before else [*HEAD, *blank], *lines) == (worth(OWN), {}, set())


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


@pytest.mark.parametrize("line", ["已核对,已核对,已核对,已核对,已核对,已核对,已核对", "Prepared by,Zhang,Checked by,Li,,,", "柜员,张三,复核,李四,打印时间,2024-05-01,第1页", "合计,,3000.00,,,,8笔"])
def test_a_foot_whose_every_cell_says_so_parts_nothing(line):
    lines = ledger(OWN)
    assert read(HEAD, *lines[:3], line.split(","), *lines[3:])[0] == worth(OWN)


@pytest.mark.parametrize("line", [*("甲,乙,丙(万元),丁,戊,己," + word for word in ("经办人", "柜员", "复核", "制表人", "小计", "合计金额", "打印时间", "第1页", "备注:无", "1")),
                                  "甲,时刻2025年,丙(万元),丁,戊,己,庚", "甲6200,乙,丙(万元),丁,戊,己,庚", ",乙,丙(万元),丁,,,", ",,(万元),,,,", ",,单位：美元,,,,", "甲,乙,丙,丁,戊,己,经办人"])
def test_one_foot_word_or_few_cells_do_not_hide_a_heading_or_a_unit(line):
    assert read(HEAD, *ledger(OWN), line.split(","), *ledger(OWN, year=2025, swap="money"))[0] in (worth(OWN), [])
    if "元" in line:  # 单位：美元 of its own makes the whole table wait.
        assert read(HEAD, *ledger(OWN), line.split(","), *ledger(OWN, year=2025))[0] in (worth(OWN), [])


@pytest.mark.parametrize("cell", ["收款500元", "伍佰元整", "张三付 500", "3月1日李四转入500元", "收400.5元", "USD 40", "另收 35.00", "柒美元", "共 1250.50 元"])
@pytest.mark.parametrize("heading", ["", "甲"])
def test_a_sum_beside_the_table_is_named_cell_by_cell(cell, heading):
    lines = [[*row, cell if n == 7 else "柜面"] for n, row in enumerate(ledger(OWN))]
    assert marked([*HEAD, heading], *lines) == (worth(OWN), {9: [8]}, set())


@pytest.mark.parametrize("names", [["", *["甲", "乙", "丙", "丁", "戊", "己", "庚"]], [""] * 8])
def test_one_single_payment_beside_the_table_is_named(names):
    lines = [[*row, "", *(ledger("6200990000000000028", year=2025)[0] if n == 2 else [""] * 7)] for n, row in enumerate(ledger(OWN))]
    rows, asked, waits = marked(HEAD + names, *lines)
    assert rows == worth(OWN) and set(asked) == {4} and not waits


@pytest.mark.parametrize("names", ["账号2,交易时间2,交易金额2,借贷标志2,对方账号2,对方户名2,账户余额2", "甲,乙,丙,丁,戊,己,庚", "甲,乙"])
def test_a_table_right_beside_under_its_own_or_empty_words_is_named(names):
    names = names.split(",")
    part = {7: lambda row: row, 2: lambda row: row[1:3]}[len(names)]
    rows, asked, _ = marked(HEAD + names, *([*row, *part(line)] for row, line in zip(ledger(OWN), ledger("6200990000000000028", year=2025))))
    assert rows == worth(OWN) and len(asked) == len(MOVES)


def test_a_shortened_export_is_not_another_table():
    """Every second payment left out: no balance follows, but no other figure of the rows moves it either."""
    lines, long = ledger(OWN), ledger(OWN, year=2025, moves=MOVES * 3)
    assert len(read(HEAD, *lines, *long[1::2])[0]) == len(MOVES) + len(long[1::2])


@pytest.mark.parametrize("line", [",,(万元),,,,", ",乙,丙(万元),丁,,,", "甲,乙,丙(万元),丁,戊,己,经办人"])
def test_a_unit_right_below_the_heading_counts_too(line):
    """Read as the second line of the heading or not at all, but never as plain yuan."""
    assert read(HEAD, line.split(","), *ledger(OWN))[0] != worth(OWN)


@pytest.mark.parametrize("names, cells", [("柜员,终端", "A101,T1"), ("城市,网点", "虚构市,一号"), ("甲,乙", "A101,T1"), ("起息日,利率", "2024-03-01,虚构")])
def test_more_about_the_payment_behind_an_empty_column_is_no_table(names, cells):
    assert read(HEAD + ["", *names.split(",")], *([*row, "", *cells.split(",")] for row in ledger(OWN)))[0] == worth(OWN)


@pytest.mark.parametrize("word", ["NULL", "null", "--", "N/A", "无", "-"])
def test_a_line_that_says_nothing_in_every_cell_parts_nothing(word):
    lines = ledger(OWN)
    assert read(HEAD, *lines[:3], [word] * 7, *lines[3:])[0] == worth(OWN)


@pytest.mark.parametrize("gap", [[], [[""] * 6]])
def test_many_payers_into_one_account_are_no_other_table(gap):
    head, payer = ["交易时间", "账号", "对方账号", "借贷标志", "交易金额", "摘要"], "62009900000000000{:02d}"
    line = lambda n, own, other: [f"2024-03-{n + 1:02d} 09:30:05", own, other, "借", f"{n + 1}00.00", ""]
    first = [line(n, OWN, f"60009900000000000{n:02d}") for n in (1, 2)]
    many = [line(n, payer.format(n), "6000990000000000099") for n in range(3, 9)]
    assert len(read(head, *first, *gap, *many)[0]) == 8


def test_an_extract_whose_balance_does_not_run_on_is_the_same_table():
    lines, long = ledger(OWN), ledger(OWN, year=2025, moves=MOVES * 3)
    assert len(read(HEAD, *lines[:4], *long[1::4])[0]) == 4 + len(long[1::4])


@pytest.mark.parametrize("fewer", [True, False])
def test_an_update_never_counts_fewer_payments_of_an_original_in_silence(client, database, make_case, monkeypatch, fewer):
    """An older version counted the second table too. The case keeps what it counts, and the original is listed for the user."""
    from app.services import upgrade_reread
    from test_upgrade_reread import facts, load, status

    below = [UNKNOWN["words"], *ledger(LATER, year=2025, swap="money")] if fewer else []
    text = "\n".join(map(",".join, [HEAD, *ledger(OWN), *below])) + "\n"
    case = int(make_case())
    with monkeypatch.context() as older:
        older.setattr(table_import, "_second_parts", lambda *args, card_header=None: ({}, set(), {}))
        load(client, case, text)
    before = facts(database, case)
    assert len(before["flows"]) == len(MOVES) * (2 if fewer else 1)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    upgrade_reread.run_pending()
    after, state = facts(database, case), status(client, case)
    assert after["flows"] == before["flows"] and after["flow_sources"] == before["flow_sources"]
    assert [item["reason"] for item in state["needs_review"]] == (["reread_loses_payments"] if fewer else [])


@pytest.mark.parametrize("name", ["本端户名", "本方户名", "本方名称"])
def test_a_heading_printed_again_with_another_known_name_of_a_column_is_read(name):
    head = ["交易时间", "本方账号", "对方账号", "借贷标志", "交易金额", "本方户名", "对方户名"]
    line = lambda day: [f"2041-01-0{day} 09:01:30", OWN, "6000990000000000002", "借", "10.01", "虚构甲", "虚构乙"]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, [head, line(1), [*head[:5], name, head[6]], line(2)])).encode()), suffix=".csv",
                              _structure_reading=True, _amount_sign=True)
    assert [row["payer_name"] for row in plan["rows"]] == ["虚构甲", "虚构甲"]


LINES = [f"2024-03-0{n} 09:30:05,6200990000000000001,600099000000000000{n},借,{n}00.00,转账" for n in (1, 2, 3, 4)]
GAINED = "2024-03-05 09:30:05,6200990000000000001,6000990000000000005,借,50.00,转账"


@pytest.mark.parametrize("form", ["words", "unit", "two members", "zero", "corrected"])
def test_a_payment_gained_by_an_update_never_hides_one_lost(client, database, make_case, monkeypatch, form):
    """Row by row: 50.00 comes in, 400.00 would go. The original keeps its four payments and is listed.
    The zero row waits nowhere: only the write sees it go. A row that only changes its amount is a correction and is applied."""
    import zipfile
    from app.services import upgrade_reread
    from test_upgrade_reread import facts, load, status

    head = "交易时间,账号,对方账号,借贷标志,交易金额,摘要"
    parting = "(万元),,,,," if form == "unit" else "甲,乙,丙,丁,戊,己"
    lost = [*LINES[:3], *([] if form == "two members" else [GAINED]), parting, LINES[3]]
    lost = {"corrected": LINES, "zero": [*LINES[:3], GAINED, LINES[3].replace("400.00", "0.00")]}.get(form, lost)
    name, data = "statement.csv", ("\n".join([head, *lost]) + "\n").encode()
    if form == "two members":
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr("a.csv", data)
            archive.writestr("b.csv", "\n".join([head, LINES[0].replace("2024", "2025"), GAINED]) + "\n")
        name, data = "statement.zip", packed.getvalue()
    case = int(make_case())
    with monkeypatch.context() as older:
        if form == "unit":
            # The old reader predates both checks. Since v5 the unit reader
            # alone would already hold the fourth payment in our setup.
            from app import unit_statement_reading
            older.setattr(unit_statement_reading, "version", lambda: 4)
        older.setattr(table_import, "_second_parts", lambda *args, card_header=None: ({}, set(), {}))
        older.setattr("app.unit_captions.of_row", lambda *args: {})  # Nor did the older program read a unit beside a table.
        former, read_as = table_import._money, {"corrected": {"400.00": (Decimal("350.00"), None)}, "zero": {"0.00": (Decimal("400.00"), None)}}.get(form, {})
        read_as = {**read_as, "50.00": (None, "invalid_amount")}
        older.setattr(table_import, "_money", lambda value, *rest: read_as.get(str(value)) or former(value, *rest))
        load(client, case, data, name)
    before = facts(database, case)
    assert len(before["flows"]) == (5 if form == "two members" else 4)
    if form == "unit":
        assert sorted(Decimal(row["amount"]) for row in before["flows"]) == [100, 200, 300, 400]
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    upgrade_reread.run_pending()
    after, state = facts(database, case), status(client, case)
    if form == "corrected":
        assert len(after["flows"]) == 4 and after["flows"] != before["flows"] and not state["needs_review"]
    else:
        assert after["flows"] == before["flows"] and after["flow_sources"] == before["flow_sources"]
        # A unit between the payments now holds every row: nothing of the new reading counts, and the user is asked for it.
        assert [item["reason"] for item in state["needs_review"]] == ["reread_needs_review" if form == "unit" else "reread_loses_payments"]


@pytest.mark.parametrize("balance", ["runs", "own", "breaks", "none"])
@pytest.mark.parametrize("after", [2, 3, 5])
@pytest.mark.parametrize("payers, takers", [("many", "one"), ("one", "one"), ("one", "many"), ("many", "many")])
def test_accounts_that_change_on_the_way_are_no_sign_of_another_table(payers, takers, after, balance):
    """A first payer with several parties, then others who pay into one collecting account, and the like."""
    lines, left = [], Decimal(5000)
    for n, (amount, way) in enumerate(MOVES):
        own = OWN if n < after else LATER if payers == "one" else f"62009900000001{n:05d}"
        other = f"60009900000000{n if n < after or takers == 'many' else 77:05d}"
        if balance == "breaks" and n == 4 or balance == "own" and n == after:
            left += 90000
        left += Decimal(amount) * (1 if way == "进" else -1)
        lines.append([own, f"2024-03-{n + 5:02d} 09:30:0{n}", amount, way, other, f"虚构{n}公司", "" if balance == "none" else f"{left:.2f}"])
    if balance == "own" and (payers, takers) == ("many", "one"):
        return  # Written just like the other party's own book below this one: it waits (none-accounts above).
    assert read(HEAD, *lines)[0] == [(line[0], line[2]) for line in lines]


@pytest.mark.parametrize("again", [False, True])
@pytest.mark.parametrize("gap", [False, True])
@pytest.mark.parametrize("lines", [
    ["开户日期,账号,户名,账户币种,余额,,", "2020-01-01 09:00:00,SYN-2,甲户,HKD,1000.00,,"], ["账号,账户币种,户名,,,,", "SYN-2,USD,甲户,,,,"], ["账户币种：HKD,,,,,,"],
    ["账户币种,HKD,开户行,虚构银行,账户状态,正常,无"], ["单位：美元,,,,,,"], ["本页小计,,100.00,美元,,,"], ["制表：张三,复核：李四,币种：港币,,,,"], ["甲,乙,金额(美元),丁,戊,己,庚"], ["合计USD,,100.00,,,,"]])
def test_a_currency_named_between_two_parts_is_never_lost(lines, gap, again):
    """Whatever the line is, a heading, a foot or an account's block: no payment counts in CNY by default beside it."""
    table = [HEAD, *ledger(OWN), *([[""] * 7] if gap else []), *(line.split(",") for line in lines), *([HEAD] if again else []), *ledger(OWN, year=2025)]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, table)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert "CNY" not in {row["currency"] for row in plan["rows"]}


@pytest.mark.parametrize("line, foot", [
    *((text, True) for text in ("虚构支行,经办人,复核人,已盖章", "虚构银行城东支行,经办,复核,授权", "虚构营业部,制单,,打印人,柜员", "经办人,张三,复核人,李四,虚构网点", "柜员,授权人,经办人,盖章")),
    *((text, False) for text in ("虚构支行,虚构甲,虚构乙,虚构丙", "柜员,网点,交易日期,发生额", "柜员,交易网点,经办人,复核人", "对方银行,经办人,复核人,柜员", "虚构支行,经办人,复核人,金额(美元)",
                                 "虚构支行,虚构营业部,虚构网点,虚构分行", "支行,经办人,复核人,柜员"))])
def test_a_signature_line_with_the_name_of_a_branch_is_a_page_foot(line, foot):
    table = [HEAD, *ledger(OWN), line.split(","), *ledger(OWN, year=2025)]
    width = max(map(len, table))
    plan = table_import.parse(io.BytesIO("\n".join(",".join([*row, *[""] * (width - len(row))]) for row in table).encode()), suffix=".csv",
                              _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert len(plan["rows"]) == (16 if foot else 8)


@pytest.mark.parametrize("line, counted", [
    ("已冲正,作废,作废,虚构甲,作废,作废", 16), ("作废,作废,作废,作废,作废,作废,作废", 16), ("已撤銷,虚构甲,已撤銷,已撤銷", 16),
    ("作废,虚构甲,虚构乙,虚构丙,虚构丁", 8), ("冲正标志,作废标志,虚构甲,虚构乙", 8), ("作废,作废,作废,数额(美元)", 8)])
def test_a_row_struck_out_over_its_columns_is_no_heading(line, counted):
    assert len(read(HEAD, *ledger(OWN), line.split(","), *ledger(OWN, year=2025))[0]) == counted


def questions(plan):
    return {int(record["source_row"]): json.loads(asked) for record in plan["records"] if (asked := record["details"].get("amount_sign_question"))}


@pytest.mark.parametrize("form", ["words", "none"])
def test_rows_that_wait_as_another_table_ask_once(form):
    head = [UNKNOWN[form]] if UNKNOWN[form] else []
    lines = [HEAD, *ledger(OWN), *head, *ledger(LATER, 7000, swap="money")]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    waits = [record["source_row"] for record in plan["records"] if record["disposition"] == "unresolved"]
    asked = questions(plan)
    assert len(waits) >= len(MOVES) - 1 and len(asked) == 1 and asked.keys() <= set(waits)
    [question] = asked.values()
    assert question["field"] == "status" and "另一张表" in question["reason"]


def test_a_table_that_goes_on_asks_nothing():
    """An account emptied each time beside one that writes nought: every payment of the upload counts (152 rows)."""
    left, rows, sums = Decimal(5000), [], []
    for at in range(36):
        amount = 100 + 37 * at % 800
        left += amount if at % 3 else -amount
        rows.append([OWN, amount, "进" if at % 3 else "出", 11 + at % 7, left])
        sums.append(amount)
    for at in range(58):
        amount = 1000 + 7919 * at % 80000
        rows += [[LATER, 0, "进", 40, 777], [OWN, amount, "进", 11 + at % 7, amount]]
        sums.append(amount)
    lines = [HEAD, *([own, f"2025-{3 + at // 28:02d}-{at % 28 + 1:02d} 09:30:00", f"{amount}.00", way, f"600099000000000{other:04d}", f"虚构{other}公司", f"{balance}.00"]
                     for at, (own, amount, way, other, balance) in enumerate(rows))]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert sorted(int(Decimal(str(row["amount"]))) for row in plan["rows"] if Decimal(str(row["amount"]))) == sorted(sums)
    assert not [record for record in plan["records"] if record["reason_code"] == "ambiguous_region_header"]


@pytest.mark.parametrize("cell", ["六百", "三万", "USD", "美元", "万元", ""])
def test_a_payment_whose_amount_is_in_words_waits_alone(cell):
    """It has its own time: a word in its amount is no unit of the rows below it."""
    lines, at = ledger(OWN), next(at for at, name in enumerate(HEAD) if "金额" in name)
    lines[2] = [*lines[2][:at], cell, *lines[2][at + 1:]]
    assert len(read(HEAD, *lines)[0]) == len(lines) - 1


@pytest.mark.parametrize("unit", ["万元", "美元", "USD"])
def test_a_unit_on_a_line_without_a_payment_still_makes_the_rows_below_wait(unit):
    lines, at = ledger(OWN), next(at for at, name in enumerate(HEAD) if "金额" in name)
    assert len(read(HEAD, *lines[:3], [*[""] * at, unit, *[""] * (len(HEAD) - at - 1)], *lines[3:])[0]) == (0 if unit == "万元" else 3)  # 万元 may speak for the whole table


@pytest.mark.parametrize("line, goes_on", [
    (["户名", "账号", "开户行", "币种"], True), (["账号", OWN, "户名", "虚构甲", "币种", ""], True), (["本页小计", "收入", "5.00", "支出", "10.00"], True),
    (["本页小计", "收入", "5.00", "单位", "万元"], False)])
def test_a_block_s_title_without_values_and_a_plain_sum_hold_nothing(line, goes_on):
    """Without a balance that runs on across the line. Each payment names its own account;
    another unit is asked about."""
    lines, at = ledger(OWN), next(at for at, name in enumerate(HEAD) if "余额" in name)
    lines = [[*row[:at], "", *row[at + 1:]] for row in lines]
    assert len(read(HEAD, *lines[:3], [*line, *[""] * (len(HEAD) - len(line))], *lines[3:])[0]) == (len(lines) if goes_on else 0)


SIGNED = ["账号", "交易时间", "交易金额", "对方账号", "对方户名", "摘要"]


def signed():
    return [[row[0], row[1], ("" if row[3] == "进" else "-") + row[2], row[4], row[5], ""] for row in ledger(OWN)]


@pytest.mark.parametrize("before", [[], [[""] * 6], [["合计", "", "3553.58", "", "", ""]]])
@pytest.mark.parametrize("title", [["账号", "开户日期", "余额", "户名", "状态", ""], ["账号", "销户日期", "可用余额", "户名", "状态", ""], ["账号", "开户日期", "账户余额", "户名", "币种", ""]])
def test_an_overview_of_accounts_below_the_payments_counts_no_balance(title, before):
    overview = [[OWN, "2019-05-06", "5000.00", "虚构甲", "正常", ""], [LATER, "2020-01-02", "70000.00", "虚构甲", "正常", ""]]
    counted, waits = read(SIGNED, *signed(), *before, title, *overview)
    assert [amount for _, amount in counted] == [amount for amount, _ in MOVES] and len(waits) >= 2


@pytest.mark.parametrize("line", [["", "2024-03-31", "单位", "万元", "", "", ""], ["", "2024-03-31", "第1页", "万元", "", "", ""], ["", "2024-03-31", "人民币", "万元", "", "", ""],
                                  ["", "2024-03-31", "", "", "", "单位", "万元"], [f"账号：{OWN}", "", "", "", "客户号10000001", "", "单位：万元"],
                                  ["查询日期20240331", "", "", "", "起止20240101-20240331", "", "单位：万元"], ["账号", LATER, "户名", "虚构乙", "币种", "万元", ""],
                                  ["账号", LATER, "户名", "虚构乙", "币种", "千元", ""]])
def test_a_page_head_or_a_block_with_a_unit_is_no_payment(line):
    rows = ledger(OWN)
    # 单位：万元 in one cell may speak for the whole table: then the rows above it wait too.
    assert read(HEAD, *rows[:3], line, *rows[3:])[0] in ([], worth(OWN)[:3])
    assert read(HEAD, line, *rows)[0] == []


@pytest.mark.parametrize("name", ["入账状态", "其他附注", "某某"])
def test_a_heading_printed_again_with_another_word_for_the_status_goes_on(name):
    head, rows = [*HEAD[:6], "交易状态"], [[*row[:6], ""] for row in ledger(OWN)]
    assert read(head, *rows[:3], [*HEAD[:6], name], *rows[3:])[0] == worth(OWN)


@pytest.mark.parametrize("place", [0, 1, 2, 3])
def test_a_heading_printed_again_without_its_word_for_the_money_holds_the_rows(place):
    again = [*HEAD[:place], "某某", *HEAD[place + 1:]]
    rows = ledger(OWN)
    assert read(HEAD, *rows[:3], again, *rows[3:])[0] == worth(OWN)[:3]


def test_one_movement_of_one_account_says_nothing_of_the_rows_of_others():
    """Money in and out in two columns, many accounts of two rows each: only an account's own rows speak against it."""
    head = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "余额"]
    row = lambda at, own, into, out, left: [f"2024-03-05 09:{at:02d}:00", f"62009900000001{own:05d}", "6000990000000000011", into, out, left]
    first = [row(own, own, "100.00", "", "1000.00") for own in range(5)]
    turned = [row(20 + own, own, "", f"{own + 10}.00", f"{1010 + own}.00") for own in range(1, 5)]
    assert len(read(head, *first, row(10, 0, "5.00", "", "1005.00"), *turned)[0]) == 10


LISTS = {
    "accounts": [[OWN, "2019-05-06", "5000.00", "虚构甲", "正常", ""], [LATER, "2020-01-02", "70000.00", "虚构甲", "正常", ""]],
    "products": [[OWN, "2024-01-06", "10000.00", "虚构理财一号", "持有", ""], [OWN, "2024-02-06", "20000.00", "虚构理财二号", "持有", ""]],
    "balances by the day": [[OWN, f"2024-03-{day}", f"{day}00.00", "", "", ""] for day in (29, 30, 31)],
    "sums by the month": [[OWN, "2024-01-01", "5000.00", "3", "", ""], [OWN, "2024-02-01", "6000.00", "4", "", ""]]}


@pytest.mark.parametrize("before", [[], [[""] * 6], [["本页小计", "", "1.00", "", "", ""]]], ids=["right below", "a blank line", "a sum"])
@pytest.mark.parametrize("name", LISTS)
def test_a_list_of_days_and_figures_below_the_payments_waits(name, before):
    counted, waits = read(SIGNED, *signed(), *before, *LISTS[name])
    assert [amount for _, amount in counted] == [amount for amount, _ in MOVES] and len(waits) >= len(LISTS[name])


def test_payments_booked_by_the_day_go_on():
    every = lambda *below: len(read(SIGNED, *signed(), *below)[0]) - len(MOVES)
    interest = [OWN, "2024-06-21", "1.25", "", "", "结息"]
    assert every(interest) == 1  # One row alone is told by nothing.
    assert every(*[[*row[:1], row[1][:10], *row[2:]] for row in signed()]) == len(MOVES)  # Each names the other party.
    assert every(interest, [OWN, "2024-09-21", "1.26", "", "", "结息"], *signed()) == 2 + len(MOVES)


@pytest.mark.parametrize("place", [1, 2, 3, 4])
def test_a_heading_printed_again_without_its_word_for_the_payer_or_payee_holds_the_rows(place):
    head = ["交易时间", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额"]
    rows = [[f"2024-03-{day:02d} 09:12:33", OWN, "虚构甲", f"60009900000000{day:05d}", f"虚构{day}", f"{day}.50"] for day in range(1, 9)]
    counted = read(head, *rows)[0]
    assert len(counted) == 8 and read(head, *rows[:3], head, *rows[3:])[0] == counted
    assert read(head, *rows[:3], [*head[:place], "某某", *head[place + 1:]], *rows[3:])[0] == counted[:3]


@pytest.mark.parametrize("name", ["交易状态", "入账状态", "处理结果"])
@pytest.mark.parametrize("word", ["撤销", "已冲正", "处理中"])
def test_a_heading_printed_again_without_its_word_for_the_status_holds_a_new_word_there(name, word):
    head, rows = [*HEAD[:6], name], [[*row[:6], "成功"] for row in ledger(OWN)]
    again = [*HEAD[:6], "某某"]
    assert read(head, *rows[:3], again, *rows[3:])[0] == worth(OWN)
    odd, blank = [*rows[5][:6], word], [*rows[4][:6], ""]
    assert read(head, *rows[:3], again, rows[3], blank, odd, *rows[6:])[0] == worth(OWN)[:5] + worth(OWN)[6:]
    # A word that stands above on a payment which did not count is no proof either; a third heading changes nothing.
    held = [*rows[1][:6], word]
    below = read(head, rows[0], held, rows[2], again, rows[3], rows[4], again, odd, *rows[6:])[0]
    assert below[-len(worth(OWN)[6:]):] == worth(OWN)[6:] and len(below) - len(read(head, rows[0], held, rows[2])[0]) == len(worth(OWN)) - 4


def test_a_block_that_states_the_second_account_in_full_starts_its_rows():
    head = [name for name in HEAD if name != "本方账号"]
    bare = lambda own: [[cell for name, cell in zip(HEAD, row) if name != "本方账号"] for row in ledger(own)]
    for rest in (("户名", "虚构甲"), ("户名", "虚构甲", "币种", "人民币"), ("户名", "虚构甲", "账户类型", "活期")):
        found = read(["账号", OWN, *rest], head, *bare(OWN), ["账号", LATER, *rest], *bare(LATER))[0]
        assert len(found) == 2 * len(ledger(OWN)), rest
    # A unit in the block is not passed over: it may speak for the whole table, so all rows ask.
    assert len(read(["账号", OWN], head, *bare(OWN), ["账号", LATER, "户名", "虚构甲", "单位", "万元"], *bare(LATER))[0]) == 0


@pytest.mark.parametrize("figure,clock", [("090000", "09:00:00"), ("90000", "09:00:00"), ("000000", "00:00:00"), ("990000", "00:00:00")])
def test_one_clock_on_every_day_is_the_time_its_heading_names(figure, clock):
    head = ["账号", "交易日期", "交易时间", *HEAD[2:]]
    raw = "\n".join(",".join(line) for line in [head, *([row[0], row[1][:10], figure, *row[2:]] for row in ledger(OWN))]).encode()
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert [str(row["trade_time"]) for row in plan["rows"]] == [f"2024-03-{at + 5:02d} {clock}" for at in range(8)]


def test_an_order_amount_beside_a_zero_lets_the_zero_pass_unless_the_balance_moves():
    rows = ledger(OWN)
    nought = [OWN, "2024-03-07 12:00:00", "0.00", "出", "", "", rows[2][-1], "12.00"]
    head = [*HEAD, "订单金额"]
    assert read(head, *rows_with(rows[:3]), nought, *rows_with(rows[3:])) == (worth(OWN), {})
    # The balance of the row itself falls by the sum of the order: the zero is no zero.
    moved = [[*row[:6], f"{Decimal(row[6]) - 12:.2f}"] for row in rows[3:]]
    found = read(head, *rows_with(rows[:3]), [*nought[:6], f"{Decimal(rows[2][-1]) - 12:.2f}", "12.00"], *rows_with(moved))
    assert found[0] == worth(OWN) and list(found[1]) == [5]


def rows_with(rows):
    return [[*row, ""] for row in rows]
