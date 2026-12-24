"""Money in and out of a file's counted rows, per currency, for the import receipt.

A row counts to the side its own account stands on; where it is written at both
ends, to the side the row was read as. A row without either (a table of payers
and payees) is counted `undirected`, so the parts of a currency add up to its total. Where no row of a
currency has a side, neither can be told: both are None, not zero.
"""
from decimal import Context, Decimal
import json

_EXACT = Context(prec=60)
_ZERO = Decimal("0.00")


def _read_side(details):
    """The side the reading settled on, as the row's own evidence keeps it."""
    posted = json.loads(details.get("source_ledger_evidence") or "{}").get("direction")
    ends = json.loads(details.get("resolution_evidence") or "{}").get("own_side")
    return posted if posted in ("in", "out") else {"payee": "in", "payer": "out"}.get(ends, "undirected")


def side(row, records):
    """``records`` are those of the row's plan, numbered on from the first: an archive's member starts where the last ended."""
    own, payer, payee = row.get("self_account"), row.get("payer_account"), row.get("payee_account")
    if own and payer == own == payee:
        return _read_side(records[row["_source_row"] - records[0]["record_no"]]["details"])
    return "undirected" if not own else "in" if own == payee else "out" if own == payer else "undirected"


class DirectionTotals:
    def __init__(self):
        self._sums = {}

    def add(self, row, records):
        sums = self._sums.setdefault(row["currency"], {})
        name = side(row, records)
        sums[name] = _EXACT.add(sums.get(name, _ZERO), row["amount"])

    def result(self):
        found = {}
        for currency, sums in sorted(self._sums.items()):
            told = "in" in sums or "out" in sums
            found[currency] = {name: format(sums.get(name, _ZERO), ".2f") if told else None for name in ("in", "out")}
            if "undirected" in sums:
                found[currency]["undirected"] = format(sums["undirected"], ".2f")
        return found
