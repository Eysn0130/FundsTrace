"""Whether a source clock records a time of day, from import time evidence.

Shared by trace review and mirror pairing so both read one precision rule.
"""
from __future__ import annotations

from datetime import time
import json

from . import table_import, transaction_time


def of(trade_time, locator):
    """Return (precision, source_day): 'date', 'date_or_midnight', 'time' or None."""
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
    # Workbook cells with a date format can also be recorded as midnight text.
    if (locator.get("sheet") and midnight
            and all(table_import._date_only(raw) or raw == transaction_time.text(stamp) for raw in inputs)):
        return unproved_clock
    return "time", None
