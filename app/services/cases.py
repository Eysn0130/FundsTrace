"""Case-scoped queries with lossless storage-to-JSON conversion."""
import datetime
import json
from decimal import Decimal

import duckdb

from app import analysis_snapshot, db, transaction_time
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
# Last counts read for each case, by database, case and committed revision.
_COUNTS = {}


def undecided_groups(case_id):
    """Each currency's groups not decided yet, counted as the exported workbook's 待认定组数 is, for the whole case."""
    from app import funds_projection, same_side_pairs
    counts = funds_projection.undecided_by_currency(
        case_id, [row["group_key"] for row in raw_query(
            "select group_key from mirror_groups where case_id=? and verdict is null", [case_id])],
        [group["group_key"] for group in same_side_pairs.undecided_groups(case_id)])
    return [{"currency": currency, "count": count} for currency, count in sorted(counts.items())]


@analysis_snapshot.beside_writes("case_counts")
def _case_counts(cid):
    from app import statement_support
    with db.read_lock():
        if status := statement_support.stale(cid):
            return {"ledgers_unread": status}
        if not raw_query("select 1 from cases where id=?", [cid]):
            return None  # Deleted since the list was read.
        key, revision = (str(db.DB_PATH), cid), analysis_snapshot.revision(cid)
        held = _COUNTS.get(key)
        if held is None or held[0] != revision:
            (_, fields, _), accounts = case_summary(cid)
            held = _COUNTS[key] = revision, {"flow_count": fields["cnt"],
                                             "account_count": account_count(cid) if accounts is None else accounts,
                                             "undecided_groups": undecided_groups(cid)}
        # A recheck can finish without changing the analysis revision.
        from app import account_identity
        return {**held[1], "ledgers_unread": account_identity.unread(cid)}


def list_cases(with_counts=False):
    with db.read_snapshot():
        items = [case_json(row) for row in raw_query("select id,name,created_at from cases order by id")]
    if with_counts:
        # One case at a time, so that other requests are served in between.
        counted = [(item, _case_counts(int(item["id"]))) for item in items]
        items = [{**item, **counts} for item, counts in counted if counts is not None]
    return {"items": items}


def create_case(name):
    try:
        with db.transaction():
            row = raw_query("insert into cases(name) values (?) returning id,name,created_at", [name])[0]
    except duckdb.ConstraintException:
        raise ServiceError(409, "case_name_exists", "案件名已存在，请使用其他名称") from None
    return case_json(row)


# A plan choice only. Neither account identities nor decisions are cached.
_LARGE_COUNTS = 32768
_EXTRA_ROWS = 4096
_ACCOUNT_BUDGET = 96 << 20
# Keep the independent count until a serial, memory-constrained run
# establishes where the additional sort and dictionary are worthwhile.
_DENSE_ACCOUNT_INDEX = False


def _extra_accounts(case_id):
    """Endpoints outside the ordinary fact representatives, or None at scale.

    visible_ledger_index can add either end and the account itself.
    Unknown internal transfers can add the latter and resolved counters
    their entity. Project these rows normally: the ledger can still
    rename an endpoint or disprove the apparent internal transfer.
    """
    rows = raw_query(f"""select flow_id from visible_ledger_index where case_id=?
        union all select flow_id from own_transfers where case_id=? and direction='unknown' and own
        union all select flow_id from resolved_endpoints where case_id=? and role='counter'
            and coalesce(entity_id,'')<>'' limit {_EXTRA_ROWS + 1}""", [case_id]*3)
    if len(rows) > _EXTRA_ROWS:
        return None
    if not rows:
        return []
    ids = sorted({row["flow_id"] for row in rows})
    return [row["account"] for row in raw_query(_extra_account_sql("visible_flow_rows(?,?::bigint[])"),
                                                [case_id, ids, case_id])]


def _extra_account_sql(source):
    return f"""select distinct account from (
                select unnest([case when l.flow_id is not null then f.payer_account end,
                               case when l.flow_id is not null then f.payee_account end,
                               case when l.flow_id is not null or f.own_transfer='unknown' then f.self_account end,
                               f.source_counter_id]) account
                from {source} f left join visible_ledger_index l
                  on l.case_id=f.case_id and l.flow_id=f.id where f.case_id=?)
            where coalesce(account,'')<>''"""


def _count_projected(case_id, supplements):
    # Count in the engine. Only the bounded set above crosses Python.
    # totals_cte retains all event and fold competition and avoids
    # ordering rows which cannot belong to any such group.
    from app import funds_projection
    sql = funds_projection.totals_cte("select * from effective_flows where case_id=?")
    [total] = raw_query(sql + """
        select count(distinct account) n from (
            select unnest([payer_account,payee_account]) account from ordinary_facts
            union all select unnest(?::varchar[]) account)
        where coalesce(account,'')<>''""", [case_id, supplements])
    return total["n"]


