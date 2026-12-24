"""Contract of ``app/ledger_joinings.py``: every way the rows of an interval may join, or the word that some are
missing. Synthetic rows only; the answers of the random ledgers are found without the module."""
import random
import time
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime, timedelta
from itertools import product

import pytest

from app.ledger_joinings import joinings, joinings_of
from app.ledger_sequences import ECHO_REACH, Row, rebuild
from tests.test_ledger_sequences_oracle import ledger as small_ledger
from tests.test_ledger_sequences_oracle import joined, steps_of, stories

DAY, SECOND = datetime(2026, 5, 19), timedelta(seconds=1)


def at(second, move, balance, key, until=None):
    return Row(key, DAY + second * SECOND, DAY + (second if until is None else until) * SECOND,
               move if isinstance(move, tuple) else (move,), balance)


def second(number):
    return DAY + number * SECOND, DAY + number * SECOND


def names(found):
    return [tuple(tuple(row[0] for row in chain.rows) for chain in way.chains) for way in found.ways]


def gaps(found):
    return [tuple(gap for chain in way.chains for gap in chain.gaps) for way in found.ways]


def test_both_orders_of_a_round_are_listed_and_neither_has_a_gap():
    """100 -> 90 -> 100 -> 120 -> 100 in one second: which round came first is not told, and it does not matter."""
    ledger = rebuild([at(0, -1, 100, "before"), at(60, -10, 90, 1), at(60, +10, 100, 2), at(60, +20, 120, 3),
                      at(60, -20, 100, 4), at(120, -5, 95, "after")])
    found = joinings(ledger, *second(60))
    assert sorted(names(found)) == [(("before", 1, 2, 3, 4, "after"),), (("before", 3, 4, 1, 2, "after"),)]
    assert found.complete and found.closed and gaps(found) == [(), ()]
    row = joinings_of(ledger, 1)
    assert set(names(row)) == {(("before", 1, 2),), ((4, 1, 2),)} and row.closed


def test_a_gap_that_may_lie_in_two_places_is_shown_in_both():
    ledger = rebuild([at(0, -1, 100, "before"), at(60, -10, 90, 1), at(60, +10, 100, 2), at(120, -5, 85, "after")])
    found = joinings(ledger, *second(60))
    # Behind the round or in front of it; and as nothing holds the round there, more may be hidden.
    assert set(gaps(found)) == {((2, "after", -10),), (("before", 2, -10),)}
    assert not found.complete and found.reasons == ("loose_edge",) and not found.closed


def test_a_round_printed_again_is_listed_with_and_without_the_second_print():
    rows = [at(0, -1, 100, "before"), at(60, -10, 90, 1), at(61, +10, 100, 2), at(62, -10, 90, "1b"), at(63, +10, 100, "2b"),
            at(90, -5, 95, "after")]
    found = joinings(rebuild(rows), DAY + 60 * SECOND, DAY + 63 * SECOND)
    assert found.closed and {way.left_out for way in found.ways} >= {(), ("1b", "2b"), (1, 2)}
    # A print that leaves a gap is shown both ways too: the balances do not say that it is one.
    rows = [at(0, -1, 100, "before"), at(60, -10, 90, 1), at(62, -10, 90, "1b"), at(120, -5, 85, "after")]
    found = joinings(rebuild(rows), DAY + 60 * SECOND, DAY + 62 * SECOND)
    assert found.complete and not found.closed and sorted(map(len, gaps(found))) == [0, 0, 1]


def test_more_ways_than_asked_for_are_not_complete():
    rows = [at(0, -1, 100, "before"), at(120, -5, 95, "after")]
    for turn in range(5):
        rows += [at(60, +10 + turn, 110 + turn, (turn, "in")), at(60, -10 - turn, 100, (turn, "out"))]
    ledger = rebuild(rows)
    found = joinings(ledger, *second(60), limit=20)
    assert len(found.ways) == 20 and not found.complete and found.reasons == ("limit",)
    assert found.closed and ledger.span(*second(60)).state == "closed"         # proved without listing them
    apart = [at(121, -5, 90, "after") if row.key == "after" else row for row in rows]
    assert not joinings(rebuild(apart), *second(60), limit=20).closed
    assert len(joinings(ledger, *second(60), limit=200).ways) == 120


