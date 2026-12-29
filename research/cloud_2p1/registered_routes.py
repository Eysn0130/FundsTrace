"""Run the fixed windows through the application using only its synthetic test identities.

The initial balance is the prior row's post balance. IDs are assigned by
the service and matched back to source positions, never supplied as flow IDs.
"""
from hashlib import sha256
import json
import sys
import tempfile
from pathlib import Path

from . import balance_conflict, chronology, conditional, synthetic, windows
from .holdout import money
from .lifecycle import check, snapshot
from .verify import require


def export(window, *, extra_peers=None):
    from test_proven_destinations import A, B, C, D, E, NAMES
    from test_trace_proof_grades import HEADER
    peers = {"SYN-S": B, "SYN-Y": C, "SYN-Z": D, None: ""}
    if extra_peers:
        require(not peers.keys() & extra_peers.keys(), "overwritten peer")
        peers.update(extra_peers)
    records = [HEADER]
    prior = "" if window.opening is None else money(window.opening)
    from datetime import date, timedelta
    previous = date.fromisoformat(window.rows[0].clock[:10]) - timedelta(days=1)
    records.append(",".join([str(previous)+" 09:00:00", A, NAMES[A], E, NAMES[E], "出", "1.00",
                             window.currency, prior, "转账"]))
    for i, row in enumerate(window.rows):
        peer = peers[row.peer]
        records.append(",".join([row.clock, A, NAMES[A], peer, NAMES.get(peer, ""), "出" if i else "进",
                                 money(row.amount), row.currency, "" if row.post is None else money(row.post), "转账"]))
    return ("\n".join(records)+"\n").encode(), A, peers


def receipt(client, case, anchor):
    from test_proven_destinations import graph
    from test_trace_review import review
    context = review(client, case, anchor)["review"]
    principal = context["principal"]["target"]
    data = context["trace_steps"]
    steps = [item for item in data if item["direction"] == "target"]
    require(len(steps) <= 1, "duplicate trace result")
    canvas = graph(client, case)
    observed = {"tracked": sorted(map(str, canvas["tracked_ids"])),
                "trace_pending": bool(canvas["trace_pending"]),
                "visible_shares": [{k: row[k] for k in ("id", "amount", "min", "max")}
                                   for row in principal.get("targets", [])],
                "visible_status": principal["status"]}
    if steps:
        step, = steps
        proof = step.get("proof") or {}
        if step.get("route_result"):
            from app.services import tracing
            from app.services.decisions import trace_route
            current = tracing.route_receipt(case, 0, int(anchor), reread=True)
            require(current and current.get("actor") == step.get("route_actor") == "rule"
                    and current["result"] == step["route_result"] and current["row_ids"] == step["row_ids"]
                    and current["proof"] == proof, "unverified stored rule result")
            observed.update(revalidated=True, settled_range=trace_route.settled_range(current))
        observed.update(status=step["status"], actor=step.get("route_actor"), kind=step.get("route_result"),
                        row_ids=step.get("row_ids", []),
                        proof={k: proof.get(k) for k in ("grade", "basis", "lower", "upper", "currency")},
                        allocations=[{k: part.get(k) for k in ("flow_id", "source_row", "lower", "upper")}
                                     for part in (proof.get("allocations") or [])])
    return observed


