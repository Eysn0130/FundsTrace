"""Mapped records through the CSV reader, with the original conversion as oracle."""
from decimal import Decimal, Inexact, Rounded, localcontext
from itertools import product

import pandas as pd
import pytest

from app import importer, native
from benchmarks.runner import write_fixture

pytestmark = pytest.mark.skipif(native.core is None, reason="build the mapped importer")


def _read(frame, mode, mapping):
    with localcontext() as ctx:
        ctx.clear_flags()
        try:
            rows, stats = importer.build_rows(frame, mode, mapping)
        except Exception as exc:
            return type(exc), str(exc), dict(ctx.flags)
        spelling = [(row["amount"].as_tuple(), None if row["balance"] is None else row["balance"].as_tuple())
                    for row in rows]
        return rows, stats, spelling, dict(ctx.flags)


def _check(monkeypatch, frame, mode, mapping):
    with monkeypatch.context() as reference:
        reference.setattr(native, "core", None)
        expected = _read(frame, mode, mapping)
    result = _read(frame, mode, mapping)
    assert result == expected
    return result


def test_real_csv_pages_reach_both_native_readers(tmp_path, monkeypatch):
    path = tmp_path / "SYN.csv"
    write_fixture(path, 8201, 20261014)
    frame, _ = importer.read_table(path)
    mode, mapping = importer.analyze(frame, "B")
    calls = {}
    for name in ("mapped_text", "mapped_amounts"):
        def observe(values, fn=getattr(native.core, name), key=name):
            converted = fn(values)
            calls.setdefault(key, []).append(len(values))
            return converted
        monkeypatch.setattr(native.core, name, observe)
    rows, stats, _, _ = _check(monkeypatch, frame, mode, mapping)
    assert set(calls) == {"mapped_text", "mapped_amounts"}
    for sizes in calls.values():
        assert max(sizes) == 4096 and 9 in sizes
    # One date and one amount per hundred are bad. The next hundred
    # starts with a bad date. The physical header is source record 1.
    assert stats["total"] == 8201 and stats["skipped"] == 165 and len(rows) == 8036
    assert [example["source_row"] for example in stats["bad_examples"]] == [2, 3, 102]
    assert rows[-1]["_source_row"] == 8201
    assert rows[-1]["_source_row_kind"] == "csv_record"
    assert any(r["amount"] == Decimal("9007199254740991.13") for r in rows)


def test_mapped_padding_and_empty_text_are_exact():
    values = ["", None, float("nan"), " NAn ", "nAt", " nan0 ", "ＮＯＮＥ", "NoNe", "SYN-𠮷",
              "\0", "\u200b", "Na N", "０", "0001", "-0.01"]
    values += [ch + " SYN  X " + ch for ch in map(chr, list(range(128)) +
               [0x85, 0xa0, 0x1680, *range(0x2000, 0x200c), 0x2028, 0x2029, 0x202f, 0x205f, 0x3000, 0xfeff])]
    assert native.core.mapped_text(values) == list(map(importer._clean_str, values))
    for extra in (Decimal("1.30"), 0, 0.5, float("inf"), "\ud800", pd.NA):
        assert importer._mapped_text([*values, extra]) == list(map(importer._clean_str, [*values, extra]))


@pytest.mark.parametrize("mode", ["A", "B"])
@pytest.mark.parametrize("context", ["ordinary", "low", "exponents", "rounded", "inexact"])
def test_split_clock_currency_bad_rows_and_decimal_context(monkeypatch, mode, context):
    values = ["", "None", "--", "￥1，234.5", "(9.00)", "-0", "-1.2", "-¥0.00", "1.001", "1.005",
              "1.000", "3.", ".42", "４.５０", "7e3", "00E-03", "1e9999999", "x", "+10.05", "€1", "1,2,3",
              "9007199254740991.13", "9999999999999999.99", "10000000000000000.00", "0" * 84 + "4.2"]
    rows = []
    for index, (cell, flag) in enumerate(product(values, ("支出", "贷", "?", ""))):
        rows.append({"trade_time": "10:11:12", "_time2": "2042-02-29" if index == 0 else "2042-02-28",
                     "trade_no": f"{index:010d}", "self_account": "  SYN-001 ", "counter_account": "SYN-002",
                     "payer_name": "SYN-A", "payee_account": "SYN-003", "currency": " uSd ",
                     "amount": cell, "balance": values[(index + 3) % len(values)], "direction": flag,
                     "income_amt": "2.00" if index % 2 else "", "expense_amt": "1.00" if index % 3 else ""})
    frame = pd.DataFrame(rows, dtype=str)
    frame.index = frame.index + 17
    frame.attrs.update(source_row_kind="worksheet_row", source_sheet="SYN-合成")
    with localcontext() as ctx:
        if context == "low":
            ctx.prec = 3
        elif context == "exponents":
            ctx.Emin, ctx.Emax, ctx.clamp = -1, 3, 1
        elif context == "rounded":
            ctx.traps[Rounded] = True
        elif context == "inexact":
            ctx.traps[Inexact] = True
        result = _check(monkeypatch, frame, mode, {name: name for name in rows[0]})
        if context == "ordinary":
            assert result[0] and all(row["currency"] == "USD" for row in result[0])
            assert result[1]["bad_examples"][0]["reason"] == "交易时间无法解析"
            assert result[1]["bad_examples"][0]["source_row"] == 17
        if context in ("rounded", "inexact"):
            assert result[0] in (Rounded, Inexact)


def test_the_balance_of_a_rejected_row_is_never_quantized(monkeypatch):
    data = {"trade_time": ["bad", "2042-01-01"], "amount": ["2.50", "1.01"],
            "balance": ["5.555", "-0.0"], "payer_account": ["SYN-A"] * 2, "payee_name": ["SYN-B"] * 2}
    with localcontext() as ctx:
        ctx.traps[Rounded] = True
        ctx.traps[Inexact] = True
        rows, stats, _, flags = _check(monkeypatch, pd.DataFrame(data, dtype=str), "A", {key: key for key in data})
    assert stats["skipped"] == 1 and rows[0]["balance"].as_tuple() == Decimal("-0.00").as_tuple()
    assert rows[0]["payee_account"] == "SYN-B" and not any(flags.values())
