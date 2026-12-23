"""Synthetic model sockets, task grants and the optional Windows device."""
import json
from pathlib import Path

import pytest

from app.services import inference_slot, model_runtime, qwen_device
from app.services.official_review_gateway import OfficialReviewProvider
from app.services.decisions.queue import runtime_revision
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
    assert qwen_device.select(ADAPTERS.replace("7250", "4000")) is None
    assert qwen_device.select(ADAPTERS.replace("7250", "9999")) is None
    assert qwen_device.select("no devices") is None
    assert qwen_device.select(ADAPTERS.replace("Vulkan4", "Vulkan0")).name == "Vulkan0"
    pin = json.loads((Path(__file__).parents[1]/"desktop/llama-runtime.json").read_bytes())
    assert pin["files"][qwen_device.LIBRARY]["sha256"] == qwen_device.DIGEST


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
