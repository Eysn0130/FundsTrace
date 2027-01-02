"""Money that came back in a row writing the direction of the payment again (2026-12-24).

A failed transfer is often booked twice: 出 20.00, then 出 20.00 once more (or 出 -20.00) with the balance back where
it was. Read as written the second row is another payment. This module finds such rows and says how their money moved;
it names no reversal. A row that says 冲正 is no concern of it: ``table_amount_sign`` pairs it with what it takes back,
or counts it as the balances say. Every other row, one that says 退款 included, is a posting and counts.

A flag gives way to the balances only where all of this holds:

* the ledger is one of money held, and whole: ``LEAST`` rows or more join as their flags say, ``EITHER`` or more of
  them money in and as many money out, and no more than ``BROKEN`` of its rows join nothing;
* the row joins the rows on both sides of it the other way round, and none beside it as written;
* the amount was paid before, a day at most (or many rows of its flag do the same, see below): a row of the same
  direction, amount and party, that the second row's minus or own balance before it, one long number no other row of
  that day bears, or 120 seconds at most tie to it. The seconds alone tie nothing in a ledger that ever passes twice
  the amount on in two equal halves;
* the file prints nothing else that explains the balance: a row between the two that failed or was not read, or one of
  the account in another table.

One amount paid and returned several times over joins in more than one order: such a row turns where the ``AROUND``
moments on both sides of it close without a gap only with it turned. In one second with its own payment, the rows of
that second must also close in one order and one set of directions only; of one date without a clock, the row must move
against its flag in every order that closes. Where only the seconds tie the two and the ledger passes receipts on in
halves, but never received twice the amount between two such payments, the row counts as the balances say and is asked
about as well (``likely``); so does one with a line between the two in which the bank says that a query failed.

A row without this proof whose own balance and those before and after it stand their exact amounts apart only with it
turned counts as the balances say as well (``stepped``, ruling of 2027-01-02). Every row that gives way is asked about,
but for the groups below and a row whose own minus says the same. Any other row the balances contradict counts as marked
and is asked about; where a ledger has more than ``ALONE`` of them, one question speaks for all (``contradicted``).

A book may print one kind of posting with the wrong flag throughout, as fee refunds booked 出. No payment stands before
most of them. There the number of them is the proof (``_Book.several``): a row whose own balance and the one before it
stand its exact amount apart the other way is turned where ``SEVERAL_AMOUNTS`` different amounts of its flag do so, the
ledger keeps at most one gap for every ``PER_GAP`` of them, and ``PER_TURNED`` rows as written stand for each of them.
Rows left out by a habit are told apart by what the ledger prints: equal halves close together, or a payment of half
the receipt before it. No wording is read, not even to group the rows, but to leave them: a loan, whose balance a
drawdown raises, 进, and the interest too, 出, reads the same. One that neither its title nor its rows name as a debt
cannot be told from a deposit.

Rows that stand together and all deny their word move as the balances say where, beside a chain that closes about them only
so, a second sign speaks (``_Book.beyond``): their payments right before them, both words exchanged, or several returns.
They ask too.

出 -20.00 in a ledger that writes its payments 出 20.00 says nothing the balances would have to deny. Where they join on
both sides of it, no row like it moved as its flag says and ``TORN`` of the ledger at most joins nothing, it is read by
them: no payment need stand before it, and a payment tried again right after it is no reason to wait.

The balances cannot tell money that came back from twice the amount received just before the row and left out of the
export: a ledger that misses that one row and no other is still read wrong. That is why such a row asks, and why the
wording of a refund proves nothing: a shop pays refunds out.
A table with a column for income and one for expense is never turned: its headings say how the money moved.

Pure functions over the facts of ``table_amount_sign.decide``; nothing here reads a file or a database.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import groupby
from operator import ge

from . import ledger_sequences as sequences
from . import table_amount_sign as signs

WITHIN = timedelta(seconds=120)
DAY = timedelta(days=1)
# Payments of one amount looked at before a row, nearest first.
REACH = 64
# Moments on each side of a row that are read again with it moving one way and the other.
AROUND = 25
# Rows read again around one row at most: with dates alone a moment is a whole day.
WINDOW = 200
# Steps taken to find the orders and directions in which the rows of one moment close.
STEPS = 5000
# Rows of a ledger the balances contradict, each asked about by itself. More of them speak of the ledger, not of rows.
ALONE = signs.ALONE_AGAINST
# Readings of a ledger: the rows that do not prove the other way are read as written again in the next.
ROUNDS = 6
# Rows a ledger must join as written, how many of them each way, and the share of its rows, the first aside, that may
# join nothing.
LEAST, EITHER, BROKEN = 20, 5, Decimal("0.01")
FAILED_BETWEEN = "；两行之间夹着一行查询失败的答复，也可能是同一账户另一张卡的收款没有查到"
# Rows of one flag that the balances turn without a payment before them (``_Book.several``): how many different amounts
# at least, how many of them for each gap the ledger keeps, and how many rows that moved as written for each of them.
SEVERAL_AMOUNTS, PER_GAP, PER_TURNED = 8, 5, 2
# How soon two equal halves of a movement follow it in a ledger that passes money on (``_halved``).
HALVES = timedelta(hours=1)
# The same share where the only rows in question bear a minus that the ledger's own payments go without.
TORN = Decimal("0.2")
# Further rows the balances turn (``_Book.beyond``): the moments before them that must close where the book ends sooner
# than ``AROUND`` moments after them; how soon a payment comes back; the rows in a row that deny one word, or both, and
# how many different amounts they have.
TO_THE_END, SOON = 100, timedelta(minutes=10)
IN_A_ROW, EXCHANGED = (3, 2), (4, 3)
# Prints of one row that are compared: a row a table repeats more often is left as it is.
PRINTS = 64


def table_ledger(fact):
    """One own ledger of one table, a header printed again included."""
    return fact["path"], fact.get("table") or fact["header"], *signs._ledger(fact)[2:]


def copies(facts):
    """{(path, row): the first row printed alike} of the rows of a table that prints a run of them again.

    One posting printed twice reads the same in every cell of the original ("cells") and stands in a run of rows
    printed again in the same order, over more than one moment. Two rows alike within one moment are no copies by that:
    a payment that failed, came back and was tried again on one date reads so too. Their balances tell (_printed_apart)."""
    tables = defaultdict(list)
    for fact in facts:
        if fact.get("cells"):
            tables[fact["path"]].append(fact)
    found = {}
    for path, rows in tables.items():
        rows.sort(key=lambda fact: fact["row"])
        printed, runs, live = defaultdict(list), [], {}
        for index, fact in enumerate(rows):
            going = {}
            for first in printed[fact["cells"]] if len(printed[fact["cells"]]) < PRINTS else ():
                run = live.get(index - first)
                if run is None:
                    runs.append(run := [index - first, index, index, False])
                run[2], run[3] = index, run[3] or run[1] < index and fact["time"] != rows[index - 1]["time"]
                going[index - first] = run
            live = going
            printed[fact["cells"]].append(index)
        firsts = {}
        for back, start, end, moments in runs:
            if moments:
                for index in range(start, end + 1):
                    firsts[index] = min(firsts.get(index, index), index - back)
        for index in sorted(firsts):
            first = rows[firsts[index]]["row"]
            found[path, rows[index]["row"]] = found.get((path, first), first)
    return _printed_apart(tables, found)


def _printed_apart(tables, found):
    """``found`` and the rows a ledger prints again without a run of them, however far apart: each cell the same, its
    balance too.

    The page of one ledger is read moment by moment. A row that stands in two places with another moment between is
    printed twice. Within one moment a payment, its return and the payment again read so too: there it is a copy only
    where the balances from the moment before to the one after close without it and not with it, or cannot close with
    it at all; where they close either way, in a ledger a third of which is printed again."""
    for path, facts in tables.items():
        if not any(fact.get("balance") is not None for fact in facts):
            continue
        ledgers = defaultdict(list)
        for fact in facts:
            if fact.get("time"):
                ledgers[table_ledger(fact)].append(fact)
        for ledger in ledgers.values():
            alike = Counter(fact["cells"] for fact in ledger if fact.get("balance") is not None)
            if len(alike) == alike.total():
                continue
            days = {fact["time"][:10] for fact in ledger if fact.get("midnight")}
            groups = [list(rows) for _, rows in groupby(
                ledger, key=lambda fact: fact["time"][:10] if fact["time"][:10] in days else fact["time"])]
            firsts, waiting = {}, []
            for at, rows in enumerate(groups):
                once, again, seen = [], [], set()
                for fact in rows:
                    (again if alike[fact["cells"]] > 1 and fact["cells"] in seen else once).append(fact)
                    seen.add(fact["cells"])
                if again:
                    closed = _closes_once(rows, once, groups[at - 1] if at else [], groups[at + 1] if at + 1 < len(groups) else [])
                    if closed is None:
                        waiting.append((rows, again))
                    if not closed:
                        once, again = rows, []
                _name(path, once, again, firsts, found)
            # Where the balances close either way the ledger tells: whether it prints much of itself again.
            if waiting and sum((path, fact["row"]) in found for fact in ledger) * 3 > len(ledger):
                for rows, again in waiting:
                    apart = {fact["row"] for fact in again}
                    _name(path, [fact for fact in rows if fact["row"] not in apart], again, firsts, found)
    return found


def _name(path, once, again, firsts, found):
    """Name the first print of every row of one moment: the nth alike in it is the nth alike of the first moment that
    prints it (``firsts``)."""
    nth, apart = Counter(), {fact["row"] for fact in again}
    for fact in (*once, *again):
        if fact.get("balance") is None:
            continue
        cells = fact["cells"]
        key = cells, 0 if fact["row"] in apart else nth[cells]
        nth[cells] += 1
        first = firsts.setdefault(key, found.get((path, fact["row"]), fact["row"]))
        if first != fact["row"]:
            found[path, fact["row"]] = found.get((path, first), first)


def _closes_once(rows, once, before, after):
    """Whether the rows of a moment are printed again within it: True, False, or None where the balances close either
    way. ``once``: without the copies."""
    def closes(rows, down):
        rows = rows if down else rows[::-1]
        return all(None not in (one.get("balance"), two.get("balance"), two.get("amount"))
                   and abs(Decimal(two["balance"]) - Decimal(one["balance"])) == abs(Decimal(two["amount"]))
                   for one, two in zip(rows, rows[1:]))
    if any(closes([*before[-1:], *once, *after[:1]], down) for down in (True, False)):
        # Where the rows close as printed too, the balances here do not tell.
        return True if not any(closes([*before[-1:], *rows, *after[:1]], down) for down in (True, False)) else None
    return not any(closes(rows, down) for down in (True, False)) and any(closes(once, down) for down in (True, False))


def spread(values, folded):
    """The same answer for every copy of a row."""
    return {**values, **{key: values[key[0], first] for key, first in folded.items() if (key[0], first) in values}}


def _span(fact):
    moment = datetime.fromisoformat(fact["time"])
    return (moment, moment + DAY - timedelta(seconds=1)) if fact.get("midnight") else (moment, moment)


def _number(value):
    return None if value is None else Decimal(value)


def _own_before(fact):
    return _number(fact.get("before_balance"))


class _Book:
    """One own ledger."""

    def __init__(self, rows, majorities, numbers, loose, paired, fixed, beside=()):
        self.beside = beside    # rows of the account that this ledger leaves out, by time
        self.halves, self.between, self.strict = {}, {}, True
        self.majorities, self.numbers, self.path = majorities, numbers, rows[0]["path"]
        self.loose = [*loose, *(fact for fact in rows if not fact["time"])]
        self.rows = sorted((fact for fact in rows if fact["time"]), key=lambda fact: (fact["time"], fact["row"]))
        self.printed = min((fact["row"] for fact in rows), default=0), max((fact["row"] for fact in rows), default=0)
        self.times = sorted({fact["time"] for fact in self.rows})
        self.clocks, self.read_around = [fact["time"] for fact in self.rows], {}
        self.left = defaultdict(set)    # the balances the rows of a moment leave
        for fact in self.rows:
            if self._balanced(fact):
                self.left[fact["time"]].add(Decimal(fact["balance"]))
        self.paired, self.fixed = ({fact["row"] for fact in self.rows if (self.path, fact["row"]) in named}
                                   for named in (paired, fixed))
        self.alike, self.minus = defaultdict(list), {}
        for fact in self.rows:
            if self._usable(fact):
                self.alike[fact["flag"], Decimal(fact["amount"])].append(fact)
        self.starts = {key: [fact["time"] for fact in facts] for key, facts in self.alike.items()}

    def _usable(self, fact):
        return (fact["flag"] and not fact["column"] and signs._pairable(fact) and fact["amount"] is not None
                and Decimal(fact["amount"]) and fact["row"] not in self.paired)

    @staticmethod
    def _balanced(fact):
        return fact.get("balance") is not None and fact.get("chain_balance", True)

    def candidates(self):
        """{row: (the row, the payment it returns or None)} of the rows that start, moving against their flag, from
        a balance written beside them, and as written from none."""
        found, spent = {}, set()
        for back in self.rows:
            if back.get("reversal") or not self._usable(back) or not self._balanced(back) or back["row"] in self.fixed:
                continue
            turned = signs._turned(back["flag"])
            if not self._starts_from(back, turned) or self._starts_from(back, back["flag"]):
                continue    # What the rows beside it say; the whole ledger is asked in ``settle``.
            near = [fact for fact in self._earlier(back) if fact["row"] not in spent and fact["row"] not in found]
            paid = next((fact for fact in near if self.tied(fact, back)), None)
            if paid is not None:
                spent.add(paid["row"])
            elif not self.signed(back) or any(fact["sign"] == "-" and signs._one_party(fact, back) for fact in near):
                continue
            if not self.filled(paid or back, back) and not self._explained(paid, back):
                found[back["row"]] = back, paid
        return found

    def _earlier(self, back):
        """The payments of its flag and amount, a day before ``back`` at most or on its date, nearest first."""
        key, (start, _) = (back["flag"], Decimal(back["amount"])), _span(back)
        dated, facts = back.get("midnight"), self.alike.get(key, ())
        end = bisect_right(self.starts.get(key, ()), back["time"][:10] + "~" if dated else back["time"])
        near = []
        for fact in reversed(facts[max(end - REACH, 0):end]):
            if start - _span(fact)[0] > DAY:
                break
            if fact is not back and not fact.get("reversal") and (not (dated or fact.get("midnight")) or fact["time"][:10] == back["time"][:10]):
                near.append(fact)
        # Of one moment, the row printed next to it.
        return sorted(near, key=lambda fact: (fact["time"], -abs(fact["row"] - back["row"])), reverse=True)

    def _starts_from(self, fact, way):
        """Whether a row of the moment before, or of its own, left the balance the row starts from, moving so."""
        return self._left(fact, _change(fact, way))

    def _starts_that_day(self, fact, way):
        """For a row that writes a date alone among rows with a clock: whether any row of that date left the balance."""
        if not fact.get("midnight"):
            return False
        start, first = Decimal(fact["balance"]) - _change(fact, way), bisect_left(self.times, fact["time"])
        return any(start in self.left[time] for time in self.times[first:bisect_right(self.times, fact["time"][:10] + "~")])

    def _left(self, fact, move):
        before, moment = Decimal(fact["balance"]) - move, bisect_left(self.times, fact["time"])
        return before in self.left[fact["time"]] or moment > 0 and before in self.left[self.times[moment - 1]]

    def tied(self, paid, back):
        """Whether more than the balance says that ``back`` returns ``paid``, of the same party. Party and amount alone do
        not, however whole the ledger: a receipt between two payments, left out of the export, reads the same."""
        return signs._one_party(paid, back) and bool(
            paid["sign"] == "+" and self.signed(back) or _own_before(back) is not None or self.numbers.sole(paid, back)
            or not paid.get("midnight") and not back.get("midnight") and _span(back)[0] - _span(paid)[0] <= WITHIN
            and not (self._halved if self.strict else self._between)(back))

    def _halved(self, back):
        """Whether the ledger ever moves twice the amount the other way and passes it on in two equal halves: one such
        movement left out of the export looks like money that came back."""
        key = back["flag"], Decimal(back["amount"])
        if key not in self.halves:
            halves = [_span(fact)[0] for fact in self.alike.get(key, ())]
            self.halves[key] = any(
                bisect_right(halves, start + HALVES) - bisect_left(halves, start) >= 2
                for fact in self.alike.get((signs._turned(key[0]), 2 * key[1]), ()) for start in (_span(fact)[0],))
        return self.halves[key]

    def _between(self, back):
        """Whether twice the amount ever moves the other way between two such payments ``WITHIN`` of each other: the very
        place where that movement, left out of the export, makes the second look like the return."""
        key = back["flag"], Decimal(back["amount"])
        if key not in self.between:
            paid = [_span(fact)[0] for fact in self.alike.get(key, ())]
            self.between[key] = any(
                0 < (at := bisect_right(paid, moment)) < len(paid) and paid[at] - paid[at - 1] <= WITHIN
                or at and paid[at - 1] == moment and at > 1 and moment - paid[at - 2] <= WITHIN
                for fact in self.alike.get((signs._turned(key[0]), 2 * key[1]), ()) for moment in (_span(fact)[0],))
        return self.between[key]

    def likely(self, found):
        """{(path, row): (the way it moved, what the balances beside it say)} of further rows, beside those of ``settle``
        (``found``), that the ledger closes only with them turned, tied to their payment by the seconds alone in a ledger
        that passes receipts on in halves (``_halved``), or with a failed query printed between the two. They count as
        the balances say, and ask. Read together with those found or not at all; more than ``ALONE`` are no faults of
        single rows and stay as marked."""
        try:
            self.numbers.held_by_failed = False
            self.candidates()
            if not any(self.halves.values()) and not self.numbers.held_by_failed:
                return {}
            self.strict = False
            settled = self.settle()
        finally:
            self.strict = True
        facts, more = {fact["row"]: fact for fact in self.rows}, settled.keys() - found.keys()
        if not found.items() <= settled.items() or len(more) > ALONE or not all(self._soon(facts[row]) for _, row in more):
            return {}
        return {key: (settled[key], self._beside(facts[key[1]]) + (FAILED_BETWEEN if self._past_failed(facts[key[1]]) else ""))
                for key in sorted(more)}

    def _past_failed(self, back):
        """Whether a failed query is printed between the row and the equal payment before it."""
        paid = next((fact for fact in self._earlier(back) if signs._one_party(fact, back)), None)
        low, high = sorted((paid["row"], back["row"])) if paid is not None else (0, 0)
        return any(self.numbers.no_payment.get((self.path, row)) == "failed" for row in range(low + 1, high))

    def _soon(self, back):
        """Whether an equal payment stands at most ``WITHIN`` before the row."""
        start = _span(back)[0]
        return not back.get("midnight") and any(
            not paid.get("midnight") and timedelta(0) <= start - _span(paid)[0] <= WITHIN and signs._one_party(paid, back)
            for paid in self.alike.get((back["flag"], Decimal(back["amount"])), ()) if paid["row"] != back["row"])

    def _explained(self, paid, back):
        """Whether the file prints, outside this ledger, what makes ``back`` a movement as written: a row between the
        two, recorded as failed or standing in another table, of twice the amount or with the balance it starts from.
        Without a payment, a row since the moment before."""
        if paid is not None and self.numbers.skipped(self.path, *sorted((paid["row"], back["row"])), self.strict):
            return True    # A row between them was not read as money at all.
        at = bisect_left(self.times, back["time"])
        low = _span(paid)[0] if paid is not None else datetime.fromisoformat(self.times[max(at - 1, 0)])
        high = _span(back)[1]
        starts = Decimal(back["balance"]) - _change(back, back["flag"])
        first = bisect_left(self.beside, low, key=lambda fact: _span(fact)[0]) if self.beside else 0
        for fact in self.beside[first:]:
            if _span(fact)[0] > high:
                break
            if (fact["amount"] is not None and abs(Decimal(fact["amount"])) == 2 * Decimal(back["amount"])
                    or fact.get("balance") is not None and Decimal(fact["balance"]) == starts):
                return True
        return False

    def signed(self, back):
        """Whether the row's minus says itself that the money came back: the ledger writes more rows of its flag
        without one, and no balance reads another minus beside that flag as a movement the flag's way."""
        way = back["flag"]
        if back["sign"] != "-" or not way:
            return False
        if way not in self.minus:
            rows = [fact for fact in self.rows if fact["flag"] == way and self._usable(fact)]
            minus = [fact for fact in rows if fact["sign"] == "-"]
            self.minus[way] = len(rows) <= 2 * len(minus) or any(
                self._balanced(fact) and self._starts_from(fact, way) and not self._starts_from(fact, signs._turned(way))
                for fact in minus)
        return not self.minus[way]

    def filled(self, paid, back):
        """Whether a row of the table nobody could place may be what the ledger misses as the two are written:
        one of a time between them, one without a time beside them, of their amount or twice it, or not read."""
        low, high = sorted((paid["row"], back["row"]))
        start, end, amount = _span(paid)[0], _span(back)[1], Decimal(back["amount"])
        if paid is back:
            start -= DAY
        for fact in self.loose:
            if fact["time"]:
                if _span(fact)[0] <= end and _span(fact)[1] >= start:
                    return True
            elif fact["amount"] is None or Decimal(fact["amount"]) in (amount, 2 * amount) or low - 1 <= fact["row"] <= high + 1:
                return True
        # A row the reader kept without any fact is only known by its missing number.
        return self.numbers.unread(back, low - 1, high + 1, self.strict)

    def settle(self):
        """{(path, row): the way it moved} of the candidates the ledger proves, all read the other way together."""
        candidates = self.candidates()
        ledger, proved = self._proved(candidates)
        for fact in self.rows if proved else ():
            if (self.signed(fact) and self._usable(fact) and fact["row"] not in proved
                    and (move := ledger.proofs[fact["row"]].move) and (move > 0) == (fact["flag"] == "in")):
                self.minus[fact["flag"]] = True    # A minus on a row that moved as written says nothing.
                return self.settle()
        if proved and not self._whole(ledger, proved, BROKEN):
            # Too much is missing to deny a flag. A minus is not denied but read, by the balances beside it.
            ledger, proved = self._proved({row: pair for row, pair in candidates.items() if self.signed(pair[0])})
            if proved and not self._whole(ledger, proved, TORN):
                return {}
        return {(self.path, row): signs._turned(back["flag"]) for row, (back, _) in proved.items()}

    def several(self, settled, answers=None):
        """{(path, row): the way it moved} of the rows, beside those of ``settle`` (``settled``), whose own two balances
        stand their exact amount apart the other way, in a ledger where many of one flag do and the rest closes.

        One such row may hide a movement of twice its amount left out just before it. Many of different amounts do not,
        where hardly a gap is left: rows left out at random leave gaps far more often than exactly twice the next
        amount. No word of any row turns one; one that speaks of interest or a debt only stays as written.
        A row the user spoke of (``answers``) moves as the user said."""
        said = {row: way for (path, row), way in (answers or {}).items() if path == self.path}
        turned = {fact["row"]: fact for fact in self.rows if (self.path, fact["row"]) in settled
                  or fact["flag"] and said.get(fact["row"]) == signs._turned(fact["flag"])}
        against = [fact for fact in self.rows if fact["row"] not in turned and fact["row"] not in said and self._against(fact)]
        amounts = self._amounts(against)
        if max(amounts.values(), default=0) < SEVERAL_AMOUNTS or self._owed():
            return {}
        flags = {fact["row"]: fact["flag"] for fact in self.rows}
        confirmed = [row for row, way in said.items() if way == flags.get(row)]
        if confirmed and len(confirmed) + len(against) > ALONE and min(confirmed) < min(fact["row"] for fact in against):
            return {}    # The row that is asked about the whole ledger (``contradicted``) was confirmed for all of it.
        rows = [fact for fact in against if amounts[fact["flag"]] >= SEVERAL_AMOUNTS and not self._told(fact)
                and (fact.get("balance_kind") == "held" or not _debt(fact) and not fact.get("any_interest"))]
        for _ in range(ROUNDS):
            if not rows:
                break
            read = turned | {fact["row"]: fact for fact in rows}
            ledger = sequences.rebuild([self._row(fact, read) for fact in self.rows])
            written = [fact for fact in self.rows if fact["flag"] and fact["row"] not in read
                       and (move := ledger.proofs[fact["row"]].move) and (move > 0) == (fact["flag"] == "in")]
            if len(rows) * PER_TURNED > len(written) or not self._whole(ledger, read, TORN):
                break
            kept, shown = self._shown(ledger, rows, written)
            if len(kept) == len(rows):
                amounts, passed = self._amounts(shown), self._halves_passed()
                enough = {flag for flag, count in amounts.items()
                          if count >= SEVERAL_AMOUNTS and count >= PER_GAP * max(len(ledger.gaps), passed[flag])}
                kept = [fact for fact in rows if fact["flag"] in enough]
                if len(kept) == len(rows):
                    return {(self.path, fact["row"]): signs._turned(fact["flag"]) for fact in rows}
            # What does not hold stands as written, and the rest is read again beside it.
            rows = kept
        return {}

    def beyond(self, found, answers=None):
        """{(path, row): the way it moved} of the rows, beside ``found``, that the balances and a second sign both turn.

        ``AROUND`` moments on both sides close only with them turned, in one way; but a movement of twice the amount left
        out just before a row leaves the same balances, so that alone turns none. The second sign, for the rows that stand
        together and all deny their word (a run): the payment they return stands right before them (``_came_back``); both
        words are exchanged in ``EXCHANGED`` rows; or ``IN_A_ROW`` rows deny one word, one of them right
        after its payment. What was left out would have to be exactly twice the next
        amount every time. One amount and party that would come back so more than once is a habit of what the export
        leaves out, and stays. A row the user spoke of stays as it was said.

        An overdraft
        printed without its sign denies every word too, but the rows from and to its zeros prove nothing (``_against``) and
        stand beside the run as a gap."""
        said = {row for path, row in answers or {} if path == self.path}
        turned = {fact["row"]: fact for fact in self.rows if (self.path, fact["row"]) in found
                  or (answers or {}).get((self.path, fact["row"])) == signs._turned(fact["flag"] or "in")}
        denied = {fact["row"] for fact in self.rows if fact["row"] not in turned and fact["row"] not in said
                  and self._against(fact) and not self._told(fact)}
        if not denied or not self._held() or self._owed():
            return {}
        runs = []
        for at, _ in enumerate(self.times):
            if all(fact["row"] in denied for fact in self._at(at, at)):
                if runs and runs[-1][1] == at - 1:
                    runs[-1][1] = at
                else:
                    runs.append([at, at])
        signed, came = [], Counter()
        for first, last in runs:
            run = self._at(first, last)
            words, shape = {fact["flag"] for fact in run}, (len(run), len({Decimal(fact["amount"]) for fact in run}))
            exchanged = len(words) == 2 and all(map(ge, shape, EXCHANGED))
            in_a_row = len(words) == 1 and all(map(ge, shape, IN_A_ROW)) and self._one_paid(first, run)
            before = None if exchanged or in_a_row else self._came_back(first, run)
            if (exchanged or in_a_row or before) and not any(map(self._halved, run)):
                signed.append((first, last, run, exchanged))
                if not (exchanged or in_a_row):
                    came.update({self._payment(fact) for fact in run})
        signed = [entry for entry in signed if all(came[self._payment(fact)] < 2 for fact in entry[2])]
        # Each is read beside the others: what one of them leaves open stays open for those about it.
        for _ in range(ROUNDS):
            read = turned | {fact["row"]: fact for _, _, run, _ in signed for fact in run}
            whole = signed and self._whole(sequences.rebuild([self._row(fact, read) for fact in self.rows]), read, BROKEN)
            kept = [entry for entry in signed if (whole or entry[3]) and self._closes_turned(*entry[:3], read)]
            if len(kept) == len(signed):
                return {(self.path, fact["row"]): signs._turned(fact["flag"]) for _, _, run, _ in kept for fact in run}
            signed = kept
        return {}

    def stepped(self, found, answers=None):
        """{(path, row): the way it moved} of the rows, beside ``found``, whose balance and those before and after it stand
        their exact amounts apart, and only with the row against its flag (ruling of 2027-01-02): each asks.

        A movement of twice the amount left out just before the row leaves the same balances, so none of them is silent.
        Where rows are seen to be left out there (a gap beside the rows next to it, a line beside it nobody could read,
        more than ``ALONE`` such rows in the ledger), that is as likely, and the row stays as written and asks
        (``contradicted``). Gaps elsewhere say nothing: most long books have one. So does a row of a ledger that may be a
        debt, and one of a ledger with one flag throughout, which has its own question.
        A row the user spoke of is counted among them and stays as it was said."""
        said = {row for path, row in answers or {} if path == self.path}
        if self._owed() or len({fact["flag"] for fact in self.rows if fact["flag"]}) < 2 or not self._held():
            return {}
        rows = [fact for fact in self.rows if (self.path, fact["row"]) not in found and self._against(fact)
                and _own_before(fact) in (None, _number(Decimal(fact["balance"]) - _change(fact, signs._turned(fact["flag"]))))
                and not self._told(fact) and self._one_way(fact)]
        if len(rows) > ALONE:
            return {}
        before = {fact["row"]: fact for fact in self.rows if (self.path, fact["row"]) in found}
        while rows:
            ledger = sequences.rebuild([self._row(fact, before | {fact["row"]: fact for fact in rows}) for fact in self.rows])
            torn = self._torn(ledger, inner=True)
            kept = [fact for fact in rows if torn.isdisjoint(self._beside_at(bisect_left(self.times, fact["time"])))]
            if len(kept) == len(rows):
                break
            rows = kept    # A row left as written is a gap beside the next one, as in an overdraft printed without its sign.
        return {(self.path, fact["row"]): signs._turned(fact["flag"]) for fact in rows if fact["row"] not in said}

    @staticmethod
    def _beside_at(at):
        return range(at - 1, at + 2)

    def _torn(self, ledger, *, inner=False):
        """The moments at which a stretch of the ledger ends at a gap; ``inner``: at a gap between two stretches alone."""
        return {bisect_left(self.times, end.isoformat(sep=self.times[0][10])) for gap in ledger.gaps
                if not inner or None not in (gap.left, gap.right)
                for end in (ledger.stretches[side].end if side == gap.left else ledger.stretches[side].start
                            for side in (gap.left, gap.right) if side is not None)}

    @staticmethod
    def _payment(fact):
        return fact["flag"], Decimal(fact["amount"]), fact["counter"], fact["counter_name"]

    def _returns(self, paid, back):
        """Whether ``paid`` is the payment ``back`` returns: one word, amount and party, soon before it."""
        apart = _span(back)[0] - _span(paid)[0]
        return (paid["flag"] == back["flag"] and paid["amount"] == back["amount"] and paid["sign"] == back["sign"]
                and self._usable(paid) and self._balanced(paid) and not paid.get("reversal") and signs._one_party(paid, back)
                and not paid.get("midnight") and not back.get("midnight") and timedelta(0) <= apart <= SOON)

    @staticmethod
    def _alike_named(paid, back):
        """Whether two rows name one party alike: by one number, or both without a number and with one name or none."""
        return paid["counter"] == back["counter"] and (bool(paid["counter"]) or paid["counter_name"] == back["counter_name"])

    def _came_back(self, first, run):
        """The rows right before a run, the first of moment ``first``, that it returns one by one, a fee with its payment;
        or None. The greatest of them names its party alike on both (``_alike_named``)."""
        before, at = [], first - 1
        while len(before) < len(run) and at >= 0:
            before, at = [*self._at(at, at), *before], at - 1
        if len(before) != len(run):
            return None
        left, most = list(before), max(run, key=lambda fact: Decimal(fact["amount"]))
        for back in sorted(run, key=lambda fact: -Decimal(fact["amount"])):
            paid = next((fact for fact in left if self._returns(fact, back)
                         and (back is not most or self._alike_named(fact, back))), None)
            if paid is None:
                return None
            left.remove(paid)
        return before

    def _one_paid(self, first, run):
        """Whether the payment of one row of a run stands in the moment before it, its party named alike."""
        return any(self._alike_named(paid, back) and self._returns(paid, back)
                   for paid in (self._at(first - 1, first - 1) if first else ()) for back in run)

    def _closes_turned(self, first, last, run, turned):
        """Whether the moments about a run close without a gap, and only with each of its rows against its word: their
        words are left aside, and the balances give each one way. Where a payment is made again after its return, or was
        made twice before it, the rows may be one round printed twice, and the ledger names no way for any of them
        ("repeat_or_real"): then the row against its word has to close, and by its word to leave a gap, whichever rows are
        prints."""
        end = len(self.times) - 1
        low, high = first - AROUND, last + AROUND
        if high > end:
            low, high = first - TO_THE_END, end
        rows = self._at(low, high) if low >= 0 else ()
        if not rows or len(rows) > WINDOW * 10:
            return False
        mine = {fact["row"] for fact in run}
        ways = {fact["row"]: None if fact["row"] in mine else signs._turned(fact["flag"]) for fact in rows
                if fact["row"] in mine or fact["row"] in turned}
        ledger, against = sequences.rebuild([self._row(fact, (), ways) for fact in rows]), {fact["row"]: signs._turned(fact["flag"]) for fact in run}

        def closes(said):
            return not sequences.rebuild([self._row(fact, (), ways | against | said) for fact in rows]).gaps

        def one_way(fact):
            proof = ledger.proofs[fact["row"]]
            if proof.move is None and proof.reason == "repeat_or_real":
                return closes({}) and not closes({fact["row"]: fact["flag"]})
            return proof.move == _change(fact, against[fact["row"]])

        return not ledger.gaps and all(map(one_way, run))

    @staticmethod
    def _amounts(rows):
        """{flag: how many different amounts the rows of it have}"""
        return Counter(flag for flag, _ in {(fact["flag"], Decimal(fact["amount"])) for fact in rows})

    def _owed(self):
        """Whether the balance may be a debt, which what is lent raises, 进, and the interest too, 出: by the title of
        the table, or by most rows of it where the title does not say 储蓄 or the like."""
        kinds = {fact.get("balance_kind") for fact in self.rows}
        return (bool(kinds & {"owed", "unclear"}) or any(fact.get("card_ledger") for fact in self.rows)
                or "held" not in kinds and 2 * sum(map(_debt, self.rows)) > len(self.rows))

    def _told(self, fact):
        """Whether the file prints what makes the row a movement as written: a line beside it nobody could read or
        place, a row outside this ledger, or one of its moment or the one before without an amount or a balance."""
        at, printed = bisect_left(self.times, fact["time"]), self.printed
        return (any(other["amount"] is None or Decimal(other["amount"]) and not self._balanced(other)
                    for other in self._at(max(at - 1, 0), at))
                or self.filled(fact, fact) or self._explained(None, fact)
                or self.numbers.skipped(self.path, max(fact["row"] - 2, printed[0] - 1), min(fact["row"] + 2, printed[1] + 1), True))

    def _shown(self, ledger, rows, written):
        """(The rows that join, without a gap, a row before them that moved as written; those of them that also prove
        something for the others.) A second series of balances under the number joins no row of the first. A row is
        left as written where an equal one of its flag follows within ``HALVES``: a movement of twice the amount left
        out would be passed on so. One that such a row precedes proves nothing, nor does one no row as written follows."""
        reach = {}
        for fact in written:
            number = ledger.proofs[fact["row"]].stretch
            first, last = reach.get(number, (fact["time"], fact["time"]))
            reach[number] = min(first, fact["time"]), max(last, fact["time"])
        kept, shown = [], []
        for fact in rows:
            proof = ledger.proofs[fact["row"]]
            first, last = reach.get(proof.stretch, ("~", ""))
            equal = self.alike[key := (fact["flag"], Decimal(fact["amount"]))]
            at, end = bisect_left(self.starts[key], fact["time"]), bisect_right(self.starts[key], fact["time"])
            before, after = ([_span(other)[0] for other in near] for near in (equal[max(at - 1, 0):at], equal[end:end + 1]))
            moment = _span(fact)[0]
            if not proof.move or end - at > 1 or not first < fact["time"] or any(time - moment <= HALVES for time in after):
                continue
            kept.append(fact)
            if fact["time"] < last and all(moment - time > HALVES for time in before):
                shown.append(fact)
        return kept, shown

    def _halves_passed(self):
        """{flag: how many different amounts of it come in the moment of a movement of twice the amount the other way, or
        in the next}: the habit that, with such movements left out, looks like this very fault."""
        passed, last = set(), set()
        for _, rows in groupby(self.rows, key=lambda fact: fact["time"]):
            rows = [fact for fact in rows if fact["flag"] and fact["amount"] is not None]
            moved = {(fact["flag"], Decimal(fact["amount"])) for fact in rows}
            passed |= {(flag, amount) for flag, amount in moved if (signs._turned(flag), 2 * amount) in moved | last}
            last = moved
        return Counter(flag for flag, _ in passed)

    def _against(self, fact):
        """Whether the row starts, moving against its flag alone, from a balance written beside it. A zero may be printed
        for none and shows nothing."""
        if (not self._usable(fact) or not self._balanced(fact) or fact.get("reversal") or fact["row"] in self.fixed
                or not signs._plain_flag(fact)):
            return False
        left, turned = Decimal(fact["balance"]), signs._turned(fact["flag"])
        return (left != 0 and left != _change(fact, turned) and self._starts_from(fact, turned)
                and not self._starts_from(fact, fact["flag"]))

    def _proved(self, candidates):
        for _ in range(ROUNDS):
            if not candidates:
                break
            ledger = sequences.rebuild([self._row(fact, candidates) for fact in self.rows])
            proved = {row: pair for row, pair in candidates.items() if self._joined(ledger, candidates, *pair)}
            if len(proved) == len(candidates):
                return ledger, proved
            candidates = proved
        return None, {}

    def unsaid(self, ways):
        """{row: "in" or "out"} of the rows ``ways`` ({row: how it moved, "either" or None}) leaves open, by the balances of a
        ledger they bear out from end to end: the row joins the one before it and the one after it and is read one
        way, and nothing is missing beside it."""
        if not self._held():
            return {}
        found, ledger = self._joined_both_sides(ways)
        # No balance stands before the first row, so nothing says how it moved; the balance after it is written all
        # the same. The next row is read where it moved one way whichever way the first one did.
        first = [row for row, proof in ledger.proofs.items() if proof.reason == "first"]
        if len(first) == 1 and ways.get(first[0], "") is None:
            one, other = (self._joined_both_sides({**ways, first[0]: way})[0] for way in ("in", "out"))
            found.update({row: way for row, way in one.items() if other.get(row) == way and row not in found})
        return found

    def _joined_both_sides(self, ways):
        """({row: "in" or "out"} of the open rows that join on both sides and move one way, the rebuilt ledger)"""
        ledger = sequences.rebuild([self._row(fact, (), ways) for fact in self.rows])
        if len(ledger.gaps) > len(self.rows) * BROKEN:
            return {}, ledger
        return {fact["row"]: "in" if move > 0 else "out" for fact in self.rows if ways.get(fact["row"], "") is None
                and (move := ledger.proofs[fact["row"]].move) and ledger.span(*_span(fact)).state == sequences.CLOSED}, ledger

    def across(self, ways):
        """{row: "in" or "out"} of the rows without a balance that ``ways`` leaves open: the balances before and after
        it leave just its amount open, and no other such row stands between them."""
        if not self._held():
            return {}
        ledger, found = sequences.rebuild([self._row(fact, (), ways) for fact in self.rows]), {}
        bare = [fact for fact in self.rows if not self._balanced(fact)]
        for gap in ledger.gaps:
            if gap.left is None or gap.right is None or not gap.difference:
                continue
            low, high = ledger.stretches[gap.left].end, ledger.stretches[gap.right].start
            between = [fact for fact in bare if _span(fact)[1] >= low and _span(fact)[0] <= high]
            if (len(between) == 1 and ways.get(between[0]["row"], "") is None and between[0]["amount"] is not None
                    and abs(gap.difference) == Decimal(between[0]["amount"])):
                found[between[0]["row"]] = "in" if gap.difference > 0 else "out"
        return found

    def _held(self):
        """Whether the rows that write how they moved say that the balance is money held. A debt joins from end to
        end too, every row of it the other way."""
        borne = Counter()
        for fact in self.rows:
            if (fact["flag"] or fact["column"]) and not fact.get("reversal") and self._balanced(fact):
                for move in self._row(fact, ()).moves[:1]:
                    borne[self._left(fact, move) - self._left(fact, -move)] += 1
        return borne[1] > borne[-1]

    def _row(self, fact, turned, ways=None):
        # A status nobody can read (00, N on every row) leaves the row to its flag where a balance is printed beside it;
        # I and A, which say nothing, leave every row to it.
        if fact["amount"] is None or (fact["balance"] is None if fact.get("doubt") == "status" else fact.get("doubt") not in {None, "unexplained"}) or fact["status"] == "other" and Decimal(fact["amount"]):
            moves = ()
        else:
            # A reversal moved the balance too, whether its original is found or not, and may write either way.
            # What it took back moved as it is written.
            way = (ways[fact["row"]] if ways and fact["row"] in ways else
                   None if fact.get("reversal") else signs._turned(fact["flag"]) if fact["row"] in turned
                   else signs._read(fact, self.majorities) if fact["flag"] or fact["column"] else fact["direction"])
            amount = Decimal(fact["amount"])
            moves = (amount,) if way == "in" else (-amount,) if way == "out" else (amount, -amount)
        return sequences.Row(fact["row"], *_span(fact), moves, _number(fact["balance"]) if self._balanced(fact) else None,
                             _own_before(fact))

    def _joined(self, ledger, turned, back, paid):
        """Whether the ledger closes before and after the row, and has the payment before it that it needs."""
        # A payment tried again and again looks like one round printed twice: the row moved so in either.
        around, proof = set(ledger.span(*_span(back)).reasons), ledger.proofs[back["row"]]
        if self.signed(back):
            # Its minus needs no payment beside it, and it is no print of one written without.
            return not around - {"repeat_or_real", "loose_edge", "gap_nearby"}
        together = paid is not None and paid["time"] == back["time"]
        if together and not self._one_way(back):
            return False
        if not around - {"repeat_or_real"} and proof.move is not None:
            return paid is None or ledger.order(paid["row"], back["row"]) == "before"
        # The same amount paid and returned several times over joins in more than one order.
        if "loose_edge" in around and not together:
            return False
        return not around - {"repeat_or_real", "loose_edge", "gap_nearby"} and not self._repeats(turned, back) and self._only_turned(turned, back)

    def _repeats(self, turned, back):
        """Whether ``back``, moving against its flag, would read like another row of its moment: the rebuilt ledger then
        takes the two for one row printed twice and names no gap where one is."""
        at, move = bisect_left(self.times, back["time"]), _change(back, signs._turned(back["flag"]))
        return any(fact is not back and self._balanced(fact) and Decimal(fact["balance"]) == Decimal(back["balance"])
                   and self._row(fact, turned).moves == (move,) for fact in self._at(at, at))

    def _at(self, first, last):
        """The rows of the moments from ``first`` to ``last``."""
        return self.rows[bisect_left(self.clocks, self.times[first]):bisect_right(self.clocks, self.times[last])]

    def _one_way(self, back):
        """Whether the rows of the second of ``back`` lead from a balance before them to one after them in one order and
        one set of directions only, and ``back`` moves against its flag in it. A date alone gives no order: there
        ``back`` moves so in every order that closes."""
        at = bisect_left(self.times, back["time"])
        if not 0 < at < len(self.times) - 1:
            return False
        rows, after = self._at(at, at), self._at(at + 1, at + 1)
        if not all(self._balanced(fact) and fact["amount"] for fact in rows):
            return False
        starts = {Decimal(fact["balance"]) - _change(fact, way) for fact in after
                  if self._balanced(fact) and fact["amount"] for way in ("in", "out")}
        leads = defaultdict(list)
        for fact in rows:
            for way in ("in", "out"):
                leads[Decimal(fact["balance"]) - _change(fact, way)].append((fact, way))
        found, steps, turned = 0, 0, signs._turned(back["flag"])
        for level in self.left[self.times[at - 1]]:
            path, used, waiting = [], set(), [iter(leads.get(level, ()))]
            while waiting:
                step = next(waiting[-1], None)
                if (steps := steps + 1) > STEPS:
                    return False
                if step is None:
                    waiting.pop()
                    if path:
                        used.discard(path.pop()[0]["row"])
                elif step[0]["row"] not in used:
                    fact, way = step
                    path.append(step)
                    used.add(fact["row"])
                    left = Decimal(fact["balance"])
                    if len(path) == len(rows) and left in starts:
                        found += 1
                        if (back["row"], turned) not in {(one["row"], other) for one, other in path} or (
                                found > 1 and not back.get("midnight")):
                            return False
                    waiting.append(iter(leads.get(left, ())))
        return found > 0

    def _only_turned(self, turned, back):
        """Whether the rows around ``back`` close without a gap where it moved against its flag, and not as written."""
        read = self._gaps_around({row: pair[0] for row, pair in turned.items()}, back)
        return read is not None and not read[0] and bool(read[1])

    def contradicted(self, found, answers=None):
        """{(path, row): (whether it asks for the whole ledger, what the balances beside it say)} of the rows that count
        as their flag says although the balances beside them join only the other way. A row may be missing there, so
        nothing is turned and the user is asked: about each row, or once where they are too many to be faults of single
        rows. ``answers``: every row the user spoke of is among them, for its answer to be read again. One said to have
        moved the other way speaks for itself alone; one confirmed as written, for the whole ledger where that is what
        is asked."""
        said = {fact["row"]: way == fact["flag"] for fact in self.rows if (way := (answers or {}).get((self.path, fact["row"])))}
        rows = [fact for fact in self.rows if self._usable(fact) and self._balanced(fact) and not fact.get("reversal")
                and signs._plain_flag(fact) and (self.path, fact["row"]) not in found
                and (self._starts_from(fact, signs._turned(fact["flag"])) or self._starts_that_day(fact, signs._turned(fact["flag"])))]
        if not rows or not self._held():
            return {}
        turned = {fact["row"]: fact for fact in self.rows if (self.path, fact["row"]) in found}
        ledger = sequences.rebuild([self._row(fact, turned) for fact in self.rows])
        near = {at for end in self._torn(ledger) for at in self._beside_at(end)}
        torn = [at in near for at in range(len(self.times))]
        answered, denied, uneven = {}, {}, self._uneven_days(turned)
        for fact in sorted(rows, key=lambda fact: fact["row"] not in said):
            at = bisect_left(self.times, fact["time"])
            if not self._starts_from(fact, fact["flag"]) and not self._starts_that_day(fact, fact["flag"]):
                against = any(torn[max(at - AROUND, 0):at + AROUND + 1])
            else:
                # A balance passed through in the moment before may be the one it seems to start from.
                read = self._gaps_around(turned, fact) if torn[at] else None
                against = read is not None and read[0] < read[1] or fact["row"] in uneven
            if against:
                (answered if fact["row"] in said else denied)[self.path, fact["row"]] = False, self._beside(fact)
                confirmed = sum(said[row] for _, row in answered)
                if denied and confirmed + len(denied) > ALONE:
                    speaks = min(denied)
                    # The first of them is asked about the ledger: only a row before all that are left spoke for it.
                    spoke = any(said[row] and row < speaks[1] for _, row in answered)
                    return answered if spoke else {**answered, speaks: (True, denied[speaks][1])}
        return {**answered, **denied}

    def _beside(self, fact):
        """Both readings of a row, and the balances its original writes beside it."""
        amount, left = Decimal(fact["amount"]), Decimal(fact["balance"])
        starts = {"out": left + amount, "in": left - amount}
        rows = [other for other in self.rows if other is fact or self._balanced(other)]
        at = next(n for n, other in enumerate(rows) if other is fact)
        near = [*reversed(rows[max(at - AROUND, 0):at]), *rows[at + 1:at + 1 + AROUND]]
        # Of rows of one moment, the one it seems to start from says more than the one printed next to it.
        start = next((other for other in near if other["time"] <= fact["time"]
                      and Decimal(other["balance"]) == starts[signs._turned(fact["flag"])]), rows[at - 1] if at else None)
        after = next((other for other in rows[at + 1:] if other is not start), None)
        beside = "，".join(f"原第 {other['row']} 行余额 {other['balance']}" for other in (start, after) if other is not None)
        return f"按支出，本行之前的余额应为 {starts['out']:.2f}；按收入，应为 {starts['in']:.2f}" + (f"；相邻的{beside}" if beside else "")

    def _uneven_days(self, turned):
        """The rows of days without a clock that close better the other way. In whatever order a day went, each balance
        in it is left as often as it is reached, but for the first and the last. Where the balance a row starts from as
        written is left once too often, and the one it starts from the other way once too rarely, the row denies its flag."""
        found = set()
        for time, facts in groupby((fact for fact in self.rows if fact.get("midnight")), key=lambda fact: fact["time"]):
            need, steps = Counter(), []
            for fact in facts:
                moves = self._row(fact, turned).moves if self._balanced(fact) else ()
                if not moves:
                    continue
                if len(moves) > 1:
                    break    # Nothing says how it moved.
                reached = Decimal(fact["balance"])
                need[reached - moves[0]] += 1
                need[reached] -= 1
                steps.append((fact, reached - moves[0], reached + moves[0]))
            else:
                if sum(count for count in need.values() if count > 0) < 2:
                    continue
                for fact, written, other in steps:
                    if need[written] > 0 > need[other] and fact["row"] not in turned:
                        found.add(fact["row"])
                        need[written] -= 1
                        need[other] += 1
        return found

    def _gaps_around(self, turned, back):
        """How many gaps the rows around ``back`` leave where it moved against its flag, and where it moved as written.
        None where its own moment holds too many rows to read again."""
        at = bisect_left(self.times, back["time"])
        first = last = at
        while len(self._at(first, last)) <= WINDOW and last - first < 2 * AROUND:
            wider = max(first - 1, at - AROUND, 0), min(last + 1, at + AROUND, len(self.times) - 1)
            if wider == (first, last) or len(self._at(*wider)) > WINDOW:
                break
            first, last = wider
        rows = self._at(first, last)
        if len(rows) > WINDOW:
            return None
        fixed = {fact["row"]: signs._turned(fact["flag"]) for fact in rows if fact["row"] in turned}
        key = back["row"], frozenset(fixed)
        if key not in self.read_around:
            self.read_around[key] = tuple(
                len(sequences.rebuild([self._row(fact, turned, {**fixed, back["row"]: way}) for fact in rows]).gaps)
                for way in (signs._turned(back["flag"]), back["flag"]))
        return self.read_around[key]

    def _whole(self, ledger, turned, share):
        """Whether the balances, read as money held, bear the flags out from end to end: then nothing is left out
        where one is denied. Money owed moves the other way, and joins nothing read so."""
        proofs = [(fact, ledger.proofs[fact["row"]]) for fact in self.rows]
        joined = Counter(proof.move > 0 for fact, proof in proofs if proof.move and fact["row"] not in turned)
        # Where a few amounts come again and again the ledger joins a row in several ways and may name no gap: there
        # the balance the row starts from is looked for beside it.
        broken = sum(proof.verdict == sequences.NONE or proof.stretch is None or proof.verdict == sequences.SEVERAL
                     and self._balanced(fact) and not any(self._left(fact, move) for move in self._row(fact, turned).moves)
                     for fact, proof in proofs)
        return (sum(joined.values()) >= LEAST and min(joined[True], joined[False]) >= EITHER
                and broken - 1 <= len(proofs) * share)    # nothing stands before the first row


