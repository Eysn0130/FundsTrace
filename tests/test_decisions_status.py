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
    value = status(client, case).raise_for_status().json()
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
    # Asked again and adopted: no longer ended.
    registry.record(case, "pair", group, binding_sha256="5" * 64, outcome="adopted")
    assert [item["domain"] for item in status(client, case).json()["ended"]] == ["trace"]


def test_every_reason_code_has_one_class(client):
    from app.services.decisions import registry

    classes = client.get("/api/v1/decisions/reason-classes").raise_for_status().json()["classes"]
    assert classes["window_empty"] == "undecidable" and classes["mixed_basis"] == "improvable"
    assert classes["counts_unequal"] == "unfinished" and classes["heading_not_single_line"] == "improvable"
    assert set(classes.values()) <= set(registry.CLASSES)
    import pytest
    with pytest.raises(ValueError):
        registry.trace_position(1, 2, "sideways")
