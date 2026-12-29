"""Hand allocations below are transfers between two disjoint purses."""
from copy import deepcopy

import pytest

from . import conditional, windows


def document():
    return {"opening_balance": "0.03", "closing_balance": "0.03", "closing_source_balance": "0.03",
            "entries": [
                {"id": "2", "direction": "in",  "amount": "0.05", "source_amount": "0.05", "other_amount": "0.00",
                 "balance": "0.08", "source_balance": "0.05"},
                {"id": "3", "direction": "out", "amount": "0.02", "source_amount": "0.00", "other_amount": "0.02",
                 "balance": "0.06", "source_balance": "0.05"},
                {"id": "4", "direction": "out", "amount": "0.03", "source_amount": "0.02", "other_amount": "0.01",
                 "balance": "0.03", "source_balance": "0.03"},
            ]}


def replay(value):
    return conditional.witness(windows.sample()["t02"], {"2": "000081", "3": "000082", "4": "000083"}, value)


def test_two_purses_and_string_cents():
    assert replay(document()) == {"3": 0, "4": 2}
    assert conditional.units("9007199254740993.01") == 900719925474099301
    for text in [False, 0.05, "5", ".05", "0.005", "5e-2", "-0.00", "", "00.00", None]:
        with pytest.raises(ValueError, match="wire amount"):
            conditional.units(text)


@pytest.mark.parametrize("change", [
    "swap", "repeat", "omit", "balance", "source_balance", "opening", "closing", "overdraw", "wrong_value",
])
def test_altering_a_single_witness_never_recovers_a_valid_share(change):
    initial = document()
    value = deepcopy(initial)
    entries = value["entries"]
    if change == "swap":
        entries[1]["id"], entries[2]["id"] = entries[2]["id"], entries[1]["id"]
    elif change == "repeat":
        entries[2]["id"] = "3"
    elif change == "omit":
        entries.pop(1)
    elif change in ("balance", "source_balance"):
        entries[1][change] = "0.04"
    elif change in ("opening", "closing"):
        value[change+"_balance"] = "0.04"
    elif change == "overdraw":
        entries[2].update(source_amount="0.01", other_amount="0.02", source_balance="0.04")
        value["closing_source_balance"] = "0.04"
    else:
        entries[1]["amount"] = "0.01"
    with pytest.raises(ValueError):
        replay(value)
    assert replay(initial) == {"3": 0, "4": 2}


def test_user_declaration_cannot_complete_an_evidence_result():
    result = {"condition_basis": "source_evidence", "case_id": "1", "account": "SYN-A",
              "currency": "CNY", "ledger_count": 3, "targets": [], "status": "unknown",
              "reasons": ["opening_balance_unknown"]}
    req = {"case_id": "1", "account": "SYN-A", "currency": "CNY"}
    w = windows.sample()["t04"]
    assert conditional.inspect(result, req, w, {})["targets"] == []
    for patch in ({"user_declared": {"targets": []}}, {"targets": [{"amount": "0.00"}]}, {"case_id": "2"}):
        with pytest.raises(ValueError):
            conditional.inspect({**result, **patch}, req, w, {})
    with pytest.raises(ValueError):
        conditional.inspect(result, {**req, "conditions": {"opening_balance": "0.00"}}, w, {})


def conflict_fixture():
    req = {"case_id": "1", "account": "SYN-A", "currency": "CNY", "source_flow_id": "2",
           "target_flow_ids": ["3", "4"]}
    links = {"2": "000081", "3": "000082", "4": "000083"}
    proof = document()
    proof.update(opening_balance="0.00", closing_balance="0.00", closing_source_balance="0.00")
    for item, balance in zip(proof["entries"], ["0.05", "0.03", "0.00"], strict=True):
        item.update(source_amount=item["amount"], other_amount="0.00", balance=balance, source_balance=balance)
    targets = [{"id": k, "amount": amount, "min": amount, "max": amount, "fifo": amount,
                "min_witness": deepcopy(proof), "max_witness": deepcopy(proof)}
               for k, amount in (("3", "0.02"), ("4", "0.03"))]
    value = {**req, "status": "ok", "condition_basis": "source_evidence", "ledger_count": 3,
             "targets": targets, "fifo_witness": proof, "joint_warning": "never add independent maxima",
             "model_scope": {"real_world_attribution": "unknown"}, "reasons": [],
             "conditions": {"opening_balance": "0.00", "balance_kind": "unknown"},
             "assessment": [{"condition": "balance_kind", "status": "unknown", "chain_breaks": ["3", "4"]}]}
    return value, req, windows.sample()["t06"], links


def test_original_mismatch_is_rejected_even_with_five_arithmetically_valid_paths():
    from . import balance_conflict
    data = conflict_fixture()
    with pytest.raises(ValueError, match="^blocked: balance contradiction$"):
        conditional.inspect(*data)
    outcome = balance_conflict.assess(*data)
    assert outcome["status"] == "withheld" and outcome["targets"] == []
    assert outcome["observation"]["witnesses_rejected"] == 5
    assert outcome["observation"]["original"] == "0.02"
    assert outcome["observation"]["calculated"] == "0.03"


@pytest.mark.parametrize("change", ["identity", "declared", "broken", "amount", "later_witness"])
def test_unrelated_errors_cannot_masquerade_as_the_expected_contradiction(change):
    from . import balance_conflict
    data = conflict_fixture()
    response = data[0]
    if change == "identity":
        response["targets"][0]["id"] = "4"
    elif change == "declared":
        response["conditions"]["balance_kind"] = "post_book"
    elif change == "broken":
        response["assessment"][0]["chain_breaks"].pop()
    elif change == "amount":
        response["targets"][0]["min"] = "0.01"
    else:
        response["targets"][-1]["max_witness"]["entries"][2]["source_balance"] = "0.01"
    with pytest.raises(ValueError):
        balance_conflict.assess(*data)
