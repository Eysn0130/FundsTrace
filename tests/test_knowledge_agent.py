"""The per-question Harness profile is the product's review profile, pointed at one library."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
from threading import Thread

import pytest

from app.services import official_review_runtime as runtime
from app.services.knowledge import agent

REVIEW_PROFILE = Path(__file__).resolve().parents[1] / "desktop/review-runtime/profile/cordis.patch.yml"


def test_review_profile_is_pointed_at_the_library_and_model():
    text = agent.profile_text(REVIEW_PROFILE.read_text("utf8"), "qwen35-4b")
    assert "process.env.KB_MCP_URL" in text and "'Bearer ' + process.env.KB_MCP_KEY" in text
    assert "qwen35-9b" not in text and text.count("qwen35-4b") == 2 and "maxTokens: 768" in text
    # The model still goes through the relay's per-question gate.
    assert "Number(process.env.FUNDS_TRACE_REVIEW_GATE) + '/v1'" in text


def test_a_changed_profile_is_refused():
    with pytest.raises(RuntimeError, match="profile changed"):
        agent.profile_text("- insert: []\n", "qwen35-4b")


def test_unverified_harness_is_refused(tmp_path):
    with pytest.raises(RuntimeError, match="DSH inventory verification failed"):
        agent.check_runtime({"files": tmp_path, "node": tmp_path / "node", "profile": tmp_path})


def test_an_answer_whose_search_lost_its_vectors_is_not_shown_as_complete():
    from app.services.knowledge.agent import vectors_used
    ok = {"role": "embedding", "code": 200, "ms": 12}
    dsh = {"role": "dsh", "code": 200, "ms": 900}
    assert vectors_used([ok, dsh], ["mcp__fundstrace__search_knowledge"])
    # The engine fell back to keywords: the query embedding failed, was cut, or never came back.
    assert not vectors_used([{**ok, "code": 503}, dsh], ["mcp__fundstrace__search_knowledge"])
    assert not vectors_used([{**ok, "cut": True}, dsh], ["mcp__fundstrace__search_knowledge"])
    assert not vectors_used([{"role": "embedding"}, dsh], ["mcp__fundstrace__search_knowledge"])
    # A search with no query embedding at all ran on keywords alone.
    assert not vectors_used([dsh], ["mcp__fundstrace__search_knowledge"])
    # Reading a Wiki page needs no embedding.
    assert vectors_used([dsh], ["mcp__fundstrace__read_wiki"])


def test_the_harness_exit_reason_is_kept_as_codes_only():
    # The Harness's own lines, as it writes them when the model or the library's tools refuse.
    loading = b'dsh: SERVER: 503: {"type":"loading","message":"The local model is loading"}\n'
    assert agent.harness_reason(loading) == "SERVER_503"
    assert agent.harness_reason(b"dsh: SERVER: 503 status code (no body)\n") == "SERVER_503"
    tools = (b"dsh: warning: 1 entry did not activate\n"
             b"mcp-fundstrace (@deepseek-ai/dsh-mcp-client): Error: mcp-client(fundstrace): initial connection or "
             b"tool synchronization failed\n    at Object.apply (file:///C:/Users/someone/x.js:1:1)\n"
             b"dsh: TRANSPORT: Connection error.: connect ECONNREFUSED 127.0.0.1:9\n")
    assert agent.harness_reason(tools) == "MCP_START+TRANSPORT"
    assert agent.harness_reason(b"\xff\xfe broken") == "unknown"


def test_the_product_tree_carries_what_the_proxy_block_loads():
    # A question's environment names a dead proxy, and the Harness then loads undici to install it.
    assert "HTTP_PROXY" in agent.clean_env.__globals__["BLACKHOLE"]
    assert "undici" in runtime.PACKAGES


def test_a_folder_that_cannot_be_removed_does_not_cost_the_answer(tmp_path, monkeypatch):
    # Windows reports a file past its path limit as "directory not empty" on the folders above it.
    remove = shutil.rmtree

    def stuck(path, ignore_errors=False, **_options):
        if not ignore_errors:
            raise OSError(41, "directory not empty")

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", stuck)
        with agent.question_folder(tmp_path / "scratch") as first:
            (first / "note").write_text("SYN", "utf8")
            answer = "SYN answer"
    assert answer and first.exists() and shutil.rmtree is remove
    # The next question clears it and leaves nothing of its own.
    with agent.question_folder(tmp_path / "scratch") as second:
        assert not first.exists() and second.is_dir()
    assert not list((tmp_path / "scratch").iterdir())


def test_a_question_folder_past_the_windows_path_limit_is_removed(tmp_path):
    with agent.question_folder(tmp_path / "scratch") as folder:
        deep = str(folder)
        prefix = "\\\\?\\" if os.name == "nt" else ""
        while len(deep) < 300:
            deep = os.path.join(deep, "native-cache-segment")
        os.makedirs(prefix + deep)
        with open(os.path.join(prefix + deep, "addon.node"), "wb") as file:
            file.write(b"SYN")
    assert not list((tmp_path / "scratch").iterdir())


def test_read_only_leftovers_are_removed_when_the_service_starts(tmp_path):
    inner = tmp_path / "chat-left" / "locked"
    inner.mkdir(parents=True)
    (inner / "note.txt").write_text("SYN")
    (inner / "note.txt").chmod(0o444)
    inner.chmod(0o555)
    (tmp_path / "profile").mkdir()
    assert agent.sweep(tmp_path) == 0
    assert [p.name for p in tmp_path.iterdir()] == ["profile"]


@contextmanager
def _gateway():
    """A synthetic library endpoint with one tool and a model that answers at once."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, code, body=b"", kind="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.reply(405)

        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(message.get("method") or self.path)
            if self.path != "/mcp":
                chunk = {"id": "1", "object": "chat.completion.chunk", "choices": [
                    {"index": 0, "delta": {"role": "assistant", "content": "SYN answer"}, "finish_reason": "stop"}]}
                return self.reply(200, f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode(), "text/event-stream")
            if "id" not in message:
                return self.reply(202)
            results = {
                "initialize": {"protocolVersion": message.get("params", {}).get("protocolVersion"),
                               "capabilities": {"tools": {}}, "serverInfo": {"name": "syn", "version": "1"}},
                "tools/list": {"tools": [{"name": "search_knowledge", "description": "SYN",
                                          "inputSchema": {"type": "object", "properties": {}}}]}}
            body = ({"result": results[message["method"]]} if message["method"] in results
                    else {"error": {"code": -32601, "message": "SYN"}})
            self.reply(200, json.dumps({"jsonrpc": "2.0", "id": message["id"], **body}).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_port, seen
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.skipif(not os.environ.get("FUNDS_TRACE_REVIEW_FILES"), reason="needs the reviewed Harness installation")
def test_a_question_starts_on_the_product_tree_with_the_proxy_block(tmp_path):
    files, node = Path(os.environ["FUNDS_TRACE_REVIEW_FILES"]), os.environ["FUNDS_TRACE_REVIEW_NODE"]
    subset = tmp_path / "files"
    runtime.stage(files, subset, runtime.target())
    home = tmp_path / "work/dsh"
    profile = home / "profiles" / agent.PROFILE
    profile.mkdir(parents=True)
    shutil.copyfile(REVIEW_PROFILE.with_name("package.json"), profile / "package.json")
    (profile / "cordis.patch.yml").write_text(agent.profile_text(REVIEW_PROFILE.read_text("utf8"), "syn"), "utf8")
    with _gateway() as (port, seen):
        env = dict(agent.clean_env(tmp_path / "work"), DSH_HOME=str(home), DSH_TELEMETRY_DISABLED="1",
                   FUNDS_TRACE_REVIEW_GATE=str(port), FUNDS_TRACE_REVIEW_KEY="syn", FUNDS_TRACE_REVIEW_MS="60000",
                   KB_MCP_URL=f"http://127.0.0.1:{port}/mcp", KB_MCP_KEY="syn")
        result = subprocess.run([node, subset / runtime.CLI, "--profile", agent.PROFILE], input=b"SYN question",
                                capture_output=True, cwd=tmp_path / "work", env=env, timeout=60)
    assert result.returncode == 0, result.stderr.decode("utf8", "replace")[-2000:]
    assert result.stdout.decode().strip() == "SYN answer" and "tools/list" in seen
