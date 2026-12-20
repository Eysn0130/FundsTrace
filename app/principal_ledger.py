"""Read complete account intervals, independently of graph/display filters.

Coverage and no-credit conditions require retained source evidence, not client
assertions or matching balances. Only own observations carry the account balance.
Matched cancellation journals cannot reconstruct historical availability: fail
closed until that history is supplied, rather than reading effective_flows.
"""
from datetime import datetime, time
from decimal import Decimal, localcontext
from itertools import groupby, pairwise
import json

from . import db, time_precision, transaction_time

MAX_LEDGER_ROWS = 100_000
MAX_WITNESS_CELLS = 500_000
POLICY = "source-evidence-book-ledger-v5"
EVIDENCE_LIMITATIONS = ("ledger_coverage_unknown", "credit_availability_unknown", "funds_availability_unknown")
UNKNOWN_CURRENCIES = ("", "unknown", "未知", "未知币种", "n/a", "none", "null", "nan")
# Parameters: start, end, start, start. An unqualified midnight on the start
# day may be a date-only entry posted inside the interval; callers that can
# read its source evidence drop the ones proved to be a time of day.
_WINDOW = """(coalesce(f.trade_time_utc,f.trade_time) between ? and ? or coalesce(f.trade_time_utc,f.trade_time) is null
            or (f.trade_time_utc is null and f.trade_time=date_trunc('day',f.trade_time)
                and f.trade_time>=date_trunc('day',?::timestamp) and f.trade_time<?))"""


def units(value):
    with localcontext() as ctx:
        ctx.prec = 50
        amount = Decimal(value)
        scaled = amount * 100
        if not amount.is_finite() or amount < 0 or scaled != scaled.to_integral_value():
            raise ValueError("金额须为非负、精确至分的十进制字符串")
        return int(scaled)


def money(value):
    return f"{value // 100}.{value % 100:02d}"


def _metadata(case_id, ids):
    from . import event_resolution
    return event_resolution.ledger_metadata(case_id, ids)


def unresolved_currency_bases():
    """The same missing currency evidence applies to posted and pending source rows."""
    from .table_import import BLANK_CURRENCY_CNY_BASIS, DEFAULT_CNY_BASIS, UNBOUND_CURRENCY_BASIS
    return ("来源币种未明确，按原始记录保留", DEFAULT_CNY_BASIS, BLANK_CURRENCY_CNY_BASIS, UNBOUND_CURRENCY_BASIS)


def source_currency_gaps(case_id, account, ids=(), *, start=None, end=None, amount=None):
    """Read currency gaps from active source links, including historical tables."""
    return _currency_rows(case_id, account, ids, start, end, amount)


def other_currency_postings(case_id, account, currency, start, end, amount=None):
    """When a selected posting lacks its unit, check the books the default would exclude."""
    return _currency_rows(case_id, account, (), start, end, amount, other_than=currency)


