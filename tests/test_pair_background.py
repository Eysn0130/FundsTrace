"""Same-pair groups the rules left are asked in the background after an import, without a review card.
Synthetic ledgers and a local stand-in for the models only."""
import json
import time

import pytest

from app import db
from app.services.decisions import apps, pair_group
from test_mirror_second_review import state
from test_pair_group import _books, _runtime
from test_product_card_queue import _settled, local  # noqa: F401


@pytest.fixture
def model_path(monkeypatch):
    """A synthetic check of the model's own: the shipped same-pair domain has none (pair_group.MODEL_PATH)."""
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)


def _status(client, cid):
    return client.get(f"/api/v1/cases/{cid}/decisions/status").raise_for_status().json()


def _until(predicate, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if (value := predicate()):
            return value
        time.sleep(0.05)
    raise AssertionError("background work did not arrive")


def _answered(client, cid):
    """The pair receipt once the background thread has asked and the queue has answered."""
    _until(lambda: db.q_raw("select 1 from model_attempts where case_id=? and domain='pair'", [cid]))
    return _settled(client, cid, "pair")


def _position(cid):
    [row] = db.q_raw("select group_key from mirror_groups where case_id=? and verdict is null", [cid])
    return "group:" + row["group_key"]


def test_the_application_registers_for_background_work(client):
    assert client.app in apps.served()


def test_an_import_queues_the_left_group_and_folds_it_once_proved(client, model_path, make_case, local, monkeypatch):
    runtime = _runtime(local, monkeypatch)
    runtime.release.clear()
    cid, anchor, peer, _ = _books(client, make_case)
    position = _position(cid)
    # In progress: the group's position is pending while its question waits for the models.
    pending = _until(lambda: [item for item in _status(client, cid)["pending"] if item["domain"] == "pair"])
    assert pending == [{"domain": "pair", "position": position}]
    before = _status(client, cid)["analysis_revision"]
    runtime.release.set()
    assert _settled(client, cid, "pair")["outcome"] == "adopted"
    # Decided: neither pending nor ended, the group folded and the revision moved on.
    after = _status(client, cid)
    assert not [item for item in after["pending"] + after["ended"] if item["domain"] == "pair"]
    assert after["analysis_revision"] != before
    assert state(client, cid) == (5, "47.00", 0)
    [decision] = db.q_raw("select actor from mirror_decisions where case_id=?", [cid])
    assert decision["actor"] == "model"


def test_a_group_the_models_cannot_settle_ends_with_its_reason(client, model_path, make_case, local, monkeypatch):
    _runtime(local, monkeypatch, "DEFER")
    cid, _, _, _ = _books(client, make_case)
    position = _position(cid)
    assert _answered(client, cid)["outcome"] == "undecided"
    ended = _until(lambda: [item for item in _status(client, cid)["ended"] if item["position"] == position])
    assert ended[0]["reason"] == "first_abstained"
    assert state(client, cid) == (6, "90.00", 1)


def test_an_unmeasured_unit_is_asked_but_never_folds(client, model_path, make_case, local):
    # Both answers name the right row and the proof would hold: without a calibration entry it stays a suggestion.
    local().response = "R2"
    cid, _, _, _ = _books(client, make_case)
    assert _answered(client, cid)["reason"] == "first_vote_unmeasured"
    assert state(client, cid) == (6, "90.00", 1)
    assert not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])


def test_nothing_is_queued_without_models(client, make_case):
    cid, _, _, _ = _books(client, make_case)
    assert pair_group.enqueue_pending(cid) is None
    assert not db.q_raw("select 1 from model_attempts where case_id=?", [cid])


def test_a_writer_inside_a_transaction_queues_nothing(client, make_case, local):
    local()
    cid, _, _, _ = _books(client, make_case)
    with db.transaction():
        assert pair_group.enqueue_pending(cid) is None


