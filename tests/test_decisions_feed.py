"""Undecided positions reach the 2+1 queue without a card. Synthetic only, no model process."""
from contextlib import contextmanager
import time

import pytest

from app import db
from app.services.decisions import calibration, gates, queue as decision_queue, registry, review
from app.services.decisions import number_question  # noqa: F401  registers its feed now, not over a synthetic one later
from app.services.decisions.queue import Decision, Evidence, Pending
from app.services.desktop_model_trial import Choice, ProviderError

from test_decisions_queue import Runtime, make_queue  # noqa: F401


FACTS = Runtime().facts()
CPU = calibration._model({**FACTS, "backend": "cpu"}, review.REVIEW_VERSION)
ENTRY = calibration.Entry("pair", "same", "rule", "q1", calibration._model(FACTS, review.REVIEW_VERSION), 0.9, None,
                          calibration.HOLDOUT_MINIMUM, 0, "a" * 64)


class Pairs:
    """A synthetic domain with listed positions, whose every question is asked and left undecided."""

    def __init__(self, monkeypatch, positions):
        self.positions, self.queue = positions, None
        self.lists, self.built, self.answered = 0, [], []
        self.during = lambda position: None
        monkeypatch.setattr(decision_queue, "_feeds", {})
        monkeypatch.setattr(calibration, "ENTRIES", (ENTRY, ENTRY._replace(model=CPU)))
        decision_queue.register_feed("pair", self.pending, self.ask, lambda: ("q1",))

    def pending(self, case_id, canvas_id):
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

    decision_queue.register_feed("pair", domain.pending, recorded, lambda: ("q1",))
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

    decision_queue.register_feed("pair", domain.pending, recorded, lambda: ("q1",))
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

    decision_queue.register_feed("pair", domain.pending, broken, lambda: ("q1",))
    queue.feed(case_id)
    assert queue.wait_idle(20)
    ended = {row["position"]: row["reason"] for row in registry.ended(case_id, ("pair",))}
    assert ended == {"group:0": "decision_error", "group:1": "first_disagree"}


def test_a_question_that_stands_for_others_is_shown_at_their_places(monkeypatch):
    places = {"number:a": ("group:1", "group:2"), "number:b": ()}
    monkeypatch.setattr(decision_queue, "_feeds", {})
    assert decision_queue.shown(1, "pair", "number:a") == ("number:a",)
    decision_queue.register_feed("pair", None, None, lambda: ("q1",), lambda _case_id, position: places[position])
    assert [decision_queue.shown(1, "pair", position) for position in places] == [("group:1", "group:2"), ("number:b",)]
    assert decision_queue.shown(1, "pair", "number:c") == ("number:c",)  # its domain fails: the read does not
    decision_queue.register_feed("pair", None, None, lambda: ("q1",))
    assert decision_queue.shown(1, "pair", "number:a") == ("number:a",)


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
    runtime = Runtime()
    domain.queue = queue = make_queue(runtime)
    # Nothing measured, another domain's, one of other first answers, one of an earlier question, a suggestion only.
    for entries in ((), (ENTRY._replace(domain="trace"),), (ENTRY._replace(model="fa-" + "0" * 24 + ":" + ENTRY.model),),
                    (ENTRY._replace(question="q0"),), (ENTRY._replace(action="suggest"),)):
        monkeypatch.setattr(calibration, "ENTRIES", entries)
        queue.feed(case_id)
        assert queue.wait_idle(5) and queue.state(case_id)["busy"] is False
        assert (domain.lists, domain.built, runtime.leases) == (0, [], [])
    # Nor while the user's own reversal has paused it. It is looked at while the conversation holds the models.
    monkeypatch.setattr(calibration, "ENTRIES", (ENTRY,))
    runtime.background_blocked = lambda: True
    with monkeypatch.context() as reversed_:
        reversed_.setattr(calibration, "paused", lambda entry: True)
        queue.feed(case_id)
        assert queue.wait_idle(5) and queue.state(case_id)["busy"] is False and domain.lists == 0
    queue.feed(case_id)
    time.sleep(0.5)
    assert queue.state(case_id)["listing"] is True and runtime.leases == []
    runtime.background_blocked = lambda: False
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

    def pending(case, canvas):
        listing.set()
        assert go.wait(20)
        return []
    monkeypatch.setitem(decision_queue._feeds, "pair", decision_queue.Feed(pending, domain.ask, lambda: ("q1",)))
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


