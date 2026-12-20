"""Retire unsupported duplicate links made under earlier number proofs.

flow_sources is the current support relation. Retiring a claim cannot
reassign it or add a posting. Only a normal replacement (including P5)
may do that, after checking the whole registration again.
"""
from collections import defaultdict
import json

from .. import analysis_snapshot, db, event_resolution, evidence_resolution, importer, same_side_pairs
from . import import_posting_overlap as overlap


def retired_sources(case_id):
    """The old receipt stays readable. Its revision can no longer authorize a late suggestion."""
    return {r["source_id"] for r in db.q_raw(
        "select distinct source_id from retired_duplicate_support where case_id=?", [case_id])}


def _old_sources(case_id=None):
    sources = defaultdict(dict)
    for row in db.q_raw("""select s.case_id,s.source_id,s.readings_json from import_sources s
            join import_source_operations o using(case_id,source_id)
            where o.active and s.row_kind='table_record' and (?::integer is null or s.case_id=?)
              and exists (select 1 from flow_sources f where f.case_id=s.case_id
                          and f.source_id=s.source_id and f.disposition='duplicate')""",
            [case_id, case_id]):
        # v12 checked local serial collisions; v13 also checks citations
        # on the previously registered side of independent support.
        version = overlap.posting_identity_version(row["readings_json"])
        if version < 13:
            sources[row["case_id"]][row["source_id"]] = version
    return sources


def _groups(case_id, sources):
    """Narrow to real serial collisions before fetching any source records."""
    candidates = db.q_raw("""
        with targets as materialized (
            select distinct trade_no, trade_time, amount, currency from flows
            where case_id=? and coalesce(trade_no,'')<>'' and id in (
                select flow_id from flow_sources where case_id=? and disposition='duplicate'
                and source_id in (select unnest(?::varchar[]))))
        select f.* from flows f semi join targets using(trade_no,trade_time,amount,currency)
        where f.case_id=?
        qualify count(*) over (partition by trade_no,trade_time,amount,currency)>1""",
        [case_id, case_id, sorted(sources), case_id])
    groups = defaultdict(list)
    for row in candidates:
        if overlap.stated_trade_no(row):
            groups[importer._posting_key(row), row["self_account"] or "", row["self_name"] or ""].append(row["id"])
    return [ids for ids in groups.values() if len(ids) > 1]


def _read_missing(case_id, rows):
    """Only the competing physical rows, once per source, under their registered readings."""
    from . import imports

    missing = defaultdict(list)
    for row in rows:
        if row["issued"] is None:
            missing[row["source_id"]].append(row)
    for source, wanted in missing.items():
        saved = db.q_raw("""select u.* from import_sessions u join import_sources s
            on u.case_id=s.case_id and u.import_id=s.source_id and u.sha256=s.sha256 and u.size_bytes=s.size_bytes
            where u.case_id=? and u.import_id=? and u.stage='done' and u.source_state='retained'""",
            [case_id, source])
        if not saved:
            continue
        receipt = json.loads(saved[0]["result_json"] or "{}")
        docs = {d["member_path"]: d for d in (receipt.get("table_summary") or {}).get("documents", ())}
        members = {r["member_path"]: r["member_sha256"] for r in wanted}
        positions = defaultdict(set)
        for r in wanted:
            positions[r["member_path"]].add(r["source_row"])
        originals = overlap._original_rows(saved[0], members, docs, positions, wanted[0]["parser_version"],
                                            imports._source, merged=overlap.source_merged_columns(case_id, source))
        for row in wanted:
            original = originals.get((row["member_path"], row["source_row"]))
            if (named := overlap._named_cells(original, frozenset())) is not None:
                row["issued"] = overlap._issued_numbers(named[0])


def _unproved(case_id, sources):
    groups = _groups(case_id, sources)
    if not groups:
        return
    links = same_side_pairs._rows(case_id, [fid for ids in groups for fid in ids])
    # Only a row which wrote a posting can attest its origin. Two old
    # duplicates of the same excerpt must not vouch for one another.
    origins = {fid: [r for r in links[fid] if r["link_disposition"] == "imported" and not r["verified"]]
               for ids in groups for fid in ids}
    _read_missing(case_id, (r for rows in links.values() for r in rows))
    for ids in groups:
        for fid in ids:
            for row in links[fid]:
                if (row["source_id"] not in sources or row["link_disposition"] != "duplicate"
                        or row["verified"] or row["kind"] not in ("table", "record")):
                    continue
                if reason := _retirement_reason(row, fid, ids, origins):
                    yield row, reason


