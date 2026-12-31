"""Precision of the opening and closing witnesses in different sections of a statement."""
from decimal import Decimal

import pytest

from app import return_interval, table_import
from test_cross_source_support import register
from test_return_interval_boundaries import _rows, _statement, _summary
from test_closed_retry_end import HEADER, OWN, PEER


def multisection(when, balance, closing="2031-07-13 10:00:00"):
    first = _rows("copy")
    first[-1][0] = closing
    row = [when, OWN, "0000SYNC", "17.23", "出", balance, "CNY", "X-440991", "支付", "成功"]
    return _statement([*first, HEADER, row])


@pytest.mark.parametrize("when,balance", [
    ("2031-07-13 10:00:01", "62.54"), ("2031-07-11 16:59:59", "98.00"),
])
def test_another_debit_just_outside_the_closed_interval_is_additional(client, database, make_case, when, balance):
    cid = make_case("Synthetic consecutive sections")
    register(client, cid, ("two-regions.csv", multisection(when, balance)))
    count, parts, rows = _summary(client, database, cid)
    assert count == 4 and parts["open"]["cnt"] == 0
    assert parts["confirmed"]["amount_totals"] == [{"currency": "CNY", "amount": "39.46", "count": 4}]
    assert sum(r["amount"] * (-1 if r["payer_account"] == OWN else 1) for r in rows) == Decimal("-35.46")
    assert sorted(r["payee_account"] for r in rows if r["amount"] == Decimal("17.23")) == [PEER, "0000SYNC"]


@pytest.mark.parametrize("when,closing,hold", [
    ("2031-07-13 10:00:01", "2031-07-13 10:00:00", False),
    ("2031-07-13 10:00:01", "2031-07-13 10:00", True),
    ("2031-07-13 10:01:00", "2031-07-13 10:00", False),
    ("2031-07-13", "2031-07-13 10:00:00", True),
    ("2031-07-13 10:00", "2031-07-13 10:00:35", True),
    ("2031-07-13 10:00:00", "2031-07-13 10:00:00", True),
    ("2031-07-13 10:00:00.654322", "2031-07-13 10:00:00.654321", False),
    ("2031-07-13 10:00:00.654320", "2031-07-13 10:00:00.654321", True),
    ("2031-07-14 10:00:00", "2031-07-13 10:00:00", False),
])
def test_external_clock_is_considered_at_stated_precision(when, closing, hold):
    packet = multisection(when, "82.77" if hold else "62.54", closing)
    plan = table_import.parse(packet, suffix=".csv", _amount_sign=True, _structure_reading=True)
    retries = [r for r in plan["rows"] if r["payee_account"] == PEER and Decimal(r["amount"]) == Decimal("17.23")]
    assert len(retries) == (0 if hold else 1)


def test_an_unrelated_change_in_the_closing_memo_is_not_a_balance_conflict():
    first, second = _rows("copy"), _rows("copy")
    second[-1][8] = "转账说明"
    plan = table_import.parse(_statement(first + second), suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert not any(record["details"].get("reversal_note") == return_interval.CONFLICT for record in plan["records"])

@pytest.mark.parametrize("when,unit,payer,missing", [
    ("2031-07-13 08:00:00", "CNY", OWN, True),
    ("2031-07-13 08:00:00", "USD", OWN, False),
    ("2031-07-13 08:00:00", "CNY", "0000SYND", False),
    ("2031-07-13 10:00:01", "CNY", OWN, False),
])
def test_double_ended_rows_may_also_explain_the_change(when, unit, payer, missing):
    columns = ["交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种", "交易流水号", "摘要"]
    other = [when, payer, "0000SYNC", "17.23", unit, "X-445502", "转账"]
    packet = _statement([*_rows("copy"), columns, other])
    plan = table_import.parse(packet, suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert sum(row["payee_account"] == "0000SYNC" for row in plan["rows"]) == 1
    retries = [r for r in plan["rows"] if r["payee_account"] == PEER and Decimal(r["amount"]) == Decimal("17.23")]
    assert len(retries) == (0 if missing else 1)


@pytest.mark.parametrize("suffix,expected", [("2", 1), ("1", 0)])
def test_distinct_proven_subaccounts_do_not_lend_or_block_balances(suffix, expected):
    head = [*HEADER, "本方卡号"]
    initial = [[*r, "SYNBOOK_1"] for r in _rows("copy")[1:]]
    later = ["2031-07-13 08:00:00", OWN, "0000SYNC", "17.23", "出", "82.77", "CNY",
             "X-543301", "支付", "成功", "SYNBOOK_" + suffix]
    packet = _statement([head, *initial, head, later])
    plan = table_import.parse(packet, suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert sum(r["payee_account"] == "0000SYNC" for r in plan["rows"]) == 1
    assert sum(r["payee_account"] == PEER and Decimal(r["amount"]) == Decimal("17.23")
               for r in plan["rows"]) == expected
