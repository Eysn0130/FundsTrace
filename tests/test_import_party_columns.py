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


@pytest.mark.parametrize("first, second", [(A + ".0", B + ".0"), ("NRA6000990000000011", "NRA6000990000000012")])
def test_a_bare_party_number_in_any_spelling_is_the_account(first, second):
    assert ends(read(["账号", "对方"], [[OWN, first], [OWN, second]])) == [
        (OWN, first.removesuffix(".0"), ""), (OWN, second.removesuffix(".0"), "")]


def test_two_numbers_and_a_name_in_one_cell_are_asked():
    plan = read(["账号", "对方"], [[OWN, f"{A} {B} 虚构甲"], [OWN, B + " 虚构乙"]])
    # The cell that can't be split stays whole as the name; the other gives its two parts.
    assert ends(plan) == [(OWN, "", f"{A} {B} 虚构甲"), (OWN, B, "虚构乙")]
    assert [bool(question) for question in questions(plan)] == [True, False]


@pytest.mark.parametrize("cell", ["{} CNY 虚构甲", "{}CNY 虚构甲", "ACC{} 虚构甲", "ACC {} 虚构甲", "账号{} 户名虚构甲", "户名 虚构甲 账号 {}", "Account No. {} 虚构甲"])
def test_a_label_without_a_colon_or_a_currency_is_no_part_of_the_name(cell):
    plan = read(["账号", "对方"], [[OWN, cell.format(A)], [OWN, cell.format(B)]])
    assert ends(plan) == [(OWN, A, "虚构甲"), (OWN, B, "虚构甲")] and not any(questions(plan))


@pytest.mark.parametrize("cell", ["{}-1 虚构甲", "{} 虚构甲 13800000001", "NRA{} 虚构甲", "{} 01 虚构甲"])
def test_a_cell_that_cannot_be_split_stays_whole_as_the_name_and_asks(cell):
    plan = read(["账号", "对方"], [[OWN, cell.format(A)], [OWN, B + " 虚构乙"], [OWN, "虚构丙"], [OWN, ""]])
    assert ends(plan) == [(OWN, "", cell.format(A)), (OWN, B, "虚构乙"), (OWN, "", "虚构丙"), (OWN, "", "")]
    assert [bool(question) for question in questions(plan)] == [True, False, False, False]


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


@pytest.mark.parametrize("heading", ["交易时间", "交易日期"])
@pytest.mark.parametrize("cell", ["0104 23:30", "01.04 23:30", "240104 23:30", "04 23:30", "1.4 9:30", "2024:01:04"])
def test_a_day_in_front_of_a_clock_never_takes_the_posting_day(heading, cell):
    plan = packed([f"2024-01-05,{cell},10.25,贷,{OWN},{A}"], f"记账日期,{heading},交易金额,借贷标志,账号,对方账号")
    assert [str(row["trade_time"])[:10] for row in plan["rows"]] in ([], ["2024-01-04"])


@pytest.mark.parametrize("cell", ["25:61", "23:30", "09 : 30", "99:99:99"])
def test_a_clock_alone_takes_the_posting_day(cell):
    plan = packed([f"2024-01-05,{cell},10.25,贷,{OWN},{A}"], "记账日期,交易时间,交易金额,借贷标志,账号,对方账号")
    assert [str(row["trade_time"])[:10] for row in plan["rows"]] == ["2024-01-05"]


@pytest.mark.parametrize("text, spells", [("1109", True), ("1107", True), ("1106", False), ("1110", True), ("1111", False), ("091124", True), ("241109", True),
                                          ("11092322", True), ("11099999", False), ("093005", False), ("09:30", False),
                                          ("091124.0", True), ("91124", True), ("110924", True), ("１１０９", True), ("0930", False), ("1101", False), ("241102", True)])
def test_figures_that_write_the_posting_day_are_no_clock(text, spells):
    from datetime import datetime

    assert bool(table_import._spells_day(text, datetime(2024, 11, 10))) is spells


MAIN = "1100990000000000077"


def apart(headings, rows):
    return packed([",".join([f"2024-03-{n:02d} 09:30:05", f"{100 + n}.25", "贷", *cells]) for n, cells in enumerate(rows, 1)],
                  ",".join(["交易时间,交易金额,借贷标志", *headings, "对方账号"]))


OTHER_MAIN = "1100990000000000088"
SHORT = "000000001"


@pytest.mark.parametrize("headings", [["账号", "主账号"], ["主账号", "账号"]])
def test_a_whole_account_under_one_main_account_leads(headings):
    cells = {"账号": OWN, "主账号": MAIN}
    plan = apart(headings, [[*(cells[name] for name in headings), party] for party in (A, B)])
    assert [row["self_account"] for row in plan["rows"]] == [OWN, OWN]
    assert plan["stats"]["reason_counts"] == {"transaction_valid": 2}


