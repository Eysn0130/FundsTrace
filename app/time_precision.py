"""Whether a source clock records a time of day, from import time evidence.

Shared by trace review and mirror pairing so both read one precision rule.
"""
from __future__ import annotations

from datetime import time
import json

from . import db, table_import, transaction_time

CHUNK = 4096


def of(trade_time, locator):
    """Return (precision, source_day): 'date', 'date_or_midnight', 'time' or None.

    The retained source cells decide, whatever the table format: cells that write
    only a date give 'date'; a cell that writes a time of day, 00:00:00 included,
    gives 'time'. Evidence that cannot tell them apart leaves a midnight
    'date_or_midnight'.
    """
    stamp = transaction_time.parsed(trade_time)
    if stamp is None:
        return None, None
    midnight = stamp.time() == time.min
    source_day = stamp.date().isoformat()
    unproved_clock = ("date_or_midnight", source_day) if midnight else (None, None)
    if locator.get("time_evidence_limited"):
        return unproved_clock
    evidence = json.loads(locator.get("time_evidence") or "{}")
    inputs = [entry["raw"] for entry in evidence.get("values", ()) if entry["role"] in {"transaction", "unspecified"}]
    if not inputs:
        return unproved_clock
    if all(table_import._date_only(raw) for raw in inputs):
        return ("date", source_day) if midnight else (None, None)
    # Before v2 a workbook date cell whose format showed only the date was written
    # as its midnight, the same text as a cell that writes 00:00:00.
    if (evidence.get("policy") == table_import.table_time_formats.LEGACY_SOURCE_TIME_POLICY
            and locator.get("sheet") and midnight
            and all(table_import._date_only(raw) or raw == transaction_time.text(stamp) for raw in inputs)):
        return unproved_clock
    return "time", None


def day_only(case_id, stamps):
    """Keys of unqualified midnight stamps whose source does not prove a time of day.

    ``stamps`` maps flow IDs to wall-clock values without an explicit offset. A
    midnight with no retained time evidence stays a possible date.
    """
    midnight = {key: stamp for key, stamp in stamps.items()
                if stamp is not None and transaction_time.parsed(stamp).time() == time.min}
    evidence, ids = {}, sorted(map(int, midnight))
    for offset in range(0, len(ids), CHUNK):
        evidence.update((row["flow_id"], row) for row in db.q_raw("""
            select fs.flow_id,
                json_extract_string(r.details_json,'$.source_time_evidence') time_evidence,
                json_extract_string(r.details_json,'$.source_time_evidence_limited') time_evidence_limited,
                json_extract_string(r.details_json,'$.sheet') sheet
            from flow_sources fs
            join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and r.disposition<>'removed'
            qualify row_number() over (partition by fs.flow_id order by
                (session.suffix is not null) desc,(r.disposition='imported') desc,s.source_id,r.record_no)=1""",
            [case_id, ids[offset:offset + CHUNK]]))
    return {key for key, stamp in midnight.items() if of(stamp, evidence.get(int(key)) or {})[0] != "time"}


def unsettled(case_id, point, source_sql, params):
    """IDs, among the records ``source_sql`` selects, of the bare point's own day with no proved time of day (day_only).

    The point has reached such a record's stored midnight but does not prove it
    happened yet (transaction_time.open_day)."""
    midnight = transaction_time.open_day(point)
    if midnight is None:
        return []
    rows = db.q_raw("select id,trade_time from (" + source_sql + ") s where trade_time_utc is null and trade_time=?",
                    [*params, midnight])
    return sorted(day_only(case_id, {row["id"]: row["trade_time"] for row in rows}))
