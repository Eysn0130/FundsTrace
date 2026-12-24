"""Transfers two ledgers both write, each naming the other, counted once where one ledger is whole (``mutual``, v35).

Two account books that each write the other's account, one amount paid out here and received there within
TOLERANCE, are one transfer when nothing else in either book could be its counterpart: over REACH either side as
many payments as receipts stand between the two, each within TOLERANCE of its own in turn and of no other's
(``mirror_pairs._only_matching``); neither book moves this amount the same way with its other end blank, unclear
or named as the peer; and what went back is booked by both alike.

Two different transfers would look the same only if the payer's book lacked this receipt's payment and the payee's
book this payment's receipt. So the payer's book must be proved by its balances to lack no row up to
``mirror_pairs.WHOLE_REACH`` before the pair, or the payee's up to as long after it; the other may have gaps, or no
balances at all. No remark is read, and a
pair a user told apart is never folded.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, timedelta

from . import account_keys, counterparty, db, mirror_pairs, mirror_relations

RULE = "mutual"
REACH = timedelta(days=15)
# Rows between the two in one window, on one side: past it the window is left to judgment.
WINDOW = 200


def folds(case_id, classes, settled, apart, serials, withheld=frozenset()):
    """[(payer row, payee row)] of the open records this rule proves one transfer.

    ``settled``: {record: its counterpart} of what a user or another rule decided; ``apart``: the pairs told
    apart; ``withheld``: records whose balances already speak against their pair."""
    rows = _rows(case_id, classes, settled)
    if not rows:
        return []
    dated = mirror_pairs._precision(case_id, rows)
    marked = set().union(*classes.reversals) | withheld
    from . import event_resolution
    references = event_resolution.declared_references(case_id, [row["id"] for row in rows])
    reach = {row["id"]: mirror_pairs._reach(row, dated) for row in rows if row["clock"] is not None}
    books = defaultdict(list)
    for row in rows:
        books[row["self_account"], row["amount"]].append(row)
    names = defaultdict(set)
    for row in rows:
        names[row["self_account"]].add(row["payer_name"] if _paying(row) else row["payee_name"])
    found, seen = [], set()
    for own in books.values():
        for row in own:
            key = row["payer_account"], row["payee_account"], row["amount"], row["currency"]
            if (row["id"] in settled or key in seen or not _paying(row) or row["payee_account"] == row["self_account"]
                    or (row["payee_account"], row["amount"]) not in books):
                continue
            seen.add(key)
            found += _Relation(key, books, names, dated, reach).pairs(settled, apart, marked, references, serials)
    return mirror_pairs._one_whole(case_id, found, dated, account_claims=classes.ledger_claims[1])


def _paying(row):
    return row["self_account"] == row["payer_account"]


def _rows(case_id, classes, settled):
    """Every row of either book that moves an amount still open between two books that write each other."""
    source, params = mirror_relations.comparison_source(classes.books, case_id)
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
            f.raw_payee_account,f.raw_self_account,coalesce(f.trade_time_utc,f.trade_time) clock,
            case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis,
            exists (select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                    and m.status in ('confirmed','conflict')) stated
        from {source} f where f.case_id=? and f.id in (select unnest(?::bigint[]))""",
                    [*params, case_id, [row["id"] for row in found]])
    # A payment the user judged one within a book is read once, through the record kept for it.
    rows = [row for row in rows if row["id"] not in classes.kept or classes.kept[row["id"]] == row["id"]]
    keys = classes.stable({row["id"] for row in rows})
    for row in rows:
        row["cls"] = classes.rep(row["id"])
    return sorted(rows, key=lambda row: (row["clock"] or datetime.min, keys.get(row["id"], ()), row["id"]))


class _Relation:
    """One amount and currency from one book to another, with all that either book writes of that amount."""

    def __init__(self, key, books, names, dated, reach):
        self.payer, self.payee, amount, self.currency = key
        self.dated, self.reach = dated, reach
        paid, got = books[self.payer, amount], books[self.payee, amount]
        self.sides = [row for row in paid if self._between(row, self.payer, self.payee)], [
            row for row in got if self._between(row, self.payer, self.payee)]
        ours = {row["id"] for side in self.sides for row in side}
        self.back = [row for row in got if _paying(row) and self._may_name(row, "payee", self.payer, names)], [
            row for row in paid if not _paying(row) and self._may_name(row, "payer", self.payee, names)]
        self.others = [row for row in paid if _paying(row) and row["id"] not in ours
                       and self._may_name(row, "payee", self.payee, names)] + [
                       row for row in got if not _paying(row) and row["id"] not in ours
                       and self._may_name(row, "payer", self.payer, names)]

    def _between(self, row, payer, payee):
        return row["payer_account"] == payer and row["payee_account"] == payee and row["currency"] == self.currency

    def _may_name(self, row, end, peer, names):
        """Whether the row's other end may be the peer: its account, no usable account, or a name its book bears."""
        if row["currency"] not in (None, "", self.currency):
            return False
        account, raw, name = row[end + "_account"], row[f"raw_{end}_account"], row[end + "_name"]
        return (account == peer or any(account_keys.unusable_identifier(number) or counterparty.is_placeholder(number)
                                       or account_keys.partial_number(number) for number in (account, raw))
                or bool(name) and name in names[peer])

    def pairs(self, settled, apart, marked, references, serials):
        if any(row["clock"] is None for rows in (*self.sides, *self.back, self.others) for row in rows):
            return []
        clocks = [[row["clock"] for row in rows] for rows in self.sides]
        found = []
        for payment in self.sides[0]:
            if payment["id"] in settled:
                continue
            low, high = (mirror_pairs._clamped(payment["clock"], delta) for delta in (-REACH, REACH))
            near = lambda rows: [row for row in rows if low <= row["clock"] <= high]
            paid, got = (rows[bisect_left(stamps, low):bisect_right(stamps, high)]
                         for rows, stamps in zip(self.sides, clocks))
            if len(paid) != len(got) or len(paid) > WINDOW or near(self.others):
                continue
            pairs, back = list(zip(paid, got)), list(map(near, self.back))
            if (len(back[0]) != len(back[1]) or not all(map(self._meet, *back)) or not all(
                        self._stands(*pair, settled, apart, marked, references) for pair in pairs)
                    or not mirror_pairs._only_matching(pairs, self.reach)):
                continue
            [receipt] = [other for row, other in pairs if row["id"] == payment["id"]]
            if receipt["id"] not in settled and serials.against(payment, receipt, "120s") is None:
                found.append((payment, receipt))
        return found

    def _meet(self, row, other):
        return (row["basis"] == other["basis"] and row["id"] not in self.dated and other["id"] not in self.dated
                and abs(row["clock"] - other["clock"]) <= mirror_pairs.TOLERANCE)

    def _stands(self, payment, receipt, settled, apart, marked, references):
        """Whether nothing known of these two speaks against their being one transfer."""
        ids = payment["id"], receipt["id"]
        return (self._meet(payment, receipt) and marked.isdisjoint(ids) and frozenset(ids) not in apart
                and settled.get(ids[0], ids[1]) == ids[1] and settled.get(ids[1], ids[0]) == ids[0]
                and not (payment["stated"] or receipt["stated"])
                and mirror_pairs.posting_order(payment, receipt, self.dated) != mirror_pairs.VIOLATES
                and not mirror_pairs._numbers_contradict(references, *ids))
