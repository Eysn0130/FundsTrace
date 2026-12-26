"""Cell texts, amounts and times read by the Rust module against the Python code that defines them."""
import ast
from datetime import datetime
from decimal import Context, Decimal, localcontext, ROUND_DOWN, ROUND_UP
from itertools import islice
import os
from pathlib import Path
import random
import re
import warnings

import pytest

from app import bank_posting_pairs, money, native, table_import, table_structure_reading

try:
    from app import _native as rust
except ImportError:
    if os.environ.get(native.SETTING) == "1":
        raise
    rust = None
pytestmark = pytest.mark.skipif(rust is None, reason="run scripts/build_native.py first")
YUAN = {"factor": Decimal("1")}


@pytest.fixture
def same(monkeypatch):
    """Both readings of one value, equal in value, type and writing; whether Rust gave it."""
    def compare(call, name, *args, **kwargs):
        results = []
        for module in (rust, None):
            monkeypatch.setattr(table_import, "_native", module)
            monkeypatch.setattr(table_structure_reading, "_native", module)
            result = call(*args, **kwargs)
            results.append((repr(result), type(result)))
        assert results[0] == results[1], args
        try:
            getattr(rust, name)(args[0])
        except rust.Declined:
            return False
        return True
    return compare


TEXTS = ((table_structure_reading.plain, "plain_text"), (table_import._norm, "heading_text"))


@pytest.mark.parametrize("call,name", TEXTS)
def test_every_character_alone(call, name, monkeypatch):
    read, written = [], []
    for module, found in ((rust, read), (None, written)):
        monkeypatch.setattr(table_import, "_native", module)
        monkeypatch.setattr(table_structure_reading, "_native", module)
        found.extend(call(chr(code)) for code in range(0x110000))
    assert read == written


@pytest.mark.parametrize("call,name", TEXTS)
def test_characters_together(call, name, same):
    taken = []
    for code in range(0x110000):
        try:
            getattr(rust, name)(chr(code))
            taken.append(chr(code))
        except rust.Declined:
            pass
    assert len(taken) > 20_000
    assert same(call, name, "".join(taken))
    rng = random.Random(7)
    for _ in range(3000):
        assert same(call, name, "".join(rng.choices(taken, k=rng.randrange(12))))
    # Marks that combine with the character before them.
    for text in ("e\u0301", "か\u3099", "\u1100\u1161", "交易\u0301", "İ", "ΑΣ", "\ud800"):
        assert not same(call, name, text)


def test_text_of_other_types(same):
    class Named(str):
        def __str__(self):
            return "交易 日期"

    assert table_structure_reading.plain(None) == ""
    for value in (Named("甲"), 12, None, 1.5):
        found = []
        for module in (rust, None):
            table_import._native, kept = module, table_import._native
            try:
                found.append(table_import._norm(value))
            finally:
                table_import._native = kept
        assert found[0] == found[1]


def amounts():
    yield from ("0", "-0", "+0.0", "-0.00", "1", "1.", "1.5", "1.50", "1.505", ".5", "-.5", "007.10", "+-1", "--1", "", "-", "+", ".",
                "1,234", "1,234.5", "1,234.", "12,34", "1234,567", ",123", "1,,234", "0,123", "-1,234,567.89", "+1,234.50",
                "999999999999999", "999999999999999.99", "9999999999999999.99", "10000000000000000", "999,999,999,999,999.99",
                "9,999,999,999,999,999.99", "1e3", "1E-2", "１２３", "1，234", "¥5.00", "￥1,234.50", "(5.00)", "1 234", "٣", "12٣", "1_000",
                "NaN", "Infinity", "1.2.3", "5-", "收入5", "1,234.5.6", "1.2,345", "1" * 300)
    rng = random.Random(11)
    for _ in range(20000):
        yield "".join(rng.choices("0123456789", k=rng.randrange(1, 18))) + rng.choice(("", ".", ".0", ".12", ".123"))
        yield "".join(rng.choices("0019,,.-+", k=rng.randrange(1, 9)))


def test_amounts(same):
    taken = sum(same(table_import._historical_money, "plain_amount", text, YUAN) for text in amounts())
    assert taken > 10_000
    assert table_import._historical_money("1.50", {"factor": Decimal("10000")}) == (Decimal("15000.00"), None)
    assert table_import._historical_money("1.50", {"factor": None}) == (None, "unknown_unit")


