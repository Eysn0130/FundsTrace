"""The knowledge base's own model forwarders (agent_model.route) over the model runtime's tier interface.

A stub runtime stands in for model_runtime's tiers (front/embed by kind, front_reason by role); a stub
upstream answers instead of llama-server. Synthetic requests only."""
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from types import SimpleNamespace

import pytest

from app.services import agent_model, model_runtime


class Upstream(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        self.paths = []
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                server.paths.append(self.path)
                payload = json.dumps({"path": self.path}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        super().__init__(("127.0.0.1", 0), Handler)
        Thread(target=self.serve_forever, daemon=True).start()


class Tiers:
    """model_runtime's tier primitives as D1 defines them, with switches for the tests."""

    def __init__(self, port):
        self.port = port
        self.busy = set()        # kinds refused with FrontBusy
        self.reasons = {}        # (kind, role) -> reason
        self.calls = []
        self.yields = []

    def front_reason(self, kind="chat", role=model_runtime.RECHECK):
        return self.reasons.get((kind, role))

    def on_front_yield(self, callback, kind="chat", role=model_runtime.RECHECK):
        self.yields.append((kind, role))

    @contextmanager
    def _serve(self, what, kind):
        self.calls.append((what, kind))
        if kind in self.busy:
            raise model_runtime.FrontBusy()
        yield self.port

    def front(self, wait, kind="chat"):
        return self._serve("front", kind)

    def embed(self, wait, kind="chat"):
        return self._serve("embed", kind)


@pytest.fixture
def tiers():
    upstream = Upstream()
    runtime = Tiers(upstream.server_port)
    app = SimpleNamespace(state=SimpleNamespace(model_runtime=runtime))
    yield SimpleNamespace(app=app, runtime=runtime, upstream=upstream)
    agent_model.close(app)
    upstream.shutdown()
    upstream.server_close()


def call(described, method, path, body=None):
    port = int(described["baseUrl"].rsplit(":", 1)[1].split("/")[0])
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Host": f"127.0.0.1:{port}", "Authorization": f"Bearer {described['apiKey']}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    connection.request(method, path, body=data, headers=headers)
    response = connection.getresponse()
    return response, response.read()


def test_each_tier_has_its_own_forwarder_and_key(tiers):
    chat = agent_model.route(tiers.app, "chat")
    batch = agent_model.route(tiers.app, "batch")
    assert chat["available"] and batch["available"]
    assert chat["baseUrl"] != batch["baseUrl"] and chat["apiKey"] != batch["apiKey"]
    assert chat["embedding"] == batch["embedding"] == agent_model.EMBED_MODEL
    # Each forwarder gives way at its own tier, for Qwen and for the embedding model separately.
    assert sorted(tiers.runtime.yields) == sorted((kind, role) for kind in ("batch", "chat")
                                                  for role in (model_runtime.RECHECK, model_runtime.EMBED))
    # The same tier is the same forwarder.
    assert agent_model.route(tiers.app, "batch") == batch
    with pytest.raises(ValueError):
        agent_model.AgentModel(tiers.runtime, "review", True)


def test_requests_reach_their_tier_and_role(tiers):
    batch = agent_model.route(tiers.app, "batch")
    response, body = call(batch, "GET", "/v1/models")
    assert [m["id"] for m in json.loads(body)["data"]] == [model_runtime.RECHECK, agent_model.EMBED_MODEL]
    response, body = call(batch, "POST", "/v1/embeddings", {"model": agent_model.EMBED_MODEL, "input": ["合成"]})
    assert response.status == 200 and b"/v1/embeddings" in body
    response, _ = call(batch, "POST", "/v1/chat/completions", {"model": model_runtime.RECHECK, "messages": []})
    assert response.status == 200
    assert tiers.runtime.calls == [("embed", "batch"), ("front", "batch")]
    assert tiers.upstream.paths == ["/v1/embeddings", "/v1/chat/completions"]


def test_a_busy_tier_answers_429_to_retry(tiers):
    batch = agent_model.route(tiers.app, "batch")
    tiers.runtime.busy.add("batch")
    for path in ("/v1/embeddings", "/v1/chat/completions"):
        response, body = call(batch, "POST", path, {"input": "合成"})
        assert response.status == 429 and response.getheader("Retry-After")
    assert tiers.upstream.paths == []


def test_the_panel_forwarder_has_no_embeddings(tiers):
    panel = agent_model.describe(tiers.app)
    assert "embedding" not in panel
    response, body = call(panel, "GET", "/v1/models")
    assert [m["id"] for m in json.loads(body)["data"]] == [model_runtime.RECHECK]
    response, _ = call(panel, "POST", "/v1/embeddings", {"input": "合成"})
    assert response.status == 404 and tiers.upstream.paths == []


def test_a_missing_embedding_file_does_not_take_the_chat_tiers_down(tiers):
    # The fourth download (the embed role) missing, downloading or failing its check: the library is
    # keyword-only for now, questions and extraction go on.
    tiers.runtime.reasons[("batch", agent_model.EMBED_MODEL)] = "models_missing"
    tiers.runtime.reasons[("chat", agent_model.EMBED_MODEL)] = "models_missing"
    batch = agent_model.route(tiers.app, "batch")
    assert batch["available"] and batch["embedding"] is None
    assert agent_model.route(tiers.app, "chat")["available"]
    assert agent_model.describe(tiers.app)["available"]


def test_a_tier_without_its_model_reports_why(tiers):
    tiers.runtime.reasons[("batch", model_runtime.RECHECK)] = "insufficient_memory"
    tiers.runtime.reasons[("batch", model_runtime.EMBED)] = "insufficient_memory"
    assert agent_model.route(tiers.app, "batch") == {"available": False, "reason": "insufficient_memory"}
    # No forwarder starts while neither model can run.
    assert ("batch", True) not in tiers.app.state.knowledge_models
    tiers.runtime.reasons[("batch", model_runtime.RECHECK)] = "something_new"
    assert agent_model.route(tiers.app, "batch") == {"available": False, "reason": "runtime_failed"}
    # The embedding model alone is enough for the forwarder: it serves embeddings while Qwen cannot run.
    tiers.runtime.reasons[("batch", model_runtime.RECHECK)] = "models_missing"
    del tiers.runtime.reasons[("batch", model_runtime.EMBED)]
    alone = agent_model.route(tiers.app, "batch")
    assert alone["available"] is False and alone["reason"] == "models_missing"
    assert alone["embedding"] == agent_model.EMBED_MODEL and alone["baseUrl"].startswith("http://127.0.0.1:")


def test_wiki_work_cut_by_higher_tiers_is_sent_again_and_completes():
    # The whole chain a Wiki extraction rides on: the engine's relay (batch) -> open_upstream -> the batch forwarder
    # -> the model. Cut before its answer starts and cut mid-stream, the same request is sent again and completes;
    # the engine never sees a partial answer.
    import time
    from threading import Event
    from app.services.knowledge.models import open_upstream
    from app.services.knowledge.relay import Relay

    started, release, answers = Event(), Event(), []

    class Slow(ThreadingHTTPServer):
        daemon_threads = True

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            answers.append(1)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"part"}}]}\n\n')
            self.wfile.flush()
            if len(answers) == 1:
                started.set()
                release.wait(10)  # held mid-stream until the test cuts it
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"end"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')

    model = Slow(("127.0.0.1", 0), Handler)
    Thread(target=model.serve_forever, daemon=True).start()
    runtime = Tiers(model.server_port)
    cuts = {}
    runtime.on_front_yield = lambda callback, kind="chat", role=model_runtime.RECHECK: cuts.setdefault((kind, role), callback)
    app = SimpleNamespace(state=SimpleNamespace(model_runtime=runtime))
    batch = agent_model.route(app, "batch")
    port = int(batch["baseUrl"].rsplit(":", 1)[1].split("/")[0])
    upstream = open_upstream({"kind": "loopback", "port": port, "key": batch["apiKey"]}, "batch")
    # First a refusal (a review holds Qwen), then a cut mid-stream, then the full answer.
    runtime.busy.add("batch")
    with Relay(upstream, "engine-key", model="qwen35-9b", priority="batch") as relay:
        result = {}

        def engine():
            connection = HTTPConnection("127.0.0.1", relay.port, timeout=60)
            connection.request("POST", "/v1/chat/completions", body=json.dumps(
                {"model": "qwen35-9b", "stream": True, "messages": [{"role": "user", "content": "合成"}]}),
                headers={"Authorization": "Bearer engine-key", "Content-Type": "application/json"})
            response = connection.getresponse()
            result["status"], result["body"] = response.status, response.read()

        caller = Thread(target=engine, daemon=True)
        caller.start()
        time.sleep(0.5)
        runtime.busy.discard("batch")
        assert started.wait(15)
        cuts[("batch", model_runtime.RECHECK)]()  # a review takes Qwen
        release.set()
        caller.join(30)
        assert not caller.is_alive()
    agent_model.close(app)
    model.shutdown()
    model.server_close()
    assert result["status"] == 200
    assert result["body"].count(b"part") == 1 and b"[DONE]" in result["body"]
    assert len(answers) == 2
    [call] = [c for c in relay.calls if c["role"] == "wiki"]
    assert call["held"] >= 2


