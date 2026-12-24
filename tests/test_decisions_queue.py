"""G2: the background 2+1 queue with a stand-in runtime. Synthetic only, no model process."""
from contextlib import contextmanager
import threading

import pytest

from app import db
from app.services.decisions import gates, queue as decision_queue, registry
from app.services.decisions.queue import Decision, Evidence, Pending
from app.services.desktop_model_trial import Choice, ProviderError


class Runtime:
    def __init__(self, state="ready", reason=None, fail=None):
        self.state, self.reason, self.fail = state, reason, fail
        self.leases = []

    def status(self):
        return {"state": self.state, "reason": self.reason}

    def facts(self):
        return {"parameters_sha256": "p" * 64, "weights": {"d1-2b": "w1", "d3-nano": "w2", "qwen35-9b": "w3"}}

    @contextmanager
    def lease(self, roles):
        self.leases.append(tuple(roles))
        if self.fail is not None:
            raise self.fail
        yield f"provider-{len(self.leases)}"


class Domain:
    """One synthetic import column question with controllable callbacks."""

    def __init__(self, case_id, position="m1:h2:c5", *, first=(("C5", 0.9), ("C5", 0.8)), proof=None):
        self.case_id, self.position = case_id, position
        self.revision, self.digest = "rev-1", "d" * 64
        self.first, self.proof = first, proof
        self.adopted, self.asked = [], []
        self.during_answer = None

    def evidence(self):
        return Evidence({"source_revision": "src-1", "analysis_revision": self.revision,
                         "preview_revision": "pv-1", "policy": "synthetic-v1", "packet_version": "1",
                         "question_version": "1", "threshold": "0.75"}, self.digest)

    def answer(self, provider, evidence):
        self.asked.append((provider, evidence))
        if self.during_answer:
            self.during_answer()
        first = {"d1-2b": Choice(*self.first[0]), "d3-nano": Choice(*self.first[1])}
        return Decision(gates.first_agreement(first, threshold=0.75, abstain={"DEFER"}), first,
                        {"sent_columns": 4, "truncated": 0}, "e" * 64, payload="C5")

    def adopt(self, decision, evidence):
        if self.proof:
            return self.proof
        self.adopted.append((decision.payload, evidence))
        return None

    def item(self):
        return Pending(self.case_id, "import", self.position, self.evidence, self.answer, self.adopt)


@pytest.fixture
def make_queue():
    queues = []

    def create(runtime):
        queues.append(decision_queue.DecisionQueue(lambda: runtime))
        return queues[-1]

    yield create
    for queue in queues:
        queue.close()


def run(queue, *items, front=False):
    submitted = [queue.submit(item, front=front) for item in items]
    assert queue.wait_idle(10)
    return submitted


def receipt(domain):
    rows = db.q_raw("select outcome, reason, gate_passed, counts_json, material_sha256, runtime_revision "
                    "from model_attempts where case_id=? and position=?", [domain.case_id, domain.position])
    return rows[-1] if rows else None


def test_agreeing_confident_answers_are_adopted_once_per_binding(make_queue, make_case):
    runtime = Runtime()
    queue = make_queue(runtime)
    domain = Domain(make_case())
    assert run(queue, domain.item()) == [True]
    assert domain.adopted == [("C5", domain.evidence())]
    assert runtime.leases == [("d1-2b", "d3-nano")]
    row = receipt(domain)
    assert (row["outcome"], row["reason"], row["gate_passed"]) == ("adopted", None, True)
    assert row["counts_json"] == '{"sent_columns":4,"truncated":0}' and row["runtime_revision"].startswith("rt-")
    # Settled for this binding: not asked again, even on the user's click.
    assert run(queue, domain.item(), front=True) == [False]
    assert len(domain.asked) == 1
    # A changed packet is a new question.
    domain.digest = "f" * 64
    assert run(queue, domain.item()) == [True]
    assert len(domain.asked) == 2


@pytest.mark.parametrize("first, reason", [
    ((("C5", 0.9), ("C3", 0.9)), "first_disagree"),
    ((("C5", 0.9), ("C5", 0.5)), "confidence_below_gate"),
    ((("DEFER", 0.9), ("DEFER", 0.9)), "first_abstained"),
])
def test_an_answer_that_misses_the_gate_stays_pending_and_writes_nothing(make_queue, make_case, first, reason):
    queue = make_queue(Runtime())
    domain = Domain(make_case(), first=first)
    run(queue, domain.item())
    assert domain.adopted == []
    assert (receipt(domain)["outcome"], receipt(domain)["reason"], receipt(domain)["gate_passed"]) == (
        "undecided", reason, False)


def test_a_missing_confidence_is_a_failed_reply_asked_again_on_the_users_click(make_queue, make_case):
    domain = Domain(make_case(), first=(("C5", 0.9), ("C5", None)))
    queue = make_queue(Runtime())
    run(queue, domain.item())
    assert domain.adopted == []
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("failed", "confidence_invalid")
    assert run(queue, domain.item(), front=True) == [True]


@pytest.mark.parametrize("domain", ["pair", "trace"])
def test_suggestion_only_card_never_calls_the_business_writer(make_queue, make_case, domain):
    question = Domain(make_case())
    item = question.item()
    item.domain = domain
    item.suggestion_only = True
    assert run(make_queue(Runtime()), item) == [True]
    assert question.asked and not question.adopted
    row = receipt(question)
    assert (row["outcome"], row["reason"], row["gate_passed"]) == ("undecided", "suggestion_only", True)


