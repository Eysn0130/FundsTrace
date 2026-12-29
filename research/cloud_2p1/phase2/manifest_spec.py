"""A complete-looking export is no replacement for a contradictory external inventory.

Use development data only. Neither a repeated ID nor an omitted debit
should reach a financial request, even where every visible cent balances.
"""
from dataclasses import replace
from pathlib import Path
import subprocess
import sys

from . import candidate, composition, fresh, intake
from .engine import evaluate, require


def variants():
    from .ordinary_spec import ledger
    original = ledger("direct")
    missing = replace(original, ids=original.ids[:-1],
                      bodies=(b"\n".join(original.bodies[0].splitlines()[:-1])+b"\n",))
    repeated = replace(original, ids=(*original.ids[:-1], original.ids[-2]))
    return {"missing_manifest_member":missing, "repeated_source_id":repeated}


def run(folder, phase):
    sys.path.insert(0, str(Path.cwd()/"tests"))
    with candidate.session(folder) as client:
        from app import db
        from . import routes_audit
        for expected, question in variants().items():
            record = folder/(expected+".json")
            if phase == "apply":
                # The visible originals in isolation pass the cents test. Only the complete identifiers
                # can uncover these counterexamples. Do not submit the invented substitute IDs.
                labels = question.manifest[:len(question.ids)]
                require(evaluate("window",question.originals(),ids=labels,manifest=labels)["status"] == "supported",
                        "unrelated balance failure")
                warm = routes_audit.apply(client.client, question)
                require(warm["status"] == "withheld" and warm["original_limit"] == expected, "wrong refusal")
                fresh.save(record, warm)
            warm = fresh.read(record)
            case = warm["case"]
            source = intake.Source(**warm["source"])
            if phase != "revoked":
                require(client.trace_window(case,source,question.ids,question.manifest) is None,
                        "substituted a smaller inventory")
                require(not db.q_raw("select 1 from trace_requests where case_id=?",[case]),"request")
            if phase == "cold":
                require(routes_audit.cold(client.client,question,warm)["status"] == "withheld","cold result")
            if phase == "revoked":
                receipt = routes_audit.revoked(client.client,question,warm)
                require(receipt["original_limit"]==expected and "duplicate_withdraw" in receipt["checks"],
                        "missing withdrawal")
            print(phase, expected, "passed", flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 1:
        store = composition.create()
        print("external inventory controls", store.name, flush=True)
        for step in ("apply","cold","revoked"):
            subprocess.run([sys.executable, "-B", "-u", "-m", __spec__.name, store.name, step], check=True)
    else:
        _, name, stage = sys.argv
        require(stage in ("apply","cold","revoked"), "phase")
        run(composition.RUNS/name, stage)
