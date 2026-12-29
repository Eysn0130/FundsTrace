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
