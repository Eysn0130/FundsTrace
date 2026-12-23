"""``app/ledger_sequences.py`` against every arrangement there is: random small ledgers with a fixed seed.

The answer is found without the module: all orders the clocks allow, all open directions, and all choices of prints
to leave out as another print of a row that stands. Whatever holds in one of these stories and not in another, the
module may not call proved. Run it with more ledgers before a change of the module goes to review:

    LEDGER_ORACLE=200000 .venv/bin/python scripts/test.py -q tests/test_ledger_sequences_oracle.py
"""
import os
import random
from collections import Counter
from datetime import datetime, timedelta
from itertools import combinations

import pytest

from app.ledger_sequences import ECHO_REACH, Row, rebuild

DAY, SECOND = datetime(2026, 5, 19), timedelta(seconds=1)
LEDGERS = int(os.environ.get("LEDGER_ORACLE", 24000))
REACH = timedelta(days=1)


def steps_of(row):
    """The (balance before, balance after, move) a row may be; it writes the balance after it, before it, or both."""
    after = row.balance is not None
    steps = tuple((row.balance - move if after else row.before, row.balance if after else row.before + move, move)
                  for move in row.moves)
    return tuple(step for step in steps if row.before in (None, step[0]))


def orders(rows):
    """(fewest gaps, every order with so many): an order is ((key, before, after, move), ...)."""
    best, found, trail = [len(rows) + 1], [], []

    def go(balance, left, gaps):
        if gaps > best[0]:
            return
        if not left:
            if gaps < best[0]:
                best[0] = gaps
                found.clear()
            found.append(tuple(trail))
            return
        soonest = min(row.end for row in left)
        for row in left:
            if row.start <= soonest:
                for step in steps_of(row):
                    trail.append((row.key, *step))
                    go(step[1], [other for other in left if other is not row], gaps + (balance not in (None, step[0])))
                    trail.pop()

    go(None, rows, 0)
    return best[0], found


def stories(rows, reach=REACH):
    """Every order with the fewest gaps, all rows taken for real, and every one that has as few gaps as leaving out
    prints of rows that stand can reach."""
    def like(one, other):
        return one is not other and set(steps_of(one)) & set(steps_of(other)) and (
            one.start - other.end <= reach and other.start - one.end <= reach)

    prints = [row for row in rows if any(like(row, other) for other in rows)]
    told = []
    for count in range(len(prints) + 1):
        for gone in combinations(prints, count):
            stand = [row for row in rows if row not in gone]
            if not all(any(like(row, other) for other in stand) for row in gone):
                continue
            told.append(orders(stand))
    least = min(gaps for gaps, _ in told)
    return [order for place, (gaps, found) in enumerate(told) if not place or gaps == least for order in found]


def wide(second, kind):
    whole = 86400 if kind == "date" else 60
    return second // whole * whole, second // whole * whole + whole - 1


def ledger(rng):
    """(rows given, the kinds of trouble in them)."""
    balance, second, rows, kinds = rng.choice((0, 10, 100, -30)), 60, [], set()
    bent, cells, far = rng.choice((0, 0, .4, 1)), rng.random() < .25, rng.random() < .5
    for key in range(rng.randint(2, 5)):
        second += rng.choice((0, 0, 1, 40, 7000, 20000, 50000, 90000, 200000) if far else (0, 0, 1, 40, 7000))
        move = rng.choice((10, -10, 20, -20))
        balance += move
        start = end = second
        if rng.random() < .12:
            start, end = wide(second, rng.choice(("date", "minute")))
            kinds.add("wide")
        moves = (abs(move), -abs(move)) if rng.random() < bent else (move,)
        if len(moves) > 1:
            kinds.add("open")
        if balance < 0:
            kinds.add("negative")
        written = rng.random() if cells else 0
        if written > .6:
            kinds.add("balance before")
        rows.append((key, start, end, moves, None if .6 < written <= .8 else balance, balance - move if written > .6 else None))
    if len({row[1] for row in rows}) < len(rows):
        kinds.add("same moment")
    if len(rows) > 2 and rng.random() < .3:
        rows.pop(rng.randrange(1, len(rows) - 1))
        kinds.add("lost")
    if rng.random() < .55:
        first, late = rng.randrange(len(rows)), rng.choice((0, 0, 2, -2, 45, -45, 3000, 9000, -9000, 40000))
        kind = rng.choice(("date", "minute", "open", None, None, None, None))
        for key, start, end, moves, after, before in rows[first:first + rng.randint(1, min(3, 7 - len(rows)))]:
            start, end = start + late, end + late
            if kind in ("date", "minute"):
                start, end = wide(start, kind)
            elif kind == "open" and after is not None:
                moves = (abs(moves[0]), -abs(moves[0]))
            rows.append((("copy", key), start, end, moves, after, before))
        kinds.add("printed again")
    rng.shuffle(rows)
    return [Row(key, DAY + start * SECOND, DAY + end * SECOND, moves, after, before)
            for key, start, end, moves, after, before in rows], kinds


