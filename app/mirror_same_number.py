"""Two books that write one transfer under one serial number (v44).

A payment and a receipt of one amount and one written time, each naming the other's account in full, under a serial that
nothing else in the case bears, are one transfer. The balances are no condition: a book's first row has none before it,
and a card's book may write what is owed. They only speak against the pair, where one book is proved to lack a row
there and the other may lack one too: two payments under one number, a half of each left in either book. Not told by a
number: two books that each count their own rows, or number whole batches between the two, and, where a clock writes no
seconds, one of several such rows of that minute, or a payment that ends its book beside a receipt that begins the
other, which may be two of one batch. Such pairs are left to the other rules. Read-only; no remark is read.

Money passed on at once bears one number all the way (v72): the paying book took the same sum in under it, or the receiving
book paid it on. Such a row goes the other way in its book and names a third party, so it can be neither half of a second
transfer between the two (``_passed_on``).
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from . import account_keys, counterparty, db, mirror_doubts, mirror_pairs, mirror_relations


def pairs(case_id, rows, dated, classes, open_to, told, references):
    """[(payer row, payee row)] of ``rows`` that one serial number proves one transfer each. ``open_to(row)``: nothing
    known of the record forbids folding it; ``told``: the pairs a user told apart; ``references``: what each record
    declares."""
    if classes.one_book:
        rows = [_one_book(row, classes.one_book) for row in rows]
    sides = defaultdict(lambda: ([], []))
    for row in rows:
        number = _number(row, dated)
        if number is not None and open_to(row) and _names_other(row):
            sides[number, _relation(row)][row["self_account"] != row["payer_account"]].append(row)
    found = [(left[0], right[0]) for left, right in sides.values() if len(left) == len(right) == 1
             and _alike(*classes.listed([(left[0], right[0])])[0], classes.owed) and frozenset((left[0]["id"], right[0]["id"])) not in told
             and not (_only_time(left[0], dated) or _only_time(right[0], dated))
             and not mirror_pairs._numbers_contradict(references, left[0]["id"], right[0]["id"])]
    minute = lambda row: (_relation(row), mirror_pairs._clock(row).replace(second=0, microsecond=0))
    beside = Counter(map(minute, rows))
    found = [pair for pair in found if dated.minute.isdisjoint(row["id"] for row in pair) or beside[minute(pair[0])] == 2]
    if not found:
        return []
    alone, (counting, uneven) = _written_once(case_id, found, classes), _own_counts(case_id, found, classes)
    extents = mirror_doubts._extents(case_id, {row["self_account"] for pair in found for row in pair}, classes.one_book)
    passed = _passed_on(case_id, [pair for pair in found if pair[0]["id"] not in alone], classes)
    unsure = lambda pair: (pair[0]["self_account"], pair[1]["self_account"]) in uneven
    found = [pair for pair in found if pair[0]["id"] in (passed if unsure(pair) else alone | passed) and not _where_books_meet(*pair, dated, extents)
             and (pair[0]["self_account"], pair[1]["self_account"]) not in counting]
    gaps = mirror_pairs._reciprocal_gaps(case_id, found, references, classes)
    broken = mirror_pairs._broken(case_id, classes.listed(found), dated, classes.unposted, owed=classes.owed,
                                  account_claims=classes.ledger_claims[1], strict=True, numbers=classes.one_book)
    # Two transfers leave a row out of each book. Where one is proved to lack a row, only the other proved whole tells
    # the two rows are one; and nothing does where a clock writes no seconds. So it is where the rows of another number of the two
    # books do not come out even: such a half is known to be left there.
    short = [any(lacking) or unsure(pair) for pair, lacking in zip(found, broken)]
    asked = [[pair] for pair, lacks in zip(found, short) if lacks and dated.minute.isdisjoint(row["id"] for row in pair)]
    whole = {payer["id"] for ((payer, _),) in mirror_pairs._one_whole(
        case_id, [classes.listed(group) for group in asked], dated, classes.unposted, owed=classes.owed,
        account_claims=classes.ledger_claims[1], numbers=classes.one_book)}
    return [pair for pair, lacking, lacks in zip(found, broken, short) if pair[0]["id"] not in gaps and not all(lacking)
            and (not lacks or pair[0]["id"] in whole)]


def _one_book(row, numbers):
    """The row with every number of one ledger read as the first of them; ``book`` stays the one it was delivered under."""
    first = lambda number: numbers.get(number, number)
    return {**row, "book": row.get("book") or row["self_account"], "written": [tuple(map(first, ends)) for ends in row.get("written", ())],
            **{end: first(row[end]) for end in ("self_account", "payer_account", "payee_account")}}


def _number(row, dated):
    """The record's serial, unless the record writes no time of day or the number is cut short."""
    number = mirror_pairs._plain_serial(row)
    usable = number is not None and row["id"] not in dated and not (
        account_keys.unusable_identifier(number) or account_keys.partial_number(number))
    return number if usable else None


