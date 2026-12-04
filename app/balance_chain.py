"""Balance chain: a running balance read as the post-transaction book balance.

Maintainer ruling D4 (2026-12-04). An ordinary balance column (余额, 交易余额,
账户余额, 联机余额, 交易后余额 and the like) is the post-transaction book balance
of its row wherever ``previous balance ± this row's amount = this row's
balance`` closes. An available balance (可用余额, 可动用余额, 可取余额,
Available Balance ...) never takes part. Each closed segment stands on its own
(D4: each side of a break): its posting order is the physical order (forward)
or the reverse, as a link closing only one way inside that segment shows. A
segment whose links all close both ways proves nothing. The amounts at a break
still count; only the breakpoint is recorded. Row order orders records only
inside one closed segment, never across a break or across segments by clock.

The chain reads deposit-type ledgers (a balance rises with a credit). A
liability ledger (credit card, 贷记卡) runs the other way; until the source
markers for such ledgers exist (F53), callers must not offer its rows.

Stable API, version 2 (other rules call it; extend, do not change it):

``eligible_heading(heading) -> bool``
    Whether a balance column may take part.
``clock(stamp, utc=False) -> (domain, stamp, day_only) | None``
    The one date-only test for import and analysis alike: a wall-clock
    midnight without an offset may be a date only (time_precision.of).
``Entry(balance, movements=(), clock=None)``
    One physical row of one ledger stream: one member, own account and
    currency, kept in physical order, including every data row that did not
    enter as a transaction (pending, unreadable): such a row is a breakpoint
    ``Entry(written balance or None, ())`` so its neighbours compare against
    it, never across it. ``movements`` holds the signed changes the row may
    stand for (``+`` credit, ``-`` debit): one value when the row states amount
    and direction, ``(+a, -a)`` when the direction is open, the cent values an
    over-precise amount may be, ``(0,)`` for a zero row.
``analyse(entries) -> Chain``
    Pure; no I/O. Per physical index: ``order`` ("forward", "reverse" or None:
    the orientation of the row's own segment), ``segment`` (closed segment
    number or None), ``rank`` (1-based posting position there), ``movement``
    (the movement the chain proves for the row, or None; never for a segment's
    first-posted row). One exact link that closes one way only proves its later
    row, as it proves posting order (coordinator ruling 2026-12-04): hidden-row
    coincidence accepted. A filtered export misleads it only when the rows it
    hides net, to the cent, to twice the amount the other way; a written,
    consistent direction is never overturned (D4 step 6), so the chain decides
    only rows nothing else decides. ``breaks`` lists each index ``i`` whose link to
    ``i - 1`` closes in neither direction or crosses the clock (later-posted
    but earlier than a definite clock already seen); it does not depend on any
    orientation. ``proved(i)``: the row lies in a closed segment.
    ``closes(i)``: the row's movement is proved and both its physical
    neighbours lie in its segment (a first-posted row never closes).
``ledger_evidence(case_id, flow_ids) -> {flow_id: evidence}``
    Analysis reading of stored flows from their complete active source
    members, cached per case analysis revision. Every stream flow gets
    ``chain_break`` (the link from its physical predecessor breaks); proved
    ones also ``balance_kind`` "post_book", ``basis`` BASIS and, when every
    occurrence agrees, ``posting_order`` with segment-scoped ``order_scopes``
    (``order_basis`` BASIS). ``event_resolution.ledger_metadata`` merges it
    under declared fields; consumers read that, not this, directly.

Typical calls. Direction step 3 (D4): offer ``(+a, -a)`` for each undecided
row and the written movement elsewhere; a proved ``movement[i]`` gives the
direction, None leaves the row to the decision channel (steps 4–5). Numeric
direction codes (F6): offer ``(+a, -a)`` for every coded row and adopt a code's
meaning for the whole file only when all its proved rows agree. A repaired row
(F23): offer the repaired movement and require ``closes(i)``. A duplicate print
(D3): two equal rows break between them; dropping one must make ``closes``
hold at the other. An over-precise amount (F13): offer both cent values and
adopt ``movement[i]``.
"""
from __future__ import annotations

