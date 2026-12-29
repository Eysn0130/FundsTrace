"""Whose account a payment stands on, and with whom: the own and the other party's columns (table-structure-reading-v25)."""
import csv
import io
import json

import pytest

from app import account_keys, table_import, table_status

OWN = "6200990000000000001"
A, B = "6000990000000000011", "6000990000000000012"


def read(headings, rows):
    """One in, one out, and so on: every row's own fixed cells, then the cells under ``headings``."""
    out = io.StringIO()
    csv.writer(out).writerows([["交易时间", "交易金额", "借贷标志", *headings], *(
        [f"2024-03-{number + 1:02d} 09:30:05", f"{100 + number}.25", "贷" if number % 2 == 0 else "借", *cells]
        for number, cells in enumerate(rows))])
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True,
                              _source_name="a.csv", _amount_sign=True)
    assert plan["stats"]["reason_counts"] == {"transaction_valid": len(rows)}
    return plan


def ends(plan):
    """(own account, the other party's account, the other party's name) of every row."""
    found = []
    for number, row in enumerate(plan["rows"]):
        own, other = ("payee", "payer") if number % 2 == 0 else ("payer", "payee")
        assert row[own + "_account"] == row["self_account"]
        found.append((row["self_account"], row[other + "_account"], row[other + "_name"]))
    return found


def questions(plan):
    return [json.loads(record["details"].get("party_account_question") or "null") for record in plan["records"]]


@pytest.mark.parametrize("headings", [["账号", "主账号"], ["主账号", "账号"]])
def test_the_account_leads_the_main_account_it_belongs_to(headings):
    cells = {"账号": OWN, "主账号": "1100990000000000077"}
    plan = read([*headings, "对方账号"], [[*(cells[name] for name in headings), A], [*(cells[name] for name in headings), B]])
    assert ends(plan) == [(OWN, A, ""), (OWN, B, "")]
    # The other number is not hidden: the row keeps the mark that it writes one.
    assert all("主账号" in record["details"]["identity_conflict"] for record in plan["records"])


def test_a_main_account_alone_is_the_own_account_and_fills_a_blank():
    assert ends(read(["主账号", "对方账号"], [[OWN, A], [OWN, B]])) == [(OWN, A, ""), (OWN, B, "")]
    assert ends(read(["账号", "主账号", "对方账号"], [[OWN, OWN, A], ["", OWN, B]])) == [(OWN, A, ""), (OWN, B, "")]


@pytest.mark.parametrize("heading", ["客户账号", "查询账号"])
def test_the_ranked_own_columns_stay_as_ruled(heading):
    # Ruling of 2026-12-10 (identity-column-complement-v2).
    plan = read(["账号", heading, "对方账号"], [["1100990000000000077", OWN, A]] * 2)
    assert {own for own, *_rest in ends(plan)} == {OWN}


def test_a_name_beside_a_number_leaves_the_number_the_account():
    plan = read(["账户", "卡号", "对方账户", "对方卡号"], [["虚构本方", OWN, "虚构甲", A], ["虚构本方", OWN, "虚构乙", B]])
    assert ends(plan) == [(OWN, A, "虚构甲"), (OWN, B, "虚构乙")]
    assert plan["rows"][0]["payee_name"] == "虚构本方"


def test_a_name_alone_stays_in_the_field_its_heading_names():
    assert ends(read(["账号", "对方账户"], [[OWN, "虚构甲"], [OWN, "虚构乙"]])) == [(OWN, "虚构甲", ""), (OWN, "虚构乙", "")]
    assert ends(read(["账户", "对方账号"], [["虚构本方", A]]))[0][0] == "虚构本方"


@pytest.mark.parametrize("written,kept", [
    ("6200990000000000001.0", "6200990000000000001"),  # no floating point holds it: every digit was written
    ("620099000000001.00", "620099000000001"),
    ("6200990000000011.0", "6200990000000011"),
    ("6200990000000010.0", "6.20099000000001E+15"),  # a workbook drops the 16th digit to 0
    ("6200990000000000000.0", "6.20099000000000E+18"),  # what a floating point leaves of nineteen
    ("6200990000000000001.5", "6200990000000000001.5"),
    ("6.20099E+18", "6.20099E+18"),
])
def test_a_number_written_as_a_decimal(written, kept):
    assert ends(read(["账号", "对方账号"], [[written, A]])) == [(kept, A, "")]
    assert ends(read(["账号", "对方账号"], [[A, written]])) == [(A, kept, "")]


