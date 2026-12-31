"""G3: the case's background decision status route. Synthetic only, no model process."""
from contextlib import contextmanager
import threading

from app.services.decisions import gates, queue as decision_queue
from app.services.decisions.queue import Decision, Evidence, Pending
from app.services.desktop_model_trial import Choice


class Runtime:
    def __init__(self, state="ready", reason=None):
        self.state, self.reason = state, reason

    def status(self):
        return {"state": self.state, "reason": self.reason,
                "review": {"state": "unavailable", "reason": "review_isolation_unavailable"}}

    def facts(self):
        return {"parameters_sha256": "p" * 64}

    @contextmanager
    def lease(self, roles):
        yield object()


def status(client, case):
    response = client.get(f"/api/v1/cases/{case}/decisions/status")
    assert response.headers["cache-control"] == "no-store"
    return response


def test_without_a_runtime_the_status_says_so_and_nothing_is_pending(client, make_case):
    case = make_case()
    prior = getattr(client.app.state, "decision_queue", None)
    value = status(client, case).raise_for_status().json()
    assert getattr(client.app.state, "decision_queue", None) is prior
    assert value["models"] == {"state": "unavailable", "reason": "runtime_absent"}
    assert value["busy"] is False and value["pending"] == []
    assert len(value["analysis_revision"]) == 32
    assert client.get("/api/v1/cases/999999/decisions/status").status_code == 404


def test_status_lists_the_positions_being_decided_until_they_finish(client, make_case, monkeypatch):
    case = make_case()
    monkeypatch.setattr(client.app.state, "model_runtime", Runtime(), raising=False)
    release = threading.Event()

    def answer(provider, evidence):
        release.wait()
        first = {"d1-2b": Choice("C5", 0.9), "d3-nano": Choice("C3", 0.9)}
        return Decision(gates.first_agreement(first, threshold=0.75), first, {}, "e" * 64)

    item = Pending(case, "import", "m1:h2:c5", lambda: Evidence({"source_revision": "s", "analysis_revision": "a", "preview_revision": "pv", "policy": "p", "packet_version": "1", "question_version": "1", "threshold": "0.75"}, "d" * 64),
                   answer, lambda decision, evidence: None)
    queue = decision_queue.for_app(client.app)
    try:
        assert queue.submit(item)
        value = status(client, case).json()
        assert value["models"] == {"state": "ready", "reason": None}
        assert value["busy"] is True and value["pending"] == [{"domain": "import", "position": "m1:h2:c5"}]
        release.set()
        assert queue.wait_idle(10)
        assert status(client, case).json()["busy"] is False
    finally:
        release.set()
        queue.close()
        del client.app.state.decision_queue


def test_low_memory_is_reported_as_the_reason_models_do_not_answer(client, make_case, monkeypatch):
    monkeypatch.setattr(client.app.state, "model_runtime", Runtime("unavailable", "insufficient_memory"),
                        raising=False)
    assert status(client, make_case()).json()["models"] == {"state": "unavailable", "reason": "insufficient_memory"}


def test_a_group_or_step_that_ended_without_an_answer_is_listed_with_its_class(client, make_case):
    from app.services.decisions import registry

    case = make_case()
    group, step = registry.pair_position("a" * 32), registry.trace_position(3, 42, "target")
    registry.record(case, "pair", group, binding_sha256="1" * 64, outcome="undecided", reason="first_disagree")
    registry.record(case, "trace", step, binding_sha256="2" * 64, outcome="undecided", reason="window_empty")
    registry.record(case, "trace", registry.trace_position(3, 43, "source"), binding_sha256="3" * 64,
                    outcome="adopted")
    # An import cell is reported by its own column decisions, never here.
    registry.record(case, "import", "rev:0:1:direction", binding_sha256="4" * 64, outcome="undecided",
                    reason="first_abstained")
    ended = status(client, case).json()["ended"]
    assert ended == [
        {"domain": "pair", "position": group, "reason": "first_disagree", "reason_class": "unfinished"},
        {"domain": "trace", "position": step, "reason": "window_empty", "reason_class": "undecidable"}]
    # Asked again and adopted: no longer ended; a later binding that ends again is listed again.
    registry.record(case, "pair", group, binding_sha256="5" * 64, outcome="adopted")
    assert [item["domain"] for item in status(client, case).json()["ended"]] == ["trace"]
    registry.record(case, "pair", group, binding_sha256="6" * 64, outcome="undecided", reason="first_abstained")
    assert [item["domain"] for item in status(client, case).json()["ended"]] == ["pair", "trace"]
    # A stale question is asked again, not ended.
    registry.record(case, "trace", step, binding_sha256="7" * 64, outcome="stale", reason="evidence_changed")
    assert [item["domain"] for item in status(client, case).json()["ended"]] == ["pair"]


