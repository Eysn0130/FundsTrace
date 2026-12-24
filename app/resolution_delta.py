"""Rebuild only the accounts whose sources changed (called by evidence_resolution.rebuild).

What a case's account projection holds about one number depends on the records
that write it and on the numbers a register row, a parent row or one side of a
payment writes beside it. So the changed sources' numbers are widened along
those rows until nothing is added; every record that writes one of them is
replayed, with all registers, through the same ``_project``; and exactly the
endpoints and entities of those numbers are replaced. The rest stands as stored.

Which sources changed is read from the sources, never told by the caller: each
rebuild keeps a digest of what every source contributed, and one of its records
as they were read, withdrawn ones too (``resolution_inputs``).
Without a stored projection that still matches its revision, or where a change
reaches beyond its numbers, ``touched`` returns None and the case is rebuilt whole.
"""
from . import bank_posting_pairs, counterparty, db
from . import evidence_resolution as e

_SIDES = ("payer", "payee", "self", "counter")
_READ = ",".join(f"'$.{key}'" for key in (e.DETAIL_FIELD, "evidence_family", "family_member_sha256"))
_PATHS = ",".join(f"'$.{path}'" for path in ("role", "own_side", "account", "card", "parent", *(
    f"endpoints.{side}.{key}" for side in _SIDES for key in ("account", "card"))))
_SHAPE = "said[1] as role,said[2] own_side,said[3:5] declared,said[6:13] numbers"
# A part this large of the case's records costs as much as the whole.
LARGEST_PART = .5
_JOURNAL = "count(*)||':'||bit_xor(hash(record_no,details_json))||':'||sum(hash(record_no,details_json)::hugeint)"
_ROLES = "('transaction','account','subaccount','manifest')"
_LITERAL_MISSING = r"(lower(token) in ('null','none','nan','n/a') or not regexp_matches(token,'[\pL\pN]'))"


def _written(rows):
    """Every number a row writes, by the group it stands in: one side of one record, or one declaration."""
    sides = ",".join(f"('{side}',numbers[{2 * index + key}])" for index, side in enumerate(_SIDES) for key in (1, 2))
    return f"""select owner,side,token from (
        select owner,side,token,side='self' or side=own_side own from {rows},lateral (values {sides}) v(side,token) where role='transaction'
        union all select owner,'',unnest(declared),true from {rows} where role in ('account','subaccount')
    ) where coalesce(token,'')<>'' and not case when own then {_LITERAL_MISSING} else {counterparty.sql_is_placeholder('token')} end"""


def _read_inputs(case_id):
    """One row per record the projection reads (_EVIDENCE_QUERY's rule for the whole case), without its text."""
    db.x(f"""create or replace temp table _resolution_input as
        with chosen as (
            select r.source_id,r.record_no,r.source_row,r.member_path,m.sha256,f.flow_id,
                try(json_extract_string(r.details_json,[{_READ}])) kept,try(json_keys(r.details_json)) named,
                hash(r.record_no,r.source_row,r.member_path,m.sha256,f.flow_id,r.details_json) digest
            from import_records r join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
            join evidence_sources b on b.case_id=r.case_id and b.source_id=r.source_id and b.active
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            left join (select * from flow_sources where case_id=$case_id) f on f.source_id=r.source_id and f.source_row=r.record_no
            where r.case_id=$case_id and s.parser_version in (select unnest($profiles))
            and (r.disposition in ('auxiliary','imported','duplicate') or exists(
                select 1 from source_ledger_index l where l.case_id=r.case_id and l.flow_id=f.flow_id))
        ), read as (
            select * exclude(kept,named),kept[1] evidence,kept[2] family,kept[3] family_member,
                coalesce(len(named)=len(list_distinct(named)),false) single,try(json_extract_string(kept[1],[{_PATHS}])) said
            from chosen where coalesce(len(named)<>len(list_distinct(named)),true) or coalesce(kept[1],'')<>''
        ) select source_id,record_no,source_row,flow_id,digest,single and coalesce(said[1] in {_ROLES},false) plain,family,{_SHAPE},
            hash(evidence) stated,hash(sha256,coalesce(family,''),coalesce(family_member,member_path)) scope,
            coalesce(flow_id,-row_number() over ()) as owner
        from read""", {"case_id": case_id, "profiles": sorted(e.PROFILES)})


def _digests(case_id):
    """{source: (digest of what it contributes, digest of its records as read)}."""
    return {row["source_id"]: (row["digest"], row["journal"]) for row in db.q_raw(f"""
        with journals as (select source_id,{_JOURNAL} journal
            from import_records where case_id=? group by 1)
        select i.source_id,count(*)||':'||bit_xor(i.digest)||':'||sum(i.digest::hugeint) digest,any_value(j.journal) journal
        from _resolution_input i join journals j using(source_id) group by 1""", [case_id])}