def _currency_rows(case_id, account, ids, start, end, amount, *, other_than=None):
    """Both readings use the same original numbers, clock precision and cross-book skew."""
    from . import ledger_navigation
    ids = list(ids)
    has_window = start is not None
    zoned = has_window and start.tzinfo is not None
    if zoned:
        start, end = (transaction_time.utc_bound(value) for value in (start, end))
    # Historical ordinary tables may retain a CNY default without registering
    # identity evidence. The operation and journal determine live support.
    # An unqualified midnight can represent a date-only posting after start.
    # A counterparty's statement may be the only one that describes a
    # competing transfer. Use all direct numbers for exclusion only. No
    # such row becomes an observation of this book or contributes a balance.
    accounts = {account} if account else set()
    card_ids = []
    if has_window:
        accounts.update(ledger_navigation.competing_accounts(case_id)[account])
        accounts.update(ledger_navigation.ledger_numbers(case_id, [account]).get(account, ()))
        card_ids = ledger_navigation.card_competitors(case_id, account)
    skew = ledger_navigation._SKEW
    low = ledger_navigation._shift(start, -skew) if has_window else None
    high = ledger_navigation._shift(end, skew) if has_window else None
    scan_start = low.replace(second=0, microsecond=0) if has_window else None
    if other_than is None:
        source = """flows f
            join flow_sources fs on fs.case_id=f.case_id and fs.flow_id=f.id
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            left join import_source_operations op on op.case_id=r.case_id and op.source_id=r.source_id"""
        condition = """op.active is distinct from false and r.disposition in ('imported','duplicate')
            and json_extract_string(r.details_json,'$.currency_basis') in (select unnest(?::varchar[]))"""
        unit = list(unresolved_currency_bases())
    else:
        source = f"{db.case_source_flows(case_id)} f"
        condition = "f.currency is distinct from ? and f.payer_account is distinct from f.payee_account"
        unit = other_than
    gaps = db.q_raw(f"""with names as (select unnest(?::varchar[]) a)
        select distinct f.id::varchar id, coalesce(f.trade_time_utc,f.trade_time) stamp,
               coalesce(f.self_account=? or s.entity_id=?,false) own_book,
               case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis
        from {source}
        left join resolved_endpoints s on s.case_id=f.case_id and s.flow_id=f.id and s.role='self'
        where f.case_id=? and (f.id in (select unnest(?::bigint[])) or
          (? and (? is null or f.amount=cast(? as decimal(18,2))) and
            (f.self_account in (select a from names) or s.entity_id in (select a from names)
             or f.payer_account in (select a from names) or f.payee_account in (select a from names)
             or f.id in (select flow_id from resolved_endpoints where case_id=? and entity_id in (select a from names))
             or f.id in (select unnest(?::bigint[]))) and
            ((f.trade_time_utc is not null)<>? or coalesce(f.trade_time_utc,f.trade_time) between ? and ?
             or (? and f.trade_time between date_trunc('day',?::timestamp) and ?)
             or coalesce(f.trade_time_utc,f.trade_time) is null)))
          and {condition}""",
        [sorted(accounts), account, account, case_id, ids, has_window, amount, amount, case_id, card_ids,
         zoned, scan_start, high, has_window and not zoned, low, low, unit])
    if not has_window or not gaps:
        for gap in gaps:
            gap.pop("own_book")
        return gaps
    # Read precision from the original before filtering to the requested book.
    days = time_precision.day_only(case_id, {int(g["id"]): g["stamp"] for g in gaps if g["basis"] == "unqualified"})
    minutes = time_precision.whole_minutes(case_id, {int(g["id"]): g["stamp"] for g in gaps})
    selected = set(map(str, ids))
    result = []
    for gap in gaps:
        stamp = gap["stamp"]
        own_book = gap.pop("own_book")
        if stamp is not None:
            key = int(gap["id"])
            _, gap["latest"] = ledger_navigation._written_span(stamp, key in days, key in minutes)
            if not own_book:
                gap["stamp"] = ledger_navigation._shift(stamp, -skew)
                gap["latest"] = ledger_navigation._shift(gap["latest"], skew)
            first, last = ledger_navigation._on_basis(gap["stamp"], gap["latest"], gap["basis"] == "utc", zoned)
            if gap["id"] not in selected and (last < start or first > end):
                continue
        result.append(gap)
    return result


def _opposite_book_order(stream, positions, checked):
    """Does a continuous printed run put these observations in a different order?

    Positions are in the proposed time order. The witness for another
    order can precede or follow both selected entries, not just lie
    between them. Stop at every missing balance or unproved movement.
    Clocks are precisely what this independent reading is checking.
    """
    from . import balance_chain
    rank = {pos: n for n, pos in enumerate(positions)}
    # Every inversion contains an inverted pair of successive selected
    # positions in print order. For neighbours either third row suffices.
    # Keep both minimal spans and check their full extensions once per run.
    for left, right in pairwise(sorted(positions)):
        spans = ((left - 1, right), (left, right + 1)) if right == left + 1 else ((left, right),)
        for start, end in spans:
            if start < 0 or end >= len(stream):
                continue
            sequence = range(start, end + 1) if rank[left] > rank[right] else range(end, start - 1, -1)
            if balance_chain.competing_span(stream, sequence, posted_only=True, checked=checked):
                return True
    return False


