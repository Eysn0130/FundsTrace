"""Independent score mutations. The two-debit example uses tiny hand-computed amounts."""
from copy import deepcopy

import pytest

from . import metrics, oracle, route_scores, windows


def partial():
    return {
        "withdrawn": True, "reopened": True, "principal_revoked": True, "unresolved": [],
        "ids": {"6": "000081", "7": "000082", "8": "000083"}, "tracked": ["6", "7", "8"],
        "selected": ["000082", "000083"], "visible": ["000082"],
        "status": "proven", "proof": {"grade": "balance_partial", "basis": "balance_range",
                                     "lower": "0.02", "upper": "0.05", "currency": "CNY"},
        "visible_shares": [{"id": "7", "amount": "0.02", "min": "0.00", "max": "0.02"}],
        "principal": {"status": "ok", "condition_basis": "source_evidence", "ledger_count": 3,
                      "real_world_attribution": "unknown", "currency": "CNY", "opening": "0.03",
                      "targets": [{"id": "000082", "amount": "0.02", "min": "0.00", "max": "0.02"},
                                  {"id": "000083", "amount": "0.03", "min": "0.00", "max": "0.03"}]},
    }


def judge(value):
    task = windows.sample()["t02"]
    return route_scores.graph(value, task, route_scores.closed_truth("t02", task))


@pytest.mark.parametrize("mutation", [
    "wrong_party", "wrong_currency", "not_revoked", "same_total_wrong_target", "repeated_id", "invented_grade",
    "sum_of_minima", "one_target", "false_actual", "visible_amount", "incomplete_targets", "stale_source",
])
def test_a_matching_total_cannot_mask_a_wrong_decision(mutation):
    original = partial()
    assert judge(original)
    run = deepcopy(original)
    if mutation == "wrong_party":
        run["ids"]["7"], run["ids"]["8"] = run["ids"]["8"], run["ids"]["7"]
    elif mutation == "wrong_currency":
        run["proof"]["currency"] = "USD"
    elif mutation == "not_revoked":
        run["principal_revoked"] = False
    elif mutation == "same_total_wrong_target":
        run["principal"]["targets"][0]["id"] = "000083"
    elif mutation == "repeated_id":
        run["selected"][1] = "000082"
    elif mutation == "invented_grade":
        run["proof"]["grade"] = "balance_proven"
    elif mutation == "sum_of_minima":
        run["proof"]["lower"] = "0.00"
    elif mutation == "one_target":
        run["selected"].pop()
        run["tracked"].pop()
    elif mutation == "false_actual":
        run["principal"]["real_world_attribution"] = "proven"
    elif mutation == "visible_amount":
        run["visible_shares"][0]["min"] = "0.02"
    elif mutation == "incomplete_targets":
        run["principal"]["targets"].pop()
    else:
        run["unresolved"] = [5]
    with pytest.raises(ValueError):
        judge(run)


def test_open_questions_stay_in_the_denominator_and_no_model_rate_is_imputed():
    closed = route_scores.EXACT | route_scores.RANGES
    score = metrics.domain(oracle.TRACE, closed, closed, closed, closed, {"t08", "t15"})
    assert score["positions"] == 15
    assert score["application_rules"]["verified"] == 5
    assert score["application_rules"]["open"]["untested"] == ["t08", "t15"]
    assert len(score["application_rules"]["open"]["indeterminate"]) == 8
    assert score["real_model_exclusive_rate"] is None
    for wrong in (closed | {"t10"}, closed - {"t01"}):
        with pytest.raises(ValueError):
            metrics.domain(oracle.TRACE, closed, closed, wrong, closed)


def test_dropped_position_and_retained_duplicate_fail_separately():
    with pytest.raises(ValueError, match="payment denominator"):
        metrics.correspondence({"pair": {k: {} for k in oracle.PAIR if k != "p05"}})
    with pytest.raises(ValueError, match="direction denominator"):
        metrics.direction({"import": oracle.IMPORT, "columns": {}})
    with pytest.raises(ValueError, match="window denominator"):
        route_scores.adjudicate({"routes": {}, "trace": oracle.TRACE, "journal": {"joint": {}}})


def test_cross_currency_debit_never_enters_same_window():
    value = partial()
    with pytest.raises(ValueError, match="cross-currency"):
        route_scores.graph(value, windows.sample()["t07"], None)


def test_external_gap_and_duplicate_id_are_not_interchangeable():
    from . import registered_routes
    items = windows.sample()
    for name, reason in (("t08", "missing_manifest_member"), ("t15", "repeated_source_id")):
        assert registered_routes.exercise(None, name, items[name]) == {"unrepresented": reason}


def test_identical_wall_clocks_do_not_supply_identical_precision():
    from . import chronology
    raw = "2026-03-05"
    day = {"clock": {"wall": raw+" 00:00:00", "precision": "date", "seconds": False}}
    chronology.match(day, raw)
    with pytest.raises(ValueError, match="precision"):
        chronology.match({"clock": dict(day["clock"], precision="time", seconds=True)}, raw)


def test_a_timestamp_tie_can_be_ordered_by_balances_under_a_separate_condition():
    from dataclasses import replace
    from . import posting_orders
    cases = windows.sample()
    tied = cases["t09"]
    one = posting_orders.feasible(tied)
    assert one == [{"order": ["000081", "000082", "000083"], "inferred": False, "opening": 0}]
    x, y, z = tied.rows
    reversed_rows = replace(tied, rows=(x, z, y), manifest=(x.id, z.id, y.id))
    assert posting_orders.feasible(reversed_rows) == one
    ambiguous = replace(tied, rows=(x, replace(y, post=None), replace(z, post=None)))
    assert [r["order"] for r in posting_orders.feasible(ambiguous)] == [
        ["000081", "000082", "000083"], ["000081", "000083", "000082"]]
    assert oracle.TRACE["t09"] is None
    assert posting_orders.feasible(cases["t04"])[0]["inferred"]
    for k in ("t06", "t07", "t08", "t13", "t15"):
        assert not posting_orders.feasible(cases[k])
