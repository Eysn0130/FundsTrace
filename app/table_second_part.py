"""Whether the rows further down a table still stand under its heading (2026-12-29).

A sheet may print a second table below the first, under a heading no rule reads or under none. Read by the first
heading, its balance may count as the amount and the other party as the own account. So below a line with a text in most
columns that is no page foot, sum or repeated heading, every row waits up to the next heading the rules read: no balance
proves what an unknown heading says (a unit, the other party's own book). A line that only numbers the columns ends the
reading too, but there the rows may prove that the old columns hold: the balance runs on from the rows above, or follows
the amounts on its own, on an account the rows above write as well or on one new account, while the other party changes.
Without such a line only what contradicts the old columns ends the reading: the amounts follow the balance instead of
the other way round, money in and out move it the wrong way, the own account changes from row to row on one running balance that starts anew there, or while the one above stands as the other party,
two columns that wrote numbers and words above write words and numbers, no balance follows its amount any more where
every one did and another figure of the row moves it, or, after a blank line, the balance starts anew and all rows name one other party.

What this cannot tell, since nothing written shows it: a part without any heading line whose columns are exchanged where
neither a balance nor a constant account speaks, or whose exchanged columns are only names and texts; nor the other
party's own book right below, its accounts exchanged, which reads like the same book after missing rows; nor a few rows
exchanged, amount and balance or money in and out, on several accounts first seen there: up to four, or up to eight on
fifteen accounts, since hardly any account has a second row.

This module is pure: ``table_import._second_parts`` reads the lines.
"""
from typing import NamedTuple

# A line that only numbers the columns says less than a text over them.
HEADING, WEAK, GAP = "heading", "weak", "gap"
_NEAR = 60  # So many rows above are compared.
_LOST = 5  # So many balances in a row that no longer follow, and none after them, end the reading without any line.
_ENOUGH = 20  # So many balance steps below a doubtful stretch may show that the table goes on.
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
    figures: tuple = ()    # what other cells of the row write as a plain sum, without its sign
    clock: bool = False    # whether the row's time says an hour and a minute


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


def _of_a_debt(rows, senses):
    """``senses`` without the steps of an account that has moved the other way from its first rows here on, while the
    others between its first row and its last mostly don't: a loan or a card among deposits keeps its own way and says
    nothing of the columns. Where the others turn as well, the columns are exchanged."""
    places, ones, others = {}, [0], [0]
    for at, (row, sense) in enumerate(zip(rows, senses)):
        places.setdefault(row.own, []).append(at)
        ones.append(ones[-1] + (sense == 1))
        others.append(others[-1] + (sense == -1))
    found = list(senses)
    for own in places.values():
        said = [(at, senses[at]) for at in own if senses[at]]
        run = next((place for place, (_at, sense) in enumerate(said) if sense != said[0][1]), len(said))
        if run <= _SURE:
            continue
        way = said[0][1]
        first, last = own[0], said[run - 1][0] + 1
        same, against = ((counts[last] - counts[first]) - sum(sense == one for _at, sense in said[:run])
                         for counts, one in ((ones, 1), (others, -1))[::way])
        # One stretch of others that turn, amid a book that keeps its way, is the exchanged one: a debt stands among them throughout.
        other = others if way == 1 else ones
        among = sum(other[at] > other[before + 1] for (before, _), (at, _) in zip(said[:run], said[1:run]))
        if against >= max(2 * same, _SURE) and among >= _SURE:
            for at, _sense in said[:run]:
                found[at] = 0
    return found


def _turned(senses):
    """1 or -1 where nearly all that say something say the same, else 0."""
    said = [way for way in senses if way]
    return next((way for way in (1, -1) if said and said.count(way) * 5 >= len(said) * 4), 0)


def _exchanged(before, row):
    """Whether the amounts move by the balance: the two columns stand the other way round. None where the balance moves
    by the amounts as well."""
    if before.balance is None or row.balance is None:
        return False
    moved = abs(row.amount - before.amount)
    if not moved or moved not in (abs(row.balance), abs(before.balance)):
        return False
    return None if _follows(before, row) else True


def _exchanged_beside(rows):
    """[``_exchanged``] of rows one below the other, whatever their accounts. Beside an amount of nought any amount that
    equals its own balance looks so, which an account emptied each time writes on every row: it proves nothing."""
    return [step for one, other in zip(rows, rows[1:]) if (step := bool(one.amount and other.amount) and _exchanged(one, other)) is not None]


