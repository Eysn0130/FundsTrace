"""Retire unsupported duplicate links after a reading or competition changes.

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
                                and r.disposition='unresolved'
                                and (r.reason_code=? or exists (
                                    select 1 from flows t where t.case_id=h.case_id and t.id=h.flow_id
                                      and not exists (select 1 from flow_sources f where f.case_id=t.case_id
                                                      and f.flow_id=t.id)))))""",
            [case_id, case_id, overlap.UNREADABLE_REASON]):
        # v13 could skip a cited row when another number differed or when
        # the linked rows came from two members of the same upload.
        version = overlap.posting_identity_version(row["readings_json"])
        # v14 could omit a rival that the excerpt was never linked to.
        # v15 could miss an equivalent citation or retain a link when a rival arrived later.
        # v16 could lose the original and its citations on withdrawal.
        # v17 could leave a booked observation without a source after the last copy was withdrawn.
        if version < 18:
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


def _posting_facts(row):
    return importer._posting_key(row), row["self_account"] or "", row["self_name"] or ""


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
            groups[_posting_facts(row)].append(row["id"])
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


def _affected_groups(case_id, source_ids):
    """Only collisions touched by a changed posting, in the current active set.

    On withdrawal its old link still locates the key but no longer attests
    the observation. A withdrawn duplicate may be the last readable
    physical replay. A duplicate upload alone does not add a rival.
    """
    candidates = db.q_raw("""
        with changed as materialized (
            select f.flow_id from flow_sources f join import_source_operations o using(case_id,source_id)
            where f.case_id=? and (f.disposition='imported' or not o.active)
              and f.source_id in (select unnest(?::varchar[]))
        ), keys as (
            select trade_no,trade_time,amount,currency from flows
            where case_id=? and coalesce(trade_no,'')<>'' and id in (select flow_id from changed)
            intersect
            select trade_no,trade_time,amount,currency from flows
            where case_id=? and id in (
                select f.flow_id from flow_sources f join import_source_operations o using(case_id,source_id)
                where f.case_id=? and o.active and f.disposition='duplicate')
        ), peers as materialized (
            select f.* from flows f semi join keys using(trade_no,trade_time,amount,currency)
            where f.case_id=?
            qualify count(*) over (partition by trade_no,trade_time,amount,currency)>1
        ), live as (
            select f.flow_id,bool_or(f.disposition='duplicate') has_claim
            from flow_sources f join import_source_operations o using(case_id,source_id)
            where f.case_id=? and o.active and f.flow_id in (select id from peers)
            group by f.flow_id
        )
        select p.*,p.id in (select flow_id from changed) touched,l.has_claim
        from peers p left join live l on p.id=l.flow_id""",
        [case_id, sorted(source_ids), case_id, case_id, case_id, case_id, case_id])
    groups = defaultdict(list)
    for row in candidates:
        if overlap.stated_trade_no(row):
            groups[_posting_facts(row)].append(row)
    competition = {}
    for group in groups.values():
        if not any(r["touched"] for r in group) or not any(r["has_claim"] for r in group):
            continue
        active = [r["id"] for r in group if r["has_claim"] is not None]
        if len(active) > 1:
            competition.update(dict.fromkeys(active, active))
    return competition


# A repeated serial must still be checked as a whole in its physical
# region. Include sibling rows, but not every claim of a large archive.
_AFFECTED_CLAIMS = """
    with touched as materialized (
        select distinct f.case_id,f.source_id,r.member_path,t.trade_no
        from flow_sources f join import_source_operations o using(case_id,source_id)
        join flows t on t.case_id=f.case_id and t.id=f.flow_id
        join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
        where f.case_id=? and o.active and f.disposition='duplicate'
          and f.flow_id in (select unnest(?::bigint[]))
    )
    select f.case_id,f.flow_id,f.source_id,f.source_row record_no,f.disposition
    from touched x join flow_sources f using(case_id,source_id)
    join flows t on t.case_id=f.case_id and t.id=f.flow_id and t.trade_no=x.trade_no
    join import_records r on r.case_id=f.case_id and r.source_id=f.source_id and r.record_no=f.source_row
    where f.disposition='duplicate' and r.member_path=x.member_path
"""