def test_the_key_of_a_decimal_is_its_whole_number_only_where_no_digit_is_lost():
    assert account_keys.spelling_key("6200990000000000001.0") == account_keys.spelling_key("6200990000000000001")
    for apart in ("6200990000000000001.5", "6200990000000000000.0", "6200990000000010.0", "12.0"):
        assert account_keys.spelling_key(apart) is None
    assert account_keys.spelling_key("6200.9900.0000.0000.001") == "6200990000000000001"


@pytest.mark.parametrize("heading", ["对手账/卡号", "对方账/卡号", "交易对方账/卡号", "交易对方账卡号（对手方账号）", "通用对方客户账号"])
def test_the_other_account_under_the_headings_of_the_templates(heading):
    assert ends(read(["账号", heading, "对方户名"], [[OWN, A, "虚构甲"], [OWN, B, "虚构乙"]])) == [(OWN, A, "虚构甲"), (OWN, B, "虚构乙")]


def test_a_joint_heading_beside_another_party_number_is_not_chosen():
    plan = read(["账号", "对手账/卡号", "对方账号"], [[OWN, "6000990000000000099", A], [OWN, "6000990000000000098", B]])
    assert [other for _own, other, _name in ends(plan)] == [A, B]


@pytest.mark.parametrize("payer,payee", [("转出户名", "转入户名"), ("转出方名称", "转入方名称")])
def test_the_names_beside_the_two_ends(payer, payee):
    plan = read(["账号", "转出账号", payer, "转入账号", payee], [[OWN, A, "虚构甲", OWN, "虚构本方"], [OWN, OWN, "虚构本方", B, "虚构乙"]])
    assert ends(plan) == [(OWN, A, "虚构甲"), (OWN, B, "虚构乙")]


def test_the_real_payer_and_payee():
    headings = ["账号", "真实付款人账号", "真实付款人账户名称", "真实收款人账号", "真实收款人账户名称"]
    plan = read(headings, [[OWN, A, "虚构甲", OWN, "虚构本方"], [OWN, OWN, "虚构本方", B, "虚构乙"]])
    assert ends(plan) == [(OWN, A, "虚构甲"), (OWN, B, "虚构乙")]
    # Beside the statement's own column for the other party they are a further fact, not a second one.
    plan = read(["账号", "对方账号", "真实收款人账号"], [[OWN, A, "6000990000000000099"]] * 2)
    assert [other for _own, other, _name in ends(plan)] == [A, A]


@pytest.mark.parametrize("heading", ["对方", "对手"])
def test_a_bare_party_heading_is_told_by_its_cells(heading):
    assert ends(read(["账号", heading], [[OWN, A], [OWN, ""], [OWN, B]])) == [(OWN, A, ""), (OWN, "", ""), (OWN, B, "")]
    named = read(["账号", "对方账号", heading], [[OWN, A, "虚构甲"], [OWN, B, "虚构乙3号店"]])
    assert ends(named) == [(OWN, A, "虚构甲"), (OWN, B, "虚构乙3号店")]


def test_a_bare_party_heading_with_numbers_and_names_is_left_open_on_its_rows():
    plan = read(["账号", "对方"], [[OWN, A], [OWN, "虚构乙"], [OWN, "-"], [OWN, ""]])
    assert ends(plan) == [(OWN, "", "")] * 4
    asked = questions(plan)
    assert [bool(question) for question in asked] == [True, True, False, False]
    assert asked[0]["cells"] == [{"role": "party", "column": 5, "heading": "对方", "raw": A}]


