"""The foreground agent's loopback model channel (app.services.agent_model). Synthetic stub models only."""
from contextlib import ExitStack, nullcontext
from http.client import HTTPConnection, HTTPException, IncompleteRead, parse_headers
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import socket
import sys
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app import analysis_snapshot
from app.services import agent_model, canvas_query, inference_slot, model_runtime as mr
from app.services.loopback_http import LoopbackHTTPServer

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
    return {"model": "qwen35-9b", "stream": stream, "messages": [{"role": "user", "content": "合成问题"}]}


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
    assert described["available"] and described["model"] == "qwen35-9b"
    assert described["baseUrl"] == f"http://127.0.0.1:{channel.port}/v1" and len(described["apiKey"]) >= 40
    _, models = request(channel, "GET", "/v1/models")
    assert models.status == 200 and json.loads(models.read())["data"][0]["id"] == "qwen35-9b"
    assert lab.started() == []  # listing the model does not load it
    for method, path in [("PUT", "/v1/chat/completions"), ("DELETE", "/v1/models"), ("GET", "/props"), ("POST", "/completion"), ("GET", "/slots"), ("POST", "/tokenize"),
                         ("GET", "/health"), ("POST", "/v1/completions"), ("GET", "/v1/chat/completions")]:
        _, response = request(channel, method, path, body={} if method == "POST" else None)
        assert response.status == 404, path
    connection, keyless = request(channel, "POST", "/v1/chat/completions", chat(), key=False)
    assert keyless.status == 401 and json.loads(keyless.read())["error"]["type"] == "invalid_api_key"
    # The refused body was read: the same connection serves the next request.
    connection.request("GET", "/v1/models", headers={"Host": f"127.0.0.1:{channel.port}",
                                                     "Authorization": f"Bearer {described['apiKey']}"})
    assert connection.getresponse().status == 200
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
    assert [entry["argv"][entry["argv"].index("--alias") + 1] for entry in lab.started()] == ["qwen35-9b"]
    received = json.loads(next(lab.bin.glob("chat-*.json")).read_text())
    assert "authorization" not in received["headers"] and received["body"]["messages"][0]["content"] == "合成问题"


def test_a_stream_passes_through_to_its_end(channel):
    _, response = request(channel, "POST", "/v1/chat/completions", chat(stream=True))
    assert response.status == 200 and response.getheader("Content-Type") == "text/event-stream"
    text = response.read().decode()
    assert [line for line in text.splitlines() if line.startswith("data:")][-1] == "data: [DONE]"
    assert "\\u72470" in text and "\\u72472" in text  # the stub escapes its synthetic text


@pytest.mark.parametrize("phase", ["before_headers", "chunked", "close_delimited"])
def test_host_disconnect_cuts_only_its_own_silent_request(channel, monkeypatch, phase):
    # Hold a model connection silent at a specific point. Observe its socket directly: stopping
    # the client-side wait alone would still leave the model's only slot occupied.
    with ExitStack() as stack:
        listener = stack.enter_context(socket.create_server(("127.0.0.1", 0)))
        listener.settimeout(5)
        monkeypatch.setattr(channel.runtime, "front", lambda wait, kind="chat": nullcontext(listener.getsockname()[1]))

        def start(opt_in=True):
            client = HTTPConnection("127.0.0.1", channel.port, timeout=5)
            stack.callback(client.close)
            headers = {"Authorization": f"Bearer {channel.described['apiKey']}", "Connection": "keep-alive"}
            if opt_in:
                headers["X-FundsTrace-Cancel-On-Disconnect"] = "1"
            client.request("POST", "/v1/chat/completions", body=json.dumps(chat(stream=True)), headers=headers)
            model = stack.enter_context(listener.accept()[0])
            model.settimeout(5)
            with model.makefile("rb") as incoming:
                assert incoming.readline().startswith(b"POST /v1/chat/completions ")
                forwarded = parse_headers(incoming)
                assert "X-FundsTrace-Cancel-On-Disconnect" not in forwarded
                assert json.loads(incoming.read(int(forwarded["Content-Length"]))) == chat(stream=True)
            return client, model

        active, live = start()
        other, half = start(opt_in=False)
        other.sock.shutdown(socket.SHUT_WR)  # an ordinary HTTP client can still read the answer
        cancelled, silent = start()
        if phase != "before_headers":
            framing = (b"Transfer-Encoding: chunked\r\n\r\n3\r\none\r\n" if phase == "chunked"
                       else b"Connection: close\r\n\r\none")
            silent.sendall(b"HTTP/1.1 200 OK\r\n" + framing)
            response = cancelled.getresponse()
            assert response.read(3) == b"one"
            response.close()
        cancelled.close()
        assert silent.recv(1) == b""
        for client, model in ((active, live), (other, half)):
            model.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\ndone")
            assert client.getresponse().read() == b"done"


