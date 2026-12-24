"""Two books that write one transfer under one serial number (v44).

A payment and a receipt of one amount and one written time, each naming the other's account in full, under a serial that
nothing else in the case bears, are one transfer. The balances are no condition: a book's first row has none before it,
and a card's book may write what is owed. They only speak against the pair, where both books are proved to lack a row
there. Not told by a number: two books that each count their own rows, and, where a clock writes no seconds, a payment
that ends its book beside a receipt that begins the other, which may be two of one batch. Such pairs are left to the
other rules. Read-only; no remark is read.
"""
from __future__ import annotations

from collections import defaultdict

from . import account_keys, counterparty, db, mirror_doubts, mirror_pairs


def pairs(case_id, rows, dated, classes, open_to, references):
    """[(payer row, payee row)] of ``rows`` that one serial number proves one transfer each. ``open_to(row)``: nothing
    known of the record forbids folding it; ``references``: what each record declares."""
    sides = defaultdict(lambda: ([], []))
    for row in rows:
        number = _number(row, dated)
        if number is not None and open_to(row) and _names_other(row):
            sides[number][row["self_account"] != row["payer_account"]].append(row)
    found = [(left[0], right[0]) for left, right in sides.values() if len(left) == len(right) == 1
             and _alike(left[0], right[0]) and not mirror_pairs._numbers_contradict(references, left[0]["id"], right[0]["id"])]
    if not found:
        return []
    alone, counting = _written_once(case_id, found, classes), _own_counts(case_id, found)
    extents = mirror_doubts._extents(case_id, {row["self_account"] for pair in found for row in pair})
    found = [pair for pair in found if pair[0]["id"] in alone and not _where_books_meet(*pair, dated, extents)
             and (pair[0]["self_account"], pair[1]["self_account"]) not in counting]
    gaps = mirror_pairs._reciprocal_gaps(case_id, found, references, classes)
    broken = mirror_pairs._broken(case_id, found, dated, classes.unposted, account_claims=classes.ledger_claims[1])
    return [pair for pair, lacking in zip(found, broken) if pair[0]["id"] not in gaps and not all(lacking)]


def _number(row, dated):
    """The record's serial, unless it writes no time of day, or the number is cut short or only the record's time."""
    number = mirror_pairs._plain_serial(row)
    if number is None or row["id"] in dated or account_keys.unusable_identifier(number) or account_keys.partial_number(number):
        return None
    digits = "".join(character for character in number if character.isdigit())
    return None if len(digits) >= 6 and any(clock.strftime("%Y%m%d%H%M%S%f").startswith(digits)
                                            for clock in (row["trade_time"], row["trade_time_utc"]) if clock) else number


def _names_other(row):
    """Whether the record's own cell writes the other end's account in full."""
    number = row["raw_payee_account" if row["self_account"] == row["payer_account"] else "raw_payer_account"]
    return not (account_keys.unusable_identifier(number) or counterparty.is_placeholder(number)
                or account_keys.partial_number(number))


def _alike(payer, payee):
    """One relation, amount, currency and written time. A receipt that comes to the balance its payment left from is
    the payment sent back, written under the payee."""
    same = ("payer_account", "payee_account", "amount", "currency", "basis")
    return (all(payer[field] == payee[field] for field in same) and mirror_pairs._clock(payer) == mirror_pairs._clock(payee)
            and (payer["balance"] is None or payee["balance"] is None
                 or payee["balance"] != payer["balance"] + payer["amount"]))


def _written_once(case_id, found, classes):
    """The payer record IDs of the pairs whose number no other record of the case writes, whatever it moves."""
    numbers = {mirror_pairs._plain_serial(payer): payer["id"] for payer, _ in found}
    bearing = defaultdict(set)
    for row in db.q_raw(f"""select id,trim(trade_no) number from {db.case_flows(case_id)}
            where case_id=? and trim(trade_no) in (select unnest(?::varchar[]))""", [case_id, list(numbers)]):
        bearing[row["number"]].add(classes.rep(row["id"]))
    return {flow_id for number, flow_id in numbers.items() if len(bearing[number]) == 2}


def _own_counts(case_id, found):
    """The (payer's book, payee's book) that write some number both, on records that are no payment and its receipt:
    each then numbers its own rows, and one number in both says nothing."""
    books = {(payer["self_account"], payee["self_account"]) for payer, payee in found}
    accounts = sorted({account for book in books for account in book})
    written = defaultdict(lambda: defaultdict(set))
    for row in db.q_raw(f"""with n as materialized (
                select self_account own,trim(trade_no) number,amount,currency,self_account=payer_account paying
                from {db.case_flows(case_id)} where case_id=? and self_account in (select unnest(?::varchar[]))
                  and trim(coalesce(trade_no,''))<>'' group by all)
            select * from n where number in (select number from n group by 1 having count(distinct own)>1)""",
                        [case_id, accounts]):
        if mirror_pairs._plain_serial({"trade_no": row["number"]}) is not None:
            written[row["number"]][row["own"]].add((row["amount"], row["currency"], row["paying"]))
    return {(ours, theirs) for by_book in written.values() for ours in by_book for theirs in by_book
            if (ours, theirs) in books and not any((amount, currency, not paying) in by_book[theirs]
                                                   for amount, currency, paying in by_book[ours])}


def _where_books_meet(payer, payee, dated, extents):
    """Whether one book ends with the pair and the other begins with it, and a clock writes no seconds: of two payments
    under one number, each may then hold another."""
    if dated.minute.isdisjoint((payer["id"], payee["id"])):
        return False
    clock = mirror_pairs._clock(payer)
    (first, last), (begins, ends) = extents[payer["self_account"]], extents[payee["self_account"]]
    return last <= clock <= begins or ends <= clock <= first
