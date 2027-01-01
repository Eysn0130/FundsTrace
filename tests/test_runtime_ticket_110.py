"""Synthetic decision leases and the official gateway. No installed host or weights."""
from contextlib import contextmanager, nullcontext
from contextvars import copy_context
from types import SimpleNamespace

import pytest

from app.services import desktop_model_trial as trial, inference_slot, official_review_gateway as gateway
from test_decisions_review import runtime  # noqa: F401
from test_first_overlap import QUESTION, ROLES, workers
from test_official_review_tools import GROUP, _tool, calls, gate, wire


class Local(dict):
    def __init__(self, port):
        super().__init__({gate.MODEL: ("127.0.0.1", port)})
        self.slot = inference_slot.Slot()

    def inference_slot(self, port):
        assert self[gate.MODEL][1] == port
        return self.slot

    def inference_profile(self):
        return {"backend": "cpu", "prefix": inference_slot.POLICY}


def test_replacement_at_the_same_port_cannot_receive_the_old_slots_followup(monkeypatch):
    # A different process at the same address has its own sequence and authorization.
    tool, ran = _tool()
    with gate._model([calls(GROUP, "G1"), gate.says(gate.ANSWER)]) as (port, seen):
        endpoints = Local(port)
        original = endpoints.slot

        class Replaced(gateway.HTTPConnection):
            def connect(self):
                super().connect()
                if seen:
                    endpoints.slot = inference_slot.Slot()

        monkeypatch.setattr(gateway, "HTTPConnection", Replaced)
        p = gateway.OfficialReviewProvider(endpoints, gate.Host(gate.Session.review), wire.CHAT)
        p.begin_decision()
        with pytest.raises(trial.ProviderError):
            p.review_counterparty(gate.PROMPT, {}, None, lambda: None, gate.BINDING, tools=(tool,))
        assert endpoints.slot is not original and ran == ["G1"]
        assert [request["cache_prompt"] for request in seen] == [False]
        assert p.last_review_tool_progress == (1, 0)
        assert p.official_review_receipt is None and not p._flights


@pytest.mark.parametrize("stop", ["close", "preempt", "expire"])
def test_an_abandoned_waiter_cannot_evict_the_next_owners_prefix(monkeypatch, stop):
    # Order the two grants at the lock handoff without a race or a wall-clock timeout.
    endpoints = Local(1)
    p = gateway.OfficialReviewProvider(endpoints, None, wire.CHAT)
    p.begin_decision()
    session = gateway._ReviewExchange(p, gate.PROMPT, {}, None, p._remaining, gate.BINDING, tools=(_tool()[0],))
    other = inference_slot.Scope()
    with endpoints.slot.turn(other, 1) as turn:
        turn.complete = True
    lock = endpoints.slot._lock

    class Handoff:
        def acquire(self, **kwargs):
            if stop == "close":
                session.close()
            elif stop == "preempt":
                p.preempt()
            else:
                p.deadline = 0
            return lock.acquire(**kwargs)

        release = lock.release

    with monkeypatch.context() as patch:
        patch.setattr(endpoints.slot, "_lock", Handoff())
        with pytest.raises(trial.ProviderError, match="deadline reached" if stop == "expire" else "lease ended"):
            session._ask(b"{}", gate._native_request([gate.USER]), None)
    with endpoints.slot.turn(other, 0) as next_turn:
        assert next_turn.reuse
    assert not p._flights


@pytest.mark.parametrize("overlap", [False, True])
def test_a_copied_ticket_context_cannot_regrant_a_pair_after_lease_exit(overlap):
    with workers() as (p, seen, _, _):
        store = {}
        with trial.keeping_first_answers(store, "r1"):
            trial.first_answers(p, *QUESTION, None, overlap=overlap)
            old = copy_context()
        assert p._first_review is None
        with pytest.raises(trial.ProviderError):
            old.run(trial.first_answers, p, *QUESTION, lambda: True, overlap=overlap)
        assert p._first_review is None and not p.first_transport
        assert all(len(seen[tag]) == 1 for tag in ROLES)