def test_what_cannot_be_looked_through_is_never_closed():
    unread = Row("x", DAY + 60 * SECOND, DAY + 60 * SECOND, (-20,))
    rows = [at(0, -1, 100, "before"), at(60, -10, 90, 1), at(120, -5, 85, "after")]
    assert joinings(rebuild(rows), *second(60)).closed
    for more, reason in ((unread, "unread_row"), (Row("y", None, None, (10,), 7), "undated_row")):
        found = joinings(rebuild([*rows, more]), *second(60))
        assert not found.closed and reason in found.reasons
    assert joinings_of(rebuild([*rows, unread]), "x").reasons == ("no_balance",)
    assert joinings_of(rebuild(rows), "nobody").reasons == ("unknown_row",)
    assert not joinings(rebuild(rows), *second(0)).closed and not joinings(rebuild(rows), *second(120)).closed
    assert not joinings(rebuild([]), *second(0)).closed
    with pytest.raises(ValueError):
        joinings(rebuild(rows), DAY + SECOND, DAY)


def test_a_round_at_the_end_may_hide_a_lost_row():
    """100 -> 110 -> 120, then +10 lost and 130 -> 120 -> 130: read the other way round nothing seems missing."""
    ledger = rebuild([at(61, +10, 110, 1), at(62, +10, 120, 2), at(103, -10, 120, 3), at(103, +10, 130, 4)])
    found = joinings(ledger, *second(62))
    assert not found.complete and "loose_edge" in found.reasons


def test_every_series_of_a_shared_key_shows_its_own_gaps():
    rows = [at(0, +10, 110, "a1"), at(10, +5, 505, "b1"), at(20, -30, 80, "a2"), at(30, -5, 500, "b2"), at(40, +7, 207, "c1"),
            at(50, +1, 501, "b3"), at(60, +20, 100, "a3")]
    ledger = rebuild(rows, shared=True)
    found = joinings(ledger, DAY + 20 * SECOND, DAY + 50 * SECOND)
    assert names(found) == [(("a1", "a2", "a3"), ("b1", "b2", "b3"), ("c1",))]
    assert set(gaps(found)[0]) == {(None, "c1", None), ("c1", None, None), ("b3", None, None)}
    row = joinings_of(ledger, "a2")
    assert row.complete and gaps(row) == [()] and row.elsewhere and not row.closed      # its own series has none


def test_two_series_at_one_balance_are_listed_both_ways():
    rows = [at(0, +10, 100, "a1"), at(1, +20, 100, "b1"), at(60, -30, 70, "a2"), at(61, -40, 60, "b2")]
    found = joinings_of(rebuild(rows, shared=True), "a2")
    assert found.complete and sorted(names(found)) == [(("a1", "a2"),), (("b1", "a2"),)]
    # Two rows arrive at one balance and one goes on: whichever it was, the other stopped.
    found = joinings(rebuild([*rows[:3]], shared=True), DAY, DAY + 60 * SECOND)
    assert found.complete and not found.closed and all(any(gap[0] in ("a1", "b1") for gap in way) for way in gaps(found))


def test_no_way_there_is_goes_unlisted():
    seen = Counter()
    for seed in range(3000):
        rows, _ = small_ledger(random.Random(seed))
        ledger = rebuild(rows)
        if ledger._blank:
            continue
        told, same, times = stories(rows), {row.key: steps_of(row) for row in rows}, sorted({row.start for row in rows})
        for start, end in ((one, other) for one, other in product(times, times) if one <= other):
            found = joinings(ledger, start, end)
            assert ledger.span(start, end).state != "closed" or found.closed, (seed, start, end)
            if not found.complete:
                seen["not complete"] += 1
                continue
            first, last = bisect_left(ledger._ends, start), bisect_right(ledger._starts, end)
            inside = {key for moment in ledger._moments[first:last] for item in moment.classes for key in item.keys}
            listed = {tuple((same[key], *step) for chain in way.chains for key, *step in chain.rows) for way in found.ways}
            for story in told:
                held = [place for place, item in enumerate(story) if item[0] in inside]
                if held:
                    shown = tuple((same[key], *step) for key, *step in story[max(held[0] - 1, 0):held[-1] + 2])
                    assert shown in listed, (seed, start, end)
                    if found.closed:
                        assert held[0] > 0 and held[-1] + 1 < len(story), (seed, start, end)
                        assert all(joined(story, place) for place in range(held[0], held[-1] + 2)), (seed, start, end)
            seen["several" if len(found.ways) > 1 else "one"] += 1
            seen["closed"] += found.closed
    assert min(seen.values()) > 500


