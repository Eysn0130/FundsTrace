"""Narrow proof experiment, for complete synthetic deposit tables only."""
from datetime import datetime
from decimal import Decimal
import re

from app import balance_chain
from app.services.decisions import evidence_import, import_columns, import_proofs, import_queue

from .examples import HEADER

# Frozen physical roles of this controlled template. No inferred header aliases.
ROLES = {1: "trade_time", 2: "amount", 4: "balance", 5: "self_account",
         6: "currency", 7: "balance_before"}


def material(source, sample=(2, 3, 4)):
    columns = [import_columns.Column(c, heading, tuple(source.rows[r-2][c-1] for r in sample),
                                     ROLES.get(c)) for c, heading in enumerate(source.header, 1)]
    return import_queue._question(3, columns, ("direction",), 1, sample)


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


def verify(source):
    """Return actual physical row witnesses, never a partial mapping.

    Project only after accounting for every physical row. Proof indices are
    local to one stream. Receipts always point back to the original.
    """
    if not valid(source):
        return {"choice": None, "reason": "outside_template", "rows": []}
    books = {}
    for n, row in enumerate(source.rows, 2):
        books.setdefault(row[4:6], []).append(n)
    witnesses = []
    failures = []
    for (owner, currency), positions in books.items():
        result = proof([source.rows[n-2] for n in positions])
        if not isinstance(result, dict) or result["rows"] != len(positions):
            failures.append({"rows": positions, "reason": result or "incomplete_chain"})
        else:
            witnesses.append({"account": owner, "currency": currency, "rows": positions, **{
                k: result[k] for k in ("credits", "debits", "linked_rows")}})
    if failures:
        return {"choice": None, "reason": "unproven", "failures": failures, "rows": []}
    return {"choice": "direction", "column": 3, "books": witnesses,
            "rows": sorted(n for group in witnesses for n in group["rows"])}


def full_packet(source):
    """One-factor control: change sample coverage only. No grant to clip evidence."""
    packet = material(source, tuple(range(2, len(source.rows)+2)))
    if isinstance(packet, str):
        return packet
    if packet.counts["columns_omitted"]:
        return import_columns.OVER_BUDGET
    return packet


def bound(case, binding):
    """Research proof on the region the production reader actually reopens.

    The driver supplies an independently known complete single-table template.
    Neither the upload nor any existing mapping is mutated here.
    """
    from .examples import Statement
    from app.services import imports, import_ready_evidence, import_column_decision
    import json

    def reread():
        session = imports._session(case, binding["import_id"])
        manifest = import_ready_evidence.require_revision(session, binding["revision"])
        request = json.loads(session["request_json"])
        if (session["sha256"] != binding["source_sha256"] or session["mode"] != "B"
                or session["suffix"] != ".csv" or request.get("_table_overrides")
                or request.get(import_column_decision.KEY)
                or (request.get(imports.READINGS_KEY) or {}) != binding["readings"]
                or len(manifest["layout_members"]) != 1):
            raise import_proofs.Stale()
        scope = manifest["layout_members"][0]["scope"]
        if (scope["header_rows"] != [1] or scope["source_rows"] != binding["region_last_row"]
                or scope["member_path"] != binding["member_path"] or binding["header_row"] != 1):
            raise import_proofs.Stale()
        imports._source(session)
        return evidence_import._read({**binding, "case_id": case, "preview_revision": binding["revision"]})

    region = reread()
    if (region.outside or set(region.headings) != set(range(1, 8))
            or region.rows != tuple(range(2, binding["region_last_row"] + 1))
            or dict(region.decided) != ROLES):
        return {"choice": None, "reason": "outside_template", "rows": []}
    headings = tuple(region.headings[i] for i in range(1, 8))
    rows = tuple(zip(*(region.cells[i] for i in range(1, 8)), strict=True))
    proof = verify(Statement(headings, rows))
    if reread() != region:
        raise import_proofs.Stale()
    return proof
