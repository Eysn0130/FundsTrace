"""The rows a case holds but could not enter, as possible postings of one amount.

A ledger that chains by its balances shows that what is missing from it nets to nothing, not that nothing is
missing: a payment and its return, both unread, leave no trace. And a row that was not entered can be the very
counterpart sought. So such a row stays possible unless its own original proves otherwise: its dates, or its
place in a file written in time order, lie outside the window, or its amount is positively read and is another.
Whose account it belongs to excludes nothing, because the account is often what could not be read.

Not asked about: rows recognized as a payment with its own reversal, a cancellation, a zero amount, a changed
limit or a copy of an entered record were read, and rows of an auxiliary table (a list of holders, cards or
freezes) belong to no ledger; an unread row of such a file is let go only when its headings confirm the kind. A note kept from a ledger's page (footer, query feedback) may be a line never split into
cells, so it is read for a date with an amount.
"""
from bisect import bisect_right
from collections import OrderedDict, defaultdict
from contextlib import closing
import csv
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
import json
import re
from typing import NamedTuple
import unicodedata
import zipfile

from ... import db, import_originals, mirror_pairs, table_import, table_time_formats
from .. import imports, trace_review
from ..cases import ServiceError

# Each member is read once while its unread rows stay the same. Beyond these the question stays unfinished.
MAX_MEMBERS = 512
MAX_BYTES = 1024 * 1024 * 1024
MAX_ROWS = 200_000
# How far past the last unread row its next dated neighbour is looked for.
NEIGHBOURS = 64
_TIMELESS = {"missing_time", "invalid_time", "conflicting_time", "formula_value", "invalid_cell_type",
             "column_count_mismatch", "unknown_table"}
_NOTES = ("footer_note", "feedback_only")
_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})[-/.年]?(0?[1-9]|1[0-2])[-/.月]?(0?[1-9]|[12]\d|3[01])日?"
                   r"(?:[T ]?\d{1,2}:?\d{2}(?::?\d{2}(?:\.\d+)?)?)?(?!\d)")
_CLOCK = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?!\d)")
_RUN = re.compile(r"\d[\d,]*(?:\.\d+)?(?:[eE][+-]?\d{1,2})?")
_GROUPED = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")
_CAPITALS = re.compile("[零壹贰叁肆伍陆柒捌玖拾佰仟][零壹贰叁肆伍陆柒捌玖拾佰仟万亿]*[拾佰仟万亿元圆角分]")
_WORDS = re.compile("[一-鿿]")
_UNIT = re.compile("[千万亿分]|单位")
# What a figure of an unknown unit may be multiplied by: 分, 元, 百, 千, 万, 百万, 亿.
_SCALES = tuple(Decimal(10) ** power for power in (-2, 0, 2, 3, 4, 6, 8))
_CENT = Decimal("0.01")
_CASES, _MEMBERS = OrderedDict(), OrderedDict()


class Unread(Exception):
    """The rows could not all be read: nothing can be excluded."""


class Reading(NamedTuple):
    """What one row's original says of its own amount and date."""
    numbers: frozenset
    # Whether its amount was positively read; False leaves the row possible.
    legible: bool
    # Whether its unit is unknown or written beside it.
    scaled: bool = False
    dates: tuple = ()
    # The dates of its neighbours in a file written in time order, when it writes none.
    bounds: tuple | None = None


# A row of a table the import read as another kind (freezes, holders), whose headings confirm it.
_NO_POSTING = Reading(frozenset(), True)


def _plain(text):
    return unicodedata.normalize("NFKC", str(text if text is not None else "")).strip()


