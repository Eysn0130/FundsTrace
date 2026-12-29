"""Check full-precision movement data at actual API readback, independent of the Rust proof."""
from collections import defaultdict
from dataclasses import asdict, replace
from decimal import Decimal
from hashlib import sha256

from app import db
from .. import chronology
from ..lifecycle import snapshot
from . import columns, intake
from .engine import require


class Abort(Exception):
    pass


def refuse(operation):
    try:
        operation()
    except ValueError as error:
        require(str(error) in {"stale case or view", "stale proof"}, "unexpected refusal")
        return
    raise ValueError("stale proof adopted")


def examine(client, source, raw):
    case = source.case
    require(sha256(raw).hexdigest() == source.digest, "source changed")
    stored = columns.read(case, source.upload)
    observed = snapshot(client, case, clocks=True)
    lines = [row.split(",") for row in raw.decode().splitlines()[1:]]
    journal = source.records(client)
    require(len(journal) == observed["count"] == len(observed["rows"]) == len(lines), "missing payment")
    totals = defaultdict(Decimal)
    seen = set()
    for n, (row, record) in enumerate(zip(lines, journal, strict=True), 2):
        stamp, amount, flag, post, owner, currency, before = row
        ident = record["flow_id"]
        require(ident and ident not in seen and record["source_row"] == n
                and record["reason_code"] == "transaction_valid" and record["disposition"] == "imported",
                "untracked or repeated row")
        seen.add(ident)
        item = observed["rows"][ident]
        chronology.match(item, stamp)
        require(item["amount"] == amount and item["currency"] == currency and item["balance"] == post
                and item["raw_self_account"] == owner and not item["mirror_peer_id"]
                and (item["raw_payer_account"], item["raw_payee_account"]) ==
                ((owner, "") if flag == "借" else ("", owner))
                and Decimal(before) + (1 if flag == "贷" else -1) * Decimal(amount) == Decimal(post)
                and item["sources"] == [dict(source_id=source.upload, source_row=n-1,
                                             sha256=source.digest, source_available=True)], "wrong movement")
        totals[currency] += Decimal(amount)
    expected = {key: format(value, ".2f") for key, value in totals.items()}
    require(len(observed["amounts"]) == len(expected)
            and {r["currency"]: r["amount"] for r in observed["amounts"]} ==
            expected == stored["proof"]["evidence"]["totals"], "wrong currency total")
    return dict(rows=len(seen), ids=sorted(seen), totals=expected, version=stored["proof"]["version"])


def untouched(case):
    for table in ("flows", "flow_sources", "batches", "mirror_pairs"):
        require(not db.q_raw(f"select 1 from {table} where case_id=?", [case]), "unexpected case movement")


def apply(client, f):
    (raw,) = f.bodies
    case = intake.new_case(client)
    view = intake.preview(client, case, raw, "deposit.csv")
    grant = columns.offer(case, view)
    if not grant:
        untouched(case)
        return dict(status="withheld", case=case, upload=view["import_id"])
    refuse(lambda: columns.adopt(case + 1, view, grant))
    refuse(lambda: columns.adopt(case, view, replace(grant, source="0" * 64)))
    refuse(lambda: columns.adopt(case, view, replace(grant, last=grant.last-1)))
    try:
        with db.transaction():
            columns.adopt(case, view, grant)
            columns.read(case, grant.upload)
            raise Abort
    except Abort:
        pass
    require(columns.offer(case, view) == grant, "rollback damaged original")
    require(not db.q_raw("select 1 from import_column_decisions where import_id=? and position like '%:direction'",
                         [grant.upload]), "residual staged receipt")
    after = columns.adopt(case, view, grant)
    require(after["automatic"] is True and after["mapping"]["direction"] == raw.decode().splitlines()[0].split(",")[2],
            "nonautomatic column")
    refuse(lambda: columns.adopt(case, view, grant))
    source = intake.commit(client, case, after, raw)
    reply = intake.checked(client.post(source.url + "/commit", json=intake.request(after)))
    require(reply["started"] is False, "repeated commit")
    proof = examine(client, source, raw)
    return dict(status="supported", source=asdict(source), proof=proof, body=intake.request(after), case=case)


def cold(client, f, prior):
    if prior["status"] == "withheld":
        untouched(prior["case"])
        return dict(status="withheld")
    source = intake.Source(**prior["source"])
    require(examine(client, source, f.bodies[0]) == prior["proof"], "cold column drift")
    reply = intake.checked(client.post(source.url + "/commit", json=prior["body"]))
    require(reply["started"] is False, "cold duplicate import")
    require(source.withdraw(client, batch=str(int(source.batch)+1)).status_code == 409, "stale withdrawal")
    require(examine(client, source, f.bodies[0]) == prior["proof"], "changed on refused withdrawal")
    intake.checked(source.withdraw(client))
    untouched(source.case)
    return dict(status="supported")


def revoked(client, f, prior):
    untouched(prior["case"])
    if prior["status"] == "withheld":
        return dict(status="withheld", sha256=sha256(f.bodies[0]).hexdigest())
    source = intake.Source(**prior["source"])
    require(source.withdraw(client).status_code == 409, "duplicate withdrawal")
    require(not db.q_raw("select 1 from import_source_operations where case_id=? and active", [source.case]),
            "original still active")
    require(snapshot(client, source.case)["count"] == 0, "cold ghost payment")
    return dict(status="supported", sha256=source.digest, actor="rule", **{
        k: v for k, v in prior["proof"].items() if k != "ids"},
        checks=["rollback", "case", "source", "region", "stale", "commit", "repeat", "cold",
                "cold_repeat", "stale_withdraw", "withdraw", "cold_empty"])
