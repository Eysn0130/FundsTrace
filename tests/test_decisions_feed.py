"""Undecided positions reach the 2+1 queue without a card. Synthetic only, no model process."""
import time

from app import db
from app.services.decisions import calibration, gates, queue as decision_queue, registry, review
from app.services.decisions.queue import Decision, Evidence, Pending
from app.services.desktop_model_trial import Choice

from test_decisions_queue import Runtime, make_queue  # noqa: F401


class Pairs:
    """A synthetic domain with listed positions, whose every question is asked and left undecided."""

    def __init__(self, monkeypatch, positions):
        self.positions, self.queue = positions, None
        self.lists, self.built, self.answered = 0, [], []
        self.during = lambda position: None
        monkeypatch.setattr(decision_queue, "_feeds", {})
        self.unmeasured = decision_queue._measured
        monkeypatch.setattr(decision_queue, "_measured", lambda *_: True)
        decision_queue.register_feed("pair", self.pending, self.ask)

    def pending(self, case_id):
        self.lists += 1
        return list(self.positions)

    def item(self, case_id, position):
        def answer(provider, evidence):
            self.answered.append(position)
            self.during(position)
            first = {"d1-2b": Choice("R1", 0.9), "d3-nano": Choice("R2", 0.9)}
            return Decision(gates.first_agreement(first, threshold=0.75, abstain={"DEFER"}), first, {}, "e" * 64)
        binding = dict.fromkeys(decision_queue.REQUIRED_BINDING, "1")
        return Pending(case_id, "pair", position, lambda: Evidence(binding, "d" * 64), answer, lambda *_: None)

    def ask(self, app, case_id, position):
        self.built.append(position)
        self.queue.submit(self.item(case_id, position))


def names(count):
    return [f"group:{number}" for number in range(count)]


def test_positions_are_built_one_at_a_time_and_the_users_goes_first(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(4)), make_case()
    domain.queue = queue = make_queue(Runtime())
    seen = []

    def during(position):
        seen.append(([item["position"] for item in queue.state(case_id)["pending"]], list(domain.built)))
        if position == "group:0":
            queue.submit(domain.item(case_id, "group:3"), front=True)

    domain.during = during
    queue.feed(case_id)
    assert queue.wait_idle(20)
    # The user's click overtakes the list, and its answer is not asked for twice.
    assert domain.answered == ["group:0", "group:3", "group:1", "group:2"]
    # Everything not yet asked reads as being worked on, with only one question built.
    assert seen[0] == (names(4), ["group:0"])
    assert queue.state(case_id) == {"busy": False, "listing": False, "waiting": None, "pending": []}
    assert {row["position"] for row in registry.ended(case_id, ("pair",))} == set(names(4))


def test_a_later_run_goes_on_with_what_is_left(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(3)), make_case()
    domain.queue = first = make_queue(Runtime())
    domain.during = lambda position: first.close() if position == "group:1" else None
    first.feed(case_id)
    deadline = time.monotonic() + 20
    while first._current is not None or not domain.answered[1:]:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    domain.answered.clear()
    domain.during = lambda position: None
    domain.queue = second = make_queue(Runtime())
    second.feed(case_id)
    assert second.wait_idle(20)
    assert domain.answered == ["group:1", "group:2"]


