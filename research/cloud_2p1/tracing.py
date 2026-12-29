"""Validate a closed synthetic deposit window before calling the exact allocator."""
from datetime import datetime, time

from app import principal
from . import identity


def allocate(opening, rows):
    entries = [dict(id=line.id, direction="out" if i else "in", amount=line.amount, post_balance=line.post)
               for i, line in enumerate(rows)]
    return principal.allocate_ledger(opening, entries, {rows[0].id}, [line.id for line in rows[1:]])


def trace(window):
    def stop(reason):
        return {"status": reason, "shares": None, "draw": []}
    rows = window.rows
    if (len(rows) < 2 or len(rows) > 24 or tuple(r.id for r in rows) != window.manifest
            or len(set(window.manifest)) != len(rows)
            or any(not isinstance(r.id, str) or not r.id.strip() for r in rows)):
        return stop("coverage")
    if type(window.opening) is not int or window.opening < 0:
        return stop("unknown_opening")
    last = None
    for line in rows:
        if line.currency != window.currency or window.currency not in {"CNY", "USD"}:
            return stop("currency")
        if type(line.amount) is not int or line.amount <= 0:
            return stop("amount")
        if type(line.post) is not int or line.post < 0:
            return stop("unknown_balance")
        try:
            clock = datetime.strptime(line.clock, "%Y-%m-%d %H:%M:%S")
        except (ValueError, TypeError):
            return stop("time_precision")
        if clock.time() == time.min or last is not None and clock <= last:
            return stop("order")
        last = clock
    allocation = allocate(window.opening, rows)
    if allocation["status"] != "ok":
        return stop(allocation["reason"])
    shares = []
    for target, line in zip(allocation["targets"], rows[1:], strict=True):
        if target["id"] != line.id:
            raise ValueError("misbound target")
        shares.append((line.peer, target["min"], target["max"]))
    known = all(identity.known(r.peer) for r in rows)
    certain = all(low == high == r.amount for (_, low, high), r in zip(shares, rows[1:], strict=True))
    return {"status": "open_peer" if not known else "destination" if certain else "range",
            "shares": shares, "currency": window.currency, "targets": list(window.manifest[1:]),
            "draw": list(window.manifest[1:]) if known and certain else []}
