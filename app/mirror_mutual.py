"""Transfers two ledgers both write, each naming the other, counted once where one ledger is whole (``mutual``, v39).

Two account books that each write the other's account, one amount paid out here and received there within
TOLERANCE, are one transfer when nothing else in either book could be its counterpart: over REACH either side as
many payments as receipts stand between the two, each within TOLERANCE of its own in turn and of no other's
(``mirror_pairs._exchangeable``); neither book moves this amount the same way with its other end blank, unclear
or named as the peer; and what went back is booked by both alike.

Two different transfers would look the same only if the payer's book lacked this receipt's payment and the payee's
book this payment's receipt. So the payer's book must be proved by its balances to lack no row up to
``mirror_pairs.WHOLE_REACH`` before the pair, or the payee's up to as long after it; the other may write no
balances, but not balances that prove a gap; and no other row of the case may speak against the pair
(``mirror_doubts``). Of several pairs that could have each other's receipts, folded or not, it is one book that is
whole around them all. No remark is read, and a pair a user told apart is never folded.

Where the clocks let several payments exchange their receipts (v41), each is still one transfer with one of them:
as many of each stand there, and the one book is whole around them all. They fold together under a code of their
own (``mutual_group``). How many they are is then known, never which receipt is whose.

One ledger delivered under several numbers is counted once, though nothing may say that the numbers are one account
(``account_identity.ONCE``). The other book still names whichever number it knows. All its numbers are read as one book
here and in every check (``mirror_relations.one_book``), a posting through all its records; the balances are proved in
the one delivered book the other row names, which must hold the posting itself.

One book's clock may be the time it was written, not the time of the transfer. A receipt more than TOLERANCE after its
payment on the same day, by LATER at most, is one transfer with it (``mutual_later``, v63) where the two are alone: both
write the other's number in full, neither book has another row of the amount that may be the other's for LATER_REACH
either side, in either direction, and both books go on that far. Nor may another row of the amount be a better half of
either, whomever it names (``_Relation._better``): a clearing number, or a card nobody has explained, may stand for the
party. One book must be proved whole here too, the pair's own two rows taken as each other's, late as they are; what else
speaks against a pair does here too, a name that is somebody else's whatever number both write.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta

from . import account_identity, account_keys, counterparty, db, foreground, mirror_doubts, mirror_pairs, mirror_relations, mirror_same_number

# NAMED_RULE: the two books call the holder by names of two people (v60).
RULE, GROUP_RULE, NAMED_RULE, LATER_RULE = "mutual", "mutual_group", "mutual_name", "mutual_later"
LATER, LATER_REACH = timedelta(hours=6), timedelta(days=3)
REACH = timedelta(days=15)
# On so many days, and in so many amounts, two books must meet for a name to part them no more. Not tuned to a case.
DAYS, AMOUNTS = 3, 3


def folds(case_id, classes, settled, apart, serials, withheld=frozenset()):
    """[[(payer row, payee row)]] of the open records this rule proves one transfer each: a list of one pair, or of
    the pairs whose receipts could be exchanged, put side by side in the order of their clocks.

    ``settled``: {record: its counterpart} of what a user or another rule decided; ``apart``: the pairs told
    apart; ``withheld``: records whose balances already speak against their pair."""
    rows = _rows(case_id, classes, settled)
    if not rows:
        return []
    dated = mirror_pairs._precision(case_id, [one for row in rows for one in row["copies"].values()])
    marked = set().union(*classes.reversals) | withheld
    from . import event_resolution
    references = event_resolution.declared_references(case_id, sorted({one for row in rows for one in row["records"]}))
    reach = {row["id"]: mirror_pairs._reach(row, dated) for row in rows if row["clock"] is not None}
    books = defaultdict(_Book)
    for place, row in enumerate(foreground.steps(rows)):
        row["place"] = place
        books[row["self_account"], row["amount"]].add(row)
    names = defaultdict(set)
    for row in rows:
        names[row["self_account"]].add(row["payer_name"] if _paying(row) else row["payee_name"])
    found, around, seen, late = [], {}, set(), []
    for own in list(books.values()):
        for row in foreground.steps(own.rows):
            key = row["payer_account"], row["payee_account"], row["amount"], row["currency"]
            if (row["id"] in settled or key in seen or not _paying(row) or row["payee_account"] == row["self_account"]
                    or (row["payee_account"], row["amount"]) not in books):
                continue
            seen.add(key)
            relation = _Relation(key, books, names, dated, reach)
            found += relation.pairs(settled, apart, marked, references, serials, around)
            late += relation.later(settled, apart, marked, references, serials)
    claims = {"account_claims": classes.ledger_claims[1], "owed": classes.owed, "numbers": classes.one_book}
    doubted = mirror_doubts.doubted(case_id, found, classes, classes.one_book)
    found = [[_delivered(*pair) for pair in group] for group in found if group[0][0]["id"] not in doubted]
    around = {payer["id"]: (payer, payee) for payer, payee in (_delivered(*pair) for pair in around.values())}
    pairs = [pair for group in found for pair in group]
    broken = {payer["id"] for (payer, _), lacking in
              zip(pairs, mirror_pairs._broken(case_id, pairs, dated, classes.unposted, **claims)) if any(lacking)}
    found = [group for group in found if not any(payer["id"] in broken for payer, _ in group)]
    left = {payer["id"] for group in found for payer, _ in group}
    beside = [pair for number, pair in around.items() if number not in left]
    found = mirror_pairs._one_whole(case_id, found, dated, classes.unposted, beside=beside, **claims)
    # Under a name that is somebody else's, only a number both write, or both books whole, tells one transfer; where the
    # receipt comes to what the payment left from, as money sent back does, both books whole alone (v49).
    strange = _strange(case_id, found, references, dated, classes)
    back = {group[0][0]["id"] for group in found if any(mirror_same_number.sent_back(*pair, classes.owed) for pair in group)}
    left = strange | back
    left -= {group[0][0]["id"] for group in mirror_pairs._one_whole(
        case_id, [group for group in found if group[0][0]["id"] in left], dated, classes.unposted, beside=beside, both=True, **claims)}
    # But a number written in full says who is meant, and where the two books meet again and again by it, another name is
    # what the one book calls the other (v60). Only pairs that pass all else count and fold so, each the only one of its
    # days and with nobody else paid the same at that moment, and never the accounts.
    met, renamed = defaultdict(lambda: (set(), set())), []
    for [(payer, payee), *more] in found:
        if (payer["id"] in left & strange - back and not more and _whole(payer["raw_payee_account"]) and _whole(payee["raw_payer_account"])
                and not _another_at_once(payer, payee, books, classes.one_book, dated)):
            renamed.append(payer)
            for seen, one in zip(met[_ends(payer)], (payer["clock"].date(), payer["amount"])):
                seen.add(one)
    for payer in renamed:
        days, amounts = met[_ends(payer)]
        if len(days) >= DAYS and len(amounts) >= AMOUNTS:
            payer["renamed"] = True
            left.discard(payer["id"])
    found = [group for group in found if group[0][0]["id"] not in left]
    taken = {row["id"] for group in found for pair in group for row in pair}
    return found + _booked_later(case_id, [pair for pair in late if taken.isdisjoint(row["id"] for row in pair)], dated, classes, claims)


def _booked_later(case_id, pairs, dated, classes, claims):
    """[[pair]] of these, alone in their two books, that nothing else of the case speaks against."""
    if not pairs:
        return []
    doubted = mirror_doubts.doubted(case_id, [[pair] for pair in pairs], classes, classes.one_book)
    pairs = [_delivered(*pair) for pair in pairs if pair[0]["id"] not in doubted]
    extents = mirror_doubts._extents(case_id, {row["self_account"] for pair in pairs for row in pair})

    def goes_on(payer, payee):
        low, high = mirror_pairs._clamped(payer["clock"], -LATER_REACH), mirror_pairs._clamped(payee["clock"], LATER_REACH)
        return all(extents[row["self_account"]][0] <= low and high <= extents[row["self_account"]][1] for row in (payer, payee))
    pairs = [pair for pair in pairs if goes_on(*pair) and not mirror_same_number.sent_back(*pair, classes.owed)]
    pairs = [pair for pair, lacking in zip(pairs, mirror_pairs._broken(case_id, pairs, dated, classes.unposted, **claims)) if not any(lacking)]
    strange = _strange(case_id, [[pair] for pair in pairs], {}, dated, classes, told_by_number=False)
    pairs = [pair for pair in pairs if pair[0]["id"] not in strange]
    for payer, _ in pairs:
        payer["later"] = True
    # Each has the other's movement in its own book, only not at that time.
    return mirror_pairs._one_whole(case_id, [[pair] for pair in pairs], dated, classes.unposted,
                                   excused={row["id"] for pair in pairs for row in pair}, **claims)


def _another_at_once(payer, payee, books, numbers, dated):
    """Whether the payer's book may pay the same amount to another number about then, or the payee's get it from another,
    whatever name either writes: the name that is not the holder's may be meant for that one. A bare midnight here is a day
    without a time: such a row need not have an opposite one, where ``mirror_pairs._precision`` looks."""
    days = mirror_pairs._Dated(dated)
    days.minute = getattr(dated, "minute", frozenset())
    for own, end in ((payer, "payee_account"), (payee, "payer_account")):
        # The pair stands under the numbers it was delivered with, the rows of the books under each ledger's first.
        for row in books[numbers.get(own["self_account"], own["self_account"]), own["amount"]].about(payer["clock"], payee["clock"]):
            if (_paying(row) != (own is payer) or numbers.get(row[end], row[end]) == numbers.get(own[end], own[end])
                    or row["currency"] not in (None, "", own["currency"])):
                continue
            if row["clock"] is None:
                return True
            if row["trade_time"].time() == time.min:
                days.add(row["id"])
            if any(mirror_pairs._may_meet(row, one, days, mirror_pairs.LONE_REACH) for one in (payer, payee)):
                return True
    return False


def _strange(case_id, groups, references, dated, classes, told_by_number=True):
    """The first payer record ID of each group in which a record names its other end as certainly somebody else than
    the holder of that account, and no number that names one transfer is written by both records (``told_by_number``).

    The holder is whom the account's own book names; where it never says, whom the other books do; and where they do
    not either, whom those records of the book in question do that are in none of these groups: what one book repeats
    does not vouch for it."""
    pairs = [pair for group in groups for pair in group]
    accounts = sorted({row["self_account"] for pair in pairs for row in pair})
    ids = sorted({flow_id for pair in pairs for row in pair for flow_id in classes.of(row["id"])})
    if not accounts:
        return set()
    named, apart = defaultdict(lambda: defaultdict(set)), defaultdict(set)
    # Another copy of a payment speaks for the book it was kept from, not for a book of its own.
    flows, params = mirror_relations.one_book_source(db.case_flows(case_id), [], classes.one_book)
    accounts = sorted({classes.one_book.get(account, account) for account in accounts})
    books = {row["id"]: row["self_account"] for row in db.q_raw(
        f"select id,self_account from {flows} where case_id=? and id in (select unnest(?::bigint[])) and self_account<>''",
        [*params, case_id, sorted(set(classes.kept.values()))])}
    copies = {flow_id: books[kept] for flow_id, kept in classes.kept.items() if flow_id != kept and kept in books}
    side = """select distinct f.{0}_account account,coalesce(c.book,f.self_account) book,trim(f.{0}_name) as written,
                f.id in (select unnest(?::bigint[])) asked
            from {1} f left join (select unnest(?::bigint[]) id,unnest(?::varchar[]) book) c on c.id=f.id
            where f.case_id=? and f.{0}_account in (select unnest(?::varchar[])) and trim(f.{0}_name)<>''"""
    given = [ids, *params, list(copies), list(copies.values()), case_id, accounts]
    for row in (row for end in ("payer", "payee") for row in db.q_raw(side.format(end, flows), given)):
        if counterparty.is_placeholder(row["written"], name=True):
            continue
        named[row["account"]][row["book"]].add(row["written"])
        if not row["asked"]:
            apart[row["account"], row["book"]].add(row["written"])

    def another(name, account, book):
        account, book = (classes.one_book.get(number, number) for number in (account, book))
        said = named[account]
        known = said.get(account) or {
            other for by, names in said.items() if by != book for other in names} or apart[account, book]
        # What stands in brackets is a note, a bank's name there too, and never the holder.
        name, known = account_identity.holder(name)[0], {account_identity.holder(one)[0] for one in known} - {""}
        return bool(name and known) and account_identity.strangers({name}, known) and all(
            _written_apart(name, other) for other in known)

    alone = mirror_same_number._written_once(
        case_id, [pair for pair in pairs if mirror_pairs._plain_serial(pair[0]) is not None], classes)

    def told(payment, receipt):
        if not told_by_number:
            return False
        number = mirror_pairs._plain_serial(payment)
        ours, theirs = (references.get(row["id"]) or {} for row in (payment, receipt))
        return (number is not None and number == mirror_pairs._plain_serial(receipt)
                and payment["id"] in alone and not any(mirror_same_number._only_time(row, dated) for row in (payment, receipt))
                or any(set(values) & set(theirs.get(scope, ())) for scope, values in ours.items()))
    return {group[0][0]["id"] for group in groups if any(
        not told(payment, receipt) and (another(payment["payee_name"], receipt["self_account"], payment["self_account"])
                                        or another(receipt["payer_name"], payment["self_account"], receipt["self_account"]))
        for payment, receipt in group)}


def _written_apart(name, other):
    """Whether more than a slip or two of the pen tells two names apart: more than two characters of the shorter, or
    more than half of it."""
    shorter = min(len(name), len(other))
    differ = shorter - sum((Counter(name) & Counter(other)).values())
    return differ > 2 or 2 * differ > shorter


def rule(group):
    """The code the pairs of one group fold under."""
    first = group[0][0]
    return GROUP_RULE if len(group) > 1 else NAMED_RULE if first.get("renamed") else LATER_RULE if first.get("later") else RULE


def _whole(number):
    """Whether a cell writes a number in full, of a length that names one account."""
    return account_keys.whole_number(number) and len(account_keys.spelling_key(number) or "") >= account_keys.FULL_DIGITS


def _ends(row):
    return frozenset((row["payer_account"], row["payee_account"]))


def _delivered(payment, receipt):
    """The pair as the two books it was delivered in write it, each the one the other row names."""
    def under(row, other):
        named = sorted({one["named"] for one in other["copies"].values()} & row["copies"].keys())
        one = row if row["book"] in named or not named else row["copies"][named[0]]
        return {**row, **one, "self_account": one["book"]}
    return under(payment, receipt), under(receipt, payment)


def _paying(row):
    return row["self_account"] == row["payer_account"]


def _rows(case_id, classes, settled):
    """Every row of either book that moves an amount still open between two books that write each other."""
    source, params = mirror_relations.one_book_source(
        *mirror_relations.comparison_source(classes.books, case_id), classes.one_book)
    found = db.q_raw(f"""with f as materialized (
            select id,payer_account,payee_account,self_account,amount,currency from {source}
            where case_id=? and amount>0 and self_account in (payer_account,payee_account)
        ), relations as (
            select payer_account,payee_account,amount,currency from f
            where payer_account<>payee_account and coalesce(payer_account,'')<>'' and coalesce(payee_account,'')<>''
              and currency in {mirror_pairs._CURRENCIES_SQL} and id not in (select unnest(?::bigint[]))
            group by all having min(self_account)<>max(self_account)
        ), ends as (select payer_account account,amount from relations union select payee_account,amount from relations)
        select f.id from f join ends e on e.account=f.self_account and e.amount=f.amount""",
                     [*params, case_id, sorted(settled)])
    if not found:
        return []
    rows = db.q_raw(f"""select f.id,f.payer_account,f.payee_account,f.self_account,f.payer_name,f.payee_name,f.amount,
            f.currency,f.trade_time,f.trade_time_utc,f.summary,f.trade_no,f.balance,f.raw_payer_account,
            f.raw_payee_account,f.raw_self_account,f.book,f.named,coalesce(f.trade_time_utc,f.trade_time) clock,
            case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis
        from {source} f where f.case_id=? and f.id in (select unnest(?::bigint[]))""",
                    [*params, case_id, [row["id"] for row in found]])
    # A posting is read once, through the record kept for it. Where its records name two counterparts, either book of the
    # two may hold the receipt; and where two books write it with another clock, balance or serial, they are no copies.
    of = defaultdict(list)
    for row in rows:
        row["cls"] = classes.rep(row["id"])
        of[row["cls"]].append(row)
    events = {row["flow_id"] for row in db.q_raw(
        """select distinct flow_id from event_members where case_id=? and status in ('confirmed','conflict')
            and flow_id in (select unnest(?::bigint[]))""", [case_id, sorted({one for kept in of for one in classes.of(kept)})])}
    keys = classes.stable({row["id"] for row in rows})
    order = lambda row: (row["clock"] or datetime.min, keys.get(row["id"], ()), row["id"])  # noqa: E731
    read = []
    for kept, records in foreground.steps(of.items()):
        records.sort(key=lambda row: (row["id"] != kept, *order(row)))
        one, copies = records[0], {}
        for row in records:
            copies.setdefault(row["book"], row)
        one["records"] = classes.of(kept)
        one["stated"] = (one["id"] != kept or len({(row["payer_account"], row["payee_account"]) for row in records}) > 1
                         or not events.isdisjoint(one["records"]) or any(
                             len({row[name] for row in copies.values()} - {None, ""}) > 1 for name in ("clock", "balance", "trade_no")))
        one["copies"] = copies
        read.append(one)
    return sorted(read, key=order)


class _Book:
    """One book's rows of one amount, found by what each writes for its other end."""

    def __init__(self):
        self.rows, self.numbers, self.names, self.nobody, self._open = [], defaultdict(list), defaultdict(list), [], None

    def add(self, row):
        end = "payee" if _paying(row) else "payer"
        account, raw, name = row[end + "_account"], row[f"raw_{end}_account"], row[end + "_name"]
        self.rows.append(row)
        self.numbers[account].append(row)
        self.names[name].append(row)
        if any(account_keys.unusable_identifier(number) or counterparty.is_placeholder(number)
               or account_keys.partial_number(number) for number in (account, raw)):
            self.nobody.append(row)

    def may_name(self, peer, names):
        """The rows whose other end may be the peer: its account, no usable account, or a name its book bears."""
        found = {row["id"]: row for rows in (self.numbers.get(peer, ()), self.nobody, *(
            self.names.get(name, ()) for name in names[peer] if name)) for row in rows}
        return sorted(found.values(), key=lambda row: row["place"])

    def about(self, *clocks):
        """The rows that may stand near one of these times, however they are written, and all without a time. Two rows whose
        clocks are over three days apart never meet (``mirror_pairs._may_meet``: a day each, a time zone, some minutes)."""
        stamp, reach = lambda row: row["clock"] or datetime.min, timedelta(days=3)  # noqa: E731
        first = bisect_left(self.rows, mirror_pairs._clamped(min(clocks), -reach), key=stamp)
        yield from (row for row in self.rows[:bisect_right(self.rows, datetime.min, key=stamp)] if row["clock"] is None)
        yield from (row for row in self.rows[first:bisect_right(self.rows, mirror_pairs._clamped(max(clocks), reach), key=stamp)]
                    if row["clock"] is not None)

    def open(self, settled, reach):
        """The rows without a settled partner, found by time and by serial. Made once: ``settled`` is the same for a whole run."""
        if self._open is None:
            self._open = _Open([row for row in self.rows if settled.get(row["id"]) is None], reach)
        return self._open


