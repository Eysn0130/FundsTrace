"""A payment taken back in a row that writes the same direction again (2026-12-24).

A failed transfer is booked twice: 出 20.00, then 出 20.00 once more (or 出 -20.00) with the balance back where it
was. Read as written the second row is another payment. Here the balances speak: as written the two rows leave a
hole in the ledger; taken out together they leave none, or the second read the other way joins both of its
neighbours (``ledger_sequences`` answers both).

The balances alone cannot tell that from two payments with twice the amount received between them and left out of
the export. So the table must say it once more, never in words the parties may have written themselves: the
second row's minus; or, where it writes none, 120 seconds at most between the two or one long number no other row
of that day bears, in a ledger that leaves nothing out (``BROKEN``).

What is not proved this way stays as it was, and both rows count. The second then counts in the direction the
balances prove only where the row itself says it is no payment (a minus, refund or reversal wording, the number of
the first, its own balance before); else its flag stands, as docs/automatic-import.md has it for one row against
its balance.

Pure functions over the facts of ``table_amount_sign.decide``; nothing here reads a file or a database.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from . import ledger_sequences as sequences
from . import table_amount_sign as signs

WITHIN = timedelta(seconds=120)
DAY = timedelta(days=1)
# How far back another payment of the amount may be the one taken back, where no seconds tie the two.
LONG_AGO = timedelta(days=30)
# Rows read on either side of a pair, rounds of taking the unproven out, and originals tried for one row.
AROUND, ROUNDS, CHOICES = 24, 6, 8
# Rows of a ledger, its first aside, that may join nothing where only the balances say the money came back.
BROKEN = Decimal("0.01")
# Prints of one row that are compared: a row a table repeats more often is left as it is.
PRINTS = 64
# What a stretch of the ledger may hold that leaves open what stands there.
_BLIND = frozenset(("unread_row", "undated_row", "unplaced_row", "unsettled_copy"))

NO_WITNESS = "余额一去一回，缺旁证：冲回行没写负号，两行不在 120 秒内，也没有当天唯一的长流水号"
OTHER_PARTY = "余额一去一回，但两行写了不同对方"
SEVERAL = "余额一去一回，但冲回行没写对方，同额付款不止一笔"
RECEIVED = "余额一去一回，但对方账上有对应的一笔"

@dataclass(slots=True)
class Found:
    pairs: dict = field(default_factory=dict)    # {(path, row): partner row}, both rows
    roles: dict = field(default_factory=dict)    # {(path, row): "reversed" | "reversal"}
    moved: dict = field(default_factory=dict)    # {(path, row): "in" | "out"} of each second row, paired or not
    change: dict = field(default_factory=dict)   # {(path, row): what the balance moves by} of the rows proved
    leads: dict = field(default_factory=dict)    # {(path, row): (partner row, what is missing)}
    unsigned: set = field(default_factory=set)   # the rows of pairs no minus speaks for

    def spread(self, folded):
        """The same answers for every copy of a row."""
        partners = spread({key: partner for key, (partner, _) in self.leads.items()}, folded, partner=True)
        reasons = spread({key: why for key, (_, why) in self.leads.items()}, folded)
        return Found(spread(self.pairs, folded, partner=True), spread(self.roles, folded), spread(self.moved, folded),
                     spread(self.change, folded), {key: (partner, reasons[key]) for key, partner in partners.items()},
                     set(spread(dict.fromkeys(self.unsigned, True), folded)))

    def without(self, dropped):
        """The findings that touch none of the rows ``dropped``."""
        def kept(values):
            return {key: value for key, value in values.items() if key not in dropped}
        return Found(kept(self.pairs), kept(self.roles), kept(self.moved), kept(self.change), kept(self.leads),
                     self.unsigned - dropped)


def table_ledger(fact):
    """One own ledger of one table, a header printed again included."""
    return fact["path"], fact.get("table") or fact["header"], *signs._ledger(fact)[2:]


def copies(facts):
    """{(path, row): the first row printed alike} of the rows of a table that prints a run of them again.

    One posting printed twice reads the same in every cell of the original ("cells") and stands in a run of rows
    printed again in the same order, over more than one moment. Two rows alike within one moment are no copies: a
    payment that failed, came back and was tried again on one date reads so too."""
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
    return found


def _prints(folded):
    prints = defaultdict(list)
    for (path, row), first in sorted(folded.items()):
        prints[path, first].append(row)
    return prints


def even(pairs, folded):
    """The pairs whose two rows are printed equally often."""
    count = Counter((path, first) for (path, _), first in folded.items())
    return {key: partner for key, partner in pairs.items() if count[key] == count[key[0], partner]}


def spread(values, folded, partner=False):
    """The same answer for every copy of a row; ``partner``: values are rows, each copy naming its like."""
    prints, result = _prints(folded), dict(values)
    for key, value in values.items():
        for index, row in enumerate(prints.get(key, ())):
            beside = prints.get((key[0], value), ()) if partner else ()
            result[key[0], row] = beside[index] if index < len(beside) else value
    return result


def _span(fact):
    moment = datetime.fromisoformat(fact["time"])
    return (moment, moment + DAY - timedelta(seconds=1)) if fact.get("midnight") else (moment, moment)


def _written(fact):
    """The direction a row's flag or column writes, its sign aside; None where it writes none."""
    if fact["column"]:
        return "in" if fact["column"] == "income" else "out"
    return fact["flag"]


