"""Historical v1 three-vote receipts: read, confirm, reject and withdraw.

The current queue must never create one. Only the fixture constructs an old
admission on a synthetic original using the old question and review gate.
"""
import json

import pytest

from app import db
from app.services import import_column_decision, imports
from app.services.decisions import gates, import_agreement, import_columns, import_queue, review
from app.services.decisions.queue import Decision
from app.services.desktop_model_trial import Choice
from test_decisions_import_queue import DIRECTION, attempts, by_field, models, staged  # noqa: F401
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_import_column_decision import OPEN_DIRECTION, direction_evidence, repreview

MEASURED = {"set": "synthetic", "questions": 1, "wrong": 0, "material": import_columns.MATERIAL_VERSION}


@pytest.fixture
def reviewer(monkeypatch):
    """The review host, ready and answering `said["choice"]` (None: it cannot serve)."""
    said = {"choice": "C3", "asked": 0}

    def choice(provider, text, question, options, *, active=None):
        assert active()
        said["asked"] += 1
        if said["choice"] is None:
            raise review._Unserved()
        return said["choice"]

    monkeypatch.setattr(review, "binding", lambda runtime, *, measured=False, agree=None: f"test:agree={agree}")
    monkeypatch.setattr(review, "ready", lambda provider: True)
    monkeypatch.setattr(review, "choice", choice)
    monkeypatch.setattr(import_agreement, "AUTO_FIELDS", {"direction": MEASURED})
    # The plumbing is the same for every field; the synthetic original's open field is the direction.
    monkeypatch.setattr(import_agreement, "NEVER_BY_VOTES", frozenset())
    return said


def agreed(client, case, rule, content=OPEN_DIRECTION):
    rule["answer"] = by_field({DIRECTION: ("C3", 0.9)})
    view = preview(client, case, content)
    assert import_queue.settle(client.app, 10)
    assert attempts(case)["c3"] == ("suggested", None)
    [decision] = [item for item in staged(client, case, view).json()["decisions"] if item["field"] == "direction"]
    # Even the synthetic legacy switch cannot open the product question.
    assert decision["admission"] == "confirm_required" and decision["review"] is None
    assert decision["gate"]["material_version"] == import_columns.COLUMN_VERSION
    # Reconstruct the historical, field-oriented receipt in this fixture.
    # All subsequent operations use the actual read, withdrawal and write APIs.
    [(position, _, columns, scope, headings)] = [
        ask for ask in import_queue.plan(case, view["import_id"], view)[0] if ask[1][2] == "C3"]
    asked = import_columns.material("direction", columns)
    first = {tag: Choice("C3", 0.9) for tag in gates.FIRST}
    gate = gates.first_agreement(first, threshold=import_columns.THRESHOLD, abstain=("NONE",))
    vote = review.with_review(None, Decision(gate, first, asked.counts, asked.sha256),
                              asked.text, asked.question, asked.options, threshold=import_columns.THRESHOLD,
                              abstain=("NONE",), agree=import_agreement.opened("direction"),
                              active=lambda: import_queue._live(case, view["import_id"], scope["preview_revision"]))
    unanimous = gates.unanimous(first, gate, vote.review, abstain=("NONE",))
    reason = import_agreement.refusal("direction", (unanimous.passed, unanimous.reason), headings[3],
                                      columns[2].values, decision["header_sha256"], 3)
    historical = {
        **decision, "admission": "confirm_required" if reason else "auto",
        "agreement": {"admitted": not reason, "reason": reason},
        "proof": {"kind": "none" if reason else "three_vote_agreement"},
        "first": [{**item, "choice": "C3"} for item in decision["first"]],
        "review": None if vote.review is None else {"model": review.RECHECK, "choice": vote.review},
        "material_sha256": asked.sha256, "material_counts": {**asked.counts, "sampled_rows": scope["sample_rows"]},
        "gate": {"threshold": str(import_columns.THRESHOLD), "threshold_basis": "bank_bill_template_split_holdout"}}
    historical.pop("position")
    historical.pop("status")
    db.x("update import_column_decisions set position=?, decision_json=? where import_id=? and position=?",
         [position.rsplit(":", 1)[0] + ":direction", json.dumps(historical), view["import_id"], position])
    [decision] = [item for item in staged(client, case, view).raise_for_status().json()["decisions"]
                  if item["field"] == "direction"]
    return view, decision


