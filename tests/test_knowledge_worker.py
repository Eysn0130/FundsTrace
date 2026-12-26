"""The knowledge worker's stdin payload, event lines and failure codes."""
import io
import json
import sys
from types import SimpleNamespace

import pytest

from app import paths as app_paths
from app.services.knowledge import library, paths, service, worker


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    folder = (tmp_path / "data").resolve()
    monkeypatch.setattr(app_paths, "DATA_DIR", folder)
    return folder


def run(monkeypatch, capsys, payload):
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(payload).encode())))
    monkeypatch.setattr(worker, "requests", [])
    monkeypatch.setattr(worker, "phase", "starting")
    code = 0
    try:
        worker.main()
    except SystemExit as stop:
        code = stop.code
    return code, [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_events_and_failure_code_from_an_action(data_dir, monkeypatch, capsys):
    root = paths.general_root()
    library.seed(root)
    seen = {}

    def stub(payload, workspace, engine, before):
        seen.update(root=workspace, engine=engine, before=before)
        worker.send("loading")
        worker.requests.append({"role": "wiki", "code": 200, "ms": 4, "size": 9, "sha256": "x"})
        worker.send("processing", phase="parsing")
        raise RuntimeError("Insufficient space for staging")

    monkeypatch.setitem(worker.ACTIONS, "stub", stub)
    payload = {"action": "stub", "root": str(root), "base": library.state(root), "engine": "/engine"}
    code, events = run(monkeypatch, capsys, payload)
    assert code == 1
    assert seen["root"] == root and str(seen["engine"]) == "/engine" and seen["before"] == payload["base"]
    assert [e["event"] for e in events] == ["loading", "processing", "failed"]
    # Only counts and codes of the last requests leave the worker, never sizes or digests.
    assert events[-1] == {"event": "failed", "reason": "RuntimeError", "stage": "processing", "code": "capacity",
                          "detail": "Insufficient space for staging", "requests": [{"role": "wiki", "code": 200, "ms": 4}]}


@pytest.mark.parametrize("message,code", [("DSH exit 3 abc", "harness_exit"), ("Stale review", "stale"),
                                          ("Something else", "other")])
def test_failure_table(data_dir, monkeypatch, capsys, message, code):
    root = paths.general_root()
    library.seed(root)

    def stub(*_):
        raise ValueError(message)

    monkeypatch.setitem(worker.ACTIONS, "stub", stub)
    _, events = run(monkeypatch, capsys, {"action": "stub", "root": str(root), "base": library.state(root),
                                          "engine": "/engine"})
    assert events == [{"event": "failed", "reason": "ValueError", "stage": "starting", "code": code,
                       "detail": message, "requests": []}]


def test_workspace_and_base_are_checked_again(data_dir, monkeypatch, capsys, tmp_path):
    root = paths.general_root()
    library.seed(root)
    called = []
    monkeypatch.setitem(worker.ACTIONS, "stub", lambda *_: called.append(1))
    stale = {**library.state(root), "sequence": 5}
    _, events = run(monkeypatch, capsys, {"action": "stub", "root": str(root), "base": stale, "engine": "/e"})
    assert events[-1]["event"] == "failed"
    outside = tmp_path / "other"
    outside.mkdir()
    _, events = run(monkeypatch, capsys, {"action": "stub", "root": str(outside), "base": stale, "engine": "/e"})
    assert events[-1]["event"] == "failed" and events[-1]["reason"] == "ValueError"
    assert called == []


def test_spawned_worker_speaks_the_same_protocol(tmp_path):
    # The real launcher, source mode: a workspace outside the data folder is refused in the child.
    proc = service.spawn_worker({"action": "review", "root": str(tmp_path), "base": {}, "engine": "/e"})
    with proc:
        lines = [json.loads(line) for line in proc.stdout]
    assert proc.returncode == 1
    assert lines == [{"event": "failed", "reason": "ValueError", "stage": "starting", "code": "other",
                      "detail": "Isolated working directory required", "requests": []}]


def test_an_engine_that_would_not_start_hands_its_last_log_lines_to_the_local_journal(data_dir, monkeypatch, capsys):
    root = paths.general_root()
    library.seed(root)

    def stub(*_):
        error = RuntimeError("fundstrace-kb.exe exited 3")
        error.engine_log = "open dict failed"
        raise error

    monkeypatch.setitem(worker.ACTIONS, "stub", stub)
    _, events = run(monkeypatch, capsys, {"action": "stub", "root": str(root), "base": library.state(root),
                                          "engine": "/engine"})
    assert events == [{"event": "failed", "reason": "RuntimeError", "stage": "starting", "code": "other",
                       "detail": "fundstrace-kb.exe exited 3", "engine_log": "open dict failed", "requests": []}]


def test_the_timeline_leaves_out_sizes_digests_and_anything_else():
    calls = [{"role": "wiki", "code": 200, "ms": 9, "size": 9, "sha256": "x", "held": 2, "cut": True,
              "prompt_tokens": 5, "prompt_ms": 7, "predicted_ms": 3, "tools": ["t"]}, {"role": "embedding"}]
    assert worker.timeline(calls, 1) == [{"role": "embedding"}]
    assert worker.timeline(calls, 60)[0] == {"role": "wiki", "code": 200, "ms": 9, "held": 2, "cut": True,
                                             "prompt_tokens": 5, "prompt_ms": 7, "predicted_ms": 3}


def test_diagnostic_fields_are_checked_by_value_as_well_as_by_name():
    assert worker.timeline([{"role": "SYN-RAW", "finish": "SYN-RAW", "prompt_ms": "SYN-RAW",
                             "completion_tokens": [1], "code": 200, "cut": "SYN-RAW"}], 6) == [{"code": 200}]
    error = worker.agent.HarnessExit(SimpleNamespace(returncode=3, stderr=b"dsh: SYN_RAW: 500\n"))
    assert error.diagnostic["reason"] == "unknown" and "SYN" not in str(error)
    assert error.diagnostic["exit"] == 3 and len(error.diagnostic["digest"]) == 12


def test_the_time_limit_of_a_document_does_not_count_the_wait_for_the_model(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(library.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(library.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + 600))
    monkeypatch.setattr(library, "pending", lambda store: {})
    provider = SimpleNamespace(waiting=True, model_failed=False,
                               summarize=lambda: {"count": 1, "inflight": int(clock[0] < 9000)})
    store = SimpleNamespace(api=lambda path: {"parse_status": "completed" if clock[0] >= 9000 else "processing"})
    events = []
    library.wait_document(store, "d", provider, lambda event, **info: events.append(info))
    assert clock[0] > 9000 and events[0]["waiting"] is True
    provider.waiting = False
    clock[0] = 0
    with pytest.raises(TimeoutError):
        library.wait_document(store, "d", provider, lambda *a, **k: None)
