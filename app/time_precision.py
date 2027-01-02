"""Whether a source clock records a time of day, from import time evidence.

Shared by trace review and mirror pairing so both read one precision rule.
"""
from __future__ import annotations

from datetime import time
import json
import re

from . import db, table_import, table_time_formats, transaction_time

CHUNK = 4096


def transaction_cells(proof):
    """Use only clocks eligible to establish this transaction's precision.

    A timestamp in 业务时间 can be a separate business event. Keep it in
    the journal, without borrowing its seconds or offset. A split date
    and clock and a registered corroborating timestamp remain eligible.
    """
    cells = [e for e in proof.get("values", ()) if e["role"] in {"transaction", "unspecified"}]
    if len(cells) <= 1 or not any(e["role"] == "unspecified" for e in cells):
        return cells
    if not any(e["role"] == "transaction" and isinstance(raw := e.get("raw"), str)
               and (e.get("basis") == "explicit_offset"
                    or table_import._time(raw, compact_dated_clock=True) is not None and not table_import._date_only(raw)
                    or table_import._DAY_HOUR.fullmatch(raw)) for e in cells):
        return cells
    return [e for e in cells if e["role"] == "transaction"
            or table_import._norm(e.get("column", "")) in table_import._TIME_CORROBORATION_HEADERS]


def bounded_hour(trade_time, locator):
    """Hour of a v30 day marker, rechecked against its own cells. Never infer one from a supplied stamp."""
    stamp = transaction_time.parsed(trade_time)
    raw = locator.get("time_evidence")
    if (not stamp or stamp.tzinfo is not None or stamp.time() != time.min or locator.get("time_evidence_limited")
            or not table_time_formats.validate_source_time_evidence(raw)):
        return None
    proof = json.loads(raw)
    if proof["policy"] != table_time_formats.DAY_BOUND_POLICY or not proof["ordinary_time_role"]:
        return None
    cells = transaction_cells(proof)
    if (proof["ordinary_time_role"] not in {cell["role"] for cell in cells}
            or len({cell["column_index"] for cell in proof["values"]}) != len(proof["values"])
            or any(cell["basis"] != "source_wall_clock" for cell in cells)):
        return None
    if len(cells) == 1:
        match = table_import._DAY_HOUR.fullmatch(cells[0]["raw"])
        if match and table_import._time(match[1]) == stamp:
            return table_time_formats.printed_hour(match[2])
    elif len(cells) == 2:
        for day, clock in (cells, cells[::-1]):
            if table_import._date_only(day["raw"]) and table_import._time(day["raw"]) == stamp:
                return table_time_formats.printed_hour(clock["raw"])
    return None


def window_adjustments(case_id, start, end):
    """For a wall-clock listing, IDs inside, outside and across a cut through a source interval.

    Only the first and last days can differ from the scalar filter. Compare every active print on those
    days, without trusting a display note. A conflicting print cannot supply a definite answer.
    """
    from .table_cancellation_links import active_support_sql

    days = {edge.replace(hour=0, minute=0, second=0, microsecond=0)
            for edge, whole in ((start, time.min), (end, time.max)) if edge and edge.time() != whole}
    inside, outside, partial = set(), set(), set()
    if not days or (start and end and start > end):
        return inside, outside, partial
    # A stored unzoned midnight is a day even when the column permits printing
    # 00:00:00. Only a validated hour on every standing print narrows it.
    hours = {}
    with db.raw_rows(f"""
            with markers as materialized (
                select id,case_id,trade_time from flows where case_id=? and trade_time_utc is null
                  and trade_time in (select unnest(?::timestamp[]))),
            prints as (
                select l.flow_id, l.case_id, r.details_json from flow_sources l
                join import_sources p using(case_id,source_id)
                join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
                where l.case_id=? and l.flow_id in (select id from markers)
                  and r.disposition in ('imported','duplicate') and {active_support_sql('p')})
            select m.id,m.trade_time,
                   case when contains(p.details_json,?) then json_extract_string(p.details_json,'$.source_time_evidence') end time_evidence,
                   json_extract_string(p.details_json,'$.source_time_evidence_limited') time_evidence_limited
            from markers m left join prints p on p.case_id=m.case_id and p.flow_id=m.id""",
            [case_id, sorted(days), case_id, table_time_formats.DAY_BOUND_POLICY]) as rows:
        for row in rows:
            key = row["id"]
            if not row["time_evidence"]:
                # Only days actually cut by a boundary were loaded.
                partial.add(key)
                continue
            limits = transaction_time.printed_range(row["trade_time"], row)
            if limits[0].hour != limits[1].hour or hours.setdefault(key, limits) != limits:
                partial.add(key)
    for key, (first, last) in hours.items():
        if key in partial:
            continue
        if (not start or start <= first) and (not end or last <= end):
            inside.add(key)
        elif start and last < start or end and first > end:
            outside.add(key)
        else:
            partial.add(key)
    return inside, outside, partial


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
    if evidence.get("policy") == table_time_formats.DAY_BOUND_POLICY:
        return unproved_clock
    entries = transaction_cells(evidence)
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