def moments():
    yield from ("", "2024-02-29", "2023-02-29", "1900-02-29", "0000-01-01", "0001-01-01", "9999-12-31 23:59:59", "2024-13-01", "2024-00-10",
                "2024-01-05 24:00:00", "2024-01-05 23:60:00", "2024-01-05 23:59:60", "2024-01-05T09:05", "2024/01.05 09:05:03",
                "2024-1-5", "2024-1-112:05", "2024-01-059:05", "2024-01-05  9:05", "2024-01-05 09:05:03.5", "2024年01月05日", "2024年1月1日12:05:03",
                "20240105", "20240105090503", "20240105 090503", "20240105 09:05:03", "20240105 240503", "20241123235960", "20240105T090503",
                "20240230", "2024-01-05 09.05.03", "２０２４０１０５", "2024010509050", "12345678", "00000000", "62220202", "2024-01-05\n09:05")
    rng = random.Random(13)
    for _ in range(20000):
        year, month, day = rng.choice((1, 1999, 2024, 9999)), rng.randrange(0, 14), rng.randrange(0, 33)
        hour, minute, second = rng.randrange(0, 26), rng.randrange(0, 62), rng.randrange(0, 63)
        form = rng.choice(("%04d%02d%02d%02d%02d%02d", "%04d%02d%02d %02d%02d%02d", "%04d-%02d-%02d %02d:%02d:%02d", "%04d/%02d/%02dT%02d:%02d:%02d",
                           "%04d.%02d-%02d %02d:%02d:%02d", "%d-%d-%d %d:%d:%d", "%04d%02d%02d %02d:%02d:%02d"))
        text = form % (year, month, day, hour, minute, second)
        yield text
        yield text[:rng.randrange(4, len(text) + 1)]
        place = rng.randrange(len(text))
        yield text[:place] + rng.choice("0- :.T/x日") + text[place + 1:]


@pytest.mark.parametrize("compact", [False, True])
def test_moments(same, compact):
    taken = sum(same(table_import._historical_time, "plain_moment", text, compact_dated_clock=compact) for text in moments())
    assert taken > 5_000
    assert table_import._historical_time("20240105090503") == datetime(2024, 1, 5, 9, 5, 3)


def written_in_the_tests():
    """Every text the test files and their tables write, whole and cell by cell, and every number."""
    found = set()
    for path in sorted(Path(__file__).parent.rglob("*")):
        if path.suffix == ".py":
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                values = [node.value for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(node, ast.Constant)]
            found.update((type(value), value) for value in values if type(value) in (int, float))
            texts = [value for value in values if isinstance(value, str)]
        elif path.suffix in {".csv", ".json", ".txt", ".tsv"}:
            texts = [path.read_text(encoding="utf-8", errors="replace")]
        else:
            continue
        for text in texts:
            found.update((str, part.strip()) for part in (text, *re.split(r'[,\t\n"]', text), *text.split("\n")) if len(part) < 400)
    return [value for _, value in found]


# Writings Rust has to read as Python does or leave to it: signs, brackets, widths, exponents, serial days, zones.
FORMS = ("5.00-", "1,234.56-", "－5.00", "−5.00", "（5.00）", "(1,234.56)", "[5]", "<5>", "１，２３４．５６", "1.23E+05", "-1e-3", "1E400",
         "45296", "45296.5", "45296.378506944", "24-01-05", "24/1/5", "05/01/2024", "01-05-24 09:05", "240105", "2024-01-05T09:05:03Z",
         "2024-01-05 09:05:03+08:00", "2024-01-05T09:05:03.123+0800", "2024-01-05 09:05:03 UTC", "1 234.56", "1\u00a0234.56", "1\u3000234",
         "1'234.56", "1.234,56", "20240105 ", "2024 01 05", "2024- 01-05", "5 .00", "- 5.00", "+ 5", "0x10", "1/2", "5元", "5.00CR", "5.00DR",
         "123456789012345", "1234567890123456", "12345678901234567.89", "0" * 40 + "5.00", "5." + "0" * 40, "6222020200012345678", "1,234,567,890,123,456.78")


def test_every_form_the_tests_write(same):
    values = written_in_the_tests() + list(FORMS) + [Decimal("1.50"), Decimal("1E+3"), 1234.5, 1e22, True, None, datetime(2024, 1, 5, 9, 5)]
    assert len(values) > 20_000
    for value in values:
        text = table_import._text(value)
        for factor in ("1", "10000"):
            same(lambda _: table_import._money(value, {"factor": Decimal(factor)}), "plain_amount", text)
        for compact in (False, True):
            same(lambda _: table_import._time(value, compact_dated_clock=compact), "plain_moment", text)
        same(table_structure_reading.plain, "plain_text", text)
        same(lambda _: table_import._norm(value), "heading_text", text)


PLAIN = {"45296", "45296.5", "240105", "123456789012345"}


