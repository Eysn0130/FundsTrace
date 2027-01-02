"""Case-scoped queries with lossless storage-to-JSON conversion."""
import datetime
import json
import re
from decimal import Decimal
from functools import wraps

import duckdb

from app import analysis_snapshot, assumed_currency, db, flow_remarks, foreground, posting_days, row_amounts, time_precision, transaction_time
from app.import_coverage import import_coverage
from app.money import money_decimal


class ServiceError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


def raw_query(sql, params=None):
    # Services calculate with Decimal; both HTTP surfaces encode money as text.
    return db.q_raw(sql, params)


def require_case(case_id: str):
    # Current storage is INTEGER; avoid exposing a DuckDB conversion exception
    # when a syntactically valid but oversized identifier is requested.
    if len(case_id) > 10 or int(case_id) > 2_147_483_647:
        raise ServiceError(404, "case_not_found", "案件不存在，请重新选择案件")
    if not raw_query("select id from cases where id = ?", [int(case_id)]):
        raise ServiceError(404, "case_not_found", "案件不存在，请重新选择案件")
    return int(case_id)


def timestamp(value):
    return value.isoformat(sep=" ") if isinstance(value, datetime.datetime) else value


def amount(value):
    if not isinstance(value, Decimal):
        raise ValueError("Expected a decimal amount at the API boundary")
    return format(value, ".2f")


def case_json(row):
    return {"id": str(row["id"]), "name": row["name"], "created_at": timestamp(row["created_at"])}


# A currency filter's value for flows whose source marks none (listed as "").
UNMARKED_CURRENCY = "__none__"
# Last counts read for each case, by database, case and committed revision, with the case's own sum and, once the
# comparison of the books stood, its split into confirmed and open.
_COUNTS = {}


def undecided_rows(case_id):
    """The case's original rows that count nowhere because their direction, or whether they count, is open: how many and what amount, by currency."""
    from app import source_ledger
    return source_ledger.open_row_totals(source_ledger.open_rows(case_id))


def undecided_groups(case_id):
    """Each currency's groups not decided yet, counted as the exported workbook's 待认定组数 is, for the whole
    case, its rows whose registered question is open included: one each."""
    from app import funds_projection, same_side_pairs, source_ledger
    counts = funds_projection.undecided_by_currency(
        case_id, [row["group_key"] for row in raw_query(
            "select group_key from mirror_groups where case_id=? and verdict is null", [case_id])],
        [group["group_key"] for group in same_side_pairs.undecided_groups(case_id)])
    for currency, count in source_ledger.question_counts(source_ledger.open_questions(case_id)).items():
        counts[currency] = counts.get(currency, 0) + count
    return [{"currency": currency, "count": count} for currency, count in sorted(counts.items())]


def _with_support(reading, certainty, *, rows=False):
    # The same Reading supplied the split and, on a transaction page, the row markers.
    # Keep even negative stamps: a missing workbook can return without a database write.
    fields = {"certainty": certainty}
    if (certainty["state"] == "settled" or rows) and reading.questions.carrier_stamps:
        fields["_carrier_stamps"] = dict(reading.questions.carrier_stamps)
    return fields


def _checked_page(read):
    """Check outside beside_writes: it can return a whole page saved before a writer borrowed memory."""
    @wraps(read)
    def checked(*args, **kwargs):
        from app import confirmed_totals
        from . import upgrade_reread
        page = read(*args, **kwargs)
        if page and (stamps := page.pop("_carrier_stamps", None)) and not upgrade_reread.support_is_current(stamps):
            if "items" in page:  # Its per-row dispute markers cannot be repaired by hiding the split.
                raise ServiceError(409, "source_changed", "原件的支持证据已变化，请重试。")
            page["certainty"] = confirmed_totals.split("pending", {}, {})
        return page
    return checked


def _case_counts(cid):
    """A damaged witness can require a grant retirement on snapshot exit. Take
    the writer lock without waiting, outside read admission, only for that check."""
    from app import confirmed_totals
    page = _read_counts(cid)
    if page is None or "certainty" in page:
        return page
    if db._lock.acquire(blocking=False):
        try:
            page = _read_counts(cid)  # Recheck the case and revision with the reservation.
        finally:
            db._lock.release()
    if page is not None and "certainty" not in page:
        return {**page, "certainty": confirmed_totals.split("pending", {}, {})}
    return page


