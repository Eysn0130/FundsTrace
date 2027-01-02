"""Synthetic model sockets, task grants and the optional Windows device."""
import json
from pathlib import Path
from threading import Event, Thread
from time import monotonic, sleep

import pytest

from app import db
from app.services import answer_check, inference_slot, model_runtime, qwen_device
from app.services.official_review_gateway import OfficialReviewProvider
from app.services.decisions import calibration
from app.services.decisions.queue import runtime_revision
from app.services.decisions.review import REVIEW_VERSION
from app.services.desktop_model_trial import ProviderError
import test_decision_claims as reviewed
from test_agent_model import channel, chat, lab, request
from test_canvas_query import binding, books, desktop, register, send
from test_decisions_queue import Domain, Runtime, make_queue, receipt, run
from test_official_review_tools import _tool, calls, gate, GROUP, wire


ADAPTERS = """
  Vulkan0: Intel(R) Iris(R) Xe Graphics (16214 MiB, 15446 MiB free)
  Vulkan4: NVIDIA GeForce RTX 3070 Ti Laptop GPU (8018 MiB, 7250 MiB free)
"""


def test_device_is_selected_by_capability_not_ordinal():
    chosen = qwen_device.select(ADAPTERS)
    assert chosen.name == "Vulkan4"
    args = chosen.parameters(model_runtime.PARAMETERS["recheck"])
    assert args[args.index("--device")+1] == "Vulkan4"
    assert args[args.index("--gpu-layers")+1] == "24"
    assert args[args.index("--cache-ram")+1] == "0"
    assert qwen_device.select(ADAPTERS.replace("7250", "3000")) is None
    assert qwen_device.select(ADAPTERS.replace("7250", "9999")) is None
    assert qwen_device.select("no devices") is None
    assert qwen_device.select(ADAPTERS.replace("Vulkan4", "Vulkan0")).name == "Vulkan0"
    pin = json.loads((Path(__file__).parents[1]/"desktop/llama-runtime.json").read_bytes())
    assert pin["files"][qwen_device.LIBRARY]["sha256"] == qwen_device.DIGEST


@pytest.mark.parametrize("total,free,layers", [
    (8018, 7250, 24), (8018, 6400, 24), (8018, 6399, 20), (8018, 4300, 16),
    (6144, 6144, 20), (6144, 4899, 16), (4096, 3800, 12), (4096, 3300, 8), (4096, 3149, None), (3072, 3072, None)])
def test_a_smaller_or_busier_card_takes_fewer_layers(total, free, layers):
    chosen = qwen_device.select(ADAPTERS.replace("8018", str(total)).replace("7250", str(free)))
    assert (chosen and chosen.layers) == layers
    if chosen:
        args = chosen.parameters(model_runtime.PARAMETERS["recheck"])
        assert args[args.index("--gpu-layers") + 1] == str(layers)


def test_every_split_is_a_start_of_its_own(lab):
    runtime, revisions = lab.runtime(), {}
    for free in (7250, 5000, 4400, 3800, 3200):
        runtime._device = qwen_device.select(ADAPTERS.replace("7250", str(free)))
        revisions[runtime.facts()["offload_layers"]] = runtime_revision(runtime)
    assert list(revisions) == [24, 20, 16, 12, 8] and len(set(revisions.values())) == 5


@pytest.mark.parametrize("free,layers", [(7250, 24), (5000, 20), (4400, 16), (3800, 12), (3200, 8)])
def test_only_the_measured_split_writes_a_review_back(lab, client, make_case, monkeypatch, free, layers):
    """A review held out at 24 layers opens nothing at another split, however sure the answer: it is a suggestion there."""
    runtime = lab.runtime()

    def on(free):
        runtime._device = qwen_device.select(ADAPTERS.replace("7250", str(free)))
        return calibration._model(runtime._facts(runtime._device), REVIEW_VERSION)

    entry, here = reviewed._unit_entry(model=on(7250), review_threshold=.5), on(free)
    monkeypatch.setattr(calibration, "ENTRIES", (entry,))
    monkeypatch.setattr(reviewed, "UNIT", (*reviewed.UNIT[:2], here))
    assert runtime.facts()["offload_layers"] == layers
    assert calibration.reviews_measured(*reviewed.UNIT) is (layers == 24)
    decision = reviewed._ask_split(client, make_case, lambda code: reviewed.HELD if code == "C7" else "insufficient", 1.0)
    assert decision.investigation.choice == "C7"
    assert (decision.review_gate.passed, decision.review_gate.reason) == (
        (True, None) if layers == 24 else (False, "review_vote_unmeasured"))
    assert (decision.payload is not None) is (layers == 24)
    # Measured on the processor as well: the reviews of a split without its own run go there instead.
    on_cpu = entry._replace(model=calibration._model(runtime._facts(None), REVIEW_VERSION))
    monkeypatch.setattr(calibration, "ENTRIES", (on_cpu,))
    assert runtime._review_device() is None


