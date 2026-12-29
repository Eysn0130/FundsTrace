"""Two views of one synthetic origin. Vary only the issuer-owned reference evidence."""
from hashlib import sha256
import json
import sys

from . import chronology, conditional, registered_routes, synthetic, windows
from .lifecycle import check, snapshot
from .verify import require

SERIAL = "SYN-TX-000081"


def originals(scoped, extended):
    from test_proven_destinations import A, B, NAMES
    data, own, _ = registered_routes.export(windows.BASE)
    head, *body = data.decode().splitlines()
    require(not scoped or extended, "reference without a column")
    head += ",交易流水号" + (",参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号" if extended else "")
    empty = ",,,," if extended else ""
    keys = SERIAL + (",SYN-BANK,SYN-CLEAR,SYN-PAY,SYN-REF-000081" if scoped else empty)
    primary = [line+","+(keys if n == 1 else empty) for n, line in enumerate(body)]
    payer = ",".join(["2026-04-14 08:59:57", B, NAMES[B], A, NAMES[A], "出", "0.05", "CNY", "0.95", "转账", keys])
    return own, [("\n".join([head, *book])+"\n").encode() for book in (primary, [payer])]


def check_originals(data, sources, hashes, scoped):
    require(data["count"] == len(data["rows"]) == 5, "wrong physical count")
    from test_proven_destinations import A, B, C, D, E
    receiver, sender = sources
    require(set(receiver["rows"]) == {2, 3, 4, 5} and set(sender["rows"]) == {2}, "wrong physical positions")
    anchor = receiver["rows"][3]["flow_id"]
    opposite = sender["rows"][2]["flow_id"]
    for book, amounts, digest in zip(sources, (["1.00", "0.05", "0.02", "0.03"], ["0.05"]), hashes, strict=True):
        for n, amount in enumerate(amounts, 2):
            slot = book["rows"][n]
            record = data["rows"][slot["flow_id"]]
            require(slot["disposition"] == "imported" and record["amount"] == amount and record["currency"] == "CNY"
                    and record["sources"] == [{"source_id": book["source_id"], "source_row": n-1, "sha256": digest,
                                                "source_available": True}], "missing payment or provenance")
    positions = [receiver["rows"][n]["flow_id"] for n in range(2, 6)] + [opposite]
    require(len(set(positions)) == 5 and set(positions) == set(data["rows"]), "combined row collision")
    endpoints = [(A, A, E, "0.00"), (A, B, A, "0.05"), (A, A, C, "0.03"), (A, A, D, "0.00"),
                 (B, B, A, "0.95")]
    stamps = ["2026-04-13 09:00:00", *(line.clock for line in windows.BASE.rows), "2026-04-14 08:59:57"]
    for ident, expected, stamp in zip(positions, endpoints, stamps, strict=True):
        row = data["rows"][ident]
        chronology.match(row, stamp)
        require(tuple(row[k] for k in ("raw_self_account", "raw_payer_account", "raw_payee_account", "balance"))
                == expected, "swapped book, party or balance")
        if ident not in (anchor, opposite):
            require(row["mirror_role"] is None and row["mirror_peer_id"] is None, "extra mirror")
    for ident, peer, role in [(opposite, anchor, "kept"), (anchor, opposite, "folded")]:
        row = data["rows"][ident]
        require(row["trade_no"] == SERIAL and row["mirror_peer_id"] == (peer if scoped else None)
                and row["mirror_role"] == (role if scoped else None), "unwarranted mirror decision")
    require(data["amounts"] == [{"currency": "CNY", "amount": "1.10" if scoped else "1.15"}],
            "wrong conditional total")
    return anchor, opposite


def identities(case):
    # Capture the same account-class predicate used by principal_ledger.read,
    # without copying any alias, account or person into the shared receipt.
    from app import db, principal_ledger
    return db.q_raw("""
        select cast(f.id as varchar) id, s.flow_id is not null as typed, s.state, e.kind,
               json_extract_string(e.details_json,'$.status') as entity_status,
               s.flow_id is not null and """ + principal_ledger.UNSETTLED + """ as unsettled
        from flows f
        left join resolved_endpoints s on s.case_id=f.case_id and s.flow_id=f.id and s.role='self'
        left join resolution_entities e on e.case_id=s.case_id and e.entity_id=s.entity_id
        where f.case_id=? and f.currency='CNY'
              and f.trade_time between '2026-04-14 00:00:00' and '2026-04-14 23:59:59'
        order by f.id""", [case])


