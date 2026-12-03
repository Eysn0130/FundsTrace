"""Read the reported transaction clock without making a financial admission."""
import re

from app import table_financial, table_import, table_time_formats


def _clock_digits(raw, item):
    # The parser has already validated this source value. Count only the
    # precision actually written in the clock, ignoring its explicit offset.
    literal = re.sub(r"(?:Z|[+-][0-9]{2}:[0-9]{2})$", "", raw.strip())
    fraction = re.search(r":\d{2}\.(\d{1,6})$", literal)
    if fraction:
        return len(fraction[1])
    if item.get("time_format") == "HHMMSSFFFFFF":
        return 6
    return -1 if literal.count(":") == 1 else 0


def _resolution(digits):
    return "minute" if digits < 0 else "second" if digits == 0 else "fraction"


def _literal_resolution(cell, item, encoding):
    if cell is None or cell["kind"] not in ("text", "date"):
        return None
    # OOXML date cells can hold a literal. The BIFF reader decodes
    # date-formatted serials to text, so those strings cannot prove precision.
    if cell["kind"] == "date" and encoding != "xlsx":
        return None
    raw = cell["value"].strip()
    if not raw:
        return None
    if spec := item.get("time_format"):
        day = table_import._date_only(raw)
        if not table_time_formats.validate(raw, spec, date_only=day, precise=item.get("precise_time", False)):
            return None
        return "day" if day else _resolution(_clock_digits(raw, item))

    source = table_time_formats.source_time_value(raw)
    if source["basis"] == "invalid_offset":
        return None
    wall = source["wall_clock"]
    # This is a literal classification, independent of the profile's or
    # column's authority to normalize the value as a transaction clock.
    if table_import._time(wall, compact_dated_clock=True) is not None:
        return "day" if table_import._date_only(wall) else _resolution(_clock_digits(wall, item))
    if ":" in wall and table_financial.clock(wall) is not None:
        return _resolution(_clock_digits(wall, item))
    return None


def _witness(column, heading, cell, finding, item, encoding):
    return {"column": column, "heading": heading, "raw": cell["value"] if cell else None,
            "kind": cell["kind"] if cell else None, "finding": finding,
            "literal_resolution": _literal_resolution(cell, item, encoding)}


def resolve(header, cells, profile, result, encoding):
    headings = {cell["column"]: cell["value"] for cell in header if cell.get("present", True)}
    if not headings:
        return
    labels = [headings.get(n, "") for n in range(1, max(headings) + 1)]
    values = {cell["column"]: cell for cell in cells if cell.get("present", True)}
    row = [values[n]["value"] if n in values else None for n in range(1, len(labels) + 1)]
    candidates = table_import._candidates(labels, profile)
    active = {"trade_time": [], "time_part": []}
    blocked_cell_type = False
    transaction_columns = set()
    column_items = {}
    citations = result["witnesses"]
    for field in active:
        for item in candidates.get(field, ()):
            index = item["index"]
            cell = values.get(index + 1)
            role = item.get("time_role") or table_import._source_time_role(
                table_import._header_parts(labels[index], profile)[0])
            finding = "unresolved" if role == "transaction" else "other_role"
            if index not in column_items:
                citations.append(_witness(index + 1, labels[index], cell, finding, item, encoding))
            column_items[index] = item
            if role == "transaction":
                transaction_columns.add(index)
            elif not item.get("time_corroborates"):
                continue
            if cell and cell["kind"] not in ("text", "date") and cell["value"] != "":
                # Numeric workbook serials and formula caches do not carry
                # the original number format in this physical-cell reader.
                blocked_cell_type = True
                row[index] = None
            active[field].append({**item, "source_name": labels[index]})
    for index, role in table_import._unsupported_time_columns(labels, profile):
        if role == "transaction":
            if index not in column_items:
                cell = values.get(index + 1)
                citations.append(_witness(index + 1, labels[index], cell, "unresolved", {}, encoding))
            result["reason"] = "invalid_time"
            return
    if not transaction_columns:
        result["reason"] = "role_unproved"
        return
    issues, parts = [], {}
    times = table_import._financial_times(
        row, active, issues, compact_dated_clock=profile == table_import.COMPACT_DATED_CLOCK_PROFILE,
        source_parts=parts, corroboration_notes={} if profile == table_import.TRADE_CLOCK_PRECISION_TRIAL_PROFILE else None)
    explicit = {i: part for i, part in parts.items() if i in transaction_columns}
    for witness in citations:
        index = witness["column"] - 1
        # A bare compact clock is only precise here if the existing source
        # parser validated it in its clock column.
        if (witness["literal_resolution"] is None and witness["kind"] == "text"
                and index in parts and parts[index][0] == "clock"):
            witness["literal_resolution"] = _resolution(_clock_digits(witness["raw"], column_items[index]))
        if index in explicit:
            witness["finding"] = explicit[index][0]
        elif index in parts:
            witness["finding"] = "corroborating"
    days = {value.date() for kind, value in explicit.values() if kind == "date"}
    if "conflicting_time" in issues or len(set(times)) > 1:
        result["reason"] = "conflicting_time"
        return
    if len(days) == 1:
        result.update(value=next(iter(days)).isoformat(), trade_time_precision="date", resolution="day")
    if blocked_cell_type or issues:
        result["reason"] = ("cell_type_unproved" if blocked_cell_type else
                            "invalid_time" if "invalid_time" in issues else "missing_time")
        return
    clock_parts = [(i, p) for i, p in explicit.items() if p[0] != "date"]
    if not clock_parts:
        result["reason"] = "date_only" if days else "missing_time"
        return

    if not days and not any(part[0] == "datetime" for _, part in clock_parts):
        result["reason"] = "missing_time"
        return
    stamp = times[0]
    # The XLS reader renders a decoded date as text, which can introduce
    # midnight. For XLSX t="d", the physical reader returns the XML literal.
    if (encoding == "xls" and not any((stamp.hour, stamp.minute, stamp.second, stamp.microsecond))
            and all(values[i+1]["kind"] == "date" for i, _ in clock_parts)):
        result.update(value=stamp.date().isoformat(), trade_time_precision="date_or_midnight",
                      resolution="day", reason="cell_type_unproved")
        return
    offsets = {table_time_formats.source_time_value(row[i])["offset"] for i, _ in clock_parts}
    if len(offsets) != 1:
        result["reason"] = "timezone_unproved"
        return
    if offsets == {None} and not any((stamp.hour, stamp.minute, stamp.second, stamp.microsecond)):
        # A written 00:00:00 without an offset may be a dropped time of day, as
        # time_precision.of reads it: only the date is reported.
        result.update(value=stamp.date().isoformat(), trade_time_precision="date_or_midnight",
                      resolution="day", reason="date_only")
        return
    digits = max(_clock_digits(row[i], column_items[i]) for i, _ in clock_parts)
    resolution = _resolution(digits)
    value = stamp.isoformat(sep=" ", timespec="minutes" if digits < 0 else "seconds")
    if digits > 0:
        value += "." + f"{stamp.microsecond:06d}"[:digits]
    result.update(state="reported", reason="source_clock", value=value + (offsets.pop() or ""),
                  trade_time_precision="time", resolution=resolution)