@_checked_page
@analysis_snapshot.beside_writes("case_counts")
def _read_counts(cid):
    from app import case_book, funds_projection
    with db.read_lock():
        if not raw_query("select 1 from cases where id=?", [cid]):
            return None  # Deleted since the list was read.
        key, revision = (str(db.DB_PATH), cid), analysis_snapshot.revision(cid)
        held = _COUNTS.get(key)
        if held is None or held[0] != revision:
            case_book.lay_out(cid)
            # Short of memory, laying out leaves the snapshot for a new one.
            if not raw_query("select 1 from cases where id=?", [cid]):
                return None
            revision = analysis_snapshot.revision(cid)
            _, fields, _ = funds_projection.summaries("select * from effective_flows where case_id=?", [cid], unique=True)
            held = _COUNTS[key] = revision, {"flow_count": fields["cnt"], "account_count": account_count(cid),
                                             "undecided_groups": undecided_groups(cid)}, fields, {}
        return _with_certainty(cid, held)


def _with_certainty(cid, held):
    from app import confirmed_totals
    from . import upgrade_reread
    reading = confirmed_totals.Reading(cid)
    if reading.state == "settled" and not db._lock._is_owned() and upgrade_reread.has_pending_payment_review(cid):
        return held[1]  # Raw counts alone until _case_counts can check the originals.
    found = confirmed_totals.whole_case(reading, held[2])
    fields = _with_support(reading, found)
    if found["state"] == "settled":
        held[3]["settled"] = fields  # Publish the answer and its dependencies together.
    return {**held[1], **fields}


def _kept_counts(cid, held):
    """Counts kept for this revision, without waiting for a writer or for the pages' reads: a few rows tell whether the
    comparison stands. What only the case's questions tell is read as any page's, and not called confirmed until then."""
    from app import confirmed_totals
    from . import upgrade_reread
    with db.brief_snapshot():
        live = raw_query("select revision from analysis_state where case_id=?", [cid])
        current = bool(live) and analysis_snapshot.shown(live[0]["revision"]) == held[0]
        state = confirmed_totals.state(cid) if current else None
    if not current:
        # A re-read or a withdrawal can commit between the list and this
        # snapshot. Its new state must not qualify the old cached numbers.
        return _case_counts(cid)
    if state != "settled":
        return {**held[1], "certainty": confirmed_totals.split(state, held[2], {})}
    cached = held[3].get("settled")
    if cached is not None and upgrade_reread.support_is_current(cached.get("_carrier_stamps", {})):
        return {**held[1], "certainty": cached["certainty"]}
    try:
        return _case_counts(cid)
    except foreground.KeptWaiting:
        return {**held[1], "certainty": confirmed_totals.split("pending", held[2], {})}


def list_cases(with_counts=False):
    # The list opens a page: it does not wait for the reads of the pages beside it.
    with db.brief_snapshot():
        items = [case_json(row) for row in raw_query("select id,name,created_at from cases order by id")]
        current = {row["case_id"]: analysis_snapshot.shown(row["revision"]) for row in raw_query(
            "select case_id,revision from analysis_state")} if with_counts else {}
    if with_counts:
        def counts_of(cid):
            held = _COUNTS.get((str(db.DB_PATH), cid))
            return _kept_counts(cid, held) if held is not None and held[0] == current.get(cid) else _case_counts(cid)

        def counts_now(cid):
            try:
                return counts_of(cid)
            except foreground.KeptWaiting:
                return {}  # The list opens without the counts of a case being recalculated.

        # One case at a time, so that other requests are served in between.
        counted = [(item, counts_now(int(item["id"]))) for item in items]
        items = [{**item, **counts} for item, counts in counted if counts is not None]
    return {"items": items}