def _copy_candidates(case_id, flow_ids, excluded=()):
    """Locate replays of the physical row which wrote an observation.

    At withdrawal the original link is still present. Once gone, use
    the server's original row-to-flow locator. For older sessions without
    that locator require the receipt to rule out ANY duplicate rows, and
    match the original write transaction too (local flow time vs UTC).
    Missing or ambiguous history cannot turn an excerpt into an original.
    """
    ids = sorted(set(flow_ids))
    if not ids:
        return []
    # In the import transaction the build side is fixed. Stream the large
    # record journals against just the requested links and member positions.
    rows = db.q_raw("""
        with links as materialized (
            select f.* from flow_sources f join import_source_operations o using(case_id,source_id)
            where f.case_id=? and f.flow_id in (select unnest(?::bigint[]))
              and (f.disposition='imported' or (o.active and f.disposition='duplicate'
                   and f.source_id not in (select unnest(?::varchar[]))))
        ), copies as materialized (
            select f.case_id,f.source_id,f.flow_id,r.member_path,r.source_row,r.record_key,
                   m.sha256,r.details_json
            from import_records r join links f on r.case_id=f.case_id and r.source_id=f.source_id
              and r.record_no=f.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            where f.disposition='duplicate' and r.disposition='duplicate' and m.role='table'
        ), positions as (
            select c.*,m.source_id original_id,m.member_path original_path from copies c
            join import_members m on m.case_id=c.case_id and m.sha256=c.sha256 and m.role='table'
        )
        select c.source_id,c.member_path,c.source_row,c.record_key,c.sha256,c.flow_id,c.details_json,
               c.original_path,r.record_key original_key,r.details_json original_details,t.*
        from import_records r join positions c on r.case_id=c.case_id and r.source_id=c.original_id
          and r.member_path=c.original_path and r.source_row=c.source_row
        join flows t on t.case_id=c.case_id and t.id=c.flow_id
        join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        left join links f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
        left join import_sessions u on u.case_id=s.case_id and u.import_id=s.source_id
          and u.sha256=s.sha256 and u.size_bytes=s.size_bytes and u.stage='done'
        where (f.flow_id=c.flow_id and f.disposition='imported' and r.disposition='imported')
           or (not o.active and s.origin='upload' and r.disposition='removed' and r.reason_code='flow_deleted'
               and json_extract_string(u.result_json,'$.source_id')=s.source_id
               and json_extract_string(u.result_json,'$.batch_id')=cast(o.batch_id as varchar)
               and case when json_exists(u.request_json,'$._withdrawn_imported_rows') then
                  json_extract_string(u.request_json,'$._withdrawn_imported_rows."' || r.record_no || '"')
                      =cast(c.flow_id as varchar)
               else t.created_at=cast(timezone('UTC',s.imported_at) as timestamp)
                  and json_extract_string(u.result_json,'$.rows_dup')='0'
                  and try_cast(json_extract_string(u.result_json,'$.ok') as bigint)>0 end)
        order by c.source_id,c.member_path""", [case_id, ids, sorted(excluded)])
    candidates = []
    for row in rows:
        number, sha = row["source_row"], row["sha256"]
        if (row["record_key"] != overlap.table.record_key(row["member_path"], sha, number)
                or row["original_key"] != overlap.table.record_key(row["original_path"], sha, number)):
            continue
        details = json.loads(row["details_json"])
        original = json.loads(row["original_details"])
        if any(not details.get(k) or details[k] != original.get(k) for k in (
                "flow_sha256", "source_ledger_evidence", "source_field_evidence")):
            continue
        # Generic mappings record trade_no for every mapped candidate,
        # including empty vouchers. A specialized mapping records the role
        # explicitly. Neither a voucher nor a fallback is a primary cell.
        basis = details.get("trade_no_basis")
        if basis != original.get("trade_no_basis") or basis not in (None, "source_transaction_id"):
            continue
        scope, prior = details.get("occurrence_scope"), original.get("occurrence_scope")
        if overlap._declared(scope) and overlap._declared(prior) and scope != prior:
            continue
        ledger = json.loads(details["source_ledger_evidence"])
        digest = details["flow_sha256"]
        if (ledger["kind"] != "financial" or not overlap.stated_trade_no(row)
                or not overlap._same_facts(ledger["row"], row)
                or overlap.table.flow_digest(row) != digest):
            continue
        refs = [f for f in json.loads(details["source_field_evidence"])
                if f.get("field") == "trade_no" and f.get("role") == (basis or "trade_no")
                and overlap.table._norm(f["column"]) in overlap._PRIMARY_HEADINGS
                and isinstance(f.get("raw"), str) and f["raw"].strip(" \t") == row["trade_no"]]
        if len(refs) == 1:
            candidates.append(dict(source_id=row["source_id"], member_path=row["member_path"],
                                   source_row=number, flow_id=row["flow_id"], trade_no=row["trade_no"],
                                   sha256=sha, scope=scope, digest=digest,
                                   header=ledger["header_scope"], reference=refs[0]))
    return candidates