def test_the_former_reading_is_kept_for_what_was_read_by_it():
    from app import table_structure_reading

    raw = f"交易时间,交易金额,借贷标志,账号,主账号,对方\n2024-03-01 09:30:05,100.25,贷,{OWN}.0,1100990000000000077,虚构甲\n".encode()
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=24, _source_name="a.csv", _amount_sign=True)
    assert table_structure_reading.VERSION >= 25 and plan["rows"][0]["self_account"] == "1100990000000000077"
    assert plan["rows"][0]["payer_name"] == ""


@pytest.mark.parametrize("text,asked", [("F", True), ("e", True), ("S", False), ("", False)])
def test_a_bare_letter_in_the_record_status_is_asked_about_and_counted(text, asked):
    plan = read(["账号", "对方账号", "记录状态"], [[OWN, A, "S"], [OWN, B, text]])
    assert ("amount_sign_question" in plan["records"][1]["details"]) is asked
    assert not table_status.record_letter("账户状态", text)


@pytest.mark.parametrize("places", [14, 15, 16, None])
def test_a_decimal_of_a_floating_point_number_is_never_called_whole(places):
    """However the program wrote what was left of the number: its first 15, 16 or 17 figures or the shortest form."""
    from decimal import Decimal
    import random

    draw = random.Random(7)
    for size in (17, 18, 19) * 300:
        number = draw.randrange(10 ** (size - 1), 9 * 10 ** (size - 1))
        left = int(Decimal(repr(float(number)) if places is None else format(float(number), f".{places}e")))
        digits, whole = account_keys.without_decimals(f"{left}.0")
        assert not whole or int(digits) == number
    assert account_keys.without_decimals("6200990000000000001.0") == ("6200990000000000001", True)


def test_two_accounts_cut_to_one_decimal_are_no_whole_account():
    assert {own for own, *_rest in ends(read(["账号", "对方账号"], [["6212261234567890000.0", A]] * 2))} == {"6.21226123456789E+18"}


def test_a_short_number_beside_the_main_account_joins_no_two_customers():
    other = "6200990000000000002"
    plan = read(["主账号", "账号", "对方账号"], [[OWN, "001", A], [other, "001", B]])
    assert [own for own, *_rest in ends(plan)] == [OWN, other]
    # Nor does a longer one that stands beside two main accounts.
    plan = read(["主账号", "账号", "对方账号"], [[OWN, "1000000001", A], [other, "1000000001", B]])
    assert [own for own, *_rest in ends(plan)] == [OWN, other]


@pytest.mark.parametrize("cell", ["-", "无", ""])
def test_a_total_line_or_a_cell_that_states_nothing_moves_no_statement_to_the_main_account(cell):
    main = "1100990000000000077"
    lines = [f"2024-03-01 09:30:05,100.25,贷,{OWN},{main},{A}", f"2024-03-02 09:30:05,40.00,借,{OWN},{main},{B}", f",140.25,,合计,,{cell}"]
    plan = packed(lines, "交易时间,交易金额,借贷标志,账号,主账号,对方账号")
    assert [row["self_account"] for row in plan["rows"]] == [OWN, OWN]
    for total in ("合计", "共2笔", "Page 1"):
        plan = packed([*lines[:2], f"2024-03-31,140.25,,{total},,{cell}"], "交易时间,交易金额,借贷标志,账号,主账号,对方账号")
        assert {row["self_account"] for row in plan["rows"]} == {OWN}
    plan = read(["账号", "主账号", "对方账号"], [[OWN, main, A], [cell, main, B], [OWN, main, A]])
    assert [own for own, *_rest in ends(plan)] == [OWN, main, OWN]


def test_a_main_account_that_differs_elsewhere_fills_no_blank_without_a_mark():
    plan = read(["账号", "主账号", "对方账号"], [[OWN, "1100990000000000077", A], ["", "1100990000000000077", B]])
    assert [own for own, *_rest in ends(plan)] == [OWN, "1100990000000000077"]
    assert "主账号" in plan["records"][1]["details"]["identity_conflict"]


@pytest.mark.parametrize("first, second", [(A + ".0", B + ".0"), ("NRA6000990000000011", "NRA6000990000000012")])
def test_a_bare_party_number_in_any_spelling_is_the_account(first, second):
    assert ends(read(["账号", "对方"], [[OWN, first], [OWN, second]])) == [
        (OWN, first.removesuffix(".0"), ""), (OWN, second.removesuffix(".0"), "")]