def test_a_failed_program_proof_keeps_the_item_pending(make_queue, make_case):
    queue = make_queue(Runtime())
    domain = Domain(make_case(), proof="proof_failed")
    run(queue, domain.item())
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("undecided", "proof_failed")


@pytest.mark.parametrize("state, reason", [("unavailable", "insufficient_memory"),
                                           ("unavailable", "models_missing"),
                                           ("unavailable", "runtime_absent")])
def test_a_runtime_that_is_not_ready_records_model_not_enabled_without_a_lease(make_queue, make_case, state, reason):
    runtime = Runtime(state, reason)
    queue = make_queue(runtime)
    domain = Domain(make_case())
    run(queue, domain.item())
    assert runtime.leases == [] and domain.asked == []
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("not_enabled", "model_not_enabled")
    # No retry loop: it is asked again only when something triggers it, and costs no model call.
    runtime.state = "ready"
    assert run(queue, domain.item()) == [True]
    assert domain.adopted


def test_the_applications_queue_without_a_runtime_is_not_enabled(client, make_case):
    queue = decision_queue.for_app(client.app)
    assert decision_queue.for_app(client.app) is queue
    domain = Domain(make_case())
    run(queue, domain.item())
    assert domain.asked == []
    assert receipt(domain)["outcome"] == "not_enabled"
    queue.close()
    del client.app.state.decision_queue


@pytest.mark.parametrize("reason", ["insufficient_memory", "models_missing"])
def test_a_lease_the_machine_cannot_serve_is_not_enabled(make_queue, make_case, reason):
    class Unavailable(ProviderError):
        pass

    error = Unavailable("x")
    error.reason = reason
    queue = make_queue(Runtime(fail=error))
    domain = Domain(make_case())
    run(queue, domain.item())
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("not_enabled", "model_not_enabled")


def test_a_failed_lease_is_asked_again_three_times_and_then_only_by_the_user(make_queue, make_case):
    class Unavailable(ProviderError):
        reason = "runtime_failed"

    runtime = Runtime(fail=Unavailable("x"))
    queue = make_queue(runtime)
    domain = Domain(make_case())
    # Models that do not start say nothing about the question. It is asked again on its next trigger,
    for _ in range(3):
        assert run(queue, domain.item()) == [True]
        assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("not_enabled", "model_not_enabled")
    # but not time after time: then it is the user's to ask.
    assert run(queue, domain.item()) == [True]
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("failed", "runtime_failed")
    assert run(queue, domain.item()) == [False]
    runtime.fail = None
    assert run(queue, domain.item(), front=True) == [True]
    assert domain.adopted


@pytest.mark.parametrize("change", ["analysis", "digest"])
def test_a_changed_binding_while_answering_discards_the_result(make_queue, make_case, change):
    queue = make_queue(Runtime())
    domain = Domain(make_case())

    def edit():
        if change == "analysis":
            domain.revision = "rev-2"
        else:
            domain.digest = "0" * 64

    domain.during_answer = edit
    run(queue, domain.item())
    assert domain.adopted == []
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("stale", "evidence_changed")


def test_switching_cases_drops_queued_items_and_refuses_the_running_one(make_queue, make_case):
    queue = make_queue(Runtime())
    case = make_case()
    release = threading.Event()
    running = Domain(case, "m1:h2:c5")
    running.during_answer = release.wait
    waiting = Domain(case, "m1:h2:c6")
    other = Domain(make_case("Synthetic other case"), "m1:h2:c5")
    assert queue.submit(running.item()) and queue.submit(waiting.item()) and queue.submit(other.item())
    for _ in range(100):
        if queue.state(case)["pending"][0]["position"] == "m1:h2:c5" and running.asked:
            break
        threading.Event().wait(0.02)
    assert queue.state(case) == {"busy": True, "listing": False, "waiting": None,
                                 "pending": [{"domain": "import", "position": "m1:h2:c5"},
                                             {"domain": "import", "position": "m1:h2:c6"}]}
    queue.drop_case(case)
    release.set()
    assert queue.wait_idle(10)
    assert running.adopted == waiting.asked == [] and other.adopted
    assert (receipt(running)["outcome"], receipt(running)["reason"]) == ("stale", "case_changed")
    assert receipt(waiting) is None
    assert queue.state(case) == {"busy": False, "listing": False, "waiting": None, "pending": []}


def test_items_run_one_at_a_time_and_a_user_click_goes_first(make_queue, make_case):
    queue = make_queue(Runtime())
    case = make_case()
    release, order, active = threading.Event(), [], []

    def domain(position):
        value = Domain(case, position)

        def answer():
            active.append(position)
            assert len(active) == 1, "two decisions ran together"
            order.append(position)
            if position == "m1:h2:c1":
                release.wait()
            active.remove(position)

        value.during_answer = answer
        return value

    first, second, clicked = domain("m1:h2:c1"), domain("m1:h2:c2"), domain("m1:h2:c3")
    assert queue.submit(first.item())
    while not order:
        threading.Event().wait(0.01)
    assert queue.submit(second.item()) and queue.submit(clicked.item(), front=True)
    assert not queue.submit(second.item())
    release.set()
    assert queue.wait_idle(10)
    assert order == ["m1:h2:c1", "m1:h2:c3", "m1:h2:c2"]


