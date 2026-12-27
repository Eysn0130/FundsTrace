"""Bound a pending movement by a day verified in the retained table, never by a package claim."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
import csv
from itertools import groupby
import json
import re
import zipfile

from ... import balance_chain, db, import_originals, table_import, table_time_formats
from .. import import_posting_overlap, imports, trace_review
from ..cases import ServiceError


# Per proof: complete active journal, not a sample. Bound both the files
# to authenticate and the expanded members to scan, independently.
MAX_MEMBERS = 64
MAX_PENDING = 16_384
MAX_BYTES = 64 * 1024 * 1024
_DAY_HEADINGS = {"交易时间", "交易日期时间", "交易日期", "交易发生日期"}
# Year first, local time only. YYYYMMDD[ HHMMSS] or YYYYMMDDHHMMSS,
# YYYY-MM-DD (also / or .) with optional HH:MM[:SS[.ffffff]].
_DAY = re.compile(r"[0-9]{8}(?: ?[0-9]{6})?|[0-9]{4}([-/.])[0-9]{2}\1[0-9]{2}"
                  r"(?:[ T][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?)?")
# A remote day cannot clear a conflict about a source, cancellation,
# header, or another record's identity.
_ROW_ISSUES = (table_import.FINANCIAL_VALIDATION_ISSUES | {"missing_identity", "missing_direction"}) - {
    "missing_time", "invalid_time", "conflicting_time", "formula_value", "invalid_cell_type",
}
_FIELDS = ("source_row", "sheet", "validation_issues", "validation_basis", "counterparty_basis", "source_time_evidence",
           "source_time_evidence_limited", *balance_chain.REVERSAL_DETAILS)


def _members(case_id):
    """Only bounded work descriptors leave SQL. None means the whole job is over budget."""
    members = db.q_raw("""select r.source_id,r.member_path,count(*) gaps,max(r.source_row) last_row,
            s.parser_version,s.size_bytes source_bytes,m.encoding,m.role,m.sha256 member_sha256,
            m.size_bytes member_bytes,t.suffix
        from import_records r left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
        left join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.origin='upload' and o.active
        left join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        left join import_sessions t on t.case_id=r.case_id and t.import_id=r.source_id and t.stage='done'
        where r.case_id=? and r.disposition in ('unresolved','review') and o.active is distinct from false
        group by all order by r.source_id,r.member_path limit ?""", [case_id, MAX_MEMBERS + 1])
    sizes = {m["source_id"]: m["source_bytes"] or 0 for m in members}
    if (len(members) > MAX_MEMBERS or sum(m["gaps"] for m in members) > MAX_PENDING
            or sum(m["last_row"] for m in members) > table_import.MAX_RECORDS
            or sum(sizes.values()) > MAX_BYTES or sum(m["member_bytes"] or 0 for m in members) > MAX_BYTES):
        return None
    return members


def over_budget(case_id):
    """The scheduler reports input_over_budget (unfinished) without asking the models."""
    return _members(case_id) is None


def _day_entry(record, member, sheet, low, high, *, trace):
    position = record["physical_row"]
    issues = {record["reason_code"], *filter(None, (record["validation_issues"] or "").split(","))}
    # A hold about duplicate support does not change this row's printed
    # time. A trace may locate it outside its own interval only after the
    # same physical cell checks below. No pairing decision is authorized.
    overlap = (trace and issues == {"conflicting_field"}
               and record["counterparty_basis"] == import_posting_overlap.BASIS)
    times = record["source_time_evidence"]
    if (record["record_key"] != table_import.record_key(member["member_path"], member["member_sha256"], position)
            or record["source_row"] != str(position) or record["sheet"] != sheet
            or (not overlap and not issues <= _ROW_ISSUES) or record["validation_basis"] == table_import.FINANCIAL_CONFLICT_BASIS
            or balance_chain.reversal_break(record) or record["source_time_evidence_limited"]
            or not table_time_formats.validate_source_time_evidence(times)):
        return None
    values = json.loads(times)["values"]
    if len(values) != 1:
        return None
    [entry] = values
    if (entry["role"] != "transaction" or entry["basis"] != "source_wall_clock"
            or entry["column"] not in _DAY_HEADINGS or not _DAY.fullmatch(entry["raw"])):
        return None
    stamp = table_import._time(entry["raw"])
    return entry if stamp and not low <= stamp.date() <= high else None


def _clock_column(header, evidence):
    # A split clock can itself hold eight digits. Require one literal
    # date-bearing column, with one frozen role in this header region.
    columns = [i for i, (_, name) in header.items() if name.strip() in _DAY_HEADINGS]
    if len(columns) != 1:
        return None
    [column] = columns
    kind, label = header[column]
    bindings = [item for item in evidence if item.get("field") in {"trade_time", "time_part"}
                or str(item.get("column_index")) == str(column)]
    if (kind != "text" or len(bindings) != 1 or bindings[0]["field"] != "trade_time"
            or str(bindings[0].get("column_index")) != str(column) or bindings[0].get("column") != label.strip()):
        return None
    return column, label.strip()


def _check_member(case_id, stream, member, low, high, *, trace):
    document, evidence = trace_review._original_layout(case_id, member)
    headers = sorted({n for n in (document.get("header_row"), *document.get("header_rows", ()))
                      if type(n) is int and n > 0})
    if not headers:
        return False
    roles = defaultdict(list)
    for item in evidence:
        roles[str(item.get("header_row"))].append(item)

    # Merge db.raw_rows batches with a single ascending scan of this
    # member. Retain only the current row and its verified clock column.
    stream.seek(0)
    scan = import_originals.iter_region_rows(stream, member["suffix"], member, document, member["parser_version"],
                                             headers[0], member["last_row"])
    projection = ", ".join(f"json_extract_string(details_json,'$.{name}') {name}" for name in _FIELDS)
    with closing(scan) as physical, db.raw_rows(f"""select source_row physical_row,record_key,reason_code,{projection}
            from import_records where case_id=? and source_id=? and member_path=?
              and disposition in ('unresolved','review') order by physical_row""",
            [case_id, member["source_id"], member["member_path"]]) as records:
        checked = previous = header_row = 0
        for record in records:
            position = record["physical_row"]
            entry = _day_entry(record, member, document.get("sheet"), low, high, trace=trace)
            if not entry or position <= headers[0] or position <= previous:
                return False
            expected = headers[bisect_right(headers, position) - 1]
            for number, cells in physical:
                if number <= previous:
                    return False
                previous = number
                if number == expected:
                    header_row, width = number, max(cells, default=0)
                    clock = _clock_column(cells, roles[str(number)])
                if number >= position:
                    break
            else:
                return False
            if number != position or header_row != expected or number == header_row:
                return False
            column = entry["column_index"]
            # XLSX stores coordinates, and trailing blank headings can be
            # physically absent. Accept only explicitly empty text slots in
            # the frozen extra columns, never another value or a formula.
            end = max(cells, default=0)
            if end != width and not (member["encoding"] == "xlsx"
                    and width < end == len(document.get("columns", ()))
                    and all(cells.get(n) == ("text", "") for n in range(width + 1, end + 1))):
                return False
            if (clock != (column, entry["column"]) or column not in cells
                    or cells[column][0] != "text" or cells[column][1].strip() != entry["raw"]):
                return False
            checked += 1
    return checked == member["gaps"]


@db.read_lock()
def outside_window(case_id, low, high, *, trace=False):
    """Each active gap must be outside the caller's inclusive, already padded wall-clock dates.

    No gaps need no bounds. Missing bounds, a partial scan or any unreadable
    original with gaps veto exclusion. XLSX text is literal. Do not interpret
    Excel serials, cached formula results or a whole-sheet legacy XLS read.
    """
    members = _members(case_id)
    if members is None:
        return False
    if not members:
        return True
    if low is None or high is None or low > high or any(
            not m["suffix"] or m["role"] != "table" or m["parser_version"] not in table_import.TIME_ROLE_PROFILES
            or m["encoding"] not in {*import_originals.CSV_ENCODINGS, "xlsx"} for m in members):
        return False
    for source, group in groupby(members, key=lambda m: m["source_id"]):
        try:
            stream, _ = imports.get_source_file(case_id, source)
        except ServiceError as error:
            if error.status in (404, 409):
                return False
            raise
        try:
            with stream:
                if not all(_check_member(case_id, stream, m, low, high, trace=trace) for m in group):
                    return False
        except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error,
                zipfile.BadZipFile, import_originals.ET.ParseError):
            return False
    return True


# {(source, digest): the file as last read whole and found to be the registered one}. Every trace asks again.
_stood = {}


def _stands(session):
    """Raise unless the registered original is there, byte for byte; one untouched since it was last read is not read again.

    Windows gives the time of creation for the last of these times: there a rewrite of one size that also puts the time of
    change back is not seen."""
    try:
        file = imports._path(session["import_id"], session["suffix"]).lstat()
        now = session["source_state"], file.st_ino, file.st_size, file.st_mtime_ns, file.st_ctime_ns
    except OSError:
        now = None
    key = session["import_id"], session["sha256"]
    if now is None or now[0] != "retained" or _stood.get(key) != now:
        imports._source(session)
        _stood[key] = now


@db.read_lock()
def originals_stand(case_id):
    """Whether every source with waiting rows still holds the original they were read from."""
    return check_originals(case_id)


def check_originals(case_id):
    """``originals_stand``, each file read outside the connection lock where the caller does not hold it."""
    sources = db.q_raw("""select distinct r.source_id from import_records r
        left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
        where r.case_id=? and r.disposition in ('unresolved','review') and o.active is distinct from false""", [case_id])
    for row in sources:
        try:
            _stands(imports._source_session(case_id, row["source_id"]))
        except ServiceError as error:
            if error.status in (404, 409):
                return False
            raise
    return True
