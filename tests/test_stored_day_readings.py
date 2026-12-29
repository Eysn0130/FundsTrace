"""A cell a source keeps means the same day to every later reader as to its import. All data is synthetic."""
import json
from datetime import datetime
from decimal import Decimal

import pytest

from app import balance_chain, case_reversals, db, ledger_navigation, table_import, table_structure_reading

# (cell as written, what an import reads in it)
CELLS = [
    ("2026年3月2日10:00:00", "2026-03-02 10:00:00"), ("2026年3月1日20:05", "2026-03-01 20:05:00"),
    ("2026年3月2日00:00:00", "2026-03-02 00:00:00"), ("2026年3月2日1:05", "2026-03-02 01:05:00"),
    ("2026年3月12日1:05", "2026-03-12 01:05:00"), ("2026年3月2日1时5分", "2026-03-02 01:05:00"),
    ("2026年3月2日10点05分", "2026-03-02 10:05:00"), ("2026-3-2T1:05", "2026-03-02 01:05:00"),
    ("20260302100000", "2026-03-02 10:00:00"), ("20260302 9时05分", "2026-03-02 09:05:00"),
    ("2026-3-112:05", None), ("2026年3月112:05:03", None)]


def _stamp(text):
    return text and datetime.fromisoformat(text)


@pytest.mark.parametrize("cell, read", CELLS)
def test_a_kept_cell_is_read_after_its_import_as_by_it(cell, read):
    with table_structure_reading.reading(True):
        assert table_import._time(cell) == _stamp(read)
    assert table_import._time(cell) == _stamp(read)


def test_a_parse_decides_for_itself_how_it_reads():
    for version in (False, 14):  # A layout outside the reading as up to amount-sign reading 28, and an earlier replay.
        with table_structure_reading.reading(version):
            assert table_import._time("2026年3月2日10:00:00") == datetime(2026, 3, 21)
    # Such a layout since then; an earlier version of the structure reading is replayed as it was all the same.
    for version, day in ((False, datetime(2026, 3, 2, 10)), (14, datetime(2026, 3, 21))):
        with table_structure_reading.reading(version, days=True):
            assert table_import._time("2026年3月2日10:00:00") == day
    assert not table_structure_reading.parsing()


def _clocks(cell):
    return json.dumps({"values": [{"role": "transaction", "wall_clock": cell, "utc": None}]}, ensure_ascii=False)


@pytest.mark.parametrize("cell, read", CELLS)
def test_a_row_out_of_the_count_stands_on_its_own_day(monkeypatch, cell, read):
    """The three readers of rows that no import posted: waiting rows, reversals and rows nobody could read."""
    facts = json.dumps({"account": "SYN-A", "amount": "50.00"})
    row = {"clocks": _clocks(cell), "limited": None, "clocks_limited": None, "facts": facts, "blank": False, "pending": None,
           "evidence": None, "e": None, "issues": "missing_direction", "source_id": "SYN", "member_path": "", "own": None,
           "written": [], "told": False, "other_end": None, "reason_code": "missing_direction", "question": None, "canonical": "CNY",
           **{field: None for field in balance_chain.REVERSAL_DETAILS}}
    monkeypatch.setattr(db, "q_raw", lambda *_: [dict(row)])
    monkeypatch.setattr(balance_chain, "reversal_break", lambda _: True)
    monkeypatch.setattr(ledger_navigation, "_columns", lambda _: (False, False, False))
    assert case_reversals._shown(row) == ("SYN-A", Decimal("50.00"), _stamp(read))
    [(*_, first, last)] = balance_chain.reversed_apart("SYN")
    assert first == _stamp(read) and (last and last.date()) == (first and first.date())
    [waiting] = ledger_navigation.waiting_rows("SYN")
    assert _stamp(read) in tuple(waiting)
