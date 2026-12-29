"""Check the full application principal calculation without declaring any conditions."""
import re

from .holdout import money
from .lifecycle import check
from .verify import require

ENDPOINT = "/api/analysis/principal"


def units(value):
    require(type(value) is str and re.fullmatch(r"(?:0|[1-9][0-9]*)\.[0-9]{2}", value), "wire amount")
    major, minor = value.split(".")
    return int(major)*100 + int(minor)


def request(case, own, currency, physical, *, day="2026-04-14"):
    return {"case_id": str(case), "account": own, "currency": currency,
            "start": day+"T00:00:00", "end": day+"T23:59:59",
            "source_flow_id": physical[3]["flow_id"],
            "target_flow_ids": [physical[n]["flow_id"] for n in sorted(physical) if n > 3]}


def witness(window, links, proof):
    """Independently replay every debit of one extremum, including unselected rivals."""
    opening = units(proof["opening_balance"])
    if window.opening is not None:
        require(opening == window.opening, "wrong opening")
    marked, other = 0, opening
    require(len(proof["entries"]) == len(window.rows), "omitted ledger rival")
    portions = {}
    for i, (entry, original) in enumerate(zip(proof["entries"], window.rows, strict=True)):
        require(links[entry["id"]] == original.id and entry["direction"] == ("out" if i else "in")
                and entry["amount"] == money(original.amount), "witness identity, direction or amount")
        a, b = units(entry["source_amount"]), units(entry["other_amount"])
        require(a+b == original.amount, "share accounting")
        if i == 0:
            require(b == 0, "wrong origin")
            marked += a
        else:
            marked -= a
            other -= b
            portions[entry["id"]] = a
        require(min(marked, other) >= 0 and units(entry["source_balance"]) == marked
                and units(entry["balance"]) == marked+other, "overdrawn witness")
        if original.post is not None:
            require(original.post == marked+other, "balance contradiction")
    require(units(proof["closing_balance"]) == marked+other and
            units(proof["closing_source_balance"]) == marked, "closing witness")
    return portions


def inspect(result, req, window, links):
    require("conditions" not in req and "user_declared" not in result and
            result["condition_basis"] == "source_evidence" and result["case_id"] == req["case_id"]
            and result["account"] == req["account"] and result["currency"] == req["currency"],
            "foreign or declared principal")
    summary = {k: result[k] for k in ("condition_basis", "status", "reasons", "ledger_count", "currency")}
    summary["targets"] = []
    if result["status"] != "ok":
        require(not result["targets"] and result["reasons"], "amount on unresolved principal")
        return summary

    require(result["model_scope"]["real_world_attribution"] == "unknown" and result["joint_warning"]
            and result["ledger_count"] == len(window.rows) and
            result["source_flow_id"] == req["source_flow_id"] and
            [item["id"] for item in result["targets"]] == req["target_flow_ids"],
            "principal scope or target")
    summary.update(real_world_attribution="unknown", opening=result["conditions"]["opening_balance"])
    fifo = witness(window, links, result["fifo_witness"])
    for target in result["targets"]:
        ident = target["id"]
        minimum = witness(window, links, target["min_witness"])
        maximum = witness(window, links, target["max_witness"])
        require(minimum[ident] == units(target["min"]) <= fifo[ident] == units(target["fifo"])
                <= maximum[ident] == units(target["max"]) <= units(target["amount"]), "wrong extremum")
        summary["targets"].append({"id": links[ident],
                                   **{k: target[k] for k in ("amount", "min", "max", "fifo")}})
    return summary


def read(client, req):
    return check(client.post(ENDPOINT, json=req))


def retired(client, bound):
    require(client.post(ENDPOINT, json=bound).status_code == 409, "stale revision reusable")
    current = read(client, {k: v for k, v in bound.items() if k != "expected_revision"})
    require(current["status"] == "unknown" and current["reasons"] == ["no_own_ledger_entries"]
            and not current["targets"] and current["revision"] != bound["expected_revision"],
            "principal survived withdrawal")
    return True