@pytest.mark.parametrize("text", FORMS)
def test_a_form_that_needs_a_rule_is_left_to_python(text):
    """A bare number is an amount only where the column is one; nothing of this list is a day."""
    for call in (rust.plain_moment,) if text in PLAIN else (rust.plain_amount, rust.plain_moment):
        with pytest.raises(rust.Declined):
            call(text)


@pytest.mark.parametrize("version", [False, True, *range(1, table_structure_reading.VERSION + 1)])
@pytest.mark.parametrize("fixed", [False, True])
@pytest.mark.parametrize("historical", [False, True])
def test_every_reading_version(version, fixed, historical, same):
    """The rules a source was read by decide other spellings; what Rust answers is the same under all of them."""
    texts = [*FORMS, *islice(amounts(), 1500), *islice(moments(), 1500), "帐户 名称", "账-户", "无", "--", "NULL"]
    with table_structure_reading.reading(version, fixed=fixed), table_import.historical_cell_reading(historical):
        assert sum(same(lambda _: table_import._money(text, YUAN), "plain_amount", text) for text in texts) > 500
        for text in texts:
            for order in (None, "dmy", "mdy"):
                same(lambda _: table_import._time(text, day_month=order), "plain_moment", text)
            same(table_import._norm, "heading_text", text)
            same(table_structure_reading.plain, "plain_text", text)


def test_factors(same):
    for factor in (1, Decimal("1.0"), Decimal("0.01"), Decimal("10000"), 100):
        for text in ("5", "5.00", "-1,234.5", "0.00"):
            same(lambda _: table_import._historical_money(text, {"factor": factor}), "plain_amount", text)
    for module in (rust, None):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(table_import, "_native", module)
            with pytest.raises(TypeError):
                table_import._historical_money("5.00", {"factor": 1.0})


def alike(name, module, call, value, monkeypatch):
    """The result or refusal of both readings, equal in value, type and writing; whether Rust gave it."""
    found = []
    for used in (rust, None):
        monkeypatch.setattr(module, "_native", used)
        try:
            result = call(value)
        except Exception as error:
            result = error
        found.append((repr(result), type(result)))
    assert found[0] == found[1], repr(value)
    try:
        getattr(rust, name)(value)
    except rust.Declined:
        return False
    return True


def test_exact_money(monkeypatch):
    class Written(str):
        pass

    class Amount(Decimal):
        pass

    texts = [*amounts(), *FORMS, " 5.00", "5.00\n", "\ud800"]
    decimals = [Decimal(text) for text in ("0", "0.00", "-0.00", "-0.01", "0.000", "1.50", "1.5", "-1.50", "1.505", "1E+3", "1E-2", "1E-7", "0E-9", "0E+5",
                "123456789012345.67", "1234567890123456.78", "1E+40", "NaN", "sNaN", "-Infinity")]
    others = [None, True, 0, 5, -5, 10**40, 1.5, b"5.00", ["5.00"], Written("5.00"), Amount("5.00"), Amount("-0.00")]
    for value in (*others, *decimals):
        alike("money_decimal", money, money.money_decimal, value, monkeypatch)
    assert sum(alike("money_decimal", money, money.money_decimal, text, monkeypatch) for text in texts) > 10_000
    # The precision and rounding of the caller do not reach the result.
    for context in (Context(prec=3), Context(prec=60, rounding=ROUND_UP), Context(prec=1, rounding=ROUND_DOWN, clamp=1)):
        with localcontext(context):
            for value in (*decimals, *texts[:200]):
                alike("money_decimal", money, money.money_decimal, value, monkeypatch)
    kept = [Decimal(number).scaleb(-2) for number in range(-1200, 1200)]
    assert sum(alike("money_decimal", money, money.money_decimal, value, monkeypatch) for value in kept) == len(kept)


def test_identifiers(monkeypatch):
    class Written(str):
        pass

    call = bank_posting_pairs._identifier
    rng = random.Random(17)
    values = [None, 5, b"1", Written(" A1 "), Written("0"), "", " ", "0", "0.0-_ 0", "000", "0001", " A1 ", "\x1cA1\t", "A\x001", "A\u200b1", "\u200bA1", "null", "NULL", "NaN", "n/a", "N/A",
              "Unknown", "unknown1", "未知", "不详", "无", "无1", "---", "...", "a", "é1", "１２３", "ﬀ", "K", "A" * 128, "A" * 129, " " + "A" * 128 + " ",
              "甲" * 128, "甲" * 129, "\ud800", *(value for value in written_in_the_tests() if isinstance(value, str)),
              *("".join(rng.choices("0a -_./\t甲é\x7f", k=rng.randrange(6))) for _ in range(20000)), *map(chr, range(0x110000))]
    assert sum(alike("identifier", bank_posting_pairs, call, value, monkeypatch) for value in values) > 30_000