@pytest.mark.parametrize("headings", [["账号", "主账号"], ["主账号", "账号"]])
@pytest.mark.parametrize("own", [SHORT, "1000000001", "001", "活期001", "现金", "6.20099E+18", "000000000001", "620099******0001"])
def test_a_short_or_damaged_account_beside_a_main_account_waits(headings, own):
    # Two customers may stand under it.
    cells = {"账号": own, "主账号": MAIN}
    plan = apart(headings, [[*(cells[name] for name in headings), party] for party in (A, B)])
    assert not plan["rows"] and plan["stats"]["reason_counts"] == {"conflicting_field": 2}


def test_an_account_under_two_main_accounts_waits_and_the_others_count():
    plan = apart(["账号", "主账号"], [[OWN, MAIN, A], [OWN, OTHER_MAIN, B], ["6200990000000000002", MAIN, A], [OWN, "", B]])
    assert [row["self_account"] for row in plan["rows"]] == ["6200990000000000002"]
    assert plan["stats"]["reason_counts"] == {"conflicting_field": 3, "transaction_valid": 1}


def test_a_short_account_waits_also_where_its_main_account_is_blank():
    plan = apart(["主账号", "账号"], [[MAIN, "001", A], ["", "001", B], [MAIN, OWN, A], ["", OWN, B]])
    assert [row["self_account"] for row in plan["rows"]] == [OWN, OWN] and plan["stats"]["unresolved"] == 2


def test_an_odd_row_waits_alone():
    plan = apart(["账号", "主账号"], [[OWN, MAIN, A], ["", MAIN, B], [OWN, "", A], [OWN, OWN, B], [SHORT, MAIN, A]])
    assert [row["self_account"] for row in plan["rows"]] == [OWN, OWN, OWN]
    assert plan["stats"]["reason_counts"] == {"conflicting_field": 2, "transaction_valid": 3}


@pytest.mark.parametrize("heading, number", [("账号", SHORT), ("主账号", MAIN)])
def test_the_user_says_which_of_the_two_is_the_account(client, make_case, heading, number):
    from test_import_balance_rule import preview

    raw = f"账号,主账号,交易时间,交易金额,借贷标志,对方账号\n{SHORT},{MAIN},2024-03-01 09:30:05,100.25,贷,{A}\n{SHORT},{MAIN},2024-03-02 09:30:05,40.00,借,{A}\n"
    case = make_case()
    view = preview(client, case, raw.encode())
    assert (view["automatic"], view["table_summary"]["reason_counts"]) == (False, {"conflicting_field": 2})
    again = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                        json={"mode": view["mode"], "mapping": {**view["mapping"], "self_account": heading}})
    assert again.status_code == 200, again.text
    assert {item["self_account"] for item in again.json()["preview"]} == {number}


@pytest.mark.parametrize("headings", ["账号,主账号", "主账号,账号"])
def test_the_preview_names_the_account_that_is_booked_and_takes_the_other_when_chosen(client, make_case, headings):
    from test_import_balance_rule import preview

    cells = ",".join({"账号": OWN, "主账号": MAIN}[name] for name in headings.split(","))
    case = make_case()
    view = preview(client, case, (f"{headings},交易时间,交易金额,借贷标志,对方账号\n" + "".join(
        f"{cells},2024-03-0{n} 09:30:05,{n}0.25,贷,{A}\n" for n in (1, 2, 3))).encode())
    assert view["mapping"]["self_account"] == "账号" and {item["self_account"] for item in view["preview"]} == {OWN}
    again = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                        json={"mode": view["mode"], "mapping": {**view["mapping"], "self_account": "主账号"}})
    assert again.status_code == 200, again.text
    assert {item["self_account"] for item in again.json()["preview"]} == {MAIN}


@pytest.mark.parametrize("cell, said", [
    ("虚构便利365 6000990000000000011", (A, "虚构便利365")), ("虚构商行3-6000990000000000011", (A, "虚构商行3")), ("1 6000990000000000011 虚构甲", None),
    ("虚构甲 110101199001010011", None), ("虚构甲 13800000001", None), ("虚构超市订单202401012345678901", None), ("虚构甲 20240301093005", None),
    ("财付通-虚构超市 1000050001202401011234567890", None), ("6000.9900.0000.0000.011", None),
    # Figures of the name and an account in groups, or one shorter than an account, are never joined.
    *((form.format(number), None) for number in ("60009900", "600099002", "6000 9900 2718", "6000 9900 2718 2818 45")
      for form in ("虚构公司2024 {}", "虚构公司-2024-{}", "虚构酒店1688 {}", "虚构店0021 {}", "0571 {} 虚构甲", "虚构公司310000 {}", "{} 2024虚构公司")
      if " " not in number or "-{}" not in form),
    (f"{A} {B} CNY", None), (A + "-1 CNY", (A + "-1", "")),
    ("虚构公司 911101080000000010", None), ("虚构公司2024 600099002718", ("600099002718", "虚构公司2024"))])