from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
import hashlib
import json
import threading

POLICY = "balance-chain-v1"
BASIS = "balance_chain"
SOURCE_ROW_KINDS = ("table_record", "archive_record")
DATA_DISPOSITIONS = ("imported", "duplicate", "unresolved", "review", "non_monetary", "cancelled")
_UNAVAILABLE = ("可用", "可动用", "可取", "avail")
_CACHE, _CACHE_LIMIT, _CACHE_LOCK = OrderedDict(), 512, threading.Lock()


def eligible_heading(heading):
    """Whether a balance column may take part; an available balance never does."""
    text = "".join(str(heading or "").split()).casefold()
    return bool(text) and not any(word in text for word in _UNAVAILABLE)


def clock(stamp, utc=False):
    if stamp is None:
        return None
    return ("utc" if utc else "wall", stamp, not utc and stamp.time() == time.min)


@dataclass(frozen=True, slots=True)
class Entry:
    """One physical row: its written balance and the signed movements it may be."""
    balance: Decimal | None
    movements: tuple[Decimal, ...] = ()
    clock: tuple[str, datetime, bool] | None = None


@dataclass(frozen=True, slots=True)
class Chain:
    """What the balances prove about one stream, by physical index (see module)."""
    order: tuple[str | None, ...]
    segment: tuple[int | None, ...]
    rank: tuple[int | None, ...]
    movement: tuple[Decimal | None, ...]
    breaks: tuple[int, ...]

    def proved(self, index):
        return self.segment[index] is not None

    def closes(self, index):
        if self.movement[index] is None:
            return False
        neighbours = [other for other in (index - 1, index + 1) if 0 <= other < len(self.segment)]
        return all(self.segment[other] == self.segment[index] for other in neighbours)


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


def _clock_pieces(entries, posting):
    """Split a posting sequence where a definite clock would run backwards."""
    pieces, current, latest_time, latest_date, domain = [], [], None, None, None
    for index in posting:
        stamp = entries[index].clock
        if stamp is not None and current and (
                domain is not None and stamp[0] != domain
                or latest_date is not None and stamp[1].date() < latest_date
                or not stamp[2] and latest_time is not None and stamp[1] < latest_time):
            pieces.append(current)
            current, latest_time, latest_date, domain = [], None, None, None
        current.append(index)
        if stamp is not None:
            domain = stamp[0]
            latest_date = max(latest_date, stamp[1].date()) if latest_date else stamp[1].date()
            if not stamp[2]:
                latest_time = max(latest_time, stamp[1]) if latest_time else stamp[1]
    pieces.append(current)
    return pieces


def analyse(entries):
    """Prove balance kind, posting order and movements, segment by segment."""
    entries = list(entries)
    count = len(entries)
    forward = [None] + [_closes(entries[i - 1], entries[i]) for i in range(1, count)]
    reverse = [None] + [_closes(entries[i], entries[i - 1]) for i in range(1, count)]
    order, segment, rank, movement = ([None] * count for _ in range(4))
    breaks = {i for i in range(1, count) if forward[i] is None and reverse[i] is None}
    number, start = 0, 0
    for end in range(1, count + 1):
        if end < count and end not in breaks:
            continue
        links = range(start + 1, end)
        one_way = {"forward": {i for i in links if forward[i] is not None and reverse[i] is None},
                   "reverse": {i for i in links if reverse[i] is not None and forward[i] is None}}
        if bool(one_way["forward"]) != bool(one_way["reverse"]):
            way = "forward" if one_way["forward"] else "reverse"
            posting = list(range(start, end)) if way == "forward" else list(range(end - 1, start - 1, -1))
            pieces = _clock_pieces(entries, posting)
            for piece in pieces[1:]:
                breaks.add(max(piece[0], posting[posting.index(piece[0]) - 1]))
            for piece in pieces:
                piece_links = {max(a, b) for a, b in zip(piece, piece[1:])}
                if len(piece) < 2 or not piece_links & one_way[way]:
                    continue
                for position, member in enumerate(piece, 1):
                    order[member], segment[member], rank[member] = way, number, position
                for earlier, later in zip(piece, piece[1:]):
                    link = max(earlier, later)
                    movement[later] = forward[link] if way == "forward" else reverse[link]
                number += 1
        start = end
    return Chain(tuple(order), tuple(segment), tuple(rank), tuple(movement), tuple(sorted(breaks)))