def test_what_is_said_of_a_row_holds_wherever_it_or_one_like_it_stands():
    """A row alike in time, amount and balance cannot be told from this one: every place of theirs is its own."""
    seen = Counter()
    for seed in range(3000):
        rows, _ = small_ledger(random.Random(seed))
        ledger = rebuild(rows)
        if ledger._blank:
            continue
        told, near = stories(rows), stories(rows, ECHO_REACH)
        same, when = {row.key: steps_of(row) for row in rows}, {row.key: (row.start, row.end) for row in rows}
        for row in rows:
            found = joinings_of(ledger, row.key)
            if not found.complete:
                continue
            alike = {key for key in same if same[key] == same[row.key] and when[key] == when[row.key]}
            listed = {tuple((same[key], *step) for chain in way.chains for key, *step in chain.rows) for way in found.ways}
            for story in told:
                for place, item in enumerate(story):
                    if item[0] in alike:
                        if found.closed:
                            assert 0 < place < len(story) - 1 and joined(story, place) and joined(story, place + 1), (seed, row)
                        if story in near:
                            assert tuple((same[key], *step) for key, *step in story[place - 1 if place else 0:place + 2]) in listed, (seed, row)
                if found.closed:
                    assert row.key in {item[0] for item in story}, (seed, row)
            seen["alike" if len(alike) > 1 else "alone"] += 1
            seen["closed"] += found.closed
    assert min(seen.values()) > 100


def test_two_rows_alike_get_the_same_answer():
    rows = [at(0, -1, 100, "before"), at(60, -10, 90, "A"), at(60, -10, 90, "B"), at(60, +10, 100, "x"), at(120, -5, 80, "after")]
    ledger = rebuild(rows)
    one, other = joinings_of(ledger, "A"), joinings_of(ledger, "B")
    assert not one.closed and not other.closed and len(one.ways) == len(other.ways) > 1


@pytest.mark.parametrize("between", [10, 70, 500])
def test_a_print_is_found_however_many_rows_lie_between(between):
    late = 60 * (between + 1)
    rows = [at(-60, +1, 100, "a0"), at(0, -10, 90, "A"), *(at(60 * (place + 1), +1, 91 + place, place) for place in range(between)),
            at(late, 10 - between, 100, "P"), at(late + 60, -10, 90, "A again"), at(late + 120, +5, 100, "z"), at(late + 180, +1, 101, "z2")]
    ledger = rebuild(rows)
    assert not joinings(ledger, *second(late)).closed and not joinings_of(ledger, "P").closed


def test_a_row_that_found_no_place_may_be_the_print_that_stands():
    rows = [at(-60, +1, 100, "a0"), at(960, -10, 90, "A", until=1019), at(970, +5, 75, "x"), at(1000, +1, 76, "x2"),
            *(at(2000 + 60 * place, +1, 77 + place, place) for place in range(4)), at(39000, +20, 100, "P"),
            at(40000, -10, 90, "A again"), at(40060, +5, 100, "z"), at(40120, +1, 101, "z2")]
    ledger = rebuild(rows)
    assert ledger.proofs["A"].reason == "unplaced"
    assert not joinings(ledger, *second(39000)).closed


def test_an_unsettled_copy_is_never_closed():
    rows = [at(0, -1, 100, "before"), at(60, -10, 90, "U"), at(120, -5, 85, "after"), at(180, -5, 80, "z")]
    for shared in (False, True):
        ledger = rebuild(rows, unsettled={"U"}, shared=shared)
        for found in (joinings(ledger, *second(60)), joinings_of(ledger, "U")):
            assert not found.closed and "unsettled_copy" in found.reasons


def test_open_directions_of_a_shared_key_are_said():
    circle = rebuild([at(0, (20, -20), -10, 0), at(0, (10, -10), -20, 1), at(0, (10, -10), -30, 2)], shared=True)
    before = rebuild([Row("a", DAY, DAY, (10, -10), None, 50), at(60, +5, 45, "b")], shared=True)
    for found in (joinings(circle, DAY, DAY), *(joinings_of(circle, key) for key in range(3)),
                  joinings_of(before, "a"), joinings_of(before, "b")):
        assert not found.complete and "direction" in found.reasons


def test_the_worst_shapes_are_given_up_soon():
    often = rebuild([at(0, +5, 100, "stop"), at(1, +1, 100, "other"), *(row for turn in range(1500) for row in (
        at(10 + 20 * turn, -3, 97, ("out", turn)), at(20 + 20 * turn, +3, 100, ("in", turn))))], shared=True)
    assert "too_many" in joinings_of(often, ("out", 0)).reasons
    dates = rebuild([at(-90000, +1, 1, "before"), *(at(0, +1, 2 + place + (place > 1000), place, until=86399) for place in range(2000))])
    began = time.process_time()
    assert not any(joinings_of(dates, key).complete for key in range(2000))
    through = rebuild([at(20 * turn + part, move, part and 0 or 1000, (turn, part)) for turn in range(4000)
                       for part, move in enumerate((1000, -1000))], shared=True)
    joinings(through, DAY, DAY + timedelta(days=1))
    assert time.process_time() - began < 10


