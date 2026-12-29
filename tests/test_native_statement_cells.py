"""Exact statement cells at the CSV boundary and under the frozen reader."""
import datetime as dt
from decimal import Decimal, Rounded, localcontext
from itertools import product

import pytest

from app import native, table_import
from test_wallet_statement import ALI, ALI_OUT, WX, WX_OUT, raw

pytestmark = pytest.mark.skipif(native.core is None, reason="build the statement readers")


def test_both_wallet_parsers_reach_the_native_cells(monkeypatch):
    calls = set()
    for name in ("statement_amount", "statement_clock"):
        def observe(value, fn=getattr(native.core, name), key=name):
            result = fn(value)
            if result is not None:
                calls.add((key, value))
            return result
        monkeypatch.setattr(native.core, name, observe)
    for headers, row, literal in ((WX, WX_OUT, "¥108.03"), (ALI, ALI_OUT, "108.03")):
        calls.clear()
        raw(headers, row)
        assert ("statement_amount", literal) in calls
        assert ("statement_clock", row[0]) in calls


def test_ordinary_money_truth_and_versioned_fallback(monkeypatch):
    amounts = ["", "-", "--", "0", "-0", "+0000.0", "1.", ".1", "1.001", "1.000",
               "9999999999999999.99", "10000000000000000", "1,234.00", "(8.77)", "４.１",
               "0e-1001", "1e1001", "1.2.3", "＋４", "０", "0" * 257, "1\x00", "3.57"]
    values = [(mark + amount, {"factor": factor}) for mark, amount, factor in product(
        ("", "¥", "￥", "-¥"), amounts, (Decimal(1), Decimal("0.01"), Decimal("1.00"), None))]

    def results():
        return [(v.as_tuple() if v is not None else None, error)
                for value, candidate in values for v, error in [table_import._money(value, candidate)]]

    with localcontext() as ctx:
        ctx.prec = 2
        for limited in (False, True):
            ctx.traps[Rounded] = limited
            if limited:
                ctx.Emax = 3
            with monkeypatch.context() as ref:
                ref.setattr(native, "core", None)
                expected = results()
            assert results() == expected
    assert native.core.statement_amount("￥-0.0") == "-0.00"
    assert native.core.statement_amount("9999999999999999.99") == "9999999999999999.99"
    assert native.core.statement_amount("1.001") is None


def test_calendar_validation_and_precision(monkeypatch):
    times = [day + clock for day, clock in product(
        ("2040-02-29", "2041/02/29", "0000-01-01", "9999.12.31", "2040年2月3日", "20400203"),
        ("", "T10:02", " 10:02:01", " 10:02:01.001", " 24:00", " 1:02:60", " 01:01:0x"))]
    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        expected = [table_import._time(v) for v in times]
    assert [table_import._time(v) for v in times] == expected
    assert table_import._time("2040-02-29 10:02:01") == dt.datetime(2040, 2, 29, 10, 2, 1)


def test_native_issuer_identity_matches_the_closed_grammar(monkeypatch):
    from app import wallet_statement as wallet
    account = "2088000000000001"
    seen = []
    reader = native.core.alipay_holder

    def observe(text):
        seen.append(text)
        return reader(text)

    monkeypatch.setattr(native.core, "alipay_holder", observe)
    for name in ("", "合成甲", "合成甲(乙)", "😀", "\x1c甲\u2003", "2088000000000004"):
        for left, right, extra in product(("(", "（"), (")", "）"), ("", "(注)", "尾", "()()")):
            value = account + left + name + right + extra
            assert wallet._alipay_party(value) == wallet._reference_party(value)
    for value in ("", "NULL", "None", "NA", "未提供", account, account + "\n", "合成" + account,
                  account + "(" * 65 + "甲" + ")" * 65, account + "(\ud800)", "2088" + "１" * 12):
        assert wallet._alipay_party(value) == wallet._reference_party(value)
    assert account in seen
    assert wallet._alipay_party(account + "（甲(乙)）(注)") == (wallet.ALI_UID + account, "甲(乙)")
