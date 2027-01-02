"""How often an account made one movement within a day or a minute, read from the balances around it.

A row that writes the day or the minute alone may be the posting another print writes, or a second one of the same
amount that left the same balance after the money came back in between. The rows of that interval tell, whatever text
form their times have (docs/money-contract.md, one payment or two):

- each movement is taken as often as the listing states it that states it most often. One file under one own number is
  one listing, and what an upload repeats is one row;
- taken so, they have to run through in one unbroken walk of balances, from the balance the account reaches the interval
  with to the one it leaves it with. An edge that no earlier or later row shows speaks for nothing.

``walks`` is pure. ``read`` reads the intervals of a case.
"""
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
import json
import re
from typing import NamedTuple

from . import db

DAY, MINUTE = timedelta(days=1), timedelta(minutes=1)
# Records whose original rows one statement reads.
ROWS_AT_ONCE = 16384


def walks(moves, opening=None, closing=None):
    """Whether ``{(balance before, balance after): times}`` can be posted in one unbroken row, from ``opening`` to
    ``closing`` where these are known."""
    lead, step = Counter(), {}

    def root(node):
        while step.setdefault(node, node) != node:
            step[node] = node = step[step[node]]
        return node

    for (before, after), times in moves.items():
        lead[before] += times
        lead[after] -= times
        step[root(before)] = root(after)
    if not lead or len({root(node) for node in lead}) > 1:
        return False
    if not any(lead.values()):
        # It ends where it started, at any balance it passes.
        return {opening, closing} - {None} <= lead.keys() and (None in (opening, closing) or opening == closing)
    first, last = _outer(moves)
    return None not in (first, last) and opening in (None, first) and closing in (None, last)


def _outer(moves):
    """``(first, last)`` balance of the movements of one stretch, None where they do not show one."""
    lead = Counter()
    for (before, after), times in moves.items():
        lead[before] += times
        lead[after] -= times
    return tuple(found[0] if len(found) == 1 and lead[found[0]] * way == 1 else None
                 for way in (1, -1) for found in [[node for node, count in lead.items() if count * way > 0]])


class Interval(NamedTuple):
    """What the listings state between two instants of one book."""
    # {(balance before, balance after): {listing: {flow}}}
    moves: dict
    opening: object
    closing: object
    # A listing states a movement there that no balance places: no walk of it proves anything.
    unread: bool
    # A table that states a row there holds one the import could not read, wherever it belongs.
    torn: bool

    def times(self):
        return {move: max(map(len, listings.values())) for move, listings in self.moves.items()}

    def closes(self, again=None):
        """Whether the movements run through, ``again`` one of them made once more."""
        if self.unread:
            return False
        times = self.times()
        if again is not None:
            times[again] += 1
        return walks(times, self.opening, self.closing)

    def once(self, move):
        """Whether the movements show one posting of ``move``: they run through with it as the listings state it. Where they
        would with one more as well, a listing that states the money coming back has to state it so: exports that each
        leave the return out may leave out a posting too."""
        return move in self.moves and self.closes() and (not self.closes(again=move) or any(
            self.returns(move, listing) for listing in self.moves[move]))

    def one(self, move, pair):
        """Whether the two flows of ``pair``, which state ``move``, are one posting by the balances (``once``). Where one
        listing states both, the movements also must not run through with the two of them: a listing that writes a row
        twice speaks for two."""
        if self.torn or self.unread or move not in self.moves:
            return False
        if not any(flows.issuperset(pair) for flows in self.moves[move].values()):
            return self.once(move)
        times = self.times()
        times[move] = max(len(flows) - flows.issuperset(pair) for flows in self.moves[move].values())
        return walks(times, self.opening, self.closing) and not self.closes()

    def returns(self, move, listing=None):
        """Whether as much came back as ``move`` moved, by all listings or by one: without that no second one leaves the
        same balance."""
        change = move[1] - move[0]
        times = self.times() if listing is None else {other: len(found.get(listing, ())) for other, found in self.moves.items()}
        return sum(many * abs(after - before) for (before, after), many in times.items()
                   if (after > before) != (change > 0)) >= abs(change)


