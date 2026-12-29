"""Production preview planning and trace receipts, entirely synthetic."""
import json
import os
from pathlib import Path
import sys
import tempfile

from .lifecycle import ROOT, check


def previews(client, case):
    from app.services.decisions import import_queue, import_proofs
    from test_decisions_import_proofs import _proof_binding
    from . import examples, mapping, wire
    observed = {}
    for key in ("i01", "i02", "i03"):
        statement = examples.statements()[key]
        blob = ("\n".join(",".join(row) for row in (statement.header, *statement.rows)) + "\n").encode()
        view = check(client.post(f"/api/v1/cases/{case}/imports/preview",
                                 files={"file": ("deposit.csv", blob)}))
        jobs, skipped = import_queue.plan(case, view["import_id"], view)
        result = {"questions": [], "held": [x[-1] for x in skipped],
                  "dispositions": view["table_summary"]["reason_counts"], "automatic": view["automatic"]}
        observed[key] = result
        for _, position, columns, scope, headings in jobs:
            if position[-1] != "C3":
                continue
            packet = import_queue._question(3, columns, scope["fields"], scope["header_row"], scope["sample_rows"],
                                           region_fields=scope["region_fields"] if
                                           scope["fields"] != scope["region_fields"] else None)
            if isinstance(packet, str):
                result["held"].append(packet)
            else:
                result["questions"].append(wire.probe(packet, (("NEW", .9131), ("NONE", .8321)), "direction"))
        if view.get("ready_evidence"):
            binding = _proof_binding(view)
            proof = import_proofs.prove(case, binding, "direction", 3)
            result["proof"] = proof._asdict()
            result["candidate"] = mapping.bound(case, binding)
            from app.services.cases import ServiceError
            refusals = []
            for change in (dict(case=case+10), dict(revision="other"), dict(source_sha256="0"*64)):
                try:
                    mapping.bound(change.pop("case", case), {**binding, **change})
                except (import_proofs.Stale, ServiceError):
                    refusals.append(True)
                else:
                    raise AssertionError("foreign scope accepted")
            result["denied"] = len(refusals)
        print(key, len(result["questions"]), result.get("proof"), file=sys.stderr, flush=True)
    return observed


def trace_batch(client, name, opening):
    from test_trace_proof_grades import ledger
    from test_proven_destinations import A, B, C, D, trace, rows_by
    from test_cross_source_support import register
    blob = ledger(opening, ("2026-05-01 09:00:00", B, "进", "100.03"),
                  ("2026-05-01 10:00:00", C, "出", "20.01"),
                  ("2026-05-01 11:00:00", D, "出", "30.02"))
    case = check(client.post("/api/cases", json={"name": name}))["id"]
    source = register(client, case, ("ledger.csv", blob), timeout=180)
    check(client.post("/api/main-accounts", json={"case_id": case, "account": A}))
    ids = rows_by(client, case)
    anchor = ids[B, A, "100.03"]
    targets = [ids[A, C, "20.01"], ids[A, D, "30.02"]]
    detail = trace(client, case, anchor, x=1 if opening == -100 else 5)
    return case, source, dict(original=blob.decode(), anchor=anchor, targets=targets,
                              selected=detail["picked_ids"], candidate_ids=detail["candidate_ids"])


def route_proof(client, case, anchor):
    from test_trace_review import review
    step, = review(client, case, anchor)["review"]["trace_steps"]
    proof = step["proof"]
    return dict(actor=step["route_actor"], kind=step["route_result"], lower=proof["lower"],
                upper=proof["upper"], positions=[r["source_row"] for r in proof["allocations"]])


def tracked(client, name, opening):
    from app import db
    from test_proven_destinations import graph
    from test_cross_source_support import cold_reopen, withdraw
    case, source, detail = trace_batch(client, name, opening)
    before = route_proof(client, case, detail["anchor"])
    cold_reopen(db)
    if route_proof(client, case, detail["anchor"]) != before:
        raise AssertionError("reopened route changed")
    if withdraw(client, case, source) != 200 or graph(client, case)["tracked_ids"]:
        raise AssertionError("withdrawal failed")
    if db.q_raw("select 1 from trace_requests where case_id=?", [case]):
        raise AssertionError("route survived withdrawal")
    return dict(**detail, proof=before, reopened=True, withdrawn=True)


def run():
    scratch = ROOT / ".local"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        os.environ.update(FUND_DATA_DIR=str(Path(directory)/"data"), MPLCONFIGDIR=str(Path(directory)/"mpl"),
                          FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
        os.environ.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
        sys.path.insert(0, str(ROOT.parents[1] / "tests"))
        from fastapi.testclient import TestClient
        from app.main import app
        from app.services import upgrade_reread
        with TestClient(app) as client:
            upgrade_reread.wait_idle(30)
            case = check(client.post("/api/cases", json={"name": "Synthetic preview"}))["id"]
            result = {"plans": previews(client, case)}
            if sys.argv[1:] == ["plans"]:
                return result
            for name, opening in (("exact", -100), ("mixed", 900)):
                result[name] = tracked(client, name, opening)
                print(name, result[name]["proof"], file=sys.stderr, flush=True)
            return result


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
