"""One account's ledger rebuilt from its balances: which row stood before which, and where rows are missing.

Pure functions over the rows of one ledger (one case, own series and currency; the caller's key is compared
whole and never split). No I/O, no database, nothing here changes a row. ``balance_chain`` reads the rows of
one source member in their printed order; this module reads every row of the ledger, from any number of
members, by time and balance only. Printed order, row numbers and ids never decide anything.

What is proved
    An *arrangement* puts all rows of the ledger one after another without contradicting a written clock. Two
    neighbours *join* when the balance after the first is the balance before the second; otherwise a gap lies
    between them. ``ONLY`` means: so in every arrangement with the fewest gaps. ``SEVERAL``: arrangements with
    the fewest gaps differ, and none is picked. ``NONE``: nothing joins the row to an earlier one.

    Rows given that cannot be read (no balance, no amount, no time, balances that disagree) took place all the
    same: no row they may stand before is ``ONLY``. A row without a time may stand anywhere.

What is never proved
    ``ONLY`` speaks of the rows given, not of the original: it never proves that no row was left out, and where
    one was, ``prior`` may name the wrong row. Missing
    rows that cancel out (one amount in and the same out again) leave every balance as it was, and so do rows
    lost before the first row or after the last. A closed interval says "no single movement is missing here",
    never "nothing else moved", and says it only when
    * the directions were given. An open direction bends: a lost row of twice the amount just before it is read
      as the other direction, and the interval closes;
    * every sub-account of the number is in the rows (or ``shared`` is set).
    Whoever needs more also asks the rows its imports kept waiting and the other ledgers.

Rows of several files
    The caller gives all rows of one ledger under one key, whatever files they came from. Exports that overlap
    repeat rows; ``folds`` names the copies. Copies nobody named are not taken for one row or two: they, and the
    rows that follow them, are ``SEVERAL``, with ``same_as`` naming the row a surplus print repeats, and no
    interval with one in it or beside it is closed. That covers copies of the same written time, copies whose
    clock is off by up to a day and that leave a gap or stand at an end of the ledger, and a round (out and back)
    printed again within half a day. Two kinds leave nothing to see and are not found: a round printed again
    later, which looks like a second round, and a copy that happens to fill the place of a lost row.

Input, one ``Row`` per posting
    ``key``      any hashable, returned as given.
    ``start``, ``end``  the first and last moment the written time may mean (a date only: the whole day; a
                 minute: its 60 seconds; the same moment twice for a second). None: no usable time.
    ``moves``    the signed change of the holder's money the row may stand for: ``(+a,)`` received, ``(-a,)``
                 paid, ``(+a, -a)`` direction open, ``()`` unknown. int or Decimal, never float.
    ``balance``  the balance after the row, or None. An empty cell is None, never 0.
    ``before``   the balance before the row where the original writes that one; both may be given.

``rebuild(rows, liability=False, shared=False, folds=None, unsettled=())`` returns a ``Ledger``.
    ``liability``  the balance is a debt (credit card, loan): it falls with a receipt. The module cannot tell a
                 debt from a ledger whose flags are inverted: ``closings`` counts how well each reading closes,
                 the caller decides from the account's kind.
                 Read the wrong way round, such a ledger falls apart; the few rows that close by accident are
                 answered ``SEVERAL``, "direction", where the rows beside them show it.
    ``folds``    {key of a copy: key of the row it repeats}, as decided elsewhere (two exports of one ledger).
                 The copy is answered ``COPY`` and takes no part; the row it repeats must be given.
    ``unsettled``  keys whose repetition is undecided: they take part, and no interval holding one is closed.
                   The rows about them are judged as if they stood.
    ``shared``   the key is known to hold several sub-accounts' balances. The rows are then told apart by balance
                 alone, and no answer is ``ONLY``: ``prior`` with the reason "one_continuation" is a lead (the
                 one series that can carry the row on; a row that begins another series may stand there by
                 chance). No gap is reported and no interval of the key as a whole is called closed.

``Ledger``
    ``proofs[key] -> Proof``  ``verdict`` and ``reason`` for the row's place after ``prior``; ``move`` and
        ``before`` are filled only where the balances prove them (also when several rows may have stood
        before); ``same_as`` names the row a surplus print repeats; ``stretch`` numbers its closed stretch.
    ``stretches``  runs of rows that join without a gap: opening and closing balance, first and last moment and
        the keys of the rows. A row that joins nothing is a stretch of its own; the rows of no stretch
        (``stretch`` is None) are those that could not be ordered, placed or read, and ``reason`` says which.
    ``gaps``     what lies between neighbouring stretches (``left``, ``right`` number them): the missing sum and
        a ``kind``: "turned" (the row after it closes if its direction is the opposite), "clock" (the rows close
        in another order than their written times), "repeat" (what follows says again what was said shortly
        before), "series" (a stretch further on carries the balance on), "tangle" (rows that cannot be ordered),
        "missing". A kind is a lead for whoever settles the gap, not a proof.
    ``series``   the stretches grouped into balance series, joining only where one continuation is possible.
        In a ledger not known to be shared this is a reading, not a proof.
    ``order(a, b)``   "before", "after", "either", or None when a row has no place (it was left out as
        a copy or a surplus print, or could not be placed or read).
    ``span(start, end)``  whether the interval is closed, from the nearest row before it to the nearest after it.
        Rows whose written times overlap are taken together, so ``keys`` may reach past the interval and
        ``lowest`` be lower than the interval's own, never higher.
        Which joinings are left where it is undecided: ``app.ledger_joinings``.
    ``since(key, end)``   the same from a row on, with the lowest balance any order allows after that row.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from itertools import combinations_with_replacement, product
from math import prod

POLICY = "ledger-sequences-v1"
ONLY, SEVERAL, NONE, COPY = "only", "several", "none", "copy"
CLOSED, OPEN, UNDECIDED = "closed", "open", "undecided"
# Ways of reading one moment (open directions, repeated prints) tried before it is left undecided.
READINGS = 256
# Steps of the search for an order when written times overlap without a moment common to all.
STEPS = 4000
# Rows of one moment whose neighbours are told apart by trying each join, and prints in a row looked past.
JOINS = 64
# Stretches, and the disorder of their written times, within which a gap is explained by the clocks.
CLOCK_STRETCHES, CLOCK_REACH = 12, timedelta(days=1)
# How long after a row the same balances and amount past a gap may be that row printed again.
REPRINT_REACH = timedelta(days=1)
# The same for a whole round (out and back) that comes again and leaves no gap: half a day, as far as a clock of
# twelve hours can be off. An account that is filled and emptied by the like amounts every day keeps its answers.
ECHO_REACH = timedelta(hours=12)
# Different rows of overlapping times beyond which no order is looked for.
OVERLAP = 1500


@dataclass(frozen=True, slots=True)
class Row:
    key: object
    start: object
    end: object
    moves: tuple
    balance: object = None
    before: object = None


@dataclass(frozen=True, slots=True)
class Proof:
    verdict: str
    reason: str
    prior: object = None
    move: object = None
    before: object = None
    same_as: object = None
    stretch: int | None = None


@dataclass(frozen=True, slots=True)
class Stretch:
    opening: object
    closing: object
    start: object
    end: object
    keys: tuple


@dataclass(frozen=True, slots=True)
class Gap:
    left: int | None        # stretch before and after the gap; None beside rows that could not be ordered
    right: int | None
    difference: object      # what the missing rows add up to, or None when a side has no single balance
    kind: str


@dataclass(frozen=True, slots=True)
class Span:
    state: str
    reasons: tuple
    opening: object = None
    closing: object = None
    lowest: object = None
    keys: tuple = ()


@dataclass(slots=True)
class _Class:
    """Rows alike in time, amount, direction and balance, and the (before, after, move) each may be."""
    start: object
    end: object
    steps: tuple
    keys: list


@dataclass(slots=True)
class _Moment:
    """Rows whose written times overlap, directly or through one another; moments themselves never do."""
    classes: list
    start: object
    end: object
    state: str = "tangle"        # joined | tangle | loose
    entry: object = None         # balance before and after the moment as read
    exit: object = None
    chosen: list = field(default_factory=list)   # (class, before, after, move) of the reading taken
    linked: bool = False         # its entry is the previous moment's exit
    counted: bool = True         # the number of real rows among repeated prints is settled
    settled: bool = True         # directions are the same in every reading that closes, and not all reversed
    shifting: bool = False       # an arrangement as good puts the neighbouring gap inside the moment
    copied: bool = False         # its rows may be rows printed shortly before, once more
    spare: bool = False          # it holds more prints of a row than the balances leave room for
    crossed: bool = False        # a row given but not readable may lie between it and the row before
    adrift: bool = False         # ends where it began with nothing on one side to say where that is
    unheld: bool = False         # nothing before it says where it began, and it passes a balance twice
    turned: bool = False         # its stretch closes as well with every direction reversed
    stretch: int | None = None


def _walk(steps, entry):
    """(before the first, after the last) of a walk that takes every step once and each where the last one
    ended, from ``entry`` or, when that is None, from wherever it can begin; None when there is no such walk.

    It exists exactly when the steps hang together and every balance is entered as often as it is left but for
    the two ends (Euler), and then all walks from one start end alike. A closed walk without an entry may begin
    at any of its balances: (None, None) unless it stands at one only."""
    surplus, group = defaultdict(int), {}

    def root(balance):
        while group.setdefault(balance, balance) != balance:
            group[balance] = group[group[balance]]
            balance = group[balance]
        return balance

    for before, after, *_ in steps:
        surplus[before] += 1
        surplus[after] -= 1
        group[root(before)] = root(after)
    if len({root(step[0]) for step in steps}) != 1:
        return None
    odd = {balance: count for balance, count in surplus.items() if count}
    if not odd:
        if entry is None:
            return (None, None) if len(surplus) > 1 else (steps[0][0], steps[0][0])
        return (entry, entry) if entry in surplus else None
    if sorted(odd.values()) != [-1, 1]:
        return None
    last, first = sorted(odd, key=odd.get)
    return (first, last) if entry is None or entry == first else None


def _reach(steps, start, without=()):
    """The balances that steps other than ``without`` lead to from ``start``."""
    onward = defaultdict(list)
    for index, (before, after, *_) in enumerate(steps):
        if index not in without:
            onward[before].append(after)
    seen, waiting = {start}, [start]
    while waiting:
        for after in onward[waiting.pop()]:
            if after not in seen:
                seen.add(after)
                waiting.append(after)
    return seen


def _timed(steps, times, entry):
    """Whether some walk over ``steps`` keeps to the written times: True, False, or None when not settled."""
    order = sorted(range(len(steps)), key=lambda index: times[index][1])
    left, trail, tried = set(order), [], set()
    onward = defaultdict(list)
    for index in order:
        onward[steps[index][0]].append(index)

    def ready(balance):
        limit = next((times[index][1] for index in order if index in left), None)
        found = [index for index in onward[balance] if index in left and times[index][0] <= limit]
        return iter(dict.fromkeys(sorted(found, key=lambda index: (times[index][1], times[index][0]))))

    starts = [entry] if entry is not None else list(dict.fromkeys(step[0] for step in steps))
    spent = 0
    for start in starts:
        choices = [ready(start)]
        while choices:
            spent += 1
            if spent > STEPS + 4 * len(steps):
                return None
            index = next(choices[-1], None)
            if index is None:
                choices.pop()
                if trail:
                    left.add(trail.pop())
                continue
            left.discard(index)
            trail.append(index)
            if not left:
                return True
            state = (steps[index][1], frozenset(left)) if len(left) <= 40 else None
            if state is not None and state in tried:
                left.add(trail.pop())
                continue
            if state is not None:
                tried.add(state)
            choices.append(ready(steps[index][1]))
        left, trail = set(order), []
    return False


def _steps(row, sign):
    """The (balance before, balance after, move) a row may be, as far as its own cells agree."""
    found = []
    for move in dict.fromkeys(row.moves):
        change = sign * move
        before = row.balance - change if row.balance is not None else row.before
        after = row.balance if row.balance is not None else None if before is None else before + change
        if before is not None and (row.before is None or row.before == before):
            found.append((before, after, move))
    return tuple(found)


def _overlapping(classes):
    """Split classes, sorted by start, into moments."""
    moments, latest = [], None
    for item in classes:
        if moments and item.start <= latest:
            moments[-1].classes.append(item)
            latest = max(latest, item.end)
        else:
            moments.append(_Moment([item], item.start, item.end))
            latest = item.end
        moments[-1].end = latest
    return moments


def _readings(moment, entry):
    """Every way to take the moment's rows (directions left open, prints repeated) in which they walk from
    ``entry``: [(steps with their class, entry, exit)]; None when there are too many to try."""
    classes = moment.classes
    if entry is not None and any(len(item.steps) > 1 for item in classes):
        # A direction whose balance before nothing arrives at cannot close.
        arrivals = Counter(after for item in classes for after in {step[1] for step in item.steps})
        options = [tuple(step for step in item.steps
                         if step[0] == entry or arrivals[step[0]] > (len(item.keys) == 1 and any(
                             other[1] == step[0] for other in item.steps)))
                   for item in classes]
        if not all(options):
            return []
    else:
        options = [item.steps for item in classes]
    ways = prod(sum(1 for count in range(1, len(item.keys) + 1)
                    for _ in combinations_with_replacement(steps, count)) if len(item.keys) < 9 else READINGS + 1
                for item, steps in zip(classes, options))
    if ways > READINGS:
        return None
    each = [[taken for count in range(1, len(item.keys) + 1) for taken in combinations_with_replacement(steps, count)]
            for item, steps in zip(classes, options)]
    free = max(item.start for item in classes) <= min(item.end for item in classes)
    found = []
    for way in product(*each):
        steps = [(step[0], step[1], step[2], place) for place, taken in enumerate(way) for step in taken]
        ends = _walk(steps, entry)
        if ends is None:
            continue
        if not free:
            timed = _timed(steps, [(classes[step[3]].start, classes[step[3]].end) for step in steps], ends[0])
            if timed is None:
                return None
            if not timed:
                continue
        found.append((steps, *ends))
    return found


def _begins(moment):
    """The one balance the moment can begin at, when it closes in itself; else None."""
    if len(moment.classes) == 1 and len(moment.classes[0].keys) == 1:
        steps = moment.classes[0].steps
        return steps[0][0] if len(steps) == 1 else None
    if any(len(item.steps) > 1 or len(item.keys) > 1 for item in moment.classes):
        return None
    ends = _walk([item.steps[0] for item in moment.classes], None)
    return ends[0] if ends else None


def _read(moment, head, following):
    """Read one moment after the balance ``head`` (None: not known). ``following``: the balance the next moment
    begins at, or None."""
    linked, found = True, _readings(moment, head) if head is not None else []
    if found == []:
        linked, found = False, _readings(moment, None)
    if not found:
        return
    times = [(item.start, item.end) for item in moment.classes]
    free = max(start for start, _ in times) <= min(end for _, end in times)

    def goes_on(reading):
        steps, _, end = reading
        if end is not None:
            return end == following
        return any(following == step[0] for step in steps) and (
            free or _timed(steps, [times[step[3]] for step in steps], following) is not False)

    fitting = [reading for reading in found if following is not None and goes_on(reading)]
    found = fitting or found
    if len({reading[2] for reading in found}) > 1:
        return
    steps, entry, end = found[0]
    if entry is None and end is None and fitting:
        entry = end = following          # a closed walk ends where the next moment goes on, so it began there
    counts = {tuple(sorted(Counter(step[3] for step in reading[0]).items())) for reading in found}
    moves = {tuple(sorted((step[3], step[2]) for step in reading[0])) for reading in found}
    if len({reading[1] for reading in found}) > 1:
        entry = None
    moment.state, moment.chosen, moment.entry, moment.exit = "joined", steps, entry, end
    # Beside a gap nothing says which of the repeated prints the missing rows account for.
    moment.counted = len(counts) == 1 and (linked or all(len(item.keys) == 1 for item in moment.classes))
    moment.linked, moment.settled = linked, len(moves) == len(counts)


def _split(moment):
    """A moment of overlapping times that does not close as a whole: the rows of the widest times are set
    aside until what remains stands at separate moments."""
    rest, aside = sorted(moment.classes, key=lambda item: item.start), []
    if len(rest) > OVERLAP:
        return [], rest
    while rest:
        parts = _overlapping(rest)
        mixed = [part for part in parts
                 if max(item.start for item in part.classes) > min(item.end for item in part.classes)]
        if not mixed:
            return parts, aside
        for part in mixed:
            widest = max(part.classes, key=lambda item: item.end - item.start)
            aside.append(widest)
            rest = [item for item in rest if item is not widest]
    return [], aside


class Ledger:
    """What the balances of one ledger prove; see the module description. Made by ``rebuild``."""

    def __init__(self):
        self.proofs, self.stretches, self.gaps, self.series = {}, (), (), ()
        self._moments, self._starts, self._ends, self._places = [], [], [], {}
        self._aside, self._unread, self._undated, self._doubtful = [], [], False, []
        self._shared = self._blank = False
        self._unplaced = []
        self._unsettled, self._events, self._known, self._unsure = frozenset(), {}, {}, frozenset()
        self._loose = None

    # ------------------------------------------------------------ questions

    def order(self, one, other):
        """Whether ``one`` stood "before" or "after" ``other`` in every arrangement, or "either"."""
        first, second = self._places.get(one), self._places.get(other)
        if first is None or second is None or one == other:
            return None
        if first[0] != second[0]:
            return "before" if first[0] < second[0] else "after"
        moment = self._moments[first[0]]
        a, b = (moment.classes[place[1]] for place in (first, second))
        if a.end < b.start or b.end < a.start:
            return "before" if a.end < b.start else "after"
        if (moment.state != "joined" or moment.entry is None or a is b or not moment.counted
                or moment.shifting or moment.copied or moment.spare or moment.crossed or moment.adrift):
            return "either"
        index = {step[3]: number for number, step in enumerate(moment.chosen)}
        if len(index) < len(moment.chosen) or not moment.settled or len(a.keys) > 1 or len(b.keys) > 1:
            return "either"
        if self._must_precede(moment, index[first[1]], index[second[1]]):
            return "before"
        return "after" if self._must_precede(moment, index[second[1]], index[first[1]]) else "either"

    @staticmethod
    def _must_precede(moment, a, b):
        # b before a needs a way to b without a, and from b on to a.
        steps, without = moment.chosen, {a, b}
        return (steps[b][0] not in _reach(steps, moment.entry, without)
                or steps[a][0] not in _reach(steps, steps[b][1], without))

    def span(self, start, end):
        """Whether the ledger is closed over [start, end], with a row on each side that joins it."""
        if start > end:
            raise ValueError("the interval ends before it starts")
        first, last = bisect_left(self._ends, start), bisect_right(self._starts, end)
        return self._span(first, last, start, end)

    def since(self, key, end):
        """The same from the row ``key`` on: the row itself is the near side. ``lowest`` is the lowest balance of
        every row that may have followed it, itself included."""
        place = self._places.get(key)
        if place is None:
            return Span(UNDECIDED, (self.proofs[key].reason if key in self.proofs else "unknown_row",))
        moment = self._moments[place[0]]
        last = max(bisect_right(self._starts, end), place[0] + 1)
        found = self._span(place[0], last, moment.start, max(end, moment.end), near=False)
        if found.state == CLOSED and moment.unheld:
            return Span(UNDECIDED, ("loose_edge",), keys=found.keys)
        if found.state != CLOSED:
            return found
        own = next(step for step in moment.chosen if step[3] == place[1])
        followers = [name for name in found.keys if name != key and self.order(name, key) != "before"]
        balances = [own[1]] + [self._after(name) for name in followers]
        return Span(CLOSED, found.reasons, own[1], found.closing, min(balances), tuple(followers))

    def _after(self, key):
        number, place = self._places[key]
        return next(step[1] for step in self._moments[number].chosen if step[3] == place)

    def _span(self, first, last, start, end, near=True):
        if self._shared:
            return Span(UNDECIDED, ("shared",))
        reasons, broken = [], False
        if self._blank:
            reasons.append("no_balance")
        if self._undated:
            reasons.append("undated_row")
        edge = first - 1 if near else first
        if edge < 0:
            reasons.append("no_row_before")
        if last >= len(self._moments):
            reasons.append("no_row_after")
        within = self._moments[max(edge, 0):last + 1]
        if within:
            start, end = min(start, within[0].start), max(end, within[-1].end)
        for name, places in (("unread_row", self._unread), ("unplaced_row", self._aside), ("unsettled_copy", self._doubtful)):
            if any(low <= end and high >= start for low, high in places):
                reasons.append(name)
        inside = self._moments[first:last]
        if any(moment.state != "joined" for moment in within):
            reasons.append("no_order")
        for moment in within:
            if moment.state != "joined":
                continue
            if moment.adrift:
                reasons.append("loose_edge")
            if not moment.counted or moment.copied or moment.spare:
                reasons.append("repeat_or_real")
            if not moment.settled:
                reasons.append("direction")
        if any(moment.shifting for moment in within):
            reasons.append("gap_nearby")
        if len({moment.stretch for moment in within if moment.stretch is not None}) > 1:
            reasons.append("gap")
            broken = True
        reasons = tuple(dict.fromkeys(reasons))
        keys = tuple(key for moment in inside for item in moment.classes for key in item.keys if key in self._places)
        if reasons:
            return Span(OPEN if broken and reasons == ("gap",) else UNDECIDED, reasons, keys=keys)
        opening, closing = (within[0].exit, inside[-1].exit) if inside and near else (
            (inside[0].entry, inside[-1].exit) if inside else (within[0].exit, within[0].exit))
        balances = [step[1] for moment in inside for step in moment.chosen]
        lowest = min(balances if opening is None else [opening, *balances])
        return Span(CLOSED, (), opening, closing, lowest, keys)


def rebuild(rows, *, liability=False, shared=False, folds=None, unsettled=()):
    """Rebuild one ledger; see the module description."""
    ledger, sign, folds, unsettled = Ledger(), -1 if liability else 1, folds or {}, set(unsettled)
    ledger._shared, ledger._unsettled = shared, frozenset(unsettled)
    classes, seen = {}, set()
    for row in rows:
        if row.key in seen:
            raise ValueError("row keys must be unique")
        seen.add(row.key)
        if row.start is not None and row.end is not None and row.start > row.end:
            raise ValueError("a row's time ends before it starts")
        if any(isinstance(value, float) for value in (*row.moves, row.balance, row.before)):
            raise TypeError("amounts are int or Decimal")
        if row.key in folds:
            ledger.proofs[row.key] = Proof(COPY, "copy", same_as=folds[row.key])
            continue
        steps = _steps(row, sign)
        if row.start is None or row.end is None or not steps:
            undated = row.start is None or row.end is None
            reason = ("no_time" if undated else "no_amount" if not row.moves else
                      "no_balance" if row.balance is None and row.before is None else "balances_disagree")
            ledger.proofs[row.key] = Proof(NONE, reason)
            if undated:
                ledger._undated = True
            else:
                ledger._unread.append((row.start, row.end))
            continue
        if row.key in unsettled:
            ledger._doubtful.append((row.start, row.end))
        known = classes.get((row.start, row.end, steps))
        if known is None:
            classes[row.start, row.end, steps] = _Class(row.start, row.end, steps, [row.key])
        else:
            known.keys.append(row.key)
    if any(folds[key] not in seen or folds[key] in folds for key in seen & folds.keys()):
        raise ValueError("a copy is folded into a row that is given and is no copy itself")
    ordered = sorted(classes.values(), key=lambda item: (item.start, item.end))
    if shared:
        _tell_apart(ledger, ordered, unsettled)
        return ledger
    if _is_blank(ordered):
        ledger._blank = True
        for item in ordered:
            ledger._unread.append((item.start, item.end))
            ledger.proofs.update((key, Proof(NONE, "no_balance")) for key in item.keys)
        return ledger
    _join(ledger, ordered)
    _cross(ledger)
    _suspect(ledger)
    _shift(ledger)
    _doubt_turned(ledger)
    _loosen(ledger)
    _bend(ledger)
    _prove(ledger, unsettled)
    _explain(ledger)
    return ledger


def _is_blank(classes):
    """One balance beside every amount: a column nobody filled in."""
    moving = [item for item in classes if any(step[2] for step in item.steps)]
    return len(moving) > 1 and len({step[1] for item in classes for step in item.steps}) == 1


def _join(ledger, classes):
    waiting, moments = _overlapping(classes)[::-1], []
    head = None
    while waiting:
        moment = waiting.pop()
        only = moment.classes[0]
        if len(moment.classes) == 1 and len(only.keys) == 1 and len(only.steps) == 1:
            before, after, move = only.steps[0]
            moment.state, moment.chosen, moment.entry, moment.exit = "joined", [(before, after, move, 0)], before, after
            moment.linked = head is not None and before == head
        else:
            _read(moment, head, _begins(waiting[-1]) if waiting else None)
            if moment.state != "joined" and max(item.start for item in moment.classes) > min(item.end for item in moment.classes):
                parts, aside = _split(moment)
                ledger._aside.extend((item.start, item.end) for item in aside)
                ledger._unplaced += aside
                ledger.proofs.update((key, Proof(SEVERAL, "unplaced")) for item in aside for key in item.keys)
                # Wherever such a row stands it may take the place of a join.
                for near in (*moments[-1:], *parts, *waiting[-1:]):
                    near.shifting = True
                waiting.extend(parts[::-1])
                continue
        head = moment.exit
        moments.append(moment)
    ledger._moments = moments
    ledger._starts = [moment.start for moment in moments]
    ledger._ends = [moment.end for moment in moments]
    for number, moment in enumerate(moments):
        for place, item in enumerate(moment.classes):
            ledger._places.update((key, (number, place)) for key in item.keys)
        taken = Counter(step[3] for step in moment.chosen)
        moment.spare = moment.state == "joined" and any(len(item.keys) > taken[place] for place, item in enumerate(moment.classes))
    stretches = []
    for number, moment in enumerate(moments):
        if moment.state != "joined":
            continue
        if number and moment.linked and moments[number - 1].state == "joined":
            stretches[-1].append(moment)
        else:
            stretches.append([moment])
        moment.stretch = len(stretches) - 1
    ledger.stretches = tuple(
        Stretch(group[0].entry, group[-1].exit, group[0].start, group[-1].end,
                tuple(key for moment in group for item in moment.classes for key in item.keys)) for group in stretches)


def _shift(ledger):
    """Mark the joins that a neighbouring gap leaves open. A moment of several rows beside a gap may as well hold
    the gap itself: another order of its rows, with the gap inside, joins what lies beyond (the balance beyond is
    one the moment passes). Where such a moment, or the one next to it, can begin or end at another balance (it
    ends where it began, a direction is open, a repeated print lies on a loop), the doubt passes on."""
    moments, waiting = ledger._moments, []

    def passed(moment):
        return {balance for item in moment.classes for step in item.steps for balance in step[:2]}

    def mark(number):
        if not moments[number].shifting:
            moments[number].shifting = True
            waiting.append(number)

    def loose(moment, end):
        if len(moment.classes) == 1:
            return len({step[end] for step in moment.classes[0].steps}) > 1
        steps = [step for item in moment.classes for step in item.steps]
        return moment.entry == moment.exit or any(
            len(item.steps) > 1 or len(item.keys) > 1 and item.steps[0][0] in _reach(steps, item.steps[0][1])
            for item in moment.classes)

    waiting.extend(number for number, moment in enumerate(moments) if moment.shifting)
    for number, moment in enumerate(moments):
        if moment.crossed:              # what the row between them did to the balance is not known
            for near, end in ((number - 1, 1), (number, 0)):
                if near >= 0 and moments[near].state == "joined" and loose(moments[near], end):
                    mark(near)
    for number in range(1, len(moments)):
        left, right = moments[number - 1], moments[number]
        if right.linked and left.state == right.state == "joined" and not (
                left.spare or right.spare or left.copied or right.copied):
            continue            # a print left out may as well be a row, and one that joins be none: a gap may lie here
        for near, other, end in ((number - 1, right, 0), (number, left, 1)):
            moment = moments[near]
            if moment.state != "joined" or len(moment.classes) == 1:
                continue
            beyond = passed(other) if len(other.classes) > 1 else {step[end] for step in other.classes[0].steps}
            place, way = (number, 1) if end == 0 else (number - 1, -1)
            steps = 0
            while moments[place].copied and 0 <= place + way < len(moments) and steps < JOINS:
                place, steps = place + way, steps + 1       # left out, the next one is beside this one
                beyond |= passed(moments[place])
            if steps == JOINS or passed(moment) & beyond:
                mark(near)
    while waiting:
        number = waiting.pop()
        moment = moments[number]
        if number + 1 < len(moments) and moments[number + 1].linked and (loose(moment, 1) or loose(moments[number + 1], 0)):
            mark(number + 1)
        if number and moment.linked and (
                len(moments[number - 1].classes) > 1 or len(moments[number - 1].classes[0].steps) > 1) and (
                loose(moment, 0) or loose(moments[number - 1], 1)):
            mark(number - 1)


def _suspect(ledger):
    """Mark rows that may be rows printed shortly before, once more (a second export under another clock), or as
    well the like amount again; nothing says which of the clocks is the right one. Those that can be left out with
    no gap more than before form rounds: back to where they began, by themselves (within ECHO_REACH), or (within
    REPRINT_REACH) up to or from a gap or an end of the ledger, or with a row whose direction is open and that
    closes the other way round once they are gone."""
    moments, seen, brief, long, over, bends, wide = ledger._moments, defaultdict(list), [], [], [], [], []
    for number, moment in enumerate(moments):
        before = moments[number - 1] if number else None
        if not (before and moment.linked and before.state == "joined"):
            if before:
                over += _broken(before.end, ("end", number), before, 1)
            over += _broken(moment.start, ("begin", number), moment, 0)
        since = before.end if before else moment.start
        if len(moment.classes) > 1 and moment.entry == moment.exit:     # a round may begin at any balance it passes
            passed = sorted({balance for step in moment.chosen for balance in step[:2]})
            bends += [(when, *way) for when in {since, moment.start, moment.end}
                      for pair in zip(passed, passed[1:]) for way in (pair, pair[::-1])]
        for item in moment.classes:
            taken = {step[0] for step in moment.chosen if moment.classes[step[3]] is item} or {step[0] for step in item.steps}
            # Read the other way round, it joins what ends elsewhere or, where only the balance before it is
            # written, what begins elsewhere. The first join is anywhere between the moment before and the row.
            bends += [(when, one, step[0]) for when in {since, item.start} for one in taken for step in item.steps if step[0] != one]
            bends += [(item.start, one[1], other[1]) for one in item.steps for other in item.steps if one[1] != other[1]]
            for step in item.steps:
                if step[2]:
                    seen[step].append((item, number))
    if moments:
        over += _broken(moments[-1].end, ("end", len(moments)), moments[-1], 1)
    for item in ledger._unplaced:           # it has no place, and may still be the print that stands
        for step in item.steps:
            if step in seen:
                seen[step].append((item, None))
    for step, printed in seen.items():
        printed.sort(key=lambda one: one[0].start)
        since, latest = [None], printed[0][0].end       # a wide time may end after later prints have begun
        for item, _ in printed[1:]:
            since.append(item.start - latest)
            latest = max(latest, item.end)
        since.append(None)
        for place, (item, number) in enumerate(printed):
            apart = min((time for time in since[place:place + 2] if time is not None), default=None)
            if number is not None and (len(item.keys) > 1 or apart is not None and apart <= REPRINT_REACH):
                long.append((item.start, *step[:2], number))
                wide.append((moments[number], long[-1]))
                if len(item.keys) > 1 or apart <= ECHO_REACH:
                    brief.append((moments[number], long[-1]))
                if item.end != item.start:              # and it may lie near a gap by its end alone
                    long.append((item.end, *step[:2], number))
    begun = moments[0].start if moments else None

    def windows(edges, reach):
        """Two neighbouring windows of its reach hold a round. Rows of overlapping times stay together."""
        found = defaultdict(list)
        for moment, edge in edges:
            places = {(time - begun) // reach for time in (moment.start, moment.end)}
            for place in places | {place + 1 for place in places}:
                found[place].append(edge)
        return found

    for edges in windows(brief, ECHO_REACH).values():
        _mark_rounds(moments, edges, None)
    if bends:
        turning = defaultdict(list)
        for edge in bends:
            for place in range(2):
                turning[(edge[0] - begun) // REPRINT_REACH + place].append(edge[1:])
        for place, edges in windows(wide, REPRINT_REACH).items():
            if place in turning:
                _mark_rounds(moments, edges, turning[place])
        bends.sort(key=lambda edge: edge[0])
    turns = [edge[0] for edge in bends]
    # The gaps, taken together while they lie within the reach of the first, and what stands about them.
    long.sort(key=lambda edge: edge[0])
    over.sort(key=lambda edge: edge[0])
    times, first = [edge[0] for edge in long], 0
    while first < len(over):
        after = first
        while after < len(over) and over[after][0] - over[first][0] <= REPRINT_REACH:
            after += 1
        begin, end = over[first][0], over[after - 1][0]     # differences only: a written year may be 1 or 9999
        near, turning = (edges[bisect_left(when, -REPRINT_REACH, key=lambda time: time - begin):
                               bisect_right(when, REPRINT_REACH, key=lambda time: time - end)]
                         for edges, when in ((long, times), (bends, turns)))
        # On the far side of a break any balance may be: all lead out to it, and back in from it.
        gaps = [("out" if one is None else one, "in" if other is None else other) for _, one, other in over[first:after]]
        gaps += [edge for balance in {at for edge in near for at in edge[1:3]} for edge in ((balance, "out"), ("in", balance))]
        _mark_rounds(moments, near, gaps + [edge[1:] for edge in turning])
        first = after
    # A print left out within one moment may as well be the one that stands, and its like nearby the one too many.
    standing, spare = defaultdict(list), defaultdict(list)
    for number, moment in enumerate(moments):
        taken = Counter(step[3] for step in moment.chosen)
        for place, item in enumerate(moment.classes):
            standing[item.steps].append(number)
            if moment.state == "joined" and len(item.keys) > taken[place]:
                spare[item.steps].append(number)
    for steps, numbers in spare.items():
        for number in standing[steps]:
            place = bisect_left(numbers, number)
            for other in (*numbers[max(place - 1, 0):place], *numbers[place:place + 2]):
                early, late = moments[min(number, other)], moments[max(number, other)]
                if number != other and late.start - early.end <= REPRINT_REACH:
                    early.copied = late.copied = True


def _bend(ledger):
    """A direction left open is read from the balance before the row. Beside a row that may be a print of another, or
    a round nothing holds, that balance is not known: the row may have moved the other way. Rows of one moment pass
    the doubt on."""
    moments = ledger._moments
    for number, moment in enumerate(moments):
        if moment.spare and any(len(item.steps) > 1 for item in moment.classes):
            moment.settled = False
        if moment.copied or moment.spare or moment.adrift:
            for way in (1, -1):
                near = number + way
                while 0 <= near < len(moments):
                    several = len(moments[near].classes) > 1 or len(moments[near].classes[0].keys) > 1
                    ends = {step[1] for step in moments[near].classes[0].steps}
                    if all(len(item.steps) == 1 for item in moments[near].classes) or way < 0 and not several and len(ends) == 1:
                        break
                    if not moments[near].settled and moments[near].state == "joined":
                        break
                    moments[near].settled = False
                    if not several:
                        break
                    near += way


def _broken(time, name, moment, end):
    """The ways (time, from, to) into a break after ``moment`` (1) or out of one before it (0). On the far side of
    a break any balance may be: None."""
    if end:
        return [(time, balance, name) for balance in _ends(moment, 1)] + [(time, name, None)]
    return [(time, None, name)] + [(time, name, balance) for balance in _ends(moment, 0)]


def _ends(moment, end):
    """The balances a moment may begin (0) or end (1) at."""
    known = moment.exit if end else moment.entry
    if moment.state == "joined" and known is not None:
        return {known}
    return {step[end] for item in moment.classes for step in item.steps}


def _mark_rounds(moments, prints, gaps):
    """Mark the moments of the ``prints`` (time, from, to, moment) that lie on a closed way; given
    ``gaps`` (from, to), on one that leads over one of them."""
    if not prints:
        return
    onward, back = defaultdict(set), defaultdict(set)
    for one, other in (*(gaps or ()), *(edge[1:3] for edge in prints)):
        onward[one].add(other)
        back[other].add(one)

    def visit(ways, start, visited):
        """Everything not yet visited that ``ways`` lead to, in the order it is left behind."""
        visited.add(start)
        trail, left = [(start, iter(ways[start]))], []
        while trail:
            node, following = trail[-1]
            for other in following:
                if other not in visited:
                    visited.add(other)
                    trail.append((other, iter(ways[other])))
                    break
            else:
                left.append(node)
                trail.pop()
        return left

    visited, order, part = set(), [], {}
    for node in list(onward):
        if node not in visited:
            order += visit(onward, node, visited)
    visited = set()
    for node in reversed(order):
        if node not in visited:
            part.update(dict.fromkeys(visit(back, node, visited), node))
    held = {part[one] for one, other in gaps or () if part[one] == part[other]}
    for _, one, other, number in prints:
        if part[one] == part[other] and (gaps is None or part[one] in held):
            moments[number].copied = True


def _cross(ledger):
    """Mark the joins a row that was given but could not be read may lie in: it may stand before any row that
    ends later than it starts, and after any that starts earlier than it ends. Without a time it may stand
    anywhere."""
    moments = ledger._moments
    crossing = [0] * (len(moments) + 2)
    for start, end in ledger._unread:
        first, last = bisect_left(ledger._ends, start), bisect_right(ledger._starts, end)
        crossing[first] += 1
        crossing[max(first, last) + 1] -= 1
    across = 0
    for number, moment in enumerate(moments):
        across += crossing[number]
        moment.crossed = across > 0 or ledger._undated


def _loosen(ledger):
    """Mark the rounds (out and back) nothing holds: at an end of the ledger, beside a gap, a doubtful print or
    a row that could not be read. Such a round may begin at any balance it passes, and so may the round beside
    it at those of them it passes too."""
    moments = ledger._moments

    def turns(moment):
        """Whether the rows pass a balance twice: taking rows nothing leads to away does not exhaust them."""
        steps = [step[:2] for step in moment.chosen if step[0] != step[1]]
        arriving, onward = Counter(after for _, after in steps), defaultdict(list)
        for before, after in steps:
            onward[before].append(after)
        waiting, gone = [balance for balance in onward if not arriving[balance]], 0
        while waiting:
            for after in onward[waiting.pop()]:
                gone += 1
                arriving[after] -= 1
                if not arriving[after]:
                    waiting.append(after)
        return gone < len(steps)

    def holds(number):
        """Whether the join between a moment and the one before it is beyond doubt."""
        if not 0 < number < len(moments):
            return False
        left, right = moments[number - 1], moments[number]
        return left.state == "joined" and right.linked and not (
            right.crossed or left.copied or left.spare or right.copied or right.spare)

    for way in (1, -1):
        others = None                                   # None: any balance
        for number in range(len(moments))[::way]:
            moment = moments[number]
            if moment.state != "joined":
                continue
            if not holds(number if way > 0 else number + 1):
                others = None
                moment.unheld |= way > 0 and turns(moment)
            passed = {balance for step in moment.chosen for balance in step[:2]} if moment.entry == moment.exit else set()
            others = (passed if others is None else passed & others) - {moment.exit}
            moment.adrift |= bool(others)


def _doubt_turned(ledger):
    """Where the directions given are the wrong way round (a debt read as a deposit, inverted flags), nearly every
    row stands alone, yet equal amounts of one moment can still close by accident. A stretch that with every
    direction reversed closes too, and then joins a neighbour it does not join as given, proves nothing."""
    moments, groups = ledger._moments, defaultdict(list)
    for number, moment in enumerate(moments):
        if moment.stretch is not None:
            groups[moment.stretch].append(number)

    def turned(moment):
        return [(after + after - before, after) for item in moment.classes for before, after, *_ in item.steps]

    for numbers in groups.values():
        steps = [(after + after - before, after) for number in numbers for before, after, *_ in moments[number].chosen]
        ends = _walk(steps, None) if len(steps) > 1 and any(before != after for before, after in steps) else None
        if ends is None:
            continue
        passed = {balance for step in steps for balance in step}
        left = {step[1] for moment in moments[max(numbers[0] - 1, 0):numbers[0]] for step in turned(moment)}
        right = {step[0] for moment in moments[numbers[-1] + 1:numbers[-1] + 2] for step in turned(moment)}
        if left & (passed if ends[0] is None else {ends[0]}) or right & (passed if ends[1] is None else {ends[1]}):
            for number in numbers:
                moments[number].settled, moments[number].turned = False, True


def _joins(moment):
    """For each step of a joined moment, the steps (or -1: the row before the moment) it may directly follow in
    some walk, and the steps that may end the moment; None when that is not told apart."""
    steps, times = moment.chosen, [(moment.classes[step[3]].start, moment.classes[step[3]].end) for step in moment.chosen]
    arriving, count = defaultdict(list), len(steps)
    for index, step in enumerate(steps):
        arriving[step[1]].append(index)

    def together(left, right):
        """Whether the walk survives with ``left`` directly before ``right`` (-1: the entry, count: the exit)."""
        before = object() if left < 0 else steps[left][0]
        after = object() if right == count else steps[right][1]
        rest = [step[:2] for index, step in enumerate(steps) if index not in (left, right)] + [(before, after)]
        if left >= 0:
            rest.append((entrance, moment.entry))
        if right < count:
            rest.append((moment.exit, outlet))
        group = {}

        def root(balance):
            while group.setdefault(balance, balance) != balance:
                balance = group[balance]
            return balance

        for one, other in rest:
            group[root(one)] = root(other)
        return len({root(one) for one, _ in rest}) == 1

    entrance, outlet = object(), object()
    found, last = [], arriving[moment.exit]
    earliest = min(end for _, end in times)
    for index, step in enumerate(steps):
        near = [other for other in arriving[step[0]] if other != index and times[other][0] <= times[index][1]]
        if step[0] == moment.entry and times[index][0] <= earliest:
            near.append(-1)
        if len(near) > 1:
            near = [other for other in near if together(other, index)] if count <= JOINS else None
        found.append(near)
    latest = max(start for start, _ in times)
    last = [index for index in last if times[index][1] >= latest]
    if len(last) > 1:
        last = [index for index in last if together(index, count)] if count <= JOINS else None
    return found, last


def _prove(ledger, unsettled):
    proofs, final = ledger.proofs, None       # final: the one row that ended the previous moment, if told apart

    def withdraw(moment, keys, reason):
        """No prior row is named; a movement stays where the row's own direction says it too."""
        for item in moment.classes:
            for key in keys.intersection(item.keys):
                held = proofs[key]
                known = held.move is not None and len(item.steps) == 1
                proofs[key] = Proof(SEVERAL, reason, None, held.move if known else None, held.before if known else None,
                                    held.same_as, moment.stretch)

    for number, moment in enumerate(ledger._moments):
        previous = ledger._moments[number - 1] if number else None
        every = {key for item in moment.classes for key in item.keys}
        if moment.state != "joined":
            proof = Proof(SEVERAL, "repeat_or_real" if moment.copied else "no_order", stretch=moment.stretch)
            proofs.update((key, proof) for item in moment.classes for key in item.keys)
            final = None
            continue
        joined = moment.linked and previous is not None and previous.state == "joined"
        opened = "first" if number == 0 else "gap" if previous.state == "joined" else "after_no_order"
        unmet = NONE
        if not joined and previous is not None:
            # A neighbour whose own order is open may have ended at the balance this one needs.
            before = {step[0] for item in moment.classes for step in item.steps}
            if previous.shifting or previous.copied or previous.state != "joined" and before & {
                    step[1] for item in previous.classes for step in item.steps}:
                unmet, opened = SEVERAL, "gap_nearby" if previous.shifting or previous.copied else opened
        steps = moment.chosen
        if len(steps) == 1 and len(moment.classes[0].keys) == 1:
            before, _, move, _ = steps[0]
            key = moment.classes[0].keys[0]
            if moment.shifting:
                proof = Proof(SEVERAL, "gap_nearby", stretch=moment.stretch)
            elif not joined:
                proof = Proof(unmet, opened, stretch=moment.stretch)
            elif not moment.settled:
                proof = Proof(SEVERAL, "direction", stretch=moment.stretch)
            elif final is None:
                proof = Proof(SEVERAL, "order", None, move, before, stretch=moment.stretch)
            else:
                proof = Proof(ONLY, "joined", final, move, before, stretch=moment.stretch)
            proofs[key] = proof
            final = key
        else:
            near, last = _joins(moment) if moment.entry is not None else ([None] * len(steps), None)
            taken = Counter(step[3] for step in steps)
            firm = moment.counted and moment.settled and not moment.shifting

            def single(place):
                return taken[place] == len(moment.classes[place].keys) == 1

            for index, (before, _, move, place) in enumerate(steps):
                keys, choice = moment.classes[place].keys, near[index]
                surplus = len(keys) > taken[place]      # more prints than the balances leave room for
                proven = firm and taken[place] == 1 and not surplus
                alike = len({step[2] for step in steps if step[3] == place}) == 1
                if not proven:
                    reason = ("repeat_or_real" if not moment.counted else "direction" if not moment.settled else
                              "gap_nearby" if moment.shifting else "repeat" if surplus else "alike")
                    proof = Proof(SEVERAL, reason, stretch=moment.stretch)
                    if firm and joined and alike:
                        proof = Proof(SEVERAL, reason, None, move, before, stretch=moment.stretch)
                elif moment.entry is None or not joined and (choice is None or -1 in choice):
                    lone = moment.entry is not None and choice == [-1]
                    proof = Proof(unmet if lone else SEVERAL, opened if lone else "order", stretch=moment.stretch)
                elif choice is not None and len(choice) == 1 and (
                        final is not None if choice[0] < 0 else single(steps[choice[0]][3])):
                    prior = final if choice[0] < 0 else moment.classes[steps[choice[0]][3]].keys[0]
                    proof = Proof(ONLY, "joined", prior, move, before, stretch=moment.stretch)
                else:
                    proof = Proof(SEVERAL, "order", None, move, before, stretch=moment.stretch)
                proofs.update((key, proof) for key in keys)
                if firm:      # printed twice, or twice posted with a way back missing between: the caller's to settle
                    for extra in keys[taken[place]:]:
                        proofs[extra] = Proof(SEVERAL, "repeat", None, move if alike else None, before if alike else None,
                                              keys[0], moment.stretch)
                        ledger._places.pop(extra, None)
            final = None
            if firm and last is not None and len(last) == 1 and single(steps[last[0]][3]):
                final = moment.classes[steps[last[0]][3]].keys[0]
        named = {key for key in every if proofs[key].verdict == ONLY}
        if moment.adrift or moment.spare:
            withdraw(moment, named, "order")
            final = None
        if moment.copied:
            withdraw(moment, every, "repeat_or_real")
            final = None
        if moment.crossed:
            withdraw(moment, every, "unread_row")
        if unsettled:
            withdraw(moment, {key for key in named if proofs[key].prior in unsettled}, "order")
            withdraw(moment, every & unsettled, "unsettled_copy")
            final = None if final in unsettled else final