def _cut_stream(response, started):
    rest, interrupted = b"", False
    try:
        while chunk := response.read1(65536):
            rest += chunk
    except (IncompleteRead, HTTPException, OSError):
        interrupted = True
    return rest, interrupted, time.monotonic() - started


def _wait_for(predicate, seconds=5):
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.05)
    return predicate()


@pytest.fixture
def foreground_slot(database, make_case):
    """Hold the first chat open while another request waits for its sequence."""
    entered, resume = threading.Event(), threading.Event()
    queries, slot = canvas_query.CanvasQueries(), inference_slot.Slot()
    seen, cuts = [], []

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if len(seen) == 1:
                entered.set()
                resume.wait(10)
            self.send_response(200)
            self.send_header("Content-Length", "4")
            self.end_headers()
            self.wfile.write(b"done")

    def register():
        case = make_case(str(uuid4()))
        created = database.q("select created_at from cases where id=?", [case])[0]["created_at"]
        return queries.dispatch(dict(method="tools/list", grant=str(uuid4()), deadline=int(time.time() * 1000) + 10000,
                                     caseKey=f"{case}-{created}", canvasId="0", sessionId=str(uuid4()),
                                     generation=1, revision=analysis_snapshot.revision(case)))["grant"]

    with ExitStack() as stack:
        model = stack.enter_context(LoopbackHTTPServer(("127.0.0.1", 0), Model))
        worker = threading.Thread(target=model.serve_forever, args=(.01,), daemon=True)
        worker.start()
        stack.callback(worker.join, 2)
        stack.callback(model.shutdown)
        runtime = SimpleNamespace(front=lambda wait, kind: nullcontext(model.server_port),
                                  inference_slot=lambda port: slot,
                                  on_front_yield=lambda callback, kind: cuts.append(callback))
        gateway = agent_model.AgentModel(runtime, state=SimpleNamespace(canvas_queries=queries))
        stack.callback(gateway.close)
        stack.callback(resume.set)

        def post(grant=None, *, opt_in=False):
            headers = {"Authorization": f"Bearer {gateway.key}"}
            if grant:
                headers["X-FundsTrace-Inference"] = queries.dispatch(dict(method="inference", grant=grant))["ticket"]
            if opt_in:
                headers["X-FundsTrace-Cancel-On-Disconnect"] = "1"
            client = HTTPConnection("127.0.0.1", gateway.port, timeout=5)
            stack.callback(client.close)
            client.request("POST", "/v1/chat/completions", body=json.dumps(chat()), headers=headers)
            return client

        yield SimpleNamespace(register=register, post=post, queries=queries, slot=slot, gateway=gateway,
                              entered=entered, resume=resume, seen=seen, preempt=cuts[0])