def create_case(name):
    try:
        with db.transaction():
            row = raw_query("insert into cases(name) values (?) returning id,name,created_at", [name])[0]
            analysis_snapshot.revision(row["id"])  # as the start does: its first opening waits for no writer
    except duckdb.ConstraintException:
        raise ServiceError(409, "case_name_exists", "案件名已存在，请使用其他名称") from None
    return case_json(row)


def account_count(case_id):
    """Count the original ordinary/source account set in one read view.

    The two account sets are read one after the other and joined here: the
    fact projection and the visible records at once do not fit a large case's
    budget, which may not spill.
    """
    from app import funds_projection
    with db.read_lock():
        accounts = {row["account"] for row in raw_query(funds_projection.cte(
            """select case_id,id,amount,currency,balance,payer_account,payee_account
               from (select * from effective_flows where case_id=?) _funds_input""", unique=True, totals=True) + """
            select distinct account from (select unnest([payer_account,payee_account]) account from ordinary_facts)
            where coalesce(account,'')<>''""", [case_id])}
        accounts.update(row["account"] for row in raw_query("""
            select distinct account from (
                select unnest([case when l.flow_id is not null then f.payer_account end,
                               case when l.flow_id is not null then f.payee_account end,
                               case when l.flow_id is not null or f.own_transfer='unknown' then f.self_account end,
                               f.source_counter_id]) account
                from effective_visible_flows f left join (
                    select flow_id from source_ledger_index where case_id=?
                    union select flow_id from case_reversals where case_id=? and paired) l
                  on l.flow_id=f.id where f.case_id=?)
            where coalesce(account,'')<>''""", [case_id] * 3))
        return len(accounts)


@_checked_page
@analysis_snapshot.beside_writes("case_stats", book=True)
def stats(case_id):
    from app import account_identity, case_derivation, confirmed_totals, evidence_resolution, event_resolution, funds_projection
    with db.read_lock():
        cid = require_case(case_id)
        source = "select * from effective_flows where case_id=?"
        funds, fields, currency_counts = funds_projection.summaries(source, [cid], unique=True)
        bounds = transaction_time.case_bounds(cid, funds_projection.cte("""select case_id,id,amount,currency,balance,
            trade_time,trade_time_utc from (select * from effective_flows where case_id=?) _funds_input""", unique=True))
        rows = raw_query("""select (select count(*) from batches where case_id=?) batches,
            (select count(*) from flows where case_id=?) raw_flows""", [cid, cid])
        row = rows[0]
        row["flows"] = fields["cnt"]
        from app import source_ledger
        from . import table_questions, upgrade_reread
        row["source_ledger"] = source_ledger.summary(cid)
        row["accounts"] = account_count(cid)
        coverage = import_coverage(cid, known_excluded=row.pop("raw_flows") - funds["observation_count"] - source_ledger.nonpositive_count(cid))
        resolution = evidence_resolution.summary(cid)
        waiting = upgrade_reread.unjudged_count(cid)
        reading = confirmed_totals.Reading(cid)
        counts = {item["currency"]: item["count"] for item in currency_counts}
        return {"case_id": case_id, "funds": funds, "event_summary": event_resolution.summary(cid),
                "analysis_revision": analysis_snapshot.revision(cid), "statistics_policy": funds_projection.SELECTION_POLICY,
                "resolution": resolution, "resolution_revision": resolution["revision"] if resolution else None,
                "tmin": bounds["tmin"], "tmax": bounds["tmax"], "time_basis": bounds["time_basis"],
                "currency_counts": currency_counts,
                "undecided_groups": undecided_groups(cid), "undecided_rows": undecided_rows(cid),
                "answered_rows": len(source_ledger.answered_rows(cid)), "counted_rows": len(source_ledger.counted_rows(cid)), "currency_files": assumed_currency.file_counts(cid), "date_rows": posting_days.counts(cid), "table_questions": table_questions.counts(cid),
                "unjudged_files": waiting,
                # Payments that no file states have no second print to be compared with; their case waits all the same
                # to be derived after an update, and the page reads it again then.
                "ledgers_pending": case_derivation.reason(cid) == "pending"
                or waiting > 0 and account_identity.unread(cid) == "pending",
                **row, "amount_total": fields["total"],
                "currency": fields["amount_totals"][0]["currency"] if len(fields["amount_totals"]) == 1 else None,
                "amount_totals": fields["amount_totals"], "import_coverage": coverage,
                **_with_support(reading, confirmed_totals.whole_case(reading, fields, counts))}