def _explain(ledger):
    """The gaps between neighbouring stretches, their likely kind, and the series the stretches form."""
    stretches, moments, gaps = ledger.stretches, ledger._moments, []
    first = {}
    for number, moment in enumerate(moments):
        if moment.stretch is not None:
            first.setdefault(moment.stretch, number)
    clocks = set()
    for left in range(len(stretches) - 3):
        if left in clocks:
            continue
        for right in range(left + 3, min(len(stretches), left + CLOCK_STRETCHES + 2)):
            middle = stretches[left + 1:right]
            if any(value is None for item in stretches[left:right + 1] for value in (item.opening, item.closing)):
                break
            if max(item.end for item in middle) - min(item.start for item in middle) > CLOCK_REACH:
                break
            ends = _walk([(item.opening, item.closing) for item in middle], stretches[left].closing)
            if ends is not None and ends[1] == stretches[right].opening:
                clocks.update(range(left, right))
                break
    after = _continuations([(item.opening, item.closing) for item in stretches], clocks)
    resumed = {right: left for left, right in after.items()}
    for number in range(1, len(moments)):
        left, right = moments[number - 1], moments[number]
        if left.state != "joined" and right.state != "joined" or right.linked and left.state == "joined":
            continue
        if left.stretch is None or right.stretch is None:
            gaps.append(Gap(left.stretch, right.stretch, None, "tangle"))
            continue
        difference = None if left.exit is None or right.entry is None else right.entry - left.exit
        only = right.chosen[0] if len(right.chosen) == 1 and len(right.classes[0].steps) == 1 else None
        kind = ("clock" if left.stretch in clocks else
                "repeat" if right.copied else
                "turned" if only and only[2] and only[1] - only[0] and left.exit == only[1] + (only[1] - only[0]) else
                "series" if left.stretch in after or right.stretch in resumed else "missing")
        gaps.append(Gap(left.stretch, right.stretch, difference, kind))
    ledger.gaps = tuple(gaps)
    # Stretches the clocks explain are one series, as are those that carry one another on.
    series, place = [], {}
    for number in range(len(stretches)):
        before = number - 1 if number - 1 in clocks else resumed.get(number)
        if before is None:
            place[number] = len(series)
            series.append([number])
        else:
            place[number] = place[before]
            series[place[before]].append(number)
    ledger.series = tuple(map(tuple, series))