def joined(story, place):
    return place > 0 and story[place - 1][2] == story[place][1]


def differences(rows):
    """What the module calls proved and some story denies. Two prints of one row are not told apart by name."""
    found, told, alike = rebuild(rows), stories(rows), {row.key: frozenset(steps_of(row)) for row in rows}
    if found._blank:
        return None, []
    wrong, places = [], [{item[0]: place for place, item in enumerate(story)} for story in told]
    for key, proof in found.proofs.items():
        for story, place in zip(told, places):
            if key not in place:
                # Rounds printed again after more than ECHO_REACH are not looked for, unless a gap is near.
                if proof.verdict == "only" and any(all(item[0] != key for item in one) for one in stories(rows, ECHO_REACH)):
                    wrong.append(("left out, only", key, proof, story))
                continue
            here = place[key]
            if proof.verdict == "only" and not (joined(story, here) and alike[story[here - 1][0]] & alike[proof.prior]):
                wrong.append(("prior", key, proof, story))
            if proof.verdict == "none" and joined(story, here):
                wrong.append(("none", key, proof, story))
            if proof.move is not None and joined(story, here) and (proof.before, proof.move) != (story[here][1], story[here][3]):
                wrong.append(("move", key, proof, story))
    for one, other in combinations(found.proofs, 2):
        answer = found.order(one, other)
        if answer in ("before", "after"):
            wrong += [("order", one, other, answer, story) for story, place in zip(told, places)
                      if one in place and other in place and (place[one] < place[other]) != (answer == "before")]
    ends = sorted({time for row in rows for time in (row.start, row.end)})
    times = sorted({*ends, *(one + (two - one) / 2 for one, two in zip(ends, ends[1:]))})       # and between the rows
    when = {row.key: (row.start, row.end) for row in rows}
    for start, end in ((one, two) for place, one in enumerate(times) for two in times[place:]):
        span = found.span(start, end)
        for story in told if span.state == "closed" else ():
            inside = [place for place, item in enumerate(story) if when[item[0]][1] >= start and when[item[0]][0] <= end]
            if any(all(item[0] != key for item in story) for key in span.keys):
                wrong.append(("left out", start, end, story))
            first = min(inside, default=sum(when[item[0]][1] < start for item in story))
            last = max(inside, default=first - 1)
            if first == 0 or last + 1 >= len(story) or not all(joined(story, place) for place in range(first, last + 2)):
                wrong.append(("closed", start, end, story))
            elif span.lowest > min(item[2] for item in story[first - 1:last + 1]):
                wrong.append(("lowest", start, end, span, story))
    for key in found.proofs:
        for end in times:
            since = found.since(key, end) if end >= when[key][0] else None
            for story, place in zip(told, places) if since and since.state == "closed" else ():
                if key in place:
                    last = max([place[key], *(at for at, item in enumerate(story) if when[item[0]][0] <= end)])
                    if last + 1 >= len(story) or not all(joined(story, at) for at in range(place[key] + 1, last + 2)):
                        wrong.append(("since", key, end, story))
                    elif since.lowest > min(item[2] for item in story[place[key]:last + 1]) or since.opening != story[place[key]][2]:
                        wrong.append(("since lowest", key, end, since, story))
    return found, wrong


@pytest.mark.parametrize("part", range(4))
def test_nothing_is_proved_that_another_story_denies(part):
    seen, proved = Counter(), 0
    for seed in range(part, LEDGERS, 4):
        rows, kinds = ledger(random.Random(seed))
        found, wrong = differences(rows)
        assert not wrong, (seed, wrong[0], sorted(rows, key=lambda row: (row.start, row.end)))
        if found is not None:
            seen.update(kinds)
            proved += sum(proof.verdict == "only" for proof in found.proofs.values())
    assert proved > LEDGERS / 8         # it does answer
    assert min(seen[kind] for kind in ("open", "wide", "negative", "same moment", "lost", "printed again", "balance before")) > LEDGERS / 80
