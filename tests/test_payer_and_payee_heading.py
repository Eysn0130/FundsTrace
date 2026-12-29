"""A heading that names the payer for money in and the payee for money out is the other party's by its own words (2026-12-29)."""
import csv
import io

import pytest

from app import party_sides, table_import

OWN, SAID = "6200990000000000001", "收入时付款人账号/支出时收款人账号"


def read(heading, cells, flags=("收", "付", "收"), own=OWN):
    out = io.StringIO()
    csv.writer(out).writerows([["交易时间", "交易金额", "收付标志", "账号", heading], *(
        [f"2024-03-0{n + 1} 09:30:05", f"{n + 1}0.25", flag, own, cell] for n, (flag, cell) in enumerate(zip(flags, cells)))])
    return table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")


CELLS = ["6000990000000000011", "6000990000000000012", "6000990000000000013"]


@pytest.mark.parametrize("heading", [
    SAID, "付款人账号(收入)/收款人账号(支出)", "進賬付款方卡號，出賬收款方卡號", "支出为收款方账号，收入为付款方账号", "来源账号(收)/去向账号(付)",
    "Payer account (incoming) / payee account (outgoing)", "收入付款人/支出收款人账号"])
def test_the_other_party_is_read_on_both_kinds_of_rows(heading):
    rows = read(heading, CELLS)["rows"]
    assert [(row["payer_account"], row["payee_account"]) for row in rows] == [(CELLS[0], OWN), (OWN, CELLS[1]), (CELLS[2], OWN)]


@pytest.mark.parametrize("heading", [
    "收入时收款人账号/支出时付款人账号",  # the holder's own account
    "收款人/付款人账号", "收入付款人账号", "收入付款人电话/支出收款人账号", "收入付款人名称/支出收款人名称", "收入担保人账号/支出收款人账号",
    "收入付款人账号/收入收款人账号", "payer account (incoming) / guarantor account (outgoing)", "", "收入/支出"])
def test_what_does_not_say_so_word_for_word_is_left_alone(heading):
    assert not party_sides.names_payer_and_payee(heading)


def test_a_column_that_writes_the_own_account_is_left_to_the_user():
    plan = read(SAID, [CELLS[0], OWN, CELLS[2]])
    assert "counter_account" not in plan["documents"][0]["mapping"]


def test_a_row_without_a_proved_direction_waits():
    plan = read(SAID, CELLS, flags=("收", "", "付"))
    assert [row["amount"] for row in plan["rows"]] == [table_import.Decimal("10.25"), table_import.Decimal("30.25")]
    assert [record["disposition"] for record in plan["records"]] == ["accepted", "unresolved", "accepted"]


@pytest.mark.parametrize("own", [
    "6200****0001", "6200-9900-0000-0000-001", "账号:6200990000000000001", "6200990000000000001-00001", "6200990000000000001 虚构本方",
    "62009900 00000000 001", "尾号0001", "6200…0001", "620099XXXXXXXXX0001", "****0001", "本方(6200990000000000001)", "620099000000000000100001"])
def test_the_own_account_in_any_writing_leaves_the_column_to_the_user_and_says_so(own):
    plan = read(SAID, [CELLS[0], own, CELLS[2]])
    assert "counter_account" not in plan["documents"][0]["mapping"]
    [column] = plan["documents"][0]["party_columns"]
    assert (column["column"], column["heading"]) == (5, SAID)
    assert len(plan["rows"]) == 3 and not any(row["payer_account"] and row["payee_account"] for row in plan["rows"])


@pytest.mark.parametrize("cell", ["6000****0011", "6000-9900-0000-0000-012", "账号:6000990000000000013", "尾号0012", "6200990000000000019", "620099****0002"])
def test_another_account_in_any_writing_is_the_other_party(cell):
    plan = read(SAID, [CELLS[0], cell, CELLS[2]])
    assert "counter_account" in plan["documents"][0]["mapping"] and "party_columns" not in plan["documents"][0]


@pytest.mark.parametrize("heads, cells", [
    ([SAID, "付款人账号(收入)/收款人账号(支出)"], [CELLS[0], CELLS[1]]), ([SAID, "对方账号"], [CELLS[0], CELLS[1]])], ids=["two such headings", "another party column"])
def test_beside_another_column_of_the_other_party_the_user_is_told(heads, cells):
    lines = [["交易时间", "交易金额", "收付标志", "账号", *heads], *([f"2024-03-0{n} 09:30:05", f"{n}0.25", "收", OWN, *cells] for n in (1, 2))]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert len(plan["rows"]) == 2 and plan["documents"][0]["party_columns"][0]["heading"] == SAID


def test_the_same_number_in_both_columns_tells_nothing_new():
    lines = [["交易时间", "交易金额", "收付标志", "账号", SAID, "对方账号"], *([f"2024-03-0{n} 09:30:05", f"{n}0.25", "收", OWN, CELLS[n], CELLS[n]] for n in (1, 2))]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert [row["payer_account"] for row in plan["rows"]] == CELLS[1:3] and "party_columns" not in plan["documents"][0]


def test_an_own_account_above_the_table_alone_leaves_the_column_offered():
    lines = [[f"账号：{OWN}"], ["交易时间", "交易金额", "收付标志", SAID], *([f"2024-03-0{n} 09:30:05", f"{n}0.25", "收", CELLS[n]] for n in (1, 2))]
    plan = table_import.parse(io.BytesIO("\n".join(map(",".join, lines)).encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    assert len(plan["rows"]) == 2 and (plan["documents"][0].get("party_columns") or [row["payer_account"] for row in plan["rows"]] == CELLS[1:3])


@pytest.mark.parametrize("heading", ["收入时付款人账号/支出时收款人账号的交易行", "收入付款人账号/支出收款人账号交易", "收付款人账号", "付收款人账号",
                                     "收入时付款人账号的开户行/支出时收款人账号", "incoming payer account / outgoing payee account transactions"])
def test_the_account_is_the_last_word_of_such_a_heading(heading):
    assert not party_sides.names_payer_and_payee(heading)