@pytest.mark.parametrize("second_free,outcome", [(7250, "stale"), (None, "adopted")])
def test_a_split_that_changed_and_came_back_inside_one_review_leaves_no_answer(
        lab, make_case, make_queue, monkeypatch, second_free, outcome):
    """Bound at 24 layers, begun at 20, ended at 24: the same revision before and after, and no answer of 24."""
    runtime, domain = lab.runtime(), Domain(make_case())
    full, less = (qwen_device.select(ADAPTERS.replace("7250", str(free))) for free in (7250, 5000))
    runtime._split, runtime._device = True, full
    found = iter([less, full] if second_free else [full, full])
    monkeypatch.setattr(qwen_device, "probe", lambda *args: next(found))
    monkeypatch.setattr(qwen_device.Device, "parameters", lambda self, defaults: defaults)
    before, used = runtime_revision(runtime), []

    def review():
        for role in (model_runtime.RECHECK, model_runtime.FIRST[0], model_runtime.RECHECK):
            runtime._ensure(role, lease=runtime._lease)
            if role == model_runtime.RECHECK:
                used.append(_serving(runtime).device.layers)

    domain.during_answer = review
    run(make_queue(runtime), domain.item())
    assert used == ([20, 24] if second_free else [24, 24]) and runtime_revision(runtime) == before
    assert receipt(domain)["outcome"] == outcome and bool(domain.adopted) is (outcome == "adopted")
    # The next lease starts with nothing remembered.
    with runtime.lease([model_runtime.FIRST[0]]):
        assert runtime.review_facts() == []


def test_less_free_memory_at_the_start_takes_what_fits(lab, monkeypatch):
    runtime = lab.runtime()
    runtime._device = qwen_device.select(ADAPTERS)
    less = qwen_device.select(ADAPTERS.replace("7250", "5000"))
    monkeypatch.setattr(qwen_device, "probe", lambda *args: less)
    monkeypatch.setattr(qwen_device.Device, "parameters", lambda self, defaults: defaults)
    runtime._ensure(model_runtime.RECHECK)
    assert runtime._processes[model_runtime.RECHECK].device == less and runtime.facts()["offload_layers"] == 20


@pytest.mark.parametrize("failed", [False, True])
def test_a_card_that_was_full_is_looked_for_again_after_unloading(lab, monkeypatch, failed):
    """Once the models are unloaded, never in between, and not after the card itself failed."""
    runtime, found = lab.runtime(), [None]
    runtime._device_pending = runtime._device_again = True
    monkeypatch.setattr(qwen_device, "probe", lambda *args: found[0])
    monkeypatch.setattr(qwen_device.Device, "parameters", lambda self, defaults: defaults)
    runtime._ensure(model_runtime.RECHECK)
    assert runtime.facts()["backend"] == "cpu"
    found[0] = qwen_device.select(ADAPTERS)
    assert runtime.facts()["backend"] == "cpu"
    if failed:
        runtime._device_again = False
    runtime._unload_idle()
    assert runtime.facts()["backend"] == ("cpu" if failed else "vulkan")


@pytest.mark.parametrize("stage", ["health", "spawn", "owner", "props"])
def test_only_a_failed_device_start_can_fall_back(lab, monkeypatch, stage):
    runtime = lab.runtime()
    device = qwen_device.select(ADAPTERS)
    runtime._device = device
    monkeypatch.setattr(qwen_device, "probe", lambda *args: device)
    starts = []
    start = runtime._start

    def checked(role, deadline):
        starts.append((runtime._device, deadline))
        if runtime._device:
            raise model_runtime._StartFailed(stage)
        return start(role, deadline)

    monkeypatch.setattr(runtime, "_start", checked)
    before = runtime.facts()
    if stage in ("owner", "props"):
        with pytest.raises(model_runtime.Unavailable):
            runtime._ensure(model_runtime.RECHECK)
        assert starts == [(device, None)]
    else:
        runtime._ensure(model_runtime.RECHECK)
        after = runtime.facts()
        assert starts == [(device, None), (None, None)]
        assert before["parameters_sha256"] != after["parameters_sha256"]
        assert after["backend"] == "cpu" and after["offload_layers"] == 0