@pytest.mark.parametrize("overlap", [False, True])
def test_a_pair_retired_during_the_live_check_cannot_be_restored(overlap):
    with workers() as (p, seen, _, _):
        store = {}
        with trial.keeping_first_answers(store, "r1"):
            trial.first_answers(p, *QUESTION, None, overlap=overlap)

            def retired():
                store.clear()
                return True

            with pytest.raises(trial.ProviderError):
                trial.first_answers(p, *QUESTION, retired, overlap=overlap)
            assert not store and not p.first_transport and p._first_review is None
            assert all(len(seen[tag]) == 1 for tag in ROLES)


def test_import_queue_opts_in_per_lease_and_keeps_the_same_review(client, make_case, runtime, monkeypatch):
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_decisions_import_queue import NO_DIRECTION, staged
    from test_decisions_review import Runtime, direction_attempt
    from test_official_review_tools import hands_in
    from test_official_review_transport import _model, _reply

    class Paired(Runtime):
        @contextmanager
        def lease(self, roles):
            with super().lease(roles) as provider, trial.paired_first_validation(provider):
                yield provider

    # Observe the real sends and first reads, without replacing any decision function.
    order = []

    class Connection(trial.HTTPConnection):
        def request(self, method, route, *args, **kwargs):
            super().request(method, route, *args, **kwargs)
            if route == "/v1/systemone":
                order.append(("sent", self.port))

        def getresponse(self):
            if self.port in (one, two):
                order.append(("read", self.port))
            return super().getresponse()

    monkeypatch.setattr(trial, "HTTPConnection", Connection)

    def reply(choice):
        data = {"usage": {"input_tokens": 31, "output_tokens": 0},
                "answers": {"choice": {"choice": choice, "confidence": .91}}}
        return _reply(gate._compact(data).encode(), mime="application/json")

    recordings = []
    with gate._model([reply("direction")] * 2) as (one, a), gate._model([reply("NONE")] * 2) as (two, b):
        endpoints = dict(zip(ROLES, [("127.0.0.1", one), ("127.0.0.1", two)]))
        for paired in (False, True):
            order.clear()
            replies = [gate.says({"choice": "direction"}), calls("column_cell", {"column": 3, "row": 6}),
                       hands_in("direction")]
            with _model(replies, endpoints) as (provider, seen):
                runtime(provider)
                if paired:
                    client.app.state.model_runtime = Paired(provider)
                case = make_case("Synthetic paired" if paired else "Synthetic serial")
                view = preview(client, case, NO_DIRECTION)
                assert import_queue.settle(client.app, 15)
                assert order == ([("sent", one), ("sent", two), ("read", one), ("read", two)] if paired else
                                 [("sent", one), ("read", one), ("sent", two), ("read", two)])
                assert direction_attempt(case) == ("undecided", "review_vote_unmeasured", False, 1)
                assert staged(client, case, view).raise_for_status().json()["decisions"] == []
                assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0
                assert len(seen) == 3 and "tools" not in seen[0]
                assert "原生响应 JSON" not in seen[0]["messages"][0]["content"]
                assert seen[1]["messages"][0]["content"].count("原生响应 JSON") == 2
                assert 'R6C3="D"' in seen[2]["messages"][-1]["content"]
                assert provider.last_review_tool_progress == (1, 1) and provider._first_review is None
                recordings.append((seen.raw, seen.tokenized, provider.official_review_receipt["firsts"]))
    assert len(a) == len(b) == 2 and a.raw == b.raw and a.raw[0] == a.raw[1]
    assert recordings[0] == recordings[1]


