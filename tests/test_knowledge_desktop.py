"""The desktop's knowledge base wiring: engine digest, the product Qwen, cases and the review's Harness."""
import hashlib
import time
from types import SimpleNamespace

from fastapi import FastAPI
import pytest

from app import paths as app_paths
from app.services import agent_model, model_runtime
from app.services.knowledge import desktop, engine


def _wait(check):
    for _ in range(200):
        if check.reason() != "engine_checking":
            return check.reason()
        time.sleep(0.01)
    raise AssertionError("engine check did not finish")


def test_engine_is_usable_only_with_the_given_digest(tmp_path):
    folder = tmp_path / "engine"
    folder.mkdir()
    (folder / engine.EXECUTABLE).write_bytes(b"synthetic engine")
    digest = hashlib.sha256(b"synthetic engine").hexdigest()
    assert _wait(desktop.EngineCheck({"path": str(folder), "sha256": digest})) is None
    assert _wait(desktop.EngineCheck({"path": str(folder), "sha256": "0" * 64})) == "engine_unavailable"
    assert _wait(desktop.EngineCheck({"path": str(tmp_path / "absent"), "sha256": digest})) == "engine_unavailable"
    assert desktop.EngineCheck(None).reason() == "engine_unavailable"


def test_an_unchanged_engine_is_not_hashed_again(tmp_path, monkeypatch):
    import os
    folder = tmp_path / "engine"
    folder.mkdir()
    executable = folder / engine.EXECUTABLE
    executable.write_bytes(b"synthetic engine")
    entry = {"path": str(folder), "sha256": hashlib.sha256(b"synthetic engine").hexdigest()}
    record = tmp_path / "knowledge" / "engine-verified.json"
    assert _wait(desktop.EngineCheck(entry, record)) is None and record.is_file()
    hashed = []
    real = engine.verify
    monkeypatch.setattr(engine, "verify", lambda *args: hashed.append(args) or real(*args))
    assert _wait(desktop.EngineCheck(entry, record)) is None and hashed == []
    # Another digest (an update) or a changed file is hashed again, and a damaged file is refused.
    executable.write_bytes(b"synthetic enginf")
    os.utime(executable, ns=(1, 1))
    assert _wait(desktop.EngineCheck(entry, record)) == "engine_unavailable" and len(hashed) == 1
    executable.write_bytes(b"synthetic engine")
    assert _wait(desktop.EngineCheck(entry, record)) is None and len(hashed) == 2
    other = dict(entry, sha256="0" * 64)
    assert _wait(desktop.EngineCheck(other, record)) == "engine_unavailable" and len(hashed) == 3


class Ready:
    def reason(self):
        return None


def test_models_offer_only_the_product_qwen_through_the_foreground_forwarder(monkeypatch):
    app = FastAPI()
    models = desktop.ProductModels(app, Ready())
    # Source run: no model runtime, no chat model.
    assert models.chat_models() == {}
    assert models.available() == "runtime_absent"
    assert models.embedding_model_id is None
    app.state.model_runtime = SimpleNamespace(front=lambda wait: None)
    ports = {"chat": 41234, "batch": 41235}
    routes = {kind: {"available": True, "baseUrl": f"http://127.0.0.1:{port}/v1", "model": model_runtime.RECHECK,
                     "apiKey": kind, "embedding": "qwen3-embedding-06b"} for kind, port in ports.items()}
    monkeypatch.setattr(agent_model, "route", lambda _app, kind="chat": routes[kind])
    assert models.chat_models() == {"9b": model_runtime.RECHECK}
    assert models.available() is None
    assert models.batch_ready() is True
    assert models.embedding_model_id == "qwen3-embedding-06b"
    # Questions go through the knowledge chat tier; indexing and extraction through the batch tier.
    assert models.upstream_spec("foreground") == {"kind": "loopback", "port": 41234, "key": "chat"}
    assert models.upstream_spec("batch") == {"kind": "loopback", "port": 41235, "key": "batch"}
    routes["batch"] = {"available": False, "reason": "front_busy"}
    assert models.available() is None
    assert models.batch_ready() is False
    assert models.embedding_model_id is None
    with pytest.raises(RuntimeError):
        models.upstream_spec("batch")
    # Only the embedding model: indexing gets the batch forwarder, anything that generates does not.
    routes["batch"] = {"available": False, "reason": "models_missing", "baseUrl": "http://127.0.0.1:41235/v1",
                       "apiKey": "batch", "embedding": "qwen3-embedding-06b"}
    assert models.upstream_spec("batch", embedding_only=True) == {"kind": "loopback", "port": 41235, "key": "batch"}
    with pytest.raises(RuntimeError):
        models.upstream_spec("batch")
    routes["chat"] = {"available": False, "reason": "models_missing"}
    assert models.available() == "models_missing"
    with pytest.raises(RuntimeError):
        models.upstream_spec("foreground")
    unchecked = desktop.ProductModels(app, desktop.EngineCheck(None))
    assert unchecked.available() == "engine_unavailable"


