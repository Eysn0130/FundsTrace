"""Auxiliary readers of original clocks read a 00:00:00 without an offset as playback does: only its date.

A written midnight is mostly a time of day a system dropped and cannot restore,
so these readers do not order it against records of its day by the clock, and
report it as a possible date. Explicit offsets and other clocks keep their
precision. Every value below is synthetic and chosen by hand.
"""
from datetime import datetime

import pytest

from app import posting_balance_witness, table_import
from app.services import import_row_clock, trial_pair_comparison, trial_pair_decision

WITNESS_HEADERS = ["交易账号", "交易时间", "收付标志", "交易金额", "交易余额", "交易币种"]


def witness(stamp):
    """000001's statement: 03-03 10:00 +10.00, R3 ``stamp`` +5.00, R4 03-04 09:00 -3.00 (the target), 03-05 +1.00."""
    rows = [WITNESS_HEADERS, ["000001", "2026-03-03 10:00:00", "收", "10.00", "110.00", "CNY"],
            ["000001", stamp, "收", "5.00", "115.00", "CNY"], ["000001", "2026-03-04 09:00:00", "付", "3.00", "112.00", "CNY"],
            ["000001", "2026-03-05 10:00:00", "收", "1.00", "113.00", "CNY"]]
    result = posting_balance_witness.inspect(rows, 4)
    assert result["available"], result
    return result["groups"]


@pytest.mark.parametrize("stamp,groups", [
    # R3 may lie anywhere in 03-04, before or after R4: it joins R4's time.
    ("2026-03-04 00:00:00", [[2], [3, 4], [5]]),
    ("2026-03-04", [[2], [3, 4], [5]]),
    ("2026-03-04 08:00:00", [[3], [4], [5]]),
])
def test_the_balance_witness_page_does_not_order_a_written_midnight_before_its_day(stamp, groups):
    assert witness(stamp) == groups


def recorded(stamp):
    labels = ["交易时间", "付款账号", "收款账号", "交易金额", "交易币种"]
    header = [{"column": index, "value": value, "kind": "text"} for index, value in enumerate(labels, 1)]
    cells = [{"column": index, "value": value, "kind": "text"} for index, value in enumerate([stamp, "SYN-A", "SYN-B", "1.00", "CNY"], 1)]
    result = {"witnesses": [], "state": "pending", "value": None, "reason": "header_unproved"}
    import_row_clock.resolve(header, cells, table_import.PROFILE, result, "csv")
    return {key: result[key] for key in ("state", "reason", "value", "trade_time_precision", "resolution")}


@pytest.mark.parametrize("stamp,expected", [
    ("2026-03-04 00:00:00", ("pending", "date_only", "2026-03-04", "date_or_midnight", "day")),
    ("2026-03-04", ("pending", "date_only", "2026-03-04", "date", "day")),
    ("2026-03-04 09:00:00", ("reported", "source_clock", "2026-03-04 09:00:00", "time", "second")),
    ("2026-03-04T00:00:00+08:00", ("reported", "source_clock", "2026-03-04 00:00:00+08:00", "time", "second")),
])
def test_the_recorded_clock_reports_a_written_midnight_as_a_possible_date(stamp, expected):
    assert tuple(recorded(stamp).values()) == expected


def test_trial_ledger_neighbours_need_a_proved_order_on_every_day_they_span():
    """One account's statement: 03-03 10:00, 03-04 00:00:00, 03-04 09:00, 03-05 10:00, 03-06 10:00."""
    width = 21
    def row(stamp):
        values = [""] * width
        values[1], values[2], values[12] = "000001", stamp, "CNY"
        return values
    stamps = ["2026-03-03 10:00:00", "2026-03-04 00:00:00", "2026-03-04 09:00:00", "2026-03-05 10:00:00", "2026-03-06 10:00:00"]
    raw = {1: ["header"] * width, **{number: row(stamp) for number, stamp in enumerate(stamps, 2)}}
    # Any of 03-04's records may be the last of that day, so no record next to that day has a proved neighbour.
    assert trial_pair_comparison._feedback_ledger_neighbors(raw, width) == {}
    raw[3] = row("2026-03-04 08:00:00")
    assert trial_pair_comparison._feedback_ledger_neighbors(raw, width) == {3: (2, 4), 4: (3, 5), 5: (4, 6)}


def test_trial_book_ranks_share_one_rank_across_a_day_with_a_written_midnight():
    book = {"P1": {"trade_time": datetime(2026, 3, 4), "trade_time_utc": None},
            "P2": {"trade_time": datetime(2026, 3, 4, 9), "trade_time_utc": None},
            "P3": {"trade_time": datetime(2026, 3, 5, 10), "trade_time_utc": None}}
    assert trial_pair_decision._book_clocks(book) == {"P1": "2026-03-04", "P2": "2026-03-04", "P3": "2026-03-05 10:00:00"}
    book["P1"]["trade_time"] = datetime(2026, 3, 4, 8)
    assert trial_pair_decision._book_clocks(book) == {
        "P1": "2026-03-04 08:00:00", "P2": "2026-03-04 09:00:00", "P3": "2026-03-05 10:00:00"}
    book["P3"]["trade_time_utc"] = datetime(2026, 3, 5, 2)
    assert trial_pair_decision._book_clocks(book) == {}
