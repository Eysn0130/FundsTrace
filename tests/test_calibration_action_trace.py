"""Synthetic trace calibration at the live card, queue and graph boundaries."""
from contextlib import contextmanager
import threading
from unittest.mock import Mock

import pytest

from app import db
from app.services import tracing
from app.services.decisions import calibration
from test_trace_route import (_case, _ended, _measured, _reopen, graph, local, model_path,  # noqa: F401
                              review, rule_miss, trace)

pytestmark = pytest.mark.usefixtures("model_path", "rule_miss")


def _destination(monkeypatch, action):
    # Even for a suggestion the interval on the very same question keeps its write grant.
    entries = () if action is None else tuple(
        entry._replace(action=action) if entry.claim == "TRACE-DESTINATION" else entry
        for entry in calibration.ENTRIES)
    monkeypatch.setattr(calibration, "ENTRIES", entries)


@pytest.mark.parametrize("action,outcome,reason,passed", [
    (None, "undecided", "first_vote_unmeasured", False),
    ("suggest", "undecided", "suggestion_only", True),
    ("write", "adopted", None, True),
])
def test_only_the_checked_destinations_write_grant_can_draw(
        client, make_case, local, monkeypatch, action, outcome, reason, passed):
    cid, anchor, out, _ = _case(client, make_case)
    assert trace(client, cid, anchor, x=1)["picked_ids"] == []
    runtime = _measured(monkeypatch, local)
    _destination(monkeypatch, action)
    publish = Mock(wraps=tracing.publish_route)
    monkeypatch.setattr(tracing, "publish_route", publish)
    review(client, cid, anchor)
    row = _ended(client, cid, anchor)
    writes = action == "write"
    assert publish.call_count == int(writes)
    assert (row["outcome"], row["reason"], row["gate_passed"]) == (outcome, reason, passed)
    _reopen()
    live = graph(client, cid)
    assert set(live["tracked_ids"]) == set(map(int, [anchor, *out] if writes else [anchor]))
    assert bool(live["trace_pending"]) == (not writes)
    assert bool(tracing.route_receipt(cid, 0, anchor)) is writes
    check = review(client, cid, anchor)["review"]["model_check"]
    assert check["state"] == ("verified" if writes else "unresolved")
    assert len(runtime.seen) == 2
    if not writes:
        assert not db.q_raw("select 1 from trace_verifications where case_id=?", [cid])
        [ended] = client.get(f"/api/v1/cases/{cid}/decisions/status").raise_for_status().json()["ended"]
        assert (ended["position"], ended["reason"]) == (row["position"], reason)
        if action == "suggest":
            assert ended["reason_class"] == "improvable"


@pytest.mark.parametrize("before,after", [("write", None), ("write", "suggest"), ("suggest", "write")])
def test_change_after_the_answer_invalidates_the_waiting_attempt(
        client, make_case, local, monkeypatch, before, after):
    cid, anchor, _, _ = _case(client, make_case)
    assert trace(client, cid, anchor)["picked_ids"] == []
    runtime = _measured(monkeypatch, local)
    _destination(monkeypatch, before)
    answered, release = threading.Event(), threading.Event()

    @contextmanager
    def lease(roles):
        yield runtime
        answered.set()
        assert release.wait(15)

    monkeypatch.setattr(runtime, "lease", lease)
    try:
        review(client, cid, anchor)
        assert answered.wait(10) and len(runtime.seen) == 2
        _destination(monkeypatch, after)
    finally:
        release.set()
    row = _ended(client, cid, anchor)
    assert (row["outcome"], row["reason"]) == ("stale", "evidence_changed")
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert graph(client, cid)["trace_pending"] and not tracing.route_receipt(cid, 0, anchor)


@pytest.mark.parametrize("change", ["withdraw", "model"])
def test_calibration_lost_in_the_queue_costs_no_model_call(client, make_case, local, monkeypatch, change):
    cid, anchor, _, _ = _case(client, make_case)
    assert trace(client, cid, anchor)["picked_ids"] == []
    runtime = _measured(monkeypatch, local)
    waiting, release = threading.Event(), threading.Event()

    def blocked():
        waiting.set()
        return not release.is_set()

    monkeypatch.setattr(runtime, "background_blocked", blocked, raising=False)
    try:
        review(client, cid, anchor)
        assert waiting.wait(10)
        if change == "withdraw":
            _destination(monkeypatch, None)
        else:
            monkeypatch.setattr(runtime, "facts", lambda: {"backend": "synthetic-2"})
    finally:
        release.set()
    row = _ended(client, cid, anchor)
    assert (row["outcome"], row["reason"]) == ("stale", "evidence_changed")
    assert not runtime.seen and graph(client, cid)["tracked_ids"] == [int(anchor)]