def _competing_postings(stream, positions, checked):
    """Check the full run and the windows actually used by forward and reverse tracing."""
    from . import balance_chain

    if len(positions) < 3:
        return False
    if balance_chain.competing_order(stream, positions, checked=checked):
        return True
    # A later posting can join the time chain without joining a competing
    # printed block. Keep each earlier credit/debit window as a veto. The
    # first position witnesses its opening, including on reverse searches.
    incoming = [stream[i][1].movements[0] > 0 for i in positions]
    for credit in range(1, len(positions) - 1):
        if not incoming[credit] or incoming[credit + 1]:
            continue
        last = credit + 1
        while last + 1 < len(positions) and not incoming[last + 1]:
            last += 1
        if balance_chain.competing_order(stream, positions[credit - 1:last + 1], checked=checked):
            return True
        first = credit
        while first > 1 and incoming[first - 1]:
            first -= 1
        if (first != credit or last != credit + 1) and balance_chain.competing_order(
                stream, positions[first - 1:credit + 2], checked=checked):
            return True
    return False


def _posting_reading(case_id, rows, *, orders=None):
    """Resolve overlapping clocks before testing the proposed order against the printout."""
    from . import balance_chain, event_resolution

    if len(rows) < 2:
        return rows
    ids = [row["id"] for row in rows]
    spans = clock_spans(case_id, rows)
    # A proved chain can order an exact tie for the principal solver, but
    # its inferred ranks cannot refute a second closing print order.
    tied = len({low for low, _ in spans.values()}) < len(rows)
    metadata = event_resolution.ledger_metadata(case_id, ids) if tied else None
    if orders is None:
        explicit = ({key: note for key, note in metadata.items() if not note.get("order_basis")}
                    if tied else event_resolution._explicit_metadata(case_id, ids))
        orders = balance_chain.checked_orders(case_id, explicit)
    rows = order_by_spans(rows, orders, spans, tie_metadata=metadata or orders)
    if rows is None or not balance_chain.in_declared_order(rows, orders):
        return None
    if _competing_reading(case_id, rows, orders):
        return None
    return rows


def disputed_order(case_id, rows, *, orders=None):
    return _posting_reading(case_id, [{**row, "id": str(row["id"])} for row in rows], orders=orders) is None


def _competing_reading(case_id, rows, declared):
    """A second closing order vetoes a time-based allocation, even outside the visible slice.

    Use the physical stream directly. Calling closed_rows_read here would ask
    _time_reading to read this very ledger again. A missing link alone is no
    counterexample. Each alternative needs at least three linked balances,
    all on the same book. Some may lie outside the displayed time window.
    """
    from . import balance_chain

    ids = [int(row["id"]) for row in rows]
    if len(ids) < 2 or sum(row.get("balance") is not None for row in rows) < 2:
        return False
    for _, stream, positions in balance_chain.trace_streams(case_id, ids, declared=declared):
        ordered = [positions[key] for key in ids if key in positions]
        checked = set()
        if _opposite_book_order(stream, ordered, checked):
            return True
        entries = [stream[i][1] for i in ordered]
        # A principal request can start at the credit itself. A preceding
        # original is a witness only, never added to the principal interval.
        if entries[0].clock:
            basis, first, _ = entries[0].clock
            prior = [(e.clock[1], i) for i, (row, e) in enumerate(stream)
                     if row and row["flow_id"] not in positions and e.clock and e.clock[0] == basis and e.clock[1] < first]
            if prior:
                stamp, i = max(prior)
                if sum(t == stamp for t, _ in prior) == 1:
                    ordered.insert(0, i)
                    entries.insert(0, stream[i][1])
        start = 0
        for end in range(1, len(entries) + 1):
            if end < len(entries):
                a, b = entries[end - 1], entries[end]
                i, j = ordered[end - 1], ordered[end]
                # A coarse clock may have a smaller lower bound even when
                # the original sequence puts it after the precise posting.
                if (a.clock[0] == b.clock[0] and balance_chain.printed_link(stream, i, j)
                        and (a.clock[1] < b.clock[1] or balance_chain.declared_before(stream[i][0], stream[j][0]))):
                    continue
            if _competing_postings(stream, ordered[start:end], checked):
                return True
            start = end
    return False