def test_validation_preserves_whole_heading_units_across_yields_and_separates_serial():
    from app.services.decisions import heading_meaning as headings
    from test_decisions_import_queue import first_endpoints

    sent, store = [], {}

    def answer(role, state, question, options):
        sent.append((role, tuple(options)))
        return "OWN", .93

    places = [("查询用卡", "every_row"), ("原销户卡号", "every_row")]

    def ask(paired, live=lambda: True):
        p = gateway.OfficialReviewProvider(endpoints, None, wire.CHAT)
        with trial.paired_first_validation(p) if paired else nullcontext():
            p.begin_decision()
            with trial.keeping_first_answers(store, "r1"):
                result = headings.ask(p, headings.OWN_NUMBER, places, live)
                assert p._first_review is None and not p.first_transport
                return result

    with first_endpoints(answer) as endpoints:
        assert ask(True, lambda: len(sent) < 6) is None and not store
        sent.clear()
        measured = ask(True)
        assert len(sent) == 8 and len(store) == 4
        assert all(entry is not None for entry in store.values())
        repeated = ask(True)
        assert [r.receipt() for r in repeated] == [r.receipt() for r in measured]
        assert len(sent) == 8
        assert ask(False) == measured and len(sent) == 16
        assert ask(True) == measured and len(sent) == 24


def test_validation_requires_the_same_live_source_decision_and_never_runs_frozen(monkeypatch):
    with workers() as (p, seen, _, _):
        with trial.paired_first_validation(p):
            with pytest.raises(trial.ProviderError):
                trial.first_answers(p, *QUESTION, None)
            with trial.keeping_first_answers({}, "r1"), pytest.raises(trial.ProviderError):
                other = gateway.OfficialReviewProvider(p.endpoints, None, wire.CHAT)
                other.begin_decision()
                trial.first_answers(other, *QUESTION, None)
            with pytest.raises(trial.ProviderError), trial.keeping_first_answers({}, "r1"):
                trial.first_answers(p, *QUESTION, None)
        monkeypatch.setattr(trial.sys, "frozen", True, raising=False)
        with pytest.raises(trial.ProviderError), trial.paired_first_validation(p):
            pytest.fail("distributed comparison")
        with pytest.raises(trial.ProviderError):
            trial.first_answers(p, *QUESTION, None, overlap=True)
        assert not seen and not p._flights


def test_a_different_ticket_cannot_use_the_old_grant_or_cached_replies():
    with workers() as (p, seen, _, _):
        store = {}
        with trial.keeping_first_answers(store, "r1"):
            decision = SimpleNamespace(first=trial.first_answers(p, *QUESTION, None, overlap=True))
            body = trial._first_packet(*QUESTION)
            with trial.keeping_first_answers({}, "r1"), pytest.raises(trial.ProviderError):
                trial.first_review(p, decision, body, None)
            assert trial.first_review(p, decision, body, None).pair.answers is decision.first
        # Simulate a successor ticket inheriting entries, even for byte-identical questions.
        with trial.keeping_first_answers(dict(store), "r1"), pytest.raises(trial.ProviderError):
            trial.first_answers(p, *QUESTION, None, overlap=True)
        assert not p.first_transport and p._first_review is None
        assert all(len(seen[tag]) == 1 for tag in ROLES)


def test_a_ticket_retired_during_the_blind_turn_has_no_second_grant():
    with workers() as (p, _, _, _):
        store = {}
        with trial.keeping_first_answers(store, "r1"):
            decision = SimpleNamespace(first=trial.first_answers(p, *QUESTION, None))
            body = trial._first_packet(*QUESTION)
            trial.first_review(p, decision, body, None).blind = decision
            store.clear()
            with pytest.raises(trial.ProviderError):
                trial.first_review(p, decision, body, None, after_blind=True)
            assert p._first_review is None