def test_without_models_nothing_reads_as_working_and_it_resumes_when_they_arrive(
        monkeypatch, make_queue, make_case):  # noqa: F811
    monkeypatch.setattr(decision_queue, "_HELD_SECONDS", 0.05)
    domain, case_id = Pairs(monkeypatch, names(2)), make_case()
    runtime = Runtime(state="unavailable", reason="models_missing")
    domain.queue = queue = make_queue(runtime)
    queue.feed(case_id)
    time.sleep(0.3)
    assert queue.state(case_id)["pending"] == [] and domain.built == []
    runtime.state = "ready"
    deadline = time.monotonic() + 20
    while len(domain.answered) < 2:
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_a_case_past_its_share_is_still_asked_in_full_after_the_others(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id, other = Pairs(monkeypatch, names(3)), make_case(), make_case("Synthetic other case")
    domain.queue = queue = make_queue(Runtime())
    order, ask = [], domain.ask

    def recorded(app, asked, position):
        order.append(asked)
        if len(order) == 1:
            queue.feed(other)
            queue.feed(case_id)
            queue._spent[case_id] = decision_queue.RUN_BUDGET_SECONDS
        ask(app, asked, position)

    decision_queue.register_feed("pair", domain.pending, recorded)
    queue.feed(case_id)
    assert queue.wait_idle(20)
    # The list is made anew by the second feed, so the first position is built again but asked only once.
    assert order == [case_id, other, other, other, case_id, case_id, case_id]
    assert domain.answered == [*names(3), *names(3)]


def test_a_dropped_case_is_not_asked(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(3)), make_case()
    domain.queue = queue = make_queue(Runtime())
    domain.during = lambda position: queue.drop_case(case_id)
    queue.feed(case_id)
    assert queue.wait_idle(20)
    assert domain.answered == ["group:0"] and queue.state(case_id)["pending"] == []


def test_the_case_opened_last_goes_first(monkeypatch, make_queue, make_case):  # noqa: F811
    domain = Pairs(monkeypatch, names(2))
    earlier, later = make_case(), make_case("Synthetic later case")
    domain.queue = queue = make_queue(Runtime())
    order, ask = [], domain.ask

    def recorded(app, case_id, position):
        order.append(case_id)
        if len(order) == 1:
            queue.feed(later)
        ask(app, case_id, position)

    decision_queue.register_feed("pair", domain.pending, recorded)
    queue.feed(earlier)
    assert queue.wait_idle(20)
    assert order == [earlier, later, later, earlier]


def test_a_question_that_cannot_be_built_leaves_its_reason(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(2)), make_case()
    domain.queue = queue = make_queue(Runtime())
    ask = domain.ask

    def broken(app, case_id, position):
        if position == "group:0":
            raise RuntimeError("synthetic")
        ask(app, case_id, position)

    decision_queue.register_feed("pair", domain.pending, broken)
    queue.feed(case_id)
    assert queue.wait_idle(20)
    ended = {row["position"]: row["reason"] for row in registry.ended(case_id, ("pair",))}
    assert ended == {"group:0": "decision_error", "group:1": "first_disagree"}


def test_a_committed_change_feeds_the_case_and_a_transaction_does_not(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(1)), make_case()
    domain.queue = queue = make_queue(Runtime())
    with db.transaction():
        decision_queue.feed(case_id)
        decision_queue.source_changed(case_id)
    assert queue.wait_idle(5) and domain.lists == 0
    decision_queue.source_changed(case_id)
    assert queue.wait_idle(20) and domain.answered == ["group:0"]


def test_a_model_change_midway_asks_every_position_again(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(3)), make_case()
    runtime = Runtime()
    domain.queue = queue = make_queue(runtime)
    facts = runtime.facts()
    domain.during = lambda position: setattr(runtime, "facts", lambda: {**facts, "backend": "cpu"})
    queue.feed(case_id)
    assert queue.wait_idle(20)
    # The answer given across the change does not count; the same position is asked under the new models.
    assert domain.answered == ["group:0", "group:0", "group:1", "group:2"]
    assert {row["position"] for row in registry.ended(case_id, ("pair",))} == set(names(3))


def test_reading_the_graph_feeds_the_case_once_for_each_revision(monkeypatch, client, make_case, make_queue):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(2)), make_case()
    client.app.state.model_runtime = runtime = Runtime()
    domain.queue = queue = make_queue(runtime)
    monkeypatch.setattr(client.app.state, "decision_queue", queue, raising=False)
    try:
        for _ in range(3):
            assert client.get("/api/graph", params={"case_id": case_id}).status_code == 200
        assert queue.wait_idle(20)
        assert domain.answered == names(2) and domain.lists == 1
        assert client.post("/api/track/review", json={"case_id": case_id, "trace_reviews": []}).status_code == 200
        assert queue.wait_idle(20) and domain.lists == 2
    finally:
        del client.app.state.model_runtime


