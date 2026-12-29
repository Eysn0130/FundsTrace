"""Default, confirmed and traced synthetic batches in three distinct Python processes."""
from hashlib import sha256
import sys

from . import apply_mapping, chronology, examples, live, processes, synthetic
from .lifecycle import check, snapshot
from .verify import require

DEFAULT = ("i01", "i02", "i03")
TRACE = {"exact": -100, "mixed": 900}


def observe(client, entry):
    from test_proven_destinations import graph
    case = entry["case"]
    result = snapshot(client, case, clocks=True)
    if "anchor" in entry:
        result["route"] = live.route_proof(client, case, entry["anchor"])
        result["tracked"] = sorted(map(str, graph(client, case)["tracked_ids"]))
    return result


def write(folder, _saved):
    cases = {}
    with synthetic.client_at(folder) as client:
        from test_cross_source_support import register
        for key in (*DEFAULT, "confirmed"):
            case = check(client.post("/api/cases", json={"name": "cold-"+key}))["id"]
            source = examples.statements()[key if key in DEFAULT else "i02"]
            blob = synthetic.statement_bytes(source)
            if key in DEFAULT:
                item = register(client, case, ("deposit.csv", blob), timeout=180)
                dispositions = {str(n): [value["disposition"], value["reason_code"], value["flow_id"]]
                                for n, value in item["rows"].items()}
            else:
                item, _ = apply_mapping.confirmed_batch(client, case)
                dispositions = None
            row = dict(case=case, batch_id=item["batch_id"], source_id=item["source_id"],
                       digest=sha256(blob).hexdigest(), journal=dispositions)
            row["before"] = observe(client, row)
            cases[key] = row
            print(key, row["before"]["count"], row["before"]["amounts"], file=sys.stderr, flush=True)
        for key, opening in TRACE.items():
            case, source, detail = live.trace_batch(client, "cold-"+key, opening)
            row = dict(case=case, batch_id=source["batch_id"], source_id=source["source_id"],
                       digest=sha256(detail.pop("original").encode()).hexdigest(), **detail)
            row["before"] = observe(client, row)
            cases[key] = row
            print(key, row["before"]["route"], row["before"]["tracked"], file=sys.stderr, flush=True)
    return {"written": cases}


def empty(client, entry):
    from app import db
    from test_proven_destinations import graph
    case = entry["case"]
    observed = snapshot(client, case)
    require(observed == {"rows": {}, "count": 0, "amounts": []}, "residual financial rows")
    if "anchor" in entry:
        require(not graph(client, case)["tracked_ids"] and not db.q_raw(
            "select 1 from trace_requests where case_id=?", [case]), "residual route")


def withdraw(folder, saved):
    with synthetic.client_at(folder) as client:
        from test_cross_source_support import withdraw as remove
        cases = saved["written"]
        require(withdraw_other(client, cases["i01"]["case"], cases["i02"]["batch_id"]), "foreign withdrawal")
        reopened = {key: observe(client, row) for key, row in cases.items()}
        for key, row in cases.items():
            require(row["before"] == reopened[key], "changed after restart "+key)
            require(remove(client, row["case"], row) == 200, "withdrawal "+key)
            empty(client, row)
            print(key, "cold read and withdrawal", file=sys.stderr, flush=True)
    return {"reopened": reopened, "foreign_denied": True}


def withdraw_other(client, other, batch):
    response = client.delete(f"/api/batches/{batch}", params={"case_id": other})
    return response.status_code in (400, 403, 404, 409)


def reopen(folder, saved):
    with synthetic.client_at(folder) as client:
        for row in saved["written"].values():
            empty(client, row)
    return {"cleared": list(saved["written"])}


def judge(saved):
    cases = saved["written"]
    expected = {*DEFAULT, "confirmed", *TRACE}
    require(set(cases) == set(saved["reopened"]) == set(saved["cleared"]) == expected, "cold denominator")
    require(saved["foreign_denied"] and cases["confirmed"]["digest"] == cases["i02"]["digest"], "binding")
    results = {}
    for key, row in cases.items():
        first = row["before"]
        require(first == saved["reopened"][key], "readback")
        by_number = {}
        for ident, item in first["rows"].items():
            require(type(ident) is str and ident == item["id"] and len(item["sources"]) == 1,
                    "id or source count")
            origin, = item["sources"]
            require(origin["source_id"] == row["source_id"] and origin["sha256"] == row["digest"]
                    and origin["source_available"], "wrong source bytes")
            number = origin["source_row"] + 1
            require(number not in by_number, "duplicate payment")
            by_number[number] = item
        result = results[key] = dict(digest=row["digest"], rows={str(n): v["id"] for n, v in sorted(by_number.items())},
                                     reopened=True, withdrawn=True, clear_after_restart=True)
        if key in TRACE:
            low, kind = ("50.03", "destination") if key == "exact" else ("40.03", "range")
            route = first["route"]
            require(route == dict(actor="rule", kind=kind, lower=low, upper="50.03", positions=[4, 5]),
                    "wrong reopened interval")
            require(set(by_number) == {2, 3, 4, 5} and by_number[3]["id"] == row["anchor"]
                    and [by_number[i]["id"] for i in (4, 5)] == row["targets"], "wrong target")
            for n, stamp in enumerate(("2026-04-30 09:00:00", "2026-05-01 09:00:00",
                                       "2026-05-01 10:00:00", "2026-05-01 11:00:00"), 2):
                chronology.match(by_number[n], stamp)
            require([by_number[i]["amount"] for i in (2, 3, 4, 5)] == ["1.00", "100.03", "20.01", "30.02"]
                    and all(v["currency"] == "CNY" for v in by_number.values()), "wrong trace amount")
            require(row["selected"] == (row["targets"] if key == "exact" else []) and
                    first["tracked"] == sorted([row["anchor"], *row["selected"]]), "wrong graph")
            result.update(route=route, selected=row["selected"], tracked=first["tracked"])
            continue
        confirmed = key == "confirmed"
        gold = examples.statements()[key if key == "i01" else "i02"]
        missing = set() if confirmed else {2} if key == "i01" else {2, 3}
        numbers = set(range(2, len(gold.rows)+2))
        require(set(by_number) == numbers - missing and first["count"] == len(by_number), "payment coverage")
        if not confirmed:
            want = {str(n): (["unresolved", "missing_direction", None] if n in missing else
                             ["imported", "transaction_valid", by_number[n]["id"]]) for n in numbers}
            require(want == row["journal"], "missing row reasons")
        for n, actual in by_number.items():
            stamp, amount, marker, after, owner, currency, _ = gold.rows[n-2]
            chronology.match(actual, stamp)
            role = "raw_payer_account" if marker == "借" else "raw_payee_account"
            require((actual[role], actual["raw_self_account"], actual["balance"], actual["currency"],
                     actual["amount"]) == (owner, owner, after, currency, amount), "wrong booked movement")
        totals = [{"currency": "CNY", "amount": "1.06" if confirmed else "1.05"}]
        if key != "i01":
            totals.append({"currency": "USD", "amount": "12.46" if confirmed else "6.21"})
        require(first["amounts"] == totals, "wrong currency total")
        result.update(missing_direction=sorted(missing), amounts=first["amounts"],
                      path="manual_confirmation" if confirmed else "default_mapping")
    return {"processes": 3, "foreign_denied": True, "cases": results}


if __name__ == "__main__":
    processes.main("cold", {"write": write, "withdraw": withdraw, "reopen": reopen}, judge)
