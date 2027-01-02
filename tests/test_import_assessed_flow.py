"""An assessed column use from two first answers to the ledger and back. Synthetic originals, stub models.

The calibration entries here exist only inside these tests; the product table stays empty."""
from contextlib import contextmanager
import json

import pytest

from app import db
from app.services import import_column_decision
from app.services.decisions import calibration, evidence_import, import_agreement, import_assessed, import_queue, review
from test_automatic_table_import import preview
from test_decisions_import_queue import asked_column, attempts, models, staged  # noqa: F401
from test_decisions_review import runtime  # noqa: F401
from test_folder_evidence import complete
from test_import_column_decision import repreview

LEDGER = ("交易时间,本方账号,对方账号,对方户名,标记,交易金额,余额\n"
          "2026-01-01 10:01:00,SYN-A,SYN-B,合成乙,借,10.00,90.00\n"
          "2026-01-01 10:02:00,SYN-A,SYN-C,合成丙,贷,30.00,120.00\n"
          "2026-01-01 10:03:00,SYN-A,SYN-B,合成乙,借,5.50,114.50\n").encode()
PATH = "direction__chain_closed"


@pytest.fixture(autouse=True)
def short_tables(monkeypatch):
    # Three rows show the whole way; the length a direction needs is held in test_import_assessed.py.
    monkeypatch.setattr(import_assessed, "_DIRECTION_STEPS", 1)


@pytest.fixture
def calibrated(monkeypatch, client, models):
    """Both first models name the direction column; its unit carries a synthetic entry."""
    models[1]["answer"] = lambda _role, text: ("direction", 0.95) if asked_column(text) == "C5" else ("NONE", 0.99)

    def install(**changes):
        entry = calibration.Entry(**{
            "domain": "import", "claim": import_assessed.CLAIM, "path": PATH,
            "question": import_assessed.question(False),
            "model": calibration.model_revision(client.app.state.model_runtime, review.REVIEW_VERSION),
            "first_threshold": 0.8, "review_threshold": None, "holdout_adopted": 300, "holdout_errors": 0,
            "set_sha256": "0" * 64, **changes})
        monkeypatch.setattr(calibration, "ENTRIES", (entry,))
        return entry
    install()
    return install


def _offer(client, case, view):
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (decision["field"], decision["column"]) == ("direction", 5)
    return decision


def _submit(client, case, view, decision, **options):
    return repreview(client, case, view, column_decisions=[
        {"receipt_id": decision["position"], "confirmed_by_user": False, **options}])


def test_the_product_table_has_no_entry_and_nothing_is_adopted(client, make_case, models):
    assert calibration.ENTRIES == ()
    models[1]["answer"] = lambda _role, text: ("direction", 0.95) if asked_column(text) == "C5" else ("NONE", 0.99)
    case = make_case()
    view = preview(client, case, LEDGER)
    decision = _offer(client, case, view)
    assert (decision["admission"], decision["proof"]) == ("confirm_required", {"kind": "none"})
    assert decision["agreement"] == {"admitted": False, "reason": "first_vote_unmeasured"}
    [row] = db.q_raw("select counts_json from model_attempts where outcome='suggested'")
    counts = json.loads(row["counts_json"])
    # The whole-column check ran and held all the same: only the calibration is missing.
    assert (counts["claim_supported"], counts["claim_rivals"], counts["claim_excluded"]) == (1, 6, 6)
    assert _submit(client, case, view, decision).status_code == 422


