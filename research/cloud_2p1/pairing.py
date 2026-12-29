"""Conservative corroboration in a closed synthetic issuer domain.

A reference is unique across the generated inventory by construction except
in adversarial controls. Do not infer that contract for an arbitrary bank.
"""
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import re

from app import mirror_pairs
from . import books, identity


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
    # Admit another posting only under the independently stipulated
    # one-event-per-reference issuer contract. Unknown keys never exclude.
    payers = [i for i, (_, _, row) in enumerate(rows) if row.flag == "借"]
    if len(payers) != 1 or any(row.flag not in ("借", "贷") for _, _, row in rows):
        return stop("additional_observation")
    index, = payers
    a = rows[index][2]
    candidates, exclusions = [], []
    for i, (member, n, row) in enumerate(rows):
        if i == index:
            continue
        if row.ref == a.ref:
            candidates.append(i)
        elif (re.fullmatch(r"SYN-REF-[0-9]{6}", row.ref)
              and mirror_pairs._evident_serial(row.serial) and row.serial != a.serial
              and row.memo == "转账" and row.peer == a.owner and row.owner == a.peer
              and row.currency == a.currency and row.amount == a.amount):
            exclusions.append({"member": member, "row": n, "basis": "distinct_issuer_event", "column": 12})
        else:
            return stop("unexcluded_rival")
    if len(candidates) != 1 or len({row.ref for i, (_, _, row) in enumerate(rows) if i != index}) != len(rows)-1:
        return stop("nonunique_reference")
    other, = candidates
    if rows[index][0] == rows[other][0]:
        return stop("one_book")
    b = rows[other][2]
    if ((a.flag, b.flag) != ("借", "贷") or a.owner == b.owner or not identity.known(a.owner) or not identity.known(b.owner)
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
    return dict(scope=scope, pairs=[tuple(sorted((index, other)))], exclusions=exclusions,
                reason="shared_scoped_reference")


def project(files, pairs):
    """Fold only the amount projection. Keep every physical support."""
    rows = flatten(files)
    folded = {right for left, right in pairs} | cancellations(files)
    totals = {}
    for n, (_, _, row) in enumerate(rows):
        if n not in folded:
            totals[row.currency] = totals.get(row.currency, Decimal(0)) + Decimal(row.amount)
    return {k: format(v, ".2f") for k, v in totals.items()}


def cancellations(files):
    """Narrow D6 subcase. Only a unique earlier debit in the same complete
    book with explicit reversal wording and an exact adjacent balance return.
    Unknown patterns are outside this projection, never silently netted.
    """
    removed = set()
    offset = 0
    for file in files:
        for i, back in enumerate(file):
            if back.memo == "转账":
                continue
            previous = file[:i]
            if (back.memo != "冲正" or back.flag != "贷" or not previous or not identity.known(back.peer)
                    or not identity.known(back.owner) or back.currency not in {"CNY", "USD"}):
                raise ValueError("unverified reversal")
            original = previous[-1]
            matching = [p for p in file if (p.owner, p.currency, p.amount, p.peer) ==
                        (back.owner, back.currency, back.amount, back.peer) and p.flag == "借"
                        and p.stamp <= back.stamp]
            if (matching != [original] or original.memo != "转账" or not original.balance or not back.balance
                    or len(original.stamp) != 19 or len(back.stamp) != 19
                    or not original.stamp < back.stamp or original.stamp[:10] != back.stamp[:10]
                    or Decimal(original.balance) + Decimal(back.amount) != Decimal(back.balance)):
                raise ValueError("unverified reversal")
            removed.update((offset+i-1, offset+i))
        offset += len(file)
    return removed
