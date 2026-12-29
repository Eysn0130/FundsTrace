"""Whether the rows further down a table still stand under its heading (2026-12-29).

A sheet may print a second table below the first, under a heading no rule reads or under none. Read by the first
heading, its balance may count as the amount and the other party as the own account. So a line that may be a heading
ends the reading by the old one, and the rows below it wait unless they prove that the old columns still hold: the
balance runs on from the rows above, or follows the amounts on its own, on an account the rows above write as well or on
one new account that stays while the other party changes.
Without such a line only what contradicts the old columns ends the reading: the amounts follow the balance instead of
the other way round, the own account changes from row to row on one running balance or beside one constant other party,
two columns that wrote numbers and words above write words and numbers, or, after a blank line, no balance follows its amount any more where every balance did.

What this cannot tell, since nothing written shows it: a part without any heading line whose columns are exchanged where
neither a balance nor a constant account speaks, or whose exchanged columns are only names and texts.

This module is pure: ``table_import._second_parts`` reads the lines.
"""
from typing import NamedTuple

# A line that numbers the columns, or words that leave some of them out, say less than a text over every column.
HEADING, WEAK, GAP = "heading", "weak", "gap"
_NEAR = 60  # So many rows above are compared.
_SURE = 3  # Steps in a row that prove an exchange where no line parts the rows; two do where one does.


class Row(NamedTuple):
    """One row that writes a time and an amount."""
    index: int
    own: str            # the own account as compared, "" where the row writes none
    other: str          # the other party's whole account number, "" where it writes none
    amount: object      # Decimal without its sign
    balance: object     # Decimal or None
    kinds: tuple = ()   # what each column that names a party or a balance writes: "number", "figure", "text" or ""
    signed: object = None  # the amount with its sign where money in and money out are two columns


class Zero(NamedTuple):
    """One row that writes a time and an amount of nothing. ``other_figure``: a party column of it writes a sum."""
    index: int
    own: str
    balance: object
    other_figure: bool


def _follows(before, row):
    """Whether the balance moves by the amount between two rows, in either order; None where they cannot tell."""
    if before.balance is None or row.balance is None:
        return None
    moved = abs(row.balance - before.balance)
    if not moved:  # A bank may print one balance beside many rows.
        return None
    return moved in (row.amount, before.amount)


def _sense(rows, last=()):
    """[1 where the balance moves as money in and money out are written, -1 where it moves the other way (a debt)]."""
    last, found = dict(last), []
    for row in rows:
        before = last.get(row.own)
        if before and before.signed is not None and row.signed is not None and _follows(before, row):
            moved = row.balance - before.balance
            ways = {1 if moved in (row.signed, -before.signed) else 0, -1 if moved in (-row.signed, before.signed) else 0} - {0}
            found.append(ways.pop() if len(ways) == 1 else 0)
        else:
            found.append(0)
        last[row.own] = row
    return found


def _turned(senses):
    """1 or -1 where nearly all that say something say the same, else 0."""
    said = [way for way in senses if way]
    return next((way for way in (1, -1) if said and said.count(way) * 5 >= len(said) * 4), 0)


def _exchanged(before, row):
    """Whether the amounts move by the balance: the two columns stand the other way round."""
    if before.balance is None or row.balance is None:
        return False
    moved = abs(row.amount - before.amount)
    return bool(moved) and moved in (abs(row.balance), abs(before.balance)) and not _follows(before, row)


def _steps(rows, last=()):
    """[whether the balance follows] over the rows, each beside the row before it of its own account."""
    last, found = dict(last), []
    for row in rows:
        if row.own in last and (step := _follows(last[row.own], row)) is not None:
            found.append(step)
        last[row.own] = row
    return found


def _nearly_all(steps):
    return len(steps) >= 2 and sum(steps) * 5 >= len(steps) * 4


class _Held:
    """What the rows that hold say to the rows below them."""

    def __init__(self):
        self.last, self.others, self.near = {}, set(), []

    def add(self, rows):
        for row in rows:
            self.last[row.own] = row
            self.others.add(row.other)
        self.near = [*self.near, *rows][-_NEAR:]


def _same_kinds(above, below):
    """No party column that wrote nothing but numbers above writes nothing but words below, nor the reverse."""
    for column in zip(*(row.kinds for row in (*above, *below))):
        one, other = ({kind for kind in part if kind} for part in (column[:len(above)], column[len(above):]))
        if len(one) == len(other) == 1 and one != other:
            return False
    return True


def _swapped(above, row):
    """Whether two columns that each wrote one kind above, one numbers and the other words, write each other's here;
    or words stand where the balance stood, and none where the words did."""
    if len(above) < 2 or not row.kinds:
        return False
    kinds = [{kind for kind in column if kind} for column in zip(*(other.kinds for other in above))]
    changed = {(next(iter(one)), here) for one, here in zip(kinds, row.kinds) if len(one) == 1 and here and here not in one}
    blank = any(one == {"text"} and not here for one, here in zip(kinds, row.kinds))
    return any((here, one) in changed for one, here in changed) or blank and ("figure", "text") in changed