def test_a_calibration_holds_on_every_adapter_of_the_same_backend(lab):
    runtime, revisions = lab.runtime(), set()
    for output in (ADAPTERS, ADAPTERS.replace("Vulkan4", "Vulkan1").replace("RTX 3070 Ti Laptop GPU (8018", "RTX 4090 (24564")):
        runtime._device = qwen_device.select(output)
        assert runtime.facts()["adapter_sha256"] == runtime._device.identity
        revisions.add(runtime_revision(runtime))
    assert len(revisions) == 1
    runtime._device = None
    assert runtime_revision(runtime) not in revisions


@pytest.mark.parametrize("yielded", [False, True])
def test_an_adapter_that_ends_the_server_is_not_used_again(lab, monkeypatch, yielded):
    runtime = lab.runtime()
    runtime._device = device = qwen_device.select(ADAPTERS)
    monkeypatch.setattr(qwen_device, "probe", lambda *args: device)
    monkeypatch.setattr(qwen_device.Device, "parameters", lambda self, defaults: defaults)
    runtime._ensure(model_runtime.RECHECK)
    process = runtime._processes[model_runtime.RECHECK]
    process.yielded = yielded  # Stopped for a large write: says nothing about the adapter.
    process.popen.kill()
    process.popen.wait(5)
    runtime._ensure(model_runtime.RECHECK)
    assert runtime.facts()["backend"] == ("vulkan" if yielded else "cpu")


def test_changed_inference_profile_never_borrows_an_adoption_gate(make_case, make_queue):
    runtime = Runtime()
    domain = Domain(make_case())
    domain.during_answer = lambda: setattr(runtime, "facts", lambda: {"parameters_sha256": "a"*64, "backend": "cpu"})
    assert run(make_queue(runtime), domain.item()) == [True]
    assert len(domain.asked) == 1 and not domain.adopted
    assert receipt(domain)["outcome"] == "stale"


def test_slot_invalidated_by_different_work_failure_and_restart():
    slot = inference_slot.Slot()
    a, b = inference_slot.Scope(), inference_slot.Scope()
    for owner, reusable, complete in [(a, False, True), (a, True, True), (b, False, True), (a, False, True),
                                      (None, False, True), (a, False, True), (a, True, False), (a, False, True)]:
        with slot.turn(owner, 1) as turn:
            assert turn.reuse is reusable
            with pytest.raises(TimeoutError):
                with slot.turn(a, 0):
                    pytest.fail("two claims on one slot")
            turn.complete = complete
    with inference_slot.Slot().turn(a, 1) as fresh:
        assert not fresh.reuse


def test_review_prefix_stays_with_one_investigation():
    slot = inference_slot.Slot()

    class Local(dict):
        def inference_slot(self, port):
            assert port == self[gate.MODEL][1]
            return slot

        def inference_profile(self):
            return {"prefix": inference_slot.POLICY, "backend": "cpu"}

    replies = [calls(GROUP, "G2"), gate.says(gate.ANSWER)] * 2
    with gate._model(replies) as (port, seen):
        for _ in range(2):
            tool, ran = _tool()
            provider = OfficialReviewProvider(Local({gate.MODEL: ("127.0.0.1", port)}),
                                              gate.Host(gate.Session.review), wire.CHAT)
            provider.begin_decision()
            result = provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, gate.BINDING, tools=(tool,))
            assert result == gate.ANSWER and ran == ["G2"]
            proof = provider.official_review_receipt
            assert proof["inference"]["prefix"] == inference_slot.POLICY
            assert [item["cache_prompt"] for item in proof["native_turns"]] == [False, True]
            assert "cache_prompt" not in proof["forwarding"]["fixed_fields"]
    assert [request["cache_prompt"] for request in seen] == [False, True, False, True]


