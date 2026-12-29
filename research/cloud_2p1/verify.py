"""Run offline after installing the locked dependencies. Emit compact evidence as JSON."""
from hashlib import sha256
import json
import os
import re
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


ORDERS = {
    "import": ["direction", "NEW", "NONE"],
    "pair": ["R2", "R3", "DEFER"],
    "trace": ["R1", "R2", "ALL", "RANGE", "DEFER"],
}


def unique_keys(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), "repeated JSON key")
    return result


def choice_schema(domain):
    return {"type": "object", "properties": {"choice": {"type": "string", "enum": ORDERS[domain]}},
            "required": ["choice"], "additionalProperties": False}


REVIEW_CASES = {"refute_both": ("RANGE", 1, "review_vote_unmeasured"),
                "locator_only": ("RANGE", 0, "review_evidence_missing"),
                "no_read": ("RANGE", 0, "review_evidence_missing"),
                "wrong": ("ALL", 1, "proof_failed"), "abstain": ("DEFER", 1, "review_abstained")}


def validate_wire(probe, domain="import"):
    receipts = probe["transport"]
    require(set(receipts) == {"d1-2b", "d3-nano"}, "missing native request")
    for receipt in receipts.values():
        require(receipt["request_sha256"] == probe["sha256"] == digest(probe["wire"])
                and type(receipt["request_bytes"]) is int and receipt["request_bytes"] == len(probe["wire"].encode())
                and type(receipt["output_tokens"]) is int and receipt["output_tokens"] == 0, "delivery mismatch")
    body = json.loads(probe["wire"], object_pairs_hook=unique_keys)
    require(list(body) == ["state", "questions"] and list(body["questions"]) == ["choice"], "question count")
    question = body["questions"]["choice"]
    require(type(body["state"]) is str and body["state"].strip()
            and set(question) == {"type", "instructions", "criteria"} and question["type"] == "choice"
            and type(question["instructions"]) is str and question["instructions"].strip()
            and type(question["criteria"]) is dict and list(question["criteria"]) == ORDERS[domain]
            and all(type(v) is str and v.strip() for v in question["criteria"].values()), "native choice schema")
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
        require(all(value not in packet["state"] for packet in (sampled, full)
                    for value in ("R1C5", "000071", "000072")), "private column")
        require(row["baseline"] == ("direction" if k == "i01" else None), "proof baseline drift")
        require(row["agreement_control"]["gate"] == dict(passed=True, choice="direction", reason=None)
                and row["original"]["gate"] == dict(passed=False, choice=None, reason="first_disagree"),
                "scripted column gates")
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
    require(manual["amounts"] == [{"currency": "CNY", "amount": "1.06"}, {"currency": "USD", "amount": "12.46"}]
            and manual["basis"] == "synthetic_manual_mapping" and manual["accepted"] == [4, 6] and len(set(manual["ids"])) == 6 and manual["stale_denied"]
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
        question = validate_wire(controls["conflict"], domain)
        require(controls.keys() == reasons.keys(), "missing controlled vote")
        for scenario, probe in controls.items():
            require(validate_wire(probe, domain) == question and probe["wire"] == controls["conflict"]["wire"],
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
    require(set(harness) == set(REVIEW_CASES), "CLI denominator")
    schema = harness["refute_both"]
    reviews = {}
    for name, run in harness.items():
        require((run["proposal"], run["cited"], run["review_gate"]["reason"]) == REVIEW_CASES[name]
                and run["terminal"] and run["scripted"] and run["blind"] == "RANGE"
                and run["original_reaches_followup"] == (name != "no_read")
                and run["calls"] == (["submit_verdict"] if name == "no_read" else ["read_window", "submit_verdict"]),
                "unexpected review disposition "+name)
        require(run["stage"] == "terminal_matched" and not run["review_gate"]["passed"]
                and not run["adopted"] and run["first_gate"]["reason"] == "first_disagree"
                and run["native_request_sha256"] == protocol["trace"]["request"]
                and run["blind_isolated"] and run["both_disclosed"] and run["procedure_delivered"],
                "review adoption or delivery")
        require(run["submit_schema"] == schema["submit_schema"] and
                run["blind_constraint"] == schema["blind_constraint"], "changed schema")
        reviews[name] = {k: v for k, v in run.items() if k not in ("submit_schema", "blind_constraint")}
    return {"base": "bdb6ea4567e3e54f00f3291c40e76a43e4cfded3", "synthetic_only": True,
            "native": {"path": "/v1/systemone", "keys": ["state", "questions"],
                       "questions": ["choice"], "fields": ["type", "instructions", "criteria"],
                       "criteria_order": ORDERS, "endpoints": ["d1-2b", "d3-nano"]},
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
        domain = "import" if key in imports else key
        procedure, blind = {"import": ("import-column", "direction"), "pair": ("pair-correspondence", "DEFER"),
                            "trace": ("trace-destination", "RANGE")}[domain]
        require(run["blind_schema"] == choice_schema(domain) and run["procedure"] == procedure
                and run["blind"] == run["proposal"] == blind, "unexpected blind choice schema or outcome")
        require(type(run["native_bytes"]) is int and run["native_bytes"] > 0
                and run["review_gate"]["choice"] is None and run["adopted"] is False,
                "unmeasured or unauthorized decision")
        require(len(run["request_sha256"]) == run["review_turns"] == len(run["calls"])+1+(domain == "import")
                and len(run["delivered"]) == (2 if domain == "pair" else 1)
                and all(re.fullmatch("[0-9a-f]{64}", item) for item in
                        [*run["request_sha256"], *run["delivered"], run["native_sha256"]]), "missing delivery "+key)
    for run in imports.values():
        require(run["tool_names"] == ["column_cell", "column_profile", "direction_balance"]
                and run["calls"] == ["column_cell"]*(1+int(run["invalid_attempt"]))
                and run["grant"]["row"] == {"type": "integer", "minimum": 5, "maximum": 7}
                and run["hand_in"] == "answer" and run["native_sha256"] == good["native_sha256"]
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
    require([good["invalid_attempt"], conflict["invalid_attempt"], denied["invalid_attempt"]] ==
            [False, False, True], "missing identity denial control")
    for run, tool, count in ((pair, "compare_cells", 4), (trace, "route_bounds", 1)):
        require(run["tool_names"] == ["case_db_drill", "case_db_query", "case_db_schema", "case_db_summary",
                                      tool, "submit_verdict"] and run["hand_in"] == "submit_verdict"
                and run["inactive_production_path"] and not run["post_review_change"]
                and run["stale_denials"] == count, "dormant path")
    require(pair["calls"] == ["compare_cells", "compare_cells", "submit_verdict"] and
            trace["calls"] == ["route_bounds", "submit_verdict"], "unrequested review operation")
    require(pair["rivals"] == ["outside:rows", "row:R2", "row:R3", "two:separate"]
            and pair["precheck_deliveries"] == 0 and pair["comparisons_forwarded"] == 2
            and pair["review_gate"]["reason"] == "review_abstained", "unresolved pair")
    require(trace["rivals"] == ["opening:balance", "row:R1", "row:R2"] and trace["rule_first"]
            and trace["joint"] == ["40.03", "50.03"] and trace["cited"] == 1
            and trace["review_gate"]["reason"] == "review_vote_unmeasured", "registered trace")
    return {"import": imports, "pair": pair, "trace": trace, "invalid_status": fault}


def run_stage(name, archive):
    print("checking", name, file=sys.stderr, flush=True)
    module, *args = name.split()
    stage = archive / (name.replace(" ", "-")+".json")
    with tempfile.TemporaryDirectory(dir=archive) as work, stage.open("xb") as raw:
        env = dict(os.environ, TMPDIR=work, FUND_DATA_DIR=work, MPLCONFIGDIR=work,
                   npm_config_cache=str(ROOT/".local/npm"), npm_config_update_notifier="false",
                   PYTHONDONTWRITEBYTECODE="1", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
        subprocess.run([sys.executable, "-B", "-m", "research.cloud_2p1."+module, *args],
                       env=env, stdout=raw, check=True)
    return json.loads(stage.read_bytes(), object_pairs_hook=unique_keys)


def main():
    import argparse
    from . import checkpoints, evidence
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="repeat the verification and compare the publication")
    parser.add_argument("--resume", metavar="verify-xxxxxxxx", help="continue an unfinished run in .local")
    args = parser.parse_args()
    target = evidence.PUBLISHED.read_bytes() if args.check else None
    if not __debug__:
        raise RuntimeError("assertions required by repository fixtures")
    scratch = ROOT / ".local"
    scratch.mkdir(exist_ok=True)
    archive = Path(tempfile.mkdtemp(prefix="verify-", dir=scratch))
    print("local receipts in", archive.name, file=sys.stderr, flush=True)
    runtime = run_stage("runtime_facts", archive)
    sequence = checkpoints.Continuation(archive, args.resume, runtime, target)

    def measure(name):
        return sequence.measure(name, run_stage)

    result = collect(*(measure(name) for name in (
        "report", "live", "apply_mapping", "lifecycle", "harness")))
    result["runtime"] = runtime
    result["registered"] = registered(*(measure(name) for name in (
        "domain_review", "pair_review", "trace_review", "harness status-regression")))
    result["restart"] = measure("cold")
    result["columns"] = measure("registered_columns")
    result["context"] = measure("coverage")
    result["journal"] = measure("proof_replay")
    result["declared_balance"] = measure("balance_conflict")
    result["cross_books"] = measure("cross_books")
    result["routes"] = measure("registered_routes")
    # Check the original positions before spending time on the independent
    # exercises. Packing and offline audit repeat the same checks.
    evidence.primary(result)
    print("checked all 39 original questions", file=sys.stderr, flush=True)
    from . import open_scores
    result["open_readers"] = {}
    for group in open_scores.STUDIES:
        rows = measure("open_readers "+group)
        open_scores.evaluate(group, rows)
        result["open_readers"][group] = rows
    output = evidence.pack(result)
    text = evidence.encoded(output)
    with (archive / "evidence.json").open("x") as receipt:
        receipt.write(text)
    evidence.audit(json.loads(text, object_pairs_hook=unique_keys))
    if args.check:
        require(text.encode() == evidence.PUBLISHED.read_bytes() == target,
                "fresh evidence differs from publication")
        print("verified", output["sha256"])
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