def test_the_queue_yields_to_a_bulk_import(make_queue, make_case, monkeypatch):
    queue = make_queue(Runtime())
    domain = Domain(make_case())
    monkeypatch.setattr(db, "_busy", True)
    assert queue.submit(domain.item())
    assert not queue.wait_idle(0.5) and domain.asked == []
    monkeypatch.setattr(db, "_busy", False)
    assert queue.wait_idle(10) and domain.adopted


def test_an_item_that_cannot_be_asked_is_recorded_without_a_model_call(make_queue, make_case):
    runtime = Runtime()
    queue = make_queue(runtime)
    domain = Domain(make_case())
    domain.evidence = lambda: decision_queue.OVER_BUDGET
    assert queue.submit(domain.item()) is False
    assert runtime.leases == []
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("over_budget", "input_over_budget")


def test_a_failing_domain_callback_does_not_stop_the_queue(make_queue, make_case):
    queue = make_queue(Runtime())
    case = make_case()
    broken, healthy = Domain(case, "m1:h2:c1"), Domain(case, "m1:h2:c2")
    broken.during_answer = lambda: 1 / 0
    run(queue, broken.item(), healthy.item())
    assert (receipt(broken)["outcome"], receipt(broken)["reason"]) == ("failed", "decision_error")
    assert healthy.adopted


def test_a_question_that_changed_while_queued_takes_no_model(make_queue, make_case, monkeypatch):
    runtime = Runtime()
    queue = make_queue(runtime)
    domain = Domain(make_case())
    monkeypatch.setattr(db, "_busy", True)
    assert queue.submit(domain.item())
    domain.revision = "rev-2"
    monkeypatch.setattr(db, "_busy", False)
    assert queue.wait_idle(10)
    assert runtime.leases == [] and domain.asked == []
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("stale", "evidence_changed")


def test_a_failed_adoption_writes_neither_the_decision_nor_an_adopted_receipt(make_queue, make_case):
    queue = make_queue(Runtime())
    domain = Domain(make_case())

    def adopt(decision, evidence):
        db.x("insert into model_attempts values (?,?,?,?,?,?,?,?,?,?,current_timestamp)",
             [domain.case_id, "import", "m9:written", "0" * 64, "adopted", None, True, "{}", None, None])
        raise RuntimeError("SYN-ORIGINAL-VALUE")

    domain.adopt = adopt
    run(queue, domain.item())
    assert db.q_raw("select count(*) as n from model_attempts where position='m9:written'")[0]["n"] == 0
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("failed", "decision_error")


def test_a_broken_receipt_does_not_stop_the_queue_and_logs_no_values(make_queue, make_case, monkeypatch, caplog):
    queue = make_queue(Runtime())
    case = make_case()
    broken, healthy = Domain(case, "m1:h2:c1"), Domain(case, "m1:h2:c2")
    broken.during_answer = lambda: (_ for _ in ()).throw(ValueError("SYN-ORIGINAL-VALUE"))
    original = registry.record

    def record(case_id, domain, position, **values):
        if position == "m1:h2:c1":
            raise RuntimeError("SYN-ORIGINAL-VALUE")
        return original(case_id, domain, position, **values)

    monkeypatch.setattr(registry, "record", record)
    run(queue, broken.item(), healthy.item())
    assert healthy.adopted
    assert "SYN-ORIGINAL-VALUE" not in caplog.text and "ValueError" in caplog.text


def test_a_deleted_case_keeps_no_receipt_of_its_running_item(make_queue, make_case):
    queue = make_queue(Runtime())
    domain = Domain(make_case())

    def delete():
        with db.transaction() as con:
            registry.delete_case(con, domain.case_id)
            con.execute("delete from cases where id=?", [domain.case_id])

    domain.during_answer = delete
    run(queue, domain.item())
    assert receipt(domain) is None


def test_the_runtime_revision_follows_the_static_server_build_not_running_processes():
    class Facts:
        def __init__(self, **facts):
            self.value = facts

        def facts(self):
            return self.value

    base = {"parameters_sha256": "p" * 64, "weights": {"d1-2b": "w1"}, "backend": "cpu"}
    revision = decision_queue.runtime_revision(Facts(**base, build="b12548"))
    assert revision == decision_queue.runtime_revision(Facts(**base, build="b12548", server_build={"d1-2b": "x"}))
    assert revision != decision_queue.runtime_revision(Facts(**base, build="b12600"))
    for other in ({"parameters_sha256": "q" * 64}, {"weights": {"d1-2b": "w2"}}, {"backend": "vulkan"}):
        assert revision != decision_queue.runtime_revision(Facts(**{**base, **other}, build="b12548"))
    # The processor's worker counts decide how fast an answer comes, not the answer.
    assert revision == decision_queue.runtime_revision(Facts(**base, build="b12548", threads=2, qwen_threads=8))
    assert decision_queue.runtime_revision(Facts()) is None


def test_the_first_answers_have_a_revision_of_their_own():
    facts = {"parameters_sha256": "p" * 64, "first_parameters_sha256": "f" * 64, "backend": "cpu", "build": "b12548",
             "weights": {"d1-2b": "w1", "d3-nano": "w2", "qwen35-9b": "w3"}, "threads": 4}
    revision = decision_queue.first_revision(facts)
    assert revision.startswith("fa-")
    for same in ({"parameters_sha256": "q" * 64}, {"backend": "vulkan"}, {"threads": 1},
                 {"weights": {**facts["weights"], "qwen35-9b": "w4"}}):
        assert decision_queue.first_revision({**facts, **same}) == revision
    for other in ({"first_parameters_sha256": "g" * 64}, {"build": "b12600"},
                  {"weights": {**facts["weights"], "d1-2b": "w4"}}, {"weights": {**facts["weights"], "d3-nano": "w4"}}):
        assert decision_queue.first_revision({**facts, **other}) != revision
    assert decision_queue.first_revision({"build": "b12548"}) is None