def _turns(rows):
    """[``_exchanged``] of each row beside the one before it of its own account, None where there is none.

    Amounts of two accounts differ by any figure, so by a balance too now and then: only one account's own rows prove an
    exchange (2026-12-29)."""
    last, found = {}, []
    for row in rows:
        found.append(_exchanged(last[row.own], row) if row.own in last else None)
        last[row.own] = row
    return found


def _steps(rows, last=()):
    """[whether the balance follows] over the rows, each beside the row before it of its own account."""
    last, found = dict(last), []
    for row in rows:
        if row.own in last and (step := _follows(last[row.own], row)) is not None:
            found.append(step)
        last[row.own] = row
    return found


def contradicted(rows):
    """Whether the balances of the rows of one part say that the heading above can't be read over them: they don't move by
    the amounts, or they do from row to row while each row names another own account, as where the two accounts are exchanged."""
    if steps := _steps(rows):
        return sum(steps) * 5 < len(steps) * 4
    return any(_follows(one, other) and one.own != other.own for one, other in zip(rows, rows[1:]))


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


def _holds(held, below, named):
    """Whether the rows below a possible heading prove the columns of the rows above. ``named``: the lines between
    state the account of the rows below. Where no row below writes a balance, the same own account beside a changing
    party is enough."""
    if not any(row.amount for row in below) and all(row.balance is None or row.own in held.last and row.balance == held.last[row.own].balance for row in below):
        return True  # Nothing moved, and the balance says so too.
    if not _same_kinds(held.near, below):
        return False
    # Money in and money out change places: the balances move against them, unless they did so above as well.
    if _turned(_sense(below, held.last)) == -(_turned(_sense(held.near)) or 1):
        return False
    owned, owns = any(held.last), {row.own for row in below}
    if owned and not owns <= held.last.keys():
        # Another account is one all the same where a balance runs on it alone while the other party changes.
        return len(owns) == 1 and "" not in owns and len({row.other for row in below} - {""}) >= 2 and _nearly_all(_steps(below))
    if len(owns) == 1 and all(row.balance is None for row in below):
        return len({row.other for row in below} - {""}) >= 2
    inside, before = _steps(below), held.last.get(below[0].own)
    if before and _follows(before, below[0]) and sum(inside) * 2 >= len(inside):
        return True
    # The other party's own book, printed the other way round, names this account as well: on every row.
    others = {row.other for row in below}
    return (owned or named) and (len(others) != 1 or "" in others) and _nearly_all(inside)


def _anew(above, below):
    """Whether the rows below start another balance on an account of the rows above and all name one other party, where
    those above named several: it may be that party's own book, its two accounts exchanged."""
    own, party = below[0].own, below[0].other
    if not own or not party or len(below) < 2 or any(row.own != own or row.other != party for row in below):
        return False
    before = next((row for row in reversed(above) if row.own == own), None)
    return (before is not None and _follows(before, below[0]) is False
            and len({row.other for row in above if row.own == own} - {""}) >= 2 and _nearly_all(_steps(below)))


def _goes_on(every, at, follows, senses, raw, turned, sense):
    """The place behind ``at`` from which the rows fit the heading again as well as those above it did, or None.

    A long table of many accounts holds payments printed out of order, and among so many sums a few that look like an
    exchange by chance. What tells is the whole rest beside the whole part above, not a perfect fit: a real second table
    follows nowhere. Accounts first seen below say nothing by themselves (2026-12-29)."""
    above = [step for step in follows[:at] if step is not None]
    rest = [step for step in follows[at:] if step is not None]
    if not any(above) or sense and raw[at:].count(sense) <= raw[at:].count(-sense):
        return None  # Accounts of debts among others move the other way; where most do, the two columns are exchanged.

    def as_well(good, told, least):
        return told >= least and good * len(above) * 5 >= sum(above) * told * 4

    good, told = sum(rest), len(rest)
    for place in range(at, len(every)):
        if place > at and follows[place] is not False and as_well(good, told, _ENOUGH):
            near = [step for step in follows[place:place + _ENOUGH] if step is not None][:_LOST + 1]
            if (as_well(sum(near), len(near), _LOST) and turned[place + 1:place + 3] != [True] * 2
                    and not (sense and -sense in [way for way in senses[place:place + _ENOUGH] if way][:_SURE + 1])
                    and _same_kinds(every[max(at - _NEAR, 0):at], every[place:place + _NEAR])):
                return place
        if follows[place] is not None:
            good, told = good - follows[place], told - 1
    return None


