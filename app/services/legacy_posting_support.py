"""Build an export-only view of local F75 duplicate journals written before posting identity v8."""
import json
from collections import defaultdict

from app import db, import_validation, importer, source_ledger, table_import, table_structure_reading
from . import imports, import_posting_overlap


class Unverified(ValueError):
    """Registrations whose pre-v8 duplicates no retained original can attest.

    The package reader would reject them, so the export names them instead:
    withdrawing such a registration leaves every earlier flow in place.
    """

    def __init__(self, sources):
        super().__init__("unverified F75 records")
        self.sources = tuple(sorted(sources))


class UnsupportedReading(Exception):
    """A frozen request this version cannot replay; its original attests nothing."""


def _replay(original, session, keys):
    """Apply a frozen local request to its own verified original, in its original container."""
    request = json.loads(session["request_json"])
    if (request.get(imports._CONFIRMED_LAYOUT) or request.get(imports._INTAKE_KEY)
            or imports._table_profile(session) not in table_import.READING_PROFILES):
        raise UnsupportedReading(session["import_id"])
    options = imports._run_options(session, request, is_table=True, layout=None, financial_scope=None)
    options.update(imports._reading_options(session, request))
    # A registered v1 source shares v2's headings. The ready-session gate
    # disables structure for v1 and is not a replay of those headings.
    if imports._session_reading(request, table_structure_reading.RECEIPT_KEY) == 1:
        options["structure_reading"] = table_structure_reading.session_reading(2)
    mode, mapping = (request["mode"], request["mapping"]) if request.get("_table_overrides") else (None, None)
    original.seek(0)
    parsed = imports._parse(original, mode, mapping, **options)
    try:
        return {row["_record_key"]: dict(row) for row in parsed[4] if row.get("_record_key") in keys}
    finally:
        imports._close_staging(parsed)


def _same(left, right):
    return (importer._row_key(left) == importer._row_key(right)
            and all((left.get(k) or "") == (right.get(k) or "") for k in ("self_account", "self_name")))