def _holds(held, below, named, weak):
    """Whether the rows below a possible heading prove the columns of the rows above. ``named``: the lines between
    state the account of the rows below. ``weak``: the line only numbers the columns, so where no row below writes a
    balance the same own account beside a changing party is enough."""
    if not _same_kinds(held.near, below):
        return False
    # Money in and money out change places: the balances move against them, unless they did so above as well.
    if _turned(_sense(below, held.last)) == -(_turned(_sense(held.near)) or 1):
        return False
    owned, owns = any(held.last), {row.own for row in below}
    if owned and not owns <= held.last.keys():
        # Another account is one all the same where a balance runs on it alone while the other party changes.
        return len(owns) == 1 and "" not in owns and len({row.other for row in below} - {""}) >= 2 and _nearly_all(_steps(below))
    if weak and len(owns) == 1 and all(row.balance is None for row in below):
        return len({row.other for row in below} - {""}) >= 2
    inside, before = _steps(below), held.last.get(below[0].own)
    if before and _follows(before, below[0]) and sum(inside) * 2 >= len(inside):
        return True
    # The other party's own book, printed the other way round, names this account as well: on every row.
    others = {row.other for row in below}
    return (owned or named) and (len(others) != 1 or "" in others) and _nearly_all(inside)


def _exchange(held, rows, gaps):
    """The place in ``rows`` from which the balances contradict the columns, or None."""
    every, first = [*held.near, *rows], len(held.near)
    last, follows, turned = {}, [], [False]
    senses = _sense(every)
    for place, row in enumerate(every):
        follows.append(_follows(last[row.own], row) if row.own in last else None)
        last[row.own] = row
        if place:
            turned.append(_exchanged(every[place - 1], row))
    for at in range(max(first, 1), len(every)):
        gap = every[at].index in gaps
        parted = gap or every[at].own != every[at - 1].own
        sense = _turned(senses[max(at - _NEAR, 0):at])
        against = sense and senses[at + 1:at + 1 + _SURE] == [-sense] * _SURE
        if not (parted or against or turned[at + 1:at + 1 + _SURE] == [True] * _SURE):
            continue
        # That the first rows of a table contradict its heading is not told here: the heading fixes the columns.
        above = [step for step in follows[max(at - _NEAR, 0):at] if step is not None]
        if not (any(above) or parted and at == 1):
            continue
        if (steps := turned[at + 1:at + 3]) and all(steps):
            return at - first
        if sense and all(way == -sense for way in senses[at + 1:at + 1 + _SURE - parted]) and len(senses) > at + _SURE - parted:
            return at - first + (senses[at] == sense)  # The last row that holds stands above the first that doesn't.
        if gap and _nearly_all(above):
            end = next((place for place in range(at + 1, len(every)) if every[place].index in gaps), len(every))
            inside = _steps(every[at:end])
            if len(inside) >= 2 and not any(inside):
                return at - first
    return None


def _owners(held, rows):
    """The place from which the own accounts are another one on every row, below rows of one account, or None."""
    owns = {*held.last, rows[0].own}
    if len(owns) != 1 or not (own := next(iter(owns))):
        return None
    at = next((place for place in range(len(rows), 0, -1) if rows[place - 1].own == own), 0)
    above, below = [*held.near, *rows[:at]], rows[at:]
    if (len(above) < 2 or len(below) < 2 or any(row.own != own for row in rows[:at]) or not all(row.own for row in below)
            or len({row.own for row in below}) < 2):
        return None
    pairs = list(zip(below, below[1:]))
    if sum(one.own != other.own for one, other in pairs) * 2 < len(pairs):
        return None
    running = [step for one, other in pairs if (step := _follows(one, other) or _exchanged(one, other)) is not None]
    others = {row.other for row in below}
    constant = len(others) == 1 and "" not in others and others.isdisjoint(held.others | {row.other for row in rows[:at]})
    return at if _nearly_all(running) or constant else None


def apart(entries):
    """``{index: the line that may be the heading, or None}`` of the rows that wait.

    ``entries``: the lines of one heading in order, each a `Row`, a `Zero`, ``(HEADING or WEAK, index,
    named)`` or ``(GAP, index)``."""
    waits, held, part, zeros, gaps, heading, named, parted, weak = {}, _Held(), [], [], set(), None, False, False, True

    def settle():
        if heading is not None and (not _holds(held, part, named, weak) if part else held.last and any(
                row.other_figure or row.balance is not None and (row.own not in held.last or held.last[row.own].balance != row.balance) for row in zeros)):
            # An amount of nothing may be another column's as well.
            waits.update((row.index, heading) for row in (*part, *zeros))
            return
        if not part:
            return
        rows, near = [], list(held.near)
        for row in part:
            if _swapped(near, row):
                waits[row.index] = None
                continue
            rows.append(row)
            near = [*near, row][-_NEAR:]
        if not rows:
            return
        places = [place for place in (_exchange(held, rows, gaps), _owners(held, rows)) if place is not None]
        good = rows[:min(places, default=len(rows))]
        waits.update((row.index, None) for row in rows[len(good):])
        held.add(good)

    for entry in entries:
        if isinstance(entry, Zero):
            zeros.append(entry)
            continue
        if isinstance(entry, Row):
            if parted:
                gaps.add(entry.index)
                parted = False
            part.append(entry)
            continue
        parted = True
        if entry[0] != GAP:
            if part or zeros and heading is not None:
                settle()
                part, zeros, heading, named, weak = [], [], entry[1], False, True
            elif heading is None and held.last:
                heading, zeros = entry[1], []
            named, weak = named or entry[2], weak and entry[0] == WEAK
    settle()
    return waits
