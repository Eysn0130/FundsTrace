"""The ways the rows of an interval may join, where ``ledger_sequences`` leaves more than one.

``span`` says that an interval is undecided; whoever needs "no gap, whichever way it was" asks here for the ways
themselves. Pure functions over a ``Ledger``; nothing is chosen, and what was not looked through is said.

``joinings(ledger, start, end, limit=64)``   the ways through [start, end], from the nearest row before it to the
    nearest after it. Rows whose written times overlap are taken together, as in ``span``.
``joinings_of(ledger, key, limit=64)``       the row alone, with what may stand directly before and after it.

``Joinings``
    ``complete``  every way is in ``ways``. False: there may be others, and ``reasons`` says why ("limit",
                  "too_many", a row that could not be read or placed, "unsettled_copy", directions that may be
                  the wrong way round, "repeat_or_real": it may repeat a row that is not found here,
                  "loose_edge": a round at an end or beside a gap, which a lost row could have turned,
                  "no_order": rows of one moment under a shared key).
                  **Then only ``closed`` says "no gap"**, however the ways listed look.
    ``ways``      each a ``Joining``: ``chains`` of rows, and ``left_out``, the rows of the interval it takes
                  for another print of a row that stands. Rows alike in time, amount and balance may change
                  places: for an interval one naming is given, for a row every place that may be its own.
    ``closed``    no way has a gap, nor leaves out the row that was asked about: either all ways are here, or
                  ``span`` proves it (then even where there are too many to list). The same limits hold as for
                  ``span``: rows that cancel out, directions left open, sub-accounts that were not given.
``Chain``
    ``rows``      (key, balance before, balance after, move), one after another.
    ``gaps``      (left key, right key, missing sum). A key is None where no row stands on that side.

Which ways there are
    Every order of the rows the written clocks allow, every open direction, and every choice of possible reprints
    to leave out. Two kinds count: the orders with the fewest gaps when all rows are taken for real, and those
    with as few as leaving out prints can reach. So a print that closes only when it is left out is shown both ways:
    the balances do not say that it is one. A way too many may be listed where the other print is far off, never one
    too few but for what ``ledger_sequences`` does not find either: a round printed again more than half a day
    later, or that takes longer than that itself. ``closed`` may then hold for a row that could be left out with
    such a round; no gap is hidden by it.

A key known to hold several sub-accounts (``shared``)
    A way divides the rows into series, as few as the balances allow. A series that starts at a balance nobody left
    there, or stops at one nobody takes up, has a gap there; one that starts or stops at zero has none. ``chains``
    holds the series with a row in the interval. ``elsewhere``: some series may stop before the interval ends or
    start after it begins, so that a lost row of it may lie in the interval; ``closed`` is then False. Whoever asks
    about the series of one row only looks at ``complete`` and that chain's ``gaps``. Prints are all taken for rows
    here; where one may be a reprint the answer is not complete.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from itertools import product
from math import prod

from app.ledger_sequences import READINGS, REPRINT_REACH, _reach

LIMIT = 64
# Moments and rows about the interval that are taken together, and steps of the search, before it is given up.
MOMENTS, ROWS, SEARCH = 64, 120, 6000


@dataclass(frozen=True, slots=True)
class Chain:
    rows: tuple
    gaps: tuple


@dataclass(frozen=True, slots=True)
class Joining:
    chains: tuple
    left_out: tuple = ()


@dataclass(frozen=True, slots=True)
class Joinings:
    ways: tuple
    complete: bool
    reasons: tuple = ()
    elsewhere: bool = False
    proved: bool = False        # ``span`` is closed there

    @property
    def closed(self):
        return self.proved or self.complete and not self.elsewhere and not any(
            way.left_out and not way.chains or any(chain.gaps for chain in way.chains) for way in self.ways)


class _TooMany(Exception):
    pass


@dataclass(frozen=True, slots=True)
class _Print:
    key: object
    item: object        # its class: rows alike share it
    moment: int


def joinings(ledger, start, end, limit=LIMIT):
    if start > end:
        raise ValueError("the interval ends before it starts")
    first, last = bisect_left(ledger._ends, start), bisect_right(ledger._starts, end)
    if ledger._shared:
        inside = [key for moment in ledger._moments[first:last] for item in moment.classes for key in item.keys]
        return _divided(ledger, inside, start, end, limit)
    found = _joined(ledger, first, last, start, end, None, limit)
    return replace(found, proved=ledger.span(start, end).state == "closed")


def joinings_of(ledger, key, limit=LIMIT):
    if ledger._shared:
        if key in ledger._known:
            item = ledger._known[key][1]
            return _divided(ledger, [key], item.start, item.end, limit)
    elif key in _index(ledger)[0]:
        number, item = _index(ledger)[0][key]
        found = _joined(ledger, number, number + 1, item.start, item.end, _Print(key, item, number), limit)
        return replace(found, proved=ledger.span(item.start, item.end).state == "closed")
    return Joinings((), False, (ledger.proofs[key].reason if key in ledger.proofs else "unknown_row",))


def _index(ledger):
    """({row: (moment, its class)}, the possible prints), worked out once."""
    if ledger._loose is None:
        places = {key: (number, item) for number, moment in enumerate(ledger._moments)
                  for item in moment.classes for key in item.keys}
        # A row that found no place may still be the print that stands.
        ledger._loose = places, _prints([*(item for moment in ledger._moments for item in moment.classes), *ledger._unplaced])
    return ledger._loose


def _prints(items):
    """{step: (starts, classes, the longest of their times)} for the steps more than one class may be."""
    like, prints = defaultdict(list), {}
    for item in items:
        for step in item.steps:
            like[step].append(item)
    for step, found in like.items():
        if step[2] and len(found) > 1:
            found.sort(key=lambda item: item.start)
            prints[step] = [item.start for item in found], found, max(item.end - item.start for item in found)
    return prints


def _alike(prints, item):
    """The other classes within a day of this one that may be the same row."""
    for step in item.steps:
        if step in prints:
            starts, others, longest = prints[step]
            # Differences only: a written year may be 1 or 9999.
            low = bisect_left(starts, -REPRINT_REACH - longest, key=lambda time: time - item.start)
            high = bisect_right(starts, REPRINT_REACH, key=lambda time: time - item.end)
            yield from (others[place] for place in range(low, high)
                        if others[place] is not item and item.start - others[place].end <= REPRINT_REACH)


def _doubts(ledger, start, end):
    """What was given and stands in no way."""
    reasons = ["undated_row"] if ledger._undated else []
    for name, places in (("unread_row", ledger._unread), ("unplaced_row", ledger._aside), ("unsettled_copy", ledger._doubtful)):
        if any(low <= end and high >= start for low, high in places):
            reasons.append(name)
    return reasons


# ---------------------------------------------------------------- one balance series

def _joined(ledger, first, last, start, end, key, limit):
    moments = ledger._moments
    if ledger._blank or not moments:
        return Joinings((), False, ("no_balance" if ledger._blank else "no_row",))

    def clean(moment):
        return moment.state == "joined" and moment.counted and moment.settled and not (
            moment.shifting or moment.copied or moment.spare or moment.adrift
            or ledger._unsettled and any(name in ledger._unsettled for item in moment.classes for name in item.keys))

    def cut(number):
        """Whether every way passes one known balance between this moment and the one before."""
        left, right = moments[number - 1], moments[number]
        return right.linked and right.entry is not None and not right.crossed and clean(left) and clean(right)

    begin, stop = min(max(first - 1, 0), len(moments) - 1), min(last, len(moments) - 1)
    while begin and not cut(begin) and stop - begin < MOMENTS:
        begin -= 1
    while stop + 1 < len(moments) and not cut(stop + 1) and stop - begin < MOMENTS:
        stop += 1
    about = moments[begin:stop + 1]
    reasons = _doubts(ledger, min(start, about[0].start), max(end, about[-1].end))
    if stop - begin >= MOMENTS or sum(len(moment.classes) for moment in about) > ROWS or (
            sum(len(item.keys) for moment in about for item in moment.classes) > ROWS):
        return Joinings((), False, (*reasons, "too_many"))
    # As far as the doubt reaches from the interval, a round nothing holds may turn round a lost row and hide it.
    low, high = min(max(first - 1, 0), len(moments) - 1), min(last, len(moments) - 1)
    while low > begin and not clean(moments[low]):
        low -= 1
    while high < stop and not clean(moments[high]):
        high += 1
    if any(moments[number].adrift or moments[number].state != "joined" and _turns(moments[number]) and not (
            0 < number < len(moments) - 1 and clean(moments[number - 1]) and clean(moments[number + 1]))
           for number in range(low, high + 1)):
        reasons.append("loose_edge")
    if any(moment.turned for moment in moments[low:high + 1]):
        reasons.append("direction")
    prints = [_Print(name, item, number) for number, moment in enumerate(about, begin)
              for item in moment.classes for name in item.keys]
    entry = moments[begin].entry if begin else None
    leave = moments[stop + 1].entry if stop + 1 < len(moments) else None
    ways, spent = {}, [0]
    try:
        least, fewer = len(prints) + 1, {}
        choices, elsewhere, lost = _omissions(ledger, about)
        if lost:
            reasons.append("repeat_or_real")
        for left_out in choices:
            rows, found = [row for row in prints if row.key not in left_out], {}
            for gaps in range(least + 1):
                for order in _orders(rows, entry, leave, gaps, spent):
                    found.update(dict.fromkeys(_shown(order, left_out, prints, first, last, key)))
                    if len(found) > limit:
                        return Joinings(tuple(found)[:limit], False, (*reasons, "limit"))
                if found:
                    break
            if not left_out:
                ways = found
            elif found:
                fewer = found if gaps < least and not elsewhere else fewer | found
            # Where the print that stands is further off, what is fewest here need not be possible there: every
            # choice that does no worse than all rows for real is kept.
            least = gaps if found and not (elsewhere and left_out) else least
        ways |= fewer
        if len(ways) > limit:
            return Joinings(tuple(ways)[:limit], False, (*reasons, "limit"))
    except _TooMany:
        return Joinings(tuple(ways), False, (*reasons, "too_many"))
    return Joinings(tuple(ways), not reasons, tuple(reasons))


def _turns(moment):
    steps = [step for item in moment.classes for step in item.steps]
    return any(step[2] and step[0] in _reach(steps, step[1]) for step in steps)


def _omissions(ledger, about):
    """(the sets of rows that may be left out as another print of a row that stands, the empty one first; whether
    a print of one of them stands outside ``about``; whether a print was told of and is not found)."""
    items = [(moment, item) for moment in about for item in moment.classes]
    likes = {id(item): {id(other): other for other in _alike(_index(ledger)[1], item)}.values() for _, item in items}

    def near(item):
        return likes[id(item)]

    lost = any((moment.copied or moment.spare) and not any(len(item.keys) > 1 or near(item) for item in moment.classes)
               for moment in about)
    choices = []
    for moment, item in items:
        names = sorted(item.keys, key=lambda name: name in ledger._unsettled)
        doubtful = sum(name in ledger._unsettled for name in names)
        most = max(doubtful, len(names) - 1, len(names) * bool((moment.copied or moment.spare) and near(item)))
        choices.append((item, names, doubtful, most))
    if prod(most + 1 for *_, most in choices) > READINGS:
        raise _TooMany
    here = {id(item) for _, item in items}
    elsewhere = any(id(other) not in here for item, *_, most in choices if most for other in near(item))
    found = []
    for counts in product(*(range(most + 1) for *_, most in choices)):
        gone = {id(item) for (item, names, _, _), count in zip(choices, counts) if count == len(names)}
        if all(count <= doubtful or id(item) not in gone or any(id(other) not in gone for other in near(item))
               for (item, _, doubtful, _), count in zip(choices, counts)):
            found.append({name for (_, names, _, _), count in zip(choices, counts) for name in names[len(names) - count:]})
    return found, elsewhere, lost


def _orders(rows, entry, leave, most, spent):
    """Every order of the rows with at most ``most`` gaps, from ``entry`` to ``leave`` where these are known, as
    [(print, step)]. A row may come next when no other left has to end before it starts."""
    rows = sorted(rows, key=lambda row: (row.item.start, row.item.end))
    trail = []

    def lack(balance, left):
        """Gaps still needed at least: balances left more often than they are arrived at."""
        need, bending = Counter(), balance is None
        for row in left:
            if len(row.item.steps) > 1:
                bending += 1
            else:
                need[row.item.steps[0][0]] += 1
                need[row.item.steps[0][1]] -= 1
        if balance is not None:
            need[balance] -= 1
        if leave is not None:
            need[leave] += 1
        return sum(count for count in need.values() if count > 0) - bending

    def go(balance, left, used):
        spent[0] += 1
        if spent[0] > SEARCH:
            raise _TooMany
        if used + lack(balance, left) > most:
            return
        if not left:
            if used + (leave is not None and balance is not None and balance != leave) <= most:
                yield tuple(trail)
            return
        soonest, taken = min(row.item.end for row in left), set()
        for index, row in enumerate(left):
            if row.item.start > soonest:
                break
            if id(row.item) in taken:           # rows alike are named in the order given
                continue
            taken.add(id(row.item))
            rest = left[:index] + left[index + 1:]
            for step in row.item.steps:
                gap = balance is not None and step[0] != balance
                if used + gap <= most:
                    trail.append((row, step))
                    yield from go(step[1], rest, used + gap)
                    trail.pop()

    yield from go(entry, rows, 0)


def _shown(order, left_out, prints, first, last, asked):
    """The part of an order the question is about, with the row on either side: [Joining]. A row that is asked
    about may stand wherever one like it does, and be the one too many wherever one like it is."""
    if asked is None:
        begin = sum(row.moment < first for row, _ in order)
        stop = sum(row.moment < last for row, _ in order)
        gone = tuple(row.key for row in prints if row.key in left_out and first <= row.moment < last)
        return [Joining((_cut(order, begin, stop, {}),), gone)]
    found = [Joining((), (asked.key,))] if not left_out.isdisjoint(asked.item.keys) else []
    return found + [Joining((_cut(order, index, index + 1, {row.key: asked.key, asked.key: row.key}),))
                    for index, (row, _) in enumerate(order) if row.item is asked.item]


def _cut(order, begin, stop, names):
    rows = tuple((names.get(row.key, row.key), *step) for row, step in order[max(begin - 1, 0):stop + 1])
    gaps = [(one[0], two[0], two[1] - one[2]) for one, two in zip(rows, rows[1:]) if one[2] != two[1]]
    if begin == 0:
        gaps.insert(0, (None, rows[0][0] if rows else None, None))
    if stop >= len(order):
        gaps.append((rows[-1][0] if rows else None, None, None))
    return Chain(rows, tuple(gaps))


# ---------------------------------------------------------------- several series under one key

def _parts(events):
    """Split the arrivals and departures of one balance, in time order, where every division into the fewest
    series has taken up all that arrived: [(events, departures that find nothing)], the rest last."""
    level = most = begin = 0
    levels, parts = [], []
    for _, _, _, kind in events:
        level += 1 if kind == "departs" else -1
        levels.append(level)
    top = max(0, *levels)
    for index, level in enumerate(levels, 1):
        if level == top:
            parts.append((events[begin:index], level - most))
            begin, most = index, level
    return parts, events[begin:]


def _pairings(events, unmet, spent):
    """Every way to take up arrivals by later departures that leaves only ``unmet`` departures without one."""
    if len(events) > SEARCH // 4:           # each way open keeps its own list of what waits
        raise _TooMany
    waiting_for = [(0, (), unmet, None)]        # the pairs so far, each with those before it
    while waiting_for:
        index, waiting, unmet, pairs = waiting_for.pop()
        while index < len(events) and events[index][3] == "arrives":
            waiting += (events[index][2],)
            index += 1
        spent[0] += 1 + len(waiting)
        if spent[0] > SEARCH:
            raise _TooMany
        if index == len(events):
            found = {}
            while pairs:
                (left, right), pairs = pairs
                found[left] = right
            yield found
            continue
        key = events[index][2]
        if unmet:
            waiting_for.append((index + 1, waiting, unmet - 1, pairs))
        waiting_for += [(index + 1, waiting[:place] + waiting[place + 1:], unmet, ((left, key), pairs))
                        for place, left in reversed([*enumerate(waiting)]) if left != key]


def _loose_ends(ledger):
    """(rows whose direction is open, the balances they may touch, the parts of every balance, when the first
    series may stop, when the last may start from nothing, the possible prints), worked out once."""
    if ledger._loose is None:
        bent = {key for key, (_, item) in ledger._known.items() if len(item.steps) > 1}
        turns = {balance for key in bent for step in ledger._known[key][1].steps for balance in step[:2]}
        parts, stops, starts = {}, [], []
        for balance, events in ledger._events.items():
            if balance:
                found, rest = _parts(sorted(events, key=lambda event: event[:2]))
                stops += [event[0] for event in rest if event[3] == "arrives"][:1]
                starts += [event[0] for part, unmet in found if unmet for event in part if event[3] == "departs"][-1:]
                if balance in ledger._unsure:       # a round within a moment may leave any of these alone
                    stops += [event[0] for event in events if event[3] == "arrives"]
                    starts += [event[0] for event in events if event[3] == "departs"]
                parts[balance] = [*found, (rest, 0)]
        prints = _prints({id(item): item for _, item in ledger._known.values()}.values())
        ledger._loose = bent, turns, parts, min(stops, default=None), max(starts, default=None), prints
    return ledger._loose


def _divided(ledger, inside, start, end, limit):
    known, within = ledger._known, set(inside)
    bent, turns, divided, stops, starts, prints = _loose_ends(ledger)
    reasons, parts, spent = [], [], [0]
    elsewhere = bool(bent) or stops is not None and stops <= end or starts is not None and starts >= start
    for balance in {balance for key in inside for step in known[key][1].steps for balance in step[:2] if step[2]}:
        if balance:
            if balance in ledger._unsure:
                reasons.append("no_order")
            if balance in turns:
                reasons.append("direction")
            parts += [part for part in divided.get(balance, ()) if any(event[2] in within for event in part[0])]
    if within & bent:
        reasons.append("direction")
    ways, linked = {}, set(inside)
    try:
        each = []
        for events, unmet in parts:
            each.append(list(dict.fromkeys(
                frozenset(pair for pair in pairs.items() if within.intersection(pair))
                for pairs in _pairings(events, unmet, spent))))
        for way in product(*each):
            spent[0] += 1
            if spent[0] > SEARCH:
                raise _TooMany
            pairs = [pair for found in way for pair in found]
            following = dict(pairs)
            if len(following) < len(pairs) or len(set(following.values())) < len(pairs) or _rings(following):
                reasons.append("no_order")      # one row at two places, or after itself: no such way
                continue
            linked.update(following, following.values())
            ways[Joining(_chains(known, inside, within, following))] = None
            if len(ways) > limit:
                reasons.append("limit")
                break
    except _TooMany:
        reasons.append("too_many")
    if any(len(known[key][1].keys) > 1 or key in ledger._unsettled or any(_alike(prints, known[key][1])) for key in linked):
        reasons.append("repeat_or_real")
    near = [known[key][1] for key in linked]
    reasons += _doubts(ledger, min([start, *(item.start for item in near)]), max([end, *(item.end for item in near)]))
    return Joinings(tuple(ways)[:limit], not reasons, tuple(dict.fromkeys(reasons)), elsewhere)


def _rings(following):
    passed = set()
    for key in following:
        trail = set()
        while key in following and key not in passed:
            passed.add(key)
            trail.add(key)
            key = following[key]
        if key in trail:
            return True
    return False


def _chains(known, inside, within, following):
    before, chains = {other: one for one, other in following.items()}, []

    def shown(key):
        return (key, *(known[key][1].steps[0] if len(known[key][1].steps) == 1 else (None, known[key][1].steps[0][1], None)))

    for key in inside:
        if before.get(key) in within:
            continue
        rows, gaps, moved = [], [], shown(key)
        if key in before:
            rows.append(shown(before[key]))
        elif moved[1] and moved[3]:
            gaps.append((None, key, None))
        rows.append(moved)
        while rows[-1][0] in within and rows[-1][0] in following:
            rows.append(shown(following[rows[-1][0]]))
        if rows[-1][0] in within and rows[-1][2] and rows[-1][3] != 0:
            gaps.append((rows[-1][0], None, None))
        chains.append(Chain(tuple(rows), tuple(gaps)))
    return tuple(chains)
