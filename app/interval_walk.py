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

    def returns(self, move):
        """Whether as much came back as ``move`` moved: without that no second one leaves the same balance."""
        change = move[1] - move[0]
        return sum(times * abs(after - before) for (before, after), times in self.times().items()
                   if (after > before) != (change > 0)) >= abs(change)


def span(stamp, dated):
    """The day or the minute that a row stamped ``stamp`` writes."""
    first = datetime.combine(stamp.date(), time()) if dated else stamp.replace(second=0, microsecond=0)
    return first, first + (DAY if dated else MINUTE)


def _listing(row):
    """The file a row stands in: a workbook is one, however many sheets it has."""
    sheet = re.fullmatch(r"(|.+/)worksheets/[0-9]{4}", row["member_path"])
    return (row["source_id"], sheet[1]) if sheet else row["member_sha"]


def read(case_id, asked, books=None, *, withheld=frozenset(), query=None):
    """``{key: Interval}`` of ``asked``, ``{(book, currency, utc, first, end)}``. ``books``: ``{book: own numbers}`` where
    a book has several; ``withheld``: flows whose balance is none of the book's."""
    from . import balance_chain, table_amount_sign, table_import
    query = query or db.q_raw
    keys = sorted(asked)
    if not keys:
        return {}
    wanted = [(at, own, *key[1:]) for at, key in enumerate(keys) for own in (books or {}).get(key[0], (key[0],))]
    scope = [list(column) for column in zip(*wanted)]
    # The rows of the days the intervals lie in, and of the nearest days with rows on either side.
    rows = query(f"""with w as materialized (select unnest(?::integer[]) as slot,unnest(?::varchar[]) own,unnest(?::varchar[]) currency,
              unnest(?::boolean[]) utc,unnest(?::timestamp[]) lo,unnest(?::timestamp[]) hi),
            f as materialized (
              select id,self_account own,currency,trade_time_utc is not null utc,coalesce(trade_time_utc,trade_time) stamp,
                  coalesce(trade_time_utc,trade_time)::date as day,amount,balance,payer_account,payee_account from flows
              where case_id=? and trade_time is not null and amount<>0 and self_account in (select unnest(?::varchar[]))),
            days as materialized (select distinct own,currency,utc,day from f),
            near as materialized (
              select w.slot,max(b.day) prior,min(a.day) later from w
                asof left join days b on b.own=w.own and b.currency=w.currency and b.utc=w.utc and w.lo::date>b.day
                asof left join days a on a.own=w.own and a.currency=w.currency and a.utc=w.utc and w.lo::date<a.day
              group by w.slot),
            met as materialized (
              select w.slot,w.lo,w.hi,f.* from (
                select w.*,unnest([w.lo::date,near.prior,near.later]) as day from w join near using (slot)) w
              join f on f.own=w.own and f.currency=w.currency and f.utc=w.utc and f.day=w.day)
        select m.*,r.source_id,r.member_path,i.sha256 member_sha,
            contains(r.details_json,'"{table_amount_sign.BALANCE_ASIDE_FIELD}"') aside,
            json_extract_string(json_extract_string(r.details_json,'$.{table_import.table_structure_reading.DETAIL_FIELD}'),
                                '$.duplicate_support') support
        from met m join flow_sources s on s.case_id=? and s.flow_id=m.id
        join import_source_operations op on op.case_id=s.case_id and op.source_id=s.source_id and op.active
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
        join import_members i on i.case_id=r.case_id and i.source_id=r.source_id and i.member_path=r.member_path
        where r.disposition in ('imported','duplicate')""", [*scope, case_id, sorted(set(scope[1])), case_id])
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
        place = -1 if row["stamp"] < row["lo"] else int(row["stamp"] >= row["hi"])
        (beside[row["slot"], place] if place else inside[row["slot"]]).append(row)

    def stated(found):
        moves = {}
        for row in found:
            if row["move"]:
                moves.setdefault(row["move"], {}).setdefault((_listing(row), row["own"]), set()).add(row["id"])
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
            listed[_listing(row), row["own"], row["change"]].add(row["id"])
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