# ---- Astra review of f7fc65e (2026-12-10): retries, bindings and refusals.

def test_an_incomplete_reply_is_retried_even_when_the_two_answers_differ(make_queue, make_case):
    queue = make_queue(Runtime())
    domain = Domain(make_case(), first=(("C6", 0.9), ("C7", None)))
    run(queue, domain.item())
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("failed", "confidence_invalid")
    domain.first = (("C6", 0.8), ("C6", 0.8))
    assert run(queue, domain.item(), front=True) == [True]
    assert domain.adopted


@pytest.mark.parametrize("reason, outcome, retried_by", [
    ("confidence_invalid", "failed", "click"),
    ("stale", "stale", "trigger"),
    ("model_not_enabled", "not_enabled", "trigger"),
    ("first_disagree", "undecided", None),
])
def test_a_reason_returned_by_the_domain_follows_the_same_retry_rule(make_queue, make_case, reason, outcome, retried_by):
    queue = make_queue(Runtime())
    domain = Domain(make_case())
    answer = domain.answer
    domain.answer = lambda provider, evidence: reason
    run(queue, domain.item())
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == (outcome, reason)
    domain.answer = answer
    if retried_by == "trigger":
        assert run(queue, domain.item()) == [True]
    else:
        assert run(queue, domain.item()) == [False]
        assert run(queue, domain.item(), front=True) == [retried_by == "click"]
    assert bool(domain.adopted) is (retried_by is not None)


def test_a_binding_without_the_agreed_keys_is_refused(make_queue, make_case):
    queue = make_queue(Runtime())
    domain = Domain(make_case())
    evidence = domain.evidence

    def without(key):
        value = evidence()
        return Evidence({k: v for k, v in value.binding.items() if k != key}, value.digest)

    for key in ("threshold", "preview_revision", "question_version"):
        domain.evidence = lambda key=key: without(key)
        with pytest.raises(ValueError, match=key):
            queue.submit(domain.item())
    assert domain.asked == []


def test_a_new_threshold_is_a_new_question(make_queue, make_case):
    queue = make_queue(Runtime())
    domain = Domain(make_case(), first=(("C6", 0.8), ("C6", 0.8)))
    evidence = domain.evidence

    def at(threshold):
        value = evidence()
        return Evidence({**value.binding, "threshold": threshold}, value.digest)

    domain.evidence = lambda: at("0.90")
    answer = domain.answer
    domain.answer = lambda provider, ev: "confidence_below_gate"
    run(queue, domain.item())
    assert receipt(domain)["outcome"] == "undecided"
    domain.answer, domain.evidence = answer, lambda: at("0.75")
    assert run(queue, domain.item()) == [True] and domain.adopted


def test_a_new_binding_asked_while_the_old_one_runs_is_decided_next(make_queue, make_case):
    queue = make_queue(Runtime())
    domain = Domain(make_case())
    release = threading.Event()
    domain.during_answer = release.wait
    assert queue.submit(domain.item())
    while not domain.asked:
        threading.Event().wait(0.01)
    old = domain.evidence()
    domain.digest = "f" * 64
    assert queue.submit(domain.item(), front=True) is True
    assert queue.submit(domain.item(), front=True) is False
    domain.during_answer = None
    release.set()
    assert queue.wait_idle(10)
    assert [evidence.digest for _, evidence in domain.adopted] == ["f" * 64]
    assert [evidence for _, evidence in domain.asked] == [old, domain.evidence()]


def test_a_refused_adoption_rolls_back_what_the_domain_wrote(make_queue, make_case):
    queue = make_queue(Runtime())
    domain = Domain(make_case())

    def adopt(decision, evidence):
        db.x("insert into model_attempts values (?,?,?,?,?,?,?,?,?,?,current_timestamp)",
             [domain.case_id, "import", "m9:written", "0" * 64, "adopted", None, True, "{}", None, None])
        return "proof_failed"

    domain.adopt = adopt
    run(queue, domain.item())
    assert db.q_raw("select count(*) as n from model_attempts where position='m9:written'")[0]["n"] == 0
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("undecided", "proof_failed")


def test_the_queued_binding_is_a_copy_the_domain_cannot_change(make_queue, make_case, monkeypatch):
    queue = make_queue(Runtime())
    domain = Domain(make_case())
    live = dict(domain.evidence().binding)
    domain.evidence = lambda: Evidence(live, domain.digest)
    monkeypatch.setattr(db, "_busy", True)
    item = domain.item()
    assert queue.submit(item)
    live["preview_revision"] = "pv-2"
    assert item.snapshot.binding["preview_revision"] == "pv-1"
    with pytest.raises(TypeError):
        item.snapshot.binding["preview_revision"] = "pv-3"
    monkeypatch.setattr(db, "_busy", False)
    assert queue.wait_idle(10)
    assert domain.asked == [] and receipt(domain)["reason"] == "evidence_changed"


