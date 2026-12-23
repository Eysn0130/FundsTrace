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

from app.ledger_sequences import Row, rebuild

DAY, SECOND = datetime(2026, 5, 19), timedelta(seconds=1)
LEDGERS = int(os.environ.get("LEDGER_ORACLE", 24000))
REACH = timedelta(days=1)


def steps_of(row):
    return tuple((row.balance - move, row.balance, move) for move in row.moves)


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


def stories(rows):
    """Every order with the fewest gaps, all rows taken for real, and every one that has as few gaps as leaving out
    prints of rows that stand can reach."""
    def like(one, other):
        return one is not other and set(steps_of(one)) & set(steps_of(other)) and (
            one.start - other.end <= REACH and other.start - one.end <= REACH)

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


def ledger(rng):
    """(rows given, the kinds of trouble in them)."""
    balance, second, rows, kinds = rng.choice((0, 10, 100, -30)), 60, [], set()
    bent = rng.choice((0, 0, .4, 1))
    for key in range(rng.randint(2, 5)):
        second += rng.choice((0, 0, 1, 40, 7000))
        move = rng.choice((10, -10, 20, -20))
        balance += move
        start = end = DAY + second * SECOND
        if rng.random() < .1:
            start, end = (DAY, DAY + 86399 * SECOND) if rng.random() < .5 else (start - start.second * SECOND, start + (59 - start.second) * SECOND)
            kinds.add("wide")
        open_ = rng.random() < bent
        if open_:
            kinds.add("open")
        if balance < 0:
            kinds.add("negative")
        rows.append(Row(key, start, end, (abs(move), -abs(move)) if open_ else (move,), balance))
    if len({row.start for row in rows}) < len(rows):
        kinds.add("same moment")
    if len(rows) > 2 and rng.random() < .3:
        rows.pop(rng.randrange(1, len(rows) - 1))
        kinds.add("lost")
    if rng.random() < .5:
        first, late = rng.randrange(len(rows)), rng.choice((0, 0, 2, 45, 9000))
        for row in rows[first:first + rng.randint(1, 7 - len(rows))][:3]:
            rows.append(Row(("copy", row.key), row.start + late * SECOND, row.end + late * SECOND, row.moves, row.balance))
        kinds.add("printed again")
    rng.shuffle(rows)
    return rows, kinds


def differences(rows):
    """What the module calls proved and some story denies."""
    found, told, alike = rebuild(rows), stories(rows), {row.key: (row.balance, row.moves) for row in rows}
    if found._blank:
        return None, []
    wrong, places = [], [{item[0]: place for place, item in enumerate(story)} for story in told]
    for key, proof in found.proofs.items():
        for story, place in zip(told, places):
            if key not in place:
                continue
            here = place[key]
            prior = story[here - 1] if here and story[here - 1][2] == story[here][1] else None
            if proof.verdict == "only" and (prior is None or alike[prior[0]] != alike[proof.prior]):
                wrong.append(("prior", key, proof, story))
            if proof.move is not None and prior is not None and proof.move != story[here][3]:
                wrong.append(("move", key, proof, story))
    for one, other in combinations(found.proofs, 2):
        answer = found.order(one, other)
        if answer in ("before", "after"):
            wrong += [("order", one, other, answer, story) for story, place in zip(told, places)
                      if one in place and other in place and (place[one] < place[other]) != (answer == "before")]
    times = sorted({row.start for row in rows})
    for start in times:
        for end in times[times.index(start):]:
            if found.span(start, end).state == "closed":
                inside = {row.key for row in rows if row.end >= start and row.start <= end}
                for story in told:
                    held = [place for place, item in enumerate(story) if item[0] in inside]
                    edge = story[max(min(held) - 1, 0):max(held) + 2] if held else ()
                    if any(one[2] != two[1] for one, two in zip(edge, edge[1:])):
                        wrong.append(("closed", start, end, story))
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
    assert min(seen[kind] for kind in ("open", "wide", "negative", "same moment", "lost", "printed again")) > LEDGERS / 80
