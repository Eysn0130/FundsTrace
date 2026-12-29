"""Every eligible pair is preserved by compression of near-time questions."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from random import Random

import pytest

from app import booking_clocks as clocks, native, same_side_pairs
from benchmarks.upgrade_dense import tables
from test_booking_clocks import _count
from test_cross_source_support import register


def _slot(times):
    return [dict(moment=datetime(2042, 5, 2, 12) + timedelta(microseconds=tick), own="payer",
                 peer="payee", currency="CNY", amount=Decimal("12.34"), named="", paid=True, note="",
                 serial="", moving=False, balance=None, utc=False, id=i+7, documents=frozenset([source]))
            for i, (tick, source) in enumerate(sorted(times))]


def _answers(monkeypatch, slot):
    monkeypatch.setattr(clocks, "_documents", lambda *args: True)
    monkeypatch.setattr(clocks, "_slots", lambda *args: [slot])
    monkeypatch.setattr(clocks, "_midnight", lambda *args: None)
    monkeypatch.setattr(clocks, "_context", lambda *args: ({}, {}))
    options, runs = clocks.compare(1)
    assert not any(options.values())
    expanded = set()
    for a, b in options:
        for left in runs.get(a, [a]):
            for right in runs.get(b, [b]):
                pair = tuple(sorted((left,right)))
                assert pair not in expanded
                expanded.add(pair)
    return expanded


@pytest.mark.parametrize("seed", [1, 13, 92, 215])
def test_two_streams_compete_at_every_position(seed, monkeypatch):
    random = Random(seed)
    precision = seed % 2
    points = [(1_000_000*random.randrange(3_600)+precision, random.randrange(2)) for _ in range(130)]
    points += [(1_000_000*i+precision, i%2) for i in (0, 899, 900, 901, 1800, 1801)]
    points += [(1_000_000*i+precision,s) for i in (37,43,1802) for s in (0,1,1)]
    slot = _slot(points)
    simultaneous = defaultdict(set)
    for row in slot:
        simultaneous[row["moment"]].update(row["documents"])
    complete = {tuple(sorted((a["id"], b["id"]))) for a in slot for b in slot
                if a["documents"] != b["documents"] and len(simultaneous[a["moment"]]) == len(simultaneous[b["moment"]]) == 1
                and timedelta(0) < b["moment"] - a["moment"] <= timedelta(minutes=15)}
    assert _answers(monkeypatch, slot) == complete
    with monkeypatch.context() as compare:
        compare.setattr(native, "core", None)
        assert _answers(compare, slot) == complete
        compare.setattr(clocks, "_weak_blocks", lambda *args: None)
        assert _answers(compare, slot) == complete


def test_opposite_intervals_have_closed_bounds():
    points = sorted([(i, bool(side)) for i in (-901, -900, -1, 0, 1, 899, 900, 901) for side in (0, 1, 1)])
    points = [(t*1_000_000,d) for t,d in points]
    actual = clocks._bands(points)
    for (tick, side), (start, end) in zip(points, actual, strict=True):
        opposite = [at for at, doc in points if doc != side]
        assert opposite[start:end] == [at for at in opposite if abs(tick-at) <= 900_000_000]
    if native.core:
        with pytest.raises(ValueError):
            native.core.cross_bands(points[::-1], 7)


@pytest.mark.parametrize("change", [
    {"balance": Decimal("0")}, {"serial": "13"}, {"peer":"other"}, {"named":"Other"},
    {"documents":frozenset({1,3})}, {"documents":frozenset({4})},
    {"moment": datetime(2042, 5, 2)}, {"moment": datetime(2042, 5, 2, 12, microsecond=123)}])
def test_unlike_evidence_goes_through_all_checks(change):
    slot = _slot([(1_000_000*i, i%2) for i in range(99)])
    slot[0].update(change)
    slot.sort(key=lambda row: row["moment"])
    runs = {}
    assert clocks._weak_blocks(slot, runs) is None and not runs


@pytest.mark.parametrize("n", [65, 2000])
def test_dense_distinct_times_keep_every_position(n):
    slot = _slot([(i*100, i%2) for i in range(1, 2*n+1)])
    runs = {}
    result = clocks._weak_blocks(slot, runs)
    assert [row["id"] for row in result] == [7, 8]
    assert runs == {7: list(range(7, 7+2*n, 2)), 8: list(range(8, 8+2*n, 2))}


def test_clock_bands_in_the_import_and_last_page(client, make_case, monkeypatch):
    n = 91
    calls = []
    if native.core is not None:
        bands = native.core.cross_bands

        def recorded(points, radius):
            calls.append((len(points), radius))
            return bands(points, radius)
        monkeypatch.setattr(native.core, "cross_bands", recorded)
    case = int(make_case())
    for table in tables("adjacent", n):
        register(client, case, table)
    assert _count(client, case) == (n*2, {"CNY": "2245.88"})
    if native.core is not None:
        assert (n*2, 900_000_000) in calls
    [group] = same_side_pairs.undecided_groups(case)
    url = f"/api/v1/cases/{case}/same-side-groups/{group['group_key']}/pairs"
    result = client.get(url, params={"offset":n*n-3,"limit":10}).raise_for_status().json()
    assert result["total"] == n*n and len(result["items"]) == 3
    assert all(p["judged"] is None and p["relation"] == "clock" for p in result["items"])

def test_whole_slot_consumed_by_twins_or_beyond_window(monkeypatch):
    points = [(1_000_000*i, doc) for i in range(32) for doc in (0, 1)]
    assert not _answers(monkeypatch, _slot(points))
    assert not _answers(monkeypatch, _slot([(1_000_000*i, 0) for i in range(32)] + [(1000_000_000, 1)]))