def _number(value):
    return None if value is None else Decimal(value)


class _Book:
    """One own ledger, and the pairs found in it so far: ``out`` are the rows whose pair leaves the ledger whole
    when taken out, ``turned`` the second rows read the other way beside postings that stand between the two."""

    def __init__(self, rows, majorities, owing, numbers, loose, unlocated, paired):
        self.majorities, self.numbers, self.unlocated = majorities, numbers, unlocated
        self.path, self.loose = rows[0]["path"], [*loose, *(fact for fact in rows if not fact["time"])]
        self.owing = any((fact["path"], fact["row"]) in owing for fact in rows)
        self.rows = sorted((fact for fact in rows if fact["time"]), key=lambda fact: (fact["time"], fact["row"]))
        self.times = [fact["time"] for fact in self.rows]
        self.place = {fact["row"]: index for index, fact in enumerate(self.rows)}
        self.dated = any(fact.get("midnight") for fact in self.rows)
        # Rows an earlier step paired moved the balance too: they stay, read either way.
        self.paired = {fact["row"] for fact in self.rows if (self.path, fact["row"]) in paired}
        self.usual = Counter((_written(fact), fact["sign"]) for fact in rows if not fact["held"])
        self.alike, self.made, self.minus = defaultdict(list), {}, {}
        self.taken, self.out, self.turned = set(), set(), {}
        for fact in self.rows:
            if self._usable(fact):
                self.alike[_written(fact), Decimal(fact["amount"])].append(fact)

    # ---------------------------------------------------------------- rows

    def _usable(self, fact):
        return (_written(fact) and signs._pairable(fact) and fact["amount"] is not None and Decimal(fact["amount"])
                and not fact.get("status_unknown"))

    def way(self, fact):
        if fact["row"] in self.paired:
            return None
        if fact["flag"] or fact["column"]:
            return signs._read(fact, self.majorities)
        return fact["direction"]

    def _row(self, fact, way):
        known = self.made.get((fact["row"], way))
        if known is None:
            if fact["amount"] is None or fact.get("status_unknown") or fact["status"] == "other" and Decimal(fact["amount"]):
                moves = ()
            else:
                amount = Decimal(fact["amount"])
                moves = (amount,) if way == "in" else (-amount,) if way == "out" else (amount, -amount)
            read = fact.get("chain_balance", True)
            known = self.made[fact["row"], way] = sequences.Row(
                fact["row"], *_span(fact), moves, _number(fact.get("balance")) if read else None,
                _number(fact.get("before_balance")))
        return known

    def rebuild(self, rows, without=(), ways=None):
        ways = {**self.turned, **(ways or {})}
        return sequences.rebuild([self._row(fact, ways.get(fact["row"]) or self.way(fact)) for fact in rows
                                  if fact["row"] not in self.out and fact["row"] not in without], liability=self.owing)

    def signed(self, first, back):
        """Whether the second row's minus says itself that the money came back: the ledger writes such rows
        without one, and no balance reads another minus beside that direction as a movement in it."""
        way = _written(first)
        if (first["sign"], back["sign"]) != ("+", "-") or self.usual[way, "+"] <= self.usual[way, "-"]:
            return False
        if way not in self.minus:
            self.minus[way] = any(
                fact["sign"] == "-" and _written(fact) == way and fact.get("balance") is not None and self._usable(fact)
                and self._starts_from(fact, way) and not self._starts_from(fact, signs._turned(way)) for fact in self.rows)
        return not self.minus[way]

    # ---------------------------------------------------------- candidates

    def candidates(self):
        """[(second row, [first rows, the nearest before it first])]: one direction written, one amount, the
        balance back by it, a day apart at most, and no row just before that the second follows as written."""
        found = []
        for back in self.rows:
            if not self._usable(back) or back["row"] in self.paired or not self._balanced(back):
                continue
            way, amount, balance = _written(back), Decimal(back["amount"]), Decimal(back["balance"])
            left = balance + self._change(back, way)
            if _own_before(back) not in (None, left):
                continue
            firsts = [first for first in self._payments(back, DAY)
                      if self._balanced(first) and Decimal(first["balance"]) == left and _own_before(first) in (None, balance)]
            # What the row itself names comes first: the number of its original, or its own on another payment.
            named = back.get("original_number")
            if not named and signs._own_number(back) and not signs.placeholder_number(back["number"]):
                named = back["number"] if any(first["number"] == back["number"] for first in self._payments(back, LONG_AGO)) else None
            if named:
                firsts = [first for first in firsts if first["number"] == named]
            if firsts and not (self.way(back) == way and self._starts_from(back, way)):
                firsts.sort(key=lambda fact: (fact["time"], -abs(fact["row"] - back["row"])), reverse=True)
                found.append((back, firsts[:CHOICES]))
        return found

    @staticmethod
    def _balanced(fact):
        return fact.get("balance") is not None and fact.get("chain_balance", True)

    def _change(self, fact, way):
        """What the balance moves by where ``fact`` moves ``way``."""
        amount = Decimal(fact["amount"])
        return amount if (way == "in") != self.owing else -amount

    def _payments(self, back, reach):
        """The rows of its amount and written direction before ``back``, or on its date, no longer ago than reach."""
        start, _ = _span(back)
        return [first for first in self.alike[_written(back), Decimal(back["amount"])]
                if first is not back and first["row"] not in self.paired and timedelta(0) <= start - _span(first)[0] <= reach
                and (reach > DAY or not (first.get("midnight") or back.get("midnight")) or first["time"][:10] == back["time"][:10])]

    def _starts_from(self, fact, way):
        """Whether a row of the moment before, or of its own, left the balance the row starts from, moving so."""
        before, at = Decimal(fact["balance"]) - self._change(fact, way), self.place[fact["row"]]
        low = bisect_left(self.times, fact["time"])
        low = bisect_left(self.times, self.times[low - 1]) if low else 0
        return any(other["row"] != fact["row"] and other.get("balance") is not None and Decimal(other["balance"]) == before
                   for other in self.rows[low:max(at + 1, bisect_right(self.times, fact["time"]))])

    # --------------------------------------------------------------- proof

    def _window(self, places):
        low, high = max(0, min(places) - AROUND), min(len(self.rows), max(places) + AROUND + 1)
        size = 10 if self.dated else None        # a date alone may stand anywhere in its day
        low = bisect_left(self.times, self.times[low][:size]) if low else 0
        return self.rows[low:bisect_right(self.times, self.times[high - 1][:size] + ("~" if size else ""))]

    def proven(self, pairs):
        """{(first row, second row): whether taking the pair out proves it, or only turning its second row} of the
        ``pairs`` of which the balances say the second takes the first back, all read together."""
        rows = self._window([self.place[fact["row"]] for pair in pairs for fact in pair])
        written = self.rebuild(rows)
        without = self.rebuild(rows, {fact["row"] for pair in pairs for fact in pair})
        turned = self.rebuild(rows, (), {back["row"]: signs._turned(_written(back)) for _, back in pairs})
        found = {}
        for first, back in pairs:
            if self._holed(written, first, back):
                around = without.span(_span(first)[0], _span(back)[1])
                whole = around.state == sequences.CLOSED and all(self._like(first, key) for key in around.keys)
                if whole and around.opening == Decimal(back["balance"]) or self._joined(turned, first, back):
                    # Taken out, the two leave the ledger whole at the balance the second states: then the first,
                    # which left that balance, came first. A pair inside another is whole at the balance of that.
                    found[first["row"], back["row"]] = whole
        return found

    def _like(self, first, row):
        """Whether a row of the same moment is the first payment tried again: whichever came first, one counts."""
        other = self.rows[self.place[row]]
        return all(other.get(name) == first.get(name) for name in (
            "time", "amount", "sign", "flag", "column", "balance", "number", "counter", "counter_name"))

    def take(self, first, back, out):
        self.taken |= {first["row"], back["row"]}
        if out:
            self.out |= {first["row"], back["row"]}
        else:
            self.turned[back["row"]] = signs._turned(_written(back))

    def _holed(self, written, first, back):
        """Whether the ledger breaks between the two as they are written. A row already read the other way is not."""
        reasons = written.span(_span(first)[0], _span(back)[1]).reasons
        return self.way(back) != _written(back) or "gap" in reasons or "no_order" in reasons

    @staticmethod
    def _joined(turned, first, back):
        """Read the other way, the second follows the first, and both join the rows around them."""
        one, other = turned.proofs[first["row"]], turned.proofs[back["row"]]
        return (one.move is not None and other.move is not None and one.before == Decimal(back["balance"])
                and other.before == Decimal(first["balance"]) and turned.order(first["row"], back["row"]) == "before"
                and not _BLIND & set(turned.span(_span(first)[0], _span(back)[1]).reasons))

    def solve(self, choices):
        """The pairs proved among ``choices``. Retries (paid, back, paid, back, paid) only close when all their
        pairs are read together: the nearest are, those that fail try their next original, and at last each
        row left is tried alone beside the pairs found."""
        found = []

        def keep(pairs, proofs):
            for first, back in pairs:
                if (first["row"], back["row"]) in proofs:
                    self.take(first, back, proofs[first["row"], back["row"]])
                    found.append((first, back))
        for cluster in self._clusters(choices):
            tried, pairs, proofs = set(), [], {}
            for _ in range(ROUNDS):
                pairs, busy = [], set(self.taken)
                for back, firsts in cluster:
                    if back["row"] in busy:
                        continue
                    first = next((fact for fact in firsts if fact["row"] not in busy
                                  and (fact["row"], back["row"]) not in tried), None)
                    if first is not None:
                        pairs.append((first, back))
                        busy.update((first["row"], back["row"]))
                proofs = self.proven(pairs) if pairs else {}
                if len(proofs) == len(pairs):
                    break
                tried.update((first["row"], back["row"]) for first, back in pairs
                             if (first["row"], back["row"]) not in proofs)
            else:
                pairs = [(first, back) for first, back in pairs if (first["row"], back["row"]) in proofs]
                proofs = self.proven(pairs) if pairs else {}
            keep(pairs, proofs)
            for back, firsts in cluster:
                for first in firsts:
                    if back["row"] in self.taken:
                        break
                    if first["row"] not in self.taken:
                        keep([(first, back)], self.proven([(first, back)]))
        return found

    def _clusters(self, choices):
        clusters, last = [], None
        for back, firsts in sorted(choices, key=lambda choice: self.place[choice[0]["row"]]):
            start = min(self.place[fact["row"]] for fact in (back, *firsts))
            if last is None or start - AROUND > last + AROUND:
                clusters.append([])
            clusters[-1].append((back, firsts))
            last = max(last or 0, self.place[back["row"]])
        return clusters

    def whole(self):
        """Whether the ledger leaves nothing out once the pairs are read: twice the amount received between two like
        payments, and left out of the export, reads as one of them taken back."""
        ledger = self.rebuild(self.rows)
        broken = sum(proof.verdict == sequences.NONE or proof.stretch is None for proof in ledger.proofs.values())
        return broken - 1 <= len(ledger.proofs) * BROKEN    # nothing stands before the first row

    def filled(self, first, back):
        """Whether a row of the table nobody could place may be what the ledger misses as the two are written:
        one of a time between them, one without a time beside them, of their amount or twice it, or not read."""
        low, high = sorted((first["row"], back["row"]))
        start, end = _span(first)[0], _span(back)[1]
        amount = Decimal(back["amount"])
        for fact in self.loose:
            if fact["time"]:
                if _span(fact)[0] <= end and _span(fact)[1] >= start:
                    return True
            elif fact["amount"] is None or Decimal(fact["amount"]) in (amount, 2 * amount) or low - 1 <= fact["row"] <= high + 1:
                return True
        # A row the reader kept without any fact is only known by its missing number.
        return ((first["path"], first["header"]) in self.unlocated
                and any(row not in self.numbers.rows[first["path"]] for row in range(low, high + 1)))

    def record(self, first, back, found):
        """What the balances prove of a pair: the second row moved the money back."""
        way = _written(first)
        found.change[self.path, first["row"]] = self._change(first, way)
        found.change[self.path, back["row"]] = -self._change(first, way)
        found.moved[self.path, back["row"]] = signs._turned(way)

    def returns(self, first, back):
        """Whether the second row itself says it is no payment, so that its flag gives way to the balances. A
        column with an agreeing flag never does (D4, item 6)."""
        if back["column"] and back["flag"]:
            return False
        return bool(self.signed(first, back) or back["refund"] or back.get("reversal") or _own_before(back) is not None
                    or _one_party(first, back) and self.numbers.sole(first, back))

    # ------------------------------------------------------------ evidence

    @staticmethod
    def _soon(first, back):
        return (not first.get("midnight") and not back.get("midnight")
                and _span(back)[0] - _span(first)[0] <= WITHIN)

    def lacks(self, first, back):
        """What a proved pair lacks to be a reversal, or None."""
        if not _one_party(first, back):
            return OTHER_PARTY
        if self.signed(first, back) or back.get("marked") or self._soon(first, back) or self.numbers.sole(first, back):
            return None
        return NO_WITNESS

    def rivals(self, first, back):
        """Whether another payment of the amount may be the one taken back: the balance always fits the nearest.
        Two rows that both name the party, or bear one number, leave no doubt."""
        if any(first.get(name) and back.get(name) for name in ("counter", "counter_name")) or (
                first["number"] == back["number"] and not signs.placeholder_number(back["number"])
                or back.get("original_number") and back["original_number"] == first["number"]):
            return False
        reach = DAY if self._soon(first, back) else LONG_AGO
        return any(other is not first and other["row"] not in self.taken and _one_party(other, back)
                   and _party(other) != _party(first) for other in self._payments(back, reach))