def _scope(*parts):
    return hashlib.sha256(json.dumps([POLICY, *parts], ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), default=str).encode()).hexdigest()


def _balance_heading(mapping_json):
    try:
        mapping = json.loads(mapping_json or "{}")
    except ValueError:
        return None
    return mapping.get("balance") if isinstance(mapping, dict) else None


def _observed(details):
    """The written balance, own account and currency a pending row's source shows."""
    try:
        row = json.loads(details or "{}").get("row") or {}
        balance = row.get("balance")
        return (Decimal(balance) if balance not in (None, "") else None,
                row.get("self_account") or None, row.get("currency") or None, row.get("amount"))
    except (ValueError, TypeError, ArithmeticError, AttributeError):
        return None, None, None, None


def _member(case_id, source_id, member_path):
    """Chain facts of one retained member: {flow_id: [(scope, rank)]}, breaks, streams."""
    from . import db
    rows = db.q_raw("""select r.source_row,r.record_no,r.disposition,f.id flow_id,f.amount,f.balance,f.currency,
            f.payer_account,f.payee_account,f.self_account,coalesce(o.entity_id,f.self_account) own_account,
            f.trade_time,f.trade_time_utc,s.mapping_json,
            case when f.id is null then json_extract_string(r.details_json,'$.source_ledger_evidence') end observed
        from import_records r
        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        left join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        left join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        left join resolved_endpoints o on o.case_id=f.case_id and o.flow_id=f.id and o.role='self'
        left join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id
        where r.case_id=? and r.source_id=? and r.member_path=? and s.row_kind in (select unnest(?::varchar[]))
          and r.disposition in (select unnest(?::varchar[])) and op.active is distinct from false
        order by r.source_row,r.record_no""",
        [case_id, source_id, member_path, list(SOURCE_ROW_KINDS), list(DATA_DISPOSITIONS)])
    if not rows or (heading := _balance_heading(rows[0]["mapping_json"])) is not None and not eligible_heading(heading):
        return {}, set()
    placed, open_rows = [], []
    for row in rows:
        if row["flow_id"] is not None and row["own_account"]:
            own, amount = row["self_account"], row["amount"]
            incoming = row["payee_account"] == own and row["payer_account"] != own
            outgoing = row["payer_account"] == own and row["payee_account"] != own
            movements = () if amount is None else (amount,) if incoming else (-amount,) if outgoing else ()
            placed.append(((row["own_account"], row["currency"] or ""), row,
                           Entry(row["balance"], movements, clock(row["trade_time_utc"] or row["trade_time"],
                                                                 row["trade_time_utc"] is not None))))
        else:
            balance, own, currency, amount = _observed(row["observed"])
            zero = row["disposition"] == "non_monetary" and amount is not None and Decimal(amount) == 0
            open_rows.append((row["source_row"], own, currency, Entry(balance, (Decimal(0),) if zero else ())))
    keys = {key for key, _, _ in placed}
    streams = defaultdict(list)
    for key, row, entry in placed:
        streams[key].append((row["source_row"], row, entry))
    for position, own, currency, entry in open_rows:
        for key in keys:
            if own is None or own == key[0] and (currency is None or currency == key[1]):
                streams[key].append((position, None, entry))
    found, breaks = defaultdict(list), set()
    for key, stream in streams.items():
        stream.sort(key=lambda item: item[0])
        chain = analyse(entry for _, _, entry in stream)
        for index, (_, row, _) in enumerate(stream):
            if row is None:
                continue
            if index in chain.breaks:
                breaks.add(str(row["flow_id"]))
            if chain.segment[index] is not None:
                found[str(row["flow_id"])].append(
                    (_scope(source_id, member_path, *key, chain.order[index], chain.segment[index]), chain.rank[index]))
            else:
                found.setdefault(str(row["flow_id"]), [])
    return {flow_id: (tuple(sorted({scope for scope, _ in items})), frozenset(rank for _, rank in items))
            for flow_id, items in found.items()}, breaks