def _retirement_reason(row, fid, ids, origins):
    # Leave within-registration alignment and exact physical replays alone.
    for owner in origins[fid]:
        if (owner["source_id"] == row["source_id"]
                or (owner["member_sha256"], owner["source_row"]) == (row["member_sha256"], row["source_row"])):
            return None

    # Compare each posting independently. A mismatch excludes a rival, but
    # disproves the old link when it is the target's own number. Neither
    # another candidate nor a missing competitor can undo that disproof.
    relations = {}
    for key in ids:
        eligible = [r for r in origins[key] if not (row["scope"] and r["scope"] and row["scope"] != r["scope"])]
        if eligible:
            relations[key] = {
                overlap.vector_relation(row["issued"], r["issued"])
                if row["issued"] is not None and r["issued"] is not None else "unknown"
                for r in eligible
            }
    if fid not in relations or len(relations) < 2:
        return None
    if "distinct" in relations[fid]:
        return "conflicting_field"
    if "possible" in relations[fid] or any(
            "unknown" in group and "distinct" not in group for group in relations.values()):
        return overlap.NUMBER_UNKNOWN_REASON
    return None


def _cited_support(case_id, sources):
    """Reopen just the earlier independent-support proofs, never ordinary copies.

    The archive receipt identifies an independent-support proof. Plain
    tables also had an equal-row shortcut with no note. In either case,
    verify both complete regions, including rows outside the excerpt.
    """
    from . import imports

    links = db.q_raw("""with claims as (
        select f.flow_id,f.source_id,f.source_row record_no
        from flow_sources f join import_records r on r.case_id=f.case_id
          and r.source_id=f.source_id and r.record_no=f.source_row
        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        where f.case_id=? and f.disposition='duplicate'
          and f.source_id in (select unnest(?::varchar[]))
          and (contains(json_extract_string(r.details_json,'$.reason'), ?)
               or s.parser_version in (select unnest(?::varchar[])))
    )
    select f.source_id,r.record_no,r.member_path,r.source_row,m.sha256,
           f.flow_id,f.disposition, contains(json_extract_string(r.details_json,'$.reason'), ?) as independent
    from flow_sources f join import_records r on r.case_id=f.case_id
      and r.source_id=f.source_id and r.record_no=f.source_row
    join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
    join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
    where f.case_id=? and o.active and f.flow_id in (select flow_id from claims)
      and (f.disposition='imported' or (f.source_id,f.source_row) in (select source_id,record_no from claims))""",
        [case_id, sorted(sources), overlap.SUPPORT_NOTE, sorted(overlap.table.SUPPORTED_PROFILES),
         overlap.SUPPORT_NOTE, case_id])
    origins = defaultdict(list)
    members, wanted = defaultdict(dict), defaultdict(lambda: defaultdict(set))
    for r in links:
        sid, member = r["source_id"], r["member_path"]
        members[sid][member] = r["sha256"]
        wanted[sid][member].add(r["source_row"])
        if r["disposition"] == "imported":
            origins[r["flow_id"]].append(r)
    proof = {}
    for sid, positions in wanted.items():
        saved = db.q_raw("""select u.*,s.parser_version from import_sessions u join import_sources s
            on u.case_id=s.case_id and u.import_id=s.source_id and u.sha256=s.sha256 and u.size_bytes=s.size_bytes
            where u.case_id=? and u.import_id=? and u.stage='done' and u.source_state='retained'""",
            [case_id, sid])
        if not saved:
            continue
        session = saved[0]
        docs = (json.loads(session["result_json"] or "{}").get("table_summary") or {}).get("documents", ())
        rows = overlap._original_rows(session, members[sid], {d["member_path"]: d for d in docs},
                                      positions, session["parser_version"], imports._source, exclusivity=True,
                                      merged=overlap.source_merged_columns(case_id, sid))
        for (member, number), original in rows.items():
            proof[sid, member, number] = original

    def evidence(r):
        return proof.get((r["source_id"], r["member_path"], r["source_row"]))

    for row in links:
        owners = origins[row["flow_id"]]
        if row["disposition"] != "duplicate" or not owners:
            continue
        if any(o["source_id"] == row["source_id"] or
               (o["sha256"], o["source_row"]) == (row["sha256"], row["source_row"]) for o in owners):
            continue
        own = evidence(row)
        if not row["independent"]:
            # A plain table could skip the reference check only on the
            # same physical columns, header row and cell contents.
            owners = [o for o in owners if o["member_path"] == row["member_path"] and
                      (other := evidence(o)) and own and own[0] == other[0] and own[2] is not None
                      and own[2] == other[2] and (own[3] or other[3])]
            if not owners:
                continue
        states = {overlap.citation_status(evidence(r)) for r in (row, *owners)}
        if states - {"exclusive", "column_repeat"}:
            yield row, (overlap.UNREADABLE_REASON if "original_unreadable" in states else "conflicting_field")


