"""The foreground agent's loopback model channel (app.services.agent_model). Synthetic stub models only."""
from http.client import HTTPConnection, HTTPException, IncompleteRead
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from app.services import agent_model, model_runtime as mr

sys.path.insert(0, str(Path(__file__).parent))
from test_model_runtime import Lab  # noqa: E402
sys.path.pop(0)


@pytest.fixture
def lab(tmp_path):
    value = Lab(tmp_path)
    yield value
    for runtime in value.runtimes:
        runtime.close()


@pytest.fixture
def channel(lab):
    runtime = lab.runtime()
    app = SimpleNamespace(state=SimpleNamespace(model_runtime=runtime))
    described = agent_model.describe(app)
    yield SimpleNamespace(app=app, runtime=runtime, described=described, port=app.state.agent_model.port)
    agent_model.close(app)


def request(channel, method, path, body=None, headers=None, key=True):
    connection = HTTPConnection("127.0.0.1", channel.port, timeout=30)
    sent = {"Host": f"127.0.0.1:{channel.port}"}
    if key:
        sent["Authorization"] = f"Bearer {channel.described['apiKey']}"
    if body is not None:
        body = json.dumps(body).encode()
        sent["Content-Type"] = "application/json"
    sent.update(headers or {})
    connection.request(method, path, body=body, headers=sent)
    return connection, connection.getresponse()


def chat(stream=False):
    return {"model": "qwen35-4b", "stream": stream, "messages": [{"role": "user", "content": "合成问题"}]}


def test_main_gets_the_channel_only_when_the_models_can_serve(lab):
    absent = SimpleNamespace(state=SimpleNamespace())
    assert agent_model.describe(absent) == {"available": False, "reason": "runtime_absent"}
    low = SimpleNamespace(state=SimpleNamespace(model_runtime=lab.runtime(lowMemory=True)))
    assert agent_model.describe(low) == {"available": False, "reason": "insufficient_memory"}
    (lab.models / "verified.json").unlink()
    missing = SimpleNamespace(state=SimpleNamespace(model_runtime=lab.runtime()))
    assert agent_model.describe(missing) == {"available": False, "reason": "models_missing"}
    # Describing starts no model and, while unavailable, no forwarder either.
    assert lab.started() == [] and not hasattr(missing.state, "agent_model")


def test_only_the_two_openai_routes_answer_and_only_with_the_key(channel, lab):
    described = channel.described
    assert described["available"] and described["model"] == "qwen35-4b"
    assert described["baseUrl"] == f"http://127.0.0.1:{channel.port}/v1" and len(described["apiKey"]) >= 40
    _, models = request(channel, "GET", "/v1/models")
    assert models.status == 200 and json.loads(models.read())["data"][0]["id"] == "qwen35-4b"
    assert lab.started() == []  # listing the model does not load it
    for method, path in [("GET", "/props"), ("POST", "/completion"), ("GET", "/slots"), ("POST", "/tokenize"),
                         ("GET", "/health"), ("POST", "/v1/completions"), ("GET", "/v1/chat/completions")]:
        _, response = request(channel, method, path, body={} if method == "POST" else None)
        assert response.status == 404, path
    _, keyless = request(channel, "POST", "/v1/chat/completions", chat(), key=False)
    assert keyless.status == 401
    _, wrong = request(channel, "POST", "/v1/chat/completions", chat(), headers={"Authorization": "Bearer x"})
    assert wrong.status == 401
    _, rebound = request(channel, "GET", "/v1/models", headers={"Host": f"example.test:{channel.port}"})
    assert rebound.status == 403
    _, page = request(channel, "GET", "/v1/models", headers={"Origin": "https://example.test"})
    assert page.status == 403
    assert lab.started() == []


def test_a_chat_loads_qwen_on_demand_and_the_key_stays_here(channel, lab):
    _, response = request(channel, "POST", "/v1/chat/completions", chat())
    assert response.status == 200
    assert json.loads(response.read())["choices"][0]["message"]["content"] == "合成回答"
    assert [entry["argv"][entry["argv"].index("--alias") + 1] for entry in lab.started()] == ["qwen35-4b"]
    received = json.loads(next(lab.bin.glob("chat-*.json")).read_text())
    assert "authorization" not in received["headers"] and received["body"]["messages"][0]["content"] == "合成问题"
    # Foreground use counts as use: the idle unload is armed after it.
    assert channel.runtime._idle is not None


def test_a_stream_passes_through_to_its_end(channel):
    _, response = request(channel, "POST", "/v1/chat/completions", chat(stream=True))
    assert response.status == 200 and response.getheader("Content-Type") == "text/event-stream"
    text = response.read().decode()
    assert [line for line in text.splitlines() if line.startswith("data:")][-1] == "data: [DONE]"
    assert "\\u72470" in text and "\\u72472" in text  # the stub escapes its synthetic text


def test_the_background_takes_qwen_first(channel, lab):
    lab.modes(**{"qwen35-4b": {"stream_chunks": 40, "chunk_seconds": 0.25}})
    _, response = request(channel, "POST", "/v1/chat/completions", chat(stream=True))
    assert response.status == 200
    first = response.read1(65536)
    assert b"data:" in first
    leased, release = threading.Event(), threading.Event()

    def background():
        with channel.runtime.lease(("qwen35-4b",)):
            leased.set()
            release.wait(30)

    started = time.monotonic()
    worker = threading.Thread(target=background)
    worker.start()
    assert leased.wait(10) and time.monotonic() - started < 2
    # The stream in flight ends without its normal end marker.
    rest = b""
    try:
        while chunk := response.read1(65536):
            rest += chunk
    except (IncompleteRead, HTTPException, OSError):
        pass
    assert b"[DONE]" not in first + rest and time.monotonic() - started < 5
    # The model stops generating for the cut request (llama-server sees the closed connection).
    deadline = time.monotonic() + 5
    while not list(lab.bin.glob("cut-*.json")) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert list(lab.bin.glob("cut-*.json"))
    # New requests during the lease are told to come back shortly.
    _, busy = request(channel, "POST", "/v1/chat/completions", chat())
    assert busy.status == 429 and 0 < int(busy.getheader("Retry-After")) <= 10
    release.set()
    worker.join(10)
    lab.modes()
    _, after = request(channel, "POST", "/v1/chat/completions", chat())
    assert after.status == 200


def test_a_slow_cold_start_answers_503_and_keeps_loading(channel, lab, monkeypatch):
    monkeypatch.setattr(agent_model, "LOAD_WAIT_SECONDS", 0.5)
    lab.modes(**{"qwen35-4b": {"load_seconds": 2}})
    started = time.monotonic()
    _, loading = request(channel, "POST", "/v1/chat/completions", chat())
    assert loading.status == 503 and time.monotonic() - started < 5
    assert 0 < int(loading.getheader("Retry-After")) <= 10
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        _, response = request(channel, "POST", "/v1/chat/completions", chat())
        if response.status == 200:
            break
        response.read()
        time.sleep(0.3)
    assert response.status == 200
    assert len(lab.started("qwen35-4b")) == 1  # one load, continued after the first 503


def test_closing_the_runtime_refuses_the_channel(channel):
    channel.runtime.close()
    assert agent_model.describe(channel.app)["available"] is False
    _, response = request(channel, "POST", "/v1/chat/completions", chat())
    assert response.status == 503