def remember(case_id, digests=None):
    """Keep what each source contributed to the projection just stored."""
    if digests is None:
        _read_inputs(case_id)
        digests = _digests(case_id)
        db.x("drop table _resolution_input")
    db.x("delete from resolution_inputs where case_id=?", [case_id])
    if digests:
        contributed, journals = zip(*digests.values())
        db.x("insert into resolution_inputs select ?,unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::varchar[])",
             [case_id, list(digests), list(contributed), list(journals)])


def _stored(case_id):
    """The stored summary while the projection is the current rules' and unchanged since it was written."""
    rows = db.q_raw("""select r.summary_json,r.revision from resolution_state s
        join resolution_revisions r on r.case_id=s.case_id and r.revision=s.revision
        join resolution_projection_versions v on v.case_id=s.case_id and v.card_version=? where s.case_id=?""",
        [e.CARD_PROJECTION, case_id])
    if not rows:
        return None
    summary = e.json.loads(rows[0]["summary_json"])
    bare = {key: value for key, value in summary.items() if key != "revision"}
    return summary if e._stored_revision(case_id, bare) == rows[0]["revision"] else None


class Touched(e._CaseEvidence):
    """The registers of the case and the records that write a touched number."""
    def __init__(self, case_id, digests):
        super().__init__(case_id)
        self.digests, self.numbers = digests, frozenset()

    def _ranges(self, auxiliary_only):
        last = db.q_raw("select max(ordinal) n from _resolution_replay")[0]["n"] or 0
        for first in range(1, last + 1, e.REPLAY_CHUNK):
            yield "", first, min(first + e.REPLAY_CHUNK - 1, last)

    def _rows(self, source, first, last, auxiliary_only):
        with db._lock:
            return db.con().execute("""select sha256,source_row,details,flow_id,member_path from _resolution_replay
                where ordinal between ? and ? and (not ? or auxiliary) order by ordinal""", [first, last, auxiliary_only]).fetchall()

    def store(self, entities, endpoints, conflicts):
        """Replace the touched part and return the case's summary; None, before any write, where it does not hold."""
        if conflicts != sum(item["state"] == "conflict" for item in endpoints):
            # A source whose own declarations contradict its manifest counts in the summary of the whole case.
            return None
        sides = {(row["flow_id"], row["side"]) for row in db.q_raw("select flow_id,side from _resolution_sides")}
        found = [item for item in endpoints if (item["flow_id"], item["role"]) in sides]
        case_id = self.case_id
        db.x("""delete from resolved_endpoints e where case_id=? and (
            exists(select 1 from _resolution_sides t where t.flow_id=e.flow_id and t.side=e.role)
            or not exists(select 1 from _resolution_input i where i.flow_id=e.flow_id and i.role='transaction'
                          and (e.role<>'counter' or i.numbers[7] is not null)))""", [case_id])
        # Every former key of a number names an entity that writes it, so the aliases divide by number as well.
        db.x("""delete from resolution_subject_aliases where case_id=$case_id and account in (select entity_id
            from resolution_entities where case_id=$case_id and account_number in (select token from _resolution_touched))""", {"case_id": case_id})
        db.x("delete from resolution_entities where case_id=? and account_number in (select token from _resolution_touched)", [case_id])
        entities = [item for item in entities if item["account_number"] in self.numbers]
        e._insert_aliases(case_id, e._subject_aliases(entities))
        e._insert_entities(case_id, entities)
        e._insert_endpoints(case_id, found)
        [stored] = db.q_raw("select count(*) n from resolution_entities where case_id=?", [case_id])
        [counted] = db.q_raw("""select count(*) n,count(*) filter(where state<>'resolved') unresolved,
            count(*) filter(where state='conflict') conflicts from resolved_endpoints where case_id=?""", [case_id])
        [read] = db.q_raw("""select count(*) n,count(*) filter(where role<>'transaction') auxiliary
            from (select distinct scope,source_row,flow_id,stated,role from _resolution_input)""")
        return e._summary(stored["n"], counted["n"], counted["unresolved"], counted["conflicts"], read["auxiliary"], read["n"])

    def close(self):
        for name in ("input", "gone", "written", "touched", "sides", "replay"):
            db.x("drop table if exists _resolution_" + name)


def touched(case_id):
    """The part to replay, the stored summary where no source changed, or None for the whole case."""
    before = {row["source_id"]: (row["digest"], row["journal"]) for row in db.q_raw(
        "select source_id,digest,journal from resolution_inputs where case_id=?", [case_id])}
    summary = _stored(case_id) if before else None
    if summary is None:
        return None
    _read_inputs(case_id)
    now = _digests(case_id)
    changed = sorted(source for source in before.keys() | now.keys() if before.get(source) != now.get(source))
    part = Touched(case_id, now)
    if db.q_raw("select 1 from _resolution_input where not plain limit 1") or not _widen(
            case_id, changed, {source: before[source][1] for source in changed if source in before}):
        part.close()
        return None
    part.numbers = {row["token"] for row in db.q_raw("select token from _resolution_touched")}
    return part