def read(case_id, account, currency, start, end, *, local_proof=False):
    """Require a resolved accounting identity whenever typed evidence exists.

    A legacy explicit self-account without typed metadata can identify observed
    entries but does not certify ledger coverage or historical availability.
    Known card carriers, ambiguous identifiers and conflicts cannot be promoted
    to accounting ledgers merely by asserting complete coverage. Until uncertain
    own entries can be excluded by evidence, they conservatively block the same
    currency/interval, including when the selected account itself is resolved.

    Only a local chain reader may narrow journal gaps to its proof span.
    It verifies order itself. Principal requests always use the full guards.
    """
    if currency.strip().casefold() in UNKNOWN_CURRENCIES:
        return {"status": "unknown", "reasons": ["currency_evidence_unknown"], "rows": []}
    kinds = db.q_raw("""select bool_or(f.trade_time_utc is not null) zoned,
        bool_or(f.trade_time_utc is null and f.trade_time is not null) bare from flows f
        left join resolved_endpoints s on s.case_id=f.case_id and s.flow_id=f.id and s.role='self'
        where f.case_id=? and (f.currency=? or lower(trim(coalesce(f.currency,''))) in (select unnest(?::varchar[])))
          and (f.self_account=? or s.entity_id=?)""", [case_id, currency, list(UNKNOWN_CURRENCIES), account, account])[0]
    if kinds["zoned"] and kinds["bare"]:
        return {"status": "unknown", "reasons": ["mixed_time_basis"], "rows": []}
    if kinds["zoned"] and (start.tzinfo is None or end.tzinfo is None):
        return {"status": "unknown", "reasons": ["utc_interval_required"], "rows": []}
    if kinds["bare"] and (start.tzinfo is not None or end.tzinfo is not None):
        return {"status": "unknown", "reasons": ["unqualified_ledger_time"], "rows": []}
    source_start, source_end = start, end
    if kinds["zoned"]:
        start, end = (transaction_time.utc_bound(value) for value in (start, end))
    window = [start, end, start, start]
    # Filter the narrow original ledger before identity joins. No graph or
    # effective/net cancellation predicate is allowed to remove competitors.
    # Records the user judged one payment of this ledger (same-side folds)
    # count once, by the record kept (review item 5).
    rows = db.q_raw("""select cast(f.id as varchar) id,coalesce(f.trade_time_utc,f.trade_time) trade_time,f.trade_time_utc,f.trade_time trade_time_wall,f.trade_time_original,f.trade_time_offset,f.amount,f.balance,
        f.self_account raw_self_account,
        coalesce(s.entity_id,f.self_account) self_account,
        coalesce(p.entity_id,f.payer_account) payer_account,
        coalesce(q.entity_id,f.payee_account) payee_account
        from flows f
        left join resolved_endpoints s on s.case_id=f.case_id and s.flow_id=f.id and s.role='self'
        left join resolved_endpoints p on p.case_id=f.case_id and p.flow_id=f.id and p.role='payer'
        left join resolved_endpoints q on q.case_id=f.case_id and q.flow_id=f.id and q.role='payee'
        where f.case_id=? and f.currency=? and """ + _WINDOW + """
          and (f.self_account=? or s.entity_id=?)
          and not exists(select 1 from same_side_folds ss where ss.case_id=f.case_id and ss.flow_id=f.id and ss.kept_id<>f.id)
        order by coalesce(f.trade_time_utc,f.trade_time),f.id limit ?""", [case_id,currency,*window,account,account,MAX_LEDGER_ROWS + 1])
    if len(rows) > MAX_LEDGER_ROWS:
        return {"status": "limited", "reasons": ["account_interval_resource_limit"], "rows": []}
    dated = time_precision.day_only(case_id, {row["id"]: row["trade_time_wall"] for row in rows
                                              if row["trade_time_utc"] is None})
    # An entry with a proved time of day keeps its place, including before the
    # interval; a date or an unqualified midnight (time_precision.day_only)
    # competes throughout its day.
    fetched = len(rows)
    rows = [row for row in rows if row["trade_time"] is None or row["trade_time"] >= start or row["id"] in dated]
    explicit_before_start = len(rows) != fetched
    for row in rows:
        row["day_only"] = row["id"] in dated
    reasons = []
    # On a boundary day the interval covers only in part, a date-only entry
    # can fall on either side of the boundary, among that day's timed entries
    # the interval leaves out. Their order is not readable from this interval.
    days = {row["trade_time"].date() for row in rows if row["day_only"]}
    # The end day closes at its last microsecond, which exists on the calendar's
    # last day too; the next midnight would not.
    outside = [(low, high, closed) for day, low, high, closed in (
        (start.date(), datetime.combine(start.date(), time.min), start, "<"),
        (end.date(), end, datetime.combine(end.date(), time.max), "<=")) if day in days]
    # An entry with a proved time of day left before the start is a timed entry of the start day.
    if outside and (explicit_before_start and start.date() in days or db.q_raw(f"""select 1 from flows f
        left join resolved_endpoints s on s.case_id=f.case_id and s.flow_id=f.id and s.role='self'
        where f.case_id=? and f.currency=? and f.trade_time_utc is null and (f.self_account=? or s.entity_id=?)
          and ({" or ".join(f"(f.trade_time>? and f.trade_time{closed}?)" for _, _, closed in outside)}) limit 1""",
        [case_id, currency, account, account, *(bound for low, high, _ in outside for bound in (low, high))])):
        reasons.append("boundary_date_precision_unknown")
    # An unclassified currency on this own ledger might be the requested one;
    # filtering it away cannot establish that all competing entries were read.
    if db.q_raw("""select 1 from flows f
        left join resolved_endpoints s on s.case_id=f.case_id and s.flow_id=f.id and s.role='self'
        where f.case_id=? and lower(trim(coalesce(f.currency,''))) in (select unnest(?::varchar[]))
          and """ + _WINDOW + """
          and (f.self_account=? or s.entity_id=?) limit 1""",
        [case_id,list(UNKNOWN_CURRENCIES),*window,account,account]):
        reasons.append("currency_evidence_unknown")
    # When the last observed posting has only a possible date, an exact
    # midnight query would omit currency gaps later on the same source day.
    if (source_end.tzinfo is None and source_end.time() == time.min
            and any(row["trade_time"] == end for row in rows)):
        source_end = datetime.combine(source_end.date(), time.max)
    if source_currency_gaps(case_id, account, start=source_start, end=source_end):
        reasons.append("source_currency_unproved")
    if not rows:
        reasons.append("no_own_ledger_entries")
    if any(row["trade_time"] is None for row in rows):
        reasons.append("undated_own_entry")
    # An unresolved own entry may belong to the selected ledger. Checking only
    # the selected rows would omit precisely those competing movements whose
    # card/account relation has not been established. Names do not decide identity.
    if db.q_raw("""select 1 from resolved_endpoints s
        join flows f on f.case_id=s.case_id and f.id=s.flow_id
        left join resolution_entities e on e.case_id=s.case_id and e.entity_id=s.entity_id
        where s.case_id=? and s.role='self'
          and (f.currency=? or lower(trim(coalesce(f.currency,''))) in (select unnest(?::varchar[])))
          and """ + _WINDOW + """
          and (s.state<>'resolved' or coalesce(e.kind,'') not in ('account','subaccount')
               or coalesce(json_extract_string(e.details_json,'$.status'),'') not in ('resolved','name_conflict'))
        limit 1""", [case_id,currency,list(UNKNOWN_CURRENCIES),*window]):
        reasons.append("account_ledger_identity_unknown")
    # Cancelled originals may exist only in the journal, with no flow_id or
    # reliable interval/account binding. Do not silently remove their history.
    if db.q_raw("""select 1 from import_records r left join import_source_operations o
            on o.case_id=r.case_id and o.source_id=r.source_id
            where r.case_id=? and r.disposition='cancelled' and o.active is distinct from false limit 1""", [case_id]):
        reasons.append("cancellation_availability_not_established")
    # An unparsed financial record has no reliable account/interval binding.
    # A caller's completeness assertion cannot override a known source gap.
    # Historical feedback v1 calls the same unresolved financial state review.
    if db.q_raw("""select 1 from import_records r left join import_source_operations o
            on o.case_id=r.case_id and o.source_id=r.source_id
            where r.case_id=? and r.disposition in ('review','unresolved')
            and o.active is distinct from false limit 1""", [case_id]):
        from . import ledger_navigation
        if not local_proof or ledger_navigation.local_gap(case_id, account, currency, source_start, source_end):
            reasons.append("unresolved_source_records")
    if db.q_raw("select 1 from event_members where case_id=? and status='conflict' limit 1", [case_id]):
        from . import event_resolution
        for offset in range(0,len(rows),4096):
            if any(item["status"] == "conflict" for item in event_resolution.members(case_id,[row["id"] for row in rows[offset:offset+4096]])):
                reasons.append("conflicting_event_evidence")
                break
    for row in rows:
        incoming, outgoing = row["payee_account"] == account, row["payer_account"] == account
        if incoming == outgoing:
            reasons.append("ambiguous_own_entry_direction")
            continue
        row["direction"] = "in" if incoming else "out"
        try:
            row["amount"] = units(row["amount"])
        except (TypeError, ValueError):
            reasons.append("amount_evidence_unknown")
    if not local_proof and not reasons:
        reading = _posting_reading(case_id, rows)
        if reading is None:
            reasons.append("posting_order_unknown")
        else:
            rows = reading
    return {"status": "unknown" if reasons else "ready", "reasons": sorted(set(reasons)), "rows": rows}