def test_deleting_a_case_stops_its_queued_decisions(client, make_case):
    case = make_case("Synthetic deleted case")
    runtime = Runtime()
    client.app.state.model_runtime = runtime
    queue = decision_queue.for_app(client.app)
    try:
        domain = Domain(case)
        db.set_busy(True)
        assert queue.submit(domain.item())
        assert client.delete(f"/api/cases/{case}").status_code == 200
        db.set_busy(False)
        assert queue.wait_idle(10)
        assert domain.asked == [] and runtime.leases == []
        assert queue.state(case) == {"busy": False, "listing": False, "waiting": None, "pending": []}
    finally:
        db.set_busy(False)
        queue.close()
        del client.app.state.decision_queue
        del client.app.state.model_runtime


def test_resubmitting_the_running_item_never_rebinds_its_answer(make_queue, make_case):
    queue = make_queue(Runtime())
    domain = Domain(make_case())
    release = threading.Event()
    domain.during_answer = release.wait
    item = domain.item()
    assert queue.submit(item)
    while not domain.asked:
        threading.Event().wait(0.01)
    asked, binding = item.snapshot, item.binding_sha256
    domain.digest = "f" * 64
    assert queue.submit(item, front=True) is False
    assert (item.snapshot, item.binding_sha256) == (asked, binding)
    release.set()
    assert queue.wait_idle(10)
    # Answered on the old packet, which changed: nothing adopted, recorded against the old binding.
    assert domain.adopted == []
    row = db.q_raw("select outcome, reason from model_attempts where binding_sha256=?", [binding])
    assert row == [{"outcome": "stale", "reason": "evidence_changed"}]


def test_a_newer_binding_from_the_background_does_not_jump_the_queue(make_queue, make_case):
    queue = make_queue(Runtime())
    case = make_case()
    release, order = threading.Event(), []
    running, other = Domain(case, "m1:h2:c1"), Domain(case, "m1:h2:c2")
    running.during_answer = lambda: (order.append("c1"), release.wait())
    other.during_answer = lambda: order.append("c2")
    assert queue.submit(running.item())
    while not order:
        threading.Event().wait(0.01)
    assert queue.submit(other.item())
    running.digest = "f" * 64
    running.during_answer = lambda: order.append("c1-new")
    assert queue.submit(running.item())
    release.set()
    assert queue.wait_idle(10)
    assert order == ["c1", "c2", "c1-new"]


def test_native_request_cut_off_at_its_deadline_preserves_the_timeout(make_queue, make_case):
    class Expired(Runtime):
        @contextmanager
        def lease(self, roles):
            self.deadline = 0
            yield self

    domain = Domain(make_case())

    def transport_error(*_):
        raise ProviderError("model transport or response failed")

    domain.answer = transport_error
    queue = make_queue(Expired())
    run(queue, domain.item())
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("failed", "model_timeout")
    assert not domain.adopted


@pytest.mark.parametrize("finish", ["completed", "revoked", "drop_case"])
def test_in_memory_review_successor_is_bound_to_its_own_authority(make_queue, make_case, finish):
    case = make_case()
    engine = make_queue(Runtime())
    entered, release = threading.Event(), threading.Event()
    old, superseded, fresh = (Domain(case, "step:0:1:target:row:2") for _ in range(3))
    old.during_answer = lambda: (entered.set(), release.wait(10))

    def card(domain):
        item = domain.item()
        item.domain = "trace"
        item.review_owner = domain
        return item

    try:
        assert engine.submit(card(old), front=True)
        assert entered.wait(5)
        assert engine.submit(card(superseded), front=True)
        assert engine.submit(card(fresh), front=True)
        # A second read by either of the active tickets cannot replace the successor.
        assert not engine.submit(card(old), front=True)
        assert not engine.submit(card(fresh), front=True)
        if finish == "revoked":
            old.revision = "expired"
        if finish == "drop_case":
            engine.drop_case(case)
    finally:
        release.set()
    assert engine.wait_idle(10)
    assert not superseded.asked
    assert bool(old.adopted) is (finish == "completed")
    assert bool(fresh.asked) is bool(fresh.adopted) is (finish == "revoked")
    assert len(db.q_raw("select 1 from model_attempts where case_id=?", [case])) == 1


@pytest.mark.parametrize("domain,position", [("pair", "group:aa"), ("trace", "step:0:1:target")])
def test_another_processor_keeps_the_receipt_of_an_unchanged_question(
        make_case, make_queue, domain, position):
    runtime = Runtime()
    facts = {**runtime.facts(), "threads": 4}
    runtime.facts = lambda: dict(facts)
    queue = make_queue(runtime)
    question = Domain(make_case(), position, first=(("C5", .91), ("C5", .69)))
    item = question.item()
    item.domain = domain
    item.review_owner = object()
    assert run(queue, item, front=True) == [True]
    assert receipt(question)["reason"] == "confidence_below_gate"
    facts |= {"threads": 2, "qwen_threads": 8}
    assert run(queue, item, front=True) == [False]
    assert len(question.asked) == 1
    facts["weights"] = {**facts["weights"], "d1-2b": "another file"}
    assert run(queue, item, front=True) == [True]
    assert len(question.asked) == 2
    assert not question.adopted


class Conversing(Runtime):
    """A runtime whose review model the foreground conversation may take."""

    def __init__(self):
        super().__init__()
        self.blocked, self.preempted = False, False

    def background_blocked(self):
        return self.blocked

    def take_preempted(self):
        found, self.preempted = self.preempted, False
        return found


