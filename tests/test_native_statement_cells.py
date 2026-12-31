"""Compare the lexical accelerator, the pinned reader and literal source facts."""
import datetime as dt
from decimal import Decimal, Rounded, localcontext
from itertools import product

import pytest

from app import native, table_import as ledger


def outcome(token, factor):
    value, error = ledger._money(token, {"factor": factor})
    return value.as_tuple() if value is not None else None, error


@pytest.mark.parametrize("limited", [False, True])
def test_scale_sign_bound_and_old_errors_are_unchanged(monkeypatch, limited):
    cells = ["", "-", "--", "/", "0", "-0", "+0000.0", "1.", ".1", "1.001", "1.000", "-0.00", "1e2", "2.010",
             "9999999999999999.99", "10000000000000000", "1,234.00", "(8.77)", "４.１", "0e-1001", "1e1001",
             "1.2.3", "＋４", "０", "0" * 257, "1\x00", "3.57", "\ud800", "u110", " 55\t", "0.0001", "9元"]
    inputs = [(mark + cell, scale) for mark, cell, scale in product(
        ("", "¥", "￥", "-¥", "$"), cells, (Decimal(1), Decimal("0.01"), Decimal("1.00"), Decimal(10000), None))]
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.traps[Rounded] = limited
        if limited:
            ctx.Emax = 3
        with monkeypatch.context() as ref:
            ref.setattr(native, "module", None)
            expected = [outcome(*entry) for entry in inputs]
        assert [outcome(*entry) for entry in inputs] == expected
    assert outcome("￥-0.0", Decimal(1)) == (Decimal("-0.00").as_tuple(), None)
    assert outcome("9999999999999999.99", Decimal(1)) == (Decimal("9999999999999999.99").as_tuple(), None)
    assert outcome("1.001", Decimal(1)) == (None, "amount_precision")
    assert outcome("10000000000000000", Decimal(1)) == (None, "amount_overflow")
    assert outcome("1.23", Decimal(10000)) == (Decimal("12300.00").as_tuple(), None)


def test_calendar_boundaries_and_unqualified_time_are_unchanged(monkeypatch):
    points = [v + suffix for v, suffix in product(
        ("2040-02-29", "2041/02/29", "0000-01-01", "9999.12.31", "2040年2月3日", "20400203", "2024-1-1", "2026-10/11"),
        ("", "T10:02", " 10:02:01", " 10:02:01.001", " 24:00", " 1:02:60", " 01:01:0x", "12:05", " 12:00:00+08:00"))]
    points += ["\ud800", None, dt.date(2040, 1, 1), dt.datetime(2040, 4, 1, tzinfo=dt.timezone.utc)]
    for compact in (False, True):
        with monkeypatch.context() as ref:
            ref.setattr(native, "module", None)
            expected = [ledger._time(t, compact_dated_clock=compact) for t in points]
        assert [ledger._time(t, compact_dated_clock=compact) for t in points] == expected
    assert ledger._time("2040-02-29T08:01:59") == dt.datetime(2040, 2, 29, 8, 1, 59)
    assert ledger._time("2041-02-29T08:01:59") is None


def test_delivery_uses_the_cells_and_a_decline_replays_the_original(monkeypatch):
    data = ("交易时间,本方账号,对方账号,交易金额,收付标志,交易币种\n"
            "2032-02-29 06:07:08,000SYN-0001,000SYN-0002,101.03,出,CNY\n"
            "2032-02-29 07:08:09,000SYN-0001,000SYN-0002,21.01,入,USD\n").encode()
    def facts():
        rows = ledger.parse(data, suffix=".csv", _structure_reading=True, _amount_sign=True)["rows"]
        return [(r["trade_time"], r["currency"], r["amount"].as_tuple(), r["payer_account"]) for r in rows]

    expected = [(dt.datetime(2032, 2, 29, 6, 7, 8), "CNY", Decimal("101.03").as_tuple(), "000SYN-0001"),
                (dt.datetime(2032, 2, 29, 7, 8, 9), "USD", Decimal("21.01").as_tuple(), "000SYN-0002")]
    assert facts() == expected
    if native.module is None:
        return
    calls = set()
    for name in ("statement_amount", "statement_clock"):
        def observe(value, fn=getattr(native.module, name), key=name):
            result = fn(value)
            if result is not None:
                calls.add((key, value))
            return result
        monkeypatch.setattr(native.module, name, observe)
    assert facts() == expected
    assert {("statement_amount", "101.03"), ("statement_clock", "2032-02-29 07:08:09")} <= calls

    def decline(value):
        raise native.module.Declined("synthetic")
    monkeypatch.setattr(native.module, "statement_amount", decline)
    monkeypatch.setattr(native.module, "statement_clock", decline)
    assert facts() == expected
