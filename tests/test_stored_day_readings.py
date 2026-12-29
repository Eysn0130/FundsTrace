"""A cell a source keeps means the same day to every later reader as to its import. All data is synthetic."""
import json
from datetime import datetime
from decimal import Decimal

import pytest

from app import balance_chain, case_reversals, db, ledger_navigation, table_import, table_structure_reading
from test_feedback31_reference import payload
from test_package_number_sources import LAYOUTS, _rows
from test_trial_pair_comparison import complete, preview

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


def test_only_the_replay_of_an_earlier_version_reads_the_day_as_it_did():
    with table_structure_reading.reading(14):
        assert table_import._time("2026年3月2日10:00:00") == datetime(2026, 3, 21)
    with table_structure_reading.reading(False):  # A closed bank layout.
        assert table_import._time("2026年3月2日10:00:00") == datetime(2026, 3, 2, 10)
        assert table_import._time("2026-3-112:05") is None
    assert not table_structure_reading.parsing()


@pytest.mark.parametrize("suffix", ["csv", "xlsx"])
@pytest.mark.parametrize("layout", ["bank28", "bank31", "bank32", "bank39", "uniform37", "plain"])
def test_every_bank_layout_books_the_day_its_cell_writes(client, make_case, layout, suffix):
    case = make_case("Synthetic day before its clock")
    line = {**next(_rows()), "交易时间": "2026年3月2日10:00:00"}
    view = preview(client, case, payload([line], LAYOUTS[layout], suffix), f"book.{suffix}")
    assert complete(client, case, view)["stage"] == "done"
    assert [str(row["trade_time"]) for row in db.q_raw("select trade_time from flows where case_id=?", [case])] == ["2026-03-02 10:00:00"]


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
