"""The original twelve direction controls at the actual CSV preview surface."""
from hashlib import sha256
import json
import sys

from . import examples, oracle, synthetic
from .lifecycle import check
from .verify import require


def previews(client, tasks):
    from app.services.decisions import import_queue, import_proofs
    from test_decisions_import_proofs import _proof_binding
    from . import mapping

    observations = {}
    for name, original in tasks.items():
        # Keep a new case for each question to avoid transferring prior suggestions.
        case = check(client.post("/api/cases", json={"name": "direction-"+name}))["id"]
        base = f"/api/v1/cases/{case}"
        blob = synthetic.statement_bytes(original)
        preview = check(client.post(base+"/imports/preview", files={"file": ("deposit.csv", blob)}))
        jobs, held = import_queue.plan(case, preview["import_id"], preview)
        summary = preview["table_summary"]
        item = dict(sha256=sha256(blob).hexdigest(), physical_rows=len(original.rows),
                    automatic=preview["automatic"], accepted=summary["accepted"],
                    journal=summary["reason_counts"],
                    direction_mapped=preview["mapping"].get("direction") == original.header[2],
                    c3_tasks=sum(job[1][-1] == "C3" for job in jobs), held=[job[-1] for job in held],
                    representation="CSV empty cell" if name == "i04" else "CSV text")
        if preview.get("ready_evidence"):
            binding = _proof_binding(preview)
            baseline = import_proofs.prove(case, binding, "direction", 3)
            proof = mapping.bound(case, binding)
            item.update(baseline=baseline.kind, admission=baseline.admission, reason=baseline.reason,
                        candidate=proof["choice"], row_witnesses=proof["rows"])
        else:
            item.update(baseline="unavailable", admission=None, candidate=None, row_witnesses=[])
        require(check(client.get(base+"/flows"))["total"] == 0, "preview wrote flows")
        observations[name] = item
        print(name, item["accepted"], item["direction_mapped"], item["baseline"], item["candidate"],
              file=sys.stderr, flush=True)
    require(observations.keys() == tasks.keys(), "preview inventory")
    return observations


def measure(client):
    observations = previews(client, examples.statements())
    require(observations.keys() == oracle.IMPORT.keys(), "preview coverage")
    for name, expected in oracle.IMPORT.items():
        observed = observations[name]
        require(observed["candidate"] == expected and observed["row_witnesses"] ==
                (list(range(2, observed["physical_rows"]+2)) if expected else []), "physical direction "+name)
        require(not observed["direction_mapped"] and observed["admission"] in (None, "confirm_required"),
                "reassess automatic decision "+name)
    return observations


if __name__ == "__main__":
    with synthetic.fresh_client() as client:
        print(json.dumps(measure(client), ensure_ascii=False, indent=2))
