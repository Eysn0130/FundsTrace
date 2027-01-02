"""Read complete account intervals, independently of graph/display filters.

Coverage and no-credit conditions require retained source evidence, not client
assertions or matching balances. Only own observations carry the account balance.
Matched cancellation journals cannot reconstruct historical availability: fail
closed until that history is supplied, rather than reading effective_flows.
"""
from datetime import datetime, time
from decimal import Decimal, localcontext
from itertools import groupby
import json

from . import counterparty, db, time_precision, transaction_time
from .table_import import _ISO_CURRENCIES

# A currency is known when it is one of these. Anything else a source wrote (01, 本外币, nothing) may be the one
# asked about: a list of ways to say "unknown" would take a code nobody can read for another currency.
KNOWN_CURRENCIES = tuple(sorted(_ISO_CURRENCIES))
# Metals an account may be kept in, by weight: the codes of ISO 4217 and the gold books' own.
METALS = ("GLD", "XAG", "XAU", "XPD", "XPT")
# What is written plainly enough to be none of another currency's ledger.
NAMED_CURRENCIES = (*KNOWN_CURRENCIES, *METALS)
MAX_LEDGER_ROWS = 100_000
# Of more posted rows that do not say whose they are nobody asks whether some take each other back.
MAX_OPEN_ENTRIES = 1000
MAX_WITNESS_CELLS = 500_000
POLICY = "source-evidence-book-ledger-v4"
EVIDENCE_LIMITATIONS = ("ledger_coverage_unknown", "credit_availability_unknown", "funds_availability_unknown")
# An own end ``s`` that no accounting ledger ``e`` is known to be: it may be of any.
UNSETTLED = """(s.state<>'resolved' or coalesce(e.kind,'') not in ('account','subaccount')
               or coalesce(json_extract_string(e.details_json,'$.status'),'') not in ('resolved','name_conflict'))"""
# Parameters: start, end, start, start. An unqualified midnight on the start
# day may be a date-only entry posted inside the interval; callers that can
# read its source evidence drop the ones proved to be a time of day.
_WINDOW = """(coalesce(f.trade_time_utc,f.trade_time) between ? and ? or coalesce(f.trade_time_utc,f.trade_time) is null
            or (f.trade_time_utc is null and f.trade_time=date_trunc('day',f.trade_time)
                and f.trade_time>=date_trunc('day',?::timestamp) and f.trade_time<?))"""


def limitations(*loaded):
    """What the ranges over these ledgers (``read``) leave open."""
    return [*EVIDENCE_LIMITATIONS, *(["open_rows_of_another_currency"] if any(item.get("open_rows_beside") for item in loaded) else []),
            *(["open_rows_outside_closed_balances"] if any(item.get("open_rows_closed") for item in loaded) else [])]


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


def source_currency_gaps(case_id, account, ids=(), *, start=None, end=None):
    """Records whose original writes a currency nobody could read, from active source links.

    A table without a currency column and a blank currency cell say CNY (the maintainer's rule): no gap. A version that
    recorded no readings gave the default without looking for a column that names another currency: not known yet."""
    from .table_import import DEFAULT_CNY_BASIS, UNBOUND_CURRENCY_BASIS
    has_window = start is not None
    zoned = has_window and start.tzinfo is not None
    if zoned:
        start, end = (transaction_time.utc_bound(value) for value in (start, end))
    # An unqualified midnight can represent a date-only posting after start.
    scan_start = start.replace(second=0, microsecond=0) if has_window else None
    # The account's records first, then their own links and journal rows: joining the case's
    # endpoints, links and journal before choosing took the memory of all of them.
    gaps = db.q_raw("""with own as materialized (
          select id from flows where case_id=? and self_account=?
          union select flow_id from resolved_endpoints where case_id=? and role='self' and entity_id=?
        ), picked as materialized (
          select f.id,f.trade_time,f.trade_time_utc from flows f
          where f.case_id=? and (f.id in (select unnest(?::bigint[])) or
            (? and f.id in (select id from own) and upper(trim(coalesce(f.currency,''))) not in (select unnest(?::varchar[])) and
              ((f.trade_time_utc is not null)<>? or coalesce(f.trade_time_utc,f.trade_time) between ? and ?
               or (? and f.trade_time=date_trunc('day',?::timestamp))
               or coalesce(f.trade_time_utc,f.trade_time) is null)))
        ), links as materialized (
          select fs.flow_id,fs.source_id,fs.source_row from flow_sources fs
          where fs.case_id=? and fs.flow_id in (select id from picked)
        ), records as materialized (
          select r.source_id,r.record_no,r.disposition,r.details_json
          from import_records r join (select distinct source_id,source_row from links) l
            on r.source_id=l.source_id and r.record_no=l.source_row
          where r.case_id=?
        )
        select distinct f.id::varchar id, coalesce(f.trade_time_utc,f.trade_time) stamp,
               case when f.trade_time_utc is not null then 'utc' else 'unqualified' end basis
        from picked f join links fs on fs.flow_id=f.id
        join records r on r.source_id=fs.source_id and r.record_no=fs.source_row
        left join import_source_operations op on op.case_id=? and op.source_id=r.source_id
        where op.active is distinct from false and r.disposition in ('imported','duplicate')
          and (json_extract_string(r.details_json,'$.currency_basis') in (?,?)
            or json_extract_string(r.details_json,'$.currency_basis')=? and exists(select 1 from import_sources s
              where s.case_id=? and s.source_id=r.source_id and s.readings_json is null))""",
        [case_id, account, case_id, account,
         case_id, list(ids), has_window, list(METALS), zoned, scan_start, end, has_window and not zoned, start, case_id, case_id, case_id,
         "来源币种未明确，按原始记录保留", UNBOUND_CURRENCY_BASIS, DEFAULT_CNY_BASIS, case_id])
    if not has_window or not gaps:
        return gaps
    # Such a record can also compete with another currency's ledger. Read
    # precision from its own original, before filtering to the requested book.
    minutes = time_precision.whole_minutes(case_id, {int(g["id"]): g["stamp"] for g in gaps})
    selected = set(map(str, ids))
    result = []
    for gap in gaps:
        stamp = gap["stamp"]
        if stamp is not None:
            if gap["basis"] == "unqualified" and stamp.time() == time.min:
                gap["latest"] = datetime.combine(stamp.date(), time.max)
            elif int(gap["id"]) in minutes:
                gap["latest"] = stamp.replace(second=59, microsecond=999999)
            else:
                gap["latest"] = stamp if stamp.microsecond else stamp.replace(microsecond=999999)
            if gap["id"] not in selected and (gap["basis"] == "utc") == zoned and gap["latest"] < start:
                continue
        result.append(gap)
    return result


