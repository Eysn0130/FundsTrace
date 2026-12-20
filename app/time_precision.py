"""Whether a source clock records a time of day, from import time evidence.

Shared by trace review and mirror pairing so both read one precision rule.
"""
from __future__ import annotations

from datetime import time
import json
import re

from . import db, table_financial, table_import, table_time_formats, transaction_time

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
    if supports := locator.get("clock_supports"):
        if locator["clock_conflict"]:
            return unproved_clock
        kinds = {of(stamp, item)[0] for item in supports}
        if "time" in kinds:
            return "time", None
        return ("date", source_day) if "date" in kinds else unproved_clock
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


def _day_order(locator, text):
    """Use the registered reading of this physical row, not a neighbouring export's date.

    A d/m cell was accepted only with its region's column proof. Recover
    that order from the retained result, also for an ambiguous day below 13.
    """
    parts = table_time_formats.day_month_parts(text.strip())
    if parts and (day := locator.get("registered_time")):
        if parts == (day.day, day.month):
            return "dmy"
        if parts == (day.month, day.day):
            return "mdy"
    return None


def _registered_seconds(locator, entries, stamp):
    """Replay only the transaction cells retained for this physical row.
    The registered parser must recognize the header and reproduce the
    posting start before a numeric or dotted clock can narrow its minute.
    """
    from .services.import_row_clock import _clock_digits

    profile = locator.get("profile")
    if (profile not in table_import.TIME_ROLE_PROFILES or profile in table_import.CSV_REPORTED_HEADER_PROFILES
            or not entries or stamp is None or stamp.tzinfo is not None or stamp.time() == time.min
            or locator.get("registered_time") not in (None, stamp)
            or any(e["role"] != "transaction" or e["basis"] != "source_wall_clock" for e in entries)
            or not table_time_formats.validate_source_time_evidence(locator["time_evidence"])):
        return False
    # The journal groups cells by role. Restore their physical order and
    # reject repeated positions before handing the retained cells to the reader.
    entries = sorted(entries, key=lambda e: e["column_index"])
    if len({e["column_index"] for e in entries}) != len(entries):
        return False
    headings = [e["column"] for e in entries]
    raw = [e["raw"] for e in entries]
    candidates = table_import._candidates(headings, profile)
    active = {field: [dict(item, source_name=headings[item["index"]],
                           day_month=_day_order(locator, raw[item["index"]])) for item in candidates.get(field, ())
                      if item.get("time_role") == "transaction"] for field in ("trade_time", "time_part")}
    parts, issues = {}, []
    times = table_import._financial_times(
        raw, active, issues, source_parts=parts,
        compact_dated_clock=profile == table_import.COMPACT_DATED_CLOCK_PROFILE)
    if issues or set(times) != {stamp} or len(parts) != len(entries):
        return False
    for items in active.values():
        for item in items:
            index = item["index"]
            kind = parts[index][0]
            if kind == "date":
                continue
            # plain_time returns None for already canonical spellings,
            # including full compact timestamps. The parser above proved
            # their role and start, including alongside a separate date.
            value = table_time_formats.plain_time(raw[index], day_month=item["day_month"]) or raw[index]
            if _clock_digits(value, item) >= 0:
                return True
    return False


def _conflict(supports):
    """Intersect comparable source intervals. A date or minute cannot erase disjoint seconds.

    The journal already fixes the posting start on import (also for duplicates).
    Compare the retained literals in their own domain, never a receipt or a
    posting date against a transaction. A separate clock uses its row's date.
    """
    intervals = {}
    for locator in supports:
        if locator.get("time_evidence_limited"):
            continue
        evidence = json.loads(locator.get("time_evidence") or "{}")
        cells = [v for v in evidence.get("values", ()) if v["role"] in {"transaction", "unspecified"}]

        def wall(cell):
            text = cell["wall_clock"]
            return table_import._time(text, compact_dated_clock=True, day_month=_day_order(locator, text))

        days = [stamp for cell in cells if table_import._date_only(cell["raw"]) and (stamp := wall(cell)) is not None]
        for cell in cells:
            if cell["basis"] == "explicit_offset":
                low = transaction_time.parsed(cell["utc"])
            elif cell["basis"] == "source_wall_clock":
                low = wall(cell)
                if low is None and days:
                    clock = table_financial.clock(cell["wall_clock"]) or table_import._plain_clock(cell["wall_clock"])
                    if clock is not None:
                        low = days[0].replace(hour=clock.hour, minute=clock.minute, second=clock.second,
                                              microsecond=clock.microsecond)
            else:
                continue
            if low is None:
                continue
            if table_import._date_only(cell["raw"]) or low.tzinfo is None and low.time() == time.min:
                high = low.replace(hour=23, minute=59, second=59, microsecond=999999)
            elif (not low.second and not low.microsecond and not _SECONDS.search(cell["wall_clock"])
                  and not writes_seconds(locator, stamp=low)):
                high = low.replace(second=59, microsecond=999999)
            else:
                high = low if low.microsecond else low.replace(microsecond=999999)
            start, end = intervals.get(cell["basis"], (low, high))
            if max(start, low) > min(end, high):
                return True
            intervals[cell["basis"]] = max(start, low), min(end, high)
    return False