def _position(row):
    return row["source_id"], row["member_path"], row["source_row"]


def _evidence(proof, row):
    sid, member, number = _position(row)
    return proof.get(sid, {}).get((member, number))


def _verified_copy(row, originals):
    original = _evidence(originals, row)
    ref = row["reference"]
    # The full region is deliberately retained even when it cites this
    # number. A copy then proves the observation AND carries the veto.
    return (original and original[2] and original[0] == row["header"] and original[3]
            and original[7] + 1 == ref["column_index"] and original[3] == (ref["column"], ref["raw"])
            and ref["raw"].strip(" \t") == row["trade_no"])


def direct_copies(case_id, flow_ids, *, excluded=(), originals=None):
    """Active duplicate positions that can independently stand for a posting.

    Optional originals must be this same comparison's registered _original_rows
    reads, keyed by source and (member, physical row). Never infer a missing read.
    """
    rows = _copy_candidates(case_id, flow_ids, excluded)
    if originals is None:
        originals = _read_originals(case_id, rows)
    return {(*_position(r), r["flow_id"]) for r in rows if _verified_copy(r, originals)}


def _citation_claims(case_id, sources, *, affected=None, pending=None, proof=None):
    """Find each claim and the active evidence for its original and rivals.

    Both ordinary tables and archive members could join without SUPPORT_NOTE.
    A re-upload of an excerpt must prove the link to the actual posting too.
    Include previously unreadable claims only to clarify their pending reason
    when the originals return, never to reinstate a link.
    """
    if affected is None:
        competition = {fid: group for group in _groups(case_id, sources) for fid in group}
        query, args = _CLAIMS, _claim_args(case_id, sources)
    else:
        competition = affected
        query, args = _AFFECTED_CLAIMS, [case_id, sorted(affected)]
    links = db.q_raw(f"""with claims as materialized ({query}), selected as (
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
    where o.active""", [*args, case_id, sorted(competition), overlap.SUPPORT_NOTE])
    origins = defaultdict(list)
    for row in links:
        if row["disposition"] == "imported":
            origins[row["flow_id"]].append(row)
    targets = []
    needed = set()
    for row in links:
        fid = row["flow_id"]
        if row["disposition"] == "imported":
            continue
        if not row["independent"] and (not overlap.pending_kind(row["parser_version"])
                or not overlap.stated_trade_no(row) or row["verified"]
                or row["basis"] in ("none", "legacy_voucher_fallback")):
            continue
        # Same-member reprints and physical replays are not cross-member claims.
        if any((o["source_id"], o["member_path"]) == (row["source_id"], row["member_path"]) or
               (o["sha256"], o["source_row"]) == (row["sha256"], row["source_row"]) for o in origins[fid]):
            continue
        targets.append(row)
        needed.add(fid)
        needed.update(competition.get(fid, ()))

    if proof is None:
        proof = {}
    selected = targets + [r for fid in needed for r in origins[fid]]
    proof.update(_read_originals(case_id, selected, pending=pending))
    # Try another active registration only when the first is absent or
    # unreadable. Multiple copies are alternatives, never extra competitors.
    missing = {fid for fid in needed if not any(
        overlap.citation_status(_evidence(proof, r)) != "original_unreadable" for r in origins[fid])}
    copies = _copy_candidates(case_id, missing)
    if copies:
        attempted = {_position(r) for r in selected}
        extra = [r for r in copies if _position(r) not in attempted]
        for sid, records in _read_originals(case_id, extra, pending=pending).items():
            proof.setdefault(sid, {}).update(records)
    # Preserve the original physical replay even if its file is offline.
    # Only a successful current read can support OTHER rows, however.
    direct = set()
    for r in copies:
        direct.add(_position(r))
        fid = r["flow_id"]
        if fid in missing and _verified_copy(r, proof):
            origins[fid] = [r]
            missing.remove(fid)

    for row in targets:
        if _position(row) in direct:
            continue
        owners = origins[row["flow_id"]]
        if not owners and row["flow_id"] not in competition:
            continue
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


