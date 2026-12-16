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