@pytest.mark.parametrize("when", ["before_headers", "mid_stream"])
def test_batch_work_whose_model_process_ended_once_is_sent_again(when):
    # The model connection drops with no cut mark (the process ended on its own): sent again, counted as a
    # failure, and the count starts over after the answer that follows.
    import socket
    from app.services.knowledge.models import open_upstream
    from app.services.knowledge.relay import Relay

    answers = []

    class Model(ThreadingHTTPServer):
        daemon_threads = True

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            answers.append(1)
            if len(answers) == 1:
                if when == "mid_stream":
                    # Like llama-server, a stream is sent in chunks; the process ends before the last chunk.
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    data = b'data: {"choices":[{"delta":{"content":"part"}}]}\n\n'
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
                    self.wfile.flush()
                # The process is gone: the socket closes with no normal end.
                self.connection.shutdown(socket.SHUT_RDWR)
                self.close_connection = True
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"whole"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')

    model = Model(("127.0.0.1", 0), Handler)
    Thread(target=model.serve_forever, daemon=True).start()
    app = SimpleNamespace(state=SimpleNamespace(model_runtime=Tiers(model.server_port)))
    batch = agent_model.route(app, "batch")
    port = int(batch["baseUrl"].rsplit(":", 1)[1].split("/")[0])
    upstream = open_upstream({"kind": "loopback", "port": port, "key": batch["apiKey"]}, "batch")
    try:
        with Relay(upstream, "engine-key", model="qwen35-9b", priority="batch") as relay:
            connection = HTTPConnection("127.0.0.1", relay.port, timeout=60)
            connection.request("POST", "/v1/chat/completions", body=json.dumps(
                {"model": "qwen35-9b", "stream": True, "messages": [{"role": "user", "content": "合成"}]}),
                headers={"Authorization": "Bearer engine-key", "Content-Type": "application/json"})
            response = connection.getresponse()
            body = response.read()
    finally:
        agent_model.close(app)
        model.shutdown()
        model.server_close()
    assert response.status == 200 and b"whole" in body and b"part" not in body and len(answers) == 2
    [call] = [c for c in relay.calls if c["role"] == "wiki"]
    assert call["held"] >= 1 and call["failed"] == 1 and call["code"] == 200
    assert relay.failures == 0 and not relay.model_failed


