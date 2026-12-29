"""Pin the source mismatch, even where an amount-only calculation is internally feasible.

A witnessed balance in the calculation is a derived value. If it differs from
the synthetic original, the strict verifier must refuse it. This negative
control never changes, fills, or discards any source value.
"""
from hashlib import sha256
import json

from . import conditional, posting_orders, synthetic, windows
from .lifecycle import check, snapshot
from .verify import require


def assess(raw, req, source, links):
    """Apply the exact same inspection first to every window, without a score key."""
    try:
        return conditional.inspect(raw, req, source, links)
    except ValueError as error:
        if str(error) != "blocked: balance contradiction":
            raise
    return rejected_control(raw, source, links)


def rejected_control(raw, source, links):
    require(source == windows.sample()["t06"] and posting_orders.feasible(source) == [],
            "wrong negative control")
    (assessment,) = [r for r in raw["assessment"] if r["condition"] == "balance_kind"]
    broken = [links[i] for i in assessment["chain_breaks"]]
    require(assessment["status"] == raw["conditions"]["balance_kind"] == "unknown"
            and broken == ["000082", "000083"] and raw["model_scope"]["real_world_attribution"] == "unknown"
            and raw["status"] == "ok" and raw["conditions"]["opening_balance"] == "0.00",
            "conditional calculation without recorded breaks")
    # Check every *computed* path separately. On this exact control the
    # original R4 balance is 0.02, while arithmetic requires 0.05-0.02=0.03.
    paths = [raw["fifo_witness"]]
    for row, amount in zip(raw["targets"], ("0.02", "0.03"), strict=True):
        require(row["min"] == row["max"] == row["amount"] == row["fifo"] == amount,
                "changed amount-only estimate")
        paths.extend([row["min_witness"], row["max_witness"]])
    expected = [("000081", "in", "0.05", "0.05"), ("000082", "out", "0.02", "0.03"),
                ("000083", "out", "0.03", "0.00")]
    for path in paths:
        require(path["opening_balance"] == "0.00" and path["closing_balance"] == path["closing_source_balance"]
                == "0.00" and [(links[line["id"]], line["direction"], line["amount"], line["balance"])
                for line in path["entries"]] == expected and all(
                    line["source_amount"] == line["amount"] and line["source_balance"] == line["balance"]
                    and line["other_amount"] == "0.00" for line in path["entries"]), "unexpected conflict witness")
    return {"condition_basis": raw["condition_basis"], "currency": raw["currency"], "ledger_count": raw["ledger_count"],
            "status": "withheld", "reasons": ["balance_contradiction"], "targets": [],
            "observation": {"app_status": raw["status"], "balance_kind": assessment["status"],
                            "broken": broken, "cell": "R4C9", "original": "0.02", "calculated": "0.03",
                            "witnesses_rejected": len(paths)}}


def explicit_header(client):
    from app import db
    from test_cross_source_support import register, withdraw, cold_reopen
    from . import registered_routes
    source = windows.sample()["t06"]
    blob, owner, _ = registered_routes.export(source)
    revised = blob.replace(",余额,".encode(), ",本笔交易后账面余额,".encode(), 1)
    require(revised != blob and revised.splitlines()[1:] == blob.splitlines()[1:], "not one changed header")
    case = check(client.post("/api/cases", json={"name": "synthetic-explicit-balance"}))["id"]
    receipt = register(client, case, ("matching.csv", revised), timeout=180)
    check(client.post("/api/main-accounts", json={"case_id": case, "account": owner}))
    physical = receipt["rows"]
    links = {physical[n]["flow_id"]: line.id for n, line in enumerate(source.rows, 3)}
    req = conditional.request(case, owner, source.currency, physical)
    raw = conditional.read(client, req)
    bound = {**req, "expected_revision": raw["revision"]}
    result = assess(raw, req, source, links)
    require(result["status"] == "withheld" and not result["targets"], "required balance refusal missing")
    cold_reopen(db)
    require(conditional.read(client, bound) == raw and withdraw(client, case, receipt) == 200, "control readback")
    cold_reopen(db)
    require(conditional.retired(client, bound) and snapshot(client, case)["count"] == 0, "control withdrawal")
    return {"original": sha256(blob).hexdigest(), "variant": sha256(revised).hexdigest(),
            "changed": "R1C9", "principal": result, "reopened": True, "withdrawn": True}


if __name__ == "__main__":
    with synthetic.fresh_client() as application:
        print(json.dumps(explicit_header(application), indent=2))