def test_a_number_and_a_name_in_one_cell_are_neither():
    plan = read(["账号", "对方"], [[OWN, A + " 虚构甲"], [OWN, B + " 虚构乙"]])
    assert ends(plan) == [(OWN, "", ""), (OWN, "", "")] and all(questions(plan))


def test_what_a_bare_party_column_says_beside_another_is_asked_where_the_row_says_it_nowhere():
    plan = read(["账号", "对方户名", "对方"], [[OWN, "虚构甲", A], [OWN, "虚构乙", "虚构乙"]])
    assert [bool(question) for question in questions(plan)] == [True, False]
    plan = read(["账号", "对方账号", "对方"], [[OWN, A, A], [OWN, "", B]])
    assert [bool(question) for question in questions(plan)] == [False, True] and "空着" in questions(plan)[1]["reason"]
    plan = read(["账号", "对方账号", "对方户名", "对方"], [[OWN, A, "虚构甲", A + ".0"], [OWN, B, "虚构乙", "虚*乙"]])
    assert questions(plan) == [None, None]
    plan = read(["账号", "对方账号", "对方户名", "对方"], [[OWN, A, "虚构甲", B], [OWN, B, "虚构乙", "虚构乙"]])
    assert [bool(question) for question in questions(plan)] == [True, False] and "不同" in questions(plan)[0]["reason"]


def test_a_name_with_a_few_figures_stays_a_name():
    names = ["虚构甲", "虚构超市100123店", "虚构物业 2024-03"]
    assert ends(read(["账号", "对方"], [[OWN, name] for name in names])) == [(OWN, "", name) for name in names]


def packed(rows, headings="交易日期,交易时间,交易金额,借贷标志,账号,对方"):
    return table_import.parse(io.BytesIO("\n".join([headings, *rows]).encode()), suffix=".csv", _structure_reading=True,
                              _source_name="a.csv", _amount_sign=True)


def test_a_bare_party_is_judged_on_rows_with_a_packed_clock_too():
    rows = [f"2024-05-0{day} 09300{day + 4}000,10.25,贷,{OWN},{party}" for day, party in ((1, A), (2, B))]
    plan = packed(rows, "交易时间,交易金额,借贷标志,账号,对方")
    assert [(row["payer_account"], str(row["trade_time"])[11:]) for row in plan["rows"]] == [(A, "09:30:05"), (B, "09:30:06")]


@pytest.mark.parametrize("cells", [
    ["2024-01-05,05012024", "2024-01-06,06012024"], ["2024-01-05,01052024", "2024-01-06,01062024"], ["2024-01-05,05012024"],
    ["2024-01-05,01050930", "2024-01-06,01061402"], ["2024-02-05,05093005", "2024-02-06,06140205"],
    ["2024-02-05,12345678", "2024-02-06,13000500"], ["2024-02-05,100000001", "2024-02-06,100000002"], ["2024-02-05,0.12500", "2024-02-06,0.5"]])
def test_figures_that_may_be_no_clock_leave_the_row_its_day(cells):
    plan = packed([f"{cell},10.25,贷,{OWN},{A}" for cell in cells])
    assert plan["stats"]["accepted"] == len(cells)
    assert [str(row["trade_time"])[11:] for row in plan["rows"]] == ["00:00:00"] * len(cells)


def test_eight_figures_that_can_only_be_clocks_are_read():
    plan = packed([f"2024-02-05,09300500,10.25,贷,{OWN},{A}", f"2024-02-06,14024012,10.25,贷,{OWN},{A}"])
    assert [str(row["trade_time"])[11:] for row in plan["rows"]] == ["09:30:05", "14:02:40"]


@pytest.mark.parametrize("headings, cells", [("记账日期,交易时间", "2024-01-05,5"), ("记账日期,交易时间", "2024-01-05,25:61"), ("记账日期,交易时间", "2024-01-05,不详"),
                                             ("记账时间,柜员", "2024-01-05 093005000,1"), ("记账时间,柜员", "2024-01-05 09：30：05,1"), ("记账时间,柜员", "2024-01-05  09:30:05,1")])