def test_paired_validation_can_resume_with_only_the_reviewer_and_needs_a_new_blind_turn():
    # Neither worker replies until both have their question. A resumed lease
    # has no first endpoints at all, just the original ticket's complete pair.
    store = {}
    body = trial._first_packet(*QUESTION)

    def active():
        return True

    with workers(wait_both=True) as (p, seen, _, errors), trial.paired_first_validation(p):
        with trial.keeping_first_answers(store, "r1"):
            old = SimpleNamespace(first=trial.first_answers(p, *QUESTION, active))
            trial.first_review(p, old, body, active).blind = old
            p.preempt()
            assert not errors and all(len(seen[tag]) == 1 for tag in ROLES)
            assert not p._flights and p._first_review is None
    resumed = gateway.OfficialReviewProvider({}, None, wire.CHAT)
    with trial.paired_first_validation(resumed):
        resumed.begin_decision()
        with trial.keeping_first_answers(store, "r1"):
            new = SimpleNamespace(first=trial.first_answers(resumed, *QUESTION, active))
            assert new.first == old.first and new.first is not old.first
            with pytest.raises(trial.ProviderError):
                trial.first_review(resumed, old, body, active, after_blind=True)
            with pytest.raises(trial.ProviderError):
                trial.first_review(resumed, new, body, active, after_blind=True)
            trial.first_review(resumed, new, body, active).blind = new
            assert trial.first_review(resumed, new, body, active, after_blind=True).blind is new
            assert resumed._first_review is None


def test_slot_wait_checks_cancellation_without_restarting_its_timeout(monkeypatch):
    elapsed, waits = [0.0], []
    slot = inference_slot.Slot()

    class Busy:
        def acquire(self, *, timeout):
            assert 0 < timeout <= .1 and len(waits) < 4
            waits.append(timeout)
            elapsed[0] += timeout
            return False

    def check():
        elapsed[0] += .02  # Time spent checking also uses the original budget.

    monkeypatch.setattr(slot, "_lock", Busy())
    monkeypatch.setattr(inference_slot, "monotonic", lambda: elapsed[0])
    with pytest.raises(TimeoutError), slot.turn(None, .27, check_waiter=check):
        pytest.fail("acquired a busy slot")
    assert waits == pytest.approx([.1, .1, .03])
    assert elapsed[0] == pytest.approx(.27)

    def cancelled():
        raise trial.ProviderError("model lease ended")

    waits.clear()
    with pytest.raises(trial.ProviderError), slot.turn(None, 1800, check_waiter=cancelled):
        pytest.fail("waited after cancellation")
    assert waits == [.1]


def test_nested_validation_cannot_pick_up_an_unrelated_serial_store():
    # A nested store for a heading must come from this validation's own
    # revision, never an independent serial ticket with identical bytes.
    with workers() as (p, seen, _, _):
        serial = {}
        with trial.keeping_first_answers(serial, "r1"):
            trial.first_answers(p, *QUESTION, None)
        with trial.paired_first_validation(p), trial.keeping_first_answers({}, "r1"):
            with pytest.raises(trial.ProviderError), trial.keeping_first_answers(serial, "r1"):
                trial.first_answers(p, *QUESTION, None)
        assert len(serial) == 1 and p._first_review is None
        assert all(len(seen[tag]) == 1 for tag in ROLES)


@pytest.mark.parametrize("overlap", [False, True])
def test_a_previous_attempt_cannot_replace_the_probabilities_of_a_retained_native_pair(overlap):
    # Stated's two tuple fields are immutable. Its extra attribute can be
    # rebound by the caller even when the mapping it originally held is read-only.
    with workers() as (p, seen, _, _):
        store = {}
        for _ in range(3):
            with trial.keeping_first_answers(store, "r1"):
                answers = trial.first_answers(p, *QUESTION, None, overlap=overlap)
                assert answers[ROLES[0]].probabilities == {"A": .75}
                answers[ROLES[0]].probabilities = {"A": .02}
        assert all(len(seen[tag]) == 1 for tag in ROLES)


def test_same_choice_and_confidence_cannot_substitute_different_native_probabilities(monkeypatch):
    with workers() as (p, _, _, _):
        send = p.single_choice

        def changed(*args):
            answer = send(*args)
            answer.probabilities = {"A": .02}
            return answer

        store = {}
        monkeypatch.setattr(p, "single_choice", changed)
        with trial.keeping_first_answers(store, "r1"), pytest.raises(trial.ProviderError, match="first answer mismatch"):
            trial.first_answers(p, *QUESTION, None)
        assert not store and not p.first_transport and p._first_review is None
