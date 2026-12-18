"""Case-scoped queries with lossless storage-to-JSON conversion."""
import datetime
import json
from decimal import Decimal

import duckdb

from app import db, transaction_time
from app.import_coverage import import_coverage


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


def list_cases():
    return {"items": [case_json(row) for row in raw_query("select id,name,created_at from cases order by id")]}


def create_case(name):
    try:
        with db.transaction():
            row = raw_query("insert into cases(name) values (?) returning id,name,created_at", [name])[0]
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
               from (select * from effective_flows where case_id=?) _funds_input""") + """
            select distinct account from (select unnest([payer_account,payee_account]) account from ordinary_facts)
            where coalesce(account,'')<>''""", [case_id])}
        accounts.update(row["account"] for row in raw_query("""
            select distinct account from (
                select unnest([case when l.flow_id is not null then f.payer_account end,
                               case when l.flow_id is not null then f.payee_account end,
                               case when l.flow_id is not null then f.self_account end,
                               f.source_counter_id]) account
                from effective_visible_flows f left join source_ledger_index l
                  on l.case_id=f.case_id and l.flow_id=f.id where f.case_id=?)
            where coalesce(account,'')<>''""", [case_id]))
        return len(accounts)


def stats(case_id):
    """The case's statistics as stored for its current revision (app/stats_cache.py); never waits for a writer."""
    from app import stats_cache
    if len(case_id) > 10 or int(case_id) > 2_147_483_647:
        require_case(case_id)
    found = stats_cache.read(int(case_id), "v1")
    if found is stats_cache.MISSING:
        require_case(case_id)
    answer, status = found
    if answer is None:
        raise ServiceError(503, "stats_computing", "统计计算中，请稍后刷新")
    answer["case_id"] = case_id
    return answer if status == stats_cache.CURRENT else {**answer, "stats_status": status}


def compute_stats(cid):
    """One case's statistics in the caller's read view (a snapshot, or the shared connection under a loan)."""
    from app import analysis_snapshot, evidence_resolution, event_resolution, funds_projection
    source = "select * from effective_flows where case_id=?"
    funds = funds_projection.summary(source, [cid])
    fields = funds_projection.summary(source, [cid], selected=True)
    rows = raw_query("""select (select count(*) from batches where case_id=?) batches,
        (select count(*) from flows where case_id=?) raw_flows""", [cid, cid])
    row = rows[0]
    row["flows"] = fields["cnt"]
    from app import source_ledger
    row["source_ledger"] = source_ledger.summary(cid)
    row["accounts"] = account_count(cid)
    coverage = import_coverage(cid, known_excluded=row.pop("raw_flows") - funds["observation_count"] - source_ledger.nonpositive_count(cid))
    resolution = evidence_resolution.summary(cid)
    return {"case_id": str(cid), "funds": funds, "event_summary": event_resolution.summary(cid),
            "analysis_revision": analysis_snapshot.revision(cid), "statistics_policy": funds_projection.SELECTION_POLICY,
            "resolution": resolution, "resolution_revision": resolution["revision"] if resolution else None,
            **row, "amount_total": fields["total"],
            "currency": fields["amount_totals"][0]["currency"] if len(fields["amount_totals"]) == 1 else None,
            "amount_totals": fields["amount_totals"], "import_coverage": coverage}


TEXT_FIELDS = ("trade_no", "payer_name", "payer_account", "payer_bank", "payee_name", "payee_account",
               "payee_bank", "currency", "summary", "channel", "self_account", "self_name")


def preview_flow(row):
    return {**{field: row.get(field) or "" for field in TEXT_FIELDS},
            **transaction_time.public(row), "amount": amount(row["amount"]) if row["amount"] is not None else None,
            "balance": amount(row["balance"]) if row.get("balance") is not None else None}


def flows(case_id, account, kw, page, page_size, granularity="events"):
    with db._lock:
        cid = require_case(case_id)
        conditions, params = ["case_id=?"], [cid]
        if account.strip():
            conditions.append("""(payer_account ilike ? or payee_account ilike ? or payer_display_account ilike ? or payee_display_account ilike ? or source_counter_account ilike ? or source_counter_id ilike ?
                or self_account ilike ? or raw_self_account ilike ?
                or exists (select 1 from flow_source_card_aliases c where c.case_id=effective_visible_flows.case_id
                    and c.flow_id=effective_visible_flows.id and c.own_card ilike ?)
                or exists (select 1 from resolution_entities e,
                    unnest(json_extract_string(e.details_json,'$.cards[*]')) card(value)
                    where e.case_id=effective_visible_flows.case_id
                      and e.entity_id in (effective_visible_flows.payer_account,effective_visible_flows.payee_account,effective_visible_flows.self_account)
                      and card.value ilike ?)
                or exists (select 1 from resolution_entities e where e.case_id=effective_visible_flows.case_id
                    and e.entity_id in (effective_visible_flows.payer_account,effective_visible_flows.payee_account,effective_visible_flows.self_account)
                    and e.account_number ilike ?))""")
            params += [f"%{account.strip()}%"] * 11
        if kw.strip():
            conditions.append("(summary ilike ? or trade_no ilike ?)")
            params += [f"%{kw.strip()}%"] * 2
        where = " and ".join(conditions)
        from app import funds_projection
        source = f"select * from effective_visible_flows where {where}"
        # effective_visible_flows preserves one row per case/id: its source is flows
        # with existence filters and endpoint/entity joins on unique keys.
        rows, funds = funds_projection.page_with_summary(source, params, page_size, (page - 1) * page_size,
                                                        observations=granularity == "observations", unique_source=True)
        # The same locked selection already counts observations and one row per
        # confirmed event or unresolved observation, including on an empty page.
        total = (funds["observation_count"] if granularity == "observations"
                 else funds["count"]["upper"] + funds.get("folded_observation_count", 0))
        from app import event_resolution, analysis_snapshot
        events = {item["flow_id"]: item for item in event_resolution.members(cid, [str(row["id"]) for row in rows])}
        revision = analysis_snapshot.revision(cid)
        from app import source_ledger
        funds = funds_projection.summary(source_ledger.financial_source(source), params)
        source_ledger.decorate(cid, rows)
    return {"case_id": case_id, "total": total, "page": page, "page_size": page_size, "funds": funds, "analysis_revision": revision,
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


def flow_sources(case_id, flow_id, page=1, page_size=50):
    from app import bank_posting_pairs
    from .imports import source_is_available

    with db._lock:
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


def _register():
    from app import stats_cache
    stats_cache.register("v1", compute_stats)


_register()
