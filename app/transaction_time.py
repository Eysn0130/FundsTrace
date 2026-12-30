"""Every payment's time is China's: a time written without an offset is taken so, and one with an offset is read into it
at import (``in_china``, ruling of 2026-12-30). ``trade_time`` holds that clock, the original text and its offset stand
beside it, and ``trade_time_utc`` is blank.

Rows imported before keep the clock their source writes and the instant in ``trade_time_utc``, and stay a time domain of
their own until their original is read again: stable display order across the two is not evidence of chronology.
"""
from datetime import datetime, time, timedelta, timezone
import re

# A time without an offset is China's time, and one with an offset is read into it (ruling of 2026-12-30).
CHINA = timedelta(hours=8)
FIELDS = ("trade_time_utc", "trade_time_original", "trade_time_offset")


def display_record(records):
    """Use a unique payer posting in the selection, even across source-local IDs."""
    payers = [r for r in records if r.get("self_account") and r["self_account"] == r.get("payer_account")]
    if len(payers) == 1:
        return payers[0]
    return min(records, key=lambda r: (basis(r), clock(r) is None, clock(r) or datetime.min, int(r["id"])))


def parsed(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value



def in_china(utc):
    """The clock in China at an instant written as UTC (2026-01-02T03:04:05.000000Z)."""
    return datetime.fromisoformat(utc.removesuffix("Z")) + CHINA


def labelled(row):
    """The clock a row writes beside an offset that is not China's, or None: exports often put a wrong offset on local time."""
    text = row.get("trade_time_original")
    if row.get("trade_time_utc") is not None or not text or row.get("trade_time_offset") in (None, "", "+08:00"):
        return None
    from .table_time_formats import source_time_value
    return datetime.fromisoformat(source_time_value(text)["wall_clock"])


def instant(row):
    """The moment in UTC of a row whose source writes an offset, or None."""
    if row.get("trade_time_utc") is not None:
        return parsed(row["trade_time_utc"]).replace(tzinfo=None)
    stamp = parsed(row.get("trade_time_wall") or row.get("trade_time")) if row.get("trade_time_offset") else None
    return stamp - CHINA if stamp is not None else None


def columns(rows):
    """The headings under which a workbook states the time an original writes beside an offset, where one of ``rows`` does."""
    if any(row.get("trade_time_utc") is not None for row in rows):
        return {"trade_time_wall": "来源壁钟", "trade_time_original": "来源时间原文", "trade_time_offset": "来源偏移",
                "trade_time_utc": "UTC瞬间", "trade_time_basis": "时间依据"}
    return {"trade_time_wall": "北京时间", "trade_time_original": "来源时间原文", "trade_time_offset": "来源偏移"}


def sql_instant(alias=""):
    p = alias + "." if alias else ""
    return f"coalesce({p}trade_time_utc,case when {p}trade_time_offset is not null then {p}trade_time-interval 8 hour end)"


def bound(value):
    stamp = parsed(value)
    if stamp is not None and stamp.tzinfo is not None:
        if isinstance(value, str):
            match = re.search(r"(Z|[+-][0-9]{2}:[0-9]{2})$", value)
            if not match or match[0] == "-00:00" or (match[0] != "Z" and
                    (int(match[0][1:3]) >= 24 or int(match[0][4:]) >= 60)):
                raise ValueError("时间边界的显式偏移无效或未知")
        if stamp.utcoffset().total_seconds() % 60:
            raise ValueError("时间偏移须精确到分钟")
    return stamp

def utc_bound(value):
    """An offset interval bound as naive UTC.

    A bound on the calendar's first or last day can convert past it; no record
    lies beyond, so the bound becomes the calendar's own edge.
    """
    try:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    except OverflowError:
        return datetime.min if value.year == datetime.min.year else datetime.max


def basis(row):
    return "utc" if row.get("trade_time_utc") is not None else "unqualified"


def clock(row):
    value = parsed(row.get("trade_time_utc") or row.get("trade_time"))
    return value.replace(tzinfo=None) if value is not None else None


def order_key(row):
    """Listing order: zoned rows by UTC instant, then unqualified rows by wall
    clock, then undated rows. The two clocks are never interleaved, because
    their relative order is unknown; within one, microseconds decide."""
    value = clock(row)
    return value is None, basis(row) != "utc", value


def text(value):
    return value.isoformat(sep=" ") if isinstance(value, datetime) else value


_BARE_MIDNIGHT = re.compile(r"(\d{4}-\d{2}-\d{2})[ T]00:00(?::00(?:\.0+)?)?")
# The names under which results state the time of a payment. Bounds a user chose
# (start, end, until) and calendar limits are no payment's time and keep theirs.
_PAYMENT_TIMES = frozenset({"trade_time", "trade_time_wall", "time", "start_time", "end_time", "first_time", "last_time",
                            "tmin", "tmax", "time_min", "time_max", "source_time", "cancellation_time"})


def written(value, utc=None, midnights=()):
    """A payment's time as a file for a reader states it, as text.

    A midnight without an explicit offset proves no time of day (time_precision.of):
    the file states its day alone. ``utc`` is the payment's instant, where its
    source writes an offset; its midnight is then a time and stays. So does that of the
    days ``midnights``, where the original itself writes it (time_precision.written_midnights)."""
    value = text(value)
    if utc is None and isinstance(value, str) and (bare := _BARE_MIDNIGHT.fullmatch(value)) and bare[1] not in midnights:
        return bare[1]
    return value


def written_cell(raw, stamp, utc=None):
    """``written`` for the text of an original's own cell and the time ``stamp`` the program reads in it, if any."""
    if utc is None and stamp is not None and stamp.time() == datetime.min.time():
        return stamp.date().isoformat()
    return raw if utc is not None or not isinstance(raw, str) else re.sub(r"(?<=\d)[ T]+0?0(?P<mark>[:.])00(?:(?P=mark)00(?:\.0+)?)?$", "", raw.strip())


def written_times(value):
    """``value``, a result of dicts and lists, with every payment's time in it as ``written``.

    A proved midnight is known by its own Z or offset, by the instant beside it, or by the mark
    ``midnight`` a posting carries: False where the source writes an offset (table_amount_sign). One its original
    writes out is known by its day in ``written_midnights`` (time_precision.show_midnights)."""
    if isinstance(value, dict):
        utc = value.get("trade_time_utc") or value.get("source_time_utc") or value.get("midnight") is False or None
        midnights = value.get("written_midnights") or ()
        return {key: written(item, utc, midnights) if key in _PAYMENT_TIMES and isinstance(item, (str, datetime))
                else written_times(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [written_times(item) for item in value]
    return value


def public(row):
    utc = parsed(row.get("trade_time_utc"))
    return {"trade_time": row.get("trade_time_original") or text(row.get("trade_time")),
            "trade_time_wall": text(row.get("trade_time_wall", row.get("trade_time"))),
            "trade_time_utc": text(utc.replace(tzinfo=None)).replace(" ", "T") + "Z" if utc is not None else None,
            "trade_time_original": row.get("trade_time_original"),
            "trade_time_offset": row.get("trade_time_offset"), "trade_time_basis": basis(row)}


def domains(rows):
    return {basis(row) for row in rows if row.get("trade_time") is not None}


def summary(rows):
    kinds = domains(rows)
    values = [clock(row) for row in rows if row.get("trade_time") is not None]
    kind = next(iter(kinds)) if len(kinds) == 1 else "mixed" if kinds else "unknown"
    suffix = "Z" if kind == "utc" else ""
    return {"time_basis": kind, "time_ordering": "unknown" if len(kinds) > 1 else "within_basis",
            "time_min": text(min(values)) + suffix if values and len(kinds) == 1 else None,
            "time_max": text(max(values)) + suffix if values and len(kinds) == 1 else None}


def sql_clock(alias=""):
    p = alias + "." if alias else ""
    return f"coalesce({p}trade_time_utc,{p}trade_time)"


def sql_order(alias=""):
    p = alias + "." if alias else ""
    return f"({p}trade_time_utc is not null) desc,{sql_clock(alias)} desc nulls last,{p}id desc"


def sql_bounds(alias="", low="tmin", high="tmax"):
    p = alias + "." if alias else ""
    domain = f"case when {p}trade_time_utc is not null then 'utc' else 'unqualified' end"
    kinds = f"count(distinct {domain}) filter(where {p}trade_time is not null)"
    suffix = f"case when bool_or({p}trade_time_utc is not null) then 'Z' else '' end"
    return ",".join(f"case when {kinds}=1 then cast({op}({sql_clock(alias)}) as varchar)||{suffix} end {name}"
                    for op, name in (("min", low), ("max", high))) + f",case when {kinds}>1 then 'mixed' when bool_or({p}trade_time_utc is not null) then 'utc' else 'unqualified' end time_basis"


def window(start=None, end=None, alias=""):
    """Bare bounds select the clock of ``trade_time``; offset bounds select the rows whose source writes an offset."""
    bounds = [bound(value) for value in (start, end) if value is not None and value != ""]
    aware = {value.tzinfo is not None for value in bounds}
    if len(aware) > 1:
        raise ValueError("时间边界须同为来源壁钟，或同带显式偏移")
    absolute = aware == {True}
    p = alias + "." if alias else ""
    column = sql_instant(alias) if absolute else p + "trade_time"
    clauses, params = [], []
    for value, op in ((start, ">="), (end, "<=")):
        if value is None or value == "":
            continue
        raw = value
        value = bound(value)
        if absolute:
            value = utc_bound(value)
        elif op == "<=" and isinstance(raw, str) and len(raw) == 10:
            value = value.replace(hour=23, minute=59, second=59, microsecond=999999)
        clauses.append(column + op + "?")
        params.append(value)
    return " and ".join(clauses), params, "utc" if absolute else "source_wall_clock"


def matches(row, start, end):
    bounds = [value for value in (start, end) if value is not None]
    absolute = bool(bounds and bounds[0].tzinfo is not None)
    value = instant(row) if absolute else parsed(row.get("trade_time"))
    if value is None:
        return False
    if absolute:
        start = utc_bound(start) if start else None
        end = utc_bound(end) if end else None
    return (start is None or value >= start) and (end is None or value <= end)


# A playback point cumulates the records a window selected on the clock they
# share: an offset point compares UTC instants, a bare point source wall clocks.
# It never replaces a window bound, whose basis may differ.
def point_basis(point):
    return "utc" if point.tzinfo is not None else "unqualified"


def not_after(row, point):
    """Whether a dated record of the point's basis is not later than the point."""
    if point.tzinfo is not None:
        return (at := instant(row)) is not None and at <= utc_bound(point)
    if basis(row) != point_basis(point):
        return False
    return clock(row) <= point


def sql_not_after(point, alias=""):
    p = alias + "." if alias else ""
    if point.tzinfo is not None:
        return f"{sql_instant(alias)}<=?", [utc_bound(point)]
    return f"({p}trade_time_utc is null and {p}trade_time<=?)", [point]


# A record whose source proves no time of day (time_precision.day_only: only its
# date, or a midnight its source cells do not prove) happened that day at an unknown time.
# A bare point inside the day, its midnight included, does not prove it; the day's
# last instant does. The window still selects it by that date.
def day_end(stamp):
    return datetime.combine(stamp.date(), time.max)


def open_day(point):
    """The midnight of the day a bare point lies inside, or None at an instant or a day's end."""
    if point is None or point.tzinfo is not None or point.time() == time.max:
        return None
    return datetime.combine(point.date(), time.min)


def open_start(start, point):
    """The midnight of the day a bare window starts inside, once a bare point has reached the start.

    Such a record of that day may lie before the start or after it. No point
    proves it inside the window, so every frame lists it apart. The window,
    played or not, still leaves it out by its stored midnight.
    """
    if start is None or point is None or start.tzinfo is not None or point.tzinfo is not None or point < start:
        return None
    midnight = datetime.combine(start.date(), time.min)
    return None if start == midnight else midnight


def open_end(end, point):
    """The midnight of the day a bare window ends inside, once a bare point has reached that day.

    Such a record of that day may lie before the end or after it. The window
    selects it by its stored midnight, but no point, at the end or after it,
    proves it inside, so from that midnight on every frame lists it apart.
    """
    if end is None or point is None or end.tzinfo is not None or point.tzinfo is not None or end.time() == time.max:
        return None
    midnight = datetime.combine(end.date(), time.min)
    return midnight if point >= midnight else None


def open_days(end, point):
    """Stored midnights of the selected records with no proved time of day that a bare frame lists apart.

    The point's own day (open_day) and the day a bare window ends inside
    (open_end). The day it starts inside (open_start) is not selected at all."""
    return {day for day in (open_day(point), open_end(end, point)) if day is not None}


def point_text(value):
    """A playback point as shown: a bare point at a day's last instant holds the whole day."""
    value = text(value)
    return value[:10] + " 当日结束" if isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}[ T]23:59:59\.999999", value) else value
