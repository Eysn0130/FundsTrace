"""What the case's other rows of one amount say against a payment and a receipt being one transfer (v39).

Two books that name each other can each lack the other half of a different transfer, and then the two rows left
look like one. The rows around them tell: a third book writes a movement with one of the two that its own book does
not have; the two books put what went to and fro between them in different orders; an earlier transfer back stands
in one book only, so either row may be its return; the payment came back at once and was made again, or was made
again to another number of the payee's; or the payer's book begins and the payee's ends right beside the pair, where
neither can show the other half. Such a pair waits for judgment. Read-only; no remark is read.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import timedelta

from . import account_identity, account_keys, counterparty, db, mirror_pairs, mirror_relations

# An earlier transfer back that one book lacks is looked for this far before the pair.
BACK_REACH = timedelta(days=31)


def doubted(case_id, groups, classes, lacking={}):
    """The payer record IDs of the groups [(payer row, payee row)] these rows speak against. A group is one pair, or
    pairs whose receipts could be exchanged: what speaks against one of them speaks against all.

    ``lacking``: {payer record: 0 or 1}, the one book of a pair, the payer's or the payee's, known to lack a row where
    the caller has the other proved whole: what the whole one writes and it does not is no doubt then."""
    pairs = [pair for group in groups for pair in group]
    if not pairs:
        return set()
    books, names, joint = _books(case_id, pairs, classes)
    extents = _extents(case_id, {row["self_account"] for pair in pairs for row in pair})
    cards, silences = None, {}
    if lacking:
        from . import mirror_cards
        cards, silences = mirror_cards._Links(case_id), _silences(case_id, groups, lacking)
    found = set()
    for group in groups:
        clocks = [mirror_pairs._clock(row) for pair in group for row in pair]
        around = (_Around(*({**row, "clock": mirror_pairs._clock(row)} for row in pair), books, names, joint,
                          (min(clocks), max(clocks))) for pair in group)
        if any(one.third_book() or (one.writes_more(lacking[one.payer["id"]], cards, *silences[one.payer["id"]]) if one.payer["id"] in lacking else one.out_of_step()) or one.older_return() or one.paid_again()
               or one.other_card() or one.beside_ends(extents) for one in around):
            found.update(payer["id"] for payer, _ in group)
    return found


def _silences(case_id, groups, lacking):
    """{payer record of a pair whose one book lacks a row: (first, last) time a row back in that book may have, None
    without end}. The whole book's missing payment, or receipt, and its return stand on one side of every row that fixes
    its balance. A receipt stands from two minutes before its payment to three days after it."""
    spans = []
    for group in groups:
        clocks = [mirror_pairs._clock(row) for pair in group for row in pair]
        for payer, payee in group:
            if payer["id"] in lacking:
                whole = payer if lacking[payer["id"]] else payee
                later, earlier = ((mirror_pairs.TOLERANCE, mirror_pairs.WHOLE_REACH) if lacking[payer["id"]] else
                                  (mirror_pairs.WHOLE_REACH, mirror_pairs.TOLERANCE))
                # A little further, for clocks that differ.
                earlier, later = earlier + mirror_pairs.TOLERANCE, later + mirror_pairs.TOLERANCE
                spans.append((payer["id"], whole["self_account"], whole["currency"], payer["basis"],
                              mirror_pairs._clamped(min(clocks), -earlier), mirror_pairs._clamped(max(clocks), later), earlier, later))
    if not spans:
        return {}
    ids, accounts, currencies, bases, lows, highs, *_ = map(list, zip(*spans))
    # A day of the whole book is taken as one: its rows may stand in any order (one may give only its day), and whatever
    # the order, movements that do not cancel out fix the balance before and after them. A day that cancels out, has a row
    # without a balance, or a payment written twice, fixes nothing: what is missing may stand on either side of it.
    found = {row["id"]: row for row in db.q_raw(f"""with pair as (select unnest(?::bigint[]) id,unnest(?::varchar[]) account,
                unnest(?::varchar[]) currency,unnest(?::varchar[]) basis,unnest(?::timestamp[]) low,unnest(?::timestamp[]) high),
            written as (select id,self_account account,currency,case when trade_time_utc is not null then 'utc' else 'unqualified' end basis,
                date_trunc('day',trade_time)::timestamp as day,coalesce(trade_time_utc,trade_time)-trade_time shift,balance,
                case when payer_account is not distinct from payee_account then null
                    when self_account=payer_account then -amount when self_account=payee_account then amount end moved
                from {db.case_flows(case_id)} where case_id=? and self_account in (select account from pair) and trade_time is not null),
            fixing as (select account,currency,min(basis) basis,min(day+shift) as "first",max(day+shift)+interval 1 day as "last" from written
                group by account,currency,day having sum(moved)<>0 and count(moved)=count(*) and count(balance)=count(*)
                    and count(distinct basis)=1 and not bool_or(id in (select flow_id from same_side_folds where case_id=?)))
        select p.id,max(f."first") filter (where f."last"<p.low) as "first",min(f."last") filter (where f."first">p.high) as "last"
        from pair p left join fixing f using(account,currency,basis) group by p.id""",
                                                   [ids, accounts, currencies, bases, lows, highs, case_id, case_id])}
    return {one: (found[one]["first"] and mirror_pairs._clamped(found[one]["first"], -earlier),
                  found[one]["last"] and mirror_pairs._clamped(found[one]["last"], later))
            for one, *_, earlier, later in spans}


def _extents(case_id, accounts):
    """{own account: (first, last) time its book writes}."""
    return {row["account"]: (row["first"], row["last"]) for row in db.q_raw(
        f"""select self_account account,min(coalesce(trade_time_utc,trade_time)) as "first",
                max(coalesce(trade_time_utc,trade_time)) as "last" from {db.case_flows(case_id)}
            where case_id=? and self_account in (select unnest(?::varchar[])) group by 1""", [case_id, sorted(accounts)])}


def _books(case_id, pairs, classes):
    """({(account, amount, currency, basis): [row]} of every row written in or naming an account of the pairs,
    {own account: the names its book bears}, the keys under which stands a record of a payment judged one of several).
    ``dated``: the row writes no time of day."""
    source, params = mirror_relations.comparison_source(classes.books, case_id)
    wanted = sorted({(row["self_account"], str(row["amount"]), row["currency"]) for pair in pairs for row in pair})
    accounts, amounts, currencies = map(list, zip(*wanted))
    rows = db.q_raw(f"""with w as (select unnest(?::varchar[]) account,unnest(?::varchar[])::decimal(38,6) amount,
                unnest(?::varchar[]) currency)
        select id,payer_account,payee_account,self_account,payer_name,payee_name,raw_payer_account,raw_payee_account,
               amount,currency,balance,trade_no,
               trade_time,trade_time_utc,summary,coalesce(trade_time_utc,trade_time) clock,
               case when trade_time_utc is not null then 'utc' else 'unqualified' end basis
        from {source} f where case_id=? and trade_time is not null and exists (select 1 from w
            where w.amount=f.amount and w.currency=f.currency
              and w.account in (f.self_account,f.payer_account,f.payee_account))""",
                    [accounts, amounts, currencies, *params, case_id])
    days = mirror_pairs._precision(case_id, rows)
    books, names, joint = defaultdict(list), defaultdict(set), set()
    for row in sorted(rows, key=lambda row: (row["clock"], row["id"])):
        own = row["self_account"]
        names[own].add(row["payer_name"] if own == row["payer_account"] else row["payee_name"])
        row["dated"], row["reach"] = row["id"] in days, mirror_pairs._reach(row, days)
        row["cls"] = classes.rep(row["id"]) if row["id"] in classes.kept or row["id"] in classes.members else None
        for account in {own, row["payer_account"], row["payee_account"]}:
            key = account, row["amount"], row["currency"], row["basis"]
            books[key].append(row)
            if row["cls"] is not None:
                joint.add(key)
    return books, {own: written - {None, ""} for own, written in names.items()}, joint


def _paying(row):
    return row["self_account"] == row["payer_account"]


def _other(row):
    """(account, name) of the end that is not the book's own."""
    return (row["payee_account"], row["payee_name"]) if _paying(row) else (row["payer_account"], row["payer_name"])