@pytest.mark.parametrize("stop", ["revoke", "handoff", "expire", "disconnect", "opt_in", "live", "half_close", "revision"])
def test_foreground_slot_waiter(foreground_slot, monkeypatch, stop):
    f = foreground_slot
    owner = f.register()
    first = f.post(owner)
    assert f.entered.wait(5)
    other = None if stop in ("opt_in", "half_close") else f.register()
    task = f.queries.tasks.get(other)
    waits, events, lock = [], [], f.slot._lock

    class Handoff:
        def acquire(self, *, timeout):
            waits.append(timeout)
            acquired = lock.acquire(timeout=timeout)
            if acquired and stop == "handoff":
                f.queries.dispatch(dict(method="revoke", grant=other))
            return acquired

        release = lock.release

    with monkeypatch.context() as patch:
        patch.setattr(f.slot, "_lock", Handoff())
        attach = f.gateway._attach

        def connected(flight, sock):
            events.append("connected")
            return attach(flight, sock)

        patch.setattr(f.gateway, "_attach", connected)
        if task:
            verify = task.verify

            def checked():
                events.append("verified")
                return verify()

            patch.setattr(task, "verify", checked)
        waiter = f.post(other, opt_in=stop == "opt_in")
        assert _wait_for(lambda: bool(waits))
        if task:
            assert task.ticket is None and events == ["verified"]  # issuing the ticket
            events.clear()
        if stop == "revoke":
            f.queries.dispatch(dict(method="revoke", grant=other))
        elif stop == "expire":
            task.expiry = 0
        elif stop in ("disconnect", "opt_in"):
            waiter.close()
        elif stop == "half_close":
            waiter.sock.shutdown(socket.SHUT_WR)
        elif stop == "revision":
            analysis_snapshot.invalidate(task.case_id)
        elif stop == "live":
            assert _wait_for(lambda: len(waits) >= 3)
        # The owner is still blocked. Releasing it must not be necessary for cancellation.
        if stop in ("revoke", "expire", "disconnect", "opt_in"):
            assert _wait_for(lambda: len(f.gateway._flights) == 1, 2)
        assert not events and all(0 < wait <= .1 for wait in waits)
        f.resume.set()
        assert first.getresponse().read() == b"done"
        if stop in ("revoke", "handoff", "expire", "revision"):
            rejected = waiter.getresponse()
            assert rejected.status == 403 and json.loads(rejected.read())["error"]["type"] == "forbidden"
        elif stop in ("live", "half_close"):
            assert waiter.getresponse().read() == b"done"
        assert _wait_for(lambda: not f.gateway._flights)

    # Only an admitted turn consumes the prefix. A changed revision fails on the connected socket.
    if stop in ("live", "revision"):
        assert events == ["connected", "verified"]
    else:
        assert events == (["connected"] if stop == "half_close" else [])
    assert f.seen == [chat()] * (2 if stop in ("live", "half_close") else 1)
    assert not f.queries.published and not f.queries.read
    assert f.post(owner).getresponse().read() == b"done"
    reused = stop in ("revoke", "handoff", "expire", "disconnect", "opt_in")
    assert f.seen[-1] == ({**chat(), "cache_prompt": True} if reused else chat())


@pytest.mark.parametrize("stop,status", [("preempt", 429), ("timeout", 504), ("opt_in_half_close", 503)])
def test_foreground_wait_ends_while_another_owner_keeps_the_slot(foreground_slot, monkeypatch, stop, status):
    f, scope = foreground_slot, inference_slot.Scope()
    with f.slot.turn(scope, 0) as owner:
        if stop == "timeout":
            monkeypatch.setattr(agent_model, "UPSTREAM_TIMEOUT", .25)
        waiter = f.post(opt_in=stop == "opt_in_half_close")
        if stop == "preempt":
            assert _wait_for(lambda: bool(f.gateway._flights))
            f.preempt()
        elif stop == "opt_in_half_close":
            waiter.sock.shutdown(socket.SHUT_WR)
        reply = waiter.getresponse()
        assert reply.status == status
        assert reply.getheader("Retry-After") == (None if stop == "timeout" else "2")
        reply.read()
        assert _wait_for(lambda: not f.gateway._flights) and not f.seen
        owner.complete = True
    with f.slot.turn(scope, 0) as following:
        assert following.reuse


def _review_in_flight(provider, errors):
    """A review turn waiting on Qwen, as the gateway sends it."""
    try:
        provider._request("qwen35-9b", "/v1/chat/completions", chat())
    except Exception as error:
        errors.append(error.args)


def test_the_conversation_takes_qwen_from_a_review_turn(channel, lab):
    lab.modes(**{"qwen35-9b": {"hang": True}})  # the review's turn never answers by itself
    leased, release, errors = threading.Event(), threading.Event(), []

    def background():
        with channel.runtime.lease(("qwen35-9b",)) as provider:
            turn = threading.Thread(target=_review_in_flight, args=(provider, errors))
            turn.start()
            leased.set()
            turn.join(20)
            # The lease cannot go on with Qwen after the conversation took it.
            with pytest.raises(mr.ProviderError, match="lease ended"):
                provider.endpoints["qwen35-9b"]
            errors.append(("preempted", provider.preempted))
            release.wait(20)

    worker = threading.Thread(target=background)
    worker.start()
    assert leased.wait(10)
    time.sleep(0.5)  # the turn is with the model
    assert not channel.runtime.take_preempted()
    started = time.monotonic()
    result = {}
    client = threading.Thread(target=lambda: result.update(response=request(channel, "POST", "/v1/chat/completions", chat())[1]))
    client.start()
    # The review turn in flight is cut at once, not after its own time limit.
    assert _wait_for(lambda: len(errors) == 2, 8) and time.monotonic() - started < 8
    assert errors[0] == ("model transport or response failed",) and errors[1] == ("preempted", True)
    assert _wait_for(lambda: list(lab.bin.glob("cut-*.json")))
    # The queue is told once, and holds its work back while the conversation is fresh.
    assert channel.runtime.take_preempted() and not channel.runtime.take_preempted()
    assert channel.runtime.background_blocked()
    release.set()
    worker.join(10)
    client.join(20)