# A cell, or the end of one, that writes midnight, and one that writes any clock: 00:00:00, 2026-01-02 00:00,
# 20260102000000, 00.00.00. A cell of a day alone writes neither (table_import._date_only). Read by Python and DuckDB.
_MIDNIGHT = r"(^|[ T日-]|^\d{8}) *0{1,2}([:：时時点點.]0{2}([:：分.]0{2}([.]0+)?秒?|分)?|0{4})$"
_CLOCK = r"(^|[ T日-]|^\d{8}) *\d{1,2}([:：时時点點]\d{2}|[.]\d{2}[.]\d{2}|\d{4}$|\d{3}$)"


@db.read_lock()
def written_midnights(case_id, stamps):
    """Keys of ``stamps`` (flow ID -> wall clock without an offset) whose own clock cell writes the midnight they
    bear, in a column where another payment of the same table was read with another clock.

    For screens and files alone, which write such a midnight out. No reckoning reads it: ``of`` and ``day_only``
    keep the time of day unproved. A column that writes 00:00:00 in every row states only its days, and where the
    clock column was not taken for the payment's time (a posting day beside it), every row was read as a day."""
    midnight = sorted({int(key) for key, stamp in stamps.items()
                       if stamp is not None and transaction_time.parsed(stamp).time() == time.min})
    # Nearly every bare midnight comes from a file that reads no clock at all: passed over before any cell is read.
    near = [row["flow_id"] for offset in range(0, len(midnight), CHUNK) for row in db.q_raw("""
        with asked as (select flow_id,source_id from flow_sources where case_id=? and flow_id in (select unnest(?::bigint[])))
        select distinct flow_id from asked where source_id in (
            select fs.source_id from flow_sources fs join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
            where fs.case_id=? and fs.source_id in (select source_id from asked) and cast(f.trade_time as time)<>time '00:00:00')""",
        [case_id, midnight[offset:offset + CHUNK], case_id])] if midnight else []
    columns = {}
    for flow_id, locator in evidence(case_id, near).items():
        for column in midnight_columns(locator):
            columns.setdefault((locator["source_id"], locator["member_path"], locator["sheet"], column), set()).add(flow_id)
    found = set().union(*(columns[table] for table in clocked_columns(case_id, columns)))
    return {key for key in stamps if int(key) in found}


def _written_columns(locator, pattern):
    if locator.get("time_evidence_limited"):
        return set()
    proof = json.loads(locator.get("time_evidence") or "{}")
    if proof.get("policy") == table_time_formats.DAY_BOUND_POLICY:
        return set()
    return {entry["column_index"] for entry in transaction_cells(proof)
            if not table_import._date_only(entry["raw"])
            and re.search(pattern, entry["raw"].strip())}


def midnight_columns(locator):
    """The columns in which one record's own time cells write midnight out."""
    return _written_columns(locator, _MIDNIGHT)


def other_clock_columns(locator):
    """The columns in which one record's own time cells write another clock."""
    return _written_columns(locator, _CLOCK) - midnight_columns(locator)


def clocked_columns(case_id, tables):
    """Those of ``tables`` (source, member, sheet, column) where a payment read with another clock writes it."""
    found = set()
    for source, member, sheet, column in tables:
        if db.q_raw("""
                with clocked as materialized (
                    select fs.source_row from flow_sources fs join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
                    where fs.case_id=? and fs.source_id=? and cast(f.trade_time as time)<>time '00:00:00')
                select 1 from import_records r where r.case_id=? and r.source_id=? and r.member_path=? and r.disposition<>'removed'
                    and r.record_no in (select source_row from clocked)
                    and json_extract_string(r.details_json,'$.sheet') is not distinct from ?
                    and len(list_filter(from_json(json_extract_string(r.details_json,'$.source_time_evidence'),
                            '{"values":[{"column_index":"BIGINT","raw":"VARCHAR"}]}')."values",
                        lambda cell: cell.column_index=? and regexp_matches(trim(cell.raw),?) and not regexp_matches(trim(cell.raw),?)))>0
                limit 1""", [case_id, source, case_id, source, member, sheet, column, _CLOCK, _MIDNIGHT]):
            found.add((source, member, sheet, column))
    return found