def source_order(group, metadata):
    """Order one timestamp group only by a shared source posting scope."""
    if len(group) <= 1:
        return list(group)
    notes = [metadata.get(row["id"], {}) for row in group]
    source_sets = [set(note.get("order_scopes", [])) for note in notes]
    common = set.intersection(*source_sets) if all(source_sets) else set()
    seq = [note.get("posting_order") for note in notes]
    if common and all(seq) and len(set(seq)) == len(seq):
        return sorted(group, key=lambda row: int(metadata[row["id"]]["posting_order"]))
    return None


def clock_spans(case_id, rows):
    from . import ledger_navigation

    timed = [row for row in rows if transaction_time.clock(row) is not None]
    dated = {int(row["id"]) for row in timed if row.get("day_only")}
    minutes = ledger_navigation._minutes(case_id, timed)
    return {row["id"]: ledger_navigation._clock_span(row, dated, minutes) for row in timed}


def order_by_spans(rows, metadata, spans, *, tie_metadata=None):
    """Order intersecting written intervals together, even at a window boundary."""
    rows = sorted(rows, key=lambda row: spans[row["id"]][0])
    ordered = []
    index = 0
    while index < len(rows):
        end = index + 1
        high = spans[rows[index]["id"]][1]
        while end < len(rows) and spans[rows[end]["id"]][0] <= high:
            high = max(high, spans[rows[end]["id"]][1])
            end += 1
        same_stamp = spans[rows[index]["id"]][0] == spans[rows[end - 1]["id"]][0]
        proven = source_order(rows[index:end], tie_metadata if same_stamp and tie_metadata is not None else metadata)
        if proven is None:
            # The principal solver already rejects ambiguous days and
            # resolves identical timestamps. Different sub-day lower bounds
            # would otherwise silently acquire an order from the SQL sort.
            if tie_metadata is None or not (same_stamp or rows[index].get("day_only")):
                return None
            proven = rows[index:end]
        latest = None
        for row in proven:
            low, high = spans[row["id"]]
            if latest is not None and high < latest:
                return None
            latest = max(latest, low) if latest is not None else low
        ordered.extend(proven)
        index = end
    return ordered