def _pending_original(case_id, source_ids, session, receipt):
    """Bind this writer's not-yet-saved receipt to the single active registration."""
    from . import imports

    sid = session.get("import_id")
    # The parser's session may predate the importing transition. Only the
    # writer's database row below determines the current stage.
    if (sid not in source_ids or receipt.get("source_id") != sid
            or str(session.get("case_id")) != str(case_id) or session.get("owner_token") != imports.OWNER_TOKEN):
        raise import_validation.IntegrityError("Mismatched posting proof session")
    saved = db.q_raw("""select u.*,s.parser_version from import_sessions u
        join import_sources s on u.case_id=s.case_id and u.import_id=s.source_id
            and u.sha256=s.sha256 and u.size_bytes=s.size_bytes
        join import_source_operations o on o.case_id=s.case_id and o.source_id=s.source_id
        where u.case_id=? and u.import_id=? and u.stage='importing' and u.result_json is null
          and u.source_state='retained' and u.owner_token=? and u.sha256=? and u.size_bytes=?
          and o.active and o.batch_id=?""",
        [case_id, sid, imports.OWNER_TOKEN, session.get("sha256"), session.get("size_bytes"), receipt.get("batch_id")])
    if len(saved) != 1:
        raise import_validation.IntegrityError("Posting proof registration changed")
    return saved[0], receipt


def _read_originals(case_id, rows, *, pending=None):
    from . import imports

    members, wanted = defaultdict(dict), defaultdict(lambda: defaultdict(set))
    for r in rows:
        sid, member = r["source_id"], r["member_path"]
        members[sid][member] = r["sha256"]
        wanted[sid][member].add(r["source_row"])
    proof = {}
    for sid, positions in wanted.items():
        if pending and sid == pending[0]["import_id"]:
            session, receipt = pending
        else:
            saved = db.q_raw("""select u.*,s.parser_version from import_sessions u join import_sources s
                on u.case_id=s.case_id and u.import_id=s.source_id and u.sha256=s.sha256 and u.size_bytes=s.size_bytes
                where u.case_id=? and u.import_id=? and u.stage='done' and u.source_state='retained'""",
                [case_id, sid])
            if not saved:
                continue
            session = saved[0]
            receipt = json.loads(session["result_json"] or "{}")
        docs = (receipt.get("table_summary") or {}).get("documents", ())
        proof[sid] = overlap._original_rows(
            session, members[sid], {d["member_path"]: d for d in docs}, positions, session["parser_version"],
            imports._source, exclusivity=True, index_secondary=True, merged=overlap.source_merged_columns(case_id, sid))
        if pending and sid == pending[0]["import_id"] and any(
                (member, n) not in proof[sid] for member, rows in positions.items() for n in rows):
            raise import_validation.IntegrityError("Incomplete current posting proof")
    return proof


def _competition_failure(row, owners, evidence, registered):
    """The excerpt must match the original and rule out every fact-equal rival."""
    def independent(r):
        return overlap.secondary_numbers(evidence(r), r["source_row"], r["trade_no"])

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

    # Rebuild the same field-by-field competition as a fresh upload. The
    # old target cannot inherit support from different fields on each rival.
    readings = {row["flow_id"]: shared}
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
            eligible = set(overlap.own_readings(saved[1]).items())
        else:
            eligible = independent(other)
        fid = other["flow_id"]
        readings[fid] = readings[fid] & eligible if fid in readings else eligible
    target, _ = overlap.unique_number_match(shared, readings)
    if target != row["flow_id"]:
        return "conflicting_field"
    return overlap.UNREADABLE_REASON if missing else None