def _numbers(text):
    """Every amount a text can be read as writing: its dates and clocks aside, each comma both ways."""
    found = set()
    for run in _RUN.findall(_CLOCK.sub(" ", _DATE.sub(" ", _plain(text)))):
        pieces = [piece for piece in run.split(",") if piece]
        spelled = [*pieces, *([run.replace(",", "")] if _GROUPED.fullmatch(run) else []),
                   # 43,00 with a decimal comma.
                   *([".".join(pieces)] if len(pieces) == 2 and len(pieces[1]) <= 2 and "." not in run else [])]
        for item in spelled:
            if len(item) <= 40 and (number := Decimal(item)).adjusted() < 24:
                found |= {number, number.quantize(_CENT)}
    return found


def _dates(text):
    found = []
    for year, month, day in _DATE.findall(_plain(text)):
        try:
            found.append(date(int(year), int(month), int(day)))
        except ValueError:
            continue
    return found


def _read(cells, heading, profile, issues, note=False):
    """The `Reading` of one row. The default is an amount not read."""
    width, names = max(cells, default=0), [_plain(heading.get(n, ("", ""))[1]) for n in range(1, max(heading, default=0) + 1)]
    texts = [_plain(cells.get(n, ("", ""))[1]) for n in range(1, width + 1)]
    written = [text for text in texts if text]
    everything = frozenset().union(*map(_numbers, written)) if written else frozenset()
    unknown = Reading(everything, False)
    if any(kind in {"formula", "error"} for kind, _ in cells.values()):
        return unknown
    capitals = any(map(_CAPITALS.search, written))
    if note:
        return Reading(everything, not capitals, dates=tuple(day for text in written for day in _dates(text)))
    if len(written) <= 1:
        # Words, or a line never split into cells, are read whole. A lone time, number or serial is a row whose
        # amount is lost.
        whole = not written or bool(_WORDS.search(written[0]) or "," in written[0])
        return Reading(everything, whole and not capitals, scaled=any(map(_UNIT.search, written)))
    columns = table_import._candidates(names, profile)
    if "column_count_mismatch" in issues:
        # No column can be trusted: 1,043.00 written unquoted lies in two cells, a longer amount in more.
        joined = {number for size in range(2, 6) for n in range(width - size + 1)
                  if all(text.replace(".", "", 1).isdigit() for text in texts[n:n + size])
                  for number in _numbers("".join(texts[n:n + size]))}
        # Its dates count only while one stands where the time column can have moved to.
        moved = abs(width - len(names))
        times = [item["index"] for item in columns.get("trade_time", ())]
        near = [day for index in times for text in texts[max(0, index - moved):index + moved + 1] for day in _dates(text)]
        return Reading(everything | joined, width > len(names) and not capitals, any(map(_UNIT.search, (*names, *written))),
                       tuple(day for text in texts for day in _dates(text)) if near else ())
    mapped = [item for role in ("amount", "income_amt", "expense_amt") for item in columns.get(role, ())]
    if not mapped or capitals or any(item["index"] >= width for item in mapped):
        return unknown
    scaled = (any(issue.endswith("_unit") or "unit_conflict" in issue for issue in issues)
              or any(role.endswith("_unit") for role in columns))
    values = []
    for item in mapped:
        if text := texts[item["index"]]:
            value, error = table_import._money(text, {**item, "factor": item["factor"] or Decimal(1)})
            if error == "amount_precision" and re.fullmatch(r"\d+\.\d+", text):
                # Finer than a cent is a figure of a larger unit.
                value, error, scaled = Decimal(text), None, True
            if error or value is None:
                return unknown
            values.append(value.copy_abs())
    # 0.00 beside an empty amount column leaves the movement unread.
    return Reading(everything | frozenset(values), any(values) or bool(values) and len(values) == len(mapped),
                   scaled or any(item["factor"] is None for item in mapped))


def _writes(amount, reading):
    if not reading.scaled:
        return amount in reading.numbers
    return any((amount / scale).quantize(Decimal(1).scaleb(min(0, number.as_tuple().exponent)), ROUND_HALF_UP) == number
               for number in reading.numbers if number for scale in _SCALES)


