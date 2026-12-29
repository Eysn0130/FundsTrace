"""Negative controls for the public receipt. No dependency on an earlier private run."""
from copy import deepcopy
from hashlib import sha256

import pytest

from . import evidence


def scenario(name):
    def endpoints(ids):
        return [{"id": k, "typed": name != "local", "unsettled": name != "local"} for k in ids]

    targets = ["0003", "9007199254740993"]
    money = [{"currency": "CNY", "amount": "1.10"}]
    if name == "local":
        shares = {"status": "ok", "reasons": [], "targets":
                  [[targets[0], "0.02", "0.02"], [targets[1], "0.03", "0.03"]]}
    else:
        shares = {"status": "unknown", "reasons": ["account_ledger_identity_unknown"], "targets": []}
    issuer = name == "issuer"
    return {"inputs": [sha256((name+c).encode()).hexdigest() for c in "ab"],
            "observations": 5, "folds": int(issuer), "reopened": True, "withdrawn": True,
            "old_revision_denied": True, "remaining": money, "targets": targets, "picked": targets[:] if issuer else [],
            "booked": money if issuer else [{"currency": "CNY", "amount": "1.15"}],
            "anchor": "2", "opposite": "5", "retained": ["1", "2", *targets], "after": "proven",
            "before": "proven" if issuer else "pending", "prior_shares": deepcopy(shares), "source_shares": shares,
            "identity": endpoints(["2", *targets, "5"]), "retained_identity": endpoints(["2", *targets])}


@pytest.mark.parametrize("wrong", [
    "double_count", "false_fold", "missing_row", "stale_grant", "lost_after", "substitute",
    "old_revision", "misdirected", "paid_twice", "round_prefix", "supplied_holder", "forged_amount",
])
def test_a_balanced_result_still_needs_valid_parties_and_both_withdrawals(wrong):
    controls = {key: scenario(key) for key in ("issuer", "empty", "local")}
    evidence.combined(controls)
    yes, no, local = (controls[k] for k in ("issuer", "empty", "local"))
    if wrong == "double_count":
        yes["booked"] = no["booked"]
    elif wrong == "false_fold":
        no["folds"] = 1
    elif wrong == "missing_row":
        yes["retained"].pop()
    elif wrong == "stale_grant":
        no["identity"].pop()
    elif wrong == "lost_after":
        yes["retained_identity"].pop()
    elif wrong == "substitute":
        yes["inputs"] = local["inputs"]
    elif wrong == "old_revision":
        yes["old_revision_denied"] = False
    elif wrong == "misdirected":
        yes["picked"].reverse()
    elif wrong == "paid_twice":
        yes["picked"].append(yes["picked"][0])
    elif wrong == "round_prefix":
        for k in ("prior_shares", "source_shares"):
            local[k]["targets"][0][0] = "3"
    elif wrong == "supplied_holder":
        no["source_shares"] = no["prior_shares"] = local["source_shares"]
    else:
        for k in ("prior_shares", "source_shares"):
            local[k]["targets"][0][1] = "0.03"
    with pytest.raises(ValueError):
        evidence.combined(controls)