def unknown_currency(text):
    return (text or "").strip().upper() not in _ISO_CURRENCIES


def another_currency(written, currency):
    """Whether a row that is not posted states plainly that it is of another currency than the one asked about. CNY
    does not: the import may have supplied it for a blank cell. Nor does a code nobody can read."""
    code = (written or "").strip().upper()
    return code in NAMED_CURRENCIES and code not in (currency.strip().upper(), "CNY")


def _with_blanks(case_id, book):
    """``book`` with the zero rows whose original writes no currency in CNY, as the same rows that write 人民币."""
    from . import ledger_navigation
    blank = ledger_navigation._of_case("blank zeros", case_id, lambda: _blank_zeros(case_id))
    return (f"(select b.* replace(case when b.id in ({','.join(map(str, blank))}) then 'CNY' else b.currency end as currency)"
            f" from {book} b)") if blank else book


def _blank_zeros(case_id):
    from .source_ledger import BLANK_CURRENCY, unread_currency_members
    found = db.q_raw("""with zero as materialized (
            select f.id,fs.source_id,fs.source_row from flows f join flow_sources fs on fs.case_id=f.case_id and fs.flow_id=f.id
            where f.case_id=? and trim(coalesce(f.currency,''))='' and f.amount=0)
        select z.id flow_id,list(distinct struct_pack(s:=r.source_id,m:=r.member_path)) tables from zero z join source_ledger_records r
          on r.case_id=? and r.source_id=z.source_id and r.record_no=z.source_row
        group by z.id having bool_and(json_extract_string(r.ledger_evidence,'$.kind')='ledger'
          and json_extract_string(r.details_json,'$.currency_basis') in (select unnest(?::varchar[])))""",
        [case_id, case_id, list(BLANK_CURRENCY)])
    unread = unread_currency_members(case_id, {table["s"] for row in found for table in row["tables"]})
    return [row["flow_id"] for row in found if not any((table["s"], table["m"]) in unread for table in row["tables"])]


