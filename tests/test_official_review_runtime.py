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
installed = pytest.mark.skipif(not (FILES and NODE) or sys.platform != "darwin",
                               reason="needs the reviewed Harness installation on a supported host")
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


def _review(replies, *, offers=ONE_PAGE, files=None, before=None, **options):
    source = gate.Source()
    with (_silent_model() if replies is None else gate._model(replies)) as (port, seen):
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