def test_the_queue_waits_while_the_conversation_has_the_model(make_queue, make_case):
    runtime = Conversing()
    runtime.blocked = True
    queue = make_queue(runtime)
    domain = Domain(make_case())
    assert queue.submit(domain.item())
    assert not queue.wait_idle(0.5) and domain.asked == [] and runtime.leases == []
    runtime.blocked = False
    assert queue.wait_idle(10) and domain.adopted


@pytest.mark.parametrize("ending", ["raises", "review_interrupted", "investigation_timeout"])
def test_an_item_that_gave_way_to_the_conversation_is_asked_again_and_keeps_no_receipt(make_queue, make_case, ending):
    runtime = Conversing()
    queue = make_queue(runtime)
    domain = Domain(make_case())
    answer, attempts = domain.answer, []

    def interrupted(provider, evidence):
        attempts.append(provider)
        if len(attempts) > 1:
            return answer(provider, evidence)
        # The conversation takes the model during the first attempt.
        runtime.preempted, runtime.blocked = True, True
        assert receipt(domain) is None
        if ending == "raises":
            raise ProviderError("model transport or response failed")
        decision = answer(provider, evidence)
        return Decision(decision.gate, decision.first, decision.counts, decision.material_sha256, decision.payload,
                        review=None, review_gate=gates.Gate(False, None, ending))

    domain.answer = interrupted
    assert queue.submit(domain.item())
    # Nothing is recorded for the interrupted attempt, and the item waits for the conversation to end.
    assert not queue.wait_idle(0.6)
    assert len(attempts) == 1 and receipt(domain) is None and domain.adopted == []
    runtime.blocked = False
    assert queue.wait_idle(10)
    assert len(attempts) == 2 and domain.adopted and receipt(domain)["outcome"] == "adopted"


def test_an_answer_is_not_thrown_away_because_the_conversation_came_late(make_queue, make_case):
    runtime = Conversing()
    queue = make_queue(runtime)
    domain = Domain(make_case(), first=(("C5", 0.9), ("C3", 0.8)))
    domain.during_answer = lambda: setattr(runtime, "preempted", True)
    run(queue, domain.item())
    # The two first answers disagreed on their own: that is the item's result, not an interruption.
    assert len(domain.asked) == 1 and receipt(domain)["reason"] == "first_disagree"


def test_switching_cases_forgets_an_item_waiting_to_be_asked_again(make_queue, make_case):
    runtime = Conversing()
    queue = make_queue(runtime)
    domain = Domain(make_case())

    def interrupted(provider, evidence):
        domain.asked.append(provider)
        runtime.preempted = True
        queue.drop_case(domain.case_id)
        raise ProviderError("model transport or response failed")

    domain.answer = interrupted
    run(queue, domain.item())
    assert len(domain.asked) == 1 and domain.adopted == []


class Cuttable:
    """A provider the queue can cut: `preempt` ends the attempt the way the real one does."""

    def __init__(self):
        self.preempted = threading.Event()

    def preempt(self):
        self.preempted.set()


class Leasing(Conversing):
    def __init__(self):
        super().__init__()
        self.providers = []
        self.waiting = None

    @contextmanager
    def lease(self, roles):
        self.leases.append(tuple(roles))
        self.providers.append(Cuttable())
        yield self.providers[-1]

    def background_wait(self):
        return self.waiting


def _first_answers_then(domain, after):
    """The domain asks its first answers through the shared helper, then runs `after(provider)`."""
    from app.services.desktop_model_trial import first_answers

    asked = []

    class Firsts:
        def single_choice(self, tag, material, question, options):
            asked.append(tag)
            return Choice(*domain.first[0 if tag == "d1-2b" else 1])

    def answer(provider, evidence):
        domain.asked.append((provider, evidence))
        first = first_answers(Firsts(), "合成材料", "合成问题", {"C5": "a", "C3": "b"}, None)
        after(provider)
        return Decision(gates.first_agreement(first, threshold=0.75, abstain={"DEFER"}), first,
                        {"sent_columns": 4, "truncated": 0}, "e" * 64, payload="C5")

    domain.answer = answer
    return asked


def test_an_item_cut_after_its_first_answers_is_asked_again_from_the_review_on(make_queue, make_case):
    runtime = Leasing()
    queue = make_queue(runtime)
    domain = Domain(make_case())

    def after(provider):
        if len(domain.asked) == 1:
            runtime.preempted, runtime.blocked = True, True
            raise ProviderError("model lease ended")

    asked = _first_answers_then(domain, after)
    assert queue.submit(domain.item())
    assert not queue.wait_idle(0.6) and receipt(domain) is None
    runtime.blocked = False
    assert queue.wait_idle(10) and domain.adopted
    # Both first models answered once; the second attempt loaded only the review model.
    assert asked == ["d1-2b", "d3-nano"]
    assert runtime.leases == [("d1-2b", "d3-nano"), ("qwen35-9b",)]


