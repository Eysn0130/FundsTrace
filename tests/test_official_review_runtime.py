"""The background review runs the product's one reviewed Harness, from a subset of its files.

The contract tests drive the real Harness and the real gate with a scripted model
endpoint. They run where `FUNDS_TRACE_REVIEW_FILES` and `FUNDS_TRACE_REVIEW_NODE`
name a reviewed installation (or its review subset) and its Node; every prompt,
heading and cell is synthetic.
"""
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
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
installed = pytest.mark.skipif(not (FILES and NODE) or sys.platform not in ("darwin", "win32"),
                               reason="needs the reviewed Harness installation on a supported host")
windows = pytest.mark.skipif(not (FILES and NODE) or sys.platform != "win32",
                             reason="needs the reviewed Harness installation on Windows")


@pytest.fixture(autouse=True)
def windows_review_switched_on(monkeypatch):
    """The Windows container ships switched off. These checks are its evidence, so they switch it on."""
    monkeypatch.setattr(host, "WINDOWS_REVIEW", True)
ONE_PAGE = {"P1": [17, 18]}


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


def test_review_profile_mounts_only_registered_rows():
    rows = [line.split("id:")[1].strip() for line in (PROFILE / "cordis.patch.yml").read_text().splitlines()
            if line.strip().startswith("- id:") and line.startswith("    - id:")]
    assert rows == ["timer", "llm", "session-projection", "session", "session-data-persisted", "system-prompt",
                    "tools", "tool-registry-native", "agent", "agent-loop", "agent-default-model", "llm-pi-ai",
                    "mcp-fundstrace", "headless-startup", "headless-runner"]


@contextmanager
def _silent_model():
    """A model endpoint that accepts a request and says nothing until the test ends."""
    done = Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            done.wait()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.daemon_threads = True
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield server.server_port, []
        finally:
            done.set()
            server.shutdown()
            thread.join()


class _Tokenizing(BaseHTTPRequestHandler):
    """Answers /tokenize itself and relays every other request to the scripted endpoint."""

    scripted = rate = None
    counted = []

    def log_message(self, *_args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/tokenize":
            content = json.loads(raw)["content"]
            type(self).counted.append(len(content))
            body, mime = json.dumps({"tokens": [1] * int(len(content) * self.rate)}).encode(), "application/json"
        else:
            relay = HTTPConnection("127.0.0.1", self.scripted, timeout=10)
            relay.request("POST", self.path, raw, {"Content-Type": "application/json"})
            body, mime = relay.getresponse().read(), "text/event-stream"
            relay.close()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def _scripted_model(replies, rate=0.5):
    with gate._model(replies) as (scripted, seen):
        handler = type("Handler", (_Tokenizing,), {"scripted": scripted, "rate": rate, "counted": []})
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
            thread.start()
            try:
                yield server.server_port, seen
            finally:
                server.shutdown()
                thread.join()


def _review(replies, *, offers=ONE_PAGE, files=None, before=None, rows=gate.ROWS, rate=0.5, **options):
    source = gate.Source(rows)
    with (_silent_model() if replies is None else _scripted_model(replies, rate)) as (port, seen):
        review_host = host.ReviewHost(files or FILES, NODE, PROFILE)
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, review_host, wire.CHAT)
        if before is not None:
            before(provider, review_host)
        started = time.monotonic()
        try:
            answer = provider.review_counterparty(gate.PROMPT, offers, source.read if offers else None, None,
                                                  gate.BINDING, **options)
        except models.ProviderError:
            answer = None
        seconds = time.monotonic() - started
    return SimpleNamespace(answer=answer, receipt=provider.official_review_receipt, seconds=seconds,
                                stage=provider.last_review_stage, seen=seen, reads=source.reads, host=review_host)


@installed
def test_host_is_available_only_with_the_reviewed_files(tmp_path):
    assert host.ReviewHost(FILES, NODE, PROFILE).available() is None
    changed = tmp_path / "profile"
    shutil.copytree(PROFILE, changed)
    (changed / "cordis.patch.yml").write_text((PROFILE / "cordis.patch.yml").read_text() + "\n# changed\n")
    assert host.ReviewHost(FILES, NODE, changed).available() == host.UNAVAILABLE
    assert host.ReviewHost(tmp_path, NODE, PROFILE).available() == host.UNAVAILABLE