def span(stamp, dated):
    """Half-open day or minute. None is the exclusive end beyond the calendar."""
    first = datetime.combine(stamp.date(), time()) if dated else stamp.replace(second=0, microsecond=0)
    width = DAY if dated else MINUTE
    return first, first + width if first <= datetime.max - width else None


def _listing(row):
    """The file a row stands in: a workbook is one, however many sheets it has."""
    sheet = re.fullmatch(r"(|.+/)worksheets/[0-9]{4}", row["member_path"])
    return (row["source_id"], sheet[1]) if sheet else row["member_sha"]


def read(case_id, asked, books=None, *, withheld=frozenset(), query=None):
    """``{key: Interval}`` of ``asked``, ``{(book, currency, utc, first, end)}``, a book by the number the case reads it as
    (``ledger_book_flows``). ``books``: ``{book: own numbers}`` where
    a book has several; ``withheld``: flows whose balance is none of the book's."""
    from . import account_keys, balance_chain, table_amount_sign, table_import
    query = query or db.q_raw
    keys = sorted(asked, key=lambda key: (*key[:4], key[4] or datetime.max))
    if not keys:
        return {}
    wanted = [(at, own, *key[1:]) for at, key in enumerate(keys) for own in (books or {}).get(key[0], (key[0],))]
    scope = [list(column) for column in zip(*wanted)]
    # The rows of the days the intervals lie in, and of the nearest days with rows on either side. The books may hold most
    # of the case: their days first, then the rows of these days alone.
    owns = sorted(set(scope[1]))
    met = query("""with w as materialized (select unnest(?::integer[]) as slot,unnest(?::varchar[]) own,unnest(?::varchar[]) currency,
              unnest(?::boolean[]) utc,unnest(?::timestamp[]) lo,unnest(?::timestamp[]) hi),
            own as materialized (select id,self_account own from ledger_own_numbers where case_id=? and self_account in (select unnest(?::varchar[]))),
            book as materialized (
              select f.id,o.own,f.currency,f.trade_time_utc is not null utc,coalesce(f.trade_time_utc,f.trade_time)::date as day
              from flows f join own o on o.id=f.id where f.case_id=? and f.trade_time is not null and f.amount<>0),
            days as materialized (select distinct own,currency,utc,day from book),
            near as materialized (
              select w.slot,w.own,w.currency,w.utc,w.lo,w.hi,max(d.day) filter (where d.day<w.lo::date) prior,
                  min(d.day) filter (where d.day>w.lo::date) later
              from w left join days d on d.own=w.own and d.currency=w.currency and d.utc=w.utc group by all),
            wanted as materialized (select * exclude (prior,later),unnest([lo::date,prior,later]) as day from near)
        select b.id,w.slot,w.own,w.lo,w.hi,w.utc from book b join wanted w on w.own=b.own and w.currency=b.currency and w.utc=b.utc and w.day=b.day""",
                [*scope, case_id, owns, case_id])
    facts = {row["id"]: row for row in query("""select id,raw_self_account written,coalesce(trade_time_utc,trade_time) stamp,amount,balance,
              payer_account,payee_account from ledger_book_flows where case_id=? and id in (select unnest(?::bigint[]))""",
                                             [case_id, sorted({row["id"] for row in met})])}
    met = [{**row, **facts[row["id"]]} for row in met if row["id"] in facts]
    found, prints, flows = defaultdict(list), [], sorted({row["id"] for row in met})
    for row in met:
        found[row["id"]].append(row)
        # A table may list one row under an account and its card: each is a listing, whatever number both are read as.
        row["under"] = account_keys.spelling_key(row["written"]) or row["written"]
    for start in range(0, len(flows), ROWS_AT_ONCE):
        # The journal is streamed against the narrow links: on the other side of the join every row's JSON would be held.
        links = query("""select fs.flow_id,fs.source_id,fs.source_row from flow_sources fs
            join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id and op.active
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))""", [case_id, flows[start:start + ROWS_AT_ONCE]])
        prints += query(f"""with links as materialized (
                select unnest(?::bigint[]) flow_id,unnest(?::varchar[]) source_id,unnest(?::bigint[]) source_row)
            select l.flow_id,r.source_id,r.member_path,contains(r.details_json,'"{table_amount_sign.BALANCE_ASIDE_FIELD}"') aside,
                case when r.disposition='duplicate' and contains(r.details_json,'not_adopted') then
                  json_extract_string(json_extract_string(r.details_json,'$.{table_import.table_structure_reading.DETAIL_FIELD}'),
                                      '$.duplicate_support') end support
            from import_records r join links l on r.source_id=l.source_id and r.record_no=l.source_row
            where r.case_id=? and r.source_id in (select unnest(?::varchar[])) and r.disposition in ('imported','duplicate')""",
                        [*([link[name] for link in links] for name in ("flow_id", "source_id", "source_row")), case_id,
                         sorted({link["source_id"] for link in links})])
    digests = {(row["source_id"], row["member_path"]): row["sha256"] for row in query(
        "select source_id,member_path,sha256 from import_members where case_id=? and source_id in (select unnest(?::varchar[]))",
        [case_id, sorted({row["source_id"] for row in prints})])}
    rows = [{**row, **seen, "member_sha": digests.get((row["source_id"], row["member_path"]))} for row in prints for seen in found[row["flow_id"]]]
    sources = sorted({row["source_id"] for row in rows})
    torn_tables = {(row["source_id"], row["member_path"]) for row in query("""select distinct source_id,member_path from import_records
        where case_id=? and disposition='unresolved' and source_id in (select unnest(?::varchar[]))""", [case_id, sources])}
    # Before each row said whether its balance is the running one, only the heading did.
    legacy = {row["source_id"] for row in query("""select source_id,mapping_json,readings_json from import_sources
            where case_id=? and source_id in (select unnest(?::varchar[]))""", [case_id, sources])
              if not table_amount_sign.tells_balances_aside(row["readings_json"])
              and not balance_chain.eligible_heading(balance_chain._balance_heading(row["mapping_json"]) or "")}
    inside, beside = defaultdict(list), defaultdict(list)
    for row in rows:
        balance, amount = row["balance"], row["amount"]
        paid, got = row["payer_account"] == row["own"], row["payee_account"] == row["own"]
        told = not (balance is None or paid == got or row["id"] in withheld or row["aside"] or row["source_id"] in legacy
                    or "balance" in json.loads(row["support"] or "{}").get("not_adopted", ()))
        row["move"] = (balance + amount if paid else balance - amount, balance) if told else None
        row["change"] = 0 if paid == got else -amount if paid else amount
        place = -1 if row["stamp"] < row["lo"] else int(row["hi"] is not None and row["stamp"] >= row["hi"])
        (beside[row["slot"], place] if place else inside[row["slot"]]).append(row)

    def stated(found):
        moves = {}
        for row in found:
            if row["move"]:
                moves.setdefault(row["move"], {}).setdefault((_listing(row), row["under"]), set()).add(row["id"])
        return moves

    def unplaced(found, moves):
        """Whether a listing states more than the balances of all of them place: a row without one repeats a movement
        another listing places where it does not."""
        if all(row["move"] for row in found):
            return False
        placed, listed = Counter(), defaultdict(set)
        for (before, after), listings in moves.items():
            placed[after - before] += max(map(len, listings.values()))
        for row in found:
            listed[_listing(row), row["under"], row["change"]].add(row["id"])
        return any(not change or len(flows) > placed[change] for (*_, change), flows in listed.items())

    def edge(at, place):
        """The balance the rows next to the interval show it to begin or to end with, None where they show none."""
        found = beside[at, place]
        if not found:
            return None
        near = (max if place < 0 else min)(row["stamp"] for row in found)
        day, (first, _) = near.date(), keys[at][3:]
        found = [row for row in found if row["stamp"].date() == day]
        # A row that writes the day alone stands anywhere in it.
        if any(row["stamp"].time() == time.min and not row["utc"] for row in found):
            if day == first.date():
                return None
        else:
            found = [row for row in found if row["stamp"] == near]
        moves = stated(found)
        if unplaced(found, moves):
            return None
        return _outer({move: max(map(len, listings.values())) for move, listings in moves.items()})[place < 0]

    result = {}
    for at, key in enumerate(keys):
        moves = stated(inside[at])
        result[key] = Interval(moves, edge(at, -1), edge(at, 1), unplaced(inside[at], moves),
                               any((row["source_id"], row["member_path"]) in torn_tables for row in inside[at]))
    return result
