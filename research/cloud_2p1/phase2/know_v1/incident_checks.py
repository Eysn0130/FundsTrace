"""Supplementary reader tests on published controls only. No trial entry or scoring."""
from copy import deepcopy
import sys

from .. import fresh, observe, postings, seal, settlement
from ..engine import require
from ..fresh import binary
from . import closed_comparison as closed, data, incident_spec
from . import incident_application as application, incident_boundary as boundary
from . import incident_closure as closure, incident_reader as reader


def public():
    sys.path.insert(0, str(fresh.ROOT/"tests"))
    subjects = observe.development()
    cases = closed.controls()
    for kind, model in cases.items():
        old = closed.events(subjects[kind], model)
        counts = closure.transport(subjects[kind], model, reader.ORIGINAL)
        require(all(counts[k] == value for k,value in old.items()) and counts["guard_passed"] == 1,
                "different historical observation")
    model, sample = incident_spec.example(), subjects["window"]
    transport = closure.transport(sample, model, reader.FAILURE)
    require(transport["guard_rejected"] == transport["pair_failed"] == transport["single_complete"] == 1
            and transport["two_first_posts"] == transport["two_partial_transports"] == 2
            and not any(transport[k] for k in ("pair_complete", "blind_sent", "routed", "agreement",
                                              "terminal_readable", "two_chat_posts", "review_passed")),
            "unearned outcome")
    refused = 0

    def reject(function):
        nonlocal refused
        try:
            function()
        except ValueError:
            refused += 1
        else:
            raise AssertionError("admitted invalid control")

    reject(lambda:closure.transport(sample, model, reader.ORIGINAL))
    reject(lambda:closure.transport(sample, cases["window"], reader.FAILURE))
    reject(lambda:boundary.distinct([data.HERE, data.HERE]))
    reject(lambda:boundary.distinct([data.HERE, data.HERE/"."/".."/data.HERE.name]))
    reject(lambda:boundary.distinct([]))
    reject(lambda:application.header("apply", subjects["issuer"], model, "two", reader.FAILURE))
    reject(lambda:application.header("apply", sample, model, "rules", reader.FAILURE))
    reject(lambda:application.header("apply", sample, cases["window"], "two", reader.FAILURE))
    reject(lambda:application.header("withdrawn", sample, model, "two", reader.FAILURE))
    reject(lambda:application.header("cold", sample, cases["issuer"], "two", reader.FAILURE))
    reject(lambda:application.header("cold", sample, model, "two", "approved"))
    for arm in boundary.ARMS:
        for stage in ("apply", "cold", "revoked"):
            fields = application.header(stage, sample, model, arm, reader.FAILURE)
            unit = dict(**fields, answer={"status":"withheld"}, audit={"status":"withheld"})
            require(application.checked(unit, fields) == unit, "header rejected")
            for name, value in (("stage","next"), ("authority","approved"), ("measurement",None),
                                ("answer",{"status":"supported"}), ("audit",{"status":"unknown"}),
                                ("original_guard",reader.ORIGINAL), ("schema","new"), ("sources",{}),
                                ("model","vote")):
                reject(lambda:application.checked({**unit, name:value}, fields))
    # Reducer-only negative control. This object has no case, grant, persisted
    # record or store and cannot stand in for an observed application.
    checks = ["automatic_owner", "all_postings", "cold_postings", "stale_withdraw", "withdraw",
              "cold_empty", "duplicate_withdraw", "source_reopened", "refused", "cold_refused"]
    identity = sample.identity()
    book = postings.describe(list(postings.statement(sample.bodies[0])))
    proof = dict(status="withheld", sources=identity["digests"], manifest_sha256=identity["manifest_sha256"],
                 reason="unit control", postings=book, checks=checks)
    for arm in fresh.ARMS:
        value = dict(sources=identity, answer={"status":"withheld"}, authority=reader.NO_AUTHORITY,
                     receipt=proof, checks=checks+[settlement.LAST], measurement=seal.arm_reference(model, arm))
        result = closure.application_result(sample, model, arm, value)
        require(result["actor"] is None and result["status"] == "withheld", "unsupported credit")
        for field, data_value in (("authority","model"), ("sources",{}), ("checks",checks),
                                  ("checks",checks+[settlement.LAST]*2), ("measurement",{"status":"delivered"}),
                                  ("actor","rule"), ("answer",{"status":"withheld","amount":"0"})):
            reject(lambda:closure.application_result(sample, model, arm, {**value, field:data_value}))
        for index in range(len(checks)):
            broken = deepcopy(value)
            broken["receipt"]["checks"].pop(index)
            broken["checks"].pop(index)
            reject(lambda:closure.application_result(sample, model, arm, broken))
        for field, data_value in (("sources",[]), ("manifest_sha256","b"*64), ("postings",{}),
                                  ("selected",[]), ("joint",[]), ("rule",False), ("reason","")):
            changed = dict(value, receipt={**proof, field:data_value})
            reject(lambda:closure.application_result(sample, model, arm, changed))
    items = {str(i):{"value": i} for i in range(24)}
    initial = closure.leaves(items)
    require(initial == closure.leaves(dict(reversed(list(items.items())))), "ordering leakage")
    reject(lambda:closure.leaves({k:v for k,v in items.items() if k != "0"}))
    reject(lambda:closure.leaves(dict(items, extra={})))
    require(set(initial) != set(closure.leaves({**items, "0":items["1"]})) and
            binary(closure.LIMITS) == binary(dict(synthetic_only=True, activation=False, production=False,
                   reference_opened=False, eligible_for_original_disclosure=False,
                   original_complete=False, model_authority=False)), "missing binding")
    require(refused == 139, "incomplete denial suite")
    return refused


if __name__ == "__main__":
    print("RESULT", public())
