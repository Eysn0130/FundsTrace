"""Closed time-format declarations for deterministic table headers.

The caller owns the field-name vocabulary and parser version. This module only
recognizes complete format annotations and validates their exact semantics; it
does not infer dates, Excel serials, time zones, or omitted clock precision.
"""
import datetime as dt
import json
import contextvars
import re
import unicodedata


_FORMATS = {
    "YYYY-MM-DD": ("date", r"[0-9]{4}-[0-9]{2}-[0-9]{2}", "%Y-%m-%d"),
    "YYYY/MM/DD": ("date", r"[0-9]{4}/[0-9]{2}/[0-9]{2}", "%Y/%m/%d"),
    "YYYYMMDD": ("date", r"[0-9]{8}", "%Y%m%d"),
    "YYYY-MM-DD HH:MM:SS": ("datetime", r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", "%Y-%m-%d %H:%M:%S"),
    "YYYYMMDDHHMMSS": ("datetime", r"[0-9]{14}", "%Y%m%d%H%M%S"),
    "YYYYMMDD HHMMSS": ("datetime", r"[0-9]{8} [0-9]{6}", "%Y%m%d %H%M%S"),
    "HH:MM:SS": ("clock", r"[0-9]{2}:[0-9]{2}:[0-9]{2}", "%H:%M:%S"),
    "HHMMSS": ("clock", r"[0-9]{6}", "%H%M%S"),
}


_PRECISE_FORMAT = ("clock", r"[0-9]{12}", "%H%M%S%f")

def precise_clock(raw):
    if not isinstance(raw, str) or not re.fullmatch(_PRECISE_FORMAT[1], raw):
        return None
    try:
        return dt.datetime.strptime(raw, _PRECISE_FORMAT[2]).time()
    except ValueError:
        return None

def header_parts(header, *, precise=False):
    """Return ``(base, spec)`` only for a complete known format annotation."""
    if not isinstance(header, str):
        return None
    raw = unicodedata.normalize("NFKC", header).strip()
    match = re.fullmatch(r"([^()\[\]]+?)\s*(?:\(([^()\[\]]+)\)|\[([^()\[\]]+)\])", raw)
    if not match:
        return None
    base = match[1].strip()
    spec = re.sub(r"\s+", " ", (match[2] or match[3]).strip()).upper()
    return (base, spec) if base and (spec in _FORMATS or precise and spec == "HHMMSSFFFFFF") else None


def validate(value, spec, date_only=False, *, precise=False):
    """Check every declared component without truncating or repairing values."""
    declaration = _PRECISE_FORMAT if precise and spec == "HHMMSSFFFFFF" else _FORMATS.get(spec)
    if declaration is None:
        return False
    kind, pattern, parser_format = declaration
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None or value.microsecond:
            return False
        if kind == "date":
            return value.time() == dt.time()
        return kind == "datetime" and not date_only
    if isinstance(value, dt.date):
        return kind == "date"
    if isinstance(value, dt.time):
        return kind == "clock" and not date_only and value.tzinfo is None and (not value.microsecond or precise and spec == "HHMMSSFFFFFF")
    if not isinstance(value, str):
        return False
    raw = value.strip()
    if not re.fullmatch(pattern, raw):
        return False
    try:
        dt.datetime.strptime(raw, parser_format)
    except ValueError:
        return False
    return not date_only or kind == "date"


# While set, every cell reading of maintainer lists F8/F9/F10/F24/F54 is off:
# a table reads its cells as the historical reading did (table_import
# historical_cell_reading), so a reading gate can compare the two results.
READINGS_OFF = contextvars.ContextVar("funds_trace_cell_readings_off", default=False)


def written_offset_minute(raw):
    """Only call on a validated offset timestamp. The zone begins immediately after the minute."""
    return isinstance(raw, str) and len(raw) > 16 and raw[16] in "Z+-"


# A moment with its offset as exports write it: 2025/3/1 9:00:20 +08:00, 2025-03-01T09:00:20 Z, 2025-03-01 09:00:20+08.
_ZONED = re.compile(r"(\d{4})([-/])(\d{1,2})\2(\d{1,2})[T ] *(\d{1,2}):(\d{2})(?::(\d{2})(\.\d{1,6})?)? *(Z|[+-]\d{2}(?::?\d{2})?)")


def source_time_value(raw, *, compact_offset=None, minute_offset=None):
    """Describe explicit source offsets without projecting into naive ledgers.

    An offset written without its colon (+0800) is the same offset, recorded as
    +08:00 (maintainer list F10). ``compact_offset=False`` is the reading
    before that, which time evidence recorded earlier keeps.
    """
    result = {"wall_clock": raw, "offset": None, "utc": None, "basis": "source_wall_clock"}
    if compact_offset is None:
        compact_offset = not READINGS_OFF.get()
    if minute_offset is not False and compact_offset and (spelled := _ZONED.fullmatch(raw)):
        from . import table_structure_reading
        if minute_offset or not READINGS_OFF.get() and table_structure_reading.minute_offsets():
            year, _, month, day, hour, minute, second, fraction, offset = spelled.groups()
            raw = (f"{year}-{month:0>2}-{day:0>2}{'T' if 'T' in raw else ' '}{hour:0>2}:{minute}{':' + second if second else ''}{fraction or ''}"
                   f"{offset if len(offset) != 3 else offset + ':00'}")
    offsets = r"Z|[+-]\d{2}:\d{2}|[+-]\d{4}" if compact_offset else r"Z|[+-]\d{2}:\d{2}"
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?)(" + offsets + ")", raw)
    if match is None and written_offset_minute(raw):
        if minute_offset is None:
            from . import table_structure_reading
            minute_offset = not READINGS_OFF.get() and table_structure_reading.minute_offsets()
        if minute_offset:
            # Retain the written precision. UTC is a comparison key, not a claim of zero seconds.
            match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2})(" + offsets + ")", raw)
    if match is None:
        return result
    wall, offset = match.groups()
    if offset != "Z" and ":" not in offset:
        offset = offset[:3] + ":" + offset[3:]
    result.update(wall_clock=wall, offset=offset, basis="invalid_offset")
    if offset != "Z" and (int(offset[1:3]) >= 24 or int(offset[4:]) >= 60):
        return result
    # A negative zero offset may express an unknown local offset. Do not use it
    # as positive evidence of a UTC instant.
    if offset == "-00:00":
        result["basis"] = "unknown_offset"
        return result
    try:
        value = dt.datetime.fromisoformat(wall + ("+00:00" if offset == "Z" else offset))
        utc = value.astimezone(dt.timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError):
        return result
    result.update(utc=utc, basis="explicit_offset")
    return result