@installed
def test_real_harness_decides_directly():
    done = _review([gate.says(gate.ANSWER)])

    assert (done.answer, done.stage, done.reads) == (gate.ANSWER, "terminal_matched", [])
    assert done.receipt["runtime_revision"] == runtime.UPSTREAM
    assert done.receipt["mcp_versions"] == gate.LANDING
    assert done.receipt["mcp_methods"] == {"server/discover": 1, "initialize": 1, "notifications/initialized": 1,
                                           "tools/list": 1}
    # The model saw the gate's own bytes: one user turn and the one registered tool.
    assert len(done.seen) == 1 and done.seen[0]["messages"] == [{"role": "user", "content": gate.PROMPT}]
    assert [tool["function"]["name"] for tool in done.seen[0]["tools"]] == [gate.TOOL]


@installed
def test_real_harness_reads_one_page_then_decides():
    done = _review([gate.asks("P1"), gate.says(gate.ANSWER)])

    assert (done.answer, done.stage, done.reads) == (gate.ANSWER, "terminal_matched", ["P1"])
    assert done.receipt["tool_count"] == 1 and done.receipt["witness"]["page"] == "P1"
    assert done.receipt["mcp_methods"]["tools/call"] == 1
    assert len(done.seen) == 2 and done.seen[1]["messages"][-1]["role"] == "tool"


@installed
def test_real_harness_review_without_a_registered_page_offers_no_tool():
    done = _review([gate.says(gate.ANSWER)], offers={})

    assert (done.answer, done.stage) == (gate.ANSWER, "terminal_matched")
    assert "tools" not in done.seen[0]


@installed
def test_real_harness_read_beyond_the_budget_closes_the_review():
    done = _review([gate.asks("P1"), gate.asks("P1", "call_2"), gate.says(gate.ANSWER)], tool_budget=1)

    assert (done.answer, done.receipt, done.stage) == (None, None, "tool_budget_exceeded")
    assert done.reads == ["P1"]