def _meet(row, other):
    """Whether the two may be booked at one time, by the times their cells allow."""
    (low, high), (first, last) = row["reach"], other["reach"]
    return max(low, first) - min(high, last) <= mirror_pairs.TOLERANCE


class _Around:
    """The rows of the pair's amount and currency in its two books, and in others that name one of the two."""

    def __init__(self, payer, payee, books, names, joint, span):
        self.payer, self.payee, self.names = payer, payee, names
        self.ends = payer["self_account"], payee["self_account"]
        self.low, self.high = span  # of every record of the pair's group
        keys = [(account, payer["amount"], payer["currency"], payer["basis"]) for account in self.ends]
        self.every = [self._once(books[key]) if key in joint else books.get(key, []) for key in keys]

    def _once(self, rows):
        """The rows with one record of each payment judged one: the pair's own, whichever record was kept, else one
        between the two, else one their books write, else the one kept. Another record of it is no other transfer."""
        chosen = {}
        for row in rows:
            if row["cls"] is not None:
                order = (row["id"] not in (self.payer["id"], self.payee["id"]), not self._between(row),
                         row["self_account"] not in self.ends, row["id"] != row["cls"], row["id"])
                chosen[row["cls"]] = min(chosen.get(row["cls"], order), order)
        return [row for row in rows if row["cls"] is None or chosen[row["cls"]][-1] == row["id"]]

    def _within(self, side, before, after=None):
        rows, clock = self.every[side], lambda row: row["clock"]
        return rows[bisect_left(rows, mirror_pairs._clamped(self.low, -before), key=clock):
                    bisect_right(rows, mirror_pairs._clamped(self.high, before if after is None else after), key=clock)]

    def _own(self, side, before, after=None):
        """The rows this side's own book writes, the pair's own among them."""
        return [row for row in self._within(side, before, after) if row["self_account"] == self.ends[side]]

    def _between(self, row):
        return {row["payer_account"], row["payee_account"]} == set(self.ends)

    def third_book(self):
        """Whether another book writes a movement with one of the two that this one's own book does not have."""
        same = {self._print(row) for row in (self.payer, self.payee)} - {None}
        for side, account in enumerate(self.ends):
            mine = [row for row in self._own(side, mirror_pairs.LONE_REACH + mirror_pairs.TOLERANCE)
                    if row["id"] not in (self.payer["id"], self.payee["id"])]
            for row in self._within(side, mirror_pairs.LONE_REACH):
                # A copy of either row, as when one ledger is written out under each of its cards, tells nothing.
                if row["self_account"] not in (*self.ends, None, "") and self._print(row) not in same and not any(
                        _paying(own) == (row["payer_account"] == account) and _meet(own, row)
                        and self._may_be(own, row["self_account"]) for own in mine):
                    return True
        return False

    @staticmethod
    def _print(row):
        peer = row["payee_account" if _paying(row) else "payer_account"]
        return ((row["clock"], row["balance"], _paying(row),
                 ("no serial", peer) if mirror_pairs._numberless(row["trade_no"]) else row["trade_no"])
                if row["balance"] is not None else None)

    def _may_be(self, row, account):
        """Whether the row's other end may be this account: its number, no usable number, or a name its book bears."""
        number, name = _other(row)
        return (number == account or account_keys.unusable_identifier(number) or counterparty.is_placeholder(number)
                or name in self.names.get(account, ()))

    def writes_more(self, lacking, cards, before, after):
        """Whether the book known to lack a row (0: the payer's, 1: the payee's) writes a movement between the two that the
        whole one does not, or the amount went both ways between the two. Either may write the other by its account or by
        a card that may be its. ``before`` and ``after``: how far off a row back may be the whole one's too (_silences)."""
        reach, whole = mirror_pairs.WHOLE_REACH, 1 - lacking
        few = [row for row in self._own(lacking, reach) if self._writes(row, whole, cards) or self._may_write(row, whole, cards) == "by name"]
        left = [row for row in self._own(whole, reach + mirror_pairs.TOLERANCE) if self._writes(row, lacking, cards)]
        for row in few:
            met = next((one for one in left if _paying(row) != _paying(one) and _meet(row, one)), None)
            if met is None:
                return True
            left.remove(met)
        # Of payments sent back, the missing rows may include one each way, which leave no trace in the balances: once the
        # amount went both ways between the two, one whole book no longer shows which row answers which. A row back that
        # gives no number the case can tie to anybody may be the other's too, unless its name is certainly somebody else's.
        back = [(row, whole) for row in self.every[lacking] if row["self_account"] == self.ends[lacking] and (
                    mirror_pairs._clamped(self.low, -reach) <= row["clock"] <= mirror_pairs._clamped(self.high, reach)
                    or (before is None or row["clock"] >= before) and (after is None or row["clock"] <= after))]
        back += [(row, lacking) for row in self._own(whole, reach)]
        return any(_paying(row) == (row["self_account"] == self.ends[1])
                   and (self._writes(row, other, cards) or self._may_write(row, other, cards)) for row, other in back)

    def _writes(self, row, side, cards):
        """Whether the row's other end is this side's account, or a card that may be its."""
        from . import mirror_cards
        number = _other(row)[0]
        return number == self.ends[side] or self.ends[side] in cards.of(mirror_cards._whole(number))

    def _may_write(self, row, side, cards):
        """Whether the row's other end may be this side's account though it does not give its number: it writes none, or one
        the case ties to nobody, and no name that is certainly another holder's. "by name" where it is the holder's."""
        from . import mirror_cards
        end = "payee" if _paying(row) else "payer"
        number, name = row[f"raw_{end}_account"], row[f"{end}_name"]
        if (counterparty.given(number) and not account_keys.unusable_identifier(number) and not account_keys.partial_number(number)
                and (mirror_cards._whole(number) in cards.known or number in cards.accounts())):
            return False
        held = mirror_cards._holders(cards.holders(self.ends[side]) | self.names.get(self.ends[side], set()))
        if not counterparty.given(name, name=True) or not held:
            return True
        if mirror_cards._unmarked(name) in map(mirror_cards._unmarked, held):
            return "by name"
        return not mirror_cards._strange(name, held)

    def out_of_step(self):
        """Whether the two books write what went to and fro between them in different orders or numbers."""
        ours, theirs = ([row for row in self._own(side, mirror_pairs.WHOLE_REACH) if self._between(row)] for side in (0, 1))
        # A row just past the edge belongs with the other book's row just within it.
        beyond = [[row for row in self._own(side, mirror_pairs.WHOLE_REACH + mirror_pairs.TOLERANCE) if self._between(row)]
                  for side in (0, 1)]
        ids = {row["id"] for row in (*ours, *theirs)}
        ours, theirs = ([row for row in rows if row["id"] in ids or any(
            row["payer_account"] == other["payer_account"] and _meet(row, other) for other in others)]
            for rows, others in ((beyond[0], theirs), (beyond[1], ours)))
        ways = [[row["payer_account"] == self.ends[0] for row in rows] for rows in (ours, theirs)]
        if sorted(ways[0]) != sorted(ways[1]):
            return True
        # Rows of one written time, or with no time of day, may stand in either order.
        loose = any(row["dated"] for row in (*ours, *theirs)) or any(
            row["clock"] == after["clock"] and _paying(row) != _paying(after)
            for rows in (ours, theirs) for row, after in zip(rows, rows[1:]))
        return ways[0] != ways[1] and not loose

    def older_return(self):
        """Whether a transfer back before the pair stands in one of the two books only."""
        back = [[row for row in self._own(side, BACK_REACH, timedelta(0)) if self._between(row)
                 and row["payer_account"] == self.ends[1] and row["clock"] <= self.high] for side in (0, 1)]
        return any(not any(_meet(row, other) for other in back[1 - side])
                   for side in (0, 1) for row in back[side])

    def paid_again(self):
        """Whether the amount came back to the payer at once and left again before the receipt, or the payee got it,
        sent it back and got it again. A row that names somebody else for certain is neither, unless both name the same."""
        near = mirror_pairs.TOLERANCE
        for side, own in ((0, self.payer), (1, self.payee)):
            rows = [row for row in self._own(side, near) if row["id"] != own["id"] and not row["dated"]]
            came, left = [row for row in rows if not _paying(row)], [row for row in rows if _paying(row)]
            if any(came_in["clock"] <= out["clock"] and (own["clock"] <= came_in["clock"] if not side else
                                                         out["clock"] <= own["clock"])
                   and (_other(came_in)[0] == _other(out)[0] or not (self._stranger(came_in) or self._stranger(out)))
                   for came_in in came for out in left):
                return True
        return False

    def _stranger(self, row):
        """Whether the row's other end is, by a complete number and a name, somebody who is neither of the two."""
        number, name = _other(row)
        return (bool(number) and number not in self.ends and not counterparty.is_placeholder(number)
                and not account_keys.unusable_identifier(number) and not account_keys.partial_number(number)
                and account_identity.strangers({name, *self.names.get(number, ())} - {None, ""},
                                               {known for end in self.ends for known in self.names.get(end, ())}))

    def other_card(self):
        """Whether the payer also paid, or the payee also got from, another number under the other's name, and that
        number has no book here that writes the very same."""
        for side in (0, 1):
            account, names = self.ends[1 - side], self.names.get(self.ends[1 - side], ())
            also = [row for row in self._own(side, mirror_pairs.LONE_REACH) if _paying(row) == (not side)
                    and _other(row)[0] != account and _other(row)[1] in names]
            for row in also:
                own = [other for other in self._within(side, mirror_pairs.LONE_REACH + mirror_pairs.TOLERANCE)
                       if other["self_account"] == _other(row)[0] and _paying(other) != _paying(row)
                       and self._may_be(other, self.ends[side]) and _meet(row, other)]
                if len(own) != 1 or any(_meet(another, own[0]) for another in also
                                        if another is not row and _other(another)[0] == _other(row)[0]):
                    return True
        return False

    def beside_ends(self, extents):
        """Whether the payer's book begins right before the pair and the payee's ends right after it."""
        first, last = extents[self.ends[0]][0], extents[self.ends[1]][1]
        return (first >= mirror_pairs._clamped(self.low, -mirror_pairs.LONE_REACH)
                and last <= mirror_pairs._clamped(self.high, mirror_pairs.LONE_REACH))
