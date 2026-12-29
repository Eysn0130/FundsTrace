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