def test_canvas_turns_consume_one_ticket_each(channel, lab, monkeypatch, desktop, books, client):
    scope, _ = books
    owner = binding(client, scope)
    grant = register(desktop, owner)
    queries = client.app.state.canvas_queries
    channel.app.state.canvas_queries = queries
    slot = inference_slot.Slot()
    monkeypatch.setattr(channel.runtime, "inference_slot", lambda port: slot)
    # The stub saves headers for assertions. Do not persist even a temporary key.
    monkeypatch.setattr(slot, "headers", lambda: {"Authorization": "Bearer synthetic"})
    def ticket(g):
        return send(desktop, {"method": "inference", "grant": g})["ticket"]

    def post(value, status, cached=False):
        auth = {"X-FundsTrace-Inference": value} if value else {}
        body = {**chat(), "cache_prompt": True, "id_slot": 0, "n_cache_reuse": 100}
        # The stub keeps the last request per PID. Preserve each before the next write.
        for record in lab.bin.glob("chat-*.json"):
            record.rename(record.with_name(f"prior-{record.stat().st_mtime_ns}.json"))
        _, reply = request(channel, "POST", "/v1/chat/completions", body, auth)
        reply.read()
        assert reply.status == status
        added = set(lab.bin.glob("chat-*.json"))
        if status == 200:
            [path] = added
            received = json.loads(path.read_text())
            assert received["body"].get("cache_prompt", False) is cached
            assert not {"id_slot", "n_cache_reuse"} & received["body"].keys()
            assert "x-fundstrace-inference" not in received["headers"]
            assert received["headers"]["authorization"] == "Bearer synthetic"
        else:
            assert not added

    once = ticket(grant)
    post(once, 200)
    post(once, 403)
    post(ticket(grant), 200, True)
    post(None, 200)
    post(ticket(grant), 200)
    another = register(desktop, owner)
    # Another question of the same case begins with what the model has read already.
    post(ticket(another), 200, True)
    late = ticket(grant)
    send(desktop, {"method": "revoke", "grant": grant})
    post(late, 403)
    post(ticket(another), 200, True)
    # A question that ends once it has read enough leaves the case's prompt for the next one, a refused one does not.
    lab.modes(**{"qwen35-9b": {"stream_chunks": 40, "chunk_seconds": 0.25}})
    connection, reply = request(channel, "POST", "/v1/chat/completions", chat(stream=True), {"X-FundsTrace-Inference": ticket(another)})
    assert reply.read1(10)
    reply.close()
    connection.close()
    lab.modes()
    post(ticket(another), 200, True)


def test_first_install_binds_the_device_after_the_offline_import(lab, monkeypatch):
    index = lab.models / "verified.json"
    saved = index.rename(lab.root / "waiting.json")
    runtime = lab.runtime()
    # Simulate an eligible desktop with synthetic model files. Status
    # checks alone must never start a server or consume the pending choice.
    runtime._device_pending = True
    calls = []
    chosen = qwen_device.select(ADAPTERS)
    def probe(server, env, timeout):
        calls.append(server)
        return chosen
    monkeypatch.setattr(qwen_device, "probe", probe)
    assert runtime.status()["reason"] == "models_missing"
    waiting = runtime.facts()
    assert not calls
    saved.rename(index)
    assert runtime.status()["state"] == "ready"
    assert not calls
    ready = runtime.facts()
    assert ready["backend"] == "vulkan" and ready["offload_layers"] == 24
    assert ready["parameters_sha256"] != waiting["parameters_sha256"]
    assert runtime.facts() == ready and calls == [lab.server]
    assert not lab.started()


@pytest.fixture
def measured_on_the_processor(lab, monkeypatch):
    """A runtime with an adapter and a unit whose review was measured on the processor only."""
    runtime = lab.runtime()
    runtime._device = device = qwen_device.select(ADAPTERS)
    monkeypatch.setattr(qwen_device, "probe", lambda *args: device)
    monkeypatch.setattr(qwen_device.Device, "parameters", lambda self, defaults: defaults)
    monkeypatch.setattr(model_runtime, "CHAT_GRACE_SECONDS", 0)
    monkeypatch.setattr(model_runtime, "SWITCH_GRACE_SECONDS", 0)
    models = [calibration._model(runtime._facts(on), REVIEW_VERSION) for on in (None, device)]
    entry = calibration.Entry("pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", models[0], .8, .9, 300, 0, "a" * 64)
    monkeypatch.setattr(calibration, "ENTRIES", (entry,))
    monkeypatch.setattr(answer_check, "holds", lambda *_: True)
    return runtime, device, entry, models


def _serving(runtime):
    return runtime._processes[model_runtime.RECHECK]