def has_day_only_order_conflict(rows):
    """A date-only entry can stand for any time that day.

    Rows read here carry ``day_only`` from their source evidence; other callers'
    bare midnight values keep the historical any-time reading.
    """
    midnight, timed = set(), set()
    for row in rows:
        stamp = row["trade_time"]
        if stamp is not None and row.get("trade_time_utc") is None:
            (midnight if row.get("day_only", stamp.time() == time.min) else timed).add(stamp.date())
    return not midnight.isdisjoint(timed)


def ordered(rows, opening, metadata, balance_kind, *, allow_inference=True):
    """Use proven source order or a unique no-overdraft/balance-feasible step.

    IDs stabilize database reads only. They never settle a timestamp tie.
    If several next entries remain possible we report unknown, not one ordering
    chosen from permutations. No combinatorial search is used in production.
    """
    if has_day_only_order_conflict(rows):
        return None, "boundary_date_precision_unknown"
    result, balance = [], opening
    for _, group in groupby(rows, key=lambda row: row["trade_time"]):
        pending = list(group)
        sourced = source_order(pending, metadata)
        proven = sourced is not None
        if proven:
            pending = sourced
        elif not allow_inference:
            return None, "posting_order_unknown"
        while pending:
            if proven:
                row = pending.pop(0)
            else:
                # Bounded tie inference. Large unresolved groups are unknown,
                # not a reason to spend quadratic work on a guessed ordering.
                if len(pending) > 64:
                    return None, "posting_order_unknown"
                feasible = []
                for candidate in pending:
                    delta = candidate["amount"] * (1 if candidate["direction"] == "in" else -1)
                    after = balance + delta
                    book = balance_kind == "post_book" or metadata.get(candidate["id"], {}).get("balance_kind") == "post_book"
                    if after >= 0 and (not book or candidate["balance"] is None or candidate["balance"] >= 0 and units(candidate["balance"]) == after):
                        feasible.append(candidate)
                if len(feasible) != 1:
                    return None, "posting_order_unknown" if feasible else "inconsistent_order_constraints"
                row = feasible[0]
                pending.remove(row)
            balance += row["amount"] * (1 if row["direction"] == "in" else -1)
            book = balance_kind == "post_book" or metadata.get(row["id"], {}).get("balance_kind") == "post_book"
            # Negative stored balances must reach the inconsistency path;
            # units() intentionally accepts only nonnegative input amounts.
            if book and row["balance"] is not None and row["balance"] < 0:
                return None, "negative_book_balance"
            result.append({"id": row["id"], "direction": row["direction"], "amount": row["amount"],
                           "post_balance": units(row["balance"]) if book and row["balance"] is not None else None})
    return result, None


