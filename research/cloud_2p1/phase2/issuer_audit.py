"""Observe ordinary flow, source, mirror and statistics reads before and after a cold process."""
from collections import defaultdict
from dataclasses import asdict, replace
from decimal import Decimal

from app import db, mirror_pairs
from .. import chronology
from ..lifecycle import snapshot
from . import intake, issuer, ordinary, scopes
from .engine import require
from .inventory import Incomplete


class Abort(Exception):
    pass


def refuse(case, grant):
    try:
        issuer.adopt(case, grant)
    except Incomplete as exc:
        require(str(exc) == "stale issuer grant", "unexpected issuer error")
    else:
        raise ValueError("stale issuer grant accepted")


def totals(view):
    sums = defaultdict(Decimal)
    for item in view["rows"].values():
        if item["mirror_role"] != "folded":
            sums[item["currency"]] += Decimal(item["amount"])
    expected = [{"amount": format(sums[key], ".2f"), "currency": key} for key in sorted(sums)]
    require(sorted(view["amounts"], key=lambda r: r["currency"]) == expected, "wrong mirror total")
    return expected


def examine(client, f, sources):
    case = sources[0].case
    view = snapshot(client, case, clocks=True)
    positions = {}
    reversals = []
    for m, (src, body) in enumerate(zip(sources, f.bodies, strict=True)):
        rows = body.decode().splitlines()[1:]
        for n, (line, item) in enumerate(zip(rows, src.records(client), strict=True), 2):
            values = line.split(",")
            stamp, owner, peer, direction, amount, balance, currency, serial = values[:8]
            require(item["source_row"] == n, "wrong row")
            ident = item["flow_id"]
            if item["reason_code"] == "reversal_pair":
                require(not ident and item["disposition"] == "non_transaction", "reversal adopted")
                reversals.append([m, n])
                continue
            require(ident and ident not in positions and item["disposition"] == "imported"
                    and item["reason_code"] == "transaction_valid", "duplicate or omitted payment")
            positions[ident] = [m, n]
            actual = view["rows"][ident]
            chronology.match(actual, stamp)
            ends = (owner, peer) if direction == "借" else (peer, owner)
            require(actual["amount"] == amount and actual["balance"] == (balance or None)
                    and (not currency or currency == actual["currency"])
                    and actual["raw_self_account"] == owner and actual["trade_no"] == serial
                    and (actual["raw_payer_account"], actual["raw_payee_account"]) == ends
                    and actual["sources"] == [dict(source_id=src.upload, source_row=n-1,
                                                   sha256=src.digest, source_available=True)], "changed posting")
    require(len(positions) == view["count"] and positions.keys() == view["rows"].keys(), "lost source")
    folds = []
    for ident, actual in view["rows"].items():
        peer = actual["mirror_peer_id"]
        if actual["mirror_role"] == "kept":
            require(peer in positions and view["rows"][peer]["mirror_role"] == "folded"
                    and view["rows"][peer]["mirror_peer_id"] == ident, "asymmetric mirror")
            folds.append([positions[ident], positions[peer]])
        elif actual["mirror_role"] == "folded":
            require(peer in positions and view["rows"][peer]["mirror_role"] == "kept"
                    and view["rows"][peer]["mirror_peer_id"] == ident, "duplicate fold")
        else:
            require(not peer and actual["mirror_role"] is None, "unaccounted relation")
    require(len(folds) <= 1, "conflicting adoptions")
    result = dict(rows=len(positions), totals=totals(view), folds=folds, reversed=reversals)
    if folds:
        result["other"] = sorted(pos for pos in positions.values() if pos not in folds[0])
    return view, result


def apply(client, f):
    case = intake.new_case(client)
    sources = tuple(intake.register(client, case, body, f"book{i}.csv") for i, body in enumerate(f.bodies))
    permit = issuer.offer(case, sources)
    if permit:
        require(not issuer.offer(case, sources[:1]), "incomplete source list accepted")
        refuse(case, replace(permit, revision=""))
        refuse(case, replace(permit, scope=replace(permit.scope, seal="")))
        try:
            with db.transaction():
                issuer.adopt(case, permit)
                require(len(db.q_raw("select 1 from mirror_pairs where case_id=?", [case])) == 2, "no write")
                raise Abort
        except Abort:
            pass
        require(scopes.get(case, issuer.POLICY) is None and not db.q_raw(
            "select 1 from mirror_pairs where case_id=?", [case]), "residual grant or fold")
        issuer.adopt(case, permit)
        refuse(case, permit)
        require(not issuer.offer(case, sources), "duplicate grant")
    view, summary = examine(client, f, sources)
    require(not db.q_raw("select 1 from mirror_decisions where case_id=?", [case]), "judgment used")
    require(not permit or summary["folds"], "missing rule fold")
    if not permit:
        require(bool(ordinary.pair(case,sources)) == bool(summary["folds"]), "native payment check")
    return dict(status="supported" if summary["folds"] else "withheld", case=case, observed=view, summary=summary,
                sources=[asdict(s) for s in sources], extended=bool(permit))


def survivors(prior):
    withdrawn = prior["sources"][0]["upload"]
    return {key: dict(row, mirror_role=None, mirror_peer_id=None)
            for key, row in prior["observed"]["rows"].items() if row["sources"][0]["source_id"] != withdrawn}


def after_first(client, prior):
    case = prior["case"]
    observed = snapshot(client, case, clocks=True)
    require(observed["rows"] == survivors(prior) and observed["count"] == len(observed["rows"]),
            "surviving original changed")
    require(not db.q_raw("select 1 from mirror_pairs where case_id=?", [case]), "ghost fold")
    return totals(observed)


def cold(client, f, prior):
    case = prior["case"]
    sources = tuple(intake.Source(**s) for s in prior["sources"])
    if prior["extended"]:
        issuer.read(case)
        with db.transaction():
            mirror_pairs.rebuild(case)
        issuer.read(case)
    require(examine(client, f, sources) == (prior["observed"], prior["summary"]), "cold payment drift")
    if not prior["extended"]:
        require(bool(ordinary.pair(case,sources)) == bool(prior["summary"]["folds"]), "cold native check")
    require(sources[0].withdraw(client, batch=str(int(sources[0].batch)+10000)).status_code == 409,
            "stale source accepted")
    intake.checked(sources[0].withdraw(client))
    if prior["extended"]:
        require(not issuer.offer(case, sources), "withdrawn grant survived")
    return dict(status=prior["status"], remaining=after_first(client, prior))


def revoked(client, f, prior):
    case = prior["case"]
    remaining = after_first(client, prior)
    sources = [intake.Source(**s) for s in prior["sources"]]
    require(sources[0].withdraw(client).status_code == 409, "repeat withdrawal")
    for source in sources[1:]:
        intake.checked(source.withdraw(client))
    require(snapshot(client, case) == {"count": 0, "rows": {}, "amounts": []}, "payment survived")
    return dict(status=prior["status"], sources=[s.digest for s in sources], remaining=remaining,
                extension=prior["extended"], checks=["cold", "stale_withdraw", "withdraw", "cold_remaining",
                "withdraw_all"] + (["rollback", "stale", "rebuild", "complete_census"] if prior["extended"] else []),
                **prior["summary"])