def test_a_model_that_keeps_failing_stops_the_batch_task_but_cuts_never_count():
    import socket
    from app.services.knowledge.models import open_upstream
    from app.services.knowledge.relay import MODEL_FAILURES, Relay

    plan = []  # per request: "crash", "cut" or "answer"

    class Model(ThreadingHTTPServer):
        daemon_threads = True

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            step = plan.pop(0)
            if step == "cut":
                cuts[("batch", model_runtime.RECHECK)]()  # a higher tier took the model
            if step in ("crash", "cut"):
                self.connection.shutdown(socket.SHUT_RDWR)
                self.close_connection = True
                return
            payload = b'{"choices":[{"message":{"content":"whole"}}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    model = Model(("127.0.0.1", 0), Handler)
    Thread(target=model.serve_forever, daemon=True).start()
    runtime = Tiers(model.server_port)
    cuts = {}
    runtime.on_front_yield = lambda callback, kind="chat", role=model_runtime.RECHECK: cuts.setdefault((kind, role), callback)
    app = SimpleNamespace(state=SimpleNamespace(model_runtime=runtime))
    batch = agent_model.route(app, "batch")
    port = int(batch["baseUrl"].rsplit(":", 1)[1].split("/")[0])
    upstream = open_upstream({"kind": "loopback", "port": port, "key": batch["apiKey"]}, "batch")

    def ask(relay):
        connection = HTTPConnection("127.0.0.1", relay.port, timeout=60)
        connection.request("POST", "/v1/chat/completions", body=json.dumps(
            {"model": "qwen35-9b", "messages": [{"role": "user", "content": "合成"}]}),
            headers={"Authorization": "Bearer engine-key", "Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, response.read()

    try:
        with Relay(upstream, "engine-key", model="qwen35-9b", priority="batch") as relay:
            # Cuts between failures neither count nor reset: two crashes, cuts, then the answer.
            plan[:] = ["crash", "cut", "cut", "crash", "answer"]
            assert ask(relay) == (200, b'{"choices":[{"message":{"content":"whole"}}]}')
            assert relay.failures == 0 and not relay.model_failed
            # The model fails on this input every time: the request ends at the limit, the task can stop.
            plan[:] = ["crash"] * MODEL_FAILURES + ["answer"]
            status, _ = ask(relay)
            assert status == 502 and relay.model_failed and plan == ["answer"]
    finally:
        agent_model.close(app)
        model.shutdown()
        model.server_close()
    [first, second] = [c for c in relay.calls if c["role"] == "wiki"]
    assert first["failed"] == 2 and first["held"] == 4
    assert second["failed"] == MODEL_FAILURES and second["code"] == 502


def test_a_failed_model_ends_the_document_wait_with_its_own_reason():
    from app.services.knowledge import library
    provider = SimpleNamespace(model_failed=True)
    with pytest.raises(RuntimeError, match="^Local model failed repeatedly"):
        library.wait_document(None, "d", provider, lambda *a, **k: None)
