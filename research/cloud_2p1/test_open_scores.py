"""The original adverse cases and thresholds stay fixed when readers are extended."""
from copy import deepcopy
from hashlib import sha256

import pytest

from . import books, challenges, holdout, open_scores, synthetic, windows


def first_positive(generator):
    tasks, answers = generator()
    k = next(key for key in tasks if answers[key])
    return tasks[k], answers[k]


def test_a_missing_physical_direction_witness_invalidates_the_whole_question():
    source, label = first_positive(holdout.decks)
    receipt = {"sha256": sha256(synthetic.statement_bytes(source)).hexdigest(),
               "physical_rows": 10, "accepted": 8, "direction_mapped": False, "c3_tasks": 1,
               "journal": {"transaction_valid": 8, "missing_direction": 2}, "baseline": "none",
               "admission": "confirm_required", "reason": "proof_not_available",
               "candidate": "direction", "row_witnesses": list(range(2, 12))}
    assert open_scores.direction(source, label, receipt) == "confirmation_required"
    for patch in (dict(row_witnesses=list(range(2, 11))), dict(accepted=10), dict(direction_mapped=True)):
        with pytest.raises(ValueError):
            open_scores.direction(source, label, {**receipt, **patch})


def example_issuer():
    files, expected = first_positive(challenges.issuer_deck)
    rows, keep = [], []
    for member, file in enumerate(files):
        for n, posting in enumerate(file, 2):
            index = len(rows)
            linked = index in expected["positions"]
            debit = posting.flag == "借"
            ident = str(9007199254740993+index)
            if not debit:
                keep.append(ident)
            rows.append({"id": ident, "member": member, "physical": n, "currency": posting.currency,
                         "amount": posting.amount, "role": ("kept" if debit else "folded") if linked else None,
                         "peer": str(9007199254740993+sum(expected["positions"])-index) if linked else None})
    totals = [{"currency": k, "amount": v} for k, v in expected["totals"].items()]
    return files, expected, {"reopened": True, "withdrawn": True, "postings": rows, "surviving": keep,
                              "sources": [sha256(books.csv(f)).hexdigest() for f in files],
                              "amounts": totals, "after": totals}


def test_an_equal_value_sibling_cannot_replace_the_issuer_event():
    files, label, record = example_issuer()
    assert open_scores.issuer(files, label, record) == "complete"
    # Change the linkage only. The sum, row count, carriers and surviving set are identical.
    rows = record["postings"]
    payer, = (r for r in rows if r["role"] == "kept")
    right, = (r for r in rows if r["role"] == "folded")
    rival, = (r for r in rows if not r["role"])
    payer["peer"] = rival["id"]
    rival.update(role="folded", peer=payer["id"])
    right.update(role=None, peer=None)
    with pytest.raises(ValueError, match="wrong application fold"):
        open_scores.issuer(files, label, record)


def small_window():
    # One unmarked cent and two named cents fund three one-cent debits.
    # For any two of the debits the named cents cover at least one, at most two.
    ids = tuple(str(9007199254740993+i) for i in range(4))
    people = ["SYN-H", "SYN-J", "SYN-K", "SYN-M"]
    lines = tuple(windows.Line(ids[n], f"2026-09-02 09:0{n}:01", 2 if n == 0 else 1, 3-n, peer)
                  for n, peer in enumerate(people))
    window = windows.Window(1, lines, ids)
    label = {"shares": [(p, 0, 1) for p in people[1:]], "joint": [2, 2], "draw": []}
    individual = [{"id": k, "amount": "0.01", "min": "0.00", "max": "0.01"} for k in ids[1:]]
    receipt = {"ids": {str(i): k for i, k in enumerate(ids)}, "selected": list(ids[1:3]),
               "tracked": ["0", "1", "2"], "alias_order": people[1:], "precision": {k: "time" for k in ids},
               "withdrawn": True, "reopened": True, "unresolved": [], "principal_revoked": True,
               "sha256": "a"*64, "visible_shares": [], "status": "proven",
               "proof": {"grade": "balance_partial", "currency": "CNY", "lower": "0.01", "upper": "0.02"},
               "principal": {"condition_basis": "source_evidence", "currency": "CNY", "status": "ok",
                             "real_world_attribution": "unknown", "ledger_count": 4, "opening": "0.01",
                             "targets": individual}}
    return window, label, receipt


@pytest.mark.parametrize("change", ["double", "sum", "omission", "grade", "alias", "precision"])
def test_subset_proof_does_not_finish_a_larger_question(change):
    source, label, receipt = small_window()
    assert open_scores.interval(source, label, receipt) == "subset_only"
    changed = deepcopy(receipt)
    if change == "double":
        changed["selected"].append(changed["selected"][0])
    elif change == "sum":
        changed["proof"]["lower"] = "0.00"
    elif change == "omission":
        changed["principal"]["targets"].pop()
    elif change == "grade":
        changed["proof"]["grade"] = "balance_proven"
    elif change == "alias":
        changed["alias_order"].reverse()
    else:
        changed["precision"][source.manifest[1]] = "date"
    with pytest.raises(ValueError):
        open_scores.interval(source, label, changed)


@pytest.mark.parametrize("group", ["issuer", "direction", "window"])
def test_excluded_negatives_cannot_be_dropped(group):
    with pytest.raises(ValueError, match="denominator"):
        open_scores.evaluate(group, {})