# Ordinary date-time spellings with one meaning (maintainer list F10,
# 2026-12-04), rewritten in the historical year-first form a reader parses as
# before: 2024年01月05日 09时05分03秒, 20240105 09:05:03, a clock 09.05.03 and a
# fraction of seven to nine digits (.NET ticks, nanoseconds), kept to
# microseconds while the cell keeps every digit.
_CJK_STAMP = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s*(?:(\d{1,2})[时時](\d{1,2})分(?:(\d{1,2})秒)?)?")
_DAY_MONTH_YEAR = re.compile(r"(\d{1,2})([-/.])(\d{1,2})\2(\d{4})((?:[ T].*)?)", re.S)
_COMPACT_DAY = re.compile(r"(\d{4})(\d{2})(\d{2})[ T](\d{1,2}:\d{2}.*)", re.S)
_DOTTED_CLOCK = re.compile(r"(.*\d)([ T])(\d{1,2})\.(\d{2})\.(\d{2})", re.S)
# 2020-01-02-03.04.05.123456, as DB2 writes a timestamp, or with a space before the clock.
_DASHED_STAMP = re.compile(r"(\d{4}-\d{1,2}-\d{1,2})[- T](\d{1,2})[.:](\d{2})[.:](\d{2})(\.\d{1,9})?")
# 20240105. and 20240105.0, a day a program wrote as a number.
DOT_AFTER_DAY = re.compile(r"^(\d{8}|\d{4}-\d{1,2}-\d{1,2})\.0*$")
# 2024-01-05 09时05分03秒, 20240105 9点05分: the clock in words behind a day in figures.
_WORDED_CLOCK = re.compile(r"(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}[ T]+|\d{8}[ T]*|\d{4}年\d{1,2}月\d{1,2}日\s*)(\d{1,2})[时時点點](\d{1,2})分(?:(\d{1,2})秒?)?")
# 2024-1-112:05: a day and an hour of three figures run together; 2024-1-11.05.03: a day and a dotted clock.
_RUN_TOGETHER = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d)(\d)(?:(\d):.*|\.\d{1,2}(?:\.\d{1,2})?(?![\d.:：]))", re.S)
_LONG_FRACTION = re.compile(r"(.*\d:\d{2}\.\d{6})\d{1,3}", re.S)