def test_an_unmeasured_adapter_serves_the_conversation_and_not_the_review(measured_on_the_processor):
    runtime, device, _, models = measured_on_the_processor
    assert runtime.facts()["backend"] == "cpu" and calibration.model_revision(runtime, REVIEW_VERSION) == models[0]
    with runtime.front(20):
        assert _serving(runtime).device == device
    with runtime.lease([model_runtime.RECHECK]):
        reviewing = _serving(runtime)
        assert reviewing.device is None and reviewing.alive()
    # Batch work takes what is there. The next conversation goes back to the adapter.
    with runtime.front(20, "batch"):
        assert _serving(runtime) is reviewing
    with runtime.front(20):
        served = _serving(runtime)
        assert served.device == device and not reviewing.alive()
    with runtime.front(20, "batch"):
        assert _serving(runtime) is served


def test_a_measured_adapter_keeps_one_process_for_both(measured_on_the_processor, monkeypatch):
    runtime, device, entry, models = measured_on_the_processor
    monkeypatch.setattr(calibration, "ENTRIES", (entry._replace(model=models[1]),))
    assert calibration.model_revision(runtime, REVIEW_VERSION) == models[1]
    with runtime.lease([model_runtime.RECHECK]):
        reviewing = _serving(runtime)
        assert reviewing.device == device
    with runtime.front(20):
        assert _serving(runtime) is reviewing


def test_a_review_that_gave_way_never_stops_the_conversations_model(measured_on_the_processor):
    runtime, device, _, _ = measured_on_the_processor
    with runtime.front(20):
        served = _serving(runtime)
    with pytest.raises(ProviderError):
        with runtime.lease([model_runtime.FIRST[0]]):
            with runtime._state:      # The conversation arrives between the review's claim and its load.
                runtime._preempted = runtime._lease
            runtime._ensure(model_runtime.RECHECK, lease=runtime._lease)
    assert _serving(runtime) is served and served.alive()


def _late_review(runtime, reached):
    """A review's own thread that asks for Qwen, as (thread, failures). Its lease ends once `reached` is true."""
    failures = []

    def ask(lease):
        try:
            runtime._endpoint(model_runtime.RECHECK, lease, monotonic() + 60)
        except ProviderError as error:
            failures.append(str(error))

    with runtime.lease([model_runtime.FIRST[0]]):
        thread = Thread(target=ask, args=(runtime._lease,))
        thread.start()
        while not reached():
            assert thread.is_alive(), failures
            sleep(.01)
    return thread, failures


def test_a_review_that_ended_never_stops_the_conversations_model(measured_on_the_processor, monkeypatch):
    runtime, device, _, _ = measured_on_the_processor
    with runtime.front(20):
        served = _serving(runtime)
    ensure, loading, loaded = runtime._ensure, Event(), Event()

    def queued(role, *args, **kwargs):       # Something else is being loaded: the review waits for the launcher.
        if role == model_runtime.RECHECK:
            loading.set()
            assert loaded.wait(20)
        return ensure(role, *args, **kwargs)

    monkeypatch.setattr(runtime, "_ensure", queued)
    thread, failures = _late_review(runtime, loading.is_set)
    with runtime.front(20):
        assert _serving(runtime) is served
        loaded.set()
        thread.join(20)
    assert failures == ["model lease ended"] and _serving(runtime) is served and served.alive()


def test_a_load_for_a_review_that_ended_meanwhile_is_given_up(measured_on_the_processor, lab, monkeypatch):
    runtime, device, _, _ = measured_on_the_processor
    with runtime.front(20):
        served = _serving(runtime)
    lab.modes(**{model_runtime.RECHECK: {"load_seconds": 60}})
    stopping, resume = Event(), Event()
    stop = served.stop

    def slowly():
        stopping.set()
        assert resume.wait(20)
        stop()

    monkeypatch.setattr(served, "stop", slowly)
    thread, failures = _late_review(runtime, stopping.is_set)
    resume.set()
    thread.join(20)
    assert failures == ["model lease ended"] and not thread.is_alive()


def test_a_review_does_not_claim_qwen_while_the_conversation_loads_it(measured_on_the_processor, lab):
    runtime, device, _, _ = measured_on_the_processor
    runtime._chat_loading = 1
    with pytest.raises(ProviderError, match="model lease ended"):
        with runtime.lease([model_runtime.RECHECK]):
            pass
    assert not runtime._background_qwen and not lab.started(model_runtime.RECHECK)