def test_a_review_does_not_take_qwen_from_a_conversation(channel, lab):
    lab.modes(**{"qwen35-9b": {"stream_chunks": 12, "chunk_seconds": 0.25}})
    _, response = request(channel, "POST", "/v1/chat/completions", chat(stream=True))
    assert response.status == 200 and b"data:" in response.read1(65536)
    # A lease that names Qwen, or that looks it up later, gives way: nothing is cut.
    with pytest.raises(mr.ProviderError, match="lease ended"):
        with channel.runtime.lease(("qwen35-9b",)):
            pass
    with channel.runtime.lease(("d1-2b",)) as provider:
        with pytest.raises(mr.ProviderError, match="lease ended"):
            provider.endpoints["qwen35-9b"]
        # The mark belongs to the lease that gave way.
        assert channel.runtime.take_preempted()
    assert b"[DONE]" in response.read()
    assert not list(lab.bin.glob("cut-*.json"))


def test_batch_work_yields_to_a_conversation_and_to_a_review(channel, lab, monkeypatch):
    runtime = channel.runtime
    cuts = []
    runtime.on_front_yield(lambda: cuts.append("batch"), kind="batch")
    with runtime.front(10, kind="batch"):
        # A conversation cuts batch work in flight; a second batch request is refused while it runs.
        with runtime.front(10):
            assert cuts == ["batch"]
            with pytest.raises(mr.FrontBusy):
                with runtime.front(1, kind="batch"):
                    pass
    # The conversation has only just ended.
    with pytest.raises(mr.FrontBusy):
        with runtime.front(1, kind="batch"):
            pass
    monkeypatch.setattr(mr, "CHAT_GRACE_SECONDS", 0)
    with runtime.front(10):
        pass
    with runtime.front(10, kind="batch"):
        pass
    # A lease refuses batch work, and a review that takes Qwen cuts what is in flight.
    with runtime.lease(("d1-2b",)) as provider:
        with pytest.raises(mr.FrontBusy):
            with runtime.front(1, kind="batch"):
                pass
    del cuts[:]
    with runtime.front(10, kind="batch"):
        worker = threading.Thread(target=lambda: runtime.lease(("qwen35-9b",)).__enter__())
        worker.start()
        assert _wait_for(lambda: cuts == ["batch"])
    with pytest.raises(ValueError):
        runtime.on_front_yield(lambda: None, kind="review")


def test_foreground_use_keeps_the_models_loaded_until_it_ends(channel, lab, monkeypatch):
    monkeypatch.setattr(mr, "IDLE_SECONDS", 1)
    lab.modes(**{"qwen35-9b": {"stream_chunks": 12, "chunk_seconds": 0.25}})
    request(channel, "POST", "/v1/chat/completions", chat())[1].read()  # arms the idle clock
    _, response = request(channel, "POST", "/v1/chat/completions", chat(stream=True))
    assert response.status == 200
    text = response.read()
    assert b"[DONE]" in text  # the idle clock ran out mid-stream: the request was not cut by an unload
    assert len(lab.started("qwen35-9b")) == 1
    assert channel.runtime._processes  # still loaded right after the request
    assert _wait_for(lambda: not channel.runtime._processes, 5)  # and unloaded once idle


def test_a_slow_cold_start_answers_503_and_keeps_loading(channel, lab, monkeypatch):
    monkeypatch.setattr(agent_model, "LOAD_WAIT_SECONDS", 0.5)
    lab.modes(**{"qwen35-9b": {"load_seconds": 2}})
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
    assert len(lab.started("qwen35-9b")) == 1  # one load, continued after the first 503


def test_closing_the_runtime_refuses_the_channel(channel):
    channel.runtime.close()
    assert agent_model.describe(channel.app)["available"] is False
    _, response = request(channel, "POST", "/v1/chat/completions", chat())
    assert response.status == 503