def show_midnights(case_id, rows, key="id"):
    """Name in each of ``rows``, payments about to be shown, the day whose midnight its original writes out."""
    bare = {row[key]: row.get("trade_time_wall") or row["trade_time"] for row in rows
            if row.get("trade_time_utc") is None and row.get("trade_time") is not None}
    shown = written_midnights(case_id, bare)
    for row in rows:
        if row[key] in shown:
            row["written_midnights"] = [transaction_time.text(bare[row[key]])[:10]]


def show_edge_midnights(case_id, edges):
    """``show_midnights`` for relations of the payments ``ids``: a first or last day whose midnight every one of
    them that lies there writes out."""
    ends = [(edge, {bound[:10] for bound in (edge.get("tmin"), edge.get("tmax"))
                    if bound and transaction_time.written(bound) != bound}) for edge in edges]
    ends = [(edge, days) for edge, days in ends if days]
    if not ends:
        return
    ids = sorted({int(flow_id) for edge, _days in ends for flow_id in edge["ids"]})
    stamps = {row["id"]: row["trade_time"] for offset in range(0, len(ids), CHUNK) for row in db.q_raw(
        """select id,trade_time from flows where case_id=? and id in (select unnest(?::bigint[]))
            and trade_time in (select unnest(?::timestamp[]))""",
        [case_id, ids[offset:offset + CHUNK], sorted(set().union(*(days for _edge, days in ends)))])}
    shown = written_midnights(case_id, stamps)
    for edge, days in ends:
        there = [(int(flow_id), transaction_time.text(stamps[int(flow_id)])[:10]) for flow_id in edge["ids"] if int(flow_id) in stamps]
        if written := sorted(day for day in days if (at := [flow_id for flow_id, on in there if on == day]) and shown.issuperset(at)):
            edge["written_midnights"] = written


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


_SECONDS = re.compile(r"\d{1,2}[:：时時点點]\d{1,2}[:：分]\d{1,2}")


@db.read_lock()
def evidence(case_id, ids):
    """Choose each locator before projecting the original time cells.

    The window ranks compact keys only. A join carrying all journal JSON
    can exhaust memory during an upgrade even for a handful of selected IDs.
    """
    found = {}
    ids = sorted(set(map(int, ids)))
    for offset in range(0, len(ids), CHUNK):
        chosen = db.q_raw("""
            select fs.flow_id,fs.source_id,fs.source_row
            from flow_sources fs
            join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
            join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
            join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
            left join import_sessions session on session.case_id=s.case_id and session.import_id=s.source_id
            where fs.case_id=? and fs.flow_id in (select unnest(?::bigint[])) and r.disposition<>'removed'
            qualify row_number() over (partition by fs.flow_id order by
                (session.suffix is not null) desc,(r.disposition='imported') desc,s.source_id,r.record_no)=1""",
            [case_id, ids[offset:offset + CHUNK]])
        by_source = {}
        for link in chosen:
            by_source.setdefault(link["source_id"], {})[link["source_row"]] = link["flow_id"]
        for source, positions in by_source.items():
            for row in db.q_raw("""
                    select record_no,
                        json_extract_string(details_json,'$.source_time_evidence') time_evidence,
                        json_extract_string(details_json,'$.source_time_evidence_limited') time_evidence_limited,
                        json_extract_string(details_json,'$.sheet') sheet,source_id,member_path
                    from import_records where case_id=? and source_id=? and record_no between ? and ?
                      and record_no in (select unnest(?::bigint[]))""",
                    [case_id, source, min(positions), max(positions), list(positions)]):
                key = positions[row.pop("record_no")]
                found[key] = {"flow_id": key, **row}
    return found


def writes_seconds(locator, *, stamp=None, selected=True):
    """Does the retained transaction clock explicitly carry seconds?

    A compact digit string can also be a date, reference or account. Only
    recognize it in the selected original time role, matching the entire
    recorded wall clock. Without a stamp preserve the earlier reading.
    """
    if locator.get("time_evidence_limited"):
        return False
    raw = locator.get("time_evidence") or "{}"
    evidence = json.loads(raw)
    if evidence.get("policy") == table_time_formats.DAY_BOUND_POLICY:
        return False
    entries = (transaction_cells(evidence) if selected else [
        entry for entry in evidence.get("values", ()) if entry["role"] in {"transaction", "unspecified"}])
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