def exercise(client, name, scoped, extended):
    from app import db
    from test_cross_source_support import register, cold_reopen, withdraw
    from test_proven_destinations import trace, graph
    case = check(client.post("/api/cases", json={"name": "synthetic-cross-"+name}))["id"]
    own, files = originals(scoped, extended)
    sources = [register(client, case, (name, blob), timeout=180)
               for name, blob in zip(("primary.csv", "opposite.csv"), files, strict=True)]
    hashes = [sha256(blob).hexdigest() for blob in files]
    primary, other = sources
    check(client.post("/api/main-accounts", json={"case_id": case, "account": own}))
    initial = snapshot(client, case, clocks=True)
    anchor, rival = check_originals(initial, sources, hashes, scoped)
    req = conditional.request(case, own, "CNY", primary["rows"])
    first = trace(client, case, anchor, x=1)
    targets = req["target_flow_ids"]
    require(first["picked_ids"] == (targets if scoped else []), "trace ignores unresolved competition")

    def observed():
        step = registered_routes.receipt(client, case, anchor)
        value = conditional.read(client, req)
        tokens = [[r[k] for k in ("id", "min", "max")] for r in value["targets"]]
        require(value["condition_basis"] == "source_evidence" and
                value["model_scope"]["real_world_attribution"] == "unknown", "unsupported attribution")
        if value["status"] == "ok":
            require(tokens == [[targets[0], "0.02", "0.02"], [targets[1], "0.03", "0.03"]],
                    "wrong book shares")
        else:
            require(value["status"] == "unknown" and value["reasons"] and not tokens,
                    "nonempty or unexplained principal")
        return step, {"status": value["status"], "reasons": value["reasons"], "targets": tokens}, value["revision"]

    before = observed()
    own_ends = identities(case)
    print(name, before[:2], own_ends, file=sys.stderr, flush=True)
    require(len(own_ends) == 4 and all(entry["typed"] is extended for entry in own_ends),
            "typed account metadata presence")
    require(before[0]["status"] == ("proven" if scoped else "pending")
            and sorted(before[0]["tracked"]) == sorted([anchor, *first["picked_ids"]]),
            "wrong initial graph decision")
    if scoped:
        require(before[0]["proof"]["grade"] == "balance_proven"
                and before[0]["proof"]["lower"] == before[0]["proof"]["upper"] == "0.05",
                "wrong combined attribution")
    if extended:
        require(before[1] == {"status": "unknown", "reasons": ["account_ledger_identity_unknown"], "targets": []}
                and any(entry["unsettled"] for entry in own_ends), "missing identity veto")
    else:
        require(before[1]["status"] == "ok" and not any(entry["unsettled"] for entry in own_ends),
                "lost local serial control")
    cold_reopen(db)
    require(observed() == before and snapshot(client, case, clocks=True) == initial
            and own_ends == identities(case), "cold combined state")
    require(withdraw(client, case, other) == 200, "payer withdrawal")
    cold_reopen(db)
    remaining = snapshot(client, case, clocks=True)
    survivors = {k: dict(v, mirror_role=None, mirror_peer_id=None) for k, v in initial["rows"].items() if k != rival}
    require(remaining == {"count": 4, "rows": survivors, "amounts": [{"currency": "CNY", "amount": "1.10"}]},
            "loss or duplication after dropping payer")
    after, nominal, revision = observed()
    residual_ends = identities(case)
    print(name, "survivors", after["status"], nominal, residual_ends, file=sys.stderr, flush=True)
    require(residual_ends == [e for e in own_ends if e["id"] != rival], "changed residual identity")
    stale = client.post(conditional.ENDPOINT, json={**req, "expected_revision": before[2]})
    require(before[2] != revision and stale.status_code == 409 and before[1] == nominal,
            "old analysis grant or changed account principal")
    require(after["status"] == "proven" and sorted(after["tracked"]) == sorted([anchor, *targets])
            and after["proof"]["lower"] == after["proof"]["upper"] == "0.05", "unresolved after withdrawal")
    require(withdraw(client, case, primary) == 200, "primary withdrawal")
    cold_reopen(db)
    require(snapshot(client, case) == {"count": 0, "rows": {}, "amounts": []} and not graph(client, case)["tracked_ids"]
            and conditional.retired(client, {**req, "expected_revision": revision}), "combined rollback")
    return {"inputs": hashes, "observations": 5, "folds": int(scoped), "booked": initial["amounts"],
            "anchor": anchor, "opposite": rival, "targets": targets, "picked": first["picked_ids"],
            "before": before[0]["status"],
            "identity": own_ends, "retained_identity": residual_ends,
            "prior_shares": before[1], "source_shares": nominal, "reopened": True,
            "remaining": remaining["amounts"], "after": after["status"],
            "retained": sorted(survivors), "old_revision_denied": True, "withdrawn": True}


if __name__ == "__main__":
    outcomes = {}
    with synthetic.fresh_client() as app:
        for name, scoped, extended in (("empty", False, True), ("issuer", True, True), ("local", False, False)):
            outcomes[name] = exercise(app, name, scoped, extended)
            print(name, outcomes[name]["booked"], outcomes[name]["before"], outcomes[name]["after"],
                  file=sys.stderr, flush=True)
    print(json.dumps(outcomes, indent=2))