def test_a_first_answer_alone_is_not_kept(make_queue, make_case):
    from app.services import desktop_model_trial as models

    store, calls = {}, []

    class Half:
        def single_choice(self, tag, material, question, options):
            calls.append(tag)
            if tag == "d3-nano" and len(calls) == 2:
                raise ProviderError("model lease ended")
            return Choice("C5", 0.9)

    with models.keeping_first_answers(store, "rt-1"):
        with pytest.raises(ProviderError):
            models.first_answers(Half(), "材料", "问", {"C5": "a"}, None)
        assert store == {}
        first = models.first_answers(Half(), "材料", "问", {"C5": "a"}, None)
        assert calls == ["d1-2b", "d3-nano", "d1-2b", "d3-nano"] and set(first) == {"d1-2b", "d3-nano"}
        # The same bytes for the same models: answered from the store.
        assert models.first_answers(Half(), "材料", "问", {"C5": "a"}, None) == first and len(calls) == 4
        # Other bytes (a changed original or template) or other models: asked again.
        models.first_answers(Half(), "材料已变", "问", {"C5": "a"}, None)
        assert len(calls) == 6 and len(store) == 1
    with models.keeping_first_answers(store, "rt-2"):
        models.first_answers(Half(), "材料已变", "问", {"C5": "a"}, None)
    assert len(calls) == 8
    # What is kept is digested by the bytes the first models receive.
    [(key, digest)] = store
    assert key == "rt-2" and digest == models.first_request_sha256("材料已变", "问", {"C5": "a"})


def test_switching_cases_cuts_the_running_attempt_at_once_and_records_no_failure(make_queue, make_case):
    runtime = Leasing()
    queue = make_queue(runtime)
    domain = Domain(make_case())
    started = threading.Event()

    def waits_for_cut():
        started.set()
        assert runtime.providers[-1].preempted.wait(5)
        raise ProviderError("model lease ended")

    domain.during_answer = waits_for_cut
    assert queue.submit(domain.item()) and started.wait(5)
    queue.drop_case(domain.case_id)
    assert queue.wait_idle(10)
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("stale", "case_changed")


def test_a_newer_question_for_the_position_cuts_the_running_one(make_queue, make_case):
    runtime = Leasing()
    queue = make_queue(runtime)
    domain = Domain(make_case())
    started = threading.Event()

    def waits_for_cut():
        if len(domain.asked) == 1:
            started.set()
            assert runtime.providers[-1].preempted.wait(5)
            raise ProviderError("model lease ended")

    domain.during_answer = waits_for_cut
    assert queue.submit(domain.item()) and started.wait(5)
    domain.digest = "f" * 64
    assert queue.submit(domain.item())
    assert queue.wait_idle(10)
    assert [evidence.digest for _, evidence in domain.adopted] == ["f" * 64]
    reasons = [row["reason"] for row in db.q_raw(
        "select reason from model_attempts where case_id=? and position=? order by rowid", [domain.case_id, domain.position])]
    assert reasons == ["evidence_changed", None]


def test_a_source_change_cuts_the_running_attempt_and_asks_it_again(make_queue, make_case):
    runtime = Leasing()
    queue = make_queue(runtime)
    domain = Domain(make_case())
    started = threading.Event()

    def after(provider):
        if len(domain.asked) == 1:
            started.set()
            assert provider.preempted.wait(5)
            raise ProviderError("model lease ended")

    asked = _first_answers_then(domain, after)
    assert queue.submit(domain.item()) and started.wait(5)
    decision_queue.source_changed(domain.case_id + 1000)  # another case: nothing happens
    assert not runtime.providers[-1].preempted.is_set()
    decision_queue.source_changed(domain.case_id)
    assert queue.wait_idle(10)
    # The question did not change: no receipt for the cut attempt, its first answers reused.
    assert domain.adopted and asked == ["d1-2b", "d3-nano"]
    assert [row["outcome"] for row in db.q_raw(
        "select outcome from model_attempts where case_id=? and position=?", [domain.case_id, domain.position])] == ["adopted"]


def test_the_status_says_what_pending_work_waits_for(make_queue, make_case):
    runtime = Leasing()
    runtime.blocked, runtime.waiting = True, "write"
    queue = make_queue(runtime)
    case = make_case()
    assert queue.state(case)["waiting"] is None
    domain = Domain(case)
    assert queue.submit(domain.item())
    assert queue.state(case)["waiting"] == "write"
    runtime.waiting = "conversation"
    assert queue.state(case)["waiting"] == "conversation"
    runtime.waiting, runtime.blocked = None, False
    assert queue.wait_idle(10) and queue.state(case)["waiting"] is None


def test_an_attempt_that_ended_with_a_receipt_keeps_no_first_answers(make_queue, make_case):
    runtime = Leasing()
    queue = make_queue(runtime)
    domain = Domain(make_case(), first=(("C5", 0.9), ("C5", None)))
    asked = _first_answers_then(domain, lambda provider: None)
    item = domain.item()
    run(queue, item)
    assert receipt(domain)["reason"] == "confidence_invalid" and item.kept_first == {}
    # Asked again by the user: both first models answer again, with both models loaded.
    run(queue, item, front=True)
    assert asked == ["d1-2b", "d3-nano"] * 2 and runtime.leases == [("d1-2b", "d3-nano")] * 2


def test_a_case_past_its_share_goes_behind_the_others_but_is_asked_in_full(make_queue, make_case, monkeypatch):
    monkeypatch.setattr(decision_queue, "RUN_BUDGET_SECONDS", 0.2)
    queue = make_queue(Runtime())
    case, other = make_case(), make_case("Synthetic other case")
    order = []

    def named(case_id, position, seconds=0):
        domain = Domain(case_id, position)
        domain.during_answer = lambda: (order.append(position), threading.Event().wait(seconds))
        return domain

    slow, rest, clicked = named(case, "m1:h2:c5", 0.3), named(case, "m1:h2:c6"), named(case, "m1:h2:c7")
    elsewhere = named(other, "m1:h2:c8")
    run(queue, slow.item(), rest.item(), elsewhere.item())
    assert order == ["m1:h2:c5", "m1:h2:c8", "m1:h2:c6"] and rest.adopted
    # The user's click is served at once and costs no share. Switching away does not renew it.
    spent = queue.spent(case)
    assert spent >= 0.2
    run(queue, clicked.item(), front=True)
    queue.drop_case(case)
    assert clicked.adopted and queue.spent(case) == spent


