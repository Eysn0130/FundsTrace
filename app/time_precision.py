"""Whether a source clock records a time of day, from import time evidence.

Shared by trace review and mirror pairing so both read one precision rule.
"""
from __future__ import annotations

from datetime import time
import json
import re

from . import db, table_import, transaction_time

CHUNK = 4096


def of(trade_time, locator):
    """Return (precision, source_day): 'date', 'date_or_midnight', 'time' or None.

    The retained source cells decide, whatever the table format: cells that write
    only a date give 'date'. Any other midnight without an explicit offset is
    'date_or_midnight', whether its cell is text or a workbook date-time: a written
    00:00:00 is mostly a time of day a system dropped and cannot be restored, and
    a transfer at exactly midnight is rare. Read so, a frame only waits for the
    day's end to count it, never counts it wrongly. An explicit offset is an instant.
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
    entries = [entry for entry in evidence.get("values", ()) if entry["role"] in {"transaction", "unspecified"}]
    if not entries:
        return unproved_clock
    if all(table_import._date_only(entry["raw"]) for entry in entries):
        return ("date", source_day) if midnight else (None, None)
    if midnight and not any(entry.get("basis") == "explicit_offset" for entry in entries):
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


def unsettled(case_id, point, source_sql, params, end=None):
    """IDs, among the records ``source_sql`` selects, with no proved time of day (day_only) that a frame lists apart.

    They lie on the bare point's own day, whose stored midnight the point has
    reached without proving them (transaction_time.open_day), or on the day a bare
    window ``end`` lies inside, which no point proves (transaction_time.open_end)."""
    days = sorted(transaction_time.open_days(end, point))
    if not days:
        return []
    rows = db.q_raw("select id,trade_time from (" + source_sql + ") s where trade_time_utc is null"
                    " and trade_time in (select unnest(?::timestamp[]))", [*params, days])
    return sorted(day_only(case_id, {row["id"]: row["trade_time"] for row in rows}))


_SECONDS = re.compile(r"\d{1,2}[:：时]\d{1,2}[:：分]\d{1,2}")


def evidence(case_id, ids):
    """{flow id: its retained time evidence locator} for ``ids``."""
    found = {}
    ids = sorted(int(value) for value in ids)
    for offset in range(0, len(ids), CHUNK):
        found.update((row["flow_id"], row) for row in db.q_raw("""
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
    return found


def writes_seconds(locator):
    """Whether the retained time cell writes seconds (a value that is no text, or a text with them)."""
    if locator.get("time_evidence_limited"):
        return False
    values = json.loads(locator.get("time_evidence") or "{}").get("values", ())
    entries = [entry for entry in values if entry["role"] in {"transaction", "unspecified"}]
    return bool(entries) and any(not isinstance(entry.get("raw"), str) or _SECONDS.search(entry["raw"]) for entry in entries)


def whole_minutes(case_id, stamps):
    """Keys of ``stamps`` (flow ID -> time, seconds zero) whose source cell writes no seconds: read as the
    whole minute (P0-M v21, external review 4: M7, T2)."""
    candidates = {key: stamp for key, stamp in stamps.items() if stamp is not None
                  and (parsed := transaction_time.parsed(stamp)) is not None and parsed.second == 0
                  and parsed.microsecond == 0}
    if not candidates:
        return set()
    found = evidence(case_id, candidates)
    return {key for key in candidates if not writes_seconds(found.get(int(key)) or {})}