class _Open:
    """Open rows of one book and amount: those that pay, and those that receive, by the times they may stand at."""

    def __init__(self, rows, reach):
        # Rows written to the day are kept apart: a search among the others then begins close to the time asked for.
        self.serials, self.timeless, self.spans = defaultdict(list), defaultdict(list), defaultdict(list)
        for row in rows:
            if (number := mirror_pairs._plain_serial(row)) is not None:
                self.serials[_paying(row), number].append(row)
            if row["clock"] is None:
                self.timeless[_paying(row)].append(row)
            else:
                low, high = reach[row["id"]]
                self.spans[_paying(row), high - low > mirror_pairs._MINUTE].append((low, high, row))
        self.found = {}
        for key, spans in self.spans.items():
            spans.sort(key=lambda span: span[0])
            self.found[key] = [span[0] for span in spans], max(high - low for low, high, _ in spans)

    def between(self, paying, low, high):
        """The rows that may stand between the two times; one without a time may stand anywhere."""
        yield from self.timeless[paying]
        for key in ((paying, False), (paying, True)):
            starts, longest = self.found.get(key, ((), timedelta()))
            for at in range(bisect_left(starts, mirror_pairs._clamped(low, -longest)), bisect_right(starts, high)):
                _, end, row = self.spans[key][at]
                if end >= low:
                    yield row