def _own_before(fact):
    return _number(fact.get("before_balance"))


def _party(fact):
    return fact.get("counter") or fact.get("counter_name") or ""


def _one_party(first, back):
    return signs._partners({**first, "refund": False}, {**back, "refund": False}, None,
                           lambda fact, first=first["row"]: fact["row"] == first)


class _Numbers:
    """Which rows of a table bear a number on a day; ``rows``: every row of it read at all, copies included."""

    def __init__(self, facts, folded):
        self.borne, self.rows = defaultdict(set), defaultdict(set)
        for path, row in folded:
            self.rows[path].add(row)
        for fact in facts:
            self.rows[fact["path"]].add(fact["row"])
            if fact["number"]:
                self.borne[fact["path"], fact["number"], (fact["time"] or "")[:10]].add(fact["row"])

    def sole(self, first, back):
        """One reliable long number that no other row of those days bears: in many exports it names a batch."""
        return (first["number"] == back["number"] and not signs.placeholder_number(first["number"])
                and signs._own_number(first) and signs._own_number(back)
                and {row for fact in (first, back) for row in self.borne[
                    fact["path"], fact["number"], fact["time"][:10]]} == {first["row"], back["row"]})


def _books(facts, majorities, owing, unlocated, folded, paired):
    """Each own ledger that can be read by the clock, with the rows of its table no ledger holds."""
    ledgers, loose, numbers = defaultdict(list), defaultdict(list), _Numbers(facts, folded)
    for fact in facts:
        if fact["own"] and fact["currency"]:
            ledgers[table_ledger(fact)].append(fact)
        elif fact["sign"] != "0":
            loose[fact["path"]].append(fact)
    for rows in ledgers.values():
        if len({bool(fact.get("utc")) for fact in rows if fact["time"]}) == 1:
            yield _Book(rows, majorities, owing, numbers, loose[rows[0]["path"]], unlocated, paired)


