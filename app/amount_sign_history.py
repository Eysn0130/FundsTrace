"""Reproduce the direction a retained preview showed under its saved reading.

These readings are comparison inputs only. New uploads and P5 re-read the original
with the active rules. In particular, v4 intentionally omitted blank balances and
v4/v5 compared wall times and transaction currencies, even on a foreign posting.
v6 used the former, unscaled posting reader. Both v6 and v7 compared seconds
as instants and grouped unassigned card rows separately. v8 kept literal
account and card spellings and considered only the selected closing balance.
v9 used physical books but its former original and posting column grammar.
v10 checked subject-first declarations and allowed overlapping holder sets.
v11 checked only selected holder names and moved bilingual captions as subjects.
v12 retained the former posting qualifiers, caption splits and balance roles.
v13 left trailing caption separators attached and read only colon-delimited balance scales.
v14 still split adjacent declarations before separating the table title.
v15 could discard an unread comma-separated value or miss the label after a title.
v16 could split a posting subject or a parenthesized continuation at an inner label.
v17 split off a peer qualifier linked by a possessive or account noun.
Correcting those here would invalidate a comparison against an old ready session.
"""
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal


REPLAYABLE = (3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17)


def saved(version, current):
    """True selects today's reading, integers are frozen readings, False predates the feature."""
    if version is None:
        return False
    if type(version) is not int:
        raise ValueError("Invalid amount-sign reading")
    if version == current:
        return True
    if version not in REPLAYABLE:
        raise ValueError("Unsupported amount-sign reading")
    return version


def _participates(version, row, breaks):
    from .table_amount_sign import DECIDED

    if (row["status"] != DECIDED or not row["flag"] or row["column"] or row.get("held")
            or row.get("code") is not None or not row.get("chain_balance") or row.get("amount") is None):
        return False
    if version == 4:
        return row.get("balance") is not None
    return (row["direction"] == row["flag"] and (row["path"], row["row"]) not in breaks
            and not any(row.get(k) for k in ("coded", "reversal", "status_unknown", "sign_read",
                                            "declared", "signed_heading", "reason")))


def inverted(version, members, breaks, *, unlocated):
    """Return exactly the former flag overrides by (member, physical row)."""
    if type(version) is not int or version not in REPLAYABLE:
        raise ValueError("Expected a historical amount-sign version")
    if version in (6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17):
        from .table_amount_sign import flag_inverted_segments
        return {} if unlocated else flag_inverted_segments(members, breaks, version)
    if version == 3 or (version == 5 and unlocated):
        return {}
    books = defaultdict(list)
    for row in members:
        if not (row.get("own") and row.get("currency") and row.get("time")):
            if version == 5:
                return {}
            continue
        if version == 4 and not _participates(version, row, breaks):
            continue
        card = row.get("card") if version == 5 else None
        books[row["own"], card, row["currency"]].append(row)

    def clock(row):
        return datetime.fromisoformat(row["time"])

    result = {}
    for book in books.values():
        if len(book) <= 20:
            continue
        if version == 5 and (any(row.get("midnight") for row in book)
                             or len({bool(row.get("utc")) for row in book}) != 1):
            continue
        instants = Counter(map(clock, book))
        proposed, amounts, last = {}, [], None
        for row in sorted(book, key=clock):
            if version == 5 and not _participates(version, row, breaks):
                last = None
                continue
            key = row["path"], row["row"]
            proposed[key] = None
            if row.get("balance") is None or instants[clock(row)] > 1:
                last = None
                continue
            balance = Decimal(row["balance"])
            if last is not None:
                delta = balance - last
                amount = abs(Decimal(row["amount"]))
                if amount and abs(delta) == amount:
                    direction = "in" if delta > 0 else "out"
                    if direction == row["direction"] or (version == 5 and row.get("witness")
                                                         and row["witness"] != direction):
                        break
                    proposed[key] = direction
                    amounts.append(amount)
            last = balance
        else:
            if len(amounts) >= 20 and len(set(amounts)) >= 5 and {"in", "out"} <= set(proposed.values()):
                result.update(proposed)
    return result