def _only_time(row, dated):
    """Whether the record's serial only writes its time, be it as Greenwich reads the clock of this country."""
    number = mirror_pairs._plain_serial(row)
    # 2041/3/5 9:07:03 leaves out the noughts that 20410305090703 writes.
    texts = {"".join(filter(str.isdecimal, text)) for text in (number, re.sub(r"(?<!\d)\d(?!\d)", r"0\g<0>", number))}
    clocks = [clock for clock in (row["trade_time"], row["trade_time_utc"]) if clock]
    return any(_tells(digits, clock, row["id"] in dated.minute) for digits in texts for clock in clocks) or any(
        _tells(digits, clock - timedelta(hours=8), row["id"] in dated.minute)
        for digits in texts if len(digits) >= 12 for clock in clocks)


# The date in its three orders or by the day of the year, with the year in four digits or two, or none, and the time alone.
_WRITTEN = ("%Y%m%d%H%M", "%y%m%d%H%M", "%m%d%H%M", "%d%H%M", "%H%M", "%d%m%Y%H%M", "%m%d%Y%H%M", "%d%m%y%H%M", "%m%d%y%H%M",
            "%d%m%H%M", "%Y%j%H%M", "%I%M", "%Y%m%d%I%M", "%y%m%d%I%M", "%m%d%I%M", "%d%m%Y%I%M", "%m%d%Y%I%M")


