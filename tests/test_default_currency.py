"""A table without any currency column keeps the released CNY default.

Only the absence of a currency column nominates CNY, and the record says so.
A currency column that is blank or carries an unknown value never does: a
blank cell may belong to a foreign-currency account, so the movement stays
pending rather than being written as CNY. The same holds for a column that
reads as a currency column but is not bound by this reader (货币名称 USD would
otherwise be entered as 12.34 CNY), and for a preamble naming a foreign
currency (币种:美元).
"""
import pytest

from test_cross_source_support import funds, register

HEAD = "交易时间,付款账号,收款账号,交易金额"
ROW = "2026-01-02 10:00:00,SYN-PAYER-0001,SYN-PAYEE-0002,12.34"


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


@pytest.mark.parametrize("heading,value", [("货币名称", "USD"), ("账户币种", "美元"), ("记账币种", "USD"),
                                           ("币种(CCY)", "USD"), ("结算币种", ""), ("交易金额币种", "USD"),
                                           ("余额币种", "美元"), ("金额币别", "USD"), ("amount currency", "USD"),
                                           ("货币单位", "美元"), ("原币", "USD"), ("外币", "Y"), ("Curr", "USD")])
def test_an_unbound_currency_like_column_never_defaults_to_cny(client, make_case, heading, value):
    cid = make_case(f"Synthetic unbound currency {heading}")
    source = register(client, cid, ("plain.csv", f"{HEAD},{heading}\n{ROW},{value}\n".encode()))
    [row] = source["rows"].values()
    assert row["disposition"] != "imported" and row["reason_code"] == "invalid_currency"
    assert row["details"]["currency_basis"] != "沿用普通表格历史默认币种CNY；来源未提供币种"
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("cover", ["币种:美元", "账户币种,美元", "币种：USD", "币种:韩元", "币种:外币",
                                   "币种:USDT", "币种:14", "账号,币种\nSYN-A,美元", "本表金额为美元",
                                   "Currency: GBP"])
def test_a_preamble_naming_a_foreign_currency_never_defaults_to_cny(client, make_case, cover):
    cid = make_case("Synthetic foreign preamble")
    source = register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    # 本表金额为美元 is also a measure statement, so the unit reader holds it first.
    expected = "unknown_unit" if cover.startswith("本表") else "invalid_currency"
    assert [row["reason_code"] for row in source["rows"].values() if row["disposition"] != "auxiliary"] == [expected]
    assert funds(client, cid)[0] == 0


@pytest.mark.parametrize("cover", ["币种:人民币", "交易明细（币种：人民币）", "账户币种,CNY"])
def test_a_preamble_naming_cny_keeps_the_default(client, make_case, cover):
    cid = make_case("Synthetic CNY preamble")
    register(client, cid, ("plain.csv", f"{cover}\n{HEAD}\n{ROW}\n".encode()))
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


@pytest.mark.parametrize("heading", ["转入货币金额", "余额"])
def test_an_amount_heading_with_a_currency_word_is_not_a_currency_column(client, make_case, heading):
    cid = make_case(f"Synthetic amount heading {heading}")
    register(client, cid, ("plain.csv", f"{HEAD},{heading}\n{ROW},1.00\n".encode()))
    assert funds(client, cid) == (1, [{"currency": "CNY", "amount": "12.34"}])


def test_a_preamble_naming_one_foreign_currency_contradicts_a_cny_column(client, make_case):
    cid = make_case("Synthetic preamble against column")
    source = register(client, cid, ("plain.csv", f"币种:美元\n{HEAD},币种\n{ROW},CNY\n".encode()))
    assert [row["reason_code"] for row in source["rows"].values() if row["disposition"] != "auxiliary"] == ["invalid_currency"]
    assert funds(client, cid)[0] == 0