def _possible(reading, amount, low, high, note):
    if reading.dates and not any(low <= day <= high for day in reading.dates):
        return False
    if note and not reading.dates:
        return False  # No date with it: a total or a remark, not a posting.
    if not reading.dates and reading.bounds and not (reading.bounds[0] <= high and low <= reading.bounds[1]):
        return False
    return not reading.legible or _writes(amount, reading)


def _written(record):
    """The (column, text) cells the import read the row's dates from, or None when it could not."""
    issues = {record["reason_code"], *filter(None, (record["issues"] or "").split(","))}
    if issues & _TIMELESS or record["limited"] or not table_time_formats.validate_source_time_evidence(record["times"]):
        return None
    return tuple((item["column_index"], item["raw"]) for item in json.loads(record["times"])["values"]) or None


def _days(cells, written):
    """The dates of those cells, only while the original still writes them there."""
    stamps = [table_import._time(raw) if str(cells.get(column, ("text", ""))[1] or "").strip() == raw.strip() else None
              for column, raw in written or ()]
    return tuple(stamp.date() for stamp in stamps) if stamps and all(stamps) else ()


def _members(case_id):
    """{(source, member): ((row, issues, date cells), ...)} of every active unread row."""
    key = case_id, mirror_pairs._model_revision(case_id)
    if key not in _CASES:
        members = defaultdict(list)
        with db.raw_rows("""select r.source_id,r.member_path,r.source_row,r.reason_code,
                json_extract_string(r.details_json,'$.validation_issues') issues,
                json_extract_string(r.details_json,'$.source_time_evidence') times,
                json_extract_string(r.details_json,'$.source_time_evidence_limited') limited
            from import_records r left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
            where r.case_id=? and o.active is distinct from false and (r.disposition in ('unresolved','review')
                or r.disposition='non_transaction' and r.reason_code in (select unnest(?::varchar[])))
            order by r.source_id,r.member_path,r.source_row""", [case_id, list(_NOTES)]) as records:
            for record in records:
                issues = frozenset({record["reason_code"], *filter(None, (record["issues"] or "").split(","))})
                members[record["source_id"], record["member_path"]].append(
                    (int(record["source_row"]), issues, _written(record)))
        _CASES[key] = {member: tuple(rows) for member, rows in members.items()}
    _CASES.move_to_end(key)
    while len(_CASES) > 2:
        _CASES.popitem(last=False)
    return _CASES[key]


def _other_table(heading, profile):
    """Whether this region's headings, all written, name neither the time nor the amount of a posting."""
    names = [_plain(heading.get(n, ("", ""))[1]) for n in range(1, max(heading, default=0) + 1)]
    columns = table_import._candidates(names, profile)
    return len(names) > 1 and all(names) and not any(
        columns.get(role) for role in ("trade_time", "amount", "income_amt", "expense_amt", "balance"))


def _bounded(readings, rows, clocks):
    """The dates between which each undated row stands, when the file's dated rows run in one time order."""
    stamps = [(number, stamp) for number, text in clocks if (stamp := table_import._time(text))]
    days = [stamp for _, stamp in stamps]
    if len(stamps) < 2 or days != sorted(days) and days != sorted(days, reverse=True):
        return readings
    numbers, found = [number for number, _ in stamps], []
    for (number, _, _), reading in zip(rows, readings):
        place = bisect_right(numbers, number)
        if not reading.dates and 0 < place < len(stamps):
            around = sorted(stamp.date() for _, stamp in stamps[place - 1:place + 1])
            reading = reading._replace(bounds=tuple(around))
        found.append(reading)
    return found


