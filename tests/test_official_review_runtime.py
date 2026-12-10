"""The background review runs the product's one reviewed Harness, from a subset of its files.

The contract tests drive the real Harness and the real gate with a scripted model
endpoint. They run where `FUNDS_TRACE_REVIEW_FILES` and `FUNDS_TRACE_REVIEW_NODE`
name a reviewed installation (or its review subset) and its Node; every prompt,
heading and cell is synthetic.
"""
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from threading import Event, Thread
import time
from types import SimpleNamespace

import pytest

from app.services import desktop_model_trial as models, official_review_host as host
from app.services import official_review_runtime as runtime, official_review_wire as wire
from app.services.official_review_gateway import OfficialReviewProvider
import test_official_review_mcp as gate


ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "desktop/review-runtime/profile"
FILES, NODE = os.environ.get("FUNDS_TRACE_REVIEW_FILES"), os.environ.get("FUNDS_TRACE_REVIEW_NODE")
installed = pytest.mark.skipif(not (FILES and NODE) or sys.platform != "darwin",
                               reason="needs the reviewed Harness installation on a supported host")
ONE_PAGE = gate.ONE_PAGE
ROWS = ["timer", "llm", "session-projection", "session", "session-data-persisted", "system-prompt", "tools",
        "tool-registry-native", "agent", "agent-loop", "agent-default-model", "llm-pi-ai", "mcp-fundstrace",
        "headless-startup", "headless-runner"]


def test_receipts_are_the_product_harness_receipts():
    reviewed = json.loads((ROOT / "desktop/harness/runtime/reviewed.json").read_text())
    for name, (inventory, node) in runtime.RECEIPTS.items():
        assert (reviewed[name]["manifestSha256"], reviewed[name]["nodeSha256"]) == (inventory, node)
    package = json.loads((ROOT / "desktop/harness/runtime/package.json").read_text())
    assert package["dependencies"]["@deepseek-ai/dsh"] == runtime.VERSION


def test_profile_in_the_repository_is_the_registered_profile():
    assert sorted(path.name for path in PROFILE.iterdir()) == sorted(runtime.PROFILE_FILES)
    for name, digest in runtime.PROFILE_FILES.items():
        assert sha256((PROFILE / name).read_bytes()).hexdigest() == digest
    assert json.loads((PROFILE / "package.json").read_text())["dsh"]["profile"]["bundles"] == []
    patch = (PROFILE / "cordis.patch.yml").read_text()
    assert [line.split("id:")[1].strip() for line in patch.splitlines() if line.startswith("    - id:")] == ROWS
    # The window and the answer allowance are the ones the gate and the direct path count with.
    assert re.findall(r"contextWindow: (\d+)", patch) == [str(host.ReviewHost.context_window)] == [str(models._CONTEXT)]
    assert re.findall(r"maxTokens: (\d+)", patch) == [str(models._PREDICT)]
    assert re.findall(r"\bid: (qwen[\w-]+)", patch) == [models._RECHECK]


def test_every_review_package_ships_on_each_supported_target():
    shipped = {name: set() for name in runtime.RECEIPTS}
    columns = {"darwin-arm64": 3, "win32-x64": 5}
    for line in (ROOT / "desktop/harness/runtime/reviewed-packages.tsv").read_text().splitlines():
        cells = line.split("\t")
        for name, column in columns.items():
            if len(cells) > column and cells[column].startswith("shipped"):
                shipped[name].add(cells[0].removeprefix("node_modules/"))
    for name in runtime.RECEIPTS:
        assert {*runtime.PACKAGES, *runtime.NATIVE_PACKAGES[name]} <= shipped[name]
    assert len(set(runtime.PACKAGES)) == len(runtime.PACKAGES)


@pytest.fixture(scope="session")
def subset(tmp_path_factory):
    """The review subset. Every contract test runs on it alone, as the product does."""
    try:
        runtime.verify(FILES, NODE, PROFILE)
        return Path(FILES)
    except models.ProviderError:
        folder = tmp_path_factory.mktemp("review") / "files"
        runtime.stage(FILES, folder, runtime.target())
        return folder


@contextmanager
def _silent_model():
    """A model endpoint that takes a request and says nothing until the test ends."""
    done, taken = Event(), []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/tokenize":
                body = b'{"tokens":[1]}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            taken.append(raw)
            done.wait()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.daemon_threads = True
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield server.server_port, taken
        finally:
            done.set()
            server.shutdown()
            thread.join()


