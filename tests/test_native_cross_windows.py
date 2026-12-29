"""The native window enumerates candidates, never resolves a booking."""
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from itertools import combinations
from random import Random

import pytest

from app import booking_clocks as clocks, native
from test_booking_clocks import _count, _source, _ticked
from test_cross_source_support import register

pytestmark = pytest.mark.skipif(native.core is None, reason="build the Rust time-window index")


def test_product_calls_the_bounded_native_index(client, make_case, monkeypatch):
    build = native.core.CrossWindows
    calls = []

    def recorded(points, near, horizon):
        calls.append((len(points), near, horizon))
        return build(points, near, horizon)

    monkeypatch.setattr(native.core, "CrossWindows", recorded)
    case = make_case("SYN clock production path")
    for side in (0, 1):
        register(client, case, _source(f"clock{side}", _ticked(0, side)))
    assert _count(client, case) == (5, {"CNY": "53.05"})
    assert (2, 900_000_000, 86_400_000_000) in calls


@pytest.mark.parametrize("seed", (4, 19, 114, 968))
def test_native_visits_every_eligible_pair_at_every_precision(seed):
    rng = Random(seed)
    slot = []
    for turn in range(210):
        microseconds = rng.choice([0, 0, 0, 1, 750_700])
        moment = datetime(1989, 9, 2, 23, 59, 59) + timedelta(seconds=rng.choice(
            [0, 1, 2, 899, 900, 901, 86399, 86400, rng.randrange(200000)]), microseconds=microseconds)
        row = dict(own="SYN", amount=Decimal("4.87"), currency="USD", paid=True, utc=True, moment=moment,
                   documents=frozenset(rng.choices([1, 2, 3, 4, 5], k=1+turn % 2)),
                   serial=rng.choice(["", "", "SYN-012345678", "SYN-12345678", "44917302683527"]),
                   balance=rng.choice([None, None, Decimal("0.00"), Decimal("97631254491234.19"),
                                       Decimal("97631254491234.18"), Decimal("-3.71")]),
                   moving=rng.choice([True, False]), peer=rng.choice(["", "P", "Q"]),
                   named=rng.choice(["", "N", "N*"]), note=rng.choice(["", "S", "T"]))
        slot.append(row)
    slot.sort(key=lambda r: r["moment"])
    numbers = {clocks.overlap._number_reading(row["serial"]) for row in slot if row["serial"]}
    issued = {("SYN", key): numbers for key in (1, 2, 4, 5)}

    def outcomes(positions):
        result = {}
        for i, j in positions:
            left, right = slot[i], slot[j]
            if left["documents"].isdisjoint(right["documents"]):
                grade = clocks._grade(left, right, issued, {})
                if grade is not None:
                    assert (i, j) not in result
                    result[i, j] = grade
        return result

    expected = outcomes(combinations(range(len(slot)), 2))
    assert set(expected.values()) == {False, True}
    with localcontext() as context:
        context.prec = 3
        assert outcomes(clocks._nearby(slot)) == expected


def test_every_bounded_page_is_distinct_across_equal_keys():
    data = [(i//20, i % 3, 10, 12, 0) for i in range(244)]
    index = native.core.CrossWindows(data, 3, 7)
    seen = []
    while page := index.page(37):
        assert len(page) <= 37
        seen.extend(page)
    expected = [(i, j) for i, j in combinations(range(len(data)), 2)
                if i % 3 != j % 3 and 0 < j//20 - i//20 < 7]
    assert sorted(seen) == expected
    assert index.page(37) == []
    for limit in (0, 65537):
        with pytest.raises(ValueError):
            index.page(limit)
    with pytest.raises(ValueError):
        native.core.CrossWindows(data[::-1], 3, 7)
    with pytest.raises(ValueError):
        native.core.CrossWindows([], 7, 7)