def _continuations(ends, blocked):
    """{stretch: the later one that carries its closing balance on}, where in every division into the fewest
    series that is so. Per balance, arrivals and departures alternate exactly there; a balance of zero is where
    one sub-account ends and another begins, and joins nothing."""
    events = defaultdict(list)
    for number, (opening, closing) in enumerate(ends):
        if opening:
            events[opening].append((number, "departs"))
        if closing:
            events[closing].append((number, "arrives"))
    return {left: right for found in events.values() for left, right in _alternating(found)
            if left != right and left not in blocked and right - 1 not in blocked}


def _alternating(events):
    """The pairs (arrival, departure) every largest matching holds, for (name, kind) in time order: those that
    stand alone between two moments at which as many departures as ever lack an arrival."""
    level, levels = 0, []
    for _, kind in events:
        level += 1 if kind == "departs" else -1
        levels.append(level)
    most, begin, pairs = max(0, *levels), 0, []
    for index, level in enumerate(levels, 1):
        if level == most:
            if index - begin == 2 and events[begin][1] == "arrives":
                pairs.append((events[begin][0], events[begin + 1][0]))
            begin = index
    return pairs


def _tell_apart(ledger, classes, unsettled):
    """A key known to hold several sub-accounts: join by balance alone, only where one join is possible. That is
    a lead: a row of one sub-account may just as well start where another happens to stand."""
    moments = _overlapping(classes)
    ledger._moments, ledger._starts = moments, [moment.start for moment in moments]
    ledger._ends = [moment.end for moment in moments]
    events, known = defaultdict(list), {}
    for number, moment in enumerate(moments):
        for item in moment.classes:
            for key in item.keys:
                known[key] = (number, item)
                if len(item.steps) == 1 and not item.steps[0][2]:
                    continue                                    # nothing moved: it may stand anywhere
                for balance in {step[0] for step in item.steps}:
                    events[balance].append((item.end, 1, key, "departs"))
                events[item.steps[0][1]].append((item.start, 0, key, "arrives"))
    before = {}
    for balance, found in events.items():
        if balance:
            found.sort(key=lambda event: event[:2])
            before.update((right, (left, balance)) for left, right in _alternating([event[2:] for event in found]))
    arrived = {balance: min(event[0] for event in found if event[3] == "arrives")
               for balance, found in events.items() if any(event[3] == "arrives" for event in found)}
    # A loop within one moment has to be entered somewhere, and a row of a wide time cannot follow a later and
    # precede an earlier one: at those balances the count of arrivals and departures alone settles nothing.
    unsure = set()
    for moment in moments:
        if len(moment.classes) > 1:
            steps = [step for item in moment.classes for step in item.steps]
            mixed = max(item.start for item in moment.classes) > min(item.end for item in moment.classes)
            unsure.update(balance for step in steps if mixed or step[0] in _reach(steps, step[1]) for balance in step[:2])
    for _, item in known.values():
        if len(item.steps) > 1:         # an open direction takes one of two balances, and may leave the other be
            sides = {step[0] for step in item.steps if step[0] in arrived and arrived[step[0]] <= item.end}
            unsure.update(sides if len(sides) > 1 else ())
            unsure.update({step[1] for step in item.steps} if len({step[1] for step in item.steps}) > 1 else ())
    ledger._events, ledger._known, ledger._unsure = events, known, frozenset(unsure)
    after, series, place = {}, [], {}
    for key, (number, item) in sorted(known.items(), key=lambda pair: pair[1][0]):
        possible = [step for step in item.steps if step[0] in arrived and arrived[step[0]] <= item.end]
        prior = before.get(key)
        if key in unsettled or prior and prior[0] in unsettled:
            ledger.proofs[key] = Proof(SEVERAL, "unsettled_copy" if key in unsettled else "shared")
        elif prior and len(possible) == 1 and possible[0][0] == prior[1] and len(item.keys) == 1 and (
                prior[1] not in unsure):
            given = possible[0] if len(item.steps) == 1 else (None, None, None)
            ledger.proofs[key] = Proof(SEVERAL, "one_continuation", prior[0], given[2], given[0])
            after[prior[0]] = key
        else:
            ledger.proofs[key] = Proof(SEVERAL if possible else NONE, "shared" if possible else "opens")
    joined = set(after.values())
    for key in known:
        if key not in joined:
            chain = [key]
            while chain[-1] in after:
                chain.append(after[chain[-1]])
            series.append(chain)
    ledger.stretches = tuple(
        Stretch(known[chain[0]][1].steps[0][0] if len(known[chain[0]][1].steps) == 1 else None,
                known[chain[-1]][1].steps[0][1], known[chain[0]][1].start, known[chain[-1]][1].end, tuple(chain))
        for chain in series)
    place.update((key, number) for number, chain in enumerate(series) for key in chain)
    ledger.series = tuple((number,) for number in range(len(series)))
    ledger.proofs.update((key, Proof(proof.verdict, proof.reason, proof.prior, proof.move, proof.before, None, place[key]))
                         for key, proof in ledger.proofs.items() if key in place)


def closings(rows, **options):
    """{(column, kind): rows joined to an earlier one} for the four readings of a balance column: written
    "after" or "before" the row, of a "deposit" or a "liability". Evidence for the caller, who knows the
    heading and the account's kind; rows that write both balances settle the column themselves."""
    rows, counts = list(rows), {}
    for column in ("after", "before"):
        read = rows if column == "after" else [
            Row(row.key, row.start, row.end, row.moves, None, row.balance) for row in rows]
        for kind in ("deposit", "liability"):
            proofs = rebuild(read, liability=kind == "liability", **options).proofs.values()
            counts[column, kind] = sum(proof.move is not None and proof.same_as is None for proof in proofs)
    return counts
