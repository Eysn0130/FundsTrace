"""Balance chain: a running balance read as the post-transaction book balance.

Maintainer ruling D4 (2026-12-04). An ordinary balance column (余额, 交易余额,
账户余额, 联机余额, 交易后余额 and the like) is the post-transaction book balance
of its row wherever ``previous balance ± this row's amount = this row's
balance`` closes. Forward or reverse physical order, whichever closes, is the
posting order. 可用余额 is never used. A link that does not close splits the
chain into segments that each stand on their own; the amounts there are still
counted, only the breakpoint is recorded. Row order orders records only inside
one closed segment, never across a break or across segments by clock.

Stable API (other rules call it; extend, do not change, these signatures):

``eligible_heading(heading) -> bool``
    Whether a balance column may take part (an available balance never does).
``Entry(balance, movements=(), clock=None)``
    One physical row of one ledger stream: one member, own account and
    currency, kept in physical order. ``balance`` is the written balance as a
    Decimal, or None when blank or unreadable. ``movements`` holds the signed
    changes the row may stand for (``+`` credit, ``-`` debit): one value when the
    row states amount and direction, ``(+a, -a)`` when the direction is open,
    the cent values an over-precise amount may be, ``()`` when unknown.
    ``clock`` is ``(domain, stamp, day_only)``: the domain ("wall" or "utc")
    separates incomparable clocks, a day-only stamp (a date, or a midnight
    without an offset) compares by date. Links against the clock do not close.
``analyse(entries) -> Chain``
    Pure; no I/O. ``Chain.order`` is "forward", "reverse" or None (nothing
    proved: no link closes, or links close only forward in one place and only
    in reverse in another). Per physical index: ``segment`` (closed segment
    number or None), ``rank`` (1-based posting position in that segment),
    ``movement`` (the movement the chain proves for the row; the first-posted
    row of a segment has none). ``breaks`` lists each index ``i`` whose link to
    ``i - 1`` does not close. ``proved(i)``: the row lies in a closed segment.
    ``closes(i)``: every physical neighbour link of row ``i`` closes.
``ledger_evidence(case_id, flow_ids) -> {flow_id: evidence}``
    Analysis reading of stored flows, from their complete active source
    streams: ``balance_kind`` "post_book", ``basis`` BASIS and, when every
    occurrence agrees, ``posting_order`` with segment-scoped ``order_scopes``
    (``order_basis`` BASIS). ``event_resolution.ledger_metadata`` merges it
    under declared fields; consumers read that, not this, directly.

Typical calls. Direction step 3 (D4): offer ``(+a, -a)`` for each undecided
row and the written movement elsewhere; a proven ``movement[i]`` gives the
direction, None leaves the row to the decision channel (steps 4–5). Numeric
direction codes (F6): offer ``(+a, -a)`` for every coded row and adopt a
code's meaning for the whole file only when all its proven rows agree. A
repaired row (F23): offer the repaired movement and require ``closes(i)``. A
duplicate print (D3): two equal rows break between them; dropping one must
make ``closes`` hold at the other. An over-precise amount or two non-zero
amount columns (F13): offer the candidate values and adopt ``movement[i]``.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import hashlib
import json

POLICY = "balance-chain-v1"
BASIS = "balance_chain"
SOURCE_ROW_KINDS = ("table_record", "archive_record")


def eligible_heading(heading):
    """Whether a balance column may take part; an available balance never does."""
    text = "".join(str(heading or "").split()).casefold()
    return bool(text) and "可用" not in text and "available" not in text


@dataclass(frozen=True, slots=True)
class Entry:
    """One physical row: its written balance and the signed movements it may be.

    ``clock`` is ``(domain, stamp, day_only)``: the domain separates explicit
    UTC instants from wall clocks, and a day-only stamp compares by date.
    """
    balance: Decimal | None
    movements: tuple[Decimal, ...] = ()
    clock: tuple[str, datetime, bool] | None = None


@dataclass(frozen=True, slots=True)
class Chain:
    """What the balances prove about one stream, by physical index.

    ``order`` is ``forward`` or ``reverse`` (or ``None``: nothing is proved).
    ``segment`` numbers the closed segments a row belongs to, ``rank`` is its
    1-based posting position there, ``movement`` the movement the chain proves
    (a segment's first-posted row has none). ``breaks`` lists each physical
    index ``i`` whose link to row ``i - 1`` does not close.
    """
    order: str | None
    segment: tuple[int | None, ...]
    rank: tuple[int | None, ...]
    movement: tuple[Decimal | None, ...]
    breaks: tuple[int, ...]

    def proved(self, index):
        return self.segment[index] is not None

    def closes(self, index):
        return self.segment[index] is not None and index not in self.breaks and index + 1 not in self.breaks


def _clock_allows(earlier, later):
    if earlier is None or later is None:
        return True
    if earlier[0] != later[0]:
        return False
    if earlier[2] or later[2]:
        return earlier[1].date() <= later[1].date()
    return earlier[1] <= later[1]


def _closes(earlier, later):
    """The movement of ``later`` posted right after ``earlier``, or None."""
    if earlier.balance is None or later.balance is None:
        return None
    change = later.balance - earlier.balance
    if change not in later.movements or not _clock_allows(earlier.clock, later.clock):
        return None
    return change


def analyse(entries):
    """Prove balance kind, posting order and movements of one ledger stream.

    The orientation must be unique: links that close only forward and links
    that close only in reverse cannot both occur. A link closing either way
    (equal amounts of opposite direction) follows the proved orientation.
    """
    entries = list(entries)
    count = len(entries)
    empty = (None,) * count
    forward = [_closes(entries[index - 1], entries[index]) for index in range(1, count)]
    reverse = [_closes(entries[index], entries[index - 1]) for index in range(1, count)]
    forward_only = any(f is not None and r is None for f, r in zip(forward, reverse))
    reverse_only = any(r is not None and f is None for f, r in zip(forward, reverse))
    if forward_only == reverse_only:
        return Chain(None, empty, empty, empty, ())
    order = "forward" if forward_only else "reverse"
    links = forward if forward_only else reverse
    segment, rank, movement = [None] * count, [None] * count, [None] * count
    breaks, start, number = [], 0, 0
    for index in range(1, count + 1):
        if index < count and links[index - 1] is not None:
            continue
        if index - start >= 2:
            members = range(start, index) if forward_only else range(index - 1, start - 1, -1)
            for position, member in enumerate(members, 1):
                segment[member], rank[member] = number, position
            for later in range(start + 1, index):
                movement[later if forward_only else later - 1] = links[later - 1]
            number += 1
        if index < count:
            breaks.append(index)
        start = index
    return Chain(order, tuple(segment), tuple(rank), tuple(movement), tuple(breaks))


def _scope(*parts):
    return hashlib.sha256(json.dumps([POLICY, *parts], ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), default=str).encode()).hexdigest()


def _balance_heading(mapping_json):
    try:
        mapping = json.loads(mapping_json or "{}")
    except ValueError:
        return None
    return mapping.get("balance") if isinstance(mapping, dict) else None


def ledger_evidence(case_id, flow_ids):
    """Chain evidence of stored flows, read from their complete source streams.

    A stream is one retained table member's own-account, single-currency rows
    in physical order; every active record there takes part, whatever subset
    the caller asked about. Returns ``{flow_id: evidence}`` for flows the chain
    proves: ``post_book`` balance kind and, when every occurrence agrees, a
    posting order comparable only within its closed segment's scope.
    """
    from . import db, time_precision

    ids = sorted({int(value) for value in flow_ids})
    if not ids:
        return {}
    rows = db.q_raw("""with wanted as (
            select distinct r.source_id,r.member_path from flow_sources fs
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])))
        select r.source_id,r.member_path,r.source_row,r.record_no,f.id flow_id,f.amount,f.balance,f.currency,
            f.payer_account,f.payee_account,f.self_account,coalesce(o.entity_id,f.self_account) own_account,
            f.trade_time,f.trade_time_utc,s.mapping_json
        from wanted w
        join import_records r on r.case_id=? and r.source_id=w.source_id and r.member_path=w.member_path
        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        left join resolved_endpoints o on o.case_id=f.case_id and o.flow_id=f.id and o.role='self'
        left join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
        where s.row_kind in (select unnest(?::varchar[])) and r.disposition in ('imported','duplicate')
          and op.active is distinct from false
        order by r.source_id,r.member_path,r.source_row,r.record_no""",
        [case_id, ids, case_id, list(SOURCE_ROW_KINDS)])
    streams = defaultdict(list)
    for row in rows:
        heading = _balance_heading(row["mapping_json"])
        if heading is not None and not eligible_heading(heading) or not row["own_account"]:
            continue
        streams[(row["source_id"], row["member_path"], row["own_account"], row["currency"] or "")].append(row)
    dated = time_precision.day_only(case_id, {str(row["flow_id"]): row["trade_time"] for stream in streams.values()
                                              for row in stream if row["trade_time_utc"] is None})
    found = defaultdict(list)
    for key, stream in streams.items():
        entries = []
        for row in stream:
            own, amount = row["self_account"], row["amount"]
            incoming = row["payee_account"] == own and row["payer_account"] != own
            outgoing = row["payer_account"] == own and row["payee_account"] != own
            movements = (amount,) if incoming else (-amount,) if outgoing else ()
            stamp = row["trade_time_utc"] or row["trade_time"]
            clock = None if stamp is None else (
                "utc" if row["trade_time_utc"] is not None else "wall", stamp, str(row["flow_id"]) in dated)
            entries.append(Entry(row["balance"], movements if amount is not None else (), clock))
        chain = analyse(entries)
        for row, segment, rank in zip(stream, chain.segment, chain.rank):
            if segment is not None:
                found[str(row["flow_id"])].append((row["source_id"], _scope(*key, chain.order, segment), rank))
    result = {}
    for flow_id, places in found.items():
        ranks = {rank for _, _, rank in places}
        ordered = len(ranks) == 1
        result[flow_id] = {"policy": POLICY, "balance_kind": "post_book", "basis": BASIS,
                           "posting_order": str(next(iter(ranks))) if ordered else "",
                           "order_scopes": sorted({scope for _, scope, _ in places}) if ordered else [],
                           **({"order_basis": BASIS} if ordered else {}),
                           "source_ids": sorted({source for source, _, _ in places})}
    return result