def session_request(view):
    return json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                               [view["import_id"]])[0]["request_json"])


def test_three_agreeing_votes_enter_without_the_user_and_wait_for_the_import(client, make_case, models, reviewer):
    case = make_case()
    view, decision = agreed(client, case, models[1])
    assert reviewer["asked"] == 1
    assert (decision["admission"], decision["proof"], decision["agreement"]) == (
        "auto", {"kind": "three_vote_agreement"}, {"admitted": True, "reason": None})
    second = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"]}]).raise_for_status().json()
    assert direction_evidence(second) == [(3, "model_agreed")]
    # Read in, but the import still waits for the user.
    assert second["automatic"] is False and second["table_summary"]["accepted"] == 3
    [entry] = session_request(view)["_column_decision_v1"]["decisions"]
    assert (entry["basis"], entry["model_suggested"], entry["proof_kind"]) == ("model_agreed", False,
                                                                              "three_vote_agreement")
    # Only the user's confirmation is remembered.
    assert import_column_decision.memory() == []
    job = complete(client, case, second, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    stored = db.q_raw("select result_json from import_sessions where import_id=?", [view["import_id"]])[0]
    [used] = json.loads(stored["result_json"])["model_mapping"]
    assert (used["basis"], used["model_suggested"], used["proof_kind"]) == ("model_agreed", False, "three_vote_agreement")


def test_a_review_that_differs_or_cannot_serve_leaves_a_suggestion(client, make_case, models, reviewer):
    for said, reason in (("C2", "review_disagree"), ("NONE", "review_abstained"), (None, "review_invalid")):
        reviewer["choice"] = said
        case = make_case(f"Synthetic {reason}")
        view, decision = agreed(client, case, models[1])
        # Never a failure: the agreeing first answers stay a suggestion.
        assert decision["admission"] == "confirm_required" and decision["proof"] == {"kind": "none"}
        assert decision["agreement"] == {"admitted": False, "reason": reason}
        refused = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"]}])
        assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_unproven"


def test_a_field_not_opened_is_not_reviewed_and_stays_a_suggestion(client, make_case, models, reviewer, monkeypatch):
    monkeypatch.setattr(import_agreement, "AUTO_FIELDS", {})
    case = make_case()
    _view, decision = agreed(client, case, models[1])
    assert reviewer["asked"] == 0
    assert decision["admission"] == "confirm_required"
    assert decision["agreement"] == {"admitted": False, "reason": "field_not_measured"}


def test_closing_the_field_after_staging_takes_the_adoption_back(client, make_case, models, reviewer, monkeypatch):
    case = make_case()
    view, decision = agreed(client, case, models[1])
    monkeypatch.setattr(import_agreement, "AUTO_FIELDS", {})
    [now] = [item for item in staged(client, case, view).json()["decisions"] if item["field"] == "direction"]
    assert now["admission"] == "confirm_required" and now["agreement"]["reason"] == "field_not_measured"
    refused = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"]}])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_unproven"


def test_a_withdrawn_column_is_only_suggested_again(client, make_case, models, reviewer):
    case = make_case()
    view, decision = agreed(client, case, models[1])
    second = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"]}]).raise_for_status().json()
    assert direction_evidence(second) == [(3, "model_agreed")]
    third = repreview(client, case, second, column_decisions=[
        {"receipt_id": decision["position"], "rejected_by_user": True}]).raise_for_status().json()
    assert direction_evidence(third) == []
    [gone] = [item for item in staged(client, case, third).json()["decisions"] if item["field"] == "direction"]
    assert gone["status"] == "rejected" and gone["position"] == decision["position"]
    assert "_column_decision_v1" in session_request(view)
    # Withdrawn before it was read in: the suggestion of the same preview is not adopted again.
    case2 = make_case("Synthetic before")
    view2, decision2 = agreed(client, case2, models[1])
    assert decision2["admission"] == "confirm_required" and decision2["agreement"]["reason"] == "withdrawn_before"
    refused = repreview(client, case2, view2, column_decisions=[{"receipt_id": decision2["position"]}])
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_unproven"
    # The user can still confirm it, as their own choice.
    confirmed = repreview(client, case2, view2, column_decisions=[
        {"receipt_id": decision2["position"], "confirmed_by_user": True}]).raise_for_status().json()
    assert direction_evidence(confirmed) == [(3, "manual_override")]


def test_an_agreed_suggestion_can_be_withdrawn_before_it_is_read_in(client, make_case, models, reviewer):
    case = make_case()
    view, decision = agreed(client, case, models[1])
    second = repreview(client, case, view, column_decisions=[
        {"receipt_id": decision["position"], "rejected_by_user": True}]).raise_for_status().json()
    assert direction_evidence(second) == []
    [entry] = session_request(view)["_column_decision_v1"]["rejected"]
    assert entry["receipt_id"] == decision["position"]
    assert import_agreement.withdrawn(decision["header_sha256"], "direction", 3)


def test_only_an_agreed_column_can_be_withdrawn(client, make_case, models, reviewer, monkeypatch):
    monkeypatch.setattr(import_agreement, "AUTO_FIELDS", {})
    case = make_case()
    view, decision = agreed(client, case, models[1])
    for extra in ({"rejected_by_user": True}, {"rejected_by_user": True, "confirmed_by_user": True}):
        refused = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"], **extra}])
        assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_invalid"


def test_combined_or_misshapen_columns_are_never_adopted_without_the_user():
    refusal = import_agreement.shape_refusal
    assert refusal("counter_name", "对方账号及户名", ["6222000011112222 张三"]) == "combined_column"
    assert refusal("counter_name", "对方信息", ["6222000011112222张三", "李四"]) == "combined_column"
    assert refusal("counter_account", "交易对手", ["6222000011112222/张三"]) == "combined_column"
    assert refusal("counter_name", "对方户名", ["6222000011112222", "6222000011113333", "王五"]) == "column_shape"
    assert refusal("counter_account", "对方账户", ["张三", "李四", "6222000011112222"]) == "column_shape"
    assert refusal("direction", "标记", ["收", "转账"]) == "column_shape"
    assert refusal("direction", "标记", [None, ""]) == "column_shape"
    assert refusal("direction", "标记", ["收", "付", "借"]) is None
    assert refusal("counter_name", "对方账户名称", ["张三", "某某有限公司"]) is None
    assert refusal("counter_account", "对端账号", ["6222000011112222", "SYN-B"]) is None


def test_an_account_or_name_answer_must_have_the_shape_of_its_field_over_five_written_rows():
    shape = import_agreement.field_shape
    distinct = [f"62220000111{n:05d}" for n in range(20)]
    one = ["6222000011112222"] * 20
    names = [f"某{chr(0x4e00 + n)}" for n in range(20)]
    # Five written rows at least; blanks do not count.
    assert shape("counter_account", distinct[:4] + ["", None, "  "]) == "too_few"
    assert shape("counter_account", distinct[:5]) == "fits"
    # Own account: digits only (full-width too) and a few distinct values; counterparty: many.
    assert shape("self_account", one) == "fits"
    assert shape("self_account", ["６２２２０００"] * 20) == "fits"
    assert shape("self_account", distinct) == "misfits"
    assert shape("counter_account", one) == "misfits"
    assert shape("counter_account", distinct) == "fits"
    # 95% digits only: one mixed cell in twenty passes, two do not.
    assert shape("counter_account", distinct[:19] + ["SYN-B"]) == "fits"
    assert shape("counter_account", distinct[:18] + ["SYN-B", "张三"]) == "misfits"
    # Names: at most 5% of rows carry a digit.
    assert shape("self_name", ["甲公司"] * 20) == "fits"
    assert shape("self_name", names) == "misfits"
    assert shape("counter_name", names) == "fits"
    assert shape("counter_name", names[:19] + ["6222000011112222"]) == "fits"
    assert shape("counter_name", names[:18] + ["6222000011112222", "账户2"]) == "misfits"
    assert shape("counter_name", ["甲公司"] * 20) == "misfits"
    # Full-width and padded copies of one value are one value.
    assert shape("self_account", ["111", "１１１", " 111", "111　", "222", "333"]) == "fits"
    # Distinct at most max(3, 5%): three own accounts in a short column still fit.
    assert shape("self_account", ["111", "222", "333", "111", "222"]) == "fits"
    assert shape("self_account", ["111", "222", "333", "444", "111"]) == "misfits"


def test_two_votes_of_three_never_make_a_column_unanimous():
    first = {"d1-2b": Choice("C3", 0.9), "d3-nano": Choice("C3", 0.95)}
    gate = gates.first_agreement(first, threshold=0.75, abstain=("NONE",))
    assert gates.unanimous(first, gate, "C3", abstain=("NONE",)) == (True, "C3", None)
    split = {"d1-2b": Choice("C3", 0.9), "d3-nano": Choice("C2", 0.95)}
    split_gate = gates.first_agreement(split, threshold=0.75, abstain=("NONE",))
    assert gates.review_vote(split, "C3", threshold=0.75, abstain=("NONE",)).passed
    assert not gates.unanimous(split, split_gate, "C3", abstain=("NONE",)).passed


def test_a_program_update_never_replays_an_agreed_choice():
    session = {"surface": "v1", "filename": "synthetic.csv"}
    entry = {"member_path": "table.csv", "header_row": 1, "field": "direction", "column": 3}
    agreed_request = {import_column_decision.KEY: {"decisions": [{**entry, "basis": "model_agreed"}]}}
    assert not imports._fresh_upload_reproduces(session, {"mode": "B", **agreed_request})


def test_remapping_an_agreed_column_withdraws_it_for_the_same_heading_row(client, make_case, models, reviewer):
    case = make_case()
    view, decision = agreed(client, case, models[1])
    second = repreview(client, case, view, column_decisions=[{"receipt_id": decision["position"]}]).raise_for_status().json()
    mapping = {field: column for field, column in second["mapping"].items() if field != "direction"}
    client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview",
                json={"mode": second["mode"], "mapping": mapping,
                      "ready_revision": second["ready_evidence"]["revision"]}).raise_for_status()
    other = make_case("Synthetic again")
    _view, again = agreed(client, other, models[1])
    assert again["admission"] == "confirm_required" and again["agreement"]["reason"] == "withdrawn_before"