def day_is_open(raw):
    """Whether a day and the clock right behind it part in two ways: 2024-1-112:05 is the 1st at twelve or the 11th at two.

    2024-01-059:05 and 2024-1-176:08 part in one way only.
    """
    match = _RUN_TOGETHER.match(raw.strip())
    if match is None:
        return False
    year, month, first, second, third = match.groups()
    try:
        dt.date(int(year), int(month), int(first + second))
        dt.date(int(year), int(month), int(first))
    except ValueError:
        return False
    return int(second + (third or "")) < 24


def day_month_parts(raw):
    """(first, second) number of a date written d/m/yyyy or m/d/yyyy (05/01/2024, 05.01.2024 09:05), else None."""
    match = _DAY_MONTH_YEAR.fullmatch(raw)
    return (int(match[1]), int(match[3])) if match else None


def plain_time(raw, *, day_month=None, dashed=False, dotted=False):
    """An ordinary date-time spelling in the historical year-first form, or None when none applies.

    ``day_month`` is the order the cell's whole column proves ('dmy' or
    'mdy'); without it a d/m/yyyy date is not read. ``dashed`` reads
    2020-01-02-03.04.05.123456 too, ``dotted`` the day 20240105. and the
    clock of 2024-01-05 09时05分03秒 as well.
    """
    text = raw.strip()
    if dotted and (match := _WORDED_CLOCK.fullmatch(text)):
        text = f"{match[1].strip(' T')} {int(match[2]):02d}:{int(match[3]):02d}" + (f":{int(match[4]):02d}" if match[4] else "")
        if len(day := text.split(" ")[0]) == 8 and day.isdigit():
            text = f"{day[:4]}-{day[4:6]}-{day[6:]}{text[8:]}"
    if match := _CJK_STAMP.fullmatch(text):
        year, month, day, hour, minute, second = match.groups()
        text = f"{year}-{int(month):02d}-{int(day):02d}"
        if hour is not None:
            text += f" {int(hour):02d}:{int(minute):02d}" + (f":{int(second):02d}" if second is not None else "")
    elif day_month in ("dmy", "mdy") and (match := _DAY_MONTH_YEAR.fullmatch(text)):
        first, _, second, year, rest = match.groups()
        day, month = (first, second) if day_month == "dmy" else (second, first)
        text = f"{year}-{int(month):02d}-{int(day):02d}{rest}"
    if dashed and (match := _DASHED_STAMP.fullmatch(text)):
        text = f"{match[1]} {match[2]}:{match[3]}:{match[4]}{match[5] or ''}"
    if dotted:
        text = DOT_AFTER_DAY.sub(r"\1", text)
    if match := _DOTTED_CLOCK.fullmatch(text):
        text = f"{match[1]}{match[2]}{match[3]}:{match[4]}:{match[5]}"
    if match := _COMPACT_DAY.fullmatch(text):
        text = f"{match[1]}-{match[2]}-{match[3]} {match[4]}"
    if match := _LONG_FRACTION.fullmatch(text):
        text = match[1]
    return None if text == raw.strip() else text


