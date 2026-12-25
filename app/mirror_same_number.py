"""Two books that write one transfer under one serial number (v44).

A payment and a receipt of one amount and one written time, each naming the other's account in full, under a serial that
nothing else in the case bears, are one transfer. The balances are no condition: a book's first row has none before it,
and a card's book may write what is owed. They only speak against the pair, where both books are proved to lack a row
there. Not told by a number: two books that each count their own rows, or number whole batches between the two, and, where
a clock writes no seconds, one of several such rows of that minute, or a payment that ends its book beside a receipt that
begins the other, which may be two of one batch. Such pairs are left to the other rules. Read-only; no remark is read.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from . import account_keys, counterparty, db, mirror_doubts, mirror_pairs


def pairs(case_id, rows, dated, classes, open_to, told, references):
    """[(payer row, payee row)] of ``rows`` that one serial number proves one transfer each. ``open_to(row)``: nothing
    known of the record forbids folding it; ``told``: the pairs a user told apart; ``references``: what each record
    declares."""
    sides = defaultdict(lambda: ([], []))
    for row in rows:
        number = _number(row, dated)
        if number is not None and open_to(row) and _names_other(row):
            sides[number][row["self_account"] != row["payer_account"]].append(row)
    found = [(left[0], right[0]) for left, right in sides.values() if len(left) == len(right) == 1
             and _alike(left[0], right[0]) and frozenset((left[0]["id"], right[0]["id"])) not in told
             and not mirror_pairs._numbers_contradict(references, left[0]["id"], right[0]["id"])]
    minute = lambda row: (_relation(row), mirror_pairs._clock(row).replace(second=0, microsecond=0))
    beside = Counter(map(minute, rows))
    found = [pair for pair in found if dated.minute.isdisjoint(row["id"] for row in pair) or beside[minute(pair[0])] == 2]
    if not found:
        return []
    alone, counting = _written_once(case_id, found, classes), _own_counts(case_id, found, classes)
    extents = mirror_doubts._extents(case_id, {row["self_account"] for pair in found for row in pair})
    found = [pair for pair in found if pair[0]["id"] in alone and not _where_books_meet(*pair, dated, extents)
             and (pair[0]["self_account"], pair[1]["self_account"]) not in counting]
    gaps = mirror_pairs._reciprocal_gaps(case_id, found, references, classes)
    broken = mirror_pairs._broken(case_id, found, dated, classes.unposted, account_claims=classes.ledger_claims[1],
                                  owed=classes.owed)
    return [pair for pair, lacking in zip(found, broken) if pair[0]["id"] not in gaps and not all(lacking)]


def _number(row, dated):
    """The record's serial, unless it writes no time of day, or the number is cut short or only the record's time."""
    number = mirror_pairs._plain_serial(row)
    if number is None or row["id"] in dated or account_keys.unusable_identifier(number) or account_keys.partial_number(number):
        return None
    digits = "".join(character for character in number if character.isdigit())
    # From the year, its last two digits, the month, the day or the hour on; with the seconds a cell to the minute leaves out.
    written = [clock.strftime("%Y%m%d%H%M%S%f")[at:] for clock in (row["trade_time"], row["trade_time_utc"]) if clock
               for at in (0, 2, 4, 6, 8)]
    told = len(digits) >= 4 and any(text.startswith(digits) for text in written) or row["id"] in dated.minute and any(
        digits[:-2] == text[:-8] for text in written)
    return None if told else number


def _names_other(row):
    """Whether the record's own cell writes the other end's account in full."""
    number = row["raw_payee_account" if row["self_account"] == row["payer_account"] else "raw_payer_account"]
    return not (account_keys.unusable_identifier(number) or counterparty.is_placeholder(number)
                or account_keys.partial_number(number))


def _relation(row):
    return tuple(row[field] for field in ("payer_account", "payee_account", "amount", "currency", "basis"))


def _alike(payer, payee):
    """One relation, amount, currency and written time. A receipt that comes to the balance its payment left from is
    the payment sent back, written under the payee; where nothing was left, it may as well be all of it in an empty
    account."""
    return (_relation(payer) == _relation(payee) and mirror_pairs._clock(payer) == mirror_pairs._clock(payee)
            and (not payer["balance"] or payee["balance"] is None
                 or payee["balance"] != payer["balance"] + payer["amount"]))


def _written_once(case_id, found, classes):
    """The payer record IDs of the pairs whose number no other record of the case writes, whatever it moves."""
    numbers = {mirror_pairs._plain_serial(payer): payer["id"] for payer, _ in found}
    bearing = defaultdict(set)
    for row in db.q_raw(f"""select id,trim(trade_no) number from {db.case_flows(case_id)}
            where case_id=? and trim(trade_no) in (select unnest(?::varchar[]))""", [case_id, list(numbers)]):
        bearing[row["number"]].add(classes.rep(row["id"]))
    return {flow_id for number, flow_id in numbers.items() if len(bearing[number]) == 2}


def _own_counts(case_id, found, classes):
    """The (payer's book, payee's book) whose numbers say nothing of one transfer. Both write some number on records of
    neither one amount, out and in, nor one time to the second: each numbers its own rows. Or one of them writes a number on
    several payments between the two, one way: it numbers batches. A clock at :00 may be all a coarser cell tells."""
    books = {(payer["self_account"], payee["self_account"]) for payer, payee in found}
    accounts = sorted({account for book in books for account in book})
    written, batches = defaultdict(lambda: defaultdict(set)), defaultdict(set)
    for row in db.q_raw(f"""with n as materialized (
                select id,self_account own,trim(trade_no) number,amount,currency,self_account=payer_account paying,
                       payer_account,payee_account,coalesce(trade_time_utc,trade_time) clock
                from {db.case_flows(case_id)} where case_id=? and self_account in (select unnest(?::varchar[]))
                  and trim(coalesce(trade_no,''))<>''
            ), shared as (select number from n group by 1 having count(distinct own)>1),
               repeated as (select own,payer_account,payee_account,number from n group by all having count(*)>1)
            select n.* from n where number in (select number from shared)
                or (own,payer_account,payee_account,number) in (select (own,payer_account,payee_account,number) from repeated)""",
                        [case_id, accounts]):
        if mirror_pairs._plain_serial({"trade_no": row["number"]}) is None:
            continue
        written[row["number"]][row["own"]].add((row["amount"], row["currency"], row["paying"], row["clock"]))
        if {(row["payer_account"], row["payee_account"]), (row["payee_account"], row["payer_account"])} & books:
            batches[row["own"], row["payer_account"], row["payee_account"], row["number"]].add(classes.rep(row["id"]))
    counting = {ends for (_, payer, payee, _), records in batches.items() if len(records) > 1
                for ends in ((payer, payee), (payee, payer))}
    for by_book in written.values():
        for ours, theirs in books & {(ours, theirs) for ours in by_book for theirs in by_book}:
            moves = {(amount, currency, paying) for amount, currency, paying, _ in by_book[theirs]}
            clocks = {clock for *_, clock in by_book[theirs] if clock and clock.second}
            if not any((amount, currency, not paying) in moves or clock in clocks
                       for amount, currency, paying, clock in by_book[ours]):
                counting.add((ours, theirs))
    return counting


def _where_books_meet(payer, payee, dated, extents):
    """Whether one book ends with the pair and the other begins with it, and a clock writes no seconds: of two payments
    under one number, each may then hold another."""
    if dated.minute.isdisjoint((payer["id"], payee["id"])):
        return False
    clock = mirror_pairs._clock(payer)
    (first, last), (begins, ends) = extents[payer["self_account"]], extents[payee["self_account"]]
    return last <= clock <= begins or ends <= clock <= first
