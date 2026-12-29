"""Conservative corroboration in a closed synthetic issuer domain.

A reference is unique across the generated inventory by construction except
in adversarial controls. Do not infer that contract for an arbitrary bank.
"""
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import re

from app import mirror_pairs
from . import books


def flatten(files):
    return [(f"book{i}.csv", n, row) for i, file in enumerate(files) for n, row in enumerate(file, 2)]


def check(files):
    """Only the first debit is in question. Never drop a row during competition."""
    rows = flatten(files)
    scope = [{"member": file, "row": n, "sha256": sha256(books.csv([p])).hexdigest()}
             for file, n, p in rows]
    def stop(reason):
        return dict(scope=scope, pairs=[], reason=reason)
    if len(rows) < 2:
        return stop("no_second_observation")
    if len(rows) != 2 or len(files) != 2:
        return stop("additional_observation")
    a, b = [p for _, _, p in rows]
    if a.flag == "贷":
        a, b = b, a
    if ((a.flag, b.flag) != ("借", "贷") or a.owner == b.owner or not a.owner or not b.owner
            or (a.peer, b.peer) != (b.owner, a.owner)):
        return stop("endpoints")
    if (a.currency != b.currency or a.currency not in {"CNY", "USD"} or a.amount != b.amount
            or not re.fullmatch(r"[0-9]{1,16}\.[0-9]{2}", a.amount) or Decimal(a.amount) <= 0):
        return stop("currency_or_amount")
    if (not re.fullmatch(r"SYN-REF-[0-9]{6}", a.ref) or a.ref != b.ref
            or not mirror_pairs._evident_serial(a.serial) or a.serial != b.serial
            or a.memo != "转账" or b.memo != "转账"):
        return stop("insufficient_reference")
    try:
        t, u = [datetime.strptime(row.stamp, "%Y-%m-%d %H:%M:%S") for row in (a, b)]
    except ValueError:
        return stop("precision")
    if any(x.time() == datetime.min.time() for x in (t, u)) or not 0 <= (u-t).total_seconds() <= 120:
        return stop("order")
    return dict(scope=scope, pairs=[(0, 1)], reason="shared_scoped_reference")


def project(files, pairs):
    """Fold only the amount projection. Keep every physical support."""
    rows = flatten(files)
    folded = {right for left, right in pairs}
    totals = {}
    for n, (_, _, row) in enumerate(rows):
        if n not in folded:
            totals[row.currency] = totals.get(row.currency, Decimal(0)) + Decimal(row.amount)
    return {k: format(v, ".2f") for k, v in totals.items()}