def prepare(case_id, request):
    """Read one complete interval for bounded, independently labelled sources."""
    from . import principal_evidence
    start, end = datetime.fromisoformat(request.start), datetime.fromisoformat(request.end)
    loaded = read(case_id, request.account, request.currency, start, end)
    rows = loaded.pop("rows")
    metadata = _metadata(case_id, [row["id"] for row in rows])
    conditions, assessment = principal_evidence.assess(case_id, rows, metadata)
    return loaded, rows, metadata, conditions, assessment


def calculate(case_id, request, *, prepared=None):
    from . import principal_evidence
    loaded, rows, metadata, conditions, assessment = prepared if prepared is not None else prepare(case_id, request)
    output = {"policy": POLICY, "currency": request.currency, "account": request.account,
              "interval": {"start": request.start, "end": request.end}, "conditions": conditions,
              "condition_basis": "source_evidence", "assessment": assessment,
              "model_scope": principal_evidence.book_scope(assessment),
              "limitations": list(EVIDENCE_LIMITATIONS),
              "ledger_count": len(rows), "targets": [], **loaded}
    if loaded["status"] != "ready":
        return output
    reasons = [item["reason"] for item in assessment if item["status"] == "inconsistency"]
    if reasons:
        return {**output, "status": "inconsistency", "reasons": reasons}
    if has_day_only_order_conflict(rows):
        return {**output, "status": "unknown", "reasons": ["boundary_date_precision_unknown"]}
    if conditions["opening_balance"] is None:
        return {**output, "status": "unknown", "reasons": [*EVIDENCE_LIMITATIONS, "opening_balance_unknown"]}
    if len(rows) * (2 * len(request.target_flow_ids) + 1) > MAX_WITNESS_CELLS:
        return {**output, "status": "limited", "reasons": ["witness_resource_limit"]}
    ids = {row["id"] for row in rows}
    if request.source_flow_id not in ids or not set(request.target_flow_ids) <= ids:
        return {**output, "status": "unknown", "reasons": ["source_or_target_not_in_own_interval"]}
    return _allocate(output, request, rows, units(conditions["opening_balance"]), metadata,
                     conditions["balance_kind"], allow_inference=False)


