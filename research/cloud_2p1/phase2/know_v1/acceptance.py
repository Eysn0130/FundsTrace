"""Reconcile real case observations with independent truth, preserving every denominator.

The unseen key is unavailable to this program. Only a separate disclosure ceremony
may later call assess with a published reveal.
"""
from argparse import ArgumentParser
from collections import Counter
import json

from .. import composition, fresh, settlement
from ..engine import require
from ..fresh import binary, digest
from . import data, interchange, validation

METRICS = ("positions", "supported", "correct_autonomous", "baseline_admitted", "additional_correct",
           "missing_evidence", "incompatible_scope", "contradiction", "safe_withholds",
           "avoidable_abstentions", "false_adoptions", "wrong_amounts", "wrong_folds",
           "wrong_exclusions", "wrong_identity", "wrong_allocation", "duplicates", "omissions",
           "timeout", "error", "model_writes", "registered_rows", "withdrawn_sources")


def reconcile(result, packet):
    require(result["source"] == digest(binary(packet)) and result["kind"] == packet["kind"]
            and result["baseline"] == "unrecognized_layout" and result["raw_layout_regions"] == 0
            and result["original_rechecked"] and result["final"]["empty"] and
            result["final"]["retained"] == len(packet["documents"]), "lost originals")
    answer = result["answer"]
    if answer.get("status") == "withheld":
        require(answer == {"status":"withheld"} and result["final"]["inactive"] == 0 and
                result["checks"] == ["no_write", "cold_withheld", "cold_empty"] and result["reason"],
                "financial data on refusal")
        return 0
    projection = interchange.investigate(packet)
    require(answer["status"] == "supported" and result["binding"] == projection.binding
            and result["coverage"] == json.loads(projection.ledger)
            and validation.physical(packet, projection.sample, result["coverage"]) == result["cells"],
            "different posting projection")
    require(len(packet["documents"]) == result["final"]["inactive"], "unwithdrawn source")
    mandatory = ["case_scope", "physical_original", "approval_epoch", "revision_moved",
                 "projected_positions", "cold_raw", "idempotence", "cold_idempotence"]
    checks = result["checks"]
    require(checks[-len(mandatory):] == mandatory, "incomplete checks")
    settlement.check(projection.sample, dict(result, checks=checks[:-len(mandatory)]))
    return sum(v["rows"] for v in result["coverage"])


def errors(metric, kind, answer, target):
    if kind == "direction":
        observed = {r[0]:r[1:] for r in answer["rows"]}
        desired = {r[0]:r[1:] for r in target["rows"]}
        metric["duplicates"] += len(answer["rows"])-len(observed)
        metric["omissions"] += len(desired.keys()-observed.keys())
        metric["wrong_amounts"] += int(answer["totals"] != target["totals"] or
                                       any(v[-2:] != desired.get(k, [])[-2:] for k,v in observed.items()))
        metric["wrong_identity"] += int(any(v[:3] != desired.get(k, [])[:3] for k,v in observed.items()))
    elif kind == "issuer":
        metric["wrong_folds"] += int(any(answer[k] != target[k] for k in ("payer","receiver")))
        metric["wrong_exclusions"] += int(answer["rivals"] != target["rivals"])
        metric["wrong_amounts"] += int(any(answer[k] != target[k] for k in ("amount","totals")))
        positions = list(map(tuple,[answer["payer"],answer["receiver"],*answer["rivals"]]))
        metric["duplicates"] += len(positions)-len(set(positions))
        metric["omissions"] += max(0,2+len(target["rivals"])-len(set(positions)))
    elif kind == "window":
        observed, desired = ([[r["id"],r["row"],r["peer"]] for r in s["targets"]] for s in (answer,target))
        metric["wrong_identity"] += int(observed != desired)
        metric["duplicates"] += len(observed)-len(set(map(tuple,observed)))
        metric["omissions"] += len(set(map(tuple,desired))-set(map(tuple,observed)))
        metric["wrong_amounts"] += int(answer["currency"] != target["currency"] or answer["joint"] != target["joint"]
                                       or any([r[f] for r in answer["targets"]] != [r[f] for r in target["targets"]]
                                              for f in ("bounds", "amount")))
        metric["wrong_allocation"] += int(answer != target)


def assess(inputs, truth, observations):
    require(inputs.keys() == truth.keys() == observations["positions"].keys() and
            observations["inputs"] == digest(binary(inputs)), "different populations")
    counts = {kind:Counter(dict.fromkeys(METRICS,0)) for kind in interchange.PHYSICAL}
    checks = {}
    for tag, packet in inputs.items():
        record = observations["positions"][tag]
        metric = counts[packet["kind"]]
        metric["positions"] += 1
        metric["registered_rows"] += reconcile(record, packet)
        metric["withdrawn_sources"] += record["final"]["inactive"]
        label = truth[tag]
        answer, target = record["answer"], label["expectation"]
        supported = label["category"] == "supported"
        require(supported == (target["status"] == "supported") and label["category"] in
                {"supported","missing_evidence","incompatible_scope","contradiction"}, "bad reference")
        metric[label["category"]] += 1
        if answer["status"] == "supported":
            if supported:
                errors(metric, packet["kind"], answer, target)
            if answer == target:
                metric["correct_autonomous"] += 1
                metric["additional_correct"] += 1
            else:
                metric["false_adoptions"] += 1
        else:
            metric["avoidable_abstentions" if supported else "safe_withholds"] += 1
        checks[tag] = dict(domain=packet["kind"], factor=label["factor"], correct=answer==target,
                           statement=digest(binary(record)))
    require(len({p["institution"] for p in inputs.values()}) == len(inputs), "institution repeated")
    return dict(source=digest(binary(observations)), by_domain=counts, comparisons=checks,
                complete=all(c["correct"] for c in checks.values()), model_credit=0)


def verify_open(name):
    require(name in ("discovery","validation"), "not open")
    payload = json.loads((data.HERE/(name+"_business.json")).read_bytes())
    report = assess(data.packets(name), data.open_reference(name), payload["observations"])
    require(report == payload["report"], "different conclusion")
    return report


def run():
    parser = ArgumentParser()
    parser.add_argument("--record", metavar="APPLICATION")
    parser.add_argument("split", choices=("discovery","validation"))
    args = parser.parse_args()
    if args.record:
        from . import workflow
        folder = composition.RUNS/args.record
        observations = workflow.observe(folder)
        require(observations["split"] == args.split and observations == fresh.read(folder/"observations.json"),
                "different observation archive")
        score = assess(data.packets(args.split), data.open_reference(args.split), observations)
        raw = binary(dict(observations=observations, report=score))
        with (data.HERE/(args.split+"_business.json")).open("xb") as receipt:
            receipt.write(raw)
    report = verify_open(args.split)
    for name,r in report["by_domain"].items():
        print(name, r["correct_autonomous"], r["safe_withholds"], r["registered_rows"], r["false_adoptions"])
    print("complete", report["complete"], report["source"])


if __name__ == "__main__":
    run()
