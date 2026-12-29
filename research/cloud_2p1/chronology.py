"""Compare exact synthetic clocks to the retained source evidence as well as v1."""
from datetime import datetime


def require_clock(ok, problem):
    if not ok:
        raise ValueError(problem)


def attach(case, items, rows):
    from app import time_precision
    locators = time_precision.evidence(int(case), [item["id"] for item in items])
    for item in items:
        key = item["id"]
        stamp = item["trade_time_wall"]
        locator = locators[int(key)]
        precision, _ = time_precision.of(stamp, locator)
        require_clock(item["trade_time_basis"] == "unqualified" and item["trade_time_utc"] is None
                      and item["trade_time_offset"] is None, "unexpected clock basis")
        rows[key]["clock"] = {"wall": stamp, "precision": precision,
                              "seconds": time_precision.writes_seconds(locator)}


def original(raw):
    day = len(raw) == 10
    parsed = datetime.fromisoformat(raw)
    return {"wall": parsed.isoformat(sep=" "), "precision": "date" if day else "time", "seconds": not day}


def match(row, raw):
    require_clock(row["clock"] == original(raw), "registered timestamp or precision changed")