def export_records(case_id):
    """A live duplicate can have been promoted to the surviving imported record.

    The earlier operation supplies its frozen vocabulary, never support.
    No journal or receipt in the case is edited. The package reader checks
    the projected row exactly as it checks every other duplicate.
    """
    earlier, later, created = {}, {}, {}
    for item in db.q_raw("""
            select u.import_id,s.readings_json,o.active,s.imported_at,u.source_state,
                   try_cast(coalesce(json_extract_string(u.request_json,'$._readings.table_structure'),
                                     json_extract_string(u.request_json,'$._table_structure_reading')) as integer) frozen,
                   try_cast(json_extract_string(u.request_json,'$._posting_identity_interpretation') as integer) posting,
                   try_cast(json_extract_string(u.result_json,'$.rows_dup') as bigint) duplicates
            from import_sources s join import_sessions u on u.case_id=s.case_id and u.import_id=s.source_id
               and u.sha256=s.sha256 and u.size_bytes=s.size_bytes
            join import_source_operations o on o.case_id=s.case_id and o.source_id=s.source_id
            where s.case_id=? and s.origin='upload' and s.row_kind='table_record' and u.stage='done'
              and s.readings_json is not null""", [case_id]):
        version = json.loads(item["readings_json"]).get(table_structure_reading.RECEIPT_KEY)
        if version not in table_structure_reading.POLICIES:
            continue
        source = item["import_id"]
        created[source] = item["imported_at"]
        # P5 can advance a label in place, or promote the last duplicate
        # to imported. The committed request and receipt keep the old facts.
        if item["frozen"] and 1 <= item["frozen"] <= len(table_structure_reading.POLICIES):
            version = table_structure_reading.POLICIES[item["frozen"] - 1]
        if version in table_structure_reading.POLICIES[:3] and item["source_state"] == "retained":
            earlier[source] = version
        if item["active"] and item["duplicates"] and (item["posting"] in (6, 7)
                or import_posting_overlap.posting_identity_version(item["readings_json"]) < 8):
            later[source] = version
    if not later:
        return []
    fields = import_validation._STORED_FIELDS
    # Find the linked duplicates on narrow keys first: a case's journals can
    # hold gigabytes of details, and joining them with whole flow rows does
    # not fit the database budget, which may not spill (docs/performance.md).
    candidates = db.con().execute("""
        select d.source_id,d.record_no
        from import_records d
        join flow_sources f on f.case_id=d.case_id and f.source_id=d.source_id and f.source_row=d.record_no
        where d.case_id=? and d.disposition in ('duplicate','imported') and f.disposition=d.disposition
          and d.source_id in (select unnest(?::varchar[]))
          and exists (select 1 from import_records a where a.case_id=d.case_id
                      and a.record_key=d.record_key and a.source_id<>d.source_id)
        order by d.source_id,d.record_no""", [case_id, sorted(later)]).fetchall()

    def wide_rows():
        for start in range(0, len(candidates), 2048):
            chunk = candidates[start:start + 2048]
            yield from db.con().execute(f"""
                select d.source_id,d.record_no,d.record_key,d.details_json,f.flow_id,d.member_path,d.source_row,m.sha256,
                       {','.join('v.' + f for f in fields)}
                from (select unnest(?::varchar[]) source_id, unnest(?::bigint[]) record_no) k
                join import_records d on d.case_id=? and d.source_id=k.source_id and d.record_no=k.record_no
                join flow_sources f on f.case_id=d.case_id and f.source_id=d.source_id and f.source_row=d.record_no
                join flows v on v.case_id=f.case_id and v.id=f.flow_id
                join import_members m on m.case_id=d.case_id and m.source_id=d.source_id and m.member_path=d.member_path
                where f.disposition=d.disposition
                """, [[source for source, _ in chunk], [number for _, number in chunk], case_id]).fetchall()

    mismatches = []
    for source, number, key, encoded, fid, path, pos, digest, *values in wide_rows():
        if table_import.record_key(path, digest, pos) != key:
            raise ValueError("inconsistent source position")
        target, details = dict(zip(fields, values)), json.loads(encoded)
        if import_validation.duplicate_digest_matches(details.get("flow_sha256"), target,
                                                     import_validation.stated_trade_numbers(details)):
            if source_ledger.FIELD not in details:
                continue
            # The flow digest does not cover the owner. Its typed
            # observation must agree as well, even when the digest does.
            ledger = source_ledger.validate(details[source_ledger.FIELD])["row"]
            if (import_validation.duplicate_digest_matches(
                    table_import.flow_digest(ledger), target, (ledger.get("trade_no") or "",))
                    and all((target.get(k) or "") == ledger[k] for k in ("self_account", "self_name"))):
                continue
        mismatches.append((source, number, key, details, fid, target))
    if not mismatches:
        return []
    # An earlier manual interpretation of these same bytes can describe a
    # different posting. Only an earlier record of this target's facts can
    # attest its reading. A removed record has no link and serves only as
    # historical evidence when no active registration still owns the row.
    witnesses = defaultdict(list)
    for old, key, digest, fid, live, path, pos, member in db.con().execute("""
        select r.source_id,r.record_key,json_extract_string(r.details_json,'$.flow_sha256'),f.flow_id,o.active,
               r.member_path,r.source_row,m.sha256
        from import_records r
        join import_source_operations o using(case_id,source_id)
        join import_members m using(case_id,source_id,member_path)
        join import_sources s using(case_id,source_id)
        left join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
        where r.case_id=? and r.source_id in (select unnest(?::varchar[]))
          and r.record_key in (select unnest(?::varchar[]))
          and ((o.active and r.disposition in ('imported','duplicate') and f.disposition=r.disposition)
               or (not o.active and r.disposition='removed' and f.flow_id is null))
        order by o.active desc, r.disposition='imported' desc, s.imported_at desc, r.source_id
        """, [case_id, sorted(earlier), sorted({row[2] for row in mismatches})]).fetchall():
        if table_import.record_key(path, member, pos) == key:
            witnesses[key, digest].append((old, fid, live))
    wanted = defaultdict(set)
    choices = {}
    unverified = set()
    for source, number, key, details, fid, target in mismatches:
        candidates = witnesses[key, table_import.flow_digest(target)]
        matches = [old for old, linked, live in candidates if (not live or linked == fid)
                   and created[old] < created[source]]
        if not matches:
            unverified.add(source)
            continue
        choices[source, number] = matches
        wanted[source].add(key)
        for old in matches:
            wanted[old].add(key)
    # The container, file name and frozen request all belong to one
    # registration. Parse each required source once, never once per pair.
    sessions = {s["import_id"]: s for s in db.q_raw("""
            select import_id,request_json,suffix,filename,sha256,size_bytes,source_state
            from import_sessions where case_id=? and import_id in (select unnest(?::varchar[]))""",
            [case_id, sorted(wanted)])}
    replayed = {}

    def observation(source, key):
        if source not in replayed:
            session = sessions[source]
            try:
                original = imports._source(session, snapshot=True)
            except imports.ServiceError as exc:
                if exc.code not in ("source_missing", "source_changed"):
                    raise
                # A damaged copy cannot attest anything. A second independent
                # registration may still attest the same facts from its own bytes.
                replayed[source] = {}
            else:
                with original:
                    try:
                        replayed[source] = _replay(original, session, wanted[source])
                    except UnsupportedReading:
                        # A reading this version cannot replay attests nothing either.
                        replayed[source] = {}
        return replayed[source].get(key)

    projected = []
    for source, number, key, details, fid, target in mismatches:
        if source in unverified:
            continue
        observed = observation(source, key)
        old = next((candidate for candidate in choices[source, number]
                    if (prior := observation(candidate, key)) is not None and _same(prior, target)), None)
        if (observed is None or old is None
                or table_import.flow_digest(observed) != details.get("flow_sha256")):
            unverified.add(source)
            continue
        extra = import_posting_overlap.historical_additions(observed, target)
        # A later single-column choice cannot replace the original joined
        # summary or manufacture a ledger observation.
        if (not extra and source_ledger.FIELD not in details
                and _same({**observed, "summary": target["summary"]}, target)):
            extra = {"summary": target["summary"] or ""}
        if not extra or not imports._adopt_recorded_reading(
                {"details": details}, observed, earlier[old], extra, policy=later[source]):
            unverified.add(source)
            continue
        projected.append((source, number, imports._json(details)))
    if unverified:
        raise Unverified(unverified)
    return projected