def _exchange(held, rows, gaps):
    """[(from, to)] of the places in ``rows`` where the balances contradict the columns: to the end, or as far as the
    rows below don't fit the heading as those above do (``_goes_on``)."""
    every, first = [*held.near, *rows], len(held.near)
    last, follows, turned = {}, [], _turns(every)
    opens = {row.own: place for place, row in reversed([*enumerate(every)])}
    senses = _of_a_debt(every, raw := _sense(every))
    for row in every:
        follows.append(_follows(last[row.own], row) if row.own in last else None)
        last[row.own] = row
    latest, two_sided = max((place for place, step in enumerate(follows) if step), default=0), any(senses)

    def told(at):
        """What the next rows say of an exchange; nothing where nearly all their balances follow as they stand."""
        if _nearly_all([step for step in follows[at + 1:at + 7] if step is not None]):
            return []
        return [step for step in turned[at + 1:at + 7] if step is not None]

    def elsewhere(at):
        """Whether figures of other cells move the balance from here on."""
        steps = [(before, row) for before, row in zip(every[at:at + _LOST], every[at + 1:at + 1 + _LOST])
                 if None not in (before.balance, row.balance)]
        return sum(abs(row.balance - before.balance) in (*row.figures, *before.figures) for before, row in steps) >= _LOST - 1

    def fits_better(at, end):
        """Whether the columns as they stand explain these balances as well as those above, or better than exchanged."""
        above, inside = ([step for step in part if step is not None] for part in (follows[:at], follows[at:end]))
        return sum(inside) and (sum(inside) * len(above) >= sum(above) * len(inside)
                                or sum(inside) >= sum(step is True for step in turned[at:end]))

    def breaks(at):
        """(the place from which the rows no longer hold, whether only an exchange shows it), where ``at`` begins such
        a stretch, else None."""
        gap = every[at].index in gaps
        parted = gap or every[at].own != every[at - 1].own
        sense = two_sided and _turned(senses[max(at - _NEAR, 0):at])
        if sense and sum(map(bool, senses[max(at - _NEAR, 0):at])) == 1:
            # One movement speaks for its own account alone, not for the rows of others.
            told_by = next(every[place].own for place in range(at - 1, -1, -1) if senses[place])
            sense = sense if any(row.own == told_by for row in every[at:at + 2 + _SURE]) else 0
        if follows[at + 1:at + 1 + _LOST] == [False] * _LOST and at >= latest and elsewhere(at) and _nearly_all(
                [step for step in follows[max(at - _NEAR, 0):at] if step is not None]):
            return at + bool(follows[at]), False
        # Rows that are the first of their account say nothing between them.
        against = sense and senses[at + 1:at + 2] != [sense] and [
            way for way in senses[at + 1:at + 1 + 2 * _LOST] if way][:_SURE] == [-sense] * _SURE
        if follows[at] is False and told(at)[:2] == [True] * 2 and _nearly_all(
                [step for step in follows[max(at - _NEAR, 0):at] if step is not None]):
            return at, not against  # The balance breaks off here, and the next rows show the two columns exchanged.
        if not (parted or against or (turned[at + 1:at + 2] == [True] or turned[at + 1:at + 2] == [None] and not follows[at]) and told(at)[:_SURE] == [True] * _SURE):
            return None
        # That the first rows of a table contradict its heading is not told here: the heading fixes the columns.
        above = [step for step in follows[max(at - _NEAR, 0):at] if step is not None]
        if not (any(above) or parted and at == 1):
            return None
        if (steps := told(at)[:2]) and all(steps):
            return at, not against
        if sense and (against or all(way == -sense for way in senses[at + 1:at + 1 + _SURE - parted]) and len(senses) > at + _SURE - parted):
            return at + (senses[at] == sense), False  # The last row that holds stands above the first that doesn't.
        if gap and _nearly_all(above):
            end = next((place for place in range(at + 1, len(every)) if every[place].index in gaps), len(every))
            inside = _steps(every[at:end])
            if len(inside) >= 2 and not any(inside):
                return at, False
        return None

    found, at = [], max(first, 1)
    while at < len(every):
        if (broken := breaks(at)) is None:
            if (every[at].index in gaps or every[at].own != every[at - 1].own) and (at == 1 or any(follows[max(at - _NEAR, 0):at])) and (
                    at + 1 < len(every) and (every[at].own, every[at].other) == (every[at + 1].own, every[at + 1].other)) and _anew(every[:at], every[at:]):
                return [*found, (at - first, len(rows))]
            at += 1
            continue
        sense = two_sided and _turned(senses[max(at - _NEAR, 0):at])
        end = _goes_on(every, at, follows, senses, raw, turned, sense)
        start, exchanged = broken
        if exchanged and fits_better(at, end):
            at += 1
            continue
        if end is None or end - start > _LOST:
            # Another table begins right below the last row that fits, not where two of its steps show it.
            floor = max(first, at - _NEAR, found[-1][1] + first if found else 0)
            while start > floor and not (follows[start - 1] and not (sense and raw[start - 1] == -sense)):
                start -= 1
        if sense and not exchanged:
            # Above the first step that shows it, the rows of the accounts that turn next belong to the stretch.
            floor = max(first, at - _NEAR, found[-1][1] + first if found else 0, *(above + 1 for above in range(max(at - _NEAR, 0), start) if raw[above] == sense))
            turning = {row.own for row, way in zip(every[start:start + _NEAR], raw[start:start + _NEAR]) if way == -sense}
            start = next((place for place in range(floor, start) if every[place].own in turning and not raw[place]), start)
        # The first row of an account seen nowhere above says nothing: beside such a stretch it waits with it.
        while start > max(first, found[-1][1] + first if found else 0) and opens[every[start - 1].own] == start - 1 and start - 1 >= _SURE:
            start -= 1
        while end is not None and end < len(every) and opens[every[end].own] == end:
            end += 1
        found.append((start - first, len(rows) if end is None else end - first))
        if end is None:
            break
        at = end
    return found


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
    if _nearly_all(_steps(below)):
        return None  # Each account's own balance runs on under the present columns.
    turned = _exchanged_beside(below)
    running = [step for one, other in pairs if (step := _follows(one, other) or bool(_exchanged(one, other))) is not None]
    # Many payers into one account is what a collecting account's own list looks like, its balance running on. Another
    # table is shown where the account of the rows above stands as the other party now, or the balance as the amount.
    # So does a balance that starts anew where the accounts change, one party beside all of them and several above.
    named = sum(row.other == own for row in below) * 5 >= len(below) * 4
    anew = _follows(above[-1], below[0]) is False and len({row.other for row in below}) == 1 < len({row.other for row in above} - {""})
    return at if _nearly_all(running) and (named or anew or _nearly_all(turned)) else None


