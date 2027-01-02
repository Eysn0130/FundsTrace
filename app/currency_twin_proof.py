"""Evidence from the active prints of possible currency copies, inside the ledger's SQL snapshot."""
from . import table_time_formats


# Match the shape checked by table_time_formats.validate_source_time_evidence. A permissive
# cast would silently fill a missing key with NULL, which is a legal value for an offset.
_CLOCK = """{"policy":"VARCHAR","ordinary_time_role":"VARCHAR","values":[{"role":"VARCHAR","column":"VARCHAR",
    "column_index":"INTEGER","raw":"VARCHAR","wall_clock":"VARCHAR","basis":"VARCHAR","offset":"VARCHAR","utc":"VARCHAR"}]}"""


def open_spelling_sql(cell):
    """An opaque bank code can take another print's currency. A currency statement cannot.

    This is a veto only. Do not guess a currency from a label, a substring in a remark,
    or one of the alternatives in an expression like USD/CNY.
    """
    from . import table_import
    # As in the reader, only a bank's private number or a spelling that names
    # no particular currency can be answered. An unlisted letter code can itself
    # name a foreign currency. Exporters also prefix their unread markers.
    neutral = (f"{table_import._NAMES_NO_CURRENCY.pattern}|本外币|多币种|{table_import._FLAG_WITHOUT_CURRENCY}"
               "|(?:[A-Z0-9]+[ _-])*(?:UNREAD|UNREADABLE|UNKNOWN|UNSPECIFIED|UNK|XYZ)")
    codes = "|".join(sorted(table_import._ISO_CURRENCIES | {"RMB", "CNH"}))
    small_iso = ",".join(map(str, sorted(table_import._ISO_NUMBERS_BELOW_100)))
    return f"""case when regexp_full_match({cell},'[0-9]+') then
            try_cast({cell} as integer)<100 and (length({cell})<3 or try_cast({cell} as integer) not in ({small_iso}))
        else regexp_full_match({cell},'{neutral}') and not regexp_matches({cell},'{codes}|FOREIGN|DOLLAR|EURO|YEN') end"""


def print_evidence_sql(records):
    """One row per original file and flow. A whole day overlaps any hour, a damaged proof grants no match.

    SQL counterpart of time_precision.bounded_hour for the day markers among print_links.
    A view may be opened from any read connection. Keep the journal on the streaming side
    and decode only the selected clock cells of candidate markers, never a display note.
    """
    from . import event_resolution, table_import
    day = table_import._WHOLE_DAY
    hour = table_time_formats._HOUR.pattern
    # DuckDB reads a first vector of the wide journal for an empty hash table. In that
    # case alone, give its dynamic filter an impossible record number. The NULL flow
    # cannot join a payment. Even one real link keeps the original key set unchanged.
    return f"""
        with linked as (
            select l.case_id,l.flow_id,l.source_id,r.member_path,l.marker,
                   r.disposition in ('imported','duplicate') standing,
                   case when contains(r.details_json,'"{event_resolution.DETAIL_FIELD}"') then
                       json_extract_string(try_cast(r.details_json as json),'$.{event_resolution.DETAIL_FIELD}') end declaration,
                   case when l.marker is not null then json_extract_string(try_cast(r.details_json as json),
                        ['$.source_time_evidence','$.source_time_evidence_limited']) end clocks
            from {records} r right join (
                select case_id,flow_id,source_id,source_row,marker from print_links
                union all select -1,null,'',-1,null where not exists (select 1 from print_links)
            ) l on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
            where r.disposition is distinct from 'removed'
        ), evidence as materialized (
            select * exclude(clocks),case when clocks[2] is null then try(from_json_strict(clocks[1],'{_CLOCK}')) end proof
            from linked
        ), ordinary as (
            select *,list_filter(proof."values", lambda v: v.role in ('transaction','unspecified')) cells
            from evidence
        ), parts as (
            select * exclude(cells),case when len(cells)=1 then replace(cells[1].raw,'日','日 ')
                when len(cells)=2 and regexp_full_match(cells[1].raw,'{day}') then cells[1].raw||' '||cells[2].raw
                when len(cells)=2 then cells[2].raw||' '||cells[1].raw end literal,
                list_contains(list_transform(cells,lambda v: v.role),proof.ordinary_time_role)
                and len(list_distinct(list_transform(proof."values",lambda v: v.column_index)))=len(proof."values")
                and len(list_filter(cells,lambda v: v."column" is not null and v.basis='source_wall_clock' and v.raw=v.wall_clock
                    and v."offset" is null and v.utc is null and v.column_index>0))=len(cells) selected
            from ordinary
        ), parsed as materialized (
            select case_id,flow_id,source_id,member_path,standing,declaration,marker,selected,proof.policy version,
                regexp_extract(translate(literal,'０１２３４５６７８９　','0123456789 '),
                '^({day})[ T]+{hour}$',['day_text','period','digits','unit']) stamp
            from parts
        ), hours as (
            select case_id,flow_id,source_id,member_path,declaration,case when not coalesce(standing,false) then null
                when marker is null then -1
                when selected and version in ('{table_time_formats.LEGACY_SOURCE_TIME_POLICY}',
                    '{table_time_formats.SHOWN_SOURCE_TIME_POLICY}') then -1
                when version='{table_time_formats.DAY_BOUND_POLICY}' and selected
                    and try_strptime(stamp.day_text,['%Y-%m-%d','%Y/%m/%d','%Y.%m.%d','%Y年%m月%d日','%Y%m%d'])=marker
                then case when stamp.period<>'' and try_cast(stamp.digits as int) between 1 and 11
                           then try_cast(stamp.digits as int)+if(stamp.period='下午',12,0)
                          when stamp.period='' and try_cast(stamp.digits as int)<24 and
                           (stamp.unit in ('时','時') or try_cast(stamp.digits as int) not between 1 and 12)
                           then try_cast(stamp.digits as int) end end h
            from parsed
        )
        select case_id,flow_id,source_id,member_path,min(nullif(h,-1)) earliest,max(h) latest,
               max(declaration) declaration,
               count(h)=count(*) and min(declaration) is not distinct from max(declaration) intact from hours group by all"""