def test_a_conversation_does_not_wait_for_the_load_of_a_review_on_the_processor(measured_on_the_processor, lab):
    runtime, device, _, _ = measured_on_the_processor
    lab.modes(**{model_runtime.RECHECK: {"load_seconds": 60}})
    failures = []

    def review():
        try:
            with runtime.lease([model_runtime.RECHECK]):
                pass
        except ProviderError as error:
            failures.append(str(error))

    thread = Thread(target=review)
    thread.start()
    while not lab.started(model_runtime.RECHECK):
        sleep(.05)
    lab.modes()
    with runtime.front(20):
        assert _serving(runtime).device == device
    thread.join(20)
    assert failures == ["model lease ended"] and not thread.is_alive()


@pytest.mark.parametrize("confidence,held", [(.75, True), (.76, True), (.90, False)])
def test_a_computer_whose_first_answers_differ_adopts_nothing(lab, monkeypatch, tmp_path, confidence, held):
    # The stub server names the first option with a confidence of .75, whatever it is asked.
    asked = answer_check._question("合成材料", "选一项", {"YES": "是", "NO": "否"})
    monkeypatch.setattr(answer_check, "QUESTIONS", (asked,))
    monkeypatch.setattr(answer_check, "EXPECTED", {
        lab.weights[role]["sha256"]: (("YES", confidence if role == model_runtime.FIRST[1] else .75),)
        for role in model_runtime.FIRST})
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    runtime = lab.runtime()
    before = calibration.model_revision(runtime, REVIEW_VERSION)
    entry = calibration.Entry("pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", before, .8, None, 300, 0, "a" * 64)
    with runtime.lease(model_runtime.FIRST):
        assert calibration.model_revision(runtime, REVIEW_VERSION) == before     # nothing is calibrated: not asked
    monkeypatch.setattr(calibration, "ENTRIES", (entry,))
    runtime = lab.runtime()
    if not held:
        # This lease ends; the question is asked again under the revision that now holds.
        with pytest.raises(ProviderError, match="model lease ended"), runtime.lease(model_runtime.FIRST):
            pass
        assert runtime.take_preempted()
    with runtime.lease(model_runtime.FIRST):
        now = calibration.model_revision(runtime, REVIEW_VERSION)
    found = calibration.lookup(*entry[:4], now)
    assert (now == before) == held == (found is not None)
    log = tmp_path / "logs" / "diagnostics.jsonl"
    records = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    assert [(record["event"], record["code"]) for record in records] == (
        [] if held else [("first_answers_differ", "d3_nano")])


def test_the_built_in_answers_are_those_of_the_pinned_first_models():
    manifest = json.loads(Path("desktop/model-manifest.json").read_text())
    pinned = {entry["sha256"] for entry in manifest["files"] if entry["id"] in model_runtime.FIRST}
    assert answer_check.EXPECTED.keys() == pinned
    # Taken with this release and these start parameters. Another of either needs new answers.
    assert (model_runtime.BUILD, model_runtime._FIRST_PARAMETERS_SHA256) == answer_check.MEASURED_WITH
    for answers in answer_check.EXPECTED.values():
        assert len(answers) == len(answer_check.QUESTIONS) >= 3
        for question, (choice, confidence) in zip(answer_check.QUESTIONS, answers):
            assert choice in question["questions"]["choice"]["criteria"] and .75 <= confidence < 1


def test_a_check_without_an_answer_once_costs_no_question_anything(lab, monkeypatch, tmp_path, make_queue, make_case):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    runtime = lab.runtime()
    before = calibration.model_revision(runtime, REVIEW_VERSION)
    monkeypatch.setattr(calibration, "ENTRIES", (calibration.Entry(
        "pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", before, .8, None, 300, 0, "a" * 64),))
    checks = []

    def holds(*_):
        checks.append(1)
        if len(checks) == 1:
            raise TimeoutError
        return True

    monkeypatch.setattr(answer_check, "holds", holds)
    case = make_case()
    questions = [Domain(case, position=f"m1:h2:c{n}") for n in range(4)]
    run(make_queue(runtime), *(question.item() for question in questions))
    assert [receipt(question)["outcome"] for question in questions] == ["adopted"] * 4
    assert len(checks) == 3 and [len(question.asked) for question in questions] == [1] * 4
    assert calibration.model_revision(runtime, REVIEW_VERSION) == before
    with runtime.front(20):      # The conversation is served all the same.
        assert _serving(runtime).alive()
    assert runtime._failed_starts == 0 and runtime.last_start_failure is None
    events = [json.loads(line)["event"] for line in (tmp_path / "logs" / "diagnostics.jsonl").read_text().splitlines()]
    assert events == ["first_answers_missing"]