def test_an_assessed_column_is_written_read_back_after_a_cold_start_and_withdrawn(
        client, database, make_case, calibrated):
    case = make_case()
    view = preview(client, case, LEDGER)
    decision = _offer(client, case, view)
    assert decision["admission"] == "auto" and decision["agreement"] == {"admitted": True, "reason": None}
    proof = decision["proof"]
    assert (proof["kind"], proof["level"], proof["claim"], proof["path"]) == (
        "assessed_column", "assessed", import_assessed.CLAIM, PATH)
    assert "SYN-" not in json.dumps(decision) and "合成" not in json.dumps(decision, ensure_ascii=False)
    ready = _submit(client, case, view, decision).raise_for_status().json()
    assert not db.q_raw("select 1 from flows") and not import_column_decision.memory()
    job = complete(client, case, ready, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    [used] = job["result"]["model_mapping"]
    assert (used["field"], used["column"], used["basis"], used["proof_kind"], used["model_suggested"]) == (
        "direction", 5, "model_verified", "assessed_column", False)
    with database._lock:
        database._con.close()
        database._con = None
    base = f"/api/v1/cases/{case}"
    rows = client.get(base + "/flows?granularity=observations").raise_for_status().json()["items"]
    assert sorted((r["trade_time"], r["payer_account"], r["payee_account"], r["amount"], r["balance"]) for r in rows) == [
        ("2026-01-01 10:01:00", "SYN-A", "SYN-B", "10.00", "90.00"),
        ("2026-01-01 10:02:00", "SYN-C", "SYN-A", "30.00", "120.00"),
        ("2026-01-01 10:03:00", "SYN-A", "SYN-B", "5.50", "114.50")]
    read = client.get(base + f"/imports/{view['import_id']}/review",
                      params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
    assert [[c["value"] for c in r["original"]] for r in read] == [
        line.split(",") for line in LEDGER.decode().splitlines()[1:]]
    assert all(r["original"][4]["fields"] == ["direction"] for r in read)
    client.delete(base + f"/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert client.get(base + "/flows").json()["total"] == 0


def test_the_user_takes_an_assessed_column_back_and_it_is_only_suggested_again(client, make_case, calibrated):
    case = make_case()
    view = preview(client, case, LEDGER)
    decision = _offer(client, case, view)
    ready = _submit(client, case, view, decision).raise_for_status().json()
    back = repreview(client, case, ready, column_decisions=[
        {"receipt_id": decision["position"], "rejected_by_user": True}]).raise_for_status().json()
    assert "direction" not in back["mapping"]
    assert import_agreement.withdrawn(decision["header_sha256"], "direction", 5)
    other = make_case("Synthetic again")
    again = _offer(client, other, preview(client, other, LEDGER))
    assert again["admission"] == "confirm_required"


@pytest.mark.parametrize("changes, reason", [
    ({"first_threshold": 0.96}, "confidence_below_gate"),
    ({"path": "direction__whole_column"}, "first_vote_unmeasured"),
    ({"question": "another"}, "first_vote_unmeasured"), ({"model": "another"}, "first_vote_unmeasured")])
def test_only_exactly_the_calibrated_unit_opens_the_write(client, make_case, calibrated, changes, reason):
    calibrated(**changes)
    case = make_case()
    decision = _offer(client, case, preview(client, case, LEDGER))
    assert (decision["admission"], decision["agreement"]["reason"]) == ("confirm_required", reason)


def test_a_wrong_agreement_is_refused_by_the_balance(client, make_case, calibrated):
    case = make_case()
    view = preview(client, case, LEDGER.replace("贷".encode(), "借".encode()))
    assert import_queue.settle(client.app, 10)
    assert staged(client, case, view).raise_for_status().json()["decisions"] == []
    assert attempts(case)["c5"] == ("undecided", "direction_balance_conflict")


def test_one_more_open_competitor_keeps_the_choice_a_suggestion(client, make_case, calibrated):
    lines = LEDGER.decode().splitlines()
    data = "\n".join([lines[0] + ",另标", lines[1] + ",借", lines[2] + ",贷", lines[3] + ",借"]).encode() + b"\n"
    case = make_case()
    decision = _offer(client, case, preview(client, case, data))
    assert (decision["admission"], decision["agreement"]["reason"]) == ("confirm_required", import_assessed.RIVAL)


@pytest.mark.parametrize("stage", ["frozen", "commit"])
def test_a_calibration_withdrawn_in_between_refuses_the_write(client, make_case, calibrated, monkeypatch, stage):
    case = make_case()
    view = preview(client, case, LEDGER)
    decision = _offer(client, case, view)
    if stage == "frozen":
        monkeypatch.setattr(calibration, "ENTRIES", ())
        assert _submit(client, case, view, decision).status_code == 422
    else:
        ready = _submit(client, case, view, decision).raise_for_status().json()
        monkeypatch.setattr(calibration, "ENTRIES", ())
        response = client.post(f"/api/v1/cases/{case}/imports/{ready['import_id']}/commit", json={
            "mode": ready["mode"], "mapping": ready["mapping"], "ready_revision": ready["ready_evidence"]["revision"]})
        if response.status_code < 400:
            from test_api_v1 import poll
            assert poll(client, case, ready["import_id"])["stage"] == "error"
    assert not db.q_raw("select 1 from flows")


def test_a_changed_competition_refuses_the_freeze(client, make_case, calibrated, monkeypatch):
    case = make_case()
    view = preview(client, case, LEDGER)
    decision = _offer(client, case, view)
    real = import_assessed.verify
    monkeypatch.setattr(import_assessed, "verify", lambda *args: real(*args)._replace(scope_digest="1" * 64))
    assert _submit(client, case, view, decision).status_code == 422


def _late(client, case, view, decision, **options):
    return client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply", json={
        "ready_revision": view["ready_evidence"]["revision"],
        "column_decisions": [{"receipt_id": decision["position"], "confirmed_by_user": False}], **options})


def test_a_late_assessed_answer_replaces_the_batch_once_and_can_be_withdrawn(client, make_case, calibrated):
    from test_api_v1 import poll
    from test_import_column_apply import active_sources

    case = make_case()
    view = preview(client, case, LEDGER)
    decision = _offer(client, case, view)
    # The rule result went in first; one row waited for the direction.
    assert complete(client, case, view, ready=True)["result"]["ok"] == 2
    result = _late(client, case, view, decision).raise_for_status().json()
    assert result["committed"] is True and result["changed"] == []
    job = poll(client, case, result["import_id"])
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    assert active_sources(case) == [result["import_id"]]
    base = f"/api/v1/cases/{case}"
    assert client.get(base + "/flows?granularity=observations").json()["total"] == 3
    assert _late(client, case, view, decision).status_code in (404, 409)
    client.delete(base + f"/sources/{result['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert client.get(base + "/flows").json()["total"] == 0 and active_sources(case) == []


def test_a_late_answer_without_a_live_unit_leaves_the_batch_alone(client, make_case, calibrated, monkeypatch):
    from test_import_column_apply import active_sources, sessions

    case = make_case()
    view = preview(client, case, LEDGER)
    decision = _offer(client, case, view)
    complete(client, case, view, ready=True)
    monkeypatch.setattr(calibration, "ENTRIES", ())
    assert _late(client, case, view, decision).status_code == 422
    assert active_sources(case) == [view["import_id"]] and sessions(case) == 1


def test_an_import_with_a_column_the_user_confirmed_is_not_replaced_without_them(
        client, make_case, calibrated, monkeypatch):
    from app.services import import_column_decision
    from test_import_column_apply import active_sources, sessions

    case = make_case()
    view = preview(client, case, LEDGER)
    decision = _offer(client, case, view)
    complete(client, case, view, ready=True)
    monkeypatch.setattr(import_column_decision, "frozen", lambda _request: [
        {"basis": import_column_decision.CONFIRMED, "field": "summary"}])
    refused = _late(client, case, view, decision)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "column_apply_needs_review"
    assert active_sources(case) == [view["import_id"]] and sessions(case) == 1


def test_the_user_can_confirm_an_assessed_choice_as_their_own(client, make_case, calibrated):
    case = make_case()
    view = preview(client, case, LEDGER)
    decision = _offer(client, case, view)
    ready = _submit(client, case, view, decision, confirmed_by_user=True).raise_for_status().json()
    [used] = complete(client, case, ready, ready=True)["result"]["model_mapping"]
    assert (used["basis"], used["model_suggested"]) == ("manual_override", True)


# The third column is the direction here, as the review stub reads it.
REVIEWED = ("交易时间,交易金额,标记,账号,对方,余额\n"
            "2026-01-01 10:01:00,10.00,借,SYN-A,SYN-B,90.00\n"
            "2026-01-01 10:02:00,30.00,贷,SYN-A,SYN-C,120.00\n"
            "2026-01-01 10:03:00,5.50,借,SYN-A,SYN-B,114.50\n").encode()


@pytest.mark.parametrize("confidence, threshold, tools, cited, admission", [
    (0.97, 0.95, True, ["BALANCE"], "auto"), (0.90, 0.95, True, ["BALANCE"], None), (0.97, None, True, ["BALANCE"], None),
    (0.97, 0.95, False, ["BALANCE"], None),
    # An answer that names a line which does not speak for it stands on nothing, however sure it is.
    (0.97, 0.95, True, ["BALANCE", "DAYS"], None),
    (0.97, 0.95, True, ["HEADING", "BALANCE"], "auto"), (0.97, 0.95, True, ["HEADING"], None)])
def test_a_reviewed_answer_stands_only_past_the_units_review_threshold_with_the_column_read(
        client, make_case, monkeypatch, runtime, confidence, threshold, tools, cited, admission):
    from app.services import official_review_wire as wire
    from test_decisions_review import Answers
    from test_official_review_tools import agent_review, calls

    class Reviewer(Answers):
        def review_counterparty(self, prompt, offers, read, fresh, binding, *, tool_budget=None, answer_schema=None,
                                tools=(), thinking=False, reasoning=None):
            if not tools:
                return {"choice": "direction"}
            looks = [calls("column_profile", {"column": 3})] if self.looks else []
            return agent_review(self, [*looks, calls(wire.SUBMIT, {"answer": "direction", "basis": cited, **(
                {"confidence": confidence} if threshold else {})}, "c9")], prompt, offers, read, fresh, binding,
                tools=tools, answer_schema=answer_schema, thinking=thinking)

    provider = Reviewer({"d1-2b": ("direction", .9), "d3-nano": ("NEW", .9)}, None)
    provider.looks = tools
    runtime(provider)
    model = calibration.model_revision(client.app.state.model_runtime, review.REVIEW_VERSION)
    assert model is not None
    monkeypatch.setattr(calibration, "ENTRIES", (calibration.Entry(
        "import", import_assessed.CLAIM, PATH, import_assessed.question(False), model, 0.9, threshold, 300, 0, "0" * 64),))
    case = make_case()
    view = preview(client, case, REVIEWED)
    assert import_queue.settle(client.app, 20)
    found = [d["admission"] for d in staged(client, case, view).raise_for_status().json()["decisions"]]
    assert found == ([admission] if admission else [])
    if admission:
        [decision] = staged(client, case, view).json()["decisions"]
        ready = _submit(client, case, view, decision).raise_for_status().json()
        assert complete(client, case, ready, ready=True)["result"]["ok"] == 3


@pytest.mark.parametrize("first, last, found", [
    # Given back for the reading it lacked: a basis first named after that is an offer at most, the same one stands.
    (("direction", ["HEADING"]), ["HEADING", "BALANCE"], []), (("direction", ["BALANCE"]), ["BALANCE"], ["auto"]),
    (("NONE", ["HEADING", "BALANCE"]), ["HEADING", "BALANCE"], [])])
def test_a_basis_named_only_after_the_reading_it_was_sent_back_for_is_not_adopted(client, make_case, monkeypatch, runtime, first, last, found):
    from app.services import official_review_wire as wire
    from test_decisions_review import Answers
    from test_official_review_submit import _mixed_turn
    from test_official_review_tools import agent_review, calls

    class Reviewer(Answers):
        def review_counterparty(self, prompt, offers, read, fresh, binding, *, tool_budget=None, answer_schema=None,
                                tools=(), thinking=False, reasoning=None):
            if not tools:
                return {"choice": "direction"}
            said = lambda answer, basis: {"answer": answer, "basis": basis, "confidence": .97}
            return agent_review(self, [_mixed_turn(arguments=said(*first), call_id="c1"), calls("column_cell", {"column": 3, "row": 5}, "c2"),
                                       calls(wire.SUBMIT, said("direction", last), "c3")], prompt, offers, read, fresh, binding,
                                tools=tools, answer_schema=answer_schema, thinking=thinking)

    provider = Reviewer({"d1-2b": ("direction", .9), "d3-nano": ("NEW", .9)}, None)
    runtime(provider)
    model = calibration.model_revision(client.app.state.model_runtime, review.REVIEW_VERSION)
    monkeypatch.setattr(calibration, "ENTRIES", (calibration.Entry(
        "import", import_assessed.CLAIM, PATH, import_assessed.question(False), model, 0.9, 0.95, 300, 0, "0" * 64),))
    case = make_case()
    # The fourth row: the question shows the first three, and only a cell read beside them is an original read.
    view = preview(client, case, REVIEWED + "2026-01-01 10:04:00,4.50,借,SYN-A,SYN-C,110.00\n".encode())
    assert import_queue.settle(client.app, 20)
    assert provider.official_review_receipt["verdict_handed_back"] == ["read_first"]
    assert [one["admission"] for one in staged(client, case, view).raise_for_status().json()["decisions"]] == found


@pytest.mark.parametrize("said, look, admission, outcome", [
    # A mistake the two judges share, however sure they are: the review finds the direction and it is written.
    ("NEW", "direction", "auto", None), ("NONE", "direction", "auto", None),
    ("NEW", "NEW", None, ("undecided", "new_column_suggested")),
    ("NEW", "NONE", None, ("undecided", "review_abstained")), ("NONE", "NONE", None, ("undecided", "review_abstained"))])
def test_sure_judges_who_name_no_field_are_always_reviewed(
        client, make_case, monkeypatch, runtime, said, look, admission, outcome):
    from app.services import official_review_wire as wire
    from test_decisions_import_queue import attempts
    from test_decisions_review import Answers
    from test_official_review_tools import agent_review, calls

    class Reviewer(Answers):
        def review_counterparty(self, prompt, offers, read, fresh, binding, *, tool_budget=None, answer_schema=None,
                                tools=(), thinking=False, reasoning=None):
            if not tools:
                return {"choice": look}
            answer = {"answer": look, "basis": ["BALANCE" if look == "direction" else "HEADING"], "confidence": 0.97}
            return agent_review(self, [calls("column_profile", {"column": 3}), calls(wire.SUBMIT, answer, "c9")],
                                prompt, offers, read, fresh, binding, tools=tools, answer_schema=answer_schema, thinking=thinking)

    runtime(Reviewer({"d1-2b": (said, .99), "d3-nano": (said, .99)}, None))
    model = calibration.model_revision(client.app.state.model_runtime, review.REVIEW_VERSION)
    monkeypatch.setattr(calibration, "ENTRIES", (calibration.Entry(
        "import", import_assessed.CLAIM, PATH, import_assessed.question(False), model, 0.9, 0.95, 300, 0, "0" * 64),))
    case = make_case()
    view = preview(client, case, REVIEWED)
    assert import_queue.settle(client.app, 20)
    found = [d["admission"] for d in staged(client, case, view).raise_for_status().json()["decisions"]]
    assert found == ([admission] if admission else [])
    if outcome:
        assert attempts(case)["c3"] == outcome


@pytest.mark.parametrize("said, reason", [("NEW", "new_column_suggested"), ("NONE", "first_abstained")])
@pytest.mark.parametrize("fails", ["review", "table"])
def test_a_review_beyond_the_judges_that_does_not_end_leaves_their_answer(client, make_case, monkeypatch, runtime, said, reason, fails):
    from test_decisions_import_queue import attempts
    from test_decisions_review import Answers

    asked = []

    class Reviewer(Answers):
        def review_counterparty(self, *_args, **_named):
            asked.append(1)
            raise TimeoutError

    runtime(Reviewer({"d1-2b": (said, .99), "d3-nano": (said, .99)}, None))
    if fails == "table":  # past the evidence read's limit: it can never be read whole
        monkeypatch.setattr(evidence_import, "MAX_CELLS", 1)
    case = make_case()
    view = preview(client, case, REVIEWED)
    assert import_queue.settle(client.app, 20)
    assert not staged(client, case, view).raise_for_status().json()["decisions"]
    assert attempts(case)["c3"] == ("undecided", reason)
    [row] = db.q_raw("select counts_json from model_attempts where case_id=? and position like '%c3'", [case])
    assert json.loads(row["counts_json"]).get("review_pending", 0) == bool(asked) == (fails == "review")


@pytest.mark.parametrize("ends, outcome, pending", [
    ("investigation_timeout", ("undecided", "new_column_suggested"), 1),
    ("investigation_tool_failed", ("undecided", "new_column_suggested"), 1),
    ("input_over_budget", ("undecided", "new_column_suggested"), 1),
    # The model's own refused answer is the review's end.
    ("investigation_reply_invalid", ("undecided", "investigation_reply_invalid"), 0),
    ("stale", None, 0)])
def test_how_a_review_beyond_the_judges_ended_decides_whether_their_answer_stays(client, make_case, monkeypatch, runtime, ends, outcome, pending):
    from app.services.decisions import investigate
    from test_decisions_import_queue import attempts
    from test_decisions_review import Answers

    runtime(Answers({"d1-2b": ("NEW", .99), "d3-nano": ("NEW", .99)}, {"choice": "NONE"}))
    monkeypatch.setattr(investigate, "agent", lambda *_args, **_named: investigate.AgentResult(None, ends))
    case = make_case()
    preview(client, case, REVIEWED)
    import_queue.settle(client.app, 20)
    if outcome is None:
        assert attempts(case).get("c3", ("stale", None))[0] == "stale"
        return
    assert attempts(case)["c3"] == outcome
    [row] = db.q_raw("select counts_json from model_attempts where case_id=? and position like '%c3'", [case])
    assert json.loads(row["counts_json"]).get("review_pending", 0) == pending


@pytest.mark.parametrize("confidences, admission", [((.95,), "auto"), ((.3,), "confirm_required"),
                                                    ((.95, .3), "confirm_required")])
def test_a_question_asked_again_keeps_nothing_an_earlier_review_passed(
        client, make_case, monkeypatch, runtime, confidences, admission):
    """The case's sources change after a first review passed the threshold; the one that counts does not."""
    from app.services.decisions import queue
    from app.services import official_review_wire as wire
    from test_decisions_review import Answers
    from test_official_review_tools import agent_review, calls

    reviews = []

    class Reviewer(Answers):
        def review_counterparty(self, prompt, offers, read, fresh, binding, *, tool_budget=None, answer_schema=None,
                                tools=(), thinking=False, reasoning=None):
            if not tools:
                return {"choice": "direction"}
            reviews.append(confidences[len(reviews)])
            return agent_review(self, [calls("column_profile", {"column": 3}), calls(wire.SUBMIT, {
                "answer": "direction", "confidence": reviews[-1], "basis": ["BALANCE"]}, "c9")], prompt, offers, read, fresh, binding,
                tools=tools, answer_schema=answer_schema, thinking=thinking)

    runtime(Reviewer({"d1-2b": ("direction", .9), "d3-nano": ("direction", .6)}, None))
    host = client.app.state.model_runtime
    monkeypatch.setattr(calibration, "ENTRIES", (calibration.Entry(
        "import", import_assessed.CLAIM, PATH, import_assessed.question(False),
        calibration.model_revision(host, review.REVIEW_VERSION), .9, .8, 300, 0, "0" * 64),))
    lease = host.lease

    @contextmanager
    def both(_roles):      # asked again from the review on, the stand-in still answers for every model
        with lease(("d1-2b", "d3-nano")) as provider:
            yield provider

    monkeypatch.setattr(host, "lease", both)
    case, trial = make_case(), import_assessed.trial

    def changed_after(*args):
        found = trial(*args)
        if len(confidences) == 2 and len(reviews) == 1:
            queue.source_changed(case)
        return found

    monkeypatch.setattr(import_assessed, "trial", changed_after)
    view = preview(client, case, REVIEWED)
    assert import_queue.settle(client.app, 20)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert tuple(reviews) == confidences and decision["admission"] == admission


def test_two_columns_named_for_one_use_are_both_held_back(client, make_case, calibrated, models):
    lines = LEDGER.decode().splitlines()
    # The second column is no marker of this posting to the program, but both models say so of both.
    data = "\n".join([lines[0] + ",收付", *(line + f",{i % 2}" for i, line in enumerate(lines[1:]))]).encode() + b"\n"
    case = make_case()
    view = preview(client, case, data)
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert decision["admission"] == "auto"
    other = {**json.loads(db.q_raw("select decision_json from import_column_decisions")[0]["decision_json"]), "column": 8}
    revision = other["scope"]["preview_revision"]
    import_queue._stage(case, view["import_id"], revision, decision["position"].rsplit(":", 1)[0] + ":c8", other)
    shown = {d["column"]: d for d in staged(client, case, view).raise_for_status().json()["decisions"]}
    assert (shown[5]["admission"], shown[5]["agreement"]["reason"]) == ("confirm_required", import_column_decision.TWICE)
    assert _submit(client, case, view, decision).status_code == 422
    # The user may still take it.
    _submit(client, case, view, decision, confirmed_by_user=True).raise_for_status()


@pytest.mark.parametrize("said", ["NEW", "NONE"])
@pytest.mark.parametrize("explicit", [False, True])
def test_unserved_review_can_retry_without_replacing_a_visible_offer(
        client, make_case, monkeypatch, runtime, said, explicit):
    """A provisional no-field answer creates no receipt. A completed review may later create one."""
    from app.services import official_review_wire as wire
    from test_decisions_review import Answers
    from test_official_review_tools import agent_review, calls

    class Retry(Answers):
        waiting = True

        def review_counterparty(self, prompt, offers, read, fresh, binding, *, tool_budget=None, answer_schema=None,
                                tools=(), thinking=False, reasoning=None):
            if self.waiting:
                raise TimeoutError
            if not tools:
                return {"choice": "direction"}
            decision = {"answer": "direction", "basis": ["BALANCE"], "confidence": .97}
            return agent_review(self, [calls("column_profile", {"column": 3}), calls(wire.SUBMIT, decision, "c9")],
                                prompt, offers, read, fresh, binding, tools=tools, answer_schema=answer_schema,
                                thinking=thinking)

    provider = Retry({"d1-2b": (said, .99), "d3-nano": (said, .99)}, None)
    runtime(provider)
    model = calibration.model_revision(client.app.state.model_runtime, review.REVIEW_VERSION)
    monkeypatch.setattr(calibration, "ENTRIES", (calibration.Entry(
        "import", import_assessed.CLAIM, PATH, import_assessed.question(False), model, .9, .95, 300, 0, "0" * 64),))
    case = make_case()
    source = REVIEWED.replace("账号,对方,".encode(), "本方账号,对方账号,".encode()) if explicit else REVIEWED
    view = preview(client, case, source)
    assert import_queue.settle(client.app, 20)
    assert not staged(client, case, view).raise_for_status().json()["decisions"]
    [attempt] = db.q_raw("select counts_json from model_attempts where case_id=? and position like '%:c3'", [case])
    assert json.loads(attempt["counts_json"])["review_pending"] == 1
    questions = staged(client, case, view).raise_for_status().json()["questions"]
    [column] = [q for q in questions if q["field"] == "C3"]
    assert column["state"] == "undecided" and column["reason_class"] == "unfinished"
    assert column["reason"] == ("investigation_unserved" if said == "NEW" else "first_abstained")
    assert attempts(case)["c3"] == ("undecided", "new_column_suggested" if said == "NEW" else "first_abstained")
    assert column["column"] == 3 and column["member_path"] == "table.csv" and column["header_row"] == 1
    assert not db.q_raw("select 1 from import_column_decisions where case_id=?", [case])
    provider.waiting = False
    endpoint = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    ask = {"revision": view["ready_evidence"]["revision"], "member_path": "table.csv", "header_row": 1, "field": "C3"}
    assert client.post(endpoint, json=ask).raise_for_status().json() == {"queued": True}
    assert import_queue.settle(client.app, 20)
    [receipt] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (receipt["field"], receipt["column"], receipt["admission"]) == ("direction", 3, "auto")
    assert client.post(endpoint, json=ask).raise_for_status().json() == {"queued": False}
    assert staged(client, case, view).raise_for_status().json()["decisions"] == [receipt]
    ready = _submit(client, case, view, receipt).raise_for_status().json()
    assert complete(client, case, ready, ready=True)["result"]["ok"] == 3
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]
    # The heading 对方 has no account-number claim. Only the explicit header proves the other account.
    original = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/review",
                          params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
    assert [[c["value"] for c in r["original"]] for r in original] == [
        line.split(",") for line in source.decode().splitlines()[1:]]
    if not explicit:
        assert sorted((r["amount"], r["payer_account"], r["payee_account"]) for r in rows) == [
            ("10.00", "SYN-A", ""), ("30.00", "", "SYN-A"), ("5.50", "SYN-A", "")]
        return
    assert sorted((r["amount"], r["payer_account"], r["payee_account"]) for r in rows) == [
        ("10.00", "SYN-A", "SYN-B"), ("30.00", "SYN-C", "SYN-A"), ("5.50", "SYN-A", "SYN-B")]