def _tells(digits, clock, minute):
    """Whether these digits only write this time: in one of the usual orders, cut short or filled up with zeros at either
    end, or as seconds or thousandths since 1970 in any time zone. ``minute``: the cell leaves out the seconds, which the
    digits may write. More digits after a time than zeros are a number of their own."""
    if len(digits) < 4:
        return False
    bare = digits.lstrip("0")
    for form in _WRITTEN:
        text = clock.strftime(form)
        full = text + clock.strftime("%S%f") + "0" * 12
        if full.startswith(digits) or len(bare) >= 4 and full.lstrip("0").startswith(bare):
            return True
        for written, start in ((digits, text), (bare, text.lstrip("0"))):
            rest = written[len(start):]
            if minute and start and written.startswith(start) and len(rest) >= 2 and rest[:2] < "60" and not rest[2:].strip("0"):
                return True
    if digits in (clock.strftime("%H%M%S%Y%m%d"), clock.strftime("%H%M%S%d%m%Y")):
        return True
    if len(bare) not in (9, 10, 12, 13, 15, 16):
        return False
    since = int(bare[:len(bare) - (len(bare) - 9) // 3 * 3])
    apart = since - (since % 60 if minute else 0) - (clock.replace(tzinfo=None) - datetime(1970, 1, 1)) // timedelta(seconds=1)
    return abs(apart) <= 14 * 3600 and apart % 900 == 0


def _names_other(row):
    """Whether the record's own cell writes the other end's account in full."""
    number = row["raw_payee_account" if row["self_account"] == row["payer_account"] else "raw_payer_account"]
    return not (account_keys.unusable_identifier(number) or counterparty.is_placeholder(number)
                or account_keys.partial_number(number))


def _relation(row):
    return tuple(row[field] for field in ("payer_account", "payee_account", "amount", "currency", "basis"))


def _alike(payer, payee, owed):
    """One relation, amount, currency and written time, and not the payment sent back."""
    return (_relation(payer) == _relation(payee) and mirror_pairs._clock(payer) == mirror_pairs._clock(payee)
            and not sent_back(payer, payee, owed))


def sent_back(payer, payee, owed):
    """Whether the receipt comes to the balance its payment left from: the payment sent back, written under the payee.
    Where nothing was left, it may as well be all of it in an empty account. A payment raises the balance of a book that
    states its debt (``owed``: balance_chain.owed_ledgers)."""
    if payer["balance"] is None or payee["balance"] is None:
        return False
    if (payer["self_account"], payer["currency"]) in owed:
        return payee["balance"] == payer["balance"] - payer["amount"]
    return bool(payer["balance"]) and payee["balance"] == payer["balance"] + payer["amount"]


def _written_once(case_id, found, classes):
    """The payer record IDs of the pairs whose number no other record of the case writes, whatever it moves."""
    numbers = {mirror_pairs._plain_serial(payer): payer["id"] for payer, _ in found}
    bearing = defaultdict(set)
    for row in db.q_raw(f"""select id,trim(trade_no) number from {db.case_flows(case_id)}
            where case_id=? and trim(trade_no) in (select unnest(?::varchar[]))""", [case_id, list(numbers)]):
        bearing[row["number"]].add(classes.rep(row["id"]))
    return {flow_id for number, flow_id in numbers.items() if len(bearing[number]) == 2}


def _passed_on(case_id, found, classes):
    """The payer record IDs of the pairs whose number stands besides only on the same sum coming into the paying book, or going
    out of the receiving one: at the same time, from or to a third number written whole, and by the balances with no other row
    between the two; which of them came first the balances alone do not say, and it changes nothing. One such row a book."""
    pairs = {}
    for pair in found:  # A number of two pairs tells nothing.
        number = mirror_pairs._plain_serial(pair[0])
        pairs[number] = None if number in pairs else pair
    first, others = lambda number: classes.one_book.get(number, number), defaultdict(list)
    for row in db.q_raw(f"""select id,trim(trade_no) number,self_account,payer_account,payee_account,amount,currency,balance,trade_time,trade_time_utc
            from {db.case_flows(case_id)} where case_id=? and trim(trade_no) in (select unnest(?::varchar[]))""", [case_id, list(pairs)]):
        if (pair := pairs[row["number"]]) and classes.rep(row["id"]) not in {classes.rep(one["id"]) for one in pair}:
            others[row["number"]].append(row)

    def beside(row, payer, payee):
        """The book the row passes the money through, or None."""
        own, paying = first(row["self_account"]), row["self_account"] == row["payer_account"]
        far = row["payee_account" if paying else "payer_account"]
        one = payee if paying else payer
        if (own != one["self_account"] or row["self_account"] not in (row["payer_account"], row["payee_account"])
                or (row["amount"], row["currency"]) != (one["amount"], one["currency"])
                or (row["trade_time"], row["trade_time_utc"]) != (one["trade_time"], one["trade_time_utc"])
                or account_keys.unusable_identifier(far) or counterparty.is_placeholder(far) or account_keys.partial_number(far)
                or first(far) in (payer["self_account"], payee["self_account"])
                or (own, row["currency"]) in classes.owed or None in (row["balance"], one["balance"])):
            return None
        before, after = (one, row) if paying else (row, one)
        return own if after["balance"] == before["balance"] - row["amount"] else None

    passed = set()
    for number, rows in others.items():
        payer, payee = pairs[number]
        prints = defaultdict(set)
        for row in rows:
            prints[beside(row, payer, payee)].add(classes.rep(row["id"]))
        if None not in prints and all(len(records) == 1 for records in prints.values()):
            passed.add(payer["id"])
    return passed


def _own_counts(case_id, found, classes):
    """The (payer's book, payee's book) whose numbers say nothing of one transfer. Both write some number on records of
    neither one amount, out and in, nor one time to the second: each numbers its own rows. Or one of them writes a number on
    several payments between the two, one way: it numbers batches. A clock at :00 may be all a coarser cell tells.

    One number on several sums in one second is one movement in parts (v72): where each part has its one payment and its one receipt it
    says nothing against the others; where they do not come out even, the two books are given apart, as the second set."""
    books = {(payer["self_account"], payee["self_account"]) for payer, payee in found}
    accounts = sorted({account for book in books for account in book})
    # A row read as another end's book (mirror_cards) keeps the ends it writes: what else is written so is between the two.
    between = defaultdict(set)
    for payer, payee in found:
        for row in (payer, payee):
            for ends in [*row.get("written", ()), (row["payer_account"], row["payee_account"])]:
                between[ends].add((payer["self_account"], payee["self_account"]))
                between[ends[::-1]].add((payee["self_account"], payer["self_account"]))
    written, batches = defaultdict(lambda: defaultdict(set)), defaultdict(dict)
    source, params = mirror_relations.one_book_source(db.case_flows(case_id), [], classes.one_book)
    # One posting in several lists of a book is no number written twice.
    copies = sorted(classes.kept) if classes.one_book else []
    for row in db.q_raw(f"""with n as materialized (
                select id,self_account own,trim(trade_no) number,amount,currency,self_account=payer_account paying,
                       payer_account,payee_account,coalesce(trade_time_utc,trade_time) clock
                from {source} where case_id=? and self_account in (select unnest(?::varchar[]))
                  and trim(coalesce(trade_no,''))<>''
            ), shared as (select number from n group by 1 having count(distinct own)>1),
               repeated as (select own,payer_account,payee_account,number from n where id not in (select unnest(?::bigint[])) group by all having count(*)>1)
            select n.* from n where number in (select number from shared)
                or (own,payer_account,payee_account,number) in (select (own,payer_account,payee_account,number) from repeated)""",
                        [*params, case_id, accounts, copies]):
        if mirror_pairs._plain_serial({"trade_no": row["number"]}) is None:
            continue
        written[row["number"]][row["own"]].add((row["amount"], row["currency"], row["paying"], row["clock"]))
        for ends in between.get((row["payer_account"], row["payee_account"]), ()):
            batches[row["own"], *ends, row["number"]][classes.rep(row["id"])] = row["amount"], row["currency"], row["clock"]
    counting, uneven = set(), set()
    for (own, payer, payee, number), records in batches.items():
        if len(records) < 2:
            continue
        theirs = batches.get((payee if own == payer else payer, payer, payee, number), {})
        clocks = {clock for *_, clock in (*records.values(), *theirs.values())}
        parts, others = Counter(records.values()), Counter(theirs.values())
        if len(clocks) > 1 or not all(clock and clock.second for clock in clocks) or len(parts) < 2:
            counting |= {(payer, payee), (payee, payer)}
        elif parts != others or max(parts.values()) > 1:
            uneven |= {(payer, payee), (payee, payer)}
    for by_book in written.values():
        for ours, theirs in books & {(ours, theirs) for ours in by_book for theirs in by_book}:
            moves = {(amount, currency, paying) for amount, currency, paying, _ in by_book[theirs]}
            clocks = {clock for *_, clock in by_book[theirs] if clock and clock.second}
            if not any((amount, currency, not paying) in moves or clock in clocks
                       for amount, currency, paying, clock in by_book[ours]):
                counting.add((ours, theirs))
    return counting, uneven - counting


def _where_books_meet(payer, payee, dated, extents):
    """Whether one book ends with the pair and the other begins with it, and a clock writes no seconds: of two payments
    under one number, each may then hold another."""
    if dated.minute.isdisjoint((payer["id"], payee["id"])):
        return False
    clock = mirror_pairs._clock(payer)
    (first, last), (begins, ends) = extents[payer["self_account"]], extents[payee["self_account"]]
    return last <= clock <= begins or ends <= clock <= first