TEXT_FIELDS = ("trade_no", "payer_name", "payer_account", "payer_bank", "payee_name", "payee_account",
               "payee_bank", "currency", "summary", "channel", "self_account", "self_name")


def preview_flow(row):
    return {**{field: row.get(field) or "" for field in TEXT_FIELDS},
            **transaction_time.public(row), "written_midnights": row.get("written_midnights") or [],
            "amount": amount(row["amount"]) if row["amount"] is not None else None,
            "balance": amount(row["balance"]) if row.get("balance") is not None else None}


# Undated flows and unknown amounts come last either way; the ID makes every order total.
FLOW_ORDERS = {
    "time_desc": None,  # transaction_time.sql_order(), the listing's own order
    "time_asc": f"(trade_time_utc is not null) desc,{transaction_time.sql_clock()} asc nulls last,id asc",
    "amount_desc": "amount desc nulls last,id desc",
    "amount_asc": "amount asc nulls last,id asc",
}


def entity_condition(columns, comparison, value, case_id):
    """(SQL, parameters) of a flow one of whose account ``columns`` is an entity whose number or a card meets
    ``comparison`` (a predicate on ``{}``) with ``value``.

    The entities are found once and the flows then looked up among them. Asked flow by flow, a large
    case compares every distinct pair of accounts with every one of its entities."""
    found = f"""(select entity_id from resolution_entities where case_id=? and {comparison.format("account_number")}
        union all select e.entity_id from resolution_entities e,unnest(json_extract_string(e.details_json,'$.cards[*]')) card(value)
        where e.case_id=? and {comparison.format("card.value")})"""
    return ("(" + " or ".join(f"{column} in {found}" for column in columns) + ")",
            [case_id, value, case_id, value] * len(columns))


def _flow_filters(time_from, time_to, min_amount, max_amount, currency):
    """The legacy listing's time window and exact amount bounds, plus one currency."""
    conditions, params = [], []
    try:
        lower, upper = (money_decimal(value) if value not in (None, "") else None for value in (min_amount, max_amount))
    except ValueError as error:
        raise ServiceError(422, "invalid_amount_range", str(error)) from None
    if lower is not None and upper is not None and lower > upper:
        raise ServiceError(422, "invalid_amount_range", "金额下限不能超过上限")
    for value, comparison in ((lower, ">="), (upper, "<=")):
        if value is not None:
            conditions.append(f"amount{comparison}?")
            params.append(value)
    if currency:
        conditions.append("coalesce(currency,'')=?")
        params.append("" if currency == UNMARKED_CURRENCY else currency)
    try:
        clause, bounds, basis = transaction_time.window(time_from, time_to)
    except (ValueError, TypeError):
        raise ServiceError(422, "invalid_time_range", "时间格式无效，或时间边界混用了来源壁钟与显式偏移") from None
    if clause:
        conditions.append(clause)
        params += bounds
    return conditions, params, bool(clause) and basis == "utc"