def test_without_a_model_path_the_group_is_never_asked_and_keeps_its_rule_reason(client, make_case, local):
    """The shipped same-pair domain: no question, no in-progress state, the yellow dot with the rule's reason."""
    runtime = local()
    runtime.response = "R2"
    cid, _, _, _ = _books(client, make_case)
    position = _position(cid)
    [facts] = db.q_raw("select facts_json from mirror_groups where case_id=? and verdict is null", [cid])
    rule_reason = json.loads(facts["facts_json"]).get("reason")
    row = _answered(client, cid)
    assert row["outcome"] == "undecided" and json.loads(row["counts_json"]) == {"no_model_path": 1}
    assert row["reason"] == (rule_reason or "no_model_path")
    status = _status(client, cid)
    assert not [item for item in status["pending"] if item["domain"] == "pair"]
    assert [item["position"] for item in status["ended"] if item["domain"] == "pair"] == [position]
    assert not [call for call in runtime.seen if call[0] in ("d1-2b", "d3-nano") and "账簿原行" in call[1]]
    assert state(client, cid) == (6, "90.00", 1)


def test_a_case_runs_one_round_at_a_time_and_a_later_trigger_adds_one_more(client, monkeypatch):
    import threading

    monkeypatch.setattr(apps, "_running", {})
    monkeypatch.setattr(apps, "_again", set())
    entered, release, rounds = threading.Event(), threading.Event(), []

    def work(case_id):
        rounds.append(case_id)
        entered.set()
        assert release.wait(10)

    thread = apps.start(7, work, "test-round")
    assert entered.wait(10)
    # Two more triggers while the first round runs: merged into one more round.
    assert apps.start(7, work, "test-round") is None and apps.start(7, work, "test-round") is None
    release.set()
    thread.join(10)
    assert rounds == [7, 7] and not apps._running


def test_stopping_ends_the_round_at_its_next_step_and_starts_no_other(client, monkeypatch):
    import threading

    monkeypatch.setattr(apps, "_running", {})
    monkeypatch.setattr(apps, "_again", set())
    entered, steps = threading.Event(), []

    def work(case_id):
        while not apps.stopping():
            steps.append(case_id)
            entered.set()
            time.sleep(0.01)

    apps.start(8, work, "test-round")
    assert entered.wait(10)
    try:
        assert apps.stop(10) and not apps._running
        assert apps.start(9, work, "test-round") is None
    finally:
        apps.serve(client.app)


def test_a_failed_round_is_recorded_and_never_reaches_the_writer(client, make_case, local, monkeypatch):
    from app import diagnostics

    local()
    cid, _, _, _ = _books(client, make_case)
    recorded = []
    monkeypatch.setattr(diagnostics, "record", lambda event, **fields: recorded.append(event))
    monkeypatch.setattr(pair_group, "_background_order", lambda case_id: 1 / 0)
    thread = pair_group.enqueue_pending(cid)
    if thread is not None:
        thread.join(10)
    _until(lambda: "pair_background_failed" in recorded)
    monkeypatch.setattr(apps, "served", lambda: 1 / 0)
    assert pair_group.enqueue_pending(cid) is None and recorded.count("pair_background_failed") == 2


def test_a_trigger_just_after_a_round_decides_to_end_is_not_lost(client, monkeypatch):
    """The trigger lands right after the round released the lock it decided to end under."""
    import threading

    monkeypatch.setattr(apps, "_running", {})
    monkeypatch.setattr(apps, "_again", set())
    released, go, rounds = threading.Event(), threading.Event(), []
    worker = {}

    class Gate:
        def __init__(self):
            self.lock = threading.Lock()
            self.armed = False

        def __enter__(self):
            self.lock.acquire()

        def __exit__(self, *exc):
            self.lock.release()
            if self.armed and threading.current_thread() is worker.get("thread"):
                self.armed = False
                released.set()
                assert go.wait(10)

    gate = Gate()
    monkeypatch.setattr(apps, "_lock", gate)

    def work(case_id):
        rounds.append(case_id)
        if len(rounds) == 1:
            worker["thread"] = threading.current_thread()
            gate.armed = True

    apps.start(7, work, "test-round")
    assert released.wait(10)
    apps.start(7, work, "test-round")
    go.set()
    _until(lambda: len(rounds) == 2 and not apps._running)