def _witness_estimate(rows):
    """The client-side estimate of a one-page review: prompt, call and page at 3.5 characters a token."""
    call = gate.TOOL + json.dumps({"page": "P1"}, separators=(",", ":"))
    page = gate._witness_text("P1", rows)
    return sum(-(-len(text) * 2 // 7) for text in (gate.PROMPT, call, page))


@installed
@pytest.mark.parametrize("size, fits", [(12600, True), (13600, False)])
def test_page_is_sized_against_the_window_the_host_declares(size, fits):
    rows = gate._rows_for_witness_of(size)
    assert (_witness_estimate(rows) <= 8192 - 256 - 4096) is fits

    done = _review([gate.asks("P1"), gate.says(gate.ANSWER)], rows=rows, rate=0.1)

    if fits:
        # The real client kept the registered answer allowance for a page this close to its limit.
        assert (done.answer, done.stage) == (gate.ANSWER, "terminal_matched")
        assert [request["max_tokens"] for request in done.seen] == [256, 256]
    else:
        assert (done.answer, done.receipt, done.stage) == (None, None, "witness_over_budget")
        assert len(done.seen) == 1


@installed
def test_page_beyond_the_model_context_is_refused_before_the_model_reads_it():
    done = _review([gate.asks("P1"), gate.says(gate.ANSWER)], rows=gate._rows_for_witness_of(9000), rate=1.0)

    assert (done.answer, done.receipt, done.stage) == (None, None, "witness_over_budget")
    assert len(done.seen) == 1


@installed
def test_real_harness_is_ended_at_the_deadline():
    def soon(provider, _host):
        provider.deadline = time.monotonic() + 4

    done = _review(None, before=soon)

    assert (done.answer, done.receipt) == (None, None)
    assert 3 < done.seconds < 15


@installed
def test_cancel_ends_a_running_review_and_refuses_the_next():
    def later(_provider, review_host):
        Thread(target=lambda: (time.sleep(3), review_host.cancel()), daemon=True).start()

    done = _review(None, before=later)

    assert (done.answer, done.receipt) == (None, None)
    assert 2 < done.seconds < 15
    with pytest.raises(models.ProviderError):
        done.host.run(gate.PROMPT, protocol=wire.CHAT, gate_port=1, client_key="k" * 48, page_choices=(),
                      before_request=None)


@installed
def test_review_subset_alone_runs_the_review(tmp_path):
    subset = tmp_path / "review-runtime"
    count = runtime.stage(FILES, subset, runtime.target())

    assert count == sum(1 for path in subset.rglob("*") if path.is_file()) - 1
    done = _review([gate.asks("P1"), gate.says(gate.ANSWER)], files=subset)
    assert (done.answer, done.stage, done.reads) == (gate.ANSWER, "terminal_matched", ["P1"])


@installed
def test_harness_leaves_nothing_of_the_review_on_disk():
    seen = {}

    def inspect(workspace, _result):
        seen["files"] = sorted(str(path.relative_to(workspace)) for path in workspace.rglob("*") if path.is_file())
        seen["text"] = [path for path in workspace.rglob("*") if path.is_file() and path.stat().st_size < 1 << 20
                        and gate.PROMPT.encode() in path.read_bytes()]

    review_host = host.ReviewHost(FILES, NODE, PROFILE)
    with gate._model([gate.says(gate.ANSWER)]) as (port, _seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, review_host, wire.CHAT)
        run = review_host.run
        review_host.run = lambda *args, **kwargs: run(*args, inspect_session=inspect, **kwargs)
        assert provider.review_counterparty(gate.PROMPT, {}, None, None, gate.BINDING) == gate.ANSWER

    assert seen["text"] == []
    assert not [name for name in seen["files"] if "/sessions/" in name or name.endswith(".jsonl")]


def test_windows_layouts_match_the_sdk_sizes():
    import ctypes

    from app.services import review_isolation_win as isolation

    assert {kind.__name__: ctypes.sizeof(kind) for kind in isolation.WIN64_SIZES} == {
        kind.__name__: size for kind, size in isolation.WIN64_SIZES.items()}


def test_support_files_in_the_repository_are_the_registered_ones():
    for name, digest in runtime.SUPPORT_FILES.items():
        assert sha256((PROFILE.parent / name).read_bytes()).hexdigest() == digest


@windows
def test_windows_review_is_refused_while_switched_off(monkeypatch):
    monkeypatch.setattr(host, "WINDOWS_REVIEW", False)
    review_host = host.ReviewHost(FILES, NODE, PROFILE)

    assert review_host.available() == host.UNAVAILABLE
    with pytest.raises(models.ProviderError):
        review_host.run(gate.PROMPT, protocol=wire.CHAT, gate_port=1, client_key="k" * 48, page_choices=(),
                        before_request=None)


@windows
def test_windows_review_runs_in_a_container_that_reaches_only_its_pipe():
    done = _review([gate.asks("P1"), gate.says(gate.ANSWER)])

    assert (done.answer, done.stage, done.reads) == (gate.ANSWER, "terminal_matched", ["P1"])
    facts = done.host.facts
    assert facts["isolation"] == "windows-appcontainer" and facts["capabilities"] == 0
    assert facts["container_sid"].startswith("S-1-15-2-")
    # No listener of this process was reached from inside, and each address was tried.
    assert facts["canary_hits"] == 0 and len(facts["probes"]) >= 2 and "connected" not in facts["probes"]
    assert facts["pipe_check"].startswith("HTTP/1.") and facts["pipe_clients"] >= 2 and facts["pipe_dropped"] == 0
    assert facts["links"] == 0 and facts["timed_out"] is False
    # Inside the container the native path answer is refused; the support module answered instead.
    assert facts["realpath"]["calls"] > 0 and facts["realpath"]["passed_on"] == {}


@windows
def test_pipe_drops_a_client_outside_the_container():
    from app.services import review_isolation_win as isolation

    _sid, expected = isolation.container_sid()
    relay = isolation._PipeRelay(1, expected)
    try:
        with open(relay.name, "r+b", buffering=0) as client:
            client.write(b"GET /mcp HTTP/1.0\r\n\r\n")
            try:
                answer = client.read(1)
            except OSError:
                answer = b""
        assert answer == b""
        assert (relay.relayed, relay.dropped) == (0, 1)
    finally:
        relay.close()