def _review(files, replies, *, offers=ONE_PAGE, before=None, rows=gate.ROWS, rate=0.5, inspect=None, **options):
    source = gate.Source(rows)
    with (_silent_model() if replies is None else gate._model(replies, rate)) as (port, seen):
        review_host = host.ReviewHost(files, NODE, PROFILE)
        if inspect is not None:
            run = review_host.run
            review_host.run = lambda *args, **kwargs: run(*args, inspect_session=inspect, **kwargs)
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, review_host, wire.CHAT)
        if before is not None:
            before(provider, review_host)
        started = time.monotonic()
        try:
            answer = provider.review_counterparty(gate.PROMPT, offers, source.read if offers else None,
                                                  lambda: None, gate.BINDING, **options)
        except models.ProviderError:
            answer = None
        seconds = time.monotonic() - started
    return SimpleNamespace(answer=answer, receipt=provider.official_review_receipt, seconds=seconds,
                           stage=provider.last_review_stage, seen=seen, reads=source.reads, host=review_host)


@installed
def test_host_accepts_only_the_exact_review_subset(subset, tmp_path):
    assert host.ReviewHost(subset, NODE, PROFILE).available() is None

    changed = tmp_path / "profile"
    shutil.copytree(PROFILE, changed)
    (changed / "cordis.patch.yml").write_text((PROFILE / "cordis.patch.yml").read_text() + "\n# changed\n")
    assert host.ReviewHost(subset, NODE, changed).available() == host.UNAVAILABLE
    assert host.ReviewHost(tmp_path, NODE, PROFILE).available() == host.UNAVAILABLE

    copy = tmp_path / "files"
    shutil.copytree(subset, copy)
    assert host.ReviewHost(copy, NODE, PROFILE).available() is None
    (copy / "node_modules/added.js").write_text("synthetic")
    assert host.ReviewHost(copy, NODE, PROFILE).available() == host.UNAVAILABLE
    (copy / "node_modules/added.js").unlink()
    os.symlink(copy / runtime.INVENTORY, copy / "node_modules/link")
    assert host.ReviewHost(copy, NODE, PROFILE).available() == host.UNAVAILABLE
    (copy / "node_modules/link").unlink()
    package = copy / "node_modules/commander/package.json"
    package.write_bytes(package.read_bytes() + b" ")
    assert host.ReviewHost(copy, NODE, PROFILE).available() == host.UNAVAILABLE


@installed
def test_harness_composes_exactly_the_registered_rows(subset, tmp_path):
    home = tmp_path / "home"
    shutil.copytree(PROFILE, home / "profiles" / runtime.PROFILE)
    cli = runtime.verify(subset, NODE, PROFILE)
    sandbox = tmp_path / "review.sb"
    sandbox.write_text(host._SANDBOX)
    done = subprocess.run(
        ["/usr/bin/sandbox-exec", "-f", str(sandbox), "-D", f"FUNDS_TRACE_REVIEW_DIR={tmp_path}",
         "-D", "FUNDS_TRACE_REVIEW_GATE=localhost:9", NODE, str(cli), "--profile", runtime.PROFILE, "--dump-config"], cwd=tmp_path, capture_output=True, timeout=60,
        env={"HOME": str(tmp_path), "DSH_HOME": str(home), "TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin",
             "DSH_TELEMETRY_DISABLED": "1", "FUNDS_TRACE_REVIEW_GATE": "9", "FUNDS_TRACE_REVIEW_KEY": "k" * 48,
             "FUNDS_TRACE_REVIEW_MS": "1000"})

    assert done.returncode == 0
    assert [line[6:] for line in done.stdout.decode().splitlines() if line.startswith("- id: ")] == ROWS


@installed
def test_real_harness_decides_directly(subset):
    done = _review(subset, [gate.says(gate.ANSWER)])

    assert (done.answer, done.stage, done.reads) == (gate.ANSWER, "terminal_matched", [])
    assert done.receipt["runtime_revision"] == runtime.UPSTREAM
    assert done.receipt["isolation"] == {"isolation": "macos-sandbox", "profile": runtime.PROFILE,
                                         "harness": runtime.VERSION}
    assert done.receipt["mcp_versions"] == gate.LANDING
    assert done.receipt["mcp_methods"] == {"server/discover": 1, "initialize": 1, "notifications/initialized": 1,
                                           "tools/list": 1}
    # The model saw the gate's own bytes: one user turn and the one registered tool.
    assert len(done.seen) == 1 and done.seen[0]["messages"] == [{"role": "user", "content": gate.PROMPT}]
    assert [tool["function"]["name"] for tool in done.seen[0]["tools"]] == [gate.TOOL]