def read(case_id, account, currency, start, end):
    """Require a resolved accounting identity whenever typed evidence exists.

    A legacy explicit self-account without typed metadata can identify observed
    entries but does not certify ledger coverage or historical availability.
    Known card carriers, ambiguous identifiers and conflicts cannot be promoted
    to accounting ledgers merely by asserting complete coverage. Uncertain own
    entries block the same currency/interval of every account they could belong
    to (``ledger_navigation.unsettled_may_be``), also when it is itself resolved.
    """
    if unknown_currency(currency):
        return {"status": "unknown", "reasons": ["currency_evidence_unknown"], "rows": []}
    # A posting two originals print is one entry, in the currency one of them names.
    from .source_ledger import settled_flows_sql
    book = _with_blanks(case_id, settled_flows_sql(case_id))
    kinds = db.q_raw(f"""select bool_or(f.trade_time_utc is not null) zoned,
        bool_or(f.trade_time_utc is null and f.trade_time is not null) bare from {book} f
        left join resolved_endpoints s on s.case_id=f.case_id and s.flow_id=f.id and s.role='self'
        where f.case_id=? and (f.currency=? or upper(trim(coalesce(f.currency,''))) not in (select unnest(?::varchar[])))
          and (f.self_account=? or s.entity_id=?)""", [case_id, currency, list(NAMED_CURRENCIES), account, account])[0]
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
    rows = db.q_raw(f"""select cast(f.id as varchar) id,coalesce(f.trade_time_utc,f.trade_time) trade_time,f.trade_time_utc,f.trade_time trade_time_wall,f.trade_time_original,f.trade_time_offset,f.amount,f.balance,
        f.self_account raw_self_account,
        coalesce(s.entity_id,f.self_account) self_account,
        coalesce(p.entity_id,f.payer_account) payer_account,
        coalesce(q.entity_id,f.payee_account) payee_account
        from {book} f
        left join resolved_endpoints s on s.case_id=f.case_id and s.flow_id=f.id and s.role='self'
        left join resolved_endpoints p on p.case_id=f.case_id and p.flow_id=f.id and p.role='payer'
        left join resolved_endpoints q on q.case_id=f.case_id and q.flow_id=f.id and q.role='payee'
        where f.case_id=? and f.currency=? and """ + _WINDOW + """
          and (f.self_account=? or s.entity_id=?)
          and not """ + counterparty.SQL_REPEATED_IN_LEDGER.format("f") + """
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
    if outside and (explicit_before_start and start.date() in days or db.q_raw(f"""select 1 from {book} f
        left join resolved_endpoints s on s.case_id=f.case_id and s.flow_id=f.id and s.role='self'
        where f.case_id=? and f.currency=? and f.trade_time_utc is null and (f.self_account=? or s.entity_id=?)
          and ({" or ".join(f"(f.trade_time>? and f.trade_time{closed}?)" for _, _, closed in outside)}) limit 1""",
        [case_id, currency, account, account, *(bound for low, high, _ in outside for bound in (low, high))])):
        reasons.append("boundary_date_precision_unknown")
    # An unclassified currency on this own ledger might be the requested one;
    # filtering it away cannot establish that all competing entries were read.
    if db.q_raw(f"""select 1 from {book} f
        left join resolved_endpoints s on s.case_id=f.case_id and s.flow_id=f.id and s.role='self'
        where f.case_id=? and upper(trim(coalesce(f.currency,''))) not in (select unnest(?::varchar[]))
          and """ + _WINDOW + """
          and (f.self_account=? or s.entity_id=?) limit 1""",
        [case_id,list(NAMED_CURRENCIES),*window,account,account]):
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
    # It holds back every account it could belong to; where it does not say whose it is, those whose own balances
    # do not show that nothing is missing among their records.
    from . import ledger_navigation

    def unsettled(amount, *bounds):
        return db.q_raw(f"""select s.entity_id,coalesce(e.kind,'') kind,s.state,s.reason,s.endpoint_account account,
                s.endpoint_card card,f.self_account own,{amount} amount,count(*) n
            from resolved_endpoints s
            join {book} f on f.case_id=s.case_id and f.id=s.flow_id
            left join resolution_entities e on e.case_id=s.case_id and e.entity_id=s.entity_id
            where s.case_id=? and s.role='self'
              and (f.currency=? or upper(trim(coalesce(f.currency,''))) not in (select unnest(?::varchar[])))
              and {_WINDOW} and {UNSETTLED} group by all""", [case_id, currency, list(NAMED_CURRENCIES), *bounds])

    def beside(low, high):
        """The units of those that may be of the account; None where one cannot be read or they are too many."""
        entries = unsettled("f.amount", low, high, low, low)
        found = [entry for entry, may_be in zip(entries, ledger_navigation.unsettled_may_be(case_id, account, entries)) if may_be is not False]
        if sum(entry["n"] for entry in found) > MAX_OPEN_ENTRIES:
            return None
        try:
            return [value for entry in found for value in [units(entry["amount"])] * entry["n"] if value]
        except (TypeError, ValueError, ArithmeticError):
            return None

    @ledger_navigation.held_if_unread(None)
    def left_aside():
        """How many of them the balances leave aside; None where they hold the account back."""
        entries = unsettled("null", *window)
        answers = ledger_navigation.unsettled_may_be(case_id, account, entries)
        if True in answers or None in answers and not ledger_navigation.balances_close(case_id, account, currency, rows, start, end, beside):
            return None
        return sum(entry["n"] for entry, may_be in zip(entries, answers) if may_be is None)

    outside = left_aside()
    if outside is None:
        reasons.append("account_ledger_identity_unknown")
    # What the journal holds and the ledger does not post holds back the accounts whose money it could change. A
    # caller's completeness assertion cannot override such a gap.
    either = ["cancellation_availability_not_established", "unresolved_source_records"], 0, 0
    held, other_currency, closed = ledger_navigation.held_if_unread(either)(ledger_navigation.unposted_of)(
        case_id, account, currency, rows, start, end, beside)
    reasons += held
    closed += outside or 0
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
    return {"status": "unknown" if reasons else "ready", "reasons": sorted(set(reasons)), "rows": rows,
            **({"open_rows_beside": other_currency} if other_currency else {}), **({"open_rows_closed": closed} if closed else {})}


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
              "limitations": limitations(loaded),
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
