"""A table without any currency column keeps the released CNY default.

Only the absence of a currency column nominates CNY, and the record says so.
A currency column that is blank or carries an unknown value never does: a
blank cell may belong to a foreign-currency account, so the movement stays
pending rather than being written as CNY.
"""
import pytest

from test_cross_source_support import funds, register

HEAD = "交易时间,付款账号,收款账号,交易金额"
ROW = "2026-01-02 10:00:00,6222000011112222,6222000033334444,12.34"


def test_table_without_currency_column_imports_as_cny_with_its_basis(client, make_case):
    cid = make_case("Synthetic no currency column")
    source = register(client, cid, ("plain.csv", f"{HEAD}\n{ROW}\n".encode()))
    [row] = source["rows"].values()
    assert (row["disposition"], row["reason_code"]) == ("imported", "transaction_valid")
    assert row["details"]["currency_basis"] == "沿用普通表格历史默认币种CNY；来源未提供币种"
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


@pytest.mark.parametrize("value", ["", "XYZ"])
def test_a_currency_column_never_defaults_to_cny(client, make_case, value):
    cid = make_case(f"Synthetic currency column {value or 'blank'}")
    source = register(client, cid, ("plain.csv", f"{HEAD},币种\n{ROW},{value}\n".encode()))
    [row] = source["rows"].values()
    assert row["disposition"] != "imported" and row["reason_code"] == "invalid_currency"
    assert funds(client, cid)[0] == 0