def test_one_lost_row_is_never_closed_while_directions_are_known():
    closed = 0
    for seed in range(2500):
        rng = random.Random(seed)
        rows, balance, when = [], 100, 0
        for key in range(rng.randint(4, 8)):
            when += rng.choice((0, 0, 1, 40))
            move = rng.choice((10, -10, 20, -20))
            balance += move
            rows.append(at(60 + when, move, balance, key))
        if seed % 2:
            rows = [at(0, -1, 100, "before"), *rows, at(300 + when, -5, balance - 5, "after")]
        lost = rng.randrange(1, len(rows) - 1)
        whole, less = rebuild(rows), rebuild(rows[:lost] + rows[lost + 1:])
        times = sorted({row.start for row in rows})
        for start, end in ((one, other) for one, other in product(times, times) if one <= rows[lost].start <= other):
            assert not joinings(less, start, end).closed, (seed, start, end)
            closed += joinings(whole, start, end).closed
    assert closed > 2000


def divisions(rows):
    """Every division of the rows into the fewest series: [{row: the one before it}]."""
    before = {row.key: row.balance - row.moves[0] for row in rows}
    choices = [[None] + [other.key for other in rows if other is not row and other.start <= row.start
                         and other.balance == before[row.key] != 0] for row in rows]
    best, found = 0, []
    for choice in product(*choices):
        prior = {row.key: one for row, one in zip(rows, choice) if one is not None}
        if len(set(prior.values())) < len(prior) or len(prior) < best:
            continue
        ring = False
        for key in prior:
            one, passed = prior.get(key), 0
            while one is not None and one != key and passed < len(rows):
                one, passed = prior.get(one), passed + 1
            ring |= one == key
        if not ring:
            found = found if len(prior) == best else []
            best = len(prior)
            found.append(prior)
    return found


def test_the_series_of_a_shared_key_are_all_the_divisions_there_are():
    seen = Counter()
    for seed in range(3000):
        rng = random.Random(seed)
        balances, rows, when = [rng.choice((0, 10, 20, 30, 100)) for _ in range(rng.randint(2, 3))], [], 0
        for key in range(rng.randint(3, 6)):
            when += rng.choice((0, 1, 40, 90000))
            place, move = rng.randrange(len(balances)), rng.choice((10, -10, 20, -20, 5))
            balances[place] += move
            if rng.random() > .1:
                rows.append(at(when, move, balances[place], key))
        ledger, told = rebuild(rows, shared=True), divisions(rows)
        before, after = ({row.key: row.balance - row.moves[0] for row in rows}, {row.key: row.balance for row in rows})
        times = sorted({row.start for row in rows})
        for start, end in ((one, other) for one, other in product(times, times) if one <= other):
            found = joinings(ledger, start, end)
            if not found.complete:
                seen["not complete"] += 1
                continue
            inside, expected, broken = {row.key for row in rows if start <= row.start <= end}, set(), False
            for prior in told:
                followed = set(prior.values())
                expected.add((frozenset((one, key) for key, one in prior.items() if key in inside or one in inside),
                              frozenset([(None, key) for key in inside if key not in prior and before[key]]
                                        + [(key, None) for key in inside if key not in followed and after[key]])))
                broken |= any(row.key not in prior and before[row.key] and row.start >= start
                              or row.key not in followed and after[row.key] and row.start <= end for row in rows)
            listed = {(frozenset((one[0], two[0]) for chain in way.chains for one, two in zip(chain.rows, chain.rows[1:])),
                       frozenset(gap[:2] for chain in way.chains for gap in chain.gaps)) for way in found.ways}
            assert listed == expected, (seed, start, end)
            assert not (broken and found.closed), (seed, start, end)
            seen["several" if len(listed) > 1 else "one"] += 1
            seen["closed"] += found.closed
    assert min(seen.values()) > 100


def test_a_question_about_a_long_ledger_reads_only_what_is_near():
    rng, rows, balance = random.Random(2), [], 10 ** 9
    for place in range(20000):
        move = rng.choice((1, -1)) * rng.randint(1, 10 ** 6)
        balance += move
        rows.append(at(place // 3, move, balance, place))
    for shared in (False, True):
        ledger = rebuild(rows, shared=shared)
        assert all(joinings_of(ledger, key).complete for key in range(10, 19990, 10))