def _widen(case_id, changed, rewritten):
    """Collect the touched numbers, the sides they stand in and the records to replay; False for the whole case.

    ``rewritten`` holds the digest of the records of each changed source the stored projection had read.
    """
    # What a source no longer contributes is still in its journal: a withdrawal marks the records removed.
    kept = {row["source_id"]: row["journal"] for row in db.q_raw(f"""select source_id,
        {_JOURNAL} journal
        from import_records where case_id=? and source_id in (select unnest(?::varchar[])) group by 1""", [case_id, sorted(rewritten)])}
    if kept != rewritten:
        return False
    db.x(f"""create or replace temp table _resolution_gone as
        select kept[2] family,{_SHAPE},-row_number() over () as owner from (
            select kept,try(json_extract_string(kept[1],[{_PATHS}])) said from (
                select try(json_extract_string(details_json,[{_READ}])) kept from import_records
                where case_id=? and source_id in (select unnest(?::varchar[]))))
        where said is not null""", [case_id, sorted(rewritten)])
    # A manifest gives its whole family an institution.
    if db.q_raw("""with families as (select family from _resolution_input where source_id in (select unnest($changed::varchar[]))
            union select family from _resolution_gone), manifests as (
            select family from _resolution_input where role='manifest' union select family from _resolution_gone where role='manifest')
        select 1 from _resolution_input i where i.source_id not in (select unnest($changed::varchar[]))
            and exists(select 1 from families f join manifests m on coalesce(m.family,'')=coalesce(f.family,'')
                       where coalesce(f.family,'')=coalesce(i.family,'')) limit 1""", {"changed": changed}):
        return False
    paired = []
    if db.q_raw("select 1 from _resolution_input where role='manifest' limit 1"):
        paired = [flow_id for pair in bank_posting_pairs.source_role_pairs(case_id) for flow_id in pair["flow_ids"]]
    db.x(f"""create or replace temp table _resolution_written as
        select distinct * from ({_written('_resolution_input')}
        union all select e.flow_id,e.role,unnest([n.account_number,e.endpoint_account,e.endpoint_card])
            from resolved_endpoints e left join resolution_entities n on n.case_id=e.case_id and n.entity_id=e.entity_id
            where e.case_id=?) where coalesce(token,'')<>''""", [case_id])
    # Whole flows whose support changed, that two sources read differently or that a proven bank pair types.
    db.x("""create or replace temp table _resolution_flows as
        select distinct flow_id from _resolution_input where flow_id is not null and (
            source_id in (select unnest($changed::varchar[])) or flow_id in (select unnest($paired::bigint[])))
        union select flow_id from resolved_endpoints where case_id=$case_id and (
            reason='bank_pair_source_role_binding' or reason='conflicting_source_context' and $rewritten)""",
        {"changed": changed, "paired": paired, "case_id": case_id, "rewritten": bool(rewritten)})
    db.x(f"""create or replace temp table _resolution_touched as
        select token from ({_written('_resolution_gone')})
        union select w.token from _resolution_written w where w.owner in (select flow_id from _resolution_flows)
            or w.owner in (select owner from _resolution_input where source_id in (select unnest(?::varchar[])))""", [changed])
    while db.q_raw("""insert into _resolution_touched select distinct w.token from _resolution_written w
            where exists(select 1 from _resolution_written t semi join _resolution_touched using(token) where t.owner=w.owner and t.side=w.side)
              and not exists(select 1 from _resolution_touched t where t.token=w.token) returning 1"""):
        pass
    db.x("""create or replace temp table _resolution_sides as
        select distinct i.flow_id,v.side from _resolution_input i,lateral (values ('payer'),('payee'),('self'),('counter')) v(side)
        where i.role='transaction' and i.flow_id is not null and (v.side<>'counter' or i.numbers[7] is not null)
          and (i.flow_id in (select flow_id from _resolution_flows)
               or exists(select 1 from _resolution_written w semi join _resolution_touched using(token) where w.owner=i.flow_id and w.side=v.side))""")
    db.x("drop table _resolution_flows")
    db.x(f"""create or replace temp table _resolution_replay as
        with chosen as (select source_id,record_no,flow_id,role from _resolution_input i where role<>'transaction'
            or flow_id in (select flow_id from _resolution_sides)
            or flow_id is null and owner in (select owner from _resolution_written semi join _resolution_touched using(token)))
        select * exclude(kept),cast(json_merge_patch('{{}}',json_object('{e.DETAIL_FIELD}',kept[1],
                'evidence_family',kept[2],'family_member_sha256',kept[3])) as varchar) details
        from (select row_number() over (order by c.source_id,c.record_no) ordinal,m.sha256,r.source_row,c.flow_id,r.member_path,
                c.role<>'transaction' auxiliary,json_extract_string(r.details_json,[{_READ}]) kept
            from chosen c join import_records r on r.case_id=? and r.source_id=c.source_id and r.record_no=c.record_no
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path)""", [case_id])
    [size] = db.q_raw("select (select count(*) from _resolution_replay) part,(select count(*) from _resolution_input) whole")
    return size["part"] <= size["whole"] * LARGEST_PART
