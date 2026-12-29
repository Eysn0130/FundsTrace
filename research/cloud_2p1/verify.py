"""Run offline after installing the locked dependencies. Emit compact evidence as JSON."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from . import oracle, score

ROOT = Path(__file__).resolve().parent


def require(ok, label):
    if not ok:
        raise ValueError(f"blocked: {label}")


def digest(text):
    return sha256(text.encode()).hexdigest()


def validate_wire(probe):
    receipts = probe["transport"]
    require(set(receipts) == {"d1-2b", "d3-nano"}, "missing native request")
    for receipt in receipts.values():
        require(receipt["request_sha256"] == probe["sha256"] == digest(probe["wire"])
                and receipt["request_bytes"] == len(probe["wire"].encode()), "delivery mismatch")
    body = json.loads(probe["wire"])
    require(set(body) == {"state", "questions"} and list(body["questions"]) == ["choice"], "question count")
    return body


def collect(report, live, manual, lifecycle, harness):
    plans = live["plans"]
    require(set(plans) == {"i01", "i02", "i03"}, "preview denominator")
    imports = {}
    require(report["import"].keys() == oracle.IMPORT.keys(), "import denominator")
    for k, row in report["import"].items():
        sampled = validate_wire(row["original"])
        full = validate_wire(row["coverage_only"])
        require(sampled["questions"] == full["questions"], "coverage changed schema")
        require("R1C5" not in full["state"] and "000071" not in full["state"], "private column")
        require(row["candidate"]["choice"] == oracle.IMPORT[k], "import proof")
        require(validate_wire(row["agreement_control"]) == sampled, "feedback into second endpoint")
        imports[k] = dict(baseline=row["baseline"], proof=row["candidate"],
                          sample=row["original"]["sha256"], complete=row["coverage_only"]["sha256"])
        if k in plans:
            plan = plans[k]
            question, = plan["questions"]
            require(validate_wire(question) == sampled and plan["candidate"] == row["candidate"],
                    "preview adapter mismatch")
            require(plan["denied"] == 3 and plan["proof"]["admission"] == "confirm_required", "scope")
            imports[k].update(live=plan["proof"], preview=plan["dispositions"], denials=plan["denied"])
    require(imports["i02"]["sample"] == imports["i03"]["sample"]
            and imports["i02"]["complete"] != imports["i03"]["complete"], "tail twin")
    require(manual["accepted"] == [4, 6] and len(set(manual["ids"])) == 6 and manual["stale_denied"]
            and manual["reopened"] and manual["withdrawn"], "mapping lifecycle")
    pairs = score.evaluate(lifecycle)
    require(set(report["pair"]) == set(oracle.PAIR), "pair denominator")
    for k, result in report["pair"].items():
        n, expected, amounts = oracle.PAIR[k]
        require(len(result["scope"]) == n and [tuple(p) for p in result["pairs"]] == expected
                and result["amounts"] == amounts, "pair "+k)
        pairs[k].update(reason=result["reason"], projected=result["pairs"],
                        sources=[s["digest"] for s in lifecycle[k]["receipts"]])
    require(not any(item["issues"] for item in pairs.values()), f"production mismatch {pairs}")
    require(set(report["trace"]) == set(oracle.TRACE), "trace denominator")
    for k, observed in report["trace"].items():
        expected = oracle.TRACE[k]
        require(observed["shares"] == (None if expected is None else [list(t) for t in expected]), "trace "+k)
        require(observed["draw"] == (["000082", "000083"] if k in ("t01","t11","t14") else []), "draw "+k)
    routes = {}
    for name, low, kind in (("exact", "50.03", "destination"), ("mixed", "40.03", "range")):
        route = live[name]
        require(route["proof"] == dict(actor="rule", kind=kind, lower=low, upper="50.03", positions=[4, 5])
                and route["reopened"] and route["withdrawn"] and len(set(route["targets"])) == 2
                and route["selected"] == (route["targets"] if name == "exact" else []), "real trace "+name)
        if name == "exact":
            require(route["candidate_ids"] == route["targets"][:1], "hidden rival control")
        routes[name] = {**route, "original": digest(route["original"])}
    protocol = {}
    for domain, controls in report["protocol_controls"].items():
        question = validate_wire(controls["conflict"])
        for probe in controls.values():
            require(validate_wire(probe) == question, "vote leakage")
        protocol[domain] = dict(request=controls["conflict"]["sha256"],
                                gates={k: v["gate"] for k, v in controls.items()})
    twins = report["holdout"]
    require(len(twins) == 24 and sum(v["candidate"] is not None for v in twins.values()) == 12,
            "holdout coverage")
    require(set(harness) == {"refute_both", "locator_only", "no_read", "wrong", "abstain"}, "CLI denominator")
    schema = harness["refute_both"]
    reviews = {}
    for name, run in harness.items():
        require(run["stage"] == "terminal_matched" and not run["review_gate"]["passed"], "review adoption")
        require(run["submit_schema"] == schema["submit_schema"] and
                run["blind_constraint"] == schema["blind_constraint"], "changed schema")
        reviews[name] = {k: v for k, v in run.items() if k not in ("submit_schema", "blind_constraint")}
    return {"base": "bdb6ea4567e3e54f00f3291c40e76a43e4cfded3", "synthetic_only": True,
            "model_accuracy": None, "model_adoptions": 0, "import": imports, "manual": manual,
            "pair": pairs, "trace": report["trace"], "live_trace": routes, "protocol_probes": protocol,
            "cli": reviews, "blind_schema": schema["blind_constraint"], "submit_schema": schema["submit_schema"],
            "twins": {"inputs": len(twins), "baseline": sum(v["baseline"] is not None for v in twins.values()),
                      "candidate": sum(v["candidate"] is not None for v in twins.values()),
                      "sample_distinct": len({v["original"] for v in twins.values()}),
                      "full_distinct": len({v["full"] for v in twins.values()})}}


def main():
    if not __debug__:
        raise RuntimeError("assertions required by repository fixtures")
    scratch = ROOT / ".local"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        stages = {}
        for name in ("report", "live", "apply_mapping", "lifecycle", "harness"):
            print("checking", name, file=sys.stderr, flush=True)
            env = dict(os.environ, TMPDIR=work, FUND_DATA_DIR=work, MPLCONFIGDIR=work,
                       PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1")
            raw = subprocess.check_output([sys.executable, "-B", "-m", "research.cloud_2p1."+name], env=env)
            stages[name] = json.loads(raw)
        print(json.dumps(collect(*stages.values()), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