def test_a_posting_day_counts_whatever_clock_stands_with_it(headings, cells):
    plan = packed([f"{cells},10.25,贷,{OWN},{A}"], headings + ",交易金额,借贷标志,账号,对方账号")
    assert plan["stats"]["reason_counts"] == {"transaction_valid": 1}
    assert str(plan["rows"][0]["trade_time"]) == "2024-01-05 00:00:00"


@pytest.mark.parametrize("cell", ["202401042330", "20240104 930", "0104233000", "2024.01.04 5", "2024010423", "240104233000"])
def test_a_transaction_time_that_may_write_its_own_day_never_takes_the_posting_day(cell):
    plan = packed([f"2024-01-05,{cell},10.25,贷,{OWN},{A}"], "记账日期,交易时间,交易金额,借贷标志,账号,对方账号")
    assert [str(row["trade_time"])[:10] for row in plan["rows"]] in ([], ["2024-01-04"])
    assert plan["stats"]["accepted"] + plan["stats"]["unresolved"] == 1


@pytest.mark.parametrize("cell", ["240104", "45295", "0104", "5"])
def test_figures_under_a_transaction_date_never_take_the_posting_day(cell):
    plan = packed([f"2024-01-05,{cell},10.25,贷,{OWN},{A}"], "记账日期,交易日期,交易金额,借贷标志,账号,对方账号")
    assert [str(row["trade_time"])[:10] for row in plan["rows"]] in ([], ["2024-01-04"])


@pytest.mark.parametrize("cell, counted", [("240104", 0), ("45295", 0), ("45230.0", 0), ("45605.974190", 0), ("45605.974", 0), ("5", 1), ("25:61", 1), ("不详", 1), ("233000", 1)])
def test_only_what_can_be_no_day_takes_the_posting_day(cell, counted):
    plan = packed([f"2024-01-05,{cell},10.25,贷,{OWN},{A}"], "记账日期,交易时间,交易金额,借贷标志,账号,对方账号")
    assert [str(row["trade_time"])[:10] for row in plan["rows"]] == ["2024-01-05"] * counted


def test_a_later_posting_day_hides_no_month_and_day_in_front_of_a_clock():
    heads = "交易日期,记账日期,交易时间,交易金额,借贷标志,账号,对方账号"
    plan = packed([f"2024-01-05,2024-01-05,01050930,10.25,贷,{OWN},{A}", f"2024-01-06,2024-01-07,01061402,20.25,贷,{OWN},{A}"], heads)
    assert [str(row["trade_time"])[-8:] for row in plan["rows"]] == ["00:00:00"] * 2
    plan = packed([f"2024-01-05,2024-01-05,09300500,10.25,贷,{OWN},{A}", f"2024-01-06,2024-01-07,14024012,20.25,贷,{OWN},{A}"], heads)
    assert [str(row["trade_time"])[-8:] for row in plan["rows"]] == ["09:30:05", "14:02:40"]


def test_a_packed_clock_behind_its_own_day_is_read():
    plan = packed([f"2024-01-05 09300500,10.25,贷,{OWN},{A}", f"2024-01-06 14024012,20.25,贷,{OWN},{A}"], "交易时间,交易金额,借贷标志,账号,对方账号")
    assert [str(row["trade_time"]) for row in plan["rows"]] == ["2024-01-05 09:30:05", "2024-01-06 14:02:40"]


@pytest.mark.parametrize("short", ["001", "活期001", "子账户1", "人民币0001"])
def test_a_short_number_with_a_word_in_front_joins_no_two_customers(short):
    plan = read(["主账号", "账号", "对方账号"], [[OWN, short, A], ["6200990000000000002", short, B]])
    assert [own for own, *_rest in ends(plan)] == [OWN, "6200990000000000002"]