def test_a_field_opens_only_with_a_clean_measurement_of_the_current_material(monkeypatch):
    for entry in ({**MEASURED, "material": import_columns.COLUMN_VERSION},
                  {**MEASURED, "wrong": 1}, {**MEASURED, "questions": 0}, {**MEASURED, "material": "old"},
                  {k: v for k, v in MEASURED.items() if k != "questions"}):
        monkeypatch.setattr(import_agreement, "AUTO_FIELDS", {"direction": entry})
        assert not import_agreement.opened("direction") and import_agreement.switch() == "none"
    monkeypatch.setattr(import_agreement, "AUTO_FIELDS", {field: MEASURED for field in (
        "self_card", "direction", "self_account", "counter_name")})
    # A wrong direction or own account makes the whole source wrong, and account and
    # name answers are only a prefill: only a program proof opens them.
    assert not any(import_agreement.opened(field) for field in ("self_card", *import_columns.FIELDS))
    assert import_agreement.switch() == "none"
    monkeypatch.setattr(import_agreement, "NEVER_BY_VOTES", frozenset())
    assert [import_agreement.opened(field) for field in ("self_card", "direction", "counter_name")] == [
        False, True, True]


def test_no_field_is_opened_in_this_build():
    assert not any(import_agreement.opened(field) for field in import_columns.FIELDS)
