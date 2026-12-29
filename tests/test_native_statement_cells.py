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


def test_literal_wallet_ids_and_account_placeholders_match_both_original_readers(monkeypatch):
    from app import wallet_statement, counterparty
    values = ["", "0", "0-00.0", "＠", "01xXx2", "a..b", "NA", "N / a", "n.a", "-NA-", "0-00x",
              "n-u.L_l", "无", "Ｎ／Ａ", "０.０", "X2", "-s", "a" * 150, "a" * 151, "0" * 2048,
              "00.3E-11", "SYN-E1", "SYN-账户", "1E2@unit", "\ud800", "00E-01-00", "1a1", "0_"]
    values.extend("".join(parts) for parts in product(
        ("", "0", "0.", "1", "1.0", "a", "n", "00.00", "xX", "SYN-", "."),
        ("", "E", "e+", "e-", "@", "x", "X", " / ", "A", "-", "na", "NONE", "nAn"),
        ("", "3", "0", "X", "a", "@a", "9.8", "E3")))
    for ordinal in range(128):
        char = chr(ordinal)
        values.extend((char, char + "N/A" + char, "0" + char + "0", "SYN" + char + "1"))

    def read():
        return [(wallet_statement._identifier(value), counterparty.is_placeholder(value),
                 counterparty.is_placeholder(value, name=True)) for value in values]

    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        expected = read()
    assert read() == expected
    assert native.core.wallet_identifier("000012345678901234567890")
    assert not native.core.wallet_identifier("12.4e-02")
    assert not counterparty.is_placeholder("N.A.", name=True)
    assert counterparty.is_placeholder(" n / A ", name=True)


def test_field_shortcut_keeps_anchoring_workbook_errors_and_normalization(monkeypatch):
    issues = []
    anchor = {"index": 0, "owner_name_anchor_indices": (1,)}
    assert table_import._field(["SYN name", ""], {"self_name": [anchor]}, "self_name", issues) == ""
    assert table_import._field([" SYN name ", "A"], {"self_name": [anchor]}, "self_name", issues) == "SYN name"
    calls = []
    assert table_import._field([" A "], {"summary": [{"index": 0}]}, "summary", issues,
                              normalize=calls.append) == "A"
    assert calls == ["A"]
    assert table_import._field(["a", "b"], {"summary": [{"index": 0}, {"index": 1}]}, "summary", issues) == "a"
    assert issues == ["conflicting_field"]
    monkeypatch.setattr(table_import.table_structure_reading, "fixed_headings", lambda: False)
    spec = {"self_account": [{"index": 0}]}
    assert table_import._field([table_import._WorkbookValue(12, "000000")], spec, "self_account", issues) == "000012"
    table_import._field([table_import._WorkbookValue(12.5)], spec, "self_account", issues)
    assert issues == ["conflicting_field", "unsafe_account_number"]


def test_payment_roles_reach_the_native_id_and_placeholder_readers(monkeypatch):
    from test_wallet_statement import ALI_ORDERS, CLOCK, INSTITUTIONAL, ORDER, PAYMENT
    calls = set()
    for name in ("wallet_identifier", "alipay_holder", "ascii_placeholder"):
        def observe(*args, key=name, fn=getattr(native.core, name)):
            result = fn(*args)
            calls.add(key)
            return result
        monkeypatch.setattr(native.core, name, observe)
    bank = [CLOCK, "财付通", "SYN-WX01", "SYN-WX01", "SYN-WX02", ORDER, "SYN-TX-1",
            "SYN-CHANNEL-1", "出账", "37.29", "CNY"]
    with monkeypatch.context() as ref:
        ref.setattr(native, "core", None)
        original = [raw(INSTITUTIONAL, bank), raw(ALI_ORDERS, PAYMENT)]
    assert not calls
    actual = [raw(INSTITUTIONAL, bank), raw(ALI_ORDERS, PAYMENT)]
    assert calls == {"wallet_identifier", "alipay_holder", "ascii_placeholder"}
    assert all(len(plan["rows"]) == 1 for plan in actual)
    for left, right in zip(original, actual, strict=True):
        assert (left["rows"], left["records"]) == (right["rows"], right["records"])


def test_strict_csv_errors_match_for_all_short_rows_and_every_dialect(monkeypatch):
    from app import feedback_import as feedback

    def result(reader, text, delimiter):
        try:
            reader(text, delimiter)
        except feedback.FeedbackImportError as error:
            return error.code

    monkeypatch.setattr(feedback, "MAX_FIELD_BYTES", 3)
    for delimiter in (",", ";", "\t", "|"):
        for size in range(6):
            for cells in product(('汉', '"', '\r', '\n', delimiter), repeat=size):
                text = ''.join(cells)
                assert result(feedback._validate_csv_quotes, text, delimiter) == result(
                    feedback._reference_csv_quotes, text, delimiter)
    assert result(feedback._validate_csv_quotes, '"\ud800', ',') == "invalid_csv"


def test_strict_wallet_csv_runs_native_and_checks_through_the_last_row(monkeypatch):
    from app import feedback_import as feedback

    calls = []
    core = native.core.CsvQuotes

    class Seen:
        def __init__(self, delimiter, limit):
            self.inner = core(delimiter, limit)

        def feed(self, block, end):
            calls.append((len(block), end))
            return self.inner.feed(block, end)

    monkeypatch.setattr(native.core, "CsvQuotes", Seen)
    monkeypatch.setattr(feedback, "_reference_csv_quotes", lambda *_: pytest.fail("unexpected full reread"))
    assert raw(WX, WX_OUT[:-1] + ['合成,"备注"'])["rows"]
    assert calls and calls[-1][1]
    calls.clear()
    # The first of the doubled quotes is the last character of the page.
    prefix = '"' + '合' * (256 * 1024 - 2) + '""成",ok\r\n'
    with pytest.raises(feedback.FeedbackImportError) as error:
        feedback._validate_csv_quotes(prefix + 'last,bad"quote')
    assert error.value.code == "invalid_csv"
    assert len(calls) == 2 and calls[0] == (256 * 1024, False) and calls[1][1]
