"""What a payment's originals write in a remark column that is not its summary (the 备注 beside 摘要说明 of a feedback form).

The text stands with the import record: among its bounded excerpts (table_import._row_field_evidence), or under FIELD
where it is too long for them. It is no part of the payment: whether two rows are one payment, and every amount,
direction and status, are read as if the column were not there. It is shown beside the summary under its own heading,
and searched with it."""
from . import db

FIELD = "source_remarks"
_LONGEST = 600


def _sql(links, records):
    """The remarks of the payments in ``links``, from ``records``; only a record with a remark is parsed."""
    return f"""with records as (select f.case_id,f.flow_id,r.details_json details from {records} r join {links} f
            on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no
        where r.disposition<>'removed' and (contains(r.details_json,'\\"field\\":\\"remark\\"') or contains(r.details_json,'"{FIELD}"'))),
    cells as (select case_id,flow_id,unnest(from_json(json_extract_string(details,'$.source_field_evidence'),'["json"]')) cell from records
        where contains(details,'\\"field\\":\\"remark\\"')),
    texts as (select case_id,flow_id,json_extract_string(cell,'$.column') heading,trim(json_extract_string(cell,'$.raw')) said from cells
        where json_extract_string(cell,'$.field')='remark')
    select distinct case_id,flow_id,heading||'：'||said remark from texts
        where regexp_matches(said,'[\\p{{L}}\\p{{N}}]') and lower(said) not in ('无','null','\\n','n/a','none')
    union select case_id,flow_id,json_extract_string(details,'$.{FIELD}') from records where contains(details,'"{FIELD}"')"""


VIEW_SQL = "create or replace view flow_remarks as " + _sql("flow_sources", "import_records")
# A condition on rows with an id, for one case and one pattern.
SEARCH = "id in (select m.flow_id from flow_remarks m where m.case_id=? and m.remark ilike ?)"


def shortened(text):
    """A remark as a record keeps it; the original holds the rest."""
    return text if len(text) <= _LONGEST else text[:_LONGEST] + "……（其余见原件）"


def of(case_id, ids):
    """{payment: its remarks, one line} of these payments. Their records are found first: a page reads no other."""
    links = db.q_raw("select source_id,source_row from flow_sources where case_id=? and flow_id in (select unnest(?::bigint[]))",
                     [int(case_id), sorted({int(number) for number in ids})]) if ids else []
    if not links:
        return {}
    chosen = """(select * from import_records where case_id=? and source_id in (select unnest(?::varchar[])) and record_no in (select unnest(?::bigint[])))"""
    wanted = "(select * from flow_sources where case_id=? and flow_id in (select unnest(?::bigint[])))"
    rows = db.q_raw(f"select flow_id,string_agg(remark,'；' order by remark) said from ({_sql(wanted, chosen)}) group by flow_id",
                    [int(case_id), sorted({row["source_id"] for row in links}), sorted({row["source_row"] for row in links}),
                     int(case_id), sorted({int(number) for number in ids})])
    return {row["flow_id"]: row["said"] for row in rows}


def add(case_id, rows):
    """Give each row that has them its remarks, beside its summary."""
    said = of(case_id, [row["id"] for row in rows])
    for row in rows:
        if remark := said.get(int(row["id"])):
            row[FIELD] = remark
    return rows