@pytest.mark.parametrize("differs", [False, True])
def test_a_computer_that_fails_the_check_still_answers_every_waiting_question(
        lab, monkeypatch, tmp_path, make_queue, make_case, differs):
    """Too slow twice, or another answer once: neither model is checked again, and the questions already queued
    are asked under the revision of a computer that adopts nothing."""
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    runtime = lab.runtime()
    before = calibration.model_revision(runtime, REVIEW_VERSION)
    entry = calibration.Entry("pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", before, .8, None, 300, 0, "a" * 64)
    monkeypatch.setattr(calibration, "ENTRIES", (entry,))
    checks = []

    def holds(*_):
        checks.append(1)
        if differs:
            return False
        raise TimeoutError

    monkeypatch.setattr(answer_check, "holds", holds)
    case = make_case()
    questions = [Domain(case, position=f"m1:h2:c{n}") for n in range(4)]
    items = [question.item() for question in questions]
    bound = {}
    for question, item in zip(questions, items):
        def rebind(question=question):
            question.revision = bound[question.position] = calibration.model_revision(runtime, REVIEW_VERSION)
        item.rebind = rebind
    run(make_queue(runtime), *items)
    now = calibration.model_revision(runtime, REVIEW_VERSION)
    assert now != before and calibration.lookup(*entry[:4], now) is None
    assert set(bound.values()) == {now}
    assert [(receipt(question)["outcome"], len(question.asked)) for question in questions] == [("adopted", 1)] * 4
    assert len(checks) == (1 if differs else 2)
    events = [json.loads(line)["event"] for line in (tmp_path / "logs" / "diagnostics.jsonl").read_text().splitlines()]
    assert events == (["first_answers_differ"] if differs else ["first_answers_missing"] * 2)


@pytest.mark.parametrize("lost", [False, True])
def test_a_failed_check_that_moves_reviews_to_the_adapter_is_no_change_of_the_models(
        measured_on_the_processor, monkeypatch, tmp_path, make_queue, make_case, lost):
    """Without its measurement on the processor a review runs on the adapter: the waiting questions are asked
    there. An adapter lost meanwhile is another configuration, and they are stale."""
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    runtime, _, entry, models = measured_on_the_processor
    if lost:
        monkeypatch.setattr(calibration, "ENTRIES", (entry._replace(model=models[1]),))

    def holds(*_):
        if lost:
            runtime._device = None
        return False

    monkeypatch.setattr(answer_check, "holds", holds)
    assert runtime.facts()["backend"] == ("vulkan" if lost else "cpu")
    case = make_case()
    questions = [Domain(case, position=f"m1:h2:c{n}") for n in range(3)]
    items = [question.item() for question in questions]
    for question, item in zip(questions, items):
        item.rebind = lambda question=question: setattr(
            question, "revision", calibration.model_revision(runtime, REVIEW_VERSION))
    run(make_queue(runtime), *items)
    assert runtime.facts()["backend"] == ("cpu" if lost else "vulkan")
    assert [(receipt(question)["outcome"], len(question.asked)) for question in questions] == [
        ("stale", 0) if lost else ("adopted", 1)] * 3


@pytest.mark.parametrize("write", [False, True])
def test_a_dropped_question_ends_the_check_at_once(lab, monkeypatch, make_queue, make_case, write):
    """Another case opened, or this case's sources changed, while the model is still reading a built-in question."""
    lab.modes(**{model_runtime.FIRST[0]: {"hang": True}})
    runtime = lab.runtime()
    before = calibration.model_revision(runtime, REVIEW_VERSION)
    monkeypatch.setattr(calibration, "ENTRIES", (calibration.Entry(
        "pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", before, .8, None, 300, 0, "a" * 64),))
    monkeypatch.setattr(answer_check, "EXPECTED", {
        lab.weights[role]["sha256"]: (("YES", .75),) * len(answer_check.QUESTIONS) for role in model_runtime.FIRST})
    asking, ask = Event(), answer_check._ask

    def asked(*args):
        asking.set()
        return ask(*args)

    monkeypatch.setattr(answer_check, "_ask", asked)
    queue, question = make_queue(runtime), Domain(make_case())
    assert queue.submit(question.item()) and asking.wait(20)
    if write:
        monkeypatch.setattr(answer_check, "holds", lambda *_: True)      # for the same question, asked again
        queue.source_changed(question.case_id)
    else:
        queue.drop_case(question.case_id)
    assert queue.wait_idle(10)
    assert receipt(question)["outcome"] == ("adopted" if write else "stale")
    assert runtime._answers_missed == set() and calibration.model_revision(runtime, REVIEW_VERSION) == before