def _debt(fact):
    """Whether the row's own words, or the bank's class of it, name a debt."""
    return bool(fact.get("names_debt") or fact.get("kind_debt"))


def _change(fact, way):
    """What the balance of money held moves by where ``fact`` moves ``way``."""
    amount = Decimal(fact["amount"])
    return amount if way == "in" else -amount


class _Numbers:
    """Which rows of a table bear a number on a day, and which rows of it were read at all, copies included."""

    def __init__(self, facts, unlocated, folded, no_payment=None):
        self.no_payment, self.held_by_failed = no_payment or {}, False
        self.borne, self.rows, self.unlocated = defaultdict(set), defaultdict(set), unlocated
        for path, row in folded:
            self.rows[path].add(row)
        for fact in facts:
            self.rows[fact["path"]].add(fact["row"])
            if fact["number"]:
                self.borne[fact["path"], fact["number"], (fact["time"] or "")[:10]].add(fact["row"])

    def _lost(self, path, row, strict):
        """Whether the row was not read and may be a payment."""
        if row in self.rows[path] or (told := self.no_payment.get((path, row))) == "nothing":
            return False
        self.held_by_failed |= told == "failed"
        return strict or told != "failed"

    def unread(self, fact, low, high, strict):
        return ((fact["path"], fact["header"]) in self.unlocated
                and any(self._lost(fact["path"], row, strict) for row in range(low, high + 1)))

    def skipped(self, path, low, high, strict):
        return any(self._lost(path, row, strict) for row in range(low + 1, high))

    def sole(self, paid, back):
        """One reliable long number that no other row of those days bears: in many exports it names a batch."""
        return (paid["number"] == back["number"] and signs._serial(paid["number"])
                and {row for fact in (paid, back) for row in self.borne[
                    fact["path"], fact["number"], fact["time"][:10]]} == {paid["row"], back["row"]})


