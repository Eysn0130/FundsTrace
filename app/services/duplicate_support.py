"""Retire unsupported duplicate links made under earlier number proofs.

flow_sources is the current support relation. Retiring a claim cannot
reassign it or add a posting. Only a normal replacement (including P5)
may do that, after checking the whole registration again.
"""
from collections import defaultdict
import json

from .. import analysis_snapshot, db, event_resolution, evidence_resolution, importer, import_validation, same_side_pairs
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
              and (exists (select 1 from flow_sources f where f.case_id=s.case_id
                           and f.source_id=s.source_id and f.disposition='duplicate')
                   or exists (select 1 from retired_duplicate_support h join import_records r
                              using(case_id,source_id,record_no)
                              where h.case_id=s.case_id and h.source_id=s.source_id
                                and r.disposition='unresolved' and r.reason_code=?))""",
            [case_id, case_id, overlap.UNREADABLE_REASON]):
        # v13 could skip a cited row when another number differed or when
        # the linked rows came from two members of the same upload.
        version = overlap.posting_identity_version(row["readings_json"])
        if version < 14:
            sources[row["case_id"]][row["source_id"]] = version
    return sources


_CLAIMS = """
    select case_id,flow_id,source_id,source_row record_no,disposition
    from flow_sources where case_id=? and disposition='duplicate'
      and source_id in (select unnest(?::varchar[]))
    union all
    select h.case_id,h.flow_id,h.source_id,h.record_no,r.disposition
    from retired_duplicate_support h join import_records r using(case_id,source_id,record_no)
    where h.case_id=? and h.source_id in (select unnest(?::varchar[]))
      and r.disposition='unresolved' and r.reason_code=?
