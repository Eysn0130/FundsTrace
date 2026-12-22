"""Settle a previous managed withdrawal without treating silence as withdrawal."""
from collections import defaultdict
import json

from .. import db, table_import as table


def _withdrawn(case_id):
    """A linked excerpt was retired and no link remains. Prove who originally wrote its observation.

    A pre-locator receipt is usable only if every accepted row was new,
    the write instant matches, and exactly one physical row can account
    for the posting. No lookup by amount, file name or storage batch.
    """
    rows = db.q_raw("""
        with pending as materialized (
            select distinct h.flow_id from retired_duplicate_support h
            join import_source_operations o using(case_id,source_id)
            join import_records r using(case_id,source_id,record_no)
            where h.case_id=? and o.active and r.disposition='unresolved'
              and not exists (select 1 from flow_sources f where f.case_id=h.case_id and f.flow_id=h.flow_id)
        ), origins as materialized (
            select s.case_id,s.source_id,o.batch_id,s.imported_at,u.request_json,u.result_json
            from import_source_operations o join import_sources s using(case_id,source_id)
            join import_sessions u on u.case_id=s.case_id and u.import_id=s.source_id
                and u.sha256=s.sha256 and u.size_bytes=s.size_bytes and u.stage='done'
            where o.case_id=? and not o.active and s.origin='upload'
              and json_extract_string(u.result_json,'$.source_id')=s.source_id
              and json_extract_string(u.result_json,'$.batch_id')=cast(o.batch_id as varchar)
              and try_cast(json_extract_string(u.result_json,'$.ok') as bigint)>0
        )
        select t.*,r.source_id,r.record_key,r.member_path,r.source_row,m.sha256,r.details_json
        from flows t join pending p on p.flow_id=t.id
        join origins u on u.case_id=t.case_id
        join import_records r on r.case_id=u.case_id and r.source_id=u.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        where t.case_id=? and r.disposition='removed' and r.reason_code='flow_deleted' and m.role='table'
          and case when json_exists(u.request_json,'$._withdrawn_imported_rows') then
              json_extract_string(u.request_json,'$._withdrawn_imported_rows."' || r.record_no || '"')=cast(t.id as varchar)
          else t.created_at=cast(timezone('UTC',u.imported_at) as timestamp)
              and json_extract_string(u.result_json,'$.rows_dup')='0' end
    """,
        [case_id, case_id, case_id])
    from . import import_posting_overlap as overlap
    positions = defaultdict(list)
    for row in rows:
        info = json.loads(row["details_json"])
        if (info.get("flow_sha256") != table.flow_digest(row)
                or row["record_key"] != table.record_key(row["member_path"], row["sha256"], row["source_row"])):
            continue
        ledger = json.loads(info.get("source_ledger_evidence") or "{}")
        if ledger.get("kind") != "financial" or not overlap._same_facts(ledger["row"], row):
            continue
        positions[row["id"]].append(row)
    return [candidates[0] for candidates in positions.values() if len(candidates) == 1]


def settle(case_id):
    """Archive the former observation alongside its rejected claim, never as live evidence."""
    from . import duplicate_support

    if not db.q_raw("select 1 from retired_duplicate_support where case_id=? limit 1", [case_id]):
        return []
    gone = _withdrawn(case_id)
    for row in gone:
        db.x("""update retired_duplicate_support h set details_json=json_merge_patch(h.details_json,
                  json_object('_withdrawn_observation',json_object('original',?, 'record_key',?,
                    'flow',to_json(t),'amount',cast(t.amount as varchar),'balance',cast(t.balance as varchar))))
                from flows t where h.case_id=? and t.case_id=h.case_id and t.id=h.flow_id and h.flow_id=?""",
             [row["source_id"], row["record_key"], case_id, row["id"]])
    if gone:
        return duplicate_support.settle_withdrawn_flows(case_id, [r["id"] for r in gone])
    return []


def unlinked(case_id, keys):
    """Return compatible booked observations with no link, never as support.

    A missing historical locator does not prove a withdrawal. Restrict the
    lookup to this import's signed clock, amount, currency and endpoints.
    """
    from . import import_posting_overlap as overlap
    if not db.q_raw("select 1 from flows t where t.case_id=? and not exists "
                    "(select 1 from flow_sources f where f.case_id=t.case_id and f.flow_id=t.id) limit 1", [case_id]):
        return {}
    rows = db.q_raw("""
        select v.* from flows v semi join (
          select unnest(?::boolean[]) is_utc,unnest(?::timestamp[]) tm,
            unnest(?::decimal(38,2)[]) amt,unnest(?::varchar[]) cur,
            unnest(?::varchar[]) payer,unnest(?::varchar[]) payee
        ) w on (v.trade_time_utc is not null)=w.is_utc and coalesce(v.trade_time_utc,v.trade_time)=w.tm
          and v.amount=w.amt and v.currency=w.cur
          and coalesce(v.payer_account,'')=w.payer and coalesce(v.payee_account,'')=w.payee
        where v.case_id=? and not exists
          (select 1 from flow_sources f where f.case_id=v.case_id and f.flow_id=v.id)
        """, [*keys, case_id])
    missing = defaultdict(list)
    for row in rows:
        missing[overlap._key(row)].append(row)
    return missing


def dependent_positions(case_id, plan):
    """A reread of the retired excerpt alone must not book its old target.

    Journal numbers can move between containers. Identify this exact
    physical support by member bytes and row, even during P5's temporary
    deactivation of every replaced source. A new match still needs an
    independent active posting.
    """
    rows = db.q_raw("""
        select distinct m.sha256,r.source_row from retired_duplicate_support h
        join import_records r using(case_id,source_id,record_no)
        join import_members m using(case_id,source_id,member_path)
        where h.case_id=? and m.sha256 in (select unnest(?::varchar[]))
          and not exists (select 1 from flows t where t.case_id=h.case_id and t.id=h.flow_id)
        """, [case_id, list({m["sha256"] for m in plan["members"]})])
    return {(row["sha256"], row["source_row"]) for row in rows}