def _cited_support(case_id, sources, *, affected=None, pending=None):
    """Apply the live two-sided citation and whole-region tests to historical links."""
    proof = {}
    claims = list(_citation_claims(case_id, sources, affected=affected, pending=pending, proof=proof))

    # Only load the posting itself for differing digests. An offset clock
    # may legitimately use T in one export and a space in the other.
    differing = {row["flow_id"] for row, owners in claims if any(row["digest"] != o["digest"] for o in owners)}
    postings = {f["id"]: f for f in db.q_raw(
        "select * from flows where case_id=? and id in (select unnest(?::bigint[]))",
        [case_id, sorted(differing)])} if differing else {}

    def evidence(r):
        return _evidence(proof, r)

    # Preserve the pre-v12 vector exclusions checked by _unproved. In a
    # verified archive a registered number can still rule out a different
    # member that no longer decodes. It cannot attest the match itself.
    legacy = {sid for sid, version in sources.items() if version < 12}
    registered = overlap._stored_numbers(case_id, (
        (other["source_id"], other["member_path"], other["source_row"])
        for row, owners in claims if row["source_id"] in legacy
        for other in row["rivals"] if other and not evidence(other)
        and any(o["source_id"] == other["source_id"] and evidence(o) for o in owners)))

    groups = defaultdict(list)
    for row, owners in claims:
        own = evidence(row)
        if affected is not None and not row["rivals"] and (not own or not own[9]):
            continue
        originals = [own, *(evidence(o) for o in owners)]
        states = {overlap.citation_status(original) for original in originals}
        unread = not owners or "original_unreadable" in states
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
        valid = bool(owners) and states <= {"exclusive", "column_repeat"} and all(
            row["digest"] == o["digest"] or import_validation.duplicate_digest_matches(row["digest"], postings[fid])
            for o in owners)
        if valid and row["rivals"]:
            earlier = registered if row["source_id"] in legacy else {}
            reason = _competition_failure(row, owners, evidence, earlier)
            unread = reason == overlap.UNREADABLE_REASON
            valid = reason is None
        competitors = [(fid, None, o["source_id"], o["member_path"], o["sha256"], o["source_row"], None)
                       for o in owners]
        member = (row["record_no"], fid, row["source_row"], competitors)
        groups[own[9]].append((row, member, valid, unread))

    for key, group in groups.items():
        if affected is not None and not any(row["rivals"] for row, *_ in group):
            continue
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
    changed = _retire_cited(case_id, _cited_support(case_id, sources))
    return bool(groups or changed)


def _retire_cited(case_id, failures, *, retired_flow_ids=None):
    cited = defaultdict(list)
    for row, code in failures:
        cited[code].append((row["source_id"], row["record_no"]))
        if retired_flow_ids is not None and row["disposition"] == "duplicate":
            retired_flow_ids.add(row["flow_id"])
    for code, rows in cited.items():
        _retire_rows(case_id, code, rows, reason=(
            "核对旧重复关联时未能读全原件，原关联已停用。请补齐原件后重新预览核对。" if code == overlap.UNREADABLE_REASON else
            "交易编号在原表区另有引用，或两份原件中的同号行不能逐笔对应。原重复关联已停用，请核对两份原件。"))
    return {sid for rows in cited.values() for sid, _ in rows}


