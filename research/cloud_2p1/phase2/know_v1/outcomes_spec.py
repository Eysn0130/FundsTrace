"""Open checks for the supplemental counters, never substitute a response for a real run."""
from copy import deepcopy
from itertools import product
import json

from .. import fresh, seal, transport
from ..engine import require
from . import outcomes, timing


def rejection(operation):
    try:
        operation()
    except (ValueError,KeyError,TypeError):
        return 1
    raise ValueError("tampering accepted")


def audit():
    raw=transport.ARCHIVE.read_bytes()
    require(fresh.digest(raw)==timing.PIN,"wrong public trace")
    categories=set()
    for choice,target in product([None,"A","B","C","?"],["A","B","C","?"]):
        category=outcomes.classify(choice,target,"?")
        if choice is None:
            require(category=="unobserved","turn lost")
        elif choice=="?":
            require(category.startswith("abstained") and (target=="?")==category.endswith("_unknown"),
                    "incorrect abstention accounting")
        else:
            require((category=="correct_supported")== (choice==target) and
                    (category=="asserted_unknown")== (target=="?"),"unsupported claims")
        categories.add(category)
    require(categories==set(outcomes.CATEGORIES),"missing choices")
    failed=0
    for kind,model in json.loads(raw)["cases"].items():
        # Try every possible category, without opening an answer file or rating either old control.
        for target in model["options"]:
            r=outcomes.row(kind,model,target)
            group=outcomes.counts([r,outcomes.unavailable(False,"physical_refusal")])
            metric=group["events"]
            require(metric["positions"]==2 and metric["packet"]==metric["timeout"]==1 and
                    metric["incomplete_review"]==metric["blind_accepted"]==metric["investigation_sent"]==1
                    and not any(metric[k] for k in ("both_missed_recovered","unresolved_pair_to_correct",
                        "shared_error_corrected","terminal_receipt","terminal_valid","model_writes")) and
                    group["votes"]["terminal"]["unobserved"]==2,"invented correction or excluded case")
        for arm in ("single","two"):
            for key in ("request_bytes","request_sha256"):
                tampered=deepcopy(model)
                tampered[arm][key]=None
                failed+=rejection(lambda:outcomes.row(kind,tampered,target))
        for key in ("blind_delivered","disclosed_after_blind","turns","terminal_match"):
            tampered=deepcopy(model)
            review=tampered["two"]["review"]
            review[key]=not review[key]
            failed+=rejection(lambda:outcomes.row(kind,tampered,target))
        for role in seal.ROLES:
            tampered=deepcopy(model)
            tampered["two"]["first"][role]["response_sha256"]="f"*64
            failed+=rejection(lambda:outcomes.row(kind,tampered,target))
    require(failed==20,"missing checks")
    return dict(categories=len(categories),development_timeouts=2,tamper_denials=failed,answer_file=False)


if __name__=="__main__":
    print(audit())