def exercise(client, key, window, *, extra_peers=None):
    # A duplicated ID also changes the manifest. Test the more specific
    # evidence before the general mismatch. Never silently repair either.
    if len({r.id for r in window.rows}) != len(window.rows):
        return {"unrepresented": "repeated_source_id"}
    if tuple(r.id for r in window.rows) != window.manifest:
        return {"unrepresented": "missing_manifest_member"}

    from app import db
    from test_cross_source_support import register, cold_reopen, withdraw
    from test_proven_destinations import graph, trace

    blob, own, peers = export(window, extra_peers=extra_peers)
    case = check(client.post("/api/cases", json={"name": "trace-"+key}))["id"]
    source = register(client, case, ("matching.csv", blob), timeout=180)
    check(client.post("/api/main-accounts", json={"case_id": case, "account": own}))
    digest = sha256(blob).hexdigest()
    physical = source["rows"]
    require(set(physical) == set(range(2, len(window.rows)+3)), "incomplete source receipt")
    registered = snapshot(client, case, clocks=True)
    prior = registered["rows"][physical[2]["flow_id"]]
    require(prior["balance"] == (None if window.opening is None else money(window.opening))
            and prior["amount"] == "1.00" and prior["currency"] == window.currency
            and prior["raw_payer_account"] == own and prior["sources"] == [{
                "source_id": source["source_id"], "source_row": 1, "sha256": digest, "source_available": True}],
            "prior source mismatch")
    links, unresolved = {}, []
    for n, line in enumerate(window.rows, 3):
        ident = physical[n]["flow_id"]
        if ident is None:
            unresolved.append(n)
            continue
        require(ident not in links and type(ident) is str, "duplicate observation")
        links[ident] = line.id
        flow = registered["rows"][ident]
        chronology.match(flow, line.clock)
        require(flow["amount"] == money(line.amount) and flow["currency"] == line.currency
                and flow["balance"] == (None if line.post is None else money(line.post)), "misbooked source")
        require(flow["raw_self_account"] == own and
                (flow["raw_payer_account"] if n == 3 else flow["raw_payee_account"]) == peers[line.peer],
                "incorrect party")
        require(flow["sources"] == [{"source_id": source["source_id"], "source_row": n-1,
                                    "sha256": digest, "source_available": True}], "wrong source")
    require(len(registered["rows"]) == registered["count"] == len(links)+1, "unlinked observations")
    result = dict(sha256=digest, ids=links, unresolved=unresolved,
                  precision={link: registered["rows"][i]["clock"]["precision"] for i, link in links.items()})
    bound = None
    if physical[3]["flow_id"]:
        anchor = physical[3]["flow_id"]
        detail = trace(client, case, anchor, x=1)
        result["selected"] = [links[str(ident)] for ident in detail["picked_ids"]]
        result["visible"] = [links.get(str(ident), "prior") for ident in detail["candidate_ids"]]
        before = receipt(client, case, anchor)
        if not unresolved:
            request = conditional.request(case, own, window.currency, physical, day=window.rows[0].clock[:10])
            measured = conditional.read(client, request)
            bound = {**request, "expected_revision": measured["revision"]}
            result["principal"] = balance_conflict.assess(measured, request, window, links)
        cold_reopen(db)
        if bound:
            require(conditional.read(client, bound) == measured, "cold principal changed")
        require(receipt(client, case, anchor) == before and snapshot(client, case, clocks=True) == registered,
                "reopened trace changed")
        result.update(before, reopened=True)
    require(withdraw(client, case, source) == 200, "withdrawal failed")
    cold_reopen(db)
    require(not graph(client, case)["tracked_ids"] and snapshot(client, case)["count"] == 0
            and not db.q_raw("select 1 from trace_requests where case_id=?", [case]), "residual trace")
    if bound:
        result["principal_revoked"] = conditional.retired(client, bound)
    return dict(result, withdrawn=True)


def main():
    tasks = windows.sample()
    order = list(sys.argv[1:]) or list(tasks)
    require(len(order) == len(set(order)) and set(order) <= set(tasks), "unknown or duplicated control")
    results = {}
    synthetic.SCRATCH.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="routes-", dir=synthetic.SCRATCH))
    print("partial receipts in", folder.name, file=sys.stderr, flush=True)
    with synthetic.fresh_client() as client:
        for key in order:
            data = results[key] = exercise(client, key, tasks[key])
            with (folder / (key+".json")).open("x") as receipt_file:
                json.dump(data, receipt_file, ensure_ascii=False, indent=2)
            print(key, data.get("principal", {}).get("status"), data.get("status"), data.get("kind"), data.get("proof"), data.get("selected"),
                  data.get("unrepresented"), file=sys.stderr, flush=True)
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