def _member(case_id, source_id, member_path, rows):
    """The `Reading` of each row, from the original."""
    found = db.q_raw("""select m.member_path,m.encoding,m.role,m.sha256 member_sha256,m.size_bytes,s.parser_version,t.suffix
        from import_members m join import_sources s on s.case_id=m.case_id and s.source_id=m.source_id
        left join import_sessions t on t.case_id=m.case_id and t.import_id=m.source_id and t.stage='done'
        where m.case_id=? and m.source_id=? and m.member_path=?""", [case_id, source_id, member_path])
    if len(found) != 1 or not found[0]["suffix"]:
        raise Unread
    [member] = found
    key = case_id, source_id, member_path, member["member_sha256"], member["parser_version"], hash(rows)
    if key not in _MEMBERS:
        # A failure is kept as well: the check under the lock must not read a large file again to fail again.
        _MEMBERS[key] = _reread(case_id, source_id, member, rows)
        while len(_MEMBERS) > 2 * MAX_MEMBERS:
            _MEMBERS.popitem(last=False)
    _MEMBERS.move_to_end(key)
    if _MEMBERS[key] is None:
        raise Unread
    return _MEMBERS[key]


def _reread(case_id, source_id, member, rows):
    """The readings, or None when the original cannot be read as registered."""
    document, _ = trace_review._original_layout(case_id, {**member, "source_id": source_id})
    headers = sorted({n for n in (document.get("header_row"), *document.get("header_rows", ()))
                      if type(n) is int and n > 0})
    wanted, heads, result, clocks = {row: (issues, written) for row, issues, written in rows}, {}, [], []
    if len(wanted) != len(rows) or not wanted.keys().isdisjoint(headers):
        return None
    # One table in the member, and rows without a date of their own: their neighbours' dates may place them.
    undated = len(headers) == 1 and any(written is None and not issues & set(_NOTES) for _, issues, written in rows)
    timed = None
    try:
        stream, _ = imports.get_source_file(case_id, source_id)
        with stream, closing(import_originals.iter_region_rows(
                stream, member["suffix"], member, document, member["parser_version"], 1,
                max(wanted) + (NEIGHBOURS if undated else 0))) as physical:
            for number, cells in physical:
                if number in headers:
                    heads[number] = cells
                    names = [_plain(cells.get(n, ("", ""))[1]) for n in range(1, max(cells, default=0) + 1)]
                    columns = table_import._candidates(names, member["parser_version"]).get("trade_time", ())
                    timed = columns[0]["index"] + 1 if len(columns) == 1 else None
                elif number in wanted:
                    place, (issues, written) = bisect_right(headers, number), wanted[number]
                    heading = heads.get(headers[place - 1], {}) if place else {}
                    reading = (_NO_POSTING if member["role"] == "auxiliary" and _other_table(heading, member["parser_version"])
                               else _read(cells, heading, member["parser_version"], issues, bool(issues & set(_NOTES))))
                    result.append(reading._replace(dates=_days(cells, written) or reading.dates))
                elif undated and timed and cells.get(timed, ("", ""))[1]:
                    clocks.append((number, _plain(cells[timed][1])))
    except ServiceError as error:
        if error.status in (404, 409):
            return None
        raise
    except (OSError, ValueError, KeyError, IndexError, StopIteration, csv.Error,
            zipfile.BadZipFile, import_originals.ET.ParseError):
        return None
    if len(result) != len(rows):
        return None
    return _bounded(result, rows, clocks) if undated else result


def open_rows(case_id, amount, low, high):
    """How many unread rows could be a posting of `amount` dated in [low, high]. Raises Unread.

    A first call for a case reads the originals: make it outside db._lock."""
    members = _members(case_id)
    if not members:
        return 0
    [size] = db.q_raw("""select coalesce(sum(m.size_bytes),0) n from import_members m
        join (select unnest(?::varchar[]) s,unnest(?::varchar[]) p) w on m.source_id=w.s and m.member_path=w.p
        where m.case_id=?""", [[source for source, _ in members], [path for _, path in members], case_id])
    if len(members) > MAX_MEMBERS or size["n"] > MAX_BYTES or sum(map(len, members.values())) > MAX_ROWS:
        raise Unread
    return sum(_possible(reading, amount, low, high, bool(issues & set(_NOTES)))
               for member, rows in members.items()
               for (_, issues, _), reading in zip(rows, _member(case_id, *member, rows)))
