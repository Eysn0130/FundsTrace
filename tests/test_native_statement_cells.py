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


def test_thousands_groups_are_read_as_before(monkeypatch):
    """Every short string of digits, commas and a point, and long groups at the limits: same value or same refusal."""
    cells = ["".join(parts) for size in range(1, 5) for parts in product(("1", "23", "456", "000", ",", ".", "，"), repeat=size)]
    cells += ["9,999,999,999,999,999.99", "99,999,999,999,999,999", "10,000,000,000,000,000", "1,234,567,890,123.45", "0,001.50", "1,234.5", "1,234.567",
              "1,234.", "12,34.00", "1234,567.00", "1,2345", "1 234.00", "1,234 .00", "1.234,56", "1'234.00", "(1,234.00)", "1,234e2"]
    inputs = [(mark + cell, Decimal(1)) for mark, cell in product(("", "-", "+", "￥", "￥-", "-￥", "¥+"), cells)]
    with monkeypatch.context() as ref:
        ref.setattr(native, "module", None)
        expected = [outcome(*entry) for entry in inputs]
    assert [outcome(*entry) for entry in inputs] == expected
    assert outcome("-1,234,567.80", Decimal(1)) == (Decimal("-1234567.80").as_tuple(), None)
    assert outcome("12,34.00", Decimal(1)) == (None, "invalid_amount")
    if native.module is not None:
        assert native.module.statement_amount("-1,234,567.8") == "-1234567.80"
        assert [native.module.statement_amount(text) for text in ("1,234.", "12,34.00", ",234", "1,,234", "1234,567", "1.1,234",
                                                                       "99,999,999,999,999,999")] == [None] * 7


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


def test_the_window_reuses_only_a_literal_and_releases_it_after_an_error(monkeypatch):
    values = [["2032-02-29 10:00:00.123456", "12.03"] for _ in range(256)]
    columns = {"trade_time": [{"index": 0}], "amount": [{"index": 1}]}
    if native.module is None:
        with ledger._token_window():
            ledger._prime_window(values, 0, columns)
            assert ledger._WINDOW.get() == [{}, {}]
        return
    with pytest.raises(LookupError):
        with ledger._token_window():
            ledger._prime_window(values, 0, columns)
            stored = ledger._WINDOW.get()
            stamp = dt.datetime(2032, 2, 29, 10, 0, 0, 123456)
            assert stored == [{values[0][0]: stamp}, {"12.03": Decimal("12.03")}]
            with ledger._token_window():
                assert ledger._WINDOW.get() == [{}, {}]
            assert ledger._WINDOW.get() is stored
            assert ledger._time(values[0][0]) == stamp
            # A changed cell, a changed scale, and a conflicting unit are
            # independent of any result prepared for the earlier spelling.
            values[0][:] = ["2032-02-29 10:00:00.123457", "12.04"]
            assert ledger._time(values[0][0]) == stamp.replace(microsecond=123457)
            assert outcome(values[0][1], Decimal(1)) == (Decimal("12.04").as_tuple(), None)
            assert outcome("12.03", Decimal(10000)) == (Decimal("120300.00").as_tuple(), None)
            assert outcome("12.03", None)[1] == "unknown_unit"
            with monkeypatch.context() as staged:
                def decline(*unused):
                    raise native.module.Declined()

                staged.setattr(native.module, "statement_tokens", decline)
                ledger._prime_window(values, 0, columns)
                assert ledger._WINDOW.get() == [{}, {}]
                assert outcome("12.03", Decimal(1)) == (Decimal("12.03").as_tuple(), None)
            raise LookupError
    assert ledger._WINDOW.get() is None and not stored


def test_microsecond_spelling_has_no_rounded_or_extended_digit(monkeypatch):
    cells = ["2032-02-29 08:07:06." + suffix for suffix in (
        "", "0", "00", "1", "29", "058", "000001", "999999", "1000000", "00Z", "2-0400", "１２３", "12x", "\ud800")]
    with monkeypatch.context() as reference:
        reference.setattr(native, "module", None)
        clocks = [ledger._time(v) for v in cells]
    assert clocks == [ledger._time(v) for v in cells]
    assert [v.microsecond for v in clocks[1:8]] == [0, 0, 100000, 290000, 58000, 1, 999999]
    if native.module is not None:
        for rows, fields in (([["x"]] * 257, [(0, False)]), ([["1"]], [(0, True)] * 13)):
            with pytest.raises(native.module.Declined):
                native.module.statement_tokens(rows, fields)
        assert native.module.statement_tokens([[None], [], ["\ud800"], [1]], [(0, False)]) == ({}, {})


def test_real_reader_keeps_every_row_when_its_native_window_declines(monkeypatch):
    records = [f"2032-02-29 07:08:09.{n:06d},000SYN-0001,000SYN-{n + 5000:04},1.{n%99:02d},出,CNY" for n in range(525)]
    data = ("交易时间,本方账号,对方账号,交易金额,收付标志,交易币种\n" + "\n".join(records) + "\n").encode("utf-8-sig")

    def read():
        plan = ledger.parse(data, suffix=".csv", _structure_reading=True, _amount_sign=True)
        return [(row["trade_time"], row["amount"].as_tuple(), row["payee_account"]) for row in plan["rows"]]

    expected = [(dt.datetime(2032, 2, 29, 7, 8, 9, n), Decimal(f"1.{n%99:02d}").as_tuple(), f"000SYN-{n+5000:04}")
                for n in range(len(records))]
    with monkeypatch.context() as ref:
        ref.setattr(native, "module", None)
        assert read() == expected
    if native.module is None:
        return
    actual = native.module.statement_tokens
    totals = []

    def inspect(rows, fields):
        result = actual(rows, fields)
        totals.append((len(rows), len(result[0]), len(result[1])))
        if len(totals) == 2:
            raise native.module.Declined()
        return result

    monkeypatch.setattr(native.module, "statement_tokens", inspect)
    assert read() == expected
    assert totals and len(totals) >= 3 and all(size <= 256 for size, _, _ in totals)
    assert sum(count for _, count, _ in totals) >= len(records)
    assert sum(count for _, _, count in totals) >= 99
    assert ledger._WINDOW.get() is None