def find(facts, majorities, *, owing=frozenset(), paired=(), unlocated=(), folded=()):
    """The restorations of a table. ``facts``: its rows as ``decide`` reads them, without those of ``folded``
    (copies); ``paired``: rows an earlier step paired."""
    found, pairs = Found(), []
    for book in _books(facts, majorities, owing, unlocated, folded, paired):
        kept = _settle(book, found)
        found.unsigned.update((book.path, fact["row"]) for pair in kept if not book.signed(*pair) for fact in pair)
        pairs += kept
    _keep(pairs, facts, majorities, found, folded)
    return found


def _settle(book, found):
    """The pairs of one ledger; what is proved short of a pair goes to ``found``."""
    choices = book.candidates()
    if not choices:
        return []
    sure = [(back, fit) for back, firsts in choices
            if (fit := [first for first in firsts if not (first["refund"] or back["refund"] or book.lacks(first, back)
                                                          or book.filled(first, back))])]
    proved = book.solve(sure)
    rest = [(back, fit) for back, firsts in choices if back["row"] not in book.taken
            if (fit := [first for first in firsts if first["row"] not in book.taken and not book.filled(first, back)])]
    others = book.solve(rest)
    late = [pair for pair in others if not (pair[0]["refund"] or pair[1]["refund"] or book.lacks(*pair))]
    proved, others = proved + late, [pair for pair in others if pair not in late]
    if any(not book.signed(*pair) for pair in (*proved, *others)) and not book.whole():
        proved = [pair for pair in proved if book.signed(*pair)]
        others = [pair for pair in others if book.signed(*pair)]
    unsure = [pair for pair in proved if book.rivals(*pair)]
    for first, back in proved:
        if (first, back) not in unsure:
            book.record(first, back, found)
    for first, back in (*others, *unsure):
        if book.returns(first, back):
            book.record(first, back, found)
        if not (first["refund"] or back["refund"]):
            _lead(found, first, back, SEVERAL if (first, back) in unsure else book.lacks(first, back))
    return [pair for pair in proved if pair not in unsure]