@installed
def test_real_harness_reads_one_page_then_decides(subset):
    done = _review(subset, [gate.asks("P1"), gate.says(gate.ANSWER)])

    assert (done.answer, done.stage, done.reads) == (gate.ANSWER, "terminal_matched", ["P1"])
    assert done.receipt["tool_count"] == 1 and done.receipt["witness"]["page"] == "P1"
    assert done.receipt["mcp_methods"]["tools/call"] == 1
    assert len(done.seen) == 2 and done.seen[1]["messages"][-1]["role"] == "tool"


@installed
def test_real_harness_review_without_a_registered_page_offers_no_tool(subset):
    done = _review(subset, [gate.says(gate.ANSWER)], offers={})

    assert (done.answer, done.stage) == (gate.ANSWER, "terminal_matched")
    assert "tools" not in done.seen[0]


@installed
def test_real_harness_read_beyond_the_budget_closes_the_review(subset):
    done = _review(subset, [gate.asks("P1"), gate.asks("P1", "call_2"), gate.says(gate.ANSWER)], tool_budget=1)

    assert (done.answer, done.receipt, done.stage) == (None, None, "tool_budget_exceeded")
    assert done.reads == ["P1"]


@installed
@pytest.mark.parametrize("over", [0, 1])
def test_real_model_client_keeps_its_answer_allowance_up_to_the_gates_limit(subset, over):
    limit = 8192 - 256 - 4096
    done = _review(subset, [gate.asks("P1"), gate.says(gate.ANSWER)], rows=gate._rows_for_estimate_of(limit + over),
                   rate=0.1)

    if over:
        assert (done.answer, done.receipt, done.stage) == (None, None, "witness_over_budget")
        assert len(done.seen) == 1
    else:
        assert (done.answer, done.stage) == (gate.ANSWER, "terminal_matched")
        assert [request["max_tokens"] for request in done.seen] == [256, 256]


@installed
def test_real_model_client_keeps_its_answer_allowance_over_two_reads_at_the_limit(subset):
    rows = gate._rows_for_estimate_of(2000)
    while gate._client_estimate(rows, reads=2) > 8192 - 256 - 4096:
        rows["R2"]["C17"][1] = rows["R2"]["C17"][1][:-16]
    assert gate._client_estimate(rows, reads=2) > 8192 - 256 - 4096 - 12
    done = _review(subset, [gate.asks("P1"), gate.asks("P1", "call_2"), gate.says(gate.ANSWER)], rows=rows, rate=0.1)

    assert (done.answer, done.stage, done.reads) == (gate.ANSWER, "terminal_matched", ["P1", "P1"])
    assert [request["max_tokens"] for request in done.seen] == [256, 256, 256]


@installed
def test_real_harness_is_ended_at_the_deadline(subset):
    def soon(provider, _host):
        provider.deadline = time.monotonic() + 10

    done = _review(subset, None, before=soon)

    assert (done.answer, done.receipt, done.stage) == (None, None, "review_interrupted")
    assert 9 < done.seconds < 20
    # The Harness was running and waiting for the model when its time ended.
    assert len(done.seen) == 1


@installed
def test_cancel_ends_a_running_review_and_refuses_the_next(subset):
    def later(_provider, review_host):
        Thread(target=lambda: (time.sleep(10), review_host.cancel()), daemon=True).start()

    done = _review(subset, None, before=later)

    assert (done.answer, done.receipt, done.stage) == (None, None, "review_interrupted")
    assert 9 < done.seconds < 20 and len(done.seen) == 1
    assert done.host.available() == host.UNAVAILABLE
    with pytest.raises(models.ProviderError):
        done.host.run(gate.PROMPT, protocol=wire.CHAT, gate_port=1, client_key="k" * 48, page_choices=(),
                      before_request=None)


@installed
def test_harness_leaves_neither_prompt_nor_page_on_disk(subset):
    seen = {}
    marker = "合成账号0017"

    def inspect(workspace, _result):
        files = [path for path in workspace.rglob("*") if path.is_file()]
        seen["names"] = sorted(str(path.relative_to(workspace)) for path in files)
        seen["text"] = [str(path.relative_to(workspace)) for path in files if path.stat().st_size < 1 << 20
                        and any(text.encode() in path.read_bytes() for text in (gate.PROMPT, marker))]

    done = _review(subset, [gate.asks("P1"), gate.says(gate.ANSWER)], inspect=inspect)

    assert (done.answer, done.reads) == (gate.ANSWER, ["P1"])
    assert marker in gate._witness_text("P1")
    assert seen["text"] == []
    assert not [name for name in seen["names"] if "/sessions/" in name or name.endswith(".jsonl")]