def _books(facts, majorities, paired=(), fixed=(), unlocated=(), folded=(), refused=(), no_payment=None):
    """``refused``: rows recorded as not successful, which no ledger holds; ``no_payment``: as ``find`` takes it."""
    ledgers, loose, accounts = defaultdict(list), defaultdict(list), defaultdict(list)
    for fact in (*facts, *refused):
        if fact["own"] and fact["time"]:
            accounts[fact["own"], fact["currency"]].append(fact)
    numbers = _Numbers(facts, unlocated, folded, no_payment)
    for fact in facts:
        if fact["own"] and fact["currency"]:
            ledgers[table_ledger(fact)].append(fact)
        elif fact["sign"] != "0":
            loose[fact["path"]].append(fact)
    for rows in ledgers.values():
        if len({bool(fact.get("utc")) for fact in rows if fact["time"]}) == 1:
            mine = {(fact["path"], fact["row"]) for fact in rows if fact["status"] != "other"}
            beside = sorted((fact for fact in accounts[rows[0]["own"], rows[0]["currency"]] if (fact["path"], fact["row"]) not in mine),
                            key=lambda fact: fact["time"])
            yield _Book(rows, majorities, numbers, loose[rows[0]["path"]], paired, fixed, beside)


def find(facts, majorities, *, paired=(), fixed=(), unlocated=(), folded=(), refused=(), contradicted=None, answers=None,
         likely=None, no_payment=None, stepped=True):
    """{(path, row): "in" or "out"} of the rows of a table whose money moved against their flag. ``facts``: its rows
    as ``decide`` reads them, without those of ``folded`` (copies); ``paired``: the rows of a reversal; ``fixed``:
    rows that are left as they are written. ``contradicted`` (a dict) receives the rows whose flag stands though the
    balances beside it say the other way (``_Book.contradicted``); ``answers``: what the user said of single rows.
    ``no_payment``: {(path, row): "nothing" or "failed"} of the lines that are the bank's answer to a query
    (``feedback_limits.answer``). A failed one may hide a payment by another card: past it a row turns only as likely.
    ``likely`` (a dict) receives those of the rows found that ask, with what the balances beside them say: all but the
    groups of ``_Book.several`` and the rows whose own minus says the same as the balances (``_Book.signed``).
    ``stepped``: False for a session read before amount-sign-reading-v35, which knows neither ``_Book.stepped`` nor these
    questions."""
    found = {}
    copied = dict(folded)
    # What was said of a row printed again was said of its first print.
    first_said = {(path, copied.get((path, row), row)): way for (path, row), way in (answers or {}).items()} | (answers or {})
    for book in _books(facts, majorities, paired, fixed, unlocated, folded, refused, no_payment):
        settled = book.settle()
        several = book.several(settled, first_said)
        if likely is not None and (more := book.likely(settled)):
            settled.update({key: way for key, (way, _) in more.items()})
            likely.update({key: beside for key, (_, beside) in more.items()})
        settled.update(several)
        settled.update(book.beyond(settled, first_said))
        if stepped:
            settled.update(book.stepped(settled, first_said))
        if likely is not None and stepped:
            rows = {fact["row"]: fact for fact in book.rows} if settled else {}
            likely.update({key: book._beside(rows[key[1]]) for key in settled.keys() - several.keys() - likely.keys()
                           if not book.signed(rows[key[1]])})
        found.update(settled)
        if contradicted is not None:
            contradicted.update(book.contradicted(settled, answers))
    return found


def unsaid(facts, majorities, ways, unlocated=(), doubted=()):
    """{(path, row): "in" or "out"} of the rows that write no direction and that ``ways`` leaves open (None), where
    the rebuilt ledger has only one. ``ways`` {(path, row): how the row moved, "either" where that waits} needs only
    name rows whose own cells do not say it. A row of the file whose account or time is not known may stand anywhere in it. ``doubted``: the
    open rows without a balance that the balances around them may decide too."""
    found, torn = {}, {path for path, _ in unlocated}
    for book in _books(facts, majorities) if None in ways.values() else ():
        mine = {fact["row"]: ways[book.path, fact["row"]] for fact in book.rows if (book.path, fact["row"]) in ways}
        if None in mine.values() and not book.loose and book.path not in torn:
            found.update({(book.path, row): way for row, way in book.unsaid(mine).items()})
            found.update({(book.path, row): way for row, way in book.across(mine).items() if (book.path, row) in doubted}
                         if doubted else {})
    return found