def test_a_domain_no_calibration_covers_starts_nothing_and_reads_as_idle(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(2)), make_case()
    monkeypatch.setattr(decision_queue, "_measured", domain.unmeasured)
    runtime = Runtime()
    domain.queue = queue = make_queue(runtime)
    model = calibration.model_revision(runtime, review.REVIEW_VERSION)
    entry = calibration.Entry("pair", "same", "rule", "q1", model, 0.9, None, calibration.HOLDOUT_MINIMUM, 0, "a" * 64)
    # Nothing measured, another domain's, and one of other first answers.
    for entries in ((), (entry._replace(domain="trace"),), (entry._replace(model="fa-" + "0" * 24 + ":" + model),)):
        monkeypatch.setattr(calibration, "ENTRIES", entries)
        queue.feed(case_id)
        assert queue.wait_idle(5) and queue.state(case_id)["busy"] is False
        assert (domain.lists, domain.built, runtime.leases) == (0, [], [])
    monkeypatch.setattr(calibration, "ENTRIES", (entry,))
    queue.feed(case_id)
    assert queue.wait_idle(20) and domain.answered == names(2)


def test_a_feed_that_fails_leaves_the_canvas_and_the_tracing_as_they_are(monkeypatch, client, make_case):
    case_id = make_case()
    monkeypatch.setattr(client.app.state, "model_runtime", Runtime(), raising=False)

    def broken(app):
        raise RuntimeError("synthetic")
    monkeypatch.setattr(decision_queue, "for_app", broken)
    assert client.get("/api/graph", params={"case_id": case_id}).status_code == 200
    assert client.post("/api/track/review", json={"case_id": case_id, "trace_reviews": []}).status_code == 200


def test_a_calibration_that_cannot_be_read_ends_the_feed_instead_of_repeating_it(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id, tries = Pairs(monkeypatch, names(1)), make_case(), []

    def broken(*_):
        tries.append(1)
        raise ValueError("synthetic")
    monkeypatch.setattr(decision_queue, "_measured", broken)
    domain.queue = queue = make_queue(Runtime())
    queue.feed(case_id)
    assert queue.wait_idle(5) and tries == [1] and domain.lists == 0


def test_a_case_being_listed_reads_as_busy_until_its_positions_are_known(monkeypatch, make_queue, make_case):  # noqa: F811
    from threading import Event
    domain, case_id, listing, go = Pairs(monkeypatch, names(1)), make_case(), Event(), Event()

    def pending(case):
        listing.set()
        assert go.wait(20)
        return []
    monkeypatch.setitem(decision_queue._feeds, "pair", decision_queue.Feed(pending, domain.ask))
    runtime = Runtime()
    domain.queue = queue = make_queue(runtime)
    queue.feed(case_id)
    assert listing.wait(20)
    try:
        assert queue.state(case_id) == {"busy": True, "listing": True, "waiting": None, "pending": []}
        runtime.state = "unavailable"
        assert queue.state(case_id)["busy"] is False
    finally:
        go.set()
    assert queue.wait_idle(20) and queue.state(case_id) == {"busy": False, "listing": False, "waiting": None, "pending": []}


def test_the_status_reads_as_listing_from_the_moment_the_canvas_or_the_tracing_returns(
        monkeypatch, client, make_case, make_queue):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(1)), make_case()
    runtime = Runtime()
    domain.queue = queue = make_queue(runtime)
    monkeypatch.setattr(client.app.state, "model_runtime", runtime, raising=False)
    monkeypatch.setattr(client.app.state, "decision_queue", queue, raising=False)
    status = f"/api/v1/cases/{case_id}/decisions/status"
    # The worker does not get to the case, as while a large import runs.
    with monkeypatch.context() as held:
        held.setattr(db, "_busy", True)
        assert client.get(status).json()["listing"] is False
        assert client.get("/api/graph", params={"case_id": case_id}).status_code == 200
        found = client.get(status).json()
        assert (found["busy"], found["listing"], found["pending"]) == (True, True, [])
    assert queue.wait_idle(20)
    with monkeypatch.context() as held:
        held.setattr(db, "_busy", True)
        assert client.get(status).json()["listing"] is False
        assert client.post("/api/track/review", json={"case_id": case_id, "trace_reviews": []}).status_code == 200
        assert client.get(status).json()["listing"] is True
    assert queue.wait_idle(20)
    found = client.get(status).json()
    assert (found["busy"], found["listing"]) == (False, False)
