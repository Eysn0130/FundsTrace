"""Narrow proof experiment, for complete synthetic deposit tables only."""
from datetime import datetime
from decimal import Decimal
import re

from app import balance_chain
from app.services.decisions import evidence_import, import_columns, import_proofs

from .examples import HEADER

# Frozen physical roles of this controlled template. No inferred header aliases.
ROLES = {1: "trade_time", 2: "amount", 4: "balance", 5: "self_account",
         6: "currency", 7: "balance_before"}


def material(source, sample=(2, 3, 4)):
    columns = [import_columns.Column(c, heading, tuple(source.rows[r-2][c-1] for r in sample),
                                     ROLES.get(c)) for c, heading in enumerate(source.header, 1)]
    return import_columns.column_material(3, columns, ["direction"], header_row=1, sample_rows=sample)


def valid(source):
    if source.header != HEADER or not source.rows:
        return False
    for row in source.rows:
        if len(row) != 7 or not all(type(cell) is str for cell in row):
            return False
        stamp, amount, flag, after, owner, currency, before = row
        if (not re.fullmatch("[0-9]+", owner) or not owner.strip("0") or currency not in ("USD", "CNY")
                or flag not in ("借", "贷") or any(not re.fullmatch(r"[0-9]{1,16}\.[0-9]{2}", value)
                                               for value in (before, amount, after))):
            return False
        try:
            datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return False
    return True


def proof(rows):
    entries = []
    cells = []
    for n, row in enumerate(rows, 2):
        stamp, amount, _, after, owner, currency, _ = row
        clock = balance_chain.clock(datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S"))
        value = Decimal(amount)
        entries.append((n, (owner, currency), balance_chain.Entry(Decimal(after), (value, -value), clock)))
        cells.append((n, dict(enumerate(row, 1))))
    steps, segments, timed, doubted = evidence_import.settle(entries, {}, set())
    region = evidence_import.region("deposit.csv", 1, dict(enumerate(HEADER, 1)), cells,
                                    decided=ROLES, steps=steps, chain=None, segments=segments,
                                    timed_rows=timed, doubted=doubted)
    return import_proofs._direction(region, 3, len(rows) + 1)


def baseline(source):
    if valid(source) and isinstance(proof(source.rows), dict):
        return "direction"