def test_a_stored_reason_this_program_does_not_know_still_reads_and_a_queued_one_is_not_ended(client, make_case):
    from app import db
    from app.services.decisions import registry

    case = make_case()
    group = registry.pair_position("b" * 32)
    db.x("""insert into model_attempts(case_id, domain, position, binding_sha256, outcome, reason, gate_passed,
            counts_json, material_sha256, runtime_revision, recorded_at)
            values (?, 'pair', ?, ?, 'undecided', 'renamed_long_ago', null, '{}', null, null, timestamp '2000-01-01 00:00:00')""",
         [case, group, "8" * 64])
    [item] = status(client, case).raise_for_status().json()["ended"]
    assert item["reason"] == "renamed_long_ago" and item["reason_class"] == "unfinished"
    client.app.state.model_runtime = Runtime()
    queue = decision_queue.for_app(client.app)
    rechecking, hold = threading.Event(), threading.Event()
    submitted = threading.get_ident()

    def evidence():
        # submit() reads the first binding synchronously. Hold the worker on
        # its second read, while the previous unfinished receipt still exists.
        if threading.get_ident() == submitted:
            return Evidence({"source_revision": "s", "analysis_revision": "a", "policy": "p",
                             "packet_version": "1", "question_version": "1", "threshold": "0.75"}, "d" * 64)
        rechecking.set()
        hold.wait(10)
        return "stale"

    item = Pending(case, "pair", group, evidence, lambda provider, found: "model_error",
                   lambda decision, found: None)
    try:
        assert queue.submit(item)
        assert rechecking.wait(10)
        active = status(client, case).raise_for_status().json()
        assert active["busy"] and active["pending"] == [{"domain": "pair", "position": group}]
        assert active["ended"] == []
        assert registry.ended(case, ["pair"])[0]["reason"] == "renamed_long_ago"
        hold.set()
        assert queue.wait_idle(10)
        final = status(client, case).raise_for_status().json()
        assert not final["busy"] and final["pending"] == [] and final["ended"] == []
        assert registry.terminal(case, "pair", group, item.binding_sha256)["outcome"] == "stale"
    finally:
        hold.set()
        queue.wait_idle(10)
        queue.close()
        del client.app.state.decision_queue
        del client.app.state.model_runtime


def test_every_reason_code_has_one_class(client):
    from app.services.decisions import registry

    classes = client.get("/api/v1/decisions/reason-classes").raise_for_status().json()["classes"]
    assert classes["window_empty"] == "undecidable" and classes["mixed_basis"] == "improvable"
    assert classes["counts_unequal"] == "improvable" and classes["heading_not_single_line"] == "improvable"
    # The codes the graph gives today for trace steps all have a class.
    from app.services import tracing
    assert {tracing.JUDGMENT_GONE, "several_exact_amounts", "no_exact_amount", "reverse_ambiguous", "order_unknown",
            "window_empty", "window_limit", "original_refuted", "destination_withdrawn"} <= classes.keys()
    assert set(classes.values()) <= set(registry.CLASSES)
    import pytest
    with pytest.raises(ValueError):
        registry.trace_position(1, 2, "sideways")



def test_read_paths_never_register_a_queue_just_to_report_inactivity(client, make_case, monkeypatch):
    from app.services.decisions import import_queue
    from test_decisions_import_queue import NO_DIRECTION
    from test_automatic_table_import import preview
    # Own only this synthetic application's state. Existing live work is tested separately.
    monkeypatch.delattr(client.app.state, "decision_queue", raising=False)
    cid = make_case("Synthetic idle reads")
    assert status(client, cid).raise_for_status().json()["pending"] == []
    assert client.get("/api/v1/cases/999999/decisions/status").status_code == 404
    view = preview(client, cid, NO_DIRECTION)
    route = f"/api/v1/cases/{cid}/imports/{view['import_id']}/column-decisions"
    response = client.get(route, params={"revision": view["ready_evidence"]["revision"]})
    assert response.raise_for_status().json()["questions"] == []
    assert import_queue.settle(client.app, 10)
    assert getattr(client.app.state, "decision_queue", None) is None