@_checked_page
@analysis_snapshot.beside_writes("case_flows", book=True)
def flows(case_id, account, kw, page, page_size, granularity="events", *, time_from="", time_to="",
          min_amount=None, max_amount=None, currency=None, sort="time_desc"):
    with db.read_lock():
        cid = require_case(case_id)
        conditions, params = ["case_id=?"], [cid]
        if account.strip():
            entities, entity_params = entity_condition(("payer_account", "payee_account", "self_account"),
                                                       "{} ilike ?", f"%{account.strip()}%", cid)
            conditions.append(f"""(payer_account ilike ? or payee_account ilike ? or payer_display_account ilike ? or payee_display_account ilike ? or source_counter_account ilike ? or source_counter_id ilike ?
                or self_account ilike ? or raw_self_account ilike ?
                or id in (select c.flow_id from flow_source_card_aliases c where c.case_id=? and c.own_card ilike ?)
                or id in (select o.flow_id from counterparty_other_numbers o where o.case_id=? and o.other ilike ?)
                or {entities})""")
            params += [f"%{account.strip()}%"] * 8 + [cid, f"%{account.strip()}%"] * 2 + entity_params
        if kw.strip():
            conditions.append(f"(summary ilike ? or trade_no ilike ? or {flow_remarks.SEARCH})")
            params += [f"%{kw.strip()}%"] * 2 + [cid, f"%{kw.strip()}%"]
        filters, bindings, zoned = _flow_filters(time_from, time_to, min_amount, max_amount, currency)
        from app import confirmed_totals, funds_projection, source_ledger
        if zoned and not source_ledger.any_zoned(cid, " and ".join(conditions), params):
            raise ServiceError(422, "time_basis_incomparable", "当前范围没有可与UTC窗口比较的显式时区记录")
        conditions += filters
        params += bindings
        where = " and ".join(conditions)
        # effective_visible_flows preserves one row per case/id: its source is flows
        # with existence filters and endpoint/entity joins on unique keys.
        chosen, chosen_params, financial = source_ledger.visible_selection(cid, where, params)
        listing = funds_projection.ledger_page(
            chosen, chosen_params, page_size, (page - 1) * page_size,
            payload=("select * from visible_flow_rows(?,?::bigint[])", [cid]), observations=granularity == "observations", order=FLOW_ORDERS[sort],
            financial=financial)
        if sort.startswith("amount") and not currency and listing.currencies > 1:
            raise ServiceError(422, "currency_required", "所选范围有多个币种，按金额排序须指定币种")
        rows, funds, selected = listing.rows, listing.funds, listing.selected
        from app import event_resolution
        events = {item["flow_id"]: item for item in event_resolution.members(cid, [str(row["id"]) for row in rows])}
        revision = analysis_snapshot.revision(cid)
        source_ledger.decorate(cid, rows)
        certain = confirmed_totals.Reading(cid)
        certainty = (confirmed_totals.whole_case(certain, selected) if len(conditions) == 1
                     else confirmed_totals.selected(certain, financial.selection, chosen_params, selected))
        waiting = {row["id"] for row in rows if confirmed_totals.is_open(certain, row["id"])}
        time_precision.show_midnights(cid, rows)
        flow_remarks.add(cid, rows)
        row_amounts.add(cid, rows)
    return {"case_id": case_id, "total": listing.total, "page": page, "page_size": page_size, "funds": funds, "analysis_revision": revision,
            "cnt": selected["cnt"], "amount_totals": selected["amount_totals"], **_with_support(certain, certainty, rows=bool(rows)),
            "items": [{**preview_flow(row), **({"undecided": True} if row["id"] in waiting else {}), "source_remarks": row.get("source_remarks", ""), "amount_basis": row.get("amount_basis", ""), "id": str(row["id"]), "case_id": str(row["case_id"]),
                       "analysis_revision": revision, "observation_count": row.get("observation_count", 1),
                       "observation_ids": row.get("observation_ids", [str(row["id"])]),
                       "source_ledger": row.get("source_ledger"),
                       "granularity": "observation" if granularity == "observations" else "confirmed_event" if row["fact_status"] == "confirmed" else "unresolved_observation",
                       "mirror_role": row.get("mirror_role"),
                       "mirror_peer_id": str(row["mirror_peer_id"]) if row.get("mirror_peer_id") is not None else None,
                       "same_side_role": row.get("same_side_role"),
                       "same_side_kept_id": str(row["same_side_kept_id"]) if row.get("same_side_kept_id") is not None else None,
                       "event_id": events.get(str(row["id"]), {}).get("event_id"),
                       "event_state": events.get(str(row["id"]), {}).get("status", "unknown"),
                       "batch_id": str(row["batch_id"]) if row["batch_id"] is not None else None,
                       **{field: row.get(field) or "" for field in ("payer_display_account", "payee_display_account", "self_display_account", "raw_payer_account", "raw_payee_account", "raw_self_account",
                           "payer_card", "payee_card", "self_card", "payer_source_account", "payee_source_account", "self_source_account",
                           "payer_card_state", "payee_card_state", "self_card_state")}} for row in rows]}