def test_time_waiting_for_the_conversation_is_not_spent(make_queue, make_case, monkeypatch):
    monkeypatch.setattr(decision_queue, "RUN_BUDGET_SECONDS", 0.5)
    runtime = Conversing()
    runtime.blocked = True
    queue = make_queue(runtime)
    domain = Domain(make_case())
    assert queue.submit(domain.item())
    assert not queue.wait_idle(0.8)
    runtime.blocked = False
    assert queue.wait_idle(10) and domain.adopted and queue.spent(domain.case_id) < 0.5


def test_a_large_cases_adoption_runs_on_borrowed_headroom_after_the_models_made_way(
        make_queue, make_case, monkeypatch):
    from contextlib import contextmanager
    from app.services import upgrade_reread

    GiB = 1024 ** 3
    case = make_case("Synthetic large adoption")
    db._set_memory_limit(db.con(), GiB)
    monkeypatch.setattr(db, "_engine_memory", int(16 * GiB * 0.8))
    monkeypatch.setattr(db.write_resources, "available_bytes", lambda: int(1.5 * GiB))
    monkeypatch.setattr(upgrade_reread, "_record_count", lambda case_id: 10 ** 6)
    asked = []

    @contextmanager
    def make_way():
        asked.append(True)
        monkeypatch.setattr(db.write_resources, "available_bytes", lambda: 8 * GiB)
        yield True

    monkeypatch.setattr(db, "_memory_relief", make_way)
    runtime = Runtime()
    queue = make_queue(runtime)
    domain = Domain(case)
    limits = []
    adopt = domain.adopt
    domain.adopt = lambda decision, evidence: limits.append(db._current_limit(db.con())) or adopt(decision, evidence)
    run(queue, domain.item())
    # The adoption itself ran on the loan, after the models made way; the budget is back afterwards.
    assert domain.adopted and asked == [True] and limits == [4 * GiB]
    assert db._current_limit(db.con()) == GiB


def _checked(domain, before):
    item = domain.item()
    item.before = before
    return item


@pytest.mark.parametrize("settled, outcome", [(None, "adopted"), ("review_evidence_missing", "undecided")])
def test_the_originals_are_read_before_any_model_is_taken(make_queue, make_case, settled, outcome):
    runtime = Runtime()
    queue, domain, seen = make_queue(runtime), Domain(make_case()), []

    def before(stop):
        seen.append((list(runtime.leases), getattr(db._transaction_state, "depth", 0), stop()))
        return settled

    assert run(queue, _checked(domain, before)) == [True]
    assert seen == [([], 0, False)]
    assert receipt(domain)["outcome"] == outcome and receipt(domain)["reason"] == settled
    assert len(domain.asked) == len(runtime.leases) == (settled is None)
    # Settled or not, it is not asked again for the same question.
    assert run(queue, _checked(domain, before)) == [False] and len(seen) == 1


def test_reading_the_originals_is_not_model_time_and_a_changed_question_ends_there(make_queue, make_case, monkeypatch):
    runtime = Runtime()
    queue, domain = make_queue(runtime), Domain(make_case())
    now = [0.0]
    monkeypatch.setattr(decision_queue.time, "monotonic", lambda: now[0])

    def before(stop):
        now[0] += 200
        domain.digest = "f" * 64

    assert queue.submit(_checked(domain, before))
    while receipt(domain) is None:
        threading.Event().wait(0.01)
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("stale", "evidence_changed")
    assert runtime.leases == [] and queue.spent(domain.case_id) == 0


def _until(stop):
    for _ in range(1000):
        if stop():
            return True
        threading.Event().wait(0.01)
    return False


def test_a_question_the_user_asks_does_not_wait_for_the_originals_of_another(make_queue, make_case):
    queue, case, order = make_queue(Runtime()), make_case(), []
    first, clicked = Domain(case, "m1:h2:c1"), Domain(case, "m1:h2:c2")
    first.during_answer, clicked.during_answer = (lambda: order.append("first")), (lambda: order.append("clicked"))
    reading = threading.Event()

    def before(stop):
        order.append("read")
        if not reading.is_set():
            reading.set()
            assert _until(stop)
            return "review_evidence_missing"  # Cut short: not an answer.

    assert queue.submit(_checked(first, before)) and reading.wait(10)
    assert queue.submit(clicked.item(), front=True) and queue.wait_idle(10)
    assert order == ["read", "clicked", "read", "first"]
    assert receipt(first)["outcome"] == receipt(clicked)["outcome"] == "adopted"


def test_switching_cases_ends_the_reading_of_the_originals(make_queue, make_case):
    runtime = Runtime()
    queue, domain, reading = make_queue(runtime), Domain(make_case()), threading.Event()

    def before(stop):
        reading.set()
        assert _until(stop)

    assert queue.submit(_checked(domain, before)) and reading.wait(10)
    queue.drop_case(domain.case_id)
    assert queue.wait_idle(10)
    assert (receipt(domain)["outcome"], receipt(domain)["reason"]) == ("stale", "case_changed")
    assert runtime.leases == [] and domain.asked == []