@db.read_lock()
def evidence(case_id, ids):
    """All live supports of each observation. Read compact keys separately from journal JSON."""
    found = {}
    ids = sorted(set(map(int, ids)))
    for offset in range(0, len(ids), CHUNK):
        links = db.q_raw("""
            select fs.flow_id,fs.source_id,fs.source_row,s.parser_version
            from flow_sources fs
            join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            left join import_source_operations op on op.case_id=fs.case_id and op.source_id=fs.source_id
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[]))
              and r.disposition in ('imported','duplicate') and coalesce(op.active,true)""",
            [case_id, ids[offset:offset + CHUNK]])
        by_source = {}
        for link in links:
            by_source.setdefault((link["source_id"], link["parser_version"]), {})[link["source_row"]] = link["flow_id"]
        for (source, profile), positions in by_source.items():
            for row in db.q_raw("""
                    select record_no,
                        json_extract_string(details_json,'$.source_time_evidence') time_evidence,
                        try_cast(json_extract_string(json_extract_string(details_json,'$.source_ledger_evidence'),
                                                     '$.row.trade_time') as timestamp) registered_time,
                        json_extract_string(details_json,'$.source_time_evidence_limited') time_evidence_limited,
                        json_extract_string(details_json,'$.sheet') sheet
                    from import_records where case_id=? and source_id=? and record_no between ? and ?
                      and record_no in (select unnest(?::bigint[]))""",
                    [case_id, source, min(positions), max(positions), list(positions)]):
                key = positions[row.pop("record_no")]
                found.setdefault(key, []).append({"flow_id": key, "profile": profile, **row})
    return {key: items[0] if len(items) == 1 else {
        "flow_id": key, "clock_supports": items, "clock_conflict": _conflict(items)}
        for key, items in found.items()}


def writes_seconds(locator, *, stamp=None):
    """Does the retained transaction clock explicitly carry seconds?

    A compact digit string can also be a date, reference or account. Only
    recognize it in the selected original time role, matching the entire
    recorded wall clock. Without a stamp preserve the earlier reading.
    """
    if supports := locator.get("clock_supports"):
        return not locator["clock_conflict"] and any(writes_seconds(item, stamp=stamp) for item in supports)
    if locator.get("time_evidence_limited"):
        return False
    raw = locator.get("time_evidence") or "{}"
    evidence = json.loads(raw)
    entries = [entry for entry in evidence.get("values", ()) if entry["role"] in {"transaction", "unspecified"}]
    if any(not isinstance(entry.get("raw"), str) or _SECONDS.search(entry["raw"]) for entry in entries):
        return True
    if (stamp is not None and evidence.get("ordinary_time_role") == "transaction"
            and any(":" not in entry["raw"] and not table_import._date_only(entry["raw"]) for entry in entries)
            and _registered_seconds(locator, entries, transaction_time.parsed(stamp))):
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
    return minute_precision(case_id, stamps, check_all=False)[0]


def minute_precision(case_id, stamps, *, check_all=True):
    """Minute-only clocks and observations with conflicting supports.
    A ledger also asks about multiple supports away from a minute boundary."""
    candidates = {key: wall for key, stamp in stamps.items()
                  if (wall := transaction_time.parsed(stamp)) is not None and not wall.second and not wall.microsecond}
    found = evidence(case_id, stamps if check_all else candidates)
    conflicts = {key for key, item in found.items() if item.get("clock_conflict")}
    minutes = {key for key, stamp in candidates.items() if not writes_seconds(found.get(int(key)) or {}, stamp=stamp)}
    return minutes, conflicts