def first_page(case_id):
    """The transactions as a case opens with them (``api.v1.flows`` without a parameter)."""
    return flows(case_id, "", "", 1, 50, "events", time_from="", time_to="", min_amount=None, max_amount=None, currency=None,
                 sort="time_desc")


def _reading_notes(row):
    """What the reading of one original row left out of the payment, one sentence each: a clock that is not its time,
    a 同上 that names nobody, and another own number the row writes (identity_complement)."""
    from app import identity_complement

    details = json.loads(row["details_json"] or "{}")
    place = f"原第 {row['member_row']} 行：" if row["member_row"] is not None else ""
    notes = []
    read = json.loads(details.get("table_structure_basis") or "{}")
    notes += [read[kind] for kind in ("clock", "ditto") if read.get(kind)]
    notes += [details[row_amounts.TOLD]] if row_amounts.TOLD in details else []
    marks = json.loads(details.get(identity_complement.CONFLICT_FIELD) or "[]")
    others = dict.fromkeys(mark["heading"] for mark in marks if mark.get("kind") == "differs" and mark.get("heading")
                           and not re.search("对方|对手|对端|付款|收款|转出|转入", mark["heading"]))
    taken = details.get("source_account_column")
    if others:
        notes.append("、".join(f"「{heading}」" for heading in others) + "写有另一个号码，本方账号取自"
                     + (f"「{taken}」" if taken and taken != "mapped_self_account" else "另一列"))
    return [f"{place}{note}。" for note in notes]