class _Relation:
    """One amount and currency from one book to another, with all that either book writes of that amount."""

    def __init__(self, key, books, names, dated, reach):
        payer, payee, amount, currency = key
        self.dated, self.reach, self.books = dated, reach, (books[payer, amount], books[payee, amount])
        near = [[row for row in books[own, amount].may_name(peer, names) if row["currency"] in (None, "", currency)]
                for own, peer in ((payer, payee), (payee, payer))]
        ours = lambda row: (row["payer_account"], row["payee_account"], row["currency"]) == (payer, payee, currency)  # noqa: E731
        self.sides = tuple([row for row in rows if ours(row)] for rows in near)
        self.back = [row for row in near[1] if _paying(row)], [row for row in near[0] if not _paying(row)]
        self.others = [row for side, rows in enumerate(near) for row in rows if _paying(row) == (not side) and not ours(row)]

    def pairs(self, settled, apart, marked, references, serials, around):
        """The open pairs that nothing in the two books speaks against. ``around`` takes every pair they were read
        among, by its payment."""
        if any(row["clock"] is None for rows in (*self.sides, *self.back, self.others) for row in rows):
            return []
        clocks = [[row["clock"] for row in rows] for rows in self.sides]
        found = {}
        for payment in foreground.steps(self.sides[0]):
            if payment["id"] in settled:
                continue
            low, high = (mirror_pairs._clamped(payment["clock"], delta) for delta in (-REACH, REACH))
            near = lambda rows: [row for row in rows if low <= row["clock"] <= high]
            paid, got = (rows[bisect_left(stamps, low):bisect_right(stamps, high)]
                         for rows, stamps in zip(self.sides, clocks))
            if len(paid) != len(got) or 2 * len(paid) > mirror_pairs.GROUP_LIMIT or near(self.others):
                continue
            pairs, back = list(zip(paid, got)), list(map(near, self.back))
            if (len(back[0]) != len(back[1]) or not all(map(self._meet, *back)) or not all(
                        self._stands(*pair, settled, apart, marked, references) for pair in pairs)):
                continue
            known = [n for n, pair in enumerate(pairs) if settled.keys() & {row["id"] for row in pair}]
            group = [pairs[n] for n in mirror_pairs._exchangeable(pairs, self.reach, apart, known, paid.index(payment))]
            around.update((row["id"], (row, other)) for row, other in pairs)
            if all(serials.against(*pair, "120s") is None and not self._serial_elsewhere(*pair) for pair in group):
                found.setdefault(tuple(row["id"] for pair in group for row in pair), (group, []))[1].append(payment)
        # Each payment reads the days around itself: a group stands where all of its own read the same one.
        return [group for group, read in found.values() if len(read) == len(group)]

    def later(self, settled, apart, marked, references, serials):
        """The open pairs of which the receipt was booked later the same day, each alone for LATER_REACH either side.

        Two books may write one amount to each other thousands of times a day: a payment that is not alone with one other
        row is left by a search in sorted times, and no pair goes through the rows of the relation."""
        moved, clocks = mirror_pairs._clamped, [row["clock"] for row in self.sides[1]]
        after = lambda payment: self.sides[1][bisect_right(clocks, moved(payment["clock"], mirror_pairs.TOLERANCE)):  # noqa: E731
                                              bisect_right(clocks, moved(payment["clock"], LATER))]
        if (any(row["clock"] is None for rows in (*self.sides, *self.back, self.others) for row in rows)
                or not any(map(after, self.sides[0]))):
            return []
        every = {row["id"]: row for rows in (*self.sides, *self.back, self.others) for row in rows}
        starts, ends = (sorted(self.reach[number][end] for number in every) for end in (0, 1))
        # How many rows may stand between two times: all that begin by the later one, less those over before the earlier.
        among, found = lambda low, high: bisect_right(starts, high) - bisect_left(ends, low), []
        for payment in self.sides[0]:
            low = moved(payment["clock"], -LATER_REACH)
            if among(low, moved(payment["clock"], LATER_REACH)) > 2:
                continue  # The span is wider still for any receipt after it.
            for receipt in after(payment):
                if not self._follows(payment, receipt) or settled.keys() & {payment["id"], receipt["id"]}:
                    continue
                around = low, moved(receipt["clock"], LATER_REACH)
                if (among(*around) == 2 and self._between(payment, *around) and self._between(receipt, *around)
                        and not self._better(payment, receipt, settled)
                        and self._stands(payment, receipt, settled, apart, marked, references, meet=self._follows)
                        and all(map(_whole, (payment["raw_payee_account"], receipt["raw_payer_account"])))
                        and serials.against(payment, receipt) is None
                        and not self._serial_elsewhere(payment, receipt)):
                    found.append((payment, receipt))
        return found

    def _between(self, row, low, high):
        """Whether the row may stand between the two times, by all its cell allows."""
        return row["clock"] is None or self.reach[row["id"]][0] <= high and self.reach[row["id"]][1] >= low

    def _better(self, payment, receipt, settled):
        """Whether another open row of the amount may be the other half of either: a payment the receipt may be booked for,
        or a receipt booked for the payment, as late as the two themselves may be; money that came back to the payer
        meanwhile; or one of the pair's bank number at any time."""
        near, moved = mirror_pairs.TOLERANCE, mirror_pairs._clamped
        paid, got = payment["clock"], receipt["clock"]
        numbers = {mirror_pairs._plain_serial(row) for row in (payment, receipt)} - {None}
        spans = ((min(moved(got, -LATER), moved(paid, -near)), moved(got, near)),
                 (moved(paid, -near), max(moved(paid, LATER), moved(got, near))))
        other = lambda row: (row["id"] not in (payment["id"], receipt["id"])  # noqa: E731
                             and row["currency"] in (None, "", payment["currency"]))
        return (any(any(map(other, book.open(settled, self.reach).between(_paying(own), *span)))
                    or any(other(row) for number in numbers for row in book.open(settled, self.reach).serials[_paying(own), number])
                    for own, book, span in zip((payment, receipt), self.books, spans))
                or any(map(other, self.books[0].open(settled, self.reach).between(False, paid, moved(got, near)))))

    def _follows(self, payment, receipt):
        """Whether the receipt was booked over TOLERANCE and at most LATER after the payment, on the same day."""
        return (payment["basis"] == receipt["basis"] and payment["id"] not in self.dated and receipt["id"] not in self.dated
                and payment["trade_time"].date() == receipt["trade_time"].date()
                and mirror_pairs.TOLERANCE < receipt["clock"] - payment["clock"] <= LATER)

    def _serial_elsewhere(self, payment, receipt):
        """Whether the serial of one names another row of the other's side, under whichever number of its ledger
        (``mirror_pairs._Serials`` knows the numbers as delivered only)."""
        serial = lambda row: mirror_pairs._serial(mirror_pairs._own_number(row))  # noqa: E731
        for row, other, side in ((payment, receipt, 1), (receipt, payment, 0)):
            number = serial(row)
            if number is not None and not (number.isdigit() and len(number) < 6):
                same = {one["id"] for one in self.sides[side] if serial(one) == number and self._meet(row, one)}
                if len(same) == 1 and other["id"] not in same:
                    return True
        return False

    def _meet(self, row, other):
        return (row["basis"] == other["basis"] and row["id"] not in self.dated and other["id"] not in self.dated
                and abs(row["clock"] - other["clock"]) <= mirror_pairs.TOLERANCE)

    def _stands(self, payment, receipt, settled, apart, marked, references, meet=None):
        """Whether nothing known of these two speaks against their being one transfer."""
        ids = payment["id"], receipt["id"]
        return ((meet or self._meet)(payment, receipt) and marked.isdisjoint({*payment["records"], *receipt["records"]})
                and all(row["copies"].keys() & {one["named"] for one in other["copies"].values()}
                        for row, other in ((payment, receipt), (receipt, payment))) and frozenset(ids) not in apart
                and settled.get(ids[0], ids[1]) == ids[1] and settled.get(ids[1], ids[0]) == ids[0]
                and not (payment["stated"] or receipt["stated"])
                and mirror_pairs.posting_order(payment, receipt, self.dated) != mirror_pairs.VIOLATES
                and not any(mirror_pairs._numbers_contradict(references, one, other)
                            for one in payment["records"] for other in receipt["records"]))