def _cached_member(case_id, revision, source_id, member_path):
    from . import db
    if revision is None or getattr(db._transaction_state, "depth", 0):
        return _member(case_id, source_id, member_path)
    key = (case_id, revision, source_id, member_path)
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    value = _member(case_id, source_id, member_path)
    with _CACHE_LOCK:
        _CACHE[key] = value
        while len(_CACHE) > _CACHE_LIMIT:
            _CACHE.popitem(last=False)
    return value


def _case_members(case_id, revision):
    """{flow_id: {(source_id, member_path)}} for the case, cached like members."""
    from . import db
    if revision is None or getattr(db._transaction_state, "depth", 0):
        return None
    key = (case_id, revision, None, None)
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    index = defaultdict(set)
    for row in db.q_raw("""select distinct fs.flow_id,fs.source_id,r.member_path from flow_sources fs
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where fs.case_id=?""", [case_id]):
        index[str(row["flow_id"])].add((row["source_id"], row["member_path"]))
    with _CACHE_LOCK:
        _CACHE[key] = index
        while len(_CACHE) > _CACHE_LIMIT:
            _CACHE.popitem(last=False)
    return index


def ledger_evidence(case_id, flow_ids):
    """Chain evidence of stored flows, read from their complete source members.

    A stream is one retained member's own-account, single-currency rows in
    physical order; every active record there takes part (pending ones as
    breakpoints), whatever subset the caller asked about. Results are cached
    per member and case analysis revision outside write transactions.
    """
    from . import db

    ids = sorted({int(value) for value in flow_ids})
    if not ids:
        return {}
    state = db.q_raw("select revision from analysis_state where case_id=?", [case_id])
    revision = state[0]["revision"] if state else None
    wanted = {str(value) for value in ids}
    index = _case_members(case_id, revision)
    if index is None:
        members = {(row["source_id"], row["member_path"]) for row in db.q_raw("""select distinct fs.source_id,r.member_path
            from flow_sources fs
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))""", [case_id, ids])}
    else:
        members = {member for flow_id in wanted for member in index.get(flow_id, ())}
    places, breaks = {}, set()
    for source_id, member_path in sorted(members):
        found, broken = _cached_member(case_id, revision, source_id, member_path)
        for flow_id in wanted & found.keys():
            scopes, ranks = found[flow_id]
            if flow_id in places:
                before = places[flow_id]
                places[flow_id] = (tuple(sorted({*before[0], *scopes})), before[1] | ranks, (*before[2], source_id))
            else:
                places[flow_id] = (scopes, ranks, (source_id,))
        breaks |= broken & wanted
    result = {}
    for flow_id, (scopes, ranks, sources) in places.items():
        base = {"policy": POLICY, "source_ids": sorted(set(sources)), "chain_break": flow_id in breaks}
        if not scopes:
            result[flow_id] = {**base, "balance_kind": "unknown", "posting_order": "", "order_scopes": []}
        elif len(ranks) == 1:
            result[flow_id] = {**base, "balance_kind": "post_book", "basis": BASIS, "posting_order": str(next(iter(ranks))),
                               "order_scopes": list(scopes), "order_basis": BASIS}
        else:
            result[flow_id] = {**base, "balance_kind": "post_book", "basis": BASIS, "posting_order": "", "order_scopes": []}
    return result
