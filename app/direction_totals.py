"""Money in and out of a file's counted rows, per currency, for the import receipt.

A row counts to the side its own account stands on. A row whose own account
stands on neither or on both (a table of payers and payees) is counted
`undirected`, so the parts of a currency add up to its total. Where no row of a
currency has a side, neither can be told: both are None, not zero.
"""
from decimal import Context, Decimal

_EXACT = Context(prec=60)
_ZERO = Decimal("0.00")


def side(row):
    own, payer, payee = row.get("self_account"), row.get("payer_account"), row.get("payee_account")
    if not own or payer == payee:
        return "undirected"
    return "in" if own == payee else "out" if own == payer else "undirected"


class DirectionTotals:
    def __init__(self):
        self._sums = {}

    def add(self, row):
        sums = self._sums.setdefault(row["currency"], {})
        name = side(row)
        sums[name] = _EXACT.add(sums.get(name, _ZERO), row["amount"])

    def result(self):
        found = {}
        for currency, sums in sorted(self._sums.items()):
            told = "in" in sums or "out" in sums
            found[currency] = {name: format(sums.get(name, _ZERO), ".2f") if told else None for name in ("in", "out")}
            if "undirected" in sums:
                found[currency]["undirected"] = format(sums["undirected"], ".2f")
        return found