def plain_clock(raw):
    """A clock spelling in the historical form, or None (F10): 09.05.03, a
    fraction of seven to nine digits, and 90503, Excel's HMMSS without its
    leading zero.

    Only a clock cell beside a separate date has these readings.
    """
    if match := re.fullmatch(r"(\d{1,2})\.(\d{2})\.(\d{2})", raw):
        return f"{match[1]}:{match[2]}:{match[3]}"
    if match := re.fullmatch(r"(\d{1,2}:\d{2}:\d{2}\.\d{6})\d{1,3}", raw):
        return match[1]
    return "0" + raw if re.fullmatch(r"\d{5}", raw) else None


_HOUR = re.compile(r"(上午|下午)?\s*([0-9]{1,2})\s*([时時点點])")


def printed_hour(text):
    """The hour as printed, never a replacement wall clock. Leave ambiguous halves of the day open."""
    if not text.endswith(("时", "時", "点", "點")):
        return None
    match = _HOUR.fullmatch(unicodedata.normalize("NFKC", text))
    if not match:
        return None
    period, digits, unit = match.groups()
    hour = int(digits)
    if period:
        if 1 <= hour <= 11:
            return hour + (12 if period == "下午" else 0)
        return None
    # 10时 uses the 24-hour clock. 10点 on its own does not distinguish morning from evening.
    return hour if hour < 24 and (unit in "时時" or hour > 12 or hour == 0) else None


# Retained time cells. v1 wrote a workbook date cell by its value, so a cell whose
# number format shows only the date read as its midnight; v2 writes each cell as
# the sheet shows it, that cell as its date. An import marks v2 only the records
# whose date cell it wrote so. v3 marks a clock deliberately kept apart from the
# day's scalar stamp: none of its literals may lend that stamp a minute or second.
# Other records and earlier structure readings keep their own v1/v2 evidence.
DAY_BOUND_POLICY = "source-time-roles-v3"
SOURCE_TIME_POLICY = DAY_BOUND_POLICY
SHOWN_SOURCE_TIME_POLICY = "source-time-roles-v2"
LEGACY_SOURCE_TIME_POLICY = "source-time-roles-v1"
SOURCE_TIME_POLICIES = frozenset({LEGACY_SOURCE_TIME_POLICY, SHOWN_SOURCE_TIME_POLICY, DAY_BOUND_POLICY})


def validate_source_time_evidence(raw):
    try:
        value = json.loads(raw)
        if (not isinstance(value, dict) or set(value) != {"policy", "ordinary_time_role", "values"}
                or value["policy"] not in SOURCE_TIME_POLICIES or value["ordinary_time_role"] not in {None, "transaction", "unspecified"}
                or not isinstance(value["values"], list)):
            return False
        for item in value["values"]:
            if (not isinstance(item, dict) or set(item) != {"role", "column", "column_index", "raw", "wall_clock", "offset", "utc", "basis"}
                    or item["role"] not in {"transaction", "posting", "receipt", "settlement", "unspecified"} or not isinstance(item["column"], str)
                    or type(item["column_index"]) is not int or item["column_index"] < 1 or not isinstance(item["raw"], str)
                    or not any(all(item[key] == expected for key, expected in reading.items()) for reading in (
                        source_time_value(item["raw"]), source_time_value(item["raw"], compact_offset=False, minute_offset=False)))):
                return False
        return True
    except (TypeError, ValueError, KeyError):
        return False