def _wide_account_set(case_id):
    from app import native
    return native.core is not None and bool(raw_query(
        f"select 1 from flows where case_id=? limit 1 offset {_LARGE_COUNTS-1}", [case_id]))


def _supplements(case_id):
    if _wide_account_set(case_id):
        return _extra_accounts(case_id)


def _dense_count(case_id):
    """Union of two DISTINCT projections without materializing both.

    Keep only visible source keys in a bounded native index. If full,
    count its first rejected key once on the source side and exclude it
    from both neighbouring ranges. Even one key larger than the budget
    advances the boundary. All comparisons use the original UTF-8 bytes.
    """
    from app import funds_projection, native
    source = _extra_account_sql("effective_visible_flows")
    ordinary = funds_projection.totals_cte("select * from effective_flows where case_id=?") + """
        select distinct account from (select unnest([payer_account,payee_account]) account from ordinary_facts)
        where coalesce(account,'')<>''"""
    budget = min(_ACCOUNT_BUDGET, max(8 << 20, db.spare_memory() // 8))
    total, lower = 0, None
    while True:
        index = native.core.SourceAccounts(budget)
        cut = None
        bounds = "" if lower is None else " and encode(account)>encode(?)"
        params = [case_id] if lower is None else [case_id, lower]
        sql = source + bounds + " order by encode(account)"
        with db.raw_rows(sql, params, batches=True) as pages:
            for rows in pages:
                used = index.include(rows)
                total += used
                if used != len(rows):
                    cut = rows[used][0]
                    total += 1
                    break
        if cut is not None:
            bounds += " and encode(account)<encode(?)"
            params = [*params, cut]
        with db.raw_rows(ordinary + bounds, params, batches=True) as pages:
            for rows in pages:
                total += index.additional(rows)
        if cut is None:
            return total
        del index
        lower = cut


def case_summary(case_id):
    """The caller holds one snapshot or the writers' lock."""
    from app import financial_membership, funds_projection
    with financial_membership.fixed(case_id):
        if financial_membership.scoped(case_id, "scoped_case_rows"):
            extra = _extra_accounts(case_id)
        else:
            extra = _supplements(case_id)
        if extra is not None:
            return funds_projection.case_totals(case_id, extra)
    return funds_projection.summaries(
        "select * from effective_flows where case_id=?", [case_id], unique=True), None


def account_count(case_id):
    """Count the original ordinary/source account set in one read view.

    The two account sets are read one after the other and joined here: the
    fact projection and the visible records at once do not fit a large case's
    budget, which may not spill.
    """
    from app import funds_projection, native
    with db.read_lock():
        if _wide_account_set(case_id):
            extra = _extra_accounts(case_id)
            if extra is not None:
                return _count_projected(case_id, extra)
            if _DENSE_ACCOUNT_INDEX:
                try:
                    return _dense_count(case_id)
                except native.core.Declined:
                    pass
        accounts = {row["account"] for row in raw_query(funds_projection.cte(
            """select case_id,id,amount,currency,balance,payer_account,payee_account
               from (select * from effective_flows where case_id=?) _funds_input""", unique=True) + """
            select distinct account from (select unnest([payer_account,payee_account]) account from ordinary_facts)
            where coalesce(account,'')<>''""", [case_id])}
        accounts.update(row["account"] for row in raw_query(_extra_account_sql("effective_visible_flows"), [case_id]))
        return len(accounts)


@analysis_snapshot.beside_writes("ledger_status", whole_case=False)
def ledger_status(case_id):
    """The same snapshot as the canvas indicator, without reading a page or recalculating totals."""
    from app import account_identity
    cid = require_case(case_id)
    return {"case_id": str(cid), "analysis_revision": analysis_snapshot.revision(cid),
            "ledgers_unread": account_identity.unread(cid)}


@analysis_snapshot.beside_writes("case_pairs")
def candidate_pairs(case_id, group_key, offset, limit, anchor, *, same_side):
    """The candidate page and revision must describe one committed reading."""
    from app import mirror_pairs, same_side_pairs, statement_support
    cid = require_case(case_id)
    reader = same_side_pairs if same_side else mirror_pairs
    page = reader.pair_page(cid, group_key, offset, limit, anchor)
    if page is None:
        raise ServiceError(404, "same_side_group_changed", "同侧待核分组已变化，请重新打开追踪核对")
    revision = analysis_snapshot.revision(cid)
    # A retained file can disappear or return during the group scan.
    statement_support.require(cid)
    return {**page, "analysis_revision": revision}


@analysis_snapshot.beside_writes("case_stats")
def stats(case_id):
    from app import account_identity, evidence_resolution, event_resolution, funds_projection
    with db.read_lock():
        cid = require_case(case_id)
        (funds, fields, currency_counts), accounts = case_summary(cid)
        bounds = raw_query(funds_projection.cte("""select case_id,id,amount,currency,balance,trade_time,trade_time_utc
            from (select * from effective_flows where case_id=?) _funds_input""", unique=True)
            + f"select {transaction_time.sql_bounds()} from ordinary_facts", [cid])[0]
        rows = raw_query("""select (select count(*) from batches where case_id=?) batches,
            (select count(*) from flows where case_id=?) raw_flows""", [cid, cid])
        row = rows[0]
        row["flows"] = fields["cnt"]
        from app import source_ledger
        row["source_ledger"] = source_ledger.summary(cid)
        row["accounts"] = account_count(cid) if accounts is None else accounts
        coverage = import_coverage(cid, known_excluded=row.pop("raw_flows") - funds["observation_count"] - source_ledger.nonpositive_count(cid))
        resolution = evidence_resolution.summary(cid)
        return {"case_id": case_id, "funds": funds, "event_summary": event_resolution.summary(cid),
                "ledgers_unread": account_identity.unread(cid),
                "analysis_revision": analysis_snapshot.revision(cid), "statistics_policy": funds_projection.SELECTION_POLICY,
                "resolution": resolution, "resolution_revision": resolution["revision"] if resolution else None,
                "tmin": bounds["tmin"], "tmax": bounds["tmax"], "time_basis": bounds["time_basis"],
                "currency_counts": currency_counts,
                "undecided_groups": undecided_groups(cid),
                **row, "amount_total": fields["total"],
                "currency": fields["amount_totals"][0]["currency"] if len(fields["amount_totals"]) == 1 else None,
                "amount_totals": fields["amount_totals"], "import_coverage": coverage}


TEXT_FIELDS = ("trade_no", "payer_name", "payer_account", "payer_bank", "payee_name", "payee_account",
               "payee_bank", "currency", "summary", "channel", "self_account", "self_name")


def preview_flow(row):
    return {**{field: row.get(field) or "" for field in TEXT_FIELDS},
            **transaction_time.public(row), "amount": amount(row["amount"]) if row["amount"] is not None else None,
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


@analysis_snapshot.beside_writes("case_flows")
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
                or {entities})""")
            params += [f"%{account.strip()}%"] * 8 + [cid, f"%{account.strip()}%"] + entity_params
        if kw.strip():
            conditions.append("(summary ilike ? or trade_no ilike ?)")
            params += [f"%{kw.strip()}%"] * 2
        filters, bindings, zoned = _flow_filters(time_from, time_to, min_amount, max_amount, currency)
        from app import source_ledger
        if zoned and not source_ledger.any_zoned(cid, " and ".join(conditions), params):
            raise ServiceError(422, "time_basis_incomparable", "当前范围没有可与UTC窗口比较的显式时区记录")
        conditions += filters
        params += bindings
        where = " and ".join(conditions)
        # effective_visible_flows preserves one row per case/id: its source is flows
        # with existence filters and endpoint/entity joins on unique keys.
        listing = source_ledger.visible_page(
            cid, where, params, page_size, (page - 1) * page_size,
            observations=granularity == "observations", order=FLOW_ORDERS[sort])
        if sort.startswith("amount") and not currency and listing.currencies > 1:
            raise ServiceError(422, "currency_required", "所选范围有多个币种，按金额排序须指定币种")
        rows, funds, selected = listing.rows, listing.funds, listing.selected
        from app import event_resolution
        events = {item["flow_id"]: item for item in event_resolution.members(cid, [str(row["id"]) for row in rows])}
        revision = analysis_snapshot.revision(cid)
        source_ledger.decorate(cid, rows)
    return {"case_id": case_id, "total": listing.total, "page": page, "page_size": page_size, "funds": funds, "analysis_revision": revision,
            "cnt": selected["cnt"], "amount_totals": selected["amount_totals"],
            "items": [{**preview_flow(row), "id": str(row["id"]), "case_id": str(row["case_id"]),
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


@analysis_snapshot.beside_writes("flow_sources")
def flow_sources(case_id, flow_id, page=1, page_size=50):
    from app import bank_posting_pairs
    from .imports import source_is_available

    with db.read_lock():
        cid = require_case(case_id)
        if len(flow_id) > 19 or int(flow_id) > 9_223_372_036_854_775_807 or not raw_query(
                "select id from flows where case_id=? and id=?", [cid, int(flow_id)]):
            raise ServiceError(404, "flow_not_found", "流水不存在或不属于当前案件")
        selected = """with observed_ids as (
            select ?::bigint flow_id union
            select member.flow_id from event_members anchor join event_members member
                on member.case_id=anchor.case_id and member.event_id=anchor.event_id
            where anchor.case_id=? and anchor.flow_id=?
                and anchor.status='confirmed' and member.status='confirmed'
            union select member.flow_id from event_members anchor join event_members member
                on member.case_id=anchor.case_id and member.pending_group=anchor.pending_group
            where anchor.case_id=? and anchor.flow_id=? and anchor.status='unknown' and member.status='unknown'
                and anchor.pending_group is not null) """
        scope = [int(flow_id), cid, int(flow_id), cid, int(flow_id), cid]
        total = raw_query(selected + "select count(*) n from flow_sources where case_id=? and flow_id in (select flow_id from observed_ids)", scope)[0]["n"]
        rows = raw_query(selected + """select s.*,f.flow_id,f.source_row,f.disposition,r.member_path,r.source_row member_row,r.details_json,em.status current_event_state,em.reason current_event_reason,
                            ev.evidence_json current_event_proof,em.pending_group current_pending_group,
                            original.amount observation_amount,original.balance observation_balance,
                            original.currency observation_currency,original.self_account observation_account
                            from flow_sources f
                            join import_sources s on s.source_id=f.source_id and s.case_id=f.case_id
                            join flows original on original.case_id=f.case_id and original.id=f.flow_id
                            left join event_members em on em.case_id=f.case_id and em.flow_id=f.flow_id
                            left join resolved_events ev on ev.case_id=em.case_id
                                and ev.event_id=case when em.status='confirmed' then em.event_id end
                            left join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
                            where f.case_id=? and f.flow_id in (select flow_id from observed_ids)
                            order by s.imported_at,s.source_id,f.source_row,f.flow_id limit ? offset ?""",
                         [*scope, page_size, (page - 1) * page_size])
        from .. import statement_offsets
        partners = statement_offsets.partners(cid, [v["flow_id"] for v in rows])
        items = []
        for row in rows:
            proof = json.loads(row["current_event_proof"]) if row["current_event_proof"] else None
            pair_proof = ({bank_posting_pairs.PROOF_FIELD: row["current_event_proof"]}
                          if proof and proof.get("policy") == bank_posting_pairs.POLICY else {})
            from .. import bank_single_postings
            if proof and proof.get("policy") == bank_single_postings.POLICY:
                pair_proof[bank_single_postings.PROOF_FIELD] = row["current_event_proof"]
            if row["flow_id"] in partners:
                pair_proof.update(statement_reversal_policy=statement_offsets.POLICY,
                                  statement_reversal_peer=str(partners[row["flow_id"]]))
            if row["current_pending_group"] and row["current_event_state"] == "unknown":
                field = bank_single_postings.PENDING_FIELD if (row["current_event_reason"] or '').startswith('single_posting_') else bank_posting_pairs.PENDING_FIELD
                pair_proof[field] = row["current_event_reason"]
            items.append({key: row[key] for key in ("source_id", "filename", "sha256", "size_bytes", "mode", "sheet",
                                                   "row_kind", "source_row", "parser_version", "disposition", "origin")})
            items[-1].update(observation_flow_id=str(row["flow_id"]),
                             observation_amount=amount(row["observation_amount"]) if row["observation_amount"] is not None else None,
                             observation_balance=amount(row["observation_balance"]) if row["observation_balance"] is not None else None,
                             observation_currency=row["observation_currency"], observation_account=row["observation_account"])
            items[-1].update(mapping=json.loads(row["mapping_json"]), imported_at=row["imported_at"].isoformat(timespec="seconds") + "Z",
                             source_available=source_is_available(case_id, row["source_id"]), member_path=row["member_path"],
                             member_row=row["member_row"], record_details={**(json.loads(row["details_json"]) if row["details_json"] else {}), **pair_proof,
                                 **({"current_event_state": row["current_event_state"], "current_event_reason": row["current_event_reason"]}
                                    if (row["current_event_reason"] or '').startswith('single_posting_') else {}),
                                 **({"current_event_state": "unknown", "current_event_reason": "time_basis_incomparable"}
                                    if row["current_event_reason"] == "time_basis_incomparable" else
                                    {"current_event_state": "conflict"} if row["current_event_state"] == "conflict" else {})})
        from .. import account_keys
        observed = [row["flow_id"] for row in raw_query(selected + "select flow_id from observed_ids", scope[:5])]
        readings = account_keys.readings(cid, observed)
    return {"case_id": case_id, "flow_id": flow_id, "items": items, "total": total, "page": page, "page_size": page_size,
            "account_readings": readings}