def _lead(found, first, back, why):
    for fact, other in ((first, back), (back, first)):
        found.leads[fact["path"], fact["row"]] = other["row"], why


def _keep(pairs, facts, majorities, found, folded):
    """Pairs become reversals unless the other party's own ledger, in the same table, books the money too, or the
    table prints one of the two rows more often than the other."""
    prints = Counter((path, first) for (path, _), first in dict(folded).items())
    inside = {(fact["path"], fact["row"]) for pair in pairs for fact in pair}
    booked = defaultdict(list)
    for fact in facts:
        if (fact["own"] and fact["counter"] and fact["time"] and fact["amount"] and fact["status"] != "other"
                and (fact["path"], fact["row"]) not in inside):
            booked[fact["own"], fact["counter"], fact["amount"]].append(fact)
    for first, back in pairs:
        if prints[first["path"], first["row"]] != prints[back["path"], back["row"]]:
            continue
        way = signs._read(first, majorities)
        if any(signs._read(fact, majorities) != way and bool(fact.get("utc")) == bool(first.get("utc"))
               and abs(_span(fact)[0] - _span(first)[0]) <= DAY
               for own in {first["own"], first.get("card")} - {None, ""}
               for fact in booked.get((first["counter"], own, first["amount"]), ())):
            _lead(found, first, back, RECEIVED)
            continue
        for fact, other, role in ((first, back, "reversed"), (back, first, "reversal")):
            found.pairs[fact["path"], fact["row"]] = other["row"]
            found.roles[fact["path"], fact["row"]] = role
