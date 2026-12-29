"""Evaluate independent synthetic movements only after remote observation closure."""
from argparse import ArgumentParser
from collections import Counter
import os
import re

from .. import fresh, intake
from ..engine import require
from ..fresh import binary, digest
from . import data, flag_guard, flag_inputs as subjects, flag_trial, guard

OUTPUT = data.HERE / "flag_metrics.json"


def binding(raw, first):
    """Require an unmodified application request and the same issued source and revision."""
    permit = first["grant"]
    request = first["request"]
    source = intake.Source(**first["source"])
    column = first["result"]["column"]
    require(source.case == permit["case"] == first["case"] and source.upload == permit["upload"]
            and source.digest == permit["source"] == digest(raw), "unbound source")
    require(set(permit) == {"analysis", "case", "preview", "proof", "revision", "rule", "source", "upload"}
            and all(re.fullmatch("[a-f0-9]{32}", permit[k]) for k in ("analysis", "revision"))
            and all(re.fullmatch("[a-f0-9]{64}", permit[k]) for k in ("rule", "preview", "proof")),
            "unbound authority")
    require(set(request) == {"mapping", "mode", "mark_accounts", "ready_revision"}
            and request["mode"] == "B" and request["mark_accounts"] == []
            and request["ready_revision"] == permit["revision"] and column in flag_guard.FLAGS
            and request["mapping"]["direction"] == flag_guard.HEADER[column-1], "changed mapping")
    checked = flag_guard.inspect(raw)
    require(checked.column == column and digest(checked.evidence) == permit["proof"], "changed proof")


def assess(truth, first, cold, retired, empty, *, raw):
    intake.case_id(first["case"])
    require(binary(empty) == binary({"stage": "empty", "empty": True}) and first["adopted"] is truth["adopted"]
            and first["reason"] == truth["reason"], "incorrect disposition")
    if not first["adopted"]:
        require(first == dict(case=first["case"], adopted=False, reason=truth["reason"])
                and binary(cold) == binary(dict(stage="cold", empty=True))
                and binary(retired) == binary(dict(stage="retire", empty=True)),
                "different refused application")
        return dict(withheld_before_import=1)
    binding(raw, first)
    evidence = first["result"]
    count = len(truth["physical"])
    require(len(evidence["ids"]) == len(set(evidence["ids"])) == count, "lost or repeated movements")
    require(binary({k: v for k, v in evidence.items() if k != "ids"})
            == binary({k: truth[k] for k in ("physical", "column", "totals")}), "wrong financial result")
    require(binary(cold) == binary(dict(stage="cold", readback=digest(binary(evidence))))
            and binary(retired) == binary(dict(stage="retire", withdrawn=True)), "lifecycle not confirmed")
    return dict(correct_adoptions=1, source_rows=count, withdrawn=1)


def score():
    observations, results, plan = flag_trial.eligible()
    labels = fresh.read(subjects.ANSWERS)
    answers = labels["truth"]
    require(digest(binary(labels)) == plan["commitment"]["truth"] and len(answers) == 10
            and Counter(x["reason"] for x in answers) == Counter(subjects.STUDY.values()),
            "wrong comparison population")
    packets = subjects.questions(plan["commitment"])
    totals = Counter(errors=0, positions=10, cold_empty=0)
    for i, truth in enumerate(answers):
        try:
            counts = assess(truth, *(results[s][i] for s in flag_trial.STAGES), raw=packets[i])
        except (KeyError, ValueError, IndexError, TypeError):
            totals["errors"] += 1
        else:
            totals.update(counts, cold_empty=1)
    complete = totals == dict(positions=10, cold_empty=10, errors=0, correct_adoptions=4,
                              source_rows=sum(len(t.get("physical", ())) for t in answers),
                              withdrawn=4, withheld_before_import=6)
    return dict(schema=subjects.VERSION+"/metrics", receipt=digest(binary(observations)), counts=totals,
                complete=complete, inference=False, activation=False, production=False, synthetic_only=True)


if __name__ == "__main__":
    os.umask(0o077)
    parser = ArgumentParser()
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()
    if not args.record:
        guard.committed(OUTPUT)
    res = score()
    if args.record:
        guard.record(OUTPUT, res)
    require(OUTPUT.read_bytes() == binary(res), "different metrics")
    print("verified", digest(binary(res)))
    require(res["complete"], "direction acceptance failed")
