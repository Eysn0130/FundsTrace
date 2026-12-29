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
    reasons = {"conflict": "first_disagree", "reversed": "first_disagree", "weak": "confidence_below_gate",
               "agreement": None, "abstain": "first_abstained"}
    require(set(report["protocol_controls"]) == {"pair", "trace"}, "protocol denominator")
    for domain, controls in report["protocol_controls"].items():
        question = validate_wire(controls["conflict"])
        require(controls.keys() == reasons.keys(), "missing controlled vote")
        for scenario, probe in controls.items():
            require(validate_wire(probe) == question and probe["wire"] == controls["conflict"]["wire"],
                    "vote leakage")
            require(probe["gate"]["reason"] == reasons[scenario]
                    and probe["gate"]["passed"] == (scenario == "agreement"), "first agreement gate")
        protocol[domain] = dict(request=controls["conflict"]["sha256"],
                                gates={k: v["gate"] for k, v in controls.items()})
    twins = report["holdout"]
    from . import holdout
    _, labels = holdout.decks()
    require(len(twins) == 24 and {k: v["candidate"] for k, v in twins.items()} == labels and
            all(v["baseline"] is None for v in twins.values()) and
            len({v["original"] for v in twins.values()}) == 12 and
            len({v["full"] for v in twins.values()}) == 24, "holdout identity or coverage")
    require(set(harness) == {"refute_both", "locator_only", "no_read", "wrong", "abstain"}, "CLI denominator")
    schema = harness["refute_both"]
    reviews = {}
    for name, run in harness.items():
        require(run["stage"] == "terminal_matched" and not run["review_gate"]["passed"]
                and not run["adopted"] and run["first_gate"]["reason"] == "first_disagree"
                and run["native_request_sha256"] == protocol["trace"]["request"]
                and run["blind_isolated"] and run["both_disclosed"] and run["procedure_delivered"],
                "review adoption or delivery")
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


def registered(imports, pair, trace, fault):
    """Check final receipts, the single changed cell, scope and the complete rival set."""
    require(fault == {"fixture": "unsupported", "error": "unregistered verification status",
                      "validator": "claims.checked", "registered": ["supported", "insufficient", "refuted"]},
            "status regression missing")
    require(set(imports) == {"i02", "i03", "identity_denial"}, "column probes")
    good, conflict, denied = (imports[name] for name in ("i02", "i03", "identity_denial"))
    for key, run in {**imports, "pair": pair, "trace": trace}.items():
        require(run["stage"] == "terminal_matched" and run["scripted"] and run["isolated"]
                and run["both_disclosed"] and not run["adopted"] and not run["review_gate"]["passed"]
                and run["first_gate"] == dict(passed=False, choice=None, reason="first_disagree"),
                "unexpected admission "+key)
        require(run["single_controls"] == {name: {"requests": 1, "other_requests": 0,
                "request_sha256": run["native_sha256"], "request_bytes": run["native_bytes"]}
                for name in ("d1-2b", "d3-nano")}, "single path changed")
        require(len(run["request_sha256"]) == run["review_turns"] and
                all(len(item) == 64 for item in run["delivered"]), "missing delivery "+key)
    for run in imports.values():
        require(run["hand_in"] == "answer" and run["native_sha256"] == good["native_sha256"]
                and run["request_sha256"][:2] == good["request_sha256"][:2]
                and run["delivered_cell"] == "R7C3" and run["grant"]["column"]["enum"] == [3]
                and run["review_gate"]["reason"] == "review_disagree", "sampled twin")
    require(good["delivered"] != conflict["delivered"] and good["delivered"] == denied["delivered"]
            and good["request_sha256"][2] != conflict["request_sha256"][2]
            and good["source_sha256"] != conflict["source_sha256"]
            and good["source_sha256"] == denied["source_sha256"]
            and [good["refused"], conflict["refused"], denied["refused"]] == [0, 0, 1]
            and good["agreement"] == denied["agreement"] == "proposed_only"
            and conflict["agreement"] == "direction_balance_conflict", "original contradiction")
    for run in (pair, trace):
        require(run["hand_in"] == "submit_verdict" and run["inactive_production_path"]
                and not run["post_review_change"] and run["stale_denials"] > 0, "dormant path")
    require(pair["calls"] == ["compare_cells", "compare_cells", "submit_verdict"] and
            trace["calls"] == ["route_bounds", "submit_verdict"], "unrequested review operation")
    require(pair["rivals"] == ["outside:rows", "row:R2", "row:R3", "two:separate"]
            and pair["precheck_deliveries"] == 0 and pair["comparisons_forwarded"] == 2
            and pair["review_gate"]["reason"] == "review_abstained", "unresolved pair")
    require(trace["rivals"] == ["opening:balance", "row:R1", "row:R2"] and trace["rule_first"]
            and trace["joint"] == ["40.03", "50.03"] and trace["cited"] == 1
            and trace["review_gate"]["reason"] == "review_vote_unmeasured", "registered trace")
    return {"import": imports, "pair": pair, "trace": trace, "invalid_status": fault}


def run_stage(name, work):
    print("checking", name, file=sys.stderr, flush=True)
    env = dict(os.environ, TMPDIR=work, FUND_DATA_DIR=work, MPLCONFIGDIR=work,
               PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
    module, *args = name.split()
    raw = subprocess.check_output([sys.executable, "-B", "-m", "research.cloud_2p1."+module, *args], env=env)
    return json.loads(raw)


def main():
    if not __debug__:
        raise RuntimeError("assertions required by repository fixtures")
    scratch = ROOT / ".local"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        result = collect(*(run_stage(name, work)
                           for name in ("report", "live", "apply_mapping", "lifecycle", "harness")))
        result["registered"] = registered(*(run_stage(name, work) for name in (
            "domain_review", "pair_review", "trace_review", "harness status-regression")))
        result["restart"] = run_stage("cold", work)
        fresh = result["restart"]["cases"]
        require(fresh["confirmed"]["amounts"] == result["manual"]["amounts"] and
                fresh["i02"]["digest"] == result["registered"]["import"]["i02"]["source_sha256"] and
                fresh["i03"]["digest"] == result["registered"]["import"]["i03"]["source_sha256"],
                "changed import input or amount")
        for key in ("mixed", "exact"):
            require(fresh[key]["route"] == result["live_trace"][key]["proof"]
                    and fresh[key]["digest"] == result["live_trace"][key]["original"], "route changed")
        require(result["registered"]["trace"]["source_sha256"] == result["live_trace"]["mixed"]["original"],
                "trace fixture drift")
        require(result["registered"]["import"]["i02"]["native_sha256"] == result["import"]["i02"]["sample"],
                "import fixture drift")
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