@pytest.mark.parametrize("roles,little", [(model_runtime.ROLES, False), (model_runtime.FIRST, False),
                                          (model_runtime.FIRST, True)])
def test_a_conversation_ends_the_check_and_does_not_wait_for_it(lab, monkeypatch, roles, little):
    """The check holds no lock of the launcher, and says nothing about a computer it did not finish on."""
    runtime = lab.runtime()
    runtime._split = little
    before = calibration.model_revision(runtime, REVIEW_VERSION)
    monkeypatch.setattr(calibration, "ENTRIES", (calibration.Entry(
        "pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", before, .8, None, 300, 0, "a" * 64),))
    asking, served = Event(), Event()

    def holds(port, weights, limit, stopped):
        asking.set()
        assert served.wait(20)
        return None if stopped() else True

    monkeypatch.setattr(answer_check, "holds", holds)
    failures = []

    def review():
        try:
            with runtime.lease(roles):
                pass
        except ProviderError as error:
            failures.append(str(error))

    thread = Thread(target=review)
    thread.start()
    assert asking.wait(20)
    with runtime.front(20):
        served.set()
        thread.join(20)
    assert failures == ["model lease ended"] and not thread.is_alive()
    assert runtime.take_preempted()      # the queue asks the same question again
    assert runtime._answers_hold == {} and runtime._answers_missed == set()
    assert calibration.model_revision(runtime, REVIEW_VERSION) == before


def test_a_check_does_not_start_beside_a_conversation(lab, monkeypatch):
    runtime = lab.runtime()
    runtime._split = False
    monkeypatch.setattr(calibration, "ENTRIES", (calibration.Entry(
        "pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", calibration.model_revision(runtime, REVIEW_VERSION),
        .8, None, 300, 0, "a" * 64),))
    monkeypatch.setattr(answer_check, "holds", lambda *_: pytest.fail("asked beside a conversation"))
    with runtime.front(20):
        with pytest.raises(ProviderError, match="model lease ended"), runtime.lease(model_runtime.FIRST):
            pass
    assert runtime.take_preempted() and runtime._answers_missed == set()


def test_a_review_waits_longer_where_it_would_take_the_adapter_from_the_conversation(measured_on_the_processor, monkeypatch):
    runtime, device, entry, models = measured_on_the_processor
    monkeypatch.setattr(model_runtime, "SWITCH_GRACE_SECONDS", 60)
    with runtime.front(20):
        served = _serving(runtime)
    assert runtime.background_blocked() and runtime.background_wait() == "conversation"
    with pytest.raises(ProviderError):
        with runtime.lease([model_runtime.RECHECK]):
            pass
    assert _serving(runtime) is served and runtime.take_preempted()
    # Batch work, which moves nothing, does not wait for it, and neither does a review that stays on the adapter.
    with runtime.front(20, "batch"):
        pass
    monkeypatch.setattr(calibration, "ENTRIES", (entry._replace(model=models[1]),))
    assert not runtime.background_blocked()


def test_a_conversation_that_comes_while_a_review_changes_the_device_ends_that_load(measured_on_the_processor, lab, monkeypatch):
    """The adapter's process is already taken out and the CPU's not yet registered: nothing to mark, so the load
    itself must see that its review gave way."""
    runtime, device, _, _ = measured_on_the_processor
    with runtime.front(20):
        served = _serving(runtime)
    lab.modes(**{model_runtime.RECHECK: {"load_seconds": 60}})
    stopping, resume = Event(), Event()
    stop = served.stop

    def slowly():
        stopping.set()
        assert resume.wait(20)
        stop()

    monkeypatch.setattr(served, "stop", slowly)
    failures = []

    def review():
        try:
            with runtime.lease([model_runtime.RECHECK]):
                pass
        except ProviderError as error:
            failures.append(str(error))

    def talk():
        with runtime.front(20):
            failures.append(_serving(runtime).device)

    reviewing, talking = Thread(target=review), Thread(target=talk)
    reviewing.start()
    assert stopping.wait(20)
    talking.start()
    while not runtime._front[(model_runtime.RECHECK, "chat")]:
        sleep(.01)
    begun = len(lab.started(model_runtime.RECHECK))
    resume.set()
    while len(lab.started(model_runtime.RECHECK)) == begun and not failures:
        sleep(.01)
    lab.modes()
    reviewing.join(20)
    talking.join(20)
    assert failures == ["model lease ended", device]
