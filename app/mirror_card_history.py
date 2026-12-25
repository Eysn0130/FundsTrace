"""Whose card an unknown card is, by every payment that names it (``learn``).

Nothing in the case says whose card C is, but every row that names it, for as long as book B's statement runs, has its own
equal and opposite row in B, which names the paying book back. That says whose the card is and no more: whether two
rows are one transfer is still decided by the rules of pairs (mirror_cards). It is worked out anew on every rebuild from
the rows as they stand, so a later file that contradicts it withdraws it, and the order of imports does not matter.

How much is enough is counted, not felt. A row is evidence when its match is the only one possible: one such movement in
either book within two minutes, B's row naming the other book. An amount counts once, however often it is paid. How
easily that amount would have met a row of B by accident is measured in the case itself: the row is set against B's rows
at _SHIFTS other times, and the share that meets one is its chance (never taken as less than one in the number of
shifts). The chances multiplied, times every (card, book) the case tried, must stay within _WRONG. With no accidental
meeting at all that takes four amounts in a small case and five or six in a large one; round amounts and busy books
need more.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import timedelta
from math import prod

from . import db, mirror_cards, mirror_pairs

_TWO_MINUTES = mirror_pairs.TOLERANCE
# A row written to the minute may stand a minute further off; it explains, and is no evidence.
_WIDE = _TWO_MINUTES + timedelta(minutes=1)
_SHIFTS = [sign * step for sign in (-1, 1) for step in (
    *(timedelta(minutes=4 * n) for n in range(1, 11)), *(timedelta(days=n) for n in range(1, 11)))]
# The chance, over the whole case, that one card is given to a book it is not of.
_WRONG = 1e-6
# A card is asked about while no more than one in this many of its rows is unexplained.
_FEW = 5


class _Times:
    """Rows in order of their clocks."""

    def __init__(self, rows):
        self.rows = sorted(rows, key=lambda row: (row["clock"], row["id"]))
        self.clocks = [row["clock"] for row in self.rows]

    def near(self, clock, reach):
        clamped = mirror_pairs._clamped
        return self.rows[bisect_left(self.clocks, clamped(clock, -reach)):bisect_right(self.clocks, clamped(clock, reach))]


def _candidates(case_id, known, tied):
    """{card: books with a row that may be the other half of one naming it}, of the cards nothing in the case explains, and
    how many (card, book) there are; cards with too few amounts to be decided left out."""
    fewest = next(n for n in range(1, 99) if len(_SHIFTS) ** -n <= _WRONG)
    rows = db.q_raw(f"""with {mirror_cards._MOVES},
            tied as (select unnest(?::varchar[]) card,unnest(?::varchar[]) account),
            named as (select id,own,paying,amount,currency,clock,number from moves
                where regexp_full_match(number,'[0-9]{{16,19}}') and number not in (select unnest(?::varchar[]))
                    and {mirror_cards._KEY.format("other")}=number and other not in (select distinct own from moves)),
            back as (select m.own,m.paying,m.amount,m.currency,m.clock,coalesce(t.account,m.other) names
                from moves m left join tied t on t.card=m.number)
        select n.number card,b.own book,count(distinct n.amount) amounts from back b join named n on b.names=n.own and b.own<>n.own
            and b.amount=n.amount and b.currency=n.currency and b.paying<>n.paying
            and b.clock between n.clock-{mirror_cards._AROUND} and n.clock+{mirror_cards._AROUND}
        group by all""", [*mirror_cards._moves_of(case_id), list(tied), list(tied.values()), sorted(known)])
    rows = [row for row in rows if mirror_cards._is_card(row["card"])]
    enough = {row["card"] for row in rows if row["amounts"] >= fewest}
    books = defaultdict(set)
    for row in rows:
        if row["card"] in enough:
            books[row["card"]].add(row["book"])
    return dict(books), len(rows)


def _read(case_id, books, tied):
    """(rows that name the cards, {(book, amount, currency, paying): _Times} of those books and the naming ones at the
    amounts of the cards, {book: (first, last clock)})."""
    pairs = sorted((card, book) for card, held in books.items() for book in held)
    rows = db.q_raw(f"""with {mirror_cards._MOVES},
            tried as (select unnest(?::varchar[]) card,unnest(?::varchar[]) book),
            named as materialized (select * from moves where number in (select card from tried)),
            wanted as (select distinct t.book own,n.amount,n.currency from named n join tried t on t.card=n.number
                union select distinct own,amount,currency from named)
        select m.id,m.own,m.other,m.number,m.paying,m.amount,m.currency,m.clock,null::timestamp until from moves m
            join wanted w on w.own=m.own and w.amount=m.amount and w.currency=m.currency
        union all select null,own,null,null,null,null,null,min(clock),max(clock) from moves
            where own in (select book from tried) group by own""",
        [*mirror_cards._moves_of(case_id), *map(list, zip(*pairs))])
    spans = {row["own"]: (row["clock"], row["until"]) for row in rows if row["id"] is None}
    rows = [row for row in rows if row["id"] is not None]
    for row in rows:
        row["names"] = tied.get(row["number"], row["other"])
    return rows, spans


def learn(case_id, links, classes, settled, apart, same):
    """({card: account} every payment shows, {card: {account, rows, matched, ids}} one question would settle).

    ``settled``: the records decided before this rule; ``apart`` and ``same``: the pairs of records the user judged two
    and one ({payer or payee: the other}). A pair judged one answers the question about its card, no more than _FEW
    allows; one judged two is a row unexplained."""
    owners = defaultdict(set)
    for card, account in links.pairs():
        owners[card].add(account)
    tied = {card: next(iter(accounts)) for card, accounts in owners.items() if len(accounts) == 1}
    books, tried = _candidates(case_id, links.known, tied)
    if not books:
        return {}, {}
    rows, spans = _read(case_id, books, tied)
    _, paired = classes.reversals
    rows = [row for row in rows if classes.rep(row["id"]) == row["id"] and row["id"] not in paired]
    sides, naming = defaultdict(list), defaultdict(list)
    for row in rows:
        sides[row["own"], row["amount"], row["currency"], row["paying"]].append(row)
        if row["number"] in books:
            naming[row["number"]].append(row)
    sides = {key: _Times(held) for key, held in sides.items()}
    full = {row["id"]: row for row in mirror_cards._read_open(case_id, _details(naming, books, sides))}
    dated = mirror_cards._dated(case_id, list(full.values()))
    history = _History(sides, spans, full, dated, set(settled), apart, same, mirror_cards._Names(links), set(links.known))
    decided, asked = {}, {}
    for card, held in sorted(books.items()):
        found = history.judge(naming[card], sorted(held), tried)
        if found is None:
            continue
        book, count, matched, answered = found
        if matched == count or answered:
            decided[card] = book
        else:
            asked[card] = {"account": book, "rows": count, "matched": matched, "ids": {row["id"] for row in naming[card]}}
    return decided, asked


def _details(naming, books, sides):
    """The records whose names and written precision are asked: those that name a card, and what stands near them."""
    wanted = {}
    for card, rows in naming.items():
        for row in rows:
            wanted[row["id"]] = row["number"], None, False
            for book in books[card]:
                for other in _across(sides, row, book):
                    wanted[other["id"]] = other["number"], None, False
    return wanted


def _across(sides, row, book, reach=_WIDE):
    times = sides.get((book, row["amount"], row["currency"], not row["paying"]))
    return times.near(row["clock"], reach) if times else []


class _History:
    def __init__(self, sides, spans, full, dated, settled, apart, same, strangers, known):
        self.sides, self.spans, self.full, self.dated = sides, spans, full, dated
        self.settled, self.apart, self.same, self.strangers, self.known = settled, apart, same, strangers, known

    def judge(self, rows, books, tried):
        """(book, rows its statement covers, those matched there, whether the user judged one of them one) of the one book
        the card may be of, else None."""
        met = {book: self._matches(rows, book) for book in books}
        found = []
        for book in books:
            here = met[book]
            # A row matched only in another book is another's.
            if any(row["id"] not in here and row["id"] in met[other] for other in books if other != book for row in rows):
                continue
            first, last = self.spans[book]
            covered = [row for row in rows if row["id"] in here or first <= row["clock"] <= last]
            matched = [row for row in covered if row["id"] in here and not self._stranger(row, here[row["id"]])]
            if (len(covered) - len(matched)) * _FEW > len(covered):
                continue
            proof = [row for row in matched if self._alone(row, here[row["id"]])]
            # Whoever else may be the holder is ruled out by as much: what that book matches too says nothing between the two.
            if all(self._chance([row for row in proof if row["id"] not in met.get(other, ())], book) * tried <= _WRONG
                   for other in (None, *books) if other != book):
                answered = any(self.same.get(row["id"]) == here[row["id"]]["id"] for row in matched)
                found.append((book, len(covered), len(matched), answered))
        return found[0] if len(found) == 1 else None

    def _matches(self, rows, book):
        """{row: its own opposite row in the book}, one each: first those that name the row's book back, then those that
        name nobody the case knows."""
        met, taken = {}, set()
        groups = defaultdict(list)
        for row in rows:
            other = self.same.get(row["id"])
            if other is not None:
                near = [one for one in _across(self.sides, row, book) if one["id"] == other]
                if near:
                    met[row["id"]] = near[0]
                    taken.add(other)
            elif row["own"] != book and row["id"] not in self.settled:
                groups[row["own"], row["amount"], row["currency"], row["paying"]].append(row)
        for certain in (True, False):
            for held in groups.values():
                # In time order each takes the earliest left: with one reach for all, no other choice matches more.
                for row in sorted(held, key=lambda one: (one["clock"], one["id"])):
                    if row["id"] in met:
                        continue
                    for other in _across(self.sides, row, book, _TWO_MINUTES if certain else _WIDE):
                        if (other["id"] not in taken and other["id"] not in self.settled and other["id"] not in self.same
                                and frozenset((row["id"], other["id"])) not in self.apart
                                and (other["names"] == row["own"] or not certain and self._nobody(other))):
                            met[row["id"]] = other
                            taken.add(other["id"])
                            break
        return met

    def _nobody(self, row):
        """Whether the row names nobody the case knows as its other end."""
        return not row["names"] or row["names"] not in self.spans and row["number"] not in self.known and (
            not any(key[0] == row["names"] for key in self.sides))

    def _stranger(self, row, other):
        """Whether either row names, for its other end, a person the other's book is certainly not of."""
        one, two = self.full[row["id"]], self.full[other["id"]]
        return any(self.strangers(a["payee_name" if a["self_account"] == a["payer_account"] else "payer_name"], b)
                   for a, b in ((one, two), (two, one)))

    def _alone(self, row, other):
        """Whether the match is evidence: B's row names the book, both clocks are exact on one basis, and neither book
        moved the amount that way again within two minutes of either."""
        one, two = self.full[row["id"]], self.full[other["id"]]
        if (other["names"] != row["own"] or one["basis"] != two["basis"] or not self.dated.isdisjoint((row["id"], other["id"]))
                or abs(row["clock"] - other["clock"]) > _TWO_MINUTES):
            return False
        return all(len(self.sides[each["own"], row["amount"], row["currency"], each["paying"]].near(at["clock"], _TWO_MINUTES)) == 1
                   for each in (row, other) for at in (row, other))

    def _chance(self, proof, book):
        """The chance that all of these met a row of the book by accident, each amount taken once at its likeliest."""
        chances = {}
        for row in proof:
            met = sum(bool(_across(self.sides, {**row, "clock": mirror_pairs._clamped(row["clock"], shift)}, book, _TWO_MINUTES))
                      for shift in _SHIFTS)
            key = row["amount"], row["currency"]
            chances[key] = max(chances.get(key, 0), max(met, 1) / len(_SHIFTS))
        return prod(chances.values())
