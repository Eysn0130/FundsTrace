"""Small independent diagnostic for what a recorded balance could establish.

Only the three-line synthetic window. An external gap stays a gap. A unique
arithmetical order is a conditional observation and cannot add clock precision
or turn an unknown opening into an independently supplied one.
"""
from datetime import datetime, time
from itertools import permutations


def bounds(clock):
    start = end = datetime.fromisoformat(clock)
    if len(clock) == 10:
        end = datetime.combine(start.date(), time.max)
    return start, end


def feasible(window):
    rows = window.rows
    if (len(rows) != 3 or tuple(r.id for r in rows) != window.manifest or len(set(window.manifest)) != 3
            or any(r.currency != window.currency for r in rows)):
        return []
    signed = [rows[0].amount, -rows[1].amount, -rows[2].amount]
    found = []
    for order in permutations(range(3)):
        earliest = datetime.min
        balance = window.opening
        inferred = balance is None
        if inferred:
            # Only model the shorter interval when its first post balance
            # itself supplies an opening. Do not assume zero.
            first = rows[order[0]]
            if first.post is None:
                continue
            balance = first.post - signed[order[0]]
        opening = balance
        if opening < 0:
            continue
        for index in order:
            row = rows[index]
            left, right = bounds(row.clock)
            earliest = max(earliest, left)
            balance += signed[index]
            if earliest > right or balance < 0 or (row.post is not None and balance != row.post):
                break
        else:
            found.append({"order": [rows[i].id for i in order], "inferred": inferred, "opening": opening})
    return found
