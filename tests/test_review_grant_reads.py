"""A case question owns a card. A canvas query only needs its committed binding."""
from contextlib import contextmanager

from fastapi import HTTPException
import pytest

from app import analysis_snapshot, db
from app.services import case_database_review as review, trace_review
from app.services.decisions import evidence


def _scope(case):
    return {"case_id": case, "analysis_revision": analysis_snapshot.revision(case), "record_ids": ["1"]}


def _call(tools, scope):
    # Even asking for SQL before the schema must check the current card.
    return tools[review.QUERY_TOOL].run(scope, {"sql": "select count(*) from ledger_rows"})


def test_review_card_can_recheck_its_live_membership_and_be_revoked(make_case):
    case = int(make_case())
    scope = _scope(case)
    with db._lock:
        token = trace_review._issue(case, 0, 1, scope["analysis_revision"], {}, (), (),
                                    membership=trace_review.canvas_membership(case, 0))
    checked = []

    def active():
        # The same writer-protected registry as card_queue.current.
        checked.append(db.in_read_snapshot())
        with db._lock:
            try:
                trace_review._require(token, case, 0, anchor_id=1)
            except HTTPException:
                return False
            return True

    tools = review.for_question(scope, active)
    try:
        assert _call(tools, scope).numbers == {"refused": 1}
        assert checked and not any(checked)
    finally:
        with db._lock:
            trace_review.revoke(token, case, 0)
    with pytest.raises(evidence.Unavailable, match="stale"):
        _call(tools, scope)


def test_revocation_on_leaving_registration_withholds_the_next_result(make_case, monkeypatch):
    case = int(make_case())
    scope = _scope(case)
    live = True
    tools = review.for_question(scope, lambda: live)
    registration = analysis_snapshot.registration_read

    @contextmanager
    def revoke(cid):
        nonlocal live
        with registration(cid):
            yield
        live = False

    with monkeypatch.context() as probe:
        probe.setattr(analysis_snapshot, "registration_read", revoke)
        with pytest.raises(evidence.Unavailable, match="stale"):
            _call(tools, scope)
    live = True
    with pytest.raises(evidence.Unavailable, match="stale"):
        _call(tools, scope)


def test_already_admitted_reader_never_attempts_a_writer_card_check(make_case):
    case = int(make_case())
    scope = _scope(case)
    checked = []

    def active():
        checked.append(True)
        with db._lock:
            return True

    tools = review.for_question(scope, active)
    with db.read_snapshot() as private:
        assert private
        with pytest.raises(evidence.Unavailable, match="stale"):
            _call(tools, scope)
    assert not checked


def test_ledger_basis_retires_the_previous_review_calibration_only():
    from types import SimpleNamespace
    from app.services.decisions import calibration, queue, review

    previous = "review-agent-v12-qwen35-9b-reasoning-0-0-0-cited-review-window-16384-7680-case-tools-v2"
    facts = {"first_parameters_sha256": "synthetic-first", "parameters_sha256": "synthetic-review",
             "build": "synthetic", "weights": dict.fromkeys(queue.FIRST, "synthetic")}
    runtime = SimpleNamespace(facts=lambda: facts)
    old = calibration.model_revision(runtime, previous)
    current = calibration.model_revision(runtime, review.REVIEW_VERSION)
    assert old and current and old != current
    assert old.startswith("fa-") and calibration._first_part(current) == calibration._first_part(old)
    entry = SimpleNamespace(review_threshold=.9, model=old)
    assert calibration._reviewed(entry, old)
    assert not calibration._reviewed(entry, current)