def test_only_figures_that_can_be_an_account_are_taken_beside_a_name(cell, said):
    assert table_import._party_parts(cell) == said
    plan = read(["账号", "对方"], [[OWN, cell], [OWN, "虚构乙"]])
    assert said or not any(char.isdigit() for char in (plan["rows"][0]["payer_account"] + plan["rows"][0]["payee_account"]).replace(OWN, ""))


@pytest.mark.parametrize("cell", ["{0} {1}", "{0}{1}", "{0}({1})", "{0}（{1}）", "{0}/{1}", "{0}-{1}", "{1} {0}", "{1}({0})", "{0}\t{1}", "{0}　{1}"])
@pytest.mark.parametrize("group", [lambda number: number, lambda number: " ".join(number[at:at + 4] for at in range(0, len(number), 4)),
                                   lambda number: "-".join(number[at:at + 4] for at in range(0, len(number), 4))])
def test_a_number_and_a_name_in_one_party_cell_are_both_read(client, make_case, cell, group):
    if cell == "{0}{1}" and group(A) != A:
        # The last group may be the name's own figures (6000 9900 0000 0000 365便利): nothing is taken for an account.
        assert table_import._party_parts(cell.format(group(A), "虚构甲公司2店")) is None
        return
    from test_import_balance_rule import complete, preview

    case = make_case()
    rows = [f"2024-03-01 09:30:05,100.25,贷,{OWN},{cell.format(group(A), '虚构甲公司2店')}", f"2024-03-02 09:30:05,40.00,借,{OWN},{cell.format(group(B), '虚构乙')}"]
    complete(client, case, preview(client, case, ("交易时间,交易金额,借贷标志,账号,对方\n" + "\n".join(rows) + "\n").encode()))
    flows = client.get("/api/flows", params={"case_id": case}).json()["rows"]
    assert {(row["payer_account"], row["payer_name"]) for row in flows} == {(A, "虚构甲公司2店"), (OWN, "")}
    assert {(row["payee_account"], row["payee_name"]) for row in flows} == {(B, "虚构乙"), (OWN, "")}


@pytest.mark.parametrize("cell, parts", [("虚构商行2024年", ("", "虚构商行2024年")), ("20240105虚构", ("", "20240105虚构")), (A, (A, "")), ("-", ("", "")),
                                         (f"{A} {B}", None), (f"虚构甲{A}乙{B}", None), ("6000****0011虚构", None),
                                         (A + "-1 虚构甲", None), ("Zhang San" + A, None), ("Zhang San " + A, (A, "Zhang San")), ("虚构店订单2024110922001412345678", None),
                                         ("虚构甲110101199001011234", None), ("虚构甲13800000000", None), (A + " 虚构贸易(上海)", (A, "虚构贸易(上海)")),
                                         (A + " 人民币", (A, "")), ("虚构甲 账号" + A, (A, "虚构甲"))])
def test_what_a_party_cell_says(cell, parts):
    assert table_import._party_parts(cell) == parts


@pytest.mark.parametrize("heading", ["对方信息", "对手信息", "交易对手信息", "交易对方信息", "对方资料", "对手方", "对方户名及账号", "对方帐号/户名", "对方单位信息"])
def test_a_heading_that_says_the_other_party_is_told_by_its_cells(heading):
    assert ends(read(["账号", heading], [[OWN, A + " 虚构甲"], [OWN, "虚构乙(" + B + ")"]])) == [(OWN, A, "虚构甲"), (OWN, B, "虚构乙")]
    assert ends(read(["账号", heading], [[OWN, f"户名：虚构甲；账号：{A}"], [OWN, f"账号：{B}；户名：虚构乙"]])) == [(OWN, A, "虚构甲"), (OWN, B, "虚构乙")]
    assert ends(read(["账号", heading], [[OWN, "虚构甲"], [OWN, "虚构乙"]])) == [(OWN, "", "虚构甲"), (OWN, "", "虚构乙")]