_REASONS = {
    "conflicting_field": "同一流水号对应多笔交易，本行独立编号与原关联流水的编号不一致。原重复关联已停用，待核后再办理。",
    overlap.NUMBER_UNKNOWN_REASON: "同一流水号对应多笔交易，区分各笔的编号依据不全或无法核清。原重复关联已停用，待核后再办理。",
}


def retire(case_id, sources=None):
    """In the caller's write transaction. Keep the original decision in the local audit."""
    if sources is None:
        sources = _old_sources(case_id)[case_id]
    if not sources:
        return False
    groups = defaultdict(list)
    earlier = {sid for sid, version in sources.items() if version < 12}
    if earlier:
        for row, reason in _unproved(case_id, earlier):
            groups[reason].append((row["source_id"], row["record_no"]))
        for code, rows in groups.items():
            _retire_rows(case_id, code, rows)
    cited = defaultdict(list)
    for row, code in _cited_support(case_id, sources):
        cited[code].append((row["source_id"], row["record_no"]))
    for code, rows in cited.items():
        _retire_rows(case_id, code, rows, reason=(
            overlap.HOLD_TEXTS[code] if code == overlap.UNREADABLE_REASON else
            "交易编号在原表区另有引用或不能单独核实，原重复关联已停用，请核对两份原件。"))
    return bool(groups or cited)


def _retire_rows(case_id, code, rows, *, reason=None):
    sources, numbers = zip(*rows)
    db.x("""insert into retired_duplicate_support
        select r.case_id,r.source_id,r.record_no,f.flow_id,r.reason_code,r.details_json
        from import_records r join (select unnest(?::varchar[]) source_id,unnest(?::bigint[]) record_no) k
          using(source_id,record_no)
        join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
        where r.case_id=? and r.disposition='duplicate' and f.disposition='duplicate'""", [sources, numbers, case_id])
    held = json.dumps({"flow_sha256": None, "source_ledger_evidence": None, "financial_effect": "undetermined",
                       "validation_issues": code, "counterparty_basis": overlap.BASIS,
                       "reason": reason or _REASONS[code]},
                      ensure_ascii=False)
    db.x("""update import_records r set disposition='unresolved',reason_code=?,
                details_json=json_merge_patch(r.details_json, ?::json)
            from retired_duplicate_support h join (select unnest(?::varchar[]) source_id,unnest(?::bigint[]) record_no) k
              using(source_id,record_no)
            where r.case_id=? and r.case_id=h.case_id
            and r.source_id=h.source_id and r.record_no=h.record_no and r.disposition='duplicate'""",
         [code, held, sources, numbers, case_id])
    db.x("""delete from flow_sources f using retired_duplicate_support h
            join (select unnest(?::varchar[]) source_id,unnest(?::bigint[]) record_no) k using(source_id,record_no)
            where f.case_id=? and f.case_id=h.case_id and f.source_id=h.source_id and f.source_row=h.record_no
            and f.flow_id=h.flow_id and f.disposition='duplicate'""", [sources, numbers, case_id])


def recheck(case_id, sources=None):
    """Inside the writer's transaction, before publishing a restored or newly opened case."""
    from . import tracing

    if not retire(case_id, sources):
        return False
    analysis_snapshot.invalidate(case_id)
    evidence_resolution.rebuild(case_id)
    event_resolution.rebuild(case_id, changed_sources=retired_sources(case_id))
    if db.q_raw("select 1 from trace_requests where case_id=? limit 1", [case_id]):
        tracing.mark_stale(case_id)
        tracing.retire_restored_drawings(case_id)
    return True


def ensure():
    """Run before first read and before an interrupted import can use a stale link."""
    for case_id, sources in _old_sources().items():
        with db.case_headroom("duplicate_support", case_id), db.transaction():
            recheck(case_id, sources)
