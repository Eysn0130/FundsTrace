"""Real financial checks on the exclusive two-flag synthetic application."""
from dataclasses import asdict, replace
from decimal import Decimal
import json

from ... import chronology
from ...lifecycle import snapshot
from .. import intake
from ..engine import require
from ..fresh import binary, digest
from . import flag_admission as boundary, flag_guard as gate


def block(operation, reason):
    try:
        operation()
    except ValueError as error:
        require(str(error) == reason, "unexpected refusal")
        return
    raise ValueError("admitted stale or altered request")


def empty(client, case, *, absent=False):
    from app import db
    from .currency_intake import empty as ledger_empty
    ledger_empty(case)
    if absent:
        for table in ("import_sessions", "import_source_operations", "evidence_sources"):
            require(not db.q_raw(f"select 1 from {table} where case_id=? limit 1", [case]), "unexpected upload")
    graph = intake.checked(client.get("/api/graph", params={"case_id": case}))
    require(not graph["tracked_ids"] and not graph["trace_pending"] and not snapshot(client, case)["count"],
            "nonempty case")


def ledger(client, source, raw, grant):
    rows = gate.read(raw)
    finding = gate.inspect(raw)
    require(grant.case == source.case and grant.upload == source.upload
            and grant.source == source.digest == digest(raw) and grant.proof == digest(finding.evidence)
            and grant.rule == boundary.frozen(source.case, source.upload, raw, "done", finding),
            "lost original binding")
    journal = source.records(client)
    observed = snapshot(client, source.case, clocks=True)
    require(len(rows) == len(journal) == len(observed["rows"]) == observed["count"], "incomplete ledger")
    seen = set()
    totals = {}
    actual = []
    for n, (row, record) in enumerate(zip(rows, journal, strict=True), 2):
        number = record["flow_id"]
        require(number and number not in seen and record["source_row"] == n
                and record["reason_code"] == "transaction_valid" and record["disposition"] == "imported",
                "lost, dropped or repeated observation")
        seen.add(number)
        item = observed["rows"][number]
        stamp, amount, _, after, owner, unit, before, _ = row
        chronology.match(item, stamp)
        incoming = Decimal(after) > Decimal(before)
        require(item["id"] == number and item["amount"] == amount and item["currency"] == unit
                and item["balance"] == after and item["raw_self_account"] == owner and not item["mirror_peer_id"]
                and (item["raw_payer_account"], item["raw_payee_account"]) ==
                    (("", owner) if incoming else (owner, ""))
                and row[finding.column-1] == ("贷" if incoming else "借")
                and abs(Decimal(after) - Decimal(before)) == Decimal(amount)
                and item["sources"] == [dict(source_id=source.upload, source_row=n-1,
                                             sha256=source.digest, source_available=True)], "different posting")
        totals[unit] = totals.get(unit, Decimal(0)) + Decimal(item["amount"])
        actual.append([n, item["currency"], item["amount"], item["balance"], incoming])
    amounts = {k: format(v, ".2f") for k,v in totals.items()}
    require(len(observed["amounts"]) == len(amounts) and amounts == json.loads(finding.evidence)["totals"]
            == {r["currency"]: r["amount"] for r in observed["amounts"]}, "incorrect total")
    return dict(column=finding.column, ids=sorted(seen), totals=amounts, physical=actual)


def repeat(client, source, request):
    result = intake.checked(client.post(source.url + "/commit", json=request))
    require(result["started"] is False, "duplicate commit")


class Abort(Exception):
    pass


def apply(client, raw):
    from app import db
    from app.services import imports
    from ..columns_audit import untouched
    run = boundary.Review(client)
    finding, view, grant = run.preview(raw)
    if grant is None:
        empty(client, run.case, absent=True)
        return dict(case=run.case, reason=finding.reason, adopted=False)
    trials = dict(case=grant.case+1, upload="0"*32, revision="0"*64, source="0"*64,
                  rule="0"*64, proof="0"*64, analysis="stale", preview="0"*64)
    for field, wrong in trials.items():
        block(lambda: run.post(raw, view, replace(grant, **{field: wrong})), "inactive")
    block(lambda: run.post(raw+b"\n", view, grant), "different request")
    block(lambda: run.post(raw, dict(view, automatic=False), grant), "different request")
    untouched(run.case)
    source = run.post(raw, view, grant)
    block(lambda: run.post(raw, view, grant), "inactive")
    request = intake.request(view)
    repeat(client, source, request)
    result = ledger(client, source, raw, grant)
    try:
        with db.transaction():
            removed = imports.withdraw_source(run.case, source.upload, source.batch)
            require(removed["batch_id"] == source.batch, "wrong operation removed")
            untouched(run.case)
            raise Abort
    except Abort:
        pass
    require(ledger(client, source, raw, grant) == result, "withdrawal rollback did not restore")
    return dict(case=run.case, reason=finding.reason, adopted=True, grant=asdict(grant), request=request,
                source=asdict(source), result=result)


def reopen(client, raw, first, stage):
    require(stage in ("cold", "retire", "empty"), "invalid stage")
    case = first["case"]
    if not first["adopted"]:
        empty(client, case, absent=True)
        return dict(stage=stage, empty=True)
    from app.services.decisions import import_queue as queue
    source = intake.Source(**first["source"])
    grant = boundary.Permit(**first["grant"])
    require(source.case == case and source.digest == digest(raw), "wrong source")
    if stage == "empty":
        require(not queue._live(case, source.upload, grant.revision, source.digest)
                and source.withdraw(client).status_code == 409, "live or repeated withdrawal")
        empty(client, case)
        return dict(stage=stage, empty=True)
    result = ledger(client, source, raw, grant)
    require(result == first["result"], "cold drift")
    if stage == "cold":
        repeat(client, source, first["request"])
        require(source.withdraw(client, batch=str(int(source.batch)+1)).status_code == 409,
                "stale withdrawal")
        require(ledger(client, source, raw, grant) == result, "changed by refused withdrawal")
        return dict(stage=stage, readback=digest(binary(result)))
    intake.checked(source.withdraw(client))
    empty(client, case)
    return dict(stage=stage, withdrawn=True)