@pytest.mark.parametrize("heading", ["往来方信息", "对方明细", "对方单位账号", "往来信息", "收付款方信息", "对方说明", "对方地区", "Counterparty details"])
def test_an_unread_heading_about_the_other_party_asks_and_the_row_counts(heading):
    plan = read(["账号", heading], [[OWN, A + " 虚构甲"], [OWN, ""]])
    [first, second] = questions(plan)
    assert first["cells"] == [{"role": "party", "column": 5, "heading": heading, "raw": A + " 虚构甲"}] and second is None
    assert ends(plan) == [(OWN, "", ""), (OWN, "", "")]


def test_an_unread_heading_asks_only_for_what_the_row_does_not_say():
    numbered = read(["账号", "对方账号", "对方单位账号"], [[OWN, A, B], [OWN, "", B]])
    assert [bool(asked) for asked in questions(numbered)] == [False, True]
    both = read(["账号", "对方账号", "对方户名", "往来方信息"], [[OWN, A, "虚构甲", B + " 虚构乙"]] * 2)
    assert questions(both) == [None, None]


@pytest.mark.parametrize("heading, cell", [("对方银行信息", "虚构银行"), ("对方地区", "虚构市"), ("对方行号", "100000000001"), ("对方附言", "货款"), ("对方信息", "--"),
                                           ("对方附言", "订单2024110922001412345678"), ("对方说明", "110101199001011234"), ("对方证件号码", "110101199001011234"), ("对方行名", "虚构银行100000000001")])
def test_what_is_about_the_other_party_and_not_the_party_asks_nothing(heading, cell):
    assert questions(read(["账号", heading], [[OWN, cell], [OWN, cell]])) == [None, None]


@pytest.mark.parametrize("cell", ["账号:{}", "对方卡号：{}", "{}人民币", "{} (无)", "{} CNY", "{}"])
def test_a_label_or_a_currency_beside_the_number_is_no_part_of_the_account(cell):
    numbers = ["6000990000000000011", "6000990000000000012"]
    lines = ["账号,对方,交易时间,交易金额,借贷标志"] + [f"6200990000000000001,{cell.format(number)},2024-03-0{n} 09:30:05,{n}.25,贷" for n, number in enumerate(numbers, 1)]
    plan = table_import.parse(io.BytesIO("\n".join(lines).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    assert [row["payer_account"] for row in plan["rows"]] == numbers


@pytest.mark.parametrize("cell, name", [("6000990000000000011(虚构贸易(上海))", "虚构贸易(上海)"), ("虚构甲|6000990000000000011", "虚构甲")])
def test_brackets_and_bars_around_a_name_are_no_part_of_it(cell, name):
    assert table_import._party_parts(cell) == ("6000990000000000011", name)


@pytest.mark.parametrize("cell, account, name", [
    ("虚构公司2024 6000990000000011", "6000990000000011", "虚构公司2024"), ("虚构酒店1688-6000990000000011", "6000990000000011", "虚构酒店1688"),
    ("0571 6000990000000011 虚构甲", "", "0571 6000990000000011 虚构甲"), ("虚构公司2024 6000 9900 0000 0011", "", "虚构公司2024 6000 9900 0000 0011"),
    ("虚构公司 911101080000000012", "", "虚构公司 911101080000000012"), ("6000 9900 0000 0000 011 虚构甲", A, "虚构甲"),
    ("账号:6000990000000000011 虚构甲", A, "虚构甲"), ("6000990000000000011-RMB 虚构甲", A, "虚构甲")])
def test_a_group_of_the_name_is_never_joined_to_a_whole_number(cell, account, name):
    plan = read(["账号", "对方"], [[OWN, cell], [OWN, "虚构乙"]])
    end = ends(plan)[0]
    assert (end[0], end[1].replace(" ", ""), end[2]) == (OWN, account, name) and bool(questions(plan)[0]) is not bool(account)


@pytest.mark.parametrize("cell, name", [("虚构贸易\n有限公司", "虚构贸易有限公司"), ("虚构贸易\r\n有限公司", "虚构贸易有限公司"), ("INVENTED TRADE\nLIMITED", "INVENTED TRADE LIMITED")])
def test_a_name_broken_over_two_lines_of_a_cell_is_one_name(cell, name):
    lines = io.StringIO()
    csv.writer(lines).writerows([["交易时间", "交易金额", "借贷标志", "账号", "对方账号", "对方户名"], ["2024-03-01 09:30:05", "100.25", "借", OWN, A, cell]])
    plan = table_import.parse(io.BytesIO(lines.getvalue().encode()), suffix=".csv", _structure_reading=True, _source_name="a.csv", _amount_sign=True)
    assert plan["rows"][0]["payee_name"] == name