def calculate_declared(case_id, request):
    """Recompute under the conditions a user changed (F33), beside the default.

    The default conditions come from source evidence (the balance chain and
    posting order). A user may fill one the evidence leaves open, or change one;
    the result is labelled as declared, not certified, and a declared opening
    still meets every book balance the sources prove.
    """
    conditions = request.conditions.model_dump()
    output = {"policy": POLICY, "currency": request.currency, "account": request.account,
              "interval": {"start": request.start, "end": request.end}, "conditions": conditions,
              "condition_basis": "user_declared_not_independently_certified", "targets": [], "reasons": []}
    if (conditions["coverage"] != "complete_declared" or not conditions["no_overdraft"]
            or not conditions["funds_available"] or conditions["opening_balance"] is None):
        return {**output, "status": "unknown", "reasons": ["complete_own_ledgers_and_opening_balances_required"]}
    start, end = datetime.fromisoformat(request.start), datetime.fromisoformat(request.end)
    loaded = read(case_id, request.account, request.currency, start, end)
    rows = loaded.pop("rows")
    if loaded["status"] != "ready":
        return {**output, **loaded}
    if len(rows) * (2 * len(request.target_flow_ids) + 1) > MAX_WITNESS_CELLS:
        return {**output, "status": "limited", "reasons": ["witness_resource_limit"]}
    ids = {row["id"] for row in rows}
    if request.source_flow_id not in ids or not set(request.target_flow_ids) <= ids:
        return {**output, "status": "unknown", "reasons": ["source_or_target_not_in_own_interval"]}
    return _allocate({**output, "ledger_count": len(rows)}, request, rows, units(conditions["opening_balance"]),
                     _metadata(case_id, [row["id"] for row in rows]), conditions["balance_kind"], allow_inference=True)


def _allocate(output, request, rows, opening, metadata, balance_kind, *, allow_inference):
    from . import principal
    entries, reason = ordered(rows, opening, metadata, balance_kind, allow_inference=allow_inference)
    if reason:
        return {**output, "status": "inconsistency" if reason in {"inconsistent_order_constraints", "negative_book_balance"} else "unknown", "reasons": [reason]}
    try:
        result = principal.allocate_ledger(opening, entries, {request.source_flow_id}, request.target_flow_ids)
    except ValueError:
        return {**output, "status": "unknown", "reasons": ["source_must_be_credit_and_target_debit"]}
    # Only explicitly designated monetary fields are formatted; IDs stay strings.
    monetary = {"amount", "min", "max", "fifo", "opening_balance", "closing_balance", "closing_source_balance",
                "source_amount", "other_amount", "source_balance", "balance"}
    def wire(value):
        if isinstance(value, list):
            return [wire(item) for item in value]
        if isinstance(value, dict):
            return {key: money(item) if key in monetary and type(item) is int else wire(item) for key,item in value.items()}
        return value
    return {**output, **wire(result), "reasons": [result["reason"]] if result.get("reason") else [],
            "source_flow_id": request.source_flow_id,
            "amount_semantics": {"amount": "account_debit", "min_max": "conditional_feasible_source_share",
                                 "fifo": "rule_allocation_not_proof", "scores": "not_used"},
            "joint_warning": "Each target extremum has its own feasible witness; independent maxima must not be added."}