def _day_lists(held, rows):
    """The place from which a list of days and figures stands below the payments (accounts, cards, loans, balances by the
    day), or None: nearly every row above wrote a clock and the other party's number, and from there on no row writes
    either, nor does a balance run on."""
    at = next((place for place in range(len(rows), 0, -1) if rows[place - 1].clock or rows[place - 1].other), 0)
    above, below = [*held.near, *rows[:at]], rows[at:]
    if len(above) < 2 or len(below) < 2 or sum(row.clock and bool(row.other) for row in above) * 5 < len(above) * 4:
        return None
    return None if any(_steps(below, {row.own: row for row in above})) else at


def apart(entries):
    """``{index: the line that may be the heading, or None}`` of the rows that wait.

    ``entries``: the lines of one heading in order, each a `Row`, a `Zero`, ``(HEADING or WEAK, index,
    named)`` or ``(GAP, index)``."""
    waits, held, part, gaps, heading, named, parted, weak = {}, _Held(), [], set(), None, False, False, True
    broken, below = False, None  # A line of another kind stood under the heading; the words right below it.

    def settle():
        if not part:
            return
        # Under a heading in words nothing proves the old columns, nor below any further line.
        if heading is not None and (not weak or not _holds(held, part, named)):
            waits.update((row.index, heading) for row in part)
            return
        if below is not None and not held.last:
            # One account's own rows say so, or every row beside the one above it where the own column names the payers.
            if any(map(_nearly_all, ([step for step in _turns(part) if step is not None], _exchanged_beside(part)))):
                waits.update((row.index, below) for row in part)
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
        apart_ = {place for one, other in _exchange(held, rows, gaps) for place in range(one, other)}
        if (other := _owners(held, rows)) is not None:
            apart_.update(range(other, len(rows)))
        if (lists := _day_lists(held, rows)) is not None:
            apart_.update(range(lists, len(rows)))
        waits.update((rows[place].index, None) for place in apart_)
        held.add([row for place, row in enumerate(rows) if place not in apart_])

    for entry in entries:
        if isinstance(entry, Row):
            if parted:
                gaps.add(entry.index)
                parted = False
            part.append(entry)
            continue
        parted = True
        if entry[0] == GAP:
            broken = True
            continue
        words = entry[0] == HEADING
        if part:
            settle()
            part, named = [], False
            if weak or words:
                heading = entry[1]
        elif heading is None and held.last or weak and words:
            # Words right below the heading may be its second line; behind another line they head a table of their own.
            heading = entry[1] if held.last or broken else None
            below = entry[1] if heading is None and words else below
        weak, named = weak and not (words and heading is not None), named or entry[2]
    settle()
    return waits
