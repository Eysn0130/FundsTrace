"""A large sheet lets its rows go as they are read. What a later row asks of them is answered as in a short sheet."""
import datetime as dt
import io
import zipfile

import pytest

from app import native, statement_field_plan, table_archive, table_import
from app.read_rows import ReadRows

OWN, OTHER = "6222000000000018", "6222000000000026"
HEADERS = ["交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "余额", "币种", "摘要"]


def _rows(count, line=None, after=0, codes=("CNY",)):
    rows, balance = [], 90000
    for number in range(1, count + 1):
        balance -= number
        when = dt.datetime(2026, 3, 1, 9) + dt.timedelta(hours=number)
        rows.append([f"{when:%Y-%m-%d %H:%M:%S}", OWN, OTHER, "支出", f"{number}.00", f"{balance}.00", codes[number % len(codes)], "转账"])
        if number == after:
            rows.append([line, *[""] * 7])
    return rows


def _parse(rows):
    """An archive, as an ordinary upload reads it: there the rows are let go."""
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("流水.csv", ("\n".join(",".join(row) for row in rows) + "\n").encode("utf-8-sig"))
    packed.seek(0)
    return table_archive.parse(packed, profile=table_import.BANK_SOURCE_ARCHIVE_PROFILE, ordinary_source_posting=True,
                               amount_sign=True, structure_reading=True)


@pytest.mark.parametrize("line", ["（美元）", "(USD)"])
@pytest.mark.parametrize("count,after", [(40, 10), (220, 80), (700, 80)])
def test_a_bracketed_currency_between_payments_is_ignored_in_a_table_of_any_length(count, after, line):
    plan = _parse([HEADERS, *_rows(count, line, after)])
    assert len(plan["rows"]) == count


@pytest.mark.parametrize("line", ["（美元）", "美元账户", "币种：美元", "第2页", ""])
@pytest.mark.parametrize("codes", [("CNY",), ("CNY", "USD")])
def test_letting_rows_go_changes_nothing(monkeypatch, line, codes):
    table = [["合成银行账户交易明细", *[""] * 7], [f"账号：{OWN}", *[""] * 7], HEADERS, *_rows(180, line, 70, codes),
             ["合成银行账户交易明细", *[""] * 7], HEADERS, *_rows(400, codes=codes)[180:]]
    plan = _parse(table)
    monkeypatch.setattr(ReadRows, "let_go", lambda self, at: None)
    kept = _parse(table)
    assert list(plan["rows"]) == list(kept["rows"]) and list(plan["records"]) == list(kept["records"])


def test_a_row_let_go_is_read_as_before():
    rows = [[number, f"第{number}行", None, dt.datetime(2026, 1, 1)] for number in range(700)]
    kept = ReadRows(rows)
    for at in range(600):
        if at != 300:
            kept.let_go(at)
    assert all(type(row) is int for row in list.__getitem__(kept, slice(0, 300)))  # Only the packed block is held.
    assert list(kept) == rows and list(reversed(kept)) == rows[::-1]
    assert kept[3] == rows[3] and kept[-698] == rows[2] and kept[5:610:7] == rows[5:610:7] and len(kept) == 700


@pytest.mark.skipif(native.module is None, reason="build the enabled module with scripts/build_native.py")
def test_an_archive_is_still_read_by_the_native_module(monkeypatch):
    read, prepare = [], statement_field_plan.prepare

    def counted(rows, start, *rest):
        found = prepare(rows, start, *rest)
        read.extend(line for line in found.projected if line) if found else None
        return found
    monkeypatch.setattr(statement_field_plan, "prepare", counted)
    table = [HEADERS, *_rows(700)]
    plan = _parse(table)
    assert len(read) == 700
    monkeypatch.setattr(statement_field_plan, "prepare", lambda *_: None)
    assert list(_parse(table)["rows"]) == list(plan["rows"])


def test_rows_let_go_keep_the_batch_readers(monkeypatch):
    asked = []

    class Module:
        class Declined(Exception):
            pass

        @staticmethod
        def statement_tokens(rows, fields):
            asked.append(rows)
            return {}, {}
    monkeypatch.setattr(native, "module", Module)
    rows = ReadRows([["2026-03-01"]] * 700)
    for at in range(256):
        rows.let_go(at)
    with table_import._token_window():
        table_import._prime_window(rows, 200, {"trade_time": [{"index": 0}]})
    assert asked == [[["2026-03-01"]] * 256]