def test_what_changes_while_a_case_is_listed_or_asked_is_listed_again(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(1)), make_case()
    domain.queue = queue = make_queue(Runtime())
    pending, ask, changed = domain.pending, domain.ask, []

    def overtaken(case, canvas):
        found = pending(case, canvas)
        if not changed:
            changed.append("listed")
            domain.positions.append("group:new")
            queue.source_changed(case)
        return found

    def built(app, case, position):
        if len(changed) == 1:
            changed.append("built")
            queue.source_changed(case)
        ask(app, case, position)
    decision_queue.register_feed("pair", overtaken, built, lambda: ("q1",))
    queue.feed(case_id)
    assert queue.wait_idle(20)
    # The question built across the change was not asked then; it is asked once, from the later list.
    assert domain.lists == 3 and domain.answered == ["group:0", "group:new"] and domain.built == ["group:0", "group:0", "group:new"]


def test_a_case_deleted_while_its_question_is_built_takes_no_model(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id, runtime = Pairs(monkeypatch, names(2)), make_case(), Runtime()
    domain.queue = queue = make_queue(runtime)

    def ask(app, case, position):
        queue.drop_case(case)
        domain.ask(app, case, position)
    decision_queue.register_feed("pair", domain.pending, ask, lambda: ("q1",))
    queue.feed(case_id)
    assert queue.wait_idle(20) and runtime.leases == [] and domain.answered == [] and domain.built == ["group:0"]


def test_models_that_do_not_start_end_no_question(monkeypatch, make_queue, make_case):  # noqa: F811
    from app.services.model_runtime import Unavailable
    monkeypatch.setattr(decision_queue, "_HELD_SECONDS", 60)
    domain, case_id = Pairs(monkeypatch, names(4)), make_case()

    class Failing(Runtime):
        def lease(self, roles):
            self.leases.append(roles)
            if len(self.leases) == 3:
                self.state = "unavailable"
            raise Unavailable("runtime_failed")
    runtime = Failing()
    domain.queue = queue = make_queue(runtime)
    queue.feed(case_id)
    assert queue.wait_idle(20) and len(runtime.leases) == 3 and queue.state(case_id)["busy"] is False
    # In the next run of the application, with models that start, every one of them is asked.
    domain.queue = later = make_queue(Runtime())
    later.feed(case_id)
    assert later.wait_idle(20) and domain.answered == names(4)


def test_the_users_click_on_a_queued_question_is_the_users(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id, other = Pairs(monkeypatch, []), make_case(), make_case("Synthetic other case")
    runtime = Runtime()
    runtime.background_blocked = lambda: True
    domain.queue = queue = make_queue(runtime)
    order = []
    domain.during = order.append
    queue._spent[case_id] = decision_queue.RUN_BUDGET_SECONDS
    for case, position in ((other, "group:first"), (case_id, "group:mine"), (case_id, "group:card"), (other, "group:last")):
        queue.submit(domain.item(case, position))
    deadline = time.monotonic() + 20
    while queue._current is None:  # The queue's own thread takes the first; on a busy machine that is later.
        assert time.monotonic() < deadline
        time.sleep(.01)
    assert queue.submit(domain.item(case_id, "group:mine"), front=True) is False
    card = domain.item(case_id, "group:card")
    card.review_owner = object()
    assert queue.submit(card, front=True) is True
    assert [item for item in queue._items.values() if item.position == "group:card"] == [card]
    runtime.background_blocked = lambda: False
    assert queue.wait_idle(20)
    # The one already taken from the queue ends first; then the user's two, before the other case's.
    assert order == ["group:first", "group:card", "group:mine", "group:last"]


def test_a_feed_that_submits_in_front_is_still_background_work(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(1)), make_case()
    domain.queue = queue = make_queue(Runtime())
    items = []

    def ask(app, case, position):
        items.append(domain.item(case, position))
        queue.submit(items[-1], front=True)
    decision_queue.register_feed("pair", domain.pending, ask, lambda: ("q1",))
    queue.feed(case_id)
    assert queue.wait_idle(20) and domain.answered == names(1) and items[0].asked_by_user is False
    assert queue.spent(case_id) > 0


def test_a_question_the_user_asked_of_models_that_did_not_start_is_asked_again_later(monkeypatch, make_queue, make_case):  # noqa: F811
    from app.services.model_runtime import Unavailable
    domain, case_id = Pairs(monkeypatch, names(2)), make_case()
    domain.queue = queue = make_queue(Runtime(fail=Unavailable("runtime_failed")))
    queue.submit(domain.item(case_id, "group:0"), front=True)
    assert queue.wait_idle(20)
    assert [(row["position"], row["reason"]) for row in registry.ended(case_id, ("pair",))] == [("group:0", "runtime_failed")]
    domain.queue = later = make_queue(Runtime())
    later.feed(case_id)
    assert later.wait_idle(20) and domain.answered == names(2)


def test_a_question_the_user_asked_is_asked_again_once_the_models_start(monkeypatch, make_queue, make_case):  # noqa: F811
    from app.services.model_runtime import Unavailable
    monkeypatch.setattr(decision_queue, "_HELD_SECONDS", 0.05)
    domain, case_id, runtime = Pairs(monkeypatch, names(1)), make_case(), Runtime(fail=Unavailable("runtime_failed"))
    domain.queue = queue = make_queue(runtime)
    queue.submit(domain.item(case_id, "group:0"), front=True)
    deadline = time.monotonic() + 20
    while not runtime.leases:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    runtime.fail = None
    while not domain.answered:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    assert queue.wait_idle(20) and domain.answered == names(1)


def test_a_large_import_does_not_keep_an_uncalibrated_case_reading_as_busy(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(1)), make_case()
    monkeypatch.setattr(calibration, "ENTRIES", (ENTRY._replace(question="q0"),))
    domain.queue = queue = make_queue(Runtime())
    with monkeypatch.context() as importing:
        importing.setattr(db, "_busy", True)
        queue.feed(case_id)
        assert queue.wait_idle(5) and queue.state(case_id)["busy"] is False


def test_models_that_cannot_say_what_they_run_are_looked_at_again(monkeypatch, make_queue, make_case):  # noqa: F811
    monkeypatch.setattr(decision_queue, "_HELD_SECONDS", 0.05)
    domain, case_id, runtime = Pairs(monkeypatch, names(1)), make_case(), Runtime()
    known = runtime.facts
    runtime.facts = lambda: {}
    domain.queue = queue = make_queue(runtime)
    queue.feed(case_id)
    time.sleep(0.3)
    assert domain.lists == 0 and not queue._idle
    runtime.facts = known
    deadline = time.monotonic() + 20
    while not domain.answered:
        assert time.monotonic() < deadline
        time.sleep(0.01)


@pytest.mark.parametrize("frame", [None, "rows-v1"])
@pytest.mark.parametrize("direction", ["source", "target"])
def test_whatever_is_traced_feeds_the_case_when_the_canvas_is_read_again(
        monkeypatch, client, make_case, make_queue, direction, frame):  # noqa: F811
    from test_proven_destinations import A, B, C, imported
    from test_trace_proof_grades import ledger
    from app import graph_transfer
    monkeypatch.setattr(graph_transfer, "_MIN_NODES", 1)
    case_id = make_case("Synthetic traced case")
    imported(client, case_id, ledger(500, ("2026-05-01 09:00:00", B, "进", "100.03"),
                                     ("2026-05-01 10:00:00", C, "出", "20.01"), balances=True), "a.csv")
    client.post("/api/main-accounts", json={"case_id": case_id, "account": A}).raise_for_status()
    domain, runtime = Pairs(monkeypatch, names(1)), Runtime()
    domain.queue = queue = make_queue(runtime)
    monkeypatch.setattr(client.app.state, "model_runtime", runtime, raising=False)
    monkeypatch.setattr(client.app.state, "decision_queue", queue, raising=False)
    token = [None]

    def read():
        headers = {"X-FundsTrace-Graph": frame + (":" + token[0] if token[0] else "")} if frame else {}
        found = client.get("/api/graph", params={"case_id": case_id}, headers=headers)
        assert found.status_code == 200
        sent = found.json().get("_frame", {})
        assert sent.get("base") == token[0]
        token[0] = sent.get("id")
        return found.json()
    revision = read()["analysis_revision"]
    assert queue.wait_idle(20) and domain.lists == 1
    into, out = (db.q_raw("select id from flows where case_id=? and amount::varchar like ?", [case_id, amount + "%"])[0]["id"]
                 for amount in ("100.03", "20.01"))

    def traced(record):
        client.post("/api/track/bulk", json={"case_id": case_id, "canvas_id": 0, "flow_ids": [record],
                                             "direction": direction, "x": 1}).raise_for_status()
    # Nothing calls the review route for a source, nor where there is no ticket.
    record = out if direction == "source" else into
    traced(record)
    assert read()["analysis_revision"] == revision and bool(token[0]) is bool(frame)
    assert queue.wait_idle(20) and domain.lists == 2
    read()
    assert queue.wait_idle(20) and domain.lists == 2
    # Undone while it is still being listed: that is listed once more, and reads as listing from the start.
    with monkeypatch.context() as held:
        held.setattr(db, "_busy", True)
        client.request("DELETE", "/api/track", json={"case_id": case_id, "canvas_id": 0, "flow_ids": [record]}).raise_for_status()
        token[0] = None  # An empty canvas is sent whole.
        read()
        assert queue.state(case_id)["listing"] is True
    assert queue.wait_idle(20) and domain.lists == 3


def test_a_question_built_for_a_list_put_aside_is_not_named_as_pending(monkeypatch, make_queue, make_case):  # noqa: F811
    """Read again while a question is built: what is built then is dropped, and only the new list says it is pending."""
    domain, case_id, seen = Pairs(monkeypatch, names(2)), make_case(), []
    domain.queue = queue = make_queue(Runtime())

    def ask(app, case, position):
        if not seen:
            seen.append(queue.state(case_id))
            queue.feed(case_id)
            seen.append(queue.state(case_id))
        domain.ask(app, case, position)
    monkeypatch.setitem(decision_queue._feeds, "pair", decision_queue.Feed(domain.pending, ask, lambda: ("q1",)))
    queue.feed(case_id)
    assert queue.wait_idle(20)
    before, after = seen
    assert [item["position"] for item in before["pending"]] == ["group:0", "group:1"] and before["listing"] is False
    assert after == {"busy": True, "listing": True, "waiting": None, "pending": []}
    assert domain.built == ["group:0", "group:0", "group:1"] and domain.answered == ["group:0", "group:1"]


def test_a_canvas_that_changes_while_it_is_listed_is_listed_again(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id = Pairs(monkeypatch, names(1)), make_case()
    domain.queue = queue = make_queue(Runtime())
    pending = domain.pending

    def overtaken(case, canvas):
        found = pending(case, canvas)
        if domain.lists == 1:
            domain.positions.append("group:traced")
            queue.opened(case, 0, ("revision", "after"))
        return found
    decision_queue.register_feed("pair", overtaken, domain.ask, lambda: ("q1",))
    queue.opened(case_id, 0, ("revision", "before"))
    assert queue.wait_idle(20) and domain.lists == 2 and domain.answered == ["group:0", "group:traced"]


class Checking(Runtime):
    """A runtime whose first lease is taken by the built-in check of the first answers."""

    def __init__(self, differs):
        super().__init__()
        self.differs, self.found = differs, None
        self.during = lambda: None

    def facts(self):
        if self.found is None:
            return super().facts()
        return {**super().facts(), "answers_differ": self.found, "unchecked": super().facts()}

    @contextmanager
    def lease(self, roles):
        with super().lease(roles) as provider:
            if len(self.leases) == 1:
                self.during()
                self.found = ["d1-2b"] if self.differs else None
                raise ProviderError("model lease ended")
            yield provider

    def take_preempted(self):
        return len(self.leases) == 1


@pytest.mark.parametrize("differs", [False, True])
def test_what_the_built_in_check_found_decides_whether_the_case_is_asked(monkeypatch, make_queue, make_case, differs):  # noqa: F811
    domain, case_id, runtime = Pairs(monkeypatch, names(5)), make_case(), Checking(differs)
    domain.queue = queue = make_queue(runtime)
    queue.feed(case_id)
    assert queue.wait_idle(20)
    # Nothing can be written back under a difference: not one more question takes the models.
    assert domain.answered == ([] if differs else names(5)) and len(runtime.leases) == (1 if differs else 6)
    assert len(registry.ended(case_id, ("pair",))) == len(domain.answered)
    assert queue.state(case_id)["pending"] == [] and queue.state(case_id)["listing"] is False


def test_the_users_question_alone_is_asked_when_the_built_in_check_found_a_difference(monkeypatch, make_queue, make_case):  # noqa: F811
    domain, case_id, runtime = Pairs(monkeypatch, names(4)), make_case(), Checking(True)
    domain.queue = queue = make_queue(runtime)

    def opened():
        item = domain.item(case_id, "group:3")
        item.rebind = lambda: None
        queue.submit(item, front=True)
    runtime.during = opened
    queue.feed(case_id)
    assert queue.wait_idle(20)
    assert domain.answered == ["group:3"] and len(runtime.leases) == 2


@pytest.mark.parametrize("asked", [False, True])
def test_models_that_change_while_the_originals_are_read_lose_no_question(monkeypatch, make_queue, make_case, asked):  # noqa: F811
    domain, case_id, runtime = Pairs(monkeypatch, names(3)), make_case(), Runtime()
    plain, facts, read = domain.item, runtime.facts, []

    def before(stop):
        read.append(1)
        runtime.facts = lambda: {**facts(), "backend": "cpu"}  # The graphics card gave out.

    def item(case, position):
        made = plain(case, position)
        made.before = before
        return made
    domain.item = item
    domain.queue = queue = make_queue(runtime)
    if asked:
        queue.submit(domain.item(case_id, "group:0"), front=True)
    queue.feed(case_id)
    assert queue.wait_idle(20)
    # A card is told that its question no longer stands, and is asked again by the case's own list.
    assert sorted(domain.answered) == names(3) and len(runtime.leases) == 3


@pytest.mark.parametrize("direction", ["source", "target"])
def test_an_undecided_step_is_asked_without_a_ticket_and_named_as_the_canvas_names_its_dot(
        monkeypatch, client, make_case, make_queue, direction):  # noqa: F811
    from test_proven_destinations import A, B, C, imported
    from test_trace_proof_grades import ledger
    case_id = make_case("Synthetic undecided step")
    into, out = ("2026-05-01 09:00:00", B, "进", "100.03"), ("2026-05-01 10:00:00", C, "出", "50.04")
    if direction == "source":  # In the same second, so that nothing says which came first.
        into, out = (*into[:3], "100.00"), (into[0], *out[1:3], "100.00")
    # No balances: with them the ledger bounds the shares, and a range leaves nothing to ask.
    imported(client, case_id, ledger(500, into, out, balances=False), "a.csv")
    client.post("/api/main-accounts", json={"case_id": case_id, "account": A}).raise_for_status()
    # The lister below stands in for the product's own, which no domain has registered yet: what is asserted is that
    # reading the canvas lists the step, and that both sides give it the same name.
    runtime, asked = Runtime(), []
    monkeypatch.setattr(decision_queue, "_feeds", {})
    monkeypatch.setattr(calibration, "ENTRIES", tuple(
        ENTRY._replace(domain="trace", action="write", model=model) for model in (ENTRY.model, CPU)))
    queue = make_queue(runtime)
    monkeypatch.setattr(client.app.state, "model_runtime", runtime, raising=False)
    monkeypatch.setattr(client.app.state, "decision_queue", queue, raising=False)

    def undecided(case, canvas):
        return [registry.trace_position(row["canvas_id"], row["anchor_id"], row["direction"]) for row in db.q_raw(
            "select canvas_id,anchor_id,direction from trace_pending where case_id=? and canvas_id=?", [case, canvas or 0])]
    decision_queue.register_feed("trace", undecided, lambda _app, case, position: asked.append(
        (position, queue.state(case))), lambda: ("q1",))
    record = db.q_raw("select id from flows where case_id=? and payer_account=?", [case_id, A if direction == "source" else B])[0]["id"]
    traced = client.post("/api/track/bulk", json={"case_id": case_id, "canvas_id": 0, "flow_ids": [record],
                                                  "direction": direction, "x": 1})
    assert traced.status_code == 200 and "trace_reviews" not in traced.json()
    with monkeypatch.context() as held:
        held.setattr(db, "_busy", True)
        found = client.get("/api/graph", params={"case_id": case_id}).json()
        assert client.get(f"/api/v1/cases/{case_id}/decisions/status").json()["listing"] is True
    assert queue.wait_idle(20)
    # static/app.js (graphHitsAsking) looks for "step:<canvas>:<anchor>:<direction>" of the graph's own list.
    [step] = found["trace_pending"]
    assert (step["anchor_id"], step["direction"]) == (str(record), direction)
    [(position, state)] = asked
    assert position == f"step:0:{step['anchor_id']}:{step['direction']}"
    assert state["busy"] and state["pending"] == [{"domain": "trace", "position": position}]