def test_attach_mounts_the_routes_without_an_engine(tmp_path, monkeypatch, database):
    monkeypatch.setattr(app_paths, "DATA_DIR", tmp_path / "data")
    monkeypatch.delenv("FUNDS_TRACE_NODE", raising=False)
    app = FastAPI()
    service = desktop.attach(app, None, None)
    try:
        assert service is not None
        assert {r.path for r in app.routes} >= {"/api/knowledge/bind", "/api/knowledge/home"}
        # The entry script route belongs to app/main.py; attach hands it the service.
        assert app.state.knowledge is service
        assert service.models.available() == "engine_unavailable"
        # Questions need the review's checked tree; without a runtime there is none.
        assert service.harness() is None
        assert service.case_lookup("999999") is None
        case = database.q("insert into cases(name) values ('合成案件') returning id, created_at")[0]
        # The same incarnation key the Agent gateway builds from /api/cases.
        assert service.lookup(str(case["id"])) == {"id": str(case["id"]), "created_at": case["created_at"]}
    finally:
        service.close()


def test_review_locations_prepare_the_tree_under_the_lease_lock():
    import threading

    class Host:
        def __init__(self, found, prepared=None):
            self.found, self.prepared, self.calls = found, prepared, 0

        def available(self):
            return None

        def prepare(self):
            # Never beside a review: the knowledge reader holds the lease lock while preparing.
            assert not runtime._lease_lock.acquire(blocking=False)
            self.calls += 1
            self.found = self.prepared

        def locations(self):
            return self.found

    tree = {"files": "f", "node": "n", "profile": "p"}
    runtime = model_runtime.ModelRuntime.__new__(model_runtime.ModelRuntime)
    runtime._reason = lambda: None
    runtime._lease_lock = threading.Lock()
    runtime._closed = False
    # Already prepared by a lease: returned without preparing again.
    runtime._host = Host(tree)
    assert runtime.review_locations() == tree and runtime._host.calls == 0
    # Never prepared (no review has run yet): the reader prepares it once.
    runtime._host = Host(None, tree)
    assert runtime.review_locations() == tree and runtime._host.calls == 1
    assert runtime._lease_lock.acquire(blocking=False)
    runtime._lease_lock.release()
    # Preparation failed (latched): None, and the lock is released.
    runtime._host = Host(None, None)
    assert runtime.review_locations() is None
    # A review holds the lease and has prepared the tree: no wait.
    runtime._host = Host(tree)
    with runtime._lease_lock:
        assert runtime.review_locations() == tree
    # A lease holds the lock and the tree is not ready yet: no waiting for the lease, "not ready" at once.
    import time
    runtime._host = Host(None, tree)
    with runtime._lease_lock:
        started = time.monotonic()
        assert runtime.review_locations() is None
        assert time.monotonic() - started < 2 and runtime._host.calls == 0
    runtime._host = object()
    assert runtime.review_locations() is None
    runtime._host = Host(tree)
    runtime._reason = lambda: "models_missing"
    assert runtime.review_locations() is None


def test_the_application_always_serves_the_knowledge_entry():
    from app.main import app as application
    assert "/api/knowledge/rail.js" in {getattr(r, "path", None) for r in application.routes}
