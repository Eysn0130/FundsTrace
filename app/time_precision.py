"""Whether a source clock records a time of day, from import time evidence.

Shared by trace review and mirror pairing so both read one precision rule.
"""
from __future__ import annotations

from datetime import time
import json
import re

from . import db, table_import, table_time_formats, transaction_time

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
    locators = evidence(case_id, midnight)
    return {key for key, stamp in midnight.items() if of(stamp, locators.get(int(key)) or {})[0] != "time"}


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


@db.read_lock()
def evidence(case_id, ids):
    """Choose each locator before projecting the original time cells.

    The window ranks compact keys only. A join carrying all journal JSON
    can exhaust memory during an upgrade even for a handful of selected IDs.
    """
    from . import trace_navigation
    scope = trace_navigation.current(case_id)
    if scope is not None:
        return trace_navigation.time_evidence(scope, case_id, ids, _evidence)
    return _evidence(case_id, ids)


def _evidence(case_id, ids):
    found = {}
    ids = sorted(set(map(int, ids)))
    for offset in range(0, len(ids), CHUNK):
        chosen = db.q_raw("""
            with selected as materialized (
                select case_id,flow_id,source_id,source_row from flow_sources
                where case_id=? and flow_id in (select unnest(?::bigint[]))
            ), matching as materialized (
                select fs.*,r.disposition,r.member_path
                from import_records r join selected fs
                  on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
                where r.disposition<>'removed'
            )
            select fs.flow_id,fs.source_id,fs.source_row
            from matching fs
            join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
            join import_members m on m.case_id=fs.case_id and m.source_id=fs.source_id and m.member_path=fs.member_path
            left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
            qualify row_number() over (partition by fs.flow_id order by
                (session.suffix is not null) desc,(fs.disposition='imported') desc,s.source_id,fs.source_row)=1""",
            [case_id, ids[offset:offset + CHUNK]])
        by_source = {}
        for link in chosen:
            by_source.setdefault(link["source_id"], {})[link["source_row"]] = link["flow_id"]
        for source, positions in by_source.items():
            for row in db.q_raw("""
                    select record_no,fields[1] time_evidence,fields[2] time_evidence_limited,fields[3] sheet
                    from (select record_no,json_extract_string(details_json,
                          ['$.source_time_evidence','$.source_time_evidence_limited','$.sheet']) fields
                          from import_records where case_id=? and source_id=? and record_no between ? and ?
                          and record_no in (select unnest(?::bigint[])))""",
                    [case_id, source, min(positions), max(positions), list(positions)]):
                key = positions[row.pop("record_no")]
                found[key] = {"flow_id": key, **row}
    return found


def writes_seconds(locator, *, stamp=None):
    """Does the retained transaction clock explicitly carry seconds?

    A compact digit string can also be a date, reference or account. Only
    recognize it in the selected original time role, matching the entire
    recorded wall clock. Without a stamp preserve the earlier reading.
    """
    if locator.get("time_evidence_limited"):
        return False
    raw = locator.get("time_evidence") or "{}"
    evidence = json.loads(raw)
    entries = [entry for entry in evidence.get("values", ()) if entry["role"] in {"transaction", "unspecified"}]
    if any(not isinstance(entry.get("raw"), str) or _SECONDS.search(entry["raw"]) for entry in entries):
        return True
    if stamp is None or len(entries) != 1:
        return False
    [entry] = entries
    text = entry["raw"]
    if (len(text) not in (14, 15) or entry["role"] != evidence.get("ordinary_time_role")
            or entry.get("basis") != "source_wall_clock" or not table_time_formats.validate_source_time_evidence(raw)):
        return False
    wall = transaction_time.parsed(stamp)
    if wall.tzinfo is not None or wall.microsecond or wall.time() == time.min:
        return False
    day = f"{wall.year:04d}{wall.month:02d}{wall.day:02d}"
    clock = f"{wall.hour:02d}{wall.minute:02d}{wall.second:02d}"
    return text in (day + clock, day + " " + clock)


def whole_minutes(case_id, stamps):
    """Keys of ``stamps`` (flow ID -> time, seconds zero) whose source cell writes no seconds: read as the
    whole minute (P0-M v21, external review 4: M7, T2)."""
    candidates = {key: stamp for key, stamp in stamps.items() if stamp is not None
                  and (parsed := transaction_time.parsed(stamp)) is not None and parsed.second == 0
                  and parsed.microsecond == 0}
    if not candidates:
        return set()
    found = evidence(case_id, candidates)
    return {key for key in candidates if not writes_seconds(found.get(int(key)) or {}, stamp=stamps[key])}