def recheck_affected(case_id, source_ids, *, session=None, receipt=None, retired_flow_ids=None):
    """Return only sources whose current support was retired by this write.

    Call after activation with the writer's session and receipt, or after
    deactivation while the withdrawing links still identify the old keys.
    The caller publishes derived changes once, in the same transaction.
    """
    source_ids = {source_ids} if isinstance(source_ids, str) else set(source_ids)
    if (session is None) != (receipt is None):
        raise import_validation.IntegrityError("Incomplete posting proof session")
    if not source_ids:
        return set()
    if not getattr(db._transaction_state, "depth", 0):
        raise RuntimeError("Rechecking changed support requires the caller's write transaction")
    affected = _affected_groups(case_id, source_ids)
    if not affected:
        return set()
    if session is None and db.q_raw("""select 1 from import_sessions u join import_source_operations o
            on u.case_id=o.case_id and u.import_id=o.source_id
            where u.case_id=? and u.import_id in (select unnest(?::varchar[]))
              and o.active and u.stage='importing' limit 1""", [case_id, sorted(source_ids)]):
        raise import_validation.IntegrityError("Current posting proof receipt missing")
    pending = _pending_original(case_id, source_ids, session, receipt) if session is not None else None
    failures = _cited_support(case_id, {}, affected=affected, pending=pending)
    retired = _retire_cited(case_id, failures, retired_flow_ids=retired_flow_ids)
    # A new competitor cannot leave a booked observation invisible to the
    # next import. Withdrawal settles its own last-link removals separately.
    if session is not None and retired and db.q_raw("""
            select 1 from retired_duplicate_support h join flows t
              on t.case_id=h.case_id and t.id=h.flow_id
            where h.case_id=? and h.source_id in (select unnest(?::varchar[]))
              and h.flow_id in (select unnest(?::bigint[]))
              and not exists (select 1 from flow_sources f join import_source_operations o using(case_id,source_id)
                  where f.case_id=h.case_id and f.flow_id=h.flow_id and o.active)
            limit 1""", [case_id, sorted(retired), sorted(affected)]):
        raise import_validation.IntegrityError("Posting would lose its last active source")
    return retired


def settle_withdrawn_flows(case_id, flow_ids):
    """Settle proven support losses after unlinking, inside the withdrawal.

    Only pass observations known to have lost a managed link. An absent
    historical link is not evidence of withdrawal. The caller rebuilds
    projections and forgets the returned IDs in the same transaction.
    """
    if not getattr(db._transaction_state, "depth", 0):
        raise RuntimeError("Settling withdrawn flows requires a write transaction")
    if not flow_ids:
        return []
    ids = sorted(set(flow_ids))
    # A surviving link must still resolve to a live same-case batch. Do
    # not discard an ambiguous link or guess ownership from a receipt.
    if db.q_raw("""select 1 from flow_sources s
            left join import_source_operations o using(case_id,source_id)
            left join batches b on b.case_id=o.case_id and b.id=o.batch_id
            where s.case_id=? and s.flow_id in (select unnest(?::bigint[]))
              and (b.id is null or not o.active) limit 1""", [case_id, ids]):
        raise import_validation.IntegrityError("Cannot establish remaining posting support")
    db.x("""update flows f set batch_id=owner.batch_id from (
            select s.flow_id,min(o.batch_id) batch_id from flow_sources s
            join import_source_operations o using(case_id,source_id)
            where s.case_id=? and o.active and s.flow_id in (select unnest(?::bigint[]))
            group by s.flow_id) owner
            where f.case_id=? and f.id=owner.flow_id and f.batch_id is distinct from owner.batch_id""",
         [case_id, ids, case_id])
    removed = [r["id"] for r in db.q_raw("""delete from flows f
            where f.case_id=? and f.id in (select unnest(?::bigint[]))
              and not exists (select 1 from flow_sources s where s.case_id=f.case_id and s.flow_id=f.id)
            returning id""", [case_id, ids])]
    if removed:
        db.x("delete from tracked_flows where case_id=? and flow_id in (select unnest(?::bigint[]))",
             [case_id, removed])
    return removed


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

    from . import withdrawn_observations

    changed = retire(case_id, sources)
    removed = withdrawn_observations.settle(case_id)
    if not changed and not removed:
        return False
    analysis_snapshot.invalidate(case_id)
    evidence_resolution.rebuild(case_id)
    event_resolution.rebuild(case_id, changed_sources=retired_sources(case_id), force_full=bool(removed))
    if removed:
        tracing.forget_flows(case_id, removed)
    if db.q_raw("select 1 from trace_requests where case_id=? limit 1", [case_id]):
        tracing.mark_stale(case_id)
        tracing.retire_restored_drawings(case_id)
    return True


def ensure():
    """Run before first read and before an interrupted import can use a stale link."""
    for case_id, sources in _old_sources().items():
        with db.case_headroom("duplicate_support", case_id), db.transaction():
            recheck(case_id, sources)