@pytest.mark.parametrize("heading", ["交易时间", "交易日期"])
@pytest.mark.parametrize("cell", ["0104 23:30", "01.04 23:30", "240104 23:30", "04 23:30", "1.4 9:30", "2024:01:04"])
def test_a_day_in_front_of_a_clock_never_takes_the_posting_day(heading, cell):
    plan = packed([f"2024-01-05,{cell},10.25,贷,{OWN},{A}"], f"记账日期,{heading},交易金额,借贷标志,账号,对方账号")
    assert [str(row["trade_time"])[:10] for row in plan["rows"]] in ([], ["2024-01-04"])


@pytest.mark.parametrize("cell", ["25:61", "23:30", "09 : 30", "99:99:99"])
def test_a_clock_alone_takes_the_posting_day(cell):
    plan = packed([f"2024-01-05,{cell},10.25,贷,{OWN},{A}"], "记账日期,交易时间,交易金额,借贷标志,账号,对方账号")
    assert [str(row["trade_time"])[:10] for row in plan["rows"]] == ["2024-01-05"]


@pytest.mark.parametrize("last", ["-,合计,-,2024-03-31,140.25,-", "1100990000000000077,小计,,2024-03-31,140.25,", "合计,合计,,2024-03-31,140.25,",
                                  *(f"1100990000000000077,{text},,2024-03-31,140.25," for text in ("共2笔", "Total", "期末余额", "承前页", "截至2024-03-31"))])
def test_a_dated_total_beside_the_main_account_changes_no_own_account(client, make_case, last):
    raw = ("主账号,账号,对方账号,交易时间,交易金额,借贷标志\n1100990000000000077,6200990000000000001,6000990000000000011,2024-03-01 09:30:05,100.00,借\n"
           f"1100990000000000077,6200990000000000001,6000990000000000012,2024-03-02 10:30:05,40.25,借\n{last}\n")
    from test_import_balance_rule import preview

    view = preview(client, make_case(), raw.encode())
    assert {item["self_account"] for item in view["preview"] if item["amount"] in ("100.00", "40.25")} == {"6200990000000000001"}


@pytest.mark.parametrize("text, spells", [("1109", True), ("1107", True), ("1106", False), ("1110", True), ("1111", False), ("091124", True), ("241109", True),
                                          ("11092322", True), ("11099999", False), ("093005", False), ("09:30", False),
                                          ("091124.0", True), ("91124", True), ("110924", True), ("１１０９", True), ("0930", False), ("1101", False), ("241102", True)])
def test_figures_that_write_the_posting_day_are_no_clock(text, spells):
    from datetime import datetime

    assert bool(table_import._spells_day(text, datetime(2024, 11, 10))) is spells


def own_accounts(client, case, rows, heads):
    from test_import_balance_rule import preview

    return {item["self_account"] for item in preview(client, case, (heads + "\n" + "\n".join(rows) + "\n").encode())["preview"] if item["amount"] in ("100.25", "40.00")}


@pytest.mark.parametrize("short", ["001", "活期001"])
@pytest.mark.parametrize("party", ["", "-"])
def test_two_customers_stay_apart_where_nobody_fills_the_other_party(client, make_case, short, party):
    rows = [f"6200990000000000001,{short},{party},2024-03-01 09:30:05,,100.25,利息", f"6200990000000000002,{short},{party},2024-03-02 09:30:05,40.00,,取现"]
    assert own_accounts(client, make_case(), rows, "主账号,账号,对方账号,交易时间,借方金额,贷方金额,摘要") == {"6200990000000000001", "6200990000000000002"}


@pytest.mark.parametrize("total", ["共2笔", "Total", "期末余额", "Page 1", "截至2024-03-31"])
def test_a_dated_total_without_a_party_or_flag_column_changes_no_own_account(client, make_case, total):
    rows = ["1100990000000000077,6200990000000000001,2024-03-01 09:30:05,,100.25,利息", "1100990000000000077,6200990000000000001,2024-03-02 09:30:05,40.00,,取现",
            f"1100990000000000077,{total},2024-03-31,40.00,100.25,"]
    assert "6200990000000000001" in own_accounts(client, make_case(), rows, "主账号,账号,交易时间,借方金额,贷方金额,摘要")
    assert "1100990000000000077" not in own_accounts(client, make_case("more"), rows, "主账号,账号,交易时间,借方金额,贷方金额,摘要")
