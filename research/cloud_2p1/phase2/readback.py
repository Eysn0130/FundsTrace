"""Normalize only what a user can read back. The withheld class gets no monetary conclusion."""
from decimal import Decimal

from app import db
from app.services import tracing
from .. import conditional
from ..lifecycle import snapshot
from .engine import require


def _visible(client, case, sources):
    view = snapshot(client, case, clocks=True)
    places = {}
    for key, row in view["rows"].items():
        source, = row["sources"]
        member, = [i for i, s in enumerate(sources) if s["upload"] == source["source_id"]]
        require(source["sha256"] == sources[member]["digest"] and source["source_available"], "source missing")
        places[key] = [member, source["source_row"]+1]
    require(len(set(map(tuple, places.values()))) == view["count"] == len(places), "duplicate or omitted observation")
    totals = {v["currency"]:v["amount"] for v in view["amounts"]}
    require(len(totals) == len(view["amounts"]), "duplicate money bucket")
    return view["rows"], places, totals


def _direction(client, prior):
    from . import columns
    source = prior["source"]
    rows, places, totals = _visible(client, prior["case"], [source])
    record = columns.read(prior["case"], source["upload"])
    values = []
    for flow, (_, n) in places.items():
        row = rows[flow]
        owner = row["raw_self_account"]
        payer, payee = row["raw_payer_account"], row["raw_payee_account"]
        require(owner and (owner == payer) != (owner == payee), "unresolved direction")
        values.append([n, owner, row["currency"], "借" if owner == payer else "贷", row["amount"], row["balance"]])
    return dict(column=record["proof"]["columns"]["direction"], rows=sorted(values), totals=totals)


def _issuer(client, prior):
    rows, places, totals = _visible(client, prior["case"], prior["sources"])
    payers, receivers, others = [], [], []
    for ident, row in rows.items():
        if not row["mirror_role"]:
            others.append(places[ident])
        elif row["raw_payer_account"] == row["raw_self_account"]:
            payers.append(ident)
        elif row["raw_payee_account"] == row["raw_self_account"]:
            receivers.append(ident)
        else:
            raise ValueError("foreign pairing")
    payer, = payers
    receiver, = receivers
    require(rows[payer]["mirror_peer_id"] == receiver and rows[receiver]["mirror_peer_id"] == payer
            and rows[payer]["amount"] == rows[receiver]["amount"]
            and rows[payer]["currency"] == rows[receiver]["currency"], "wrong fold")
    return dict(payer=places[payer], receiver=places[receiver], rivals=sorted(others),
                amount=rows[payer]["amount"], totals=totals)


def _window(client, prior, sample):
    case = prior["case"]
    rows, places, _ = _visible(client, case, [prior["source"]])
    query = prior["bound"]
    principal = conditional.read(client, query)
    require(principal["revision"] == query["expected_revision"] and principal["status"] == "ok", "stale principal")
    graph = client.get("/api/graph", params={"case_id": case})
    require(graph.status_code == 200, "missing graph")
    drawn = set(map(str, graph.json()["tracked_ids"]))
    anchor = query["source_flow_id"]
    require(places[anchor] == [0,3] and anchor in drawn, "wrong anchor")
    targets = []
    for target in principal["targets"]:
        key = target["id"]
        member, point = places[key]
        require(member == 0 and 4 <= point < 3+len(sample.ids) and rows[key]["amount"] == target["amount"],
                "foreign target")
        targets.append(dict(row=point, id=sample.ids[point-3], peer=rows[key]["raw_payee_account"],
                            bounds=[target["min"], target["max"]], amount=target["amount"]))
    require([t["row"] for t in targets] == list(range(4, 3+len(sample.ids))), "incomplete window")
    if drawn == {anchor}:
        receipt = tracing.route_receipt(case, 0, int(anchor), reread=True)
        require(receipt and receipt["actor"] == "rule" and receipt["result"] == "range", "unsettled range")
        joint = [receipt["proof"]["lower"], receipt["proof"]["upper"]]
        kind = "range"
    else:
        require(drawn == {anchor, *query["target_flow_ids"]}, "partial destination")
        if all(t["bounds"] == [t["amount"]]*2 for t in targets):
            amount = sum(Decimal(t["amount"]) for t in targets)
            joint = [format(amount, ".2f")]*2
        else:
            # The full deposit can be traced to one larger debit that cleared
            # the account. Joint principal is the deposit, not gross turnover.
            receipt = tracing.route_receipt(case, 0, int(anchor), reread=True)
            credit = rows[anchor]["amount"]
            require(len(targets) == len(query["target_flow_ids"]) == 1 and receipt
                    and receipt["actor"] == "rule" and receipt["result"] == "destination"
                    and receipt["row_ids"] == query["target_flow_ids"]
                    and receipt["proof"]["basis"] == "balance_cleared", "uncertified destination")
            debit = rows[query["target_flow_ids"][0]]
            joint = [receipt["proof"]["lower"], receipt["proof"]["upper"]]
            require(debit["balance"] == "0.00" and debit["amount"] == rows[anchor]["balance"]
                    and Decimal(debit["amount"]) > Decimal(credit) > 0
                    and joint == targets[0]["bounds"] == [credit,credit], "overstated destination")
        kind = "destination"
    return dict(joint=joint, currency=principal["currency"], kind=kind, targets=targets)


def normalize(client, prior, sample):
    case = prior["case"]
    require(all(not db.q_raw(f"select 1 from {t} where case_id=?", [case])
                for t in ("mirror_decisions", "trace_judgments")), "manual or model judgment")
    if prior["status"] == "withheld":
        table = {"issuer": "mirror_pairs", "window": "trace_requests", "direction": "flows"}[sample.kind]
        require(not db.q_raw(f"select 1 from {table} where case_id=?", [case]), "unexpected adoption")
        return {"status": "withheld"}
    require(prior["status"] == "supported", "unrecognized status")
    if sample.kind == "direction":
        values = _direction(client, prior)
    elif sample.kind == "issuer":
        values = _issuer(client, prior)
    else:
        values = _window(client, prior, sample)
    return dict(status="supported", **values)