@analysis_snapshot.beside_writes("flow_sources", whole_case=False)
def flow_sources(case_id, flow_id, page=1, page_size=50):
    from app import bank_posting_pairs
    from .imports import source_is_available

    with db.read_lock():
        cid = require_case(case_id)
        if len(flow_id) > 19 or int(flow_id) > 9_223_372_036_854_775_807 or not raw_query(
                "select id from flows where case_id=? and id=?", [cid, int(flow_id)]):
            raise ServiceError(404, "flow_not_found", "流水不存在或不属于当前案件")
        # Each table is asked for the rows named before, never joined whole: this read runs beside a write that holds
        # the memory, and then every join runs in the order it is written.
        observed = {int(flow_id)}
        for anchor in raw_query("select event_id,pending_group,status from event_members where case_id=? and flow_id=?", [cid, int(flow_id)]):
            if anchor["status"] == "confirmed" and anchor["event_id"] is not None:
                members = "event_id=? and status='confirmed'", anchor["event_id"]
            elif anchor["status"] == "unknown" and anchor["pending_group"] is not None:
                members = "pending_group=? and status='unknown'", anchor["pending_group"]
            else:
                continue
            observed |= {row["flow_id"] for row in raw_query(f"select flow_id from event_members where case_id=? and {members[0]}", [cid, members[1]])}
        observed = sorted(observed)
        named = "flow_id in (select unnest(?::bigint[]))"
        total = raw_query(f"select count(*) n from flow_sources where case_id=? and {named}", [cid, observed])[0]["n"]
        # Read first: a source whose transaction is gone is counted, not listed.
        kept = [row["id"] for row in raw_query("select id from flows where case_id=? and id in (select unnest(?::bigint[]))", [cid, observed])]
        rows = raw_query(f"""select s.*,f.flow_id,f.source_row,f.disposition
                            from flow_sources f join import_sources s on s.source_id=f.source_id and s.case_id=f.case_id
                            where f.case_id=? and f.{named}
                            order by s.imported_at,s.source_id,f.source_row,f.flow_id limit ? offset ?""",
                         [cid, kept, page_size, (page - 1) * page_size])
        shown = [row["flow_id"] for row in rows]
        originals = {row["id"]: row for row in raw_query(
            "select id,amount,balance,currency,self_account from flows where case_id=? and id in (select unnest(?::bigint[]))", [cid, shown])}
        from .. import assumed_currency
        unstated = assumed_currency.notes(cid, shown)
        states = {row["flow_id"]: row for row in raw_query(
            f"select flow_id,event_id,status,reason,pending_group from event_members where case_id=? and {named}", [cid, shown])}
        proofs = {row["event_id"]: row["evidence_json"] for row in raw_query(
            "select event_id,evidence_json from resolved_events where case_id=? and event_id in (select unnest(?::varchar[]))",
            [cid, [row["event_id"] for row in states.values() if row["status"] == "confirmed" and row["event_id"] is not None]])}
        records = {(row["source_id"], row["record_no"]): row for source in sorted({row["source_id"] for row in rows})
                   for numbers in [[row["source_row"] for row in rows if row["source_id"] == source]]
                   for row in raw_query("""select source_id,record_no,member_path,source_row member_row,details_json from import_records
                       where case_id=? and source_id=? and record_no between ? and ? and record_no in (select unnest(?::bigint[]))""",
                                        [cid, source, min(numbers), max(numbers), numbers])}
        for row in rows:
            original, state = originals[row["flow_id"]], states.get(row["flow_id"], {})
            record = records.get((row["source_id"], row["source_row"]), {})
            row.update({f"observation_{to}": original[of] for to, of in (
                ("amount", "amount"), ("balance", "balance"), ("currency", "currency"), ("account", "self_account"))},
                       **{name: record.get(name) for name in ("member_path", "member_row", "details_json")},
                       current_event_state=state.get("status"), current_event_reason=state.get("reason"),
                       current_pending_group=state.get("pending_group"),
                       current_event_proof=proofs.get(state.get("event_id")) if state.get("status") == "confirmed" else None)
        items = []
        for row in rows:
            proof = json.loads(row["current_event_proof"]) if row["current_event_proof"] else None
            pair_proof = ({bank_posting_pairs.PROOF_FIELD: row["current_event_proof"]}
                          if proof and proof.get("policy") == bank_posting_pairs.POLICY else {})
            from .. import bank_single_postings
            if proof and proof.get("policy") == bank_single_postings.POLICY:
                pair_proof[bank_single_postings.PROOF_FIELD] = row["current_event_proof"]
            if row["current_pending_group"] and row["current_event_state"] == "unknown":
                field = bank_single_postings.PENDING_FIELD if (row["current_event_reason"] or '').startswith('single_posting_') else bank_posting_pairs.PENDING_FIELD
                pair_proof[field] = row["current_event_reason"]
            items.append({key: row[key] for key in ("source_id", "filename", "sha256", "size_bytes", "mode", "sheet",
                                                   "row_kind", "source_row", "parser_version", "disposition", "origin")})
            currency, note = unstated.get(row["flow_id"], (row["observation_currency"], None))
            items[-1].update(observation_flow_id=str(row["flow_id"]),
                             observation_amount=amount(row["observation_amount"]) if row["observation_amount"] is not None else None,
                             observation_balance=amount(row["observation_balance"]) if row["observation_balance"] is not None else None,
                             observation_currency=currency, observation_account=row["observation_account"])
            items[-1].update(mapping=json.loads(row["mapping_json"]), imported_at=row["imported_at"].isoformat(timespec="seconds") + "Z",
                             source_available=source_is_available(case_id, row["source_id"]), member_path=row["member_path"],
                             member_row=row["member_row"], record_details={**(json.loads(row["details_json"]) if row["details_json"] else {}), **pair_proof, **({"currency_note": note} if note else {}),
                                 **({"current_event_state": row["current_event_state"], "current_event_reason": row["current_event_reason"]}
                                    if (row["current_event_reason"] or '').startswith('single_posting_') else {}),
                                 **({"current_event_state": "unknown", "current_event_reason": "time_basis_incomparable"}
                                    if row["current_event_reason"] == "time_basis_incomparable" else
                                    {"current_event_state": "conflict"} if row["current_event_state"] == "conflict" else {})})
        from .. import account_keys
        readings = [*account_keys.readings(cid, observed), *dict.fromkeys(note for row in rows for note in _reading_notes(row))]
    return {"case_id": case_id, "flow_id": flow_id, "items": items, "total": total, "page": page, "page_size": page_size,
            "account_readings": readings}