"""


def _claim_args(case_id, sources):
    ids = sorted(sources)
    return [case_id, ids, case_id, ids, overlap.UNREADABLE_REASON]


def _groups(case_id, sources):
    """Narrow to real serial collisions before fetching any source records."""
    candidates = db.q_raw(f"""
        with targets as materialized (
            select distinct trade_no, trade_time, amount, currency from flows
            where case_id=? and coalesce(trade_no,'')<>'' and id in (select flow_id from ({_CLAIMS})))
        select f.* from flows f semi join targets using(trade_no,trade_time,amount,currency)
        where f.case_id=?
        qualify count(*) over (partition by trade_no,trade_time,amount,currency)>1""",
        [case_id, *_claim_args(case_id, sources), case_id])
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


def _citation_claims(case_id, sources):
    """Only an imported row can be the root of a cross-member claim.

    Both ordinary tables and archive members could join without SUPPORT_NOTE.
    A re-upload of an excerpt must prove the link to the actual posting too.
    Include previously unreadable claims only to clarify their pending reason
    when the originals return, never to reinstate a link.
    """
    competition = {fid: group for group in _groups(case_id, sources) for fid in group}
    links = db.q_raw(f"""with claims as materialized ({_CLAIMS}), selected as (
        select * from claims
        union all
        select case_id,flow_id,source_id,source_row,disposition from flow_sources
        where case_id=? and disposition='imported' and flow_id in (
            select flow_id from claims union all select unnest(?::bigint[]))
    )
    select f.source_id,r.record_no,r.member_path,r.source_row,m.sha256,f.flow_id,f.disposition,
           s.parser_version,t.trade_no,
           json_exists(r.details_json,'$.{overlap.table.VERIFIED_REFERENCE_OCCURRENCE}') verified,
           json_extract_string(r.details_json,'$.occurrence_scope') as scope,
           json_extract_string(r.details_json,'$.trade_no_basis') as basis,
           json_extract_string(coalesce(h.details_json,r.details_json),'$.flow_sha256') as digest,
           contains(json_extract_string(coalesce(h.details_json,r.details_json),'$.reason'), ?) as independent
    from selected f join import_records r using(case_id,source_id,record_no)
    join import_sources s using(case_id,source_id)
    join import_members m using(case_id,source_id,member_path)
    join import_source_operations o using(case_id,source_id)
    join flows t on t.case_id=f.case_id and t.id=f.flow_id
    left join retired_duplicate_support h on h.case_id=f.case_id and h.source_id=f.source_id and h.record_no=f.record_no
    where o.active""", [*_claim_args(case_id, sources), case_id, sorted(competition), overlap.SUPPORT_NOTE])
    origins = defaultdict(list)
    for row in links:
        if row["disposition"] == "imported":
            origins[row["flow_id"]].append(row)
    for row in links:
        owners = origins[row["flow_id"]]
        if row["disposition"] == "imported" or not owners:
            continue
        # Within-member reprints keep their own proof. Another member of
        # this upload needs the same region checks as a separate upload,
        # unless it replays the very same physical row of the same bytes.
        if any((o["source_id"], o["member_path"]) == (row["source_id"], row["member_path"]) or
               (o["sha256"], o["source_row"]) == (row["sha256"], row["source_row"]) for o in owners):
            continue
        if not row["independent"] and (not overlap.pending_kind(row["parser_version"])
                or not overlap.stated_trade_no(row) or row["verified"]
                or row["basis"] in ("none", "legacy_voucher_fallback")):
            continue
        # A duplicate is never a competing posting's original. If no
        # independent root remains, we cannot exclude that posting.
        rivals = []
        for fid in competition.get(row["flow_id"], ()):
            if fid == row["flow_id"]:
                continue
            for other in origins[fid] or [None]:
                if (other and overlap._declared(row["scope"]) and overlap._declared(other["scope"])
                        and row["scope"] != other["scope"]):
                    continue
                rivals.append(other)
        row["rivals"] = rivals
        yield row, owners


def _citation_originals(case_id, claims):
    from . import imports

    members, wanted = defaultdict(dict), defaultdict(lambda: defaultdict(set))
    for row, owners in claims:
        for r in (row, *owners, *row["rivals"]):
            if r is None:
                continue
            sid, member = r["source_id"], r["member_path"]
            members[sid][member] = r["sha256"]
            wanted[sid][member].add(r["source_row"])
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
        proof[sid] = overlap._original_rows(
            session, members[sid], {d["member_path"]: d for d in docs}, positions, session["parser_version"],
            imports._source, exclusivity=True, index_secondary=True, merged=overlap.source_merged_columns(case_id, sid))
    return proof


def _competition_failure(row, owners, evidence, registered):
    """The excerpt must match the original and rule out every fact-equal rival."""
    serial = overlap._number_reading(row["trade_no"])

    def independent(r):
        eligible = overlap._independent_numbers(evidence(r), r["source_row"], r["trade_no"])
        return {(name, value) for name, value in eligible if overlap._reading_relation(serial, value) == "distinct"}

    def vector(r):
        cells, _ = overlap._named_cells(evidence(r), frozenset())
        return overlap._issued_numbers(cells)

    numbers = vector(row)
    shared = independent(row)
    for owner in owners:
        if overlap.vector_relation(numbers, vector(owner)) != "same":
            return "conflicting_field"
        shared &= independent(owner)
    if not shared:
        return "conflicting_field"

    # Only a field that actually proves the old match can exclude a rival.
    # A different spelling or a possible match is not an exclusion.
    missing = False
    for other in row["rivals"]:
        if other is None:
            missing = True
            continue
        if overlap.citation_status(evidence(other)) == "original_unreadable":
            saved = registered.get((other["source_id"], other["member_path"], other["source_row"]))
            if not saved:
                missing = True
                continue
            alternatives = overlap.own_readings(saved[1])
        else:
            alternatives = dict(independent(other))
        if not any(name in alternatives and overlap._reading_relation(value, alternatives[name]) == "distinct"
                   for name, value in shared):
            return "conflicting_field"
    return overlap.UNREADABLE_REASON if missing else None


def _cited_support(case_id, sources):
    """Apply the live two-sided citation and whole-region tests to historical links."""
    claims = list(_citation_claims(case_id, sources))
    proof = _citation_originals(case_id, claims)

    # Only load the posting itself for differing digests. An offset clock
    # may legitimately use T in one export and a space in the other.
    differing = {row["flow_id"] for row, owners in claims if any(row["digest"] != o["digest"] for o in owners)}
    postings = {f["id"]: f for f in db.q_raw(
        "select * from flows where case_id=? and id in (select unnest(?::bigint[]))",
        [case_id, sorted(differing)])} if differing else {}

    def evidence(r):
        return proof.get(r["source_id"], {}).get((r["member_path"], r["source_row"]))

    # Preserve the pre-v12 vector exclusions checked by _unproved. In a
    # verified archive a registered number can still rule out a different
    # member that no longer decodes. It cannot attest the match itself.
    registered = overlap._stored_numbers(case_id, (
        (other["source_id"], other["member_path"], other["source_row"])
        for row, owners in claims if sources[row["source_id"]] < 12
        for other in row["rivals"] if other and not evidence(other)
        and any(o["source_id"] == other["source_id"] and evidence(o) for o in owners)))

    groups = defaultdict(list)
    for row, owners in claims:
        own = evidence(row)
        originals = [own, *(evidence(o) for o in owners)]
        states = {overlap.citation_status(original) for original in originals}
        unread = "original_unreadable" in states
        if not row["independent"] and not unread and not any(original[3] for original in originals):
            # No primary transaction reference was used (e.g. a voucher alone).
            continue
        if not own or not own[9]:
            if not unread or row["disposition"] == "duplicate":
                yield row, overlap.UNREADABLE_REASON if unread else "conflicting_field"
            continue
        # The region object belongs to one source, member and physical header.
        # Counts alone cannot detect two links swapped within the same group.
        fid = row["flow_id"]
        valid = states <= {"exclusive", "column_repeat"} and all(
            row["digest"] == o["digest"] or import_validation.duplicate_digest_matches(row["digest"], postings[fid])
            for o in owners)
        if valid and row["rivals"]:
            earlier = registered if sources[row["source_id"]] < 12 else {}
            reason = _competition_failure(row, owners, evidence, earlier)
            unread = reason == overlap.UNREADABLE_REASON
            valid = reason is None
        competitors = [(fid, None, o["source_id"], o["member_path"], o["sha256"], o["source_row"], None)
                       for o in owners]
        member = (row["record_no"], fid, row["source_row"], competitors)
        groups[own[9]].append((row, member, valid, unread))

    for key, group in groups.items():
        # A missing counterpart suspends the dependent group, not just the
        # one row we could not read. A retired link cannot complete a group.
        missing = any(unread for _, _, _, unread in group)
        members = [member for _, member, valid, _ in group if valid]
        conflict = not missing and (len(members) != len(group) or not overlap._group_bijection(*key, members, proof))
        if conflict:
            for row, *_ in group:
                yield row, "conflicting_field"
        elif missing or any(row["disposition"] == "unresolved" for row, *_ in group):
            for row, *_ in group:
                if row["disposition"] == "duplicate":
                    yield row, overlap.UNREADABLE_REASON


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
            "核对旧重复关联时未能读全原件，原关联已停用。请补齐原件后重新预览核对。" if code == overlap.UNREADABLE_REASON else
            "交易编号在原表区另有引用，或两份原件中的同号行不能逐笔对应。原重复关联已停用，请核对两份原件。"))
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
            and r.source_id=h.source_id and r.record_no=h.record_no
            and (r.disposition='duplicate' or (r.disposition='unresolved' and r.reason_code=?))""",
         [code, held, sources, numbers, case_id, overlap.UNREADABLE_REASON])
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
