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
from app.services import review_isolation_win as isolation
from app.services.official_review_gateway import OfficialReviewProvider
from app.services.decisions import review
from test_decisions_import_queue import models as import_models  # noqa: F401
import test_official_review_mcp as gate
from test_trace_counterparty import role_question  # noqa: F401


ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "desktop/review-runtime/profile"
FILES, NODE = os.environ.get("FUNDS_TRACE_REVIEW_FILES"), os.environ.get("FUNDS_TRACE_REVIEW_NODE")
installed = pytest.mark.skipif(not (FILES and NODE) or sys.platform not in ("darwin", "win32"),
                               reason="needs the reviewed Harness installation on a supported host")
windows = pytest.mark.skipif(not (FILES and NODE) or sys.platform != "win32",
                             reason="needs the reviewed Harness installation on Windows")
# Time for a review to reach the model before it is ended. Starting the container takes longer.
WAIT = 10 if sys.platform == "darwin" else 20


@pytest.fixture(autouse=True)
def windows_review_switched_on(monkeypatch, request):
    """The Windows container ships switched off. These checks are its evidence, so they switch it on."""
    monkeypatch.setattr(host, "WINDOWS_REVIEW", True)
    if "subset" in request.fixturenames:
        # Report only the error symbol of an unclassified synthetic control.
        # Leave real isolation verdicts and production receipts untouched.
        classify = isolation._probe_outcome

        def observe(probe, *, dns=False, resolver=None):
            result = classify(probe, dns=dns, resolver=resolver)
            if result == "error":
                code = probe.get("code") if isinstance(probe, dict) else None
                symbol = code if isinstance(code, str) and re.fullmatch(r"E[A-Z0-9_]{1,23}", code) else "unknown"
                print("Unclassified isolation probe", "DNS" if dns else "TCP", symbol)
            return result

        monkeypatch.setattr(isolation, "_probe_outcome", observe)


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
    assert re.findall(r"contextWindow: (\d+)", patch) == [str(host.ReviewHost.context_window)] == ["16384"]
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
        reason = None
        try:
            answer = provider.review_counterparty(gate.PROMPT, offers, source.read if offers else None,
                                                  lambda: None, gate.BINDING, **options)
        except models.ProviderError as error:
            answer = None
            reason = review.failure_reason(provider, error)
        seconds = time.monotonic() - started
    return SimpleNamespace(answer=answer, receipt=provider.official_review_receipt, seconds=seconds,
                           reason=reason, deadline_reached=provider.last_review_deadline_reached,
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
    try:
        os.symlink(copy / runtime.INVENTORY, copy / "node_modules/link")
    except OSError:
        # A standard Windows account may not create links; then none can be planted either.
        pass
    else:
        assert host.ReviewHost(copy, NODE, PROFILE).available() == host.UNAVAILABLE
        (copy / "node_modules/link").unlink()
    package = copy / "node_modules/commander/package.json"
    package.write_bytes(package.read_bytes() + b" ")
    assert host.ReviewHost(copy, NODE, PROFILE).available() == host.UNAVAILABLE


@contextmanager
def _closed_gate():
    """A gate that answers every request 405, as the review gate answers a GET."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _refuse(self):
            self.send_response(405)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_POST = _refuse

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def _composition(subset, tmp_path):
    """The rows the Harness composes from the review profile, run as a review runs it."""
    if sys.platform == "win32":
        # The product creates its own child before staging the profile.
        # A standard user's inherited temp ACL need not allow labeling
        # the parent. Keep the parent's rights and all isolation checks.
        tmp_path = isolation.private_workspace(tmp_path)
    home = tmp_path / "home"
    shutil.copytree(PROFILE, home / "profiles" / runtime.PROFILE)
    cli = runtime.verify(subset, NODE, PROFILE)
    arguments = [str(cli), "--profile", runtime.PROFILE, "--dump-config"]
    env = {"DSH_HOME": str(home), "DSH_TELEMETRY_DISABLED": "1", "FUNDS_TRACE_REVIEW_KEY": "k" * 48,
           "FUNDS_TRACE_REVIEW_MS": "1000"}
    if sys.platform == "win32":
        support = tmp_path / "support"
        support.mkdir()
        for name in runtime.SUPPORT_FILES:
            shutil.copyfile(PROFILE.parent / name, support / name)
        start = [NODE, *host._NODE_FLAGS, (support / "realpath.mjs").as_uri()]
        with _closed_gate() as port:
            readable = [str(Path(subset).absolute()), str(Path(NODE).absolute())]
            container = isolation.Container()
            container.prepare(readable, NODE)
            try:
                done = container.run(
                    relay=[*start, str(support / "relay.mjs")], harness=[*start, *arguments], payload=b"",
                    folder=str(tmp_path), readable=[str(Path(subset).absolute()), str(Path(NODE).absolute())],
                    extra={**env, "HOME": str(tmp_path)}, gate_port=port, deadline=time.monotonic() + 60)
            except isolation.Unavailable as stopped:
                pytest.fail(f"{stopped.reason} {stopped.facts}")
        return done.returncode, done.stdout
    sandbox = tmp_path / "review.sb"
    sandbox.write_text(host._SANDBOX)
    done = subprocess.run(
        ["/usr/bin/sandbox-exec", "-f", str(sandbox), "-D", f"FUNDS_TRACE_REVIEW_DIR={tmp_path}",
         "-D", "FUNDS_TRACE_REVIEW_GATE=localhost:9", NODE, *arguments], cwd=tmp_path, capture_output=True,
        timeout=60, env={**env, "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "PATH": "/usr/bin:/bin",
                         "FUNDS_TRACE_REVIEW_GATE": "9"})
    return done.returncode, done.stdout


@installed
def test_harness_composes_exactly_the_registered_rows(subset, tmp_path):
    code, output = _composition(subset, tmp_path)

    assert code == 0
    assert [line[6:] for line in output.decode().splitlines() if line.startswith("- id: ")] == ROWS


@installed
def test_the_knowledge_question_starts_from_the_subset_behind_its_closed_proxy(subset, tmp_path):
    """The question's Harness runs with every outside address sent to a closed port, which loads the proxy client.
    Without a gate to talk to it ends as a failed connection, never as a missing package."""
    from app.services.knowledge import agent, engine

    env = engine.clean_env(tmp_path)
    home = tmp_path / "dsh-home"
    profile = home / "profiles" / agent.PROFILE
    profile.mkdir(parents=True)
    (profile / "package.json").write_text((PROFILE / "package.json").read_text("utf8").replace(
        runtime.PROFILE, agent.PROFILE), "utf8")
    (profile / "cordis.patch.yml").write_text(agent.profile_text(
        (PROFILE / "cordis.patch.yml").read_text("utf8"), "qwen35-9b"), "utf8")
    env.update(DSH_HOME=str(home), DSH_TELEMETRY_DISABLED="1", FUNDS_TRACE_REVIEW_GATE="9", FUNDS_TRACE_REVIEW_KEY="k",
               FUNDS_TRACE_REVIEW_MS="20000", KB_MCP_URL="http://127.0.0.1:9/mcp", KB_MCP_KEY="k")
    done = subprocess.run([NODE, str(subset.joinpath(*runtime.CLI.split("/"))), "--profile", agent.PROFILE],
                          input=b"synthetic", cwd=tmp_path, env=env, capture_output=True, timeout=90)
    assert b"ERR_MODULE_NOT_FOUND" not in done.stderr and b"Cannot find" not in done.stderr, done.stderr[-2000:]
    assert done.returncode and agent.harness_reason(done.stderr) != "unknown", done.stderr[-2000:]


@installed
def test_real_harness_decides_directly(subset):
    done = _review(subset, [gate.says(gate.ANSWER)])

    assert (done.answer, done.stage, done.reads) == (gate.ANSWER, "terminal_matched", [])
    assert done.receipt["runtime_revision"] == runtime.UPSTREAM
    if sys.platform == "darwin":
        assert done.receipt["isolation"] == {"isolation": "macos-sandbox", "profile": runtime.PROFILE,
                                             "harness": runtime.VERSION}
    else:
        assert done.receipt["isolation"]["isolation"] == "windows-appcontainer"
    assert done.receipt["mcp_versions"] == gate.LANDING
    assert done.receipt["mcp_methods"] == {"server/discover": 1, "initialize": 1, "notifications/initialized": 1,
                                           "tools/list": 1}
    # The model saw the gate's own bytes: one user turn and the one registered tool.
    assert len(done.seen) == 1 and done.seen[0]["messages"] == [{"role": "user", "content": gate.PROMPT}]
    assert [tool["function"]["name"] for tool in done.seen[0]["tools"]] == [gate.TOOL]


@installed
def test_real_host_checks_one_original_role_without_changing_the_closed_shares(
        subset, client, make_case, import_models, role_question):  # noqa: F811
    """Ordinary bulk trace, real MCP and DuckDB, scripted local endpoints, synthetic source only."""
    from app.services.decisions import procedures, queue
    from test_official_review_tools import calls
    from test_proven_destinations import C, graph, trace
    from test_trace_counterparty import _book
    from test_trace_role_entry import _attempt

    case, anchor, _ = _book(client, make_case)
    first, rule = import_models
    assert not first
    rule["answer"] = lambda role, _: [("NO", .91), ("DEFER", .82)][role]
    stub = client.app.state.model_runtime
    stub._host = host.ReviewHost(subset, NODE, PROFILE)
    answer = {"answer": "YES", "basis": ["C10"], "confidence": .96,
              "excluded": [{"rival": "own:self", "why": "account_differs", "refs": ["C2", "C10"]}]}
    replies = [gate.says({"choice": "DEFER"}), calls("case_db_schema", {}, "one"),
               calls("case_db_query", {"sql": "select count(*) from ledger_rows"}, "two"),
               calls("original_role_cells", {}, "three"), calls("same_amount_rivals", {"window": "10days"}, "four"),
               calls(wire.SUBMIT, answer, "five")]
    with gate._model(replies) as (port, seen):
        stub._endpoints[gate.MODEL] = ("127.0.0.1", port)
        assert not trace(client, case, anchor, x=1)["picked_ids"]
        assert queue.for_app(client.app).wait_idle(120)
    assert len(first) == 2 and first[0][1] == first[1][1]
    material = json.loads(first[0][1])["state"]
    assert json.loads(material)["标出的号码"] == C and len(seen) == len(replies)
    blind, investigate = (entry["messages"][0]["content"] for entry in seen[:2])
    procedure = procedures.block("trace-counterparty")
    assert material in blind and material in investigate and "首判候选" not in blind and "tools" not in seen[0]
    assert procedure not in blind and procedure in investigate and "first_disagree" in investigate
    assert "转账给 " + C in seen[4]["messages"][-1]["content"]
    assert [x["messages"][-1]["tool_call_id"] for x in seen[2:]] == ["one", "two", "three", "four"]
    record, counts = _attempt(client, case, anchor)
    assert (record["outcome"], record["reason"]) == ("undecided", "review_vote_unmeasured")
    assert counts["review_sql_queries"] == counts["review_schema_reads"] == 1
    assert counts["review_tools_executed"] == counts["review_tools_forwarded"] == 4
    assert counts["review_tool_calls"] == 5 and counts["review_terminal_matched"] == 1
    assert counts["review_cited"] == counts["verdict_rivals_matched"] == counts["claim_excluded"] == 1
    assert C not in str(record) and graph(client, case)["tracked_ids"] == [int(anchor)]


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
@pytest.mark.parametrize("split", [False, True], ids=["weak", "split"])
def test_native_pair_reaches_only_post_blind_investigation(subset, client, make_case, import_models, split):
    """Two independent HTTP recordings and the actual messages delivered through the locked host."""
    from app import db
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_decisions_import_queue import NO_DIRECTION, staged
    from test_official_review_tools import calls, hands_in
    from test_official_review_transport import _reply

    # Extra precision, whitespace and the alternative scores cannot be recovered from a Choice.
    one = ('{"usage":{"input_tokens":79,"output_tokens":0}, "answers":{"choice":'
           '{"choice":"direction","confidence":0.61000,"probabilities":{"direction":0.61,"NONE":0.39}}}}')
    two = ('{"answers":{"choice":{"choice":"' + ("NONE" if split else "direction") +
           '","confidence":8.2e-1}}, "usage":{"input_tokens":64,"output_tokens":0}}')
    replies = [gate.says({"choice": "NONE"}), calls("column_cell", {"column": 3, "row": 6}),
               hands_in("NONE")]
    with (gate._model([_reply(one.encode(), mime="application/json")]) as (p, a),
          gate._model([_reply(two.encode(), mime="application/json")]) as (q, b),
          gate._model(replies) as (r, seen)):
        stub = client.app.state.model_runtime
        stub._host = host.ReviewHost(subset, NODE, PROFILE)
        stub._endpoints.update(zip((*models._FIRST, gate.MODEL), (("127.0.0.1", port) for port in (p, q, r))))
        case = make_case()
        view = preview(client, case, NO_DIRECTION)
        assert import_queue.settle(client.app, 120)
    assert len(a) == len(b) == 1 and a.raw == b.raw
    assert len(seen) == 3 and "tools" not in seen[0]
    blind, investigation = (request["messages"][0]["content"] for request in seen[:2])
    assert all(word not in blind for word in (*models._FIRST, "probabilities", "0.61000", "8.2e-1"))
    state, tail = investigation.removeprefix("首判请求 state 原文\n").split("\n首判请求 questions JSON\n", 1)
    schema = json.loads(tail.splitlines()[0])
    assert models._json({"state": state, "questions": schema}).encode() == a.raw[0]
    assert state in blind and schema["choice"]["instructions"] in blind and "SYN-A" not in investigation
    assert ("first_disagree" if split else "confidence_below_gate") in investigation
    assert 'R6C3="D"' in seen[2]["messages"][-1]["content"]
    [row] = db.q_raw("select * from model_attempts where case_id=? and position like '%:c3'", [case])
    counts = json.loads(row["counts_json"])
    assert counts["review_terminal_matched"] == counts["review_tools_forwarded"] == 1
    assert row["outcome"] == "undecided" and not row["gate_passed"]
    assert not staged(client, case, view).raise_for_status().json()["decisions"]
    assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0
    assert all(word not in str(row) for word in ("probabilities", "0.61000", "8.2e-1", state))
    received = [f"{tag} 原生响应 JSON\n{raw}\n" in investigation
                for tag, raw in zip(models._FIRST, (one, two))]
    assert received == [True, True]


@installed
def test_weak_direction_agreement_reaches_the_real_blind_review_and_tools(subset, client, make_case, import_models):
    """Ordinary preview and real Harness, scripted first answers and local Qwen endpoint."""
    from app import db
    from app.services.decisions import import_queue
    from test_automatic_table_import import preview
    from test_decisions_import_queue import DIRECTION, NO_DIRECTION, by_field, staged
    from test_official_review_tools import calls, hands_in

    first, rule = import_models
    rule["answer"] = by_field({DIRECTION: [("C3", 0.49), ("C3", 0.68)]})
    stub = client.app.state.model_runtime
    stub._host = host.ReviewHost(subset, NODE, PROFILE)
    replies = [gate.says({"choice": "direction"}), calls("column_profile", {"column": 3}),
               calls("direction_balance", {"column": 3}, "call_2"), hands_in("direction")]
    with gate._model(replies) as (port, seen):
        stub._endpoints[gate.MODEL] = ("127.0.0.1", port)
        case = make_case()
        view = preview(client, case, NO_DIRECTION)
        assert import_queue.settle(client.app, 120)
    assert len(first) == len({port for port, _ in first}) == 2
    assert first[0][1] == first[1][1]
    blind, lookup, profile, balance = seen
    prompt = blind["messages"][0]["content"]
    assert prompt.startswith(json.loads(first[0][1])["state"]) and '待判 R1C3表头="标记"' in prompt
    assert "首判候选" not in prompt and "tools" not in blind
    assert "首判候选" in lookup["messages"][0]["content"]
    assert all(turn["chat_template_kwargs"] == {"enable_thinking": False} for turn in seen)
    assert [turn["messages"][-1]["tool_call_id"] for turn in (profile, balance)] == ["call_1", "call_2"]
    [attempt] = db.q_raw("select outcome, gate_passed, counts_json from model_attempts "
                         "where case_id=? and position like '%:c3'", [case])
    counts = json.loads(attempt["counts_json"])
    assert counts["review_asked"] == 1 and (counts["review_tool_calls"], counts["review_tools_executed"]) == (3, 2)
    assert attempt["outcome"] == "undecided" and not attempt["gate_passed"]
    assert staged(client, case, view).raise_for_status().json()["decisions"] == []
    assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0


@installed
@pytest.mark.parametrize("final", ["ALL", "R1"])
def test_real_harness_investigation_can_correct_both_first_answers_only_with_proof(
        subset, client, make_case, import_models, monkeypatch, final):
    """The complete synthetic window has two proven outflows. Neither alone is the answer."""
    from app.services.decisions import queue, trace_route
    from test_official_review_tools import calls
    from test_trace_route import _case, _ended, _measured, graph, trace

    case, anchor, out, _ = _case(client, make_case)
    first, rule = import_models
    assert not first
    rule["answer"] = lambda role, _: [("R1", .99), ("R2", .97)][role]
    monkeypatch.setattr(trace_route, "MODEL_PATH", True)
    monkeypatch.setattr(trace_route, "rule_result", lambda *_: None)
    stub = _measured(monkeypatch, lambda: client.app.state.model_runtime)
    stub._host = host.ReviewHost(subset, NODE, PROFILE)
    replies = [gate.says({"choice": "R1"}), calls("route_bounds", {}),
               gate.says({"answer": final, "confidence": .94})]
    with gate._model(replies) as (port, seen):
        stub._endpoints[gate.MODEL] = ("127.0.0.1", port)
        assert trace(client, case, anchor)["picked_ids"] == []
        assert queue.for_app(client.app).wait_idle(120)
    assert len(first) == len({port for port, _ in first}) == 2 and first[0][1] == first[1][1]
    blind, lookup, verdict = seen
    prompt = blind["messages"][0]["content"]
    assert prompt.startswith(json.loads(first[0][1])["state"]) and "tools" not in blind
    assert "首判候选" not in prompt and "d1-2b" not in prompt and "d3-nano" not in prompt
    handoff = lookup["messages"][0]["content"]
    assert all(word in handoff for word in ("d1-2b", "d3-nano", "0.99", "0.97", "first_disagree"))
    reading = verdict["messages"][-1]
    assert reading["role"] == "tool" and "原第5行 30.02至30.02" in reading["content"]
    row = _ended(client, case, anchor)
    counts = json.loads(row["counts_json"])
    assert counts["review_asked"] == counts["review_tools_forwarded"] == counts["review_cited"] == 1
    assert (row["outcome"], row["reason"]) == (("adopted", None) if final == "ALL" else ("undecided", "proof_failed"))
    live = graph(client, case)
    assert set(live["tracked_ids"]) == set(map(int, [anchor, *out] if final == "ALL" else [anchor]))
    assert bool(live["trace_pending"]) is (final != "ALL")


@installed
def test_real_harness_read_beyond_the_budget_closes_the_review(subset):
    done = _review(subset, [gate.asks("P1"), gate.asks("P1", "call_2"), gate.says(gate.ANSWER)], tool_budget=1)

    assert (done.answer, done.receipt, done.stage) == (None, None, "tool_budget_exceeded")
    assert done.reads == ["P1"]


@installed
@pytest.mark.parametrize("over", [0, 1])
def test_real_model_client_keeps_its_answer_allowance_up_to_the_gates_limit(subset, over):
    limit = 16384 - 256 - 4096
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
    rows = gate._rows_for_estimate_of(6100)
    while gate._client_estimate(rows, reads=2) > 16384 - 256 - 4096:
        rows["R2"]["C17"][1] = rows["R2"]["C17"][1][:-16]
    assert gate._client_estimate(rows, reads=2) > 16384 - 256 - 4096 - 12
    done = _review(subset, [gate.asks("P1"), gate.asks("P1", "call_2"), gate.says(gate.ANSWER)], rows=rows, rate=0.1)

    assert (done.answer, done.stage, done.reads) == (gate.ANSWER, "terminal_matched", ["P1", "P1"])
    assert [request["max_tokens"] for request in done.seen] == [256, 256, 256]


@installed
def test_real_harness_is_ended_at_the_deadline(subset):
    def soon(provider, _host):
        provider.deadline = time.monotonic() + WAIT

    done = _review(subset, None, before=soon)

    # The host watchdog and the in-flight HTTP request share a deadline.
    # Which stops first is scheduler-dependent. The queue must see a timeout
    # and the host must already have released its process in either order.
    assert (done.answer, done.receipt, done.reason) == (None, None, "review_timeout")
    assert done.deadline_reached is True and done.host._running is None
    assert (done.host.facts or {}).get("stopped") != "workspace_cleanup"
    assert WAIT - 1 < done.seconds < WAIT + 10
    # The Harness was running and waiting for the model when its time ended.
    assert len(done.seen) == 1


@installed
def test_cancel_ends_a_running_review_and_refuses_the_next(subset):
    def later(_provider, review_host):
        Thread(target=lambda: (time.sleep(WAIT), review_host.cancel()), daemon=True).start()

    done = _review(subset, None, before=later)

    assert (done.answer, done.receipt, done.stage) == (None, None, "review_interrupted")
    assert done.reason == "review_interrupted" and not done.deadline_reached
    if not (WAIT - 1 < done.seconds < WAIT + 10 and len(done.seen) == 1):
        pytest.fail(f"cancel took {done.seconds:.1f}s; host facts " + json.dumps(done.host.facts))
    assert done.host.available() == host.UNAVAILABLE
    with pytest.raises(models.ProviderError):
        done.host.run(gate.PROMPT, protocol=wire.CHAT, gate_port=1, client_key="k" * 48, page_choices=(),
                      before_request=None)


@installed
def test_harness_leaves_neither_prompt_nor_page_on_disk(subset):
    seen = {}
    marker = "合成账号0017"

    def inspect(workspace, _result):
        # The Host may create a session below MAX_PATH. Use the same
        # Python path form as the Host cleanup and check both path separators.
        workspace = Path(host._long(workspace))
        files = [path for path in workspace.rglob("*") if path.is_file()]
        seen["names"] = sorted(path.relative_to(workspace).as_posix() for path in files)
        seen["text"] = [str(path.relative_to(workspace)) for path in files if path.stat().st_size < 1 << 20
                        and any(text.encode() in path.read_bytes() for text in (gate.PROMPT, marker))]

    done = _review(subset, [gate.asks("P1"), gate.says(gate.ANSWER)], inspect=inspect)

    assert (done.answer, done.reads) == (gate.ANSWER, ["P1"])
    assert marker in gate._witness_text("P1")
    assert seen["text"] == []
    assert not [name for name in seen["names"] if "sessions" in Path(name).parts or name.endswith(".jsonl")]


def test_windows_layouts_match_the_sdk_sizes():
    import ctypes

    from app.services import review_isolation_win as isolation

    assert {kind.__name__: ctypes.sizeof(kind) for kind in isolation.WIN64_SIZES} == {
        kind.__name__: size for kind, size in isolation.WIN64_SIZES.items()}


def test_support_files_in_the_repository_are_the_registered_ones():
    assert sorted(path.name for path in PROFILE.parent.iterdir() if path.is_file()) == sorted(runtime.SUPPORT_FILES)
    for name, digest in runtime.SUPPORT_FILES.items():
        assert sha256((PROFILE.parent / name).read_bytes()).hexdigest() == digest


def test_relay_reports_probe_errors_and_rejects_an_unterminated_status_line():
    """Run the actual relay with synthetic Node sockets. No listening, network or DNS access."""
    stub = r"""
        import { EventEmitter } from 'node:events';
        import dns from 'node:dns';
        import net from 'node:net';
        process.env.FUNDS_TRACE_REVIEW_PIPE = '\\\\.\\pipe\\synthetic';
        process.env.FUNDS_TRACE_REVIEW_PROBES = '[{"host":"127.0.0.1","port":1}]';
        net.createServer = () => Object.assign(new EventEmitter(), {
          listen(_options, ready) { ready(); },
          address() { return {port: 2}; }
        });
        net.connect = ({path}) => {
          const socket = Object.assign(new EventEmitter(), {destroy() {}, setTimeout() {}});
          queueMicrotask(() => {
            if (path) {
              socket.emit('data', Buffer.from('HTTP/1.0 405'));
              socket.emit('end');
            } else {
              socket.emit('error', {code: 'EMFILE'});
            }
          });
          return socket;
        };
        dns.lookup = (_host, cb) => cb({code: 'EAI_SYSTEM'});
        await import('./desktop/review-runtime/relay.mjs');
    """
    if shutil.which("node") is None:
        pytest.skip("needs a developer Node on PATH to run the relay with synthetic sockets")
    result = subprocess.run(["node", "--input-type=module", "-e", stub], cwd=ROOT, capture_output=True,
                            text=True, timeout=10, check=True)
    check = json.loads(next(line[6:] for line in result.stdout.splitlines() if line.startswith("CHECK ")))
    assert check["probes"] == [{"host": "127.0.0.1", "port": 1, "outcome": "error", "code": "EMFILE"}]
    assert check["dns"] == {"outcome": "error", "code": "EAI_SYSTEM"}
    assert check["pipe"] == "incomplete"


def test_windows_review_is_on_only_for_evidenced_builds(monkeypatch):
    assert host.WINDOWS_REVIEW_BUILDS == {20348, 26100, 26200, 26300}

    class Version:
        def __init__(self, build):
            self.platform_version = (10, 0, build)
            # What a process without a compatibility manifest is told; never read.
            self.build = 9200

    monkeypatch.setattr(host.sys, "platform", "win32")
    for build, on in ((19045, False), (22631, False), (20348, True), (26100, True), (26200, True), (26300, True),
                      (26301, False)):
        monkeypatch.setattr(host.sys, "getwindowsversion", lambda build=build: Version(build), raising=False)
        assert host._windows_review() is on, build
    monkeypatch.setattr(host.sys, "platform", "darwin")
    assert host._windows_review() is False


@windows
def test_windows_review_is_refused_while_switched_off(subset, monkeypatch):
    monkeypatch.setattr(host, "WINDOWS_REVIEW", False)
    review_host = host.ReviewHost(subset, NODE, PROFILE)

    assert review_host.available() == host.UNAVAILABLE
    with pytest.raises(models.ProviderError):
        review_host.run(gate.PROMPT, protocol=wire.CHAT, gate_port=1, client_key="k" * 48, page_choices=(),
                        before_request=None)


@windows
def test_windows_review_runs_in_a_container_that_reaches_only_its_pipe(subset):
    done = _review(subset, [gate.asks("P1"), gate.says(gate.ANSWER)])

    assert (done.answer, done.stage, done.reads) == (gate.ANSWER, "terminal_matched", ["P1"]), done.host.facts
    facts = done.receipt["isolation"]
    assert facts["isolation"] == "windows-appcontainer" and facts["capabilities"] == 0
    assert facts["container_sid"].startswith("S-1-15-2-")
    # No listener of this process was reached from inside, and each address was tried.
    assert facts["canary_hits"] == 0 and len(facts["probes"]) == 4
    assert set(facts["probes"]) <= {"refused", "timeout"}
    assert facts["dns"] in ("refused", "timeout")
    assert facts["pipe_check"] in ("HTTP/1.0 405", "HTTP/1.1 405")
    assert facts["pipe_clients"] >= 2 and facts["pipe_dropped"] == 0
    assert facts["links"] == 0 and facts["timed_out"] is False
    assert facts["crash_reports_excluded"] is True
    # Inside the container the native path answer is refused; the support module answered instead.
    assert facts["realpath"]["calls"] > 0 and facts["realpath"]["passed_on"] == {}


@windows
def test_pipe_drops_a_client_outside_the_container():
    from app.services import review_isolation_win as isolation

    _sid, expected = isolation.container_sid()
    sent, rejected = Event(), Event()

    class ObservedRelay(isolation._PipeRelay):
        def _is_container(self, handle):
            admitted = super()._is_container(handle)
            # Let the client finish queuing the test bytes before the server
            # closes the handle. The real identity verdict is never changed.
            if sent.wait(5) and not admitted:
                rejected.set()
            return admitted

    relay = ObservedRelay(1, expected)
    try:
        request = b"GET /mcp HTTP/1.0\r\n\r\n"
        with open(relay.name, "r+b", buffering=0) as client:
            assert client.write(request) == len(request)
            sent.set()
            try:
                answer = client.read(1)
            except OSError:
                answer = b""
        deadline = time.monotonic() + 5
        while relay.dropped == 0 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert rejected.is_set()
        assert answer == b""
        assert (relay.relayed, relay.dropped) == (0, 1)
    finally:
        sent.set()
        relay.close()


def _is_administrator():
    import ctypes
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


@windows
def test_self_check_stops_a_container_that_was_let_out_to_loopback(subset):
    """The positive control of the self-check: exempt this container from the loopback block.

    Only an administrator can grant the exemption, as tools that open loopback for all apps do.
    """
    if not _is_administrator():
        pytest.skip("granting a loopback exemption needs an administrator")
    tool = Path(os.environ["SystemRoot"]) / "System32" / "CheckNetIsolation.exe"
    subprocess.run([str(tool), "LoopbackExempt", "-a", f"-n={isolation.CONTAINER}"], check=True, capture_output=True)
    try:
        done = _review(subset, [gate.says(gate.ANSWER)])
    finally:
        subprocess.run([str(tool), "LoopbackExempt", "-d", f"-n={isolation.CONTAINER}"], check=True,
                       capture_output=True)

    assert (done.answer, done.receipt, done.stage) == (None, None, "review_isolation_unavailable")
    # The model never saw the prompt, and the host says why it stopped.
    assert list(done.seen) == [] and done.seen.tokenized == []
    facts = done.host.facts
    assert facts["stopped"] == "container_check", facts
    # The self-check reached a listener of this process: that is what stopped the review.
    assert "connected" in facts["probes"] and facts["canary_hits"] >= 1, facts


@windows
def test_the_hosts_own_control_connections_are_not_counted_as_the_containers():
    canaries = isolation._Canaries()
    try:
        assert [target["host"] for target in canaries.targets] == ["127.0.0.1", "127.0.0.2", "::1"]
        assert canaries.control == 3 and canaries.hits - canaries.control == 0
    finally:
        canaries.close()


@pytest.mark.parametrize("failure,index", [
    ("bind", 0), ("bind", 1), ("bind", 2), ("socket", 2), ("listen", 1),
    ("thread", 1), ("control", 2), ("shared_port", 1),
])
def test_all_three_control_listeners_are_required_and_closed_on_failure(monkeypatch, failure, index):
    """No real sockets. Only a collision on the preferred port may use a different port."""
    listeners, workers, controls = [], {}, []

    class Listener:
        def __init__(self, family, kind):
            self.index = len(listeners)
            if failure == "socket" and self.index == index:
                raise OSError
            self.closed = False
            listeners.append(self)

        def bind(self, pair):
            host, port = pair
            if self.index == index and (failure == "bind" or failure == "shared_port" and port):
                raise PermissionError
            self.pair = (host, port or 8000 + self.index)

        def listen(self, backlog):
            if failure == "listen" and self.index == index:
                raise OSError

        def getsockname(self):
            return self.pair

        def close(self):
            self.closed = True
            if failure == "thread" and self.index == 0:
                # A close error during cleanup must not strand the remaining listeners.
                raise OSError

    def worker(target, args, daemon):
        listener, = args

        def start():
            if failure == "thread" and listener.index == index:
                raise RuntimeError
            workers[listener.pair] = target.__self__
        return SimpleNamespace(start=start)

    def connect(pair, timeout):
        if failure == "control" and len(controls) == index:
            raise OSError
        controls.append(pair)
        workers[pair].hits += 1
        return SimpleNamespace(close=lambda: None)

    monkeypatch.setattr(isolation, "socket", SimpleNamespace(
        AF_INET=2, AF_INET6=23, SOCK_STREAM=1, socket=Listener, create_connection=connect))
    monkeypatch.setattr(isolation, "threading", SimpleNamespace(Lock=isolation.threading.Lock, Thread=worker))
    if failure == "shared_port":
        canaries = isolation._Canaries()
        assert controls == [("127.0.0.1", 8000), ("127.0.0.2", 8001), ("::1", 8000)]
        assert canaries.control == 3
        canaries.close()
    else:
        with pytest.raises(isolation.Unavailable, match="canary"):
            isolation._Canaries()
    assert listeners and all(listener.closed for listener in listeners)


def test_count_line_of_the_support_module_is_taken_only_in_its_shape():
    assert isolation._realpath_counts(b'{"calls":3,"native":0,"answered":3,"passed_on":{"ENOENT":1}}') == {
        "calls": 3, "native": 0, "answered": 3, "passed_on": {"ENOENT": 1}}
    for raw in (b"[]", b'{"calls":-1,"native":0,"answered":0,"passed_on":{}}', b"x" * 3000,
                b'{"calls":1,"native":0,"answered":1,"passed_on":{"' + b"A" * 40 + b'":1}}'):
        assert isolation._realpath_counts(raw) is None


def test_runtime_factory_finds_the_profile_beside_the_review_subset(tmp_path):
    review_host = host.create_review_host({"runtime": str(tmp_path / "review-runtime" / "files"), "node": "node"})

    assert review_host._profile == tmp_path / "review-runtime" / "profile"
    assert review_host.available() == host.UNAVAILABLE


@windows
def test_crash_reports_of_the_review_node_are_excluded_for_this_user(subset):
    import winreg

    review_host = host.create_review_host({"runtime": str(subset), "node": NODE})
    review_host._profile = PROFILE
    assert review_host.available() is None
    assert Path(NODE).name.lower() == isolation.NODE_NAME
    key = r"Software\Microsoft\Windows\Windows Error Reporting\ExcludedApplications"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as excluded:
        value, _kind = winreg.QueryValueEx(excluded, isolation.NODE_NAME)
    assert value == 1


def test_crash_report_exclusion_concerns_only_the_dedicated_name():
    assert isolation.exclude_from_crash_reports(r"C:\any\node.exe") is False


@windows
def test_container_refuses_to_run_before_it_was_prepared(tmp_path):
    with pytest.raises(isolation.Unavailable) as stopped:
        isolation.Container().run(relay=[NODE], harness=[NODE], payload=b"", folder=str(tmp_path),
                                  readable=[str(tmp_path)], extra={"FUNDS_TRACE_REVIEW_KEY": "k"}, gate_port=1,
                                  deadline=time.monotonic() + 5)
    assert stopped.value.reason == "container_not_prepared"


def test_packaging_names_match_the_isolation_module():
    """The installer and Main name the container and the review Node; they must be the module's names."""
    installer = (ROOT / "desktop/installer.nsh").read_text()
    assert f'DeleteAppContainerProfile(w "{isolation.CONTAINER}")' in installer
    assert f'WerRemoveExcludedApplication(w "{isolation.NODE_NAME}", i 0)' in installer
    policy = (ROOT / "desktop/host-policy.cjs").read_text(encoding="utf-8")
    assert f"const REVIEW_NODE = '{isolation.NODE_NAME}';" in policy
    assert "const REVIEW_ARCHIVE = 'review-runtime.tar';" in policy
    build = (ROOT / "scripts/build-windows.ps1").read_text()
    assert isolation.NODE_NAME in build and "official_review_runtime" in build
    assert isolation.NODE_NAME in (ROOT / "scripts/test-windows-installer.ps1").read_text(encoding="utf-8")


@pytest.mark.parametrize("dns, resolver, expected", [
    ({"outcome": "error", "code": "ENOTFOUND"}, {"outcome": "resolved"}, "refused"),
    ({"outcome": "error", "code": "ENOTFOUND"}, None, "error"),
    ({"outcome": "error", "code": "ENOTFOUND"}, {"outcome": "error", "code": "ENOTFOUND"}, "error"),
    ({"outcome": "error", "code": "ENOTFOUND"}, {"outcome": "resolved", "code": "X"}, "error"),
    ({"outcome": "error", "code": "EAI_AGAIN"}, {"outcome": "resolved"}, "error"),
    ({"outcome": "resolved"}, {"outcome": "resolved"}, "resolved"),
])
def test_not_found_counts_as_refused_only_after_the_resolver_control(dns, resolver, expected):
    """Server 2025 answers a contained lookup with ENOTFOUND; it proves the refusal only if a hosts name resolved."""
    assert isolation._probe_outcome(dns, dns=True, resolver=resolver) == expected
    # A TCP probe never takes the resolver into account.
    assert isolation._probe_outcome({"outcome": "error", "code": "ENOTFOUND"}, resolver={"outcome": "resolved"}) == "error"


@pytest.mark.parametrize("machine, own, outcome", [
    (None, None, "absent"),
    ({}, None, "local_folder"),                                   # the key alone: WER's default local folder
    ({"DumpFolder": r"D:\dumps"}, None, "local_folder"),
    ({"DumpFolder": r"\\SYN-host\share"}, None, "local_dumps_configured"),
    ({"DumpFolder": r"N:\dumps"}, None, "local_dumps_configured"),  # a mapped network drive
    ({"DumpFolder": "SYN relative"}, None, "local_dumps_configured"),
    ({"DumpFolder": r"\\SYN-host\share"}, {"DumpCount": 0}, "off_for_review"),
    ({"DumpCount": 0}, None, "off_for_review"),
    ({"DumpCount": 0}, {}, "local_folder"),                       # own subkey in force, no DumpCount there
    ({}, {"DumpCount": 1}, "local_folder"),
    ({}, {"DumpFolder": r"\\SYN-host\share"}, "local_dumps_configured"),
    ({"DumpFolder": r"\\SYN-host\share"}, {"DumpFolder": r"C:\dumps"}, "local_dumps_configured"),  # every folder named
    ("denied", None, "local_dumps_unknown"),
])
def test_local_dumps_stop_the_review_only_when_a_dump_could_leave_the_computer(monkeypatch, machine, own, outcome):
    """W2 runner evidence: the key dumps every program, also with WER off by policy; DumpCount 0 for the
    review's Node stops it. Read the least favourable way: only the layer in force switches the Node off,
    and every folder named, plus WER's default one, must be local."""
    from contextlib import nullcontext
    base = r"SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps"
    keys = {base: machine, base + "\\" + isolation.NODE_NAME: own}

    def open_key(root, path):
        assert root == "HKLM"
        if machine == "denied":
            raise PermissionError("SYN path not for diagnostics")
        if keys.get(path) is None:
            raise FileNotFoundError
        return nullcontext(path)

    def value(path, name):
        if name not in keys[path]:
            raise FileNotFoundError
        return keys[path][name], 1

    monkeypatch.setitem(sys.modules, "winreg", SimpleNamespace(HKEY_LOCAL_MACHINE="HKLM", OpenKey=open_key,
                                                            QueryValueEx=value))
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\SYN\AppData\Local")
    monkeypatch.setattr(isolation, "_resolve_local_folder",
                        lambda folder: folder if folder[:2].upper() in ("C:", "D:") else None)
    if outcome.startswith("local_dumps_"):
        with pytest.raises(isolation.Unavailable) as stopped:
            isolation._check_local_dumps()
        assert stopped.value.reason == outcome and not stopped.value.facts
    else:
        assert isolation._check_local_dumps() == outcome


@pytest.mark.parametrize("folder, resolved, expected", [
    (r"C:\dumps", r"C:\dumps", r"C:\dumps"),
    (r"C:\link", r"\\?\D:\real", r"D:\real"),                # a junction to another local drive
    (r"C:\link", r"\\?\UNC\SYN-host\share", None),            # a junction or link to a share
    (r"C:\link", r"\\SYN-host\share", None),
    (r"%SYN_UNSET%\dumps", None, None),                        # not a drive path at all
    (r"E:\dumps", r"E:\dumps", None),                          # a removable or network drive
])
def test_dump_folders_are_resolved_through_links_before_the_drive_check(monkeypatch, folder, resolved, expected):
    monkeypatch.setattr(isolation.os.path, "realpath", lambda path: resolved)
    monkeypatch.setattr(isolation, "_on_fixed_local_drive", lambda path: path[:2].upper() in ("C:", "D:"))
    assert isolation._resolve_local_folder(folder) == expected


def test_review_dumps_are_cleared_from_the_default_folder_only(monkeypatch, tmp_path):
    """Only the review Node's own dumps in %LOCALAPPDATA%\\CrashDumps go; anything else stays."""
    folder = tmp_path / "CrashDumps"
    folder.mkdir()
    ours = [folder / f"{isolation.NODE_NAME}.{pid}.dmp" for pid in (12, 345)]
    others = [folder / "node.exe.12.dmp", folder / f"{isolation.NODE_NAME}.12.txt", folder / "explorer.exe.7.dmp"]
    for path in ours + others:
        path.write_bytes(b"SYN")
    (folder / f"{isolation.NODE_NAME}.9.dmp").mkdir()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert isolation.clear_review_dumps() == (2, 1)
    assert not any(path.exists() for path in ours) and all(path.exists() for path in others)
    monkeypatch.setenv("LOCALAPPDATA", "relative")
    assert isolation.clear_review_dumps() == (0, 0)
    custom = tmp_path / "custom"
    custom.mkdir()
    (custom / f"{isolation.NODE_NAME}.7.dmp").write_bytes(b"SYN")
    assert isolation.clear_review_dumps([str(custom), str(custom), str(tmp_path / "missing")]) == (1, 0)


def test_failed_reprepare_cannot_reuse_old_access(monkeypatch):
    container = isolation.Container()
    container._prepared = (("old",), {})
    monkeypatch.setattr(isolation, "container_sid", lambda *_: pytest.fail("must stop before granting access"))

    def refuse():
        raise isolation.Unavailable("local_dumps_configured")

    monkeypatch.setattr(isolation, "_check_local_dumps", refuse)
    with pytest.raises(isolation.Unavailable, match="local_dumps_configured"):
        container.prepare(["old"], isolation.NODE_NAME)
    assert container._prepared is None


def test_expiry_while_validating_the_source_prevents_startup(monkeypatch, tmp_path):
    driver = host.ReviewHost(tmp_path, tmp_path / "node", PROFILE)
    driver._container = None
    clock = [1.0]
    monkeypatch.setattr(host, "monotonic", lambda: clock[0])
    monkeypatch.setattr(driver, "_verified", lambda: tmp_path / "synthetic-cli")
    monkeypatch.setattr(host.subprocess, "Popen", lambda *a, **k: pytest.fail("expired review started"))

    def slow_validation():
        clock[0] = 4.0

    with pytest.raises(host.ReviewEnded) as caught:
        driver.run("SYN", protocol=host.wire.CHAT, gate_port=12345, client_key="SYN",
                   page_choices={}, before_request=slow_validation, deadline=3.0)
    assert caught.value.stage == "review_interrupted"
    assert driver._running is None


def test_expiry_during_launch_reaps_without_transmitting(monkeypatch, tmp_path):
    driver = host.ReviewHost(tmp_path, tmp_path / "node", PROFILE)
    driver._container = None
    clock, actions = [1.0], []
    monkeypatch.setattr(host, "monotonic", lambda: clock[0])
    monkeypatch.setattr(driver, "_verified", lambda: tmp_path / "synthetic-cli")
    monkeypatch.setattr(host, "_end", lambda process: actions.append("stop"))

    class SlowLaunch:
        def __init__(self, *args, **kwargs):
            clock[0] = 4.0

        def communicate(self):
            actions.append("reaped")

    monkeypatch.setattr(host.subprocess, "Popen", SlowLaunch)
    with pytest.raises(host.ReviewEnded) as caught:
        driver.run("SYN", protocol=host.wire.CHAT, gate_port=12345, client_key="SYN",
                   page_choices={}, before_request=None, deadline=3.0)
    assert caught.value.stage == "review_interrupted"
    assert actions[:2] == ["stop", "reaped"]
    assert driver._running is None


@pytest.fixture
def windows_container(monkeypatch, tmp_path):
    """Exercise the actual host and container with no Windows calls or process starts."""
    driver = host.ReviewHost(tmp_path, tmp_path / "node", PROFILE)
    container = driver._container = isolation.Container()
    container._prepared = ((str(tmp_path), str(tmp_path / "node")), {})
    clock, ended = [1.0], []
    monkeypatch.setattr(host, "monotonic", lambda: clock[0])
    monkeypatch.setattr(isolation, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(driver, "_verified", lambda: tmp_path / "synthetic-cli")
    kernel = SimpleNamespace(TerminateJobObject=lambda job, code: ended.append(job), CloseHandle=lambda job: None)
    monkeypatch.setattr(isolation, "_api", lambda: SimpleNamespace(k32=kernel))

    def workspace(parent):
        path = parent / "r"
        path.mkdir()
        return path

    monkeypatch.setattr(isolation, "private_workspace", workspace)
    monkeypatch.setattr(isolation, "container_sid", lambda name: (1, "synthetic"))
    monkeypatch.setattr(isolation, "grant", lambda *args, **kwargs: None)
    targets = [{"host": name, "port": 8090} for name in ("127.0.0.1", "127.0.0.2", "::1")]
    targets.append({"host": "203.0.113.7", "port": 443})
    monkeypatch.setattr(isolation, "_Canaries", lambda: SimpleNamespace(
        targets=targets[:3], outside=targets[3], hits=3, control=3, close=lambda: None))
    monkeypatch.setattr(isolation, "_PipeRelay", lambda *args: SimpleNamespace(
        name="synthetic", stop=Event(), close=lambda: None, relayed=0, dropped=0))
    monkeypatch.setattr(isolation, "_job", lambda *args: 7)
    monkeypatch.setattr(isolation, "environment", lambda folder, extra: extra)
    return driver, targets, clock, kernel, ended


@pytest.mark.parametrize("stop", ["deadline", "revoked", "cancelled", "during_launch", "policy_during_launch",
                                  "local_dumps_configured", "local_dumps_unknown",
                                  "probe_missing", "probe_duplicate", "probe_port", "probe_extra",
                                  "probe_error", "probe_missing_code", "probe_dns_error", "probe_dns_missing_code",
                                  "probe_dns_not_found", "probe_dns_not_found_resolver_failed",
                                  "probe_dns_temporary", "probe_dns_resolved",
                                  "probe_bad_timeout", "probe_pipe_status", "probe_pipe_suffix"])
def test_windows_rechecks_the_grant_after_the_relay_self_check(monkeypatch, windows_container, stop):
    """A bad probe or a grant lost after preparation stops the Harness before it receives the task."""
    driver, targets, clock, kernel, ended = windows_container
    container, active = driver._container, [True]

    launch = isolation._Process
    during_launch = stop in {"during_launch", "policy_during_launch"}
    spawned = False
    if during_launch:
        def spawn(*args):
            nonlocal spawned
            spawned = True
            if stop == "during_launch":
                clock[0] = 4.0
            return SimpleNamespace(hProcess=8, hThread=9, dwProcessId=10)

        kernel.AssignProcessToJobObject = lambda *args: True
        kernel.ResumeThread = lambda *args: pytest.fail("resumed a refused review")
        kernel.TerminateProcess = lambda process, code: ended.append(process)
        pipes = SimpleNamespace(CreatePipe=lambda *args: (10, 11), CloseHandle=lambda handle: None)
        monkeypatch.setattr(isolation, "_winapi", pipes, raising=False)
        monkeypatch.setattr(os, "set_handle_inheritable", lambda *args: None, raising=False)
        monkeypatch.setattr(isolation, "_spawn", spawn)
        monkeypatch.setattr(isolation, "_token_facts", lambda handle: {
            "contained": True, "sid": "synthetic", "capabilities": 0, "low_integrity": True})

    def process(*args, **kwargs):
        if not kwargs.get("prefixes"):
            if during_launch:
                # The relay took one second of the original two-second grant.
                assert "FUNDS_TRACE_REVIEW_MS=1000\0" in args[2].raw.decode("utf-16-le")
                return launch(*args, **kwargs)
            pytest.fail("started the Harness with a lapsed grant")
        assert "FUNDS_TRACE_REVIEW_PROBES=" + json.dumps(targets) + "\0" in args[2].raw.decode("utf-16-le")
        probes = [{**target, "outcome": "error", "code": "EACCES"} for target in targets]
        dns = {"outcome": "error", "code": "EACCES"}
        resolver = None
        pipe = "HTTP/1.0 405"
        if stop == "probe_missing":
            probes.pop()
        elif stop == "probe_duplicate":
            probes[1] = probes[0]
        elif stop == "probe_port":
            probes[1]["port"] += 1
        elif stop == "probe_extra":
            probes.append(probes[0])
        elif stop == "probe_error":
            probes[0]["code"] = "EMFILE"
        elif stop == "probe_missing_code":
            probes[0].pop("code")
        elif stop == "probe_dns_error":
            dns["code"] = "EAI_SYSTEM"
        elif stop == "probe_dns_missing_code":
            dns.pop("code")
        elif stop == "probe_dns_not_found":
            dns["code"] = "ENOTFOUND"
        elif stop == "probe_dns_not_found_resolver_failed":
            dns["code"] = "ENOTFOUND"
            resolver = {"outcome": "error", "code": "ENOTFOUND"}
        elif stop == "probe_dns_temporary":
            dns["code"] = "EAI_AGAIN"
        elif stop == "probe_dns_resolved":
            dns = {"outcome": "resolved"}
        elif stop == "probe_bad_timeout":
            probes[1].update(outcome="timeout", code="ENOBUFS")
        elif stop == "probe_pipe_status":
            pipe = "HTTP/1.0 4050"
        elif stop == "probe_pipe_suffix":
            pipe = "HTTP/1.1 405Bad"
        answers = {"READY": '{"port":12345}',
                   "CHECK": json.dumps({"probes": probes, "pipe": pipe, "dns": dns,
                                        **({"resolver": resolver} if resolver else {})})}
        return SimpleNamespace(line=lambda tag, limit: answers[tag], wait=lambda seconds: 0, close=lambda: None)

    def finish_check():
        if stop == "policy_during_launch" and spawned:
            raise isolation.Unavailable("local_dumps_configured")
        if stop.startswith("local_dumps_"):
            raise isolation.Unavailable(stop)
        if stop.startswith("probe_"):
            pytest.fail("accepted an incomplete or mismatched probe set")
        if stop == "deadline":
            clock[0] = 4.0
        elif during_launch:
            clock[0] = 2.0
        elif stop == "cancelled":
            container.cancel()
        else:
            active[0] = False

    def fresh():
        if not active[0]:
            raise models.ProviderError("synthetic source revoked")

    monkeypatch.setattr(isolation, "_Process", process)
    monkeypatch.setattr(isolation, "_check_local_dumps", finish_check)
    with pytest.raises(models.ProviderError) as caught:
        driver.run("SYN", protocol=wire.CHAT, gate_port=12345, client_key="SYN",
                   page_choices={}, before_request=fresh, deadline=3.0)
    if stop == "revoked":
        assert caught.value.args == ("synthetic source revoked",)
    elif stop == "policy_during_launch":
        assert caught.value.stage == host.UNAVAILABLE
        assert driver.facts["stopped"] == "local_dumps_configured" and driver.facts["step"] == "harness"
    elif stop.startswith(("local_dumps_", "probe_")):
        assert caught.value.stage == "review_isolation_unavailable"
        assert driver.facts["stopped"] == (stop if stop.startswith("local_dumps_") else "container_check")
        assert driver.facts["step"] == "relay"
        if stop.startswith("local_dumps_"):
            assert driver.facts["probes"] == ["refused"] * 4
            assert driver.facts["pipe_check"] == "HTTP/1.0 405"
    else:
        assert caught.value.stage == "review_interrupted"
        assert driver.facts["stopped"] == ("cancelled" if stop == "cancelled" else "deadline")
    if during_launch:
        assert 8 in ended
    assert 7 in ended and container._running is driver._running is None


def _synthetic_relay(targets, *, canary=False):
    probes = [{**target, "outcome": "error", "code": code}
              for target, code in zip(targets, ["EACCES", "EPERM", "ECONNREFUSED", "ETIMEDOUT"], strict=True)]
    if canary:
        probes[0].update(outcome="connected", code=None)
    answers = {"READY": '{"port":12345}', "CHECK": json.dumps({
        "probes": probes, "pipe": "HTTP/1.1 405 Method Not Allowed", "dns": {"outcome": "timeout"}})}
    return SimpleNamespace(line=lambda tag, limit: answers[tag], wait=lambda seconds: 0, close=lambda: None)


@pytest.mark.parametrize("stop", ["canary", "policy", "estimate", "tokens", "policy_after_tokens", "launch",
                                  "cancel_connect", "policy_connect", "denied_connect", "deadline_connect"])
def test_windows_relay_must_pass_before_the_model_receives_even_the_prompt_for_counting(
        monkeypatch, windows_container, stop):
    driver, targets, clock, _kernel, ended = windows_container
    events = []

    def process(*args, **kwargs):
        if not kwargs.get("prefixes"):
            events.append("launch")
            raise isolation.Unavailable("synthetic_stop")
        events.append("relay")
        return _synthetic_relay(targets, canary=stop == "canary")

    def check_policy():
        events.append("policy")
        if "connected" in events:
            if stop == "deadline_connect":
                clock[0] += wire.DECISION_SECONDS
            if stop == "denied_connect":
                raise isolation.Unavailable("local_dumps_unknown")
            if stop == "policy_connect":
                raise isolation.Unavailable("local_dumps_configured")
        if stop == "policy" or stop == "policy_after_tokens" and "tokens" in events:
            raise isolation.Unavailable("local_dumps_configured")

    monkeypatch.setattr(isolation, "_Process", process)
    monkeypatch.setattr(isolation, "_check_local_dumps", check_policy)
    with gate._model([], tokens_per_character=900 if stop == "tokens" else 0.5) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, driver, wire.CHAT)
        class CountingConnection(models.HTTPConnection):
            def connect(self):
                super().connect()
                if stop.endswith("_connect"):
                    events.append("connected")
                if stop == "cancel_connect":
                    driver.cancel()

            def request(self, method, route, **options):
                assert route == "/tokenize"
                events.append("tokens")
                return super().request(method, route, **options)

        monkeypatch.setattr(models, "HTTPConnection", CountingConnection)
        prompt = "x" * 43000 if stop == "estimate" else gate.PROMPT
        with pytest.raises(models.ProviderError):
            provider.review_counterparty(prompt, {}, None, lambda: None, None)
    assert events == {
        "canary": ["relay"], "policy": ["relay", "policy"], "estimate": [],
        "tokens": ["relay", "policy", "policy", "tokens"],
        "policy_after_tokens": ["relay", "policy", "policy", "tokens", "policy"],
        "launch": ["relay", "policy", "policy", "tokens", "policy", "launch"],
        "cancel_connect": ["relay", "policy", "connected"],
        "policy_connect": ["relay", "policy", "connected", "policy"],
        "denied_connect": ["relay", "policy", "connected", "policy"],
        "deadline_connect": ["relay", "policy", "connected", "policy"],
    }[stop]
    assert seen.tokenized == ([gate.PROMPT] if "tokens" in events else []) and not seen
    assert provider.official_review_receipt is None
    if stop == "cancel_connect":
        assert provider.last_review_stage == "review_interrupted"
        assert ended == [7, 7] and driver._running is driver._container._running is None
        return
    if stop == "deadline_connect":
        assert provider.last_review_stage == "review_interrupted" and driver.facts["stopped"] == "deadline"
        assert ended == [7] and driver._running is driver._container._running is None
        return
    assert provider.last_review_stage == ("prompt_over_budget" if stop in {"tokens", "estimate"} else host.UNAVAILABLE)
    if stop in {"policy_connect", "denied_connect"}:
        assert driver.facts["stopped"] == ("local_dumps_unknown" if stop == "denied_connect" else "local_dumps_configured")
        assert driver._running is driver._container._running is None
    assert ended == ([] if stop == "estimate" else [7])


@pytest.mark.parametrize("stop", ["generation", "page_count", "page_delivery", "followup", "allowed"])
def test_windows_policy_covers_model_turns_and_witness_delivery(monkeypatch, windows_container, stop):
    from app.services import official_review_gateway as gateway

    driver, targets, _clock, _kernel, ended = windows_container
    run, source, replies, revoked = driver.run, gate.Source(), [], Event()

    class GeneratingConnection(gateway.HTTPConnection):
        def connect(self):
            super().connect()
            if stop == ("followup" if source.reads else "generation"):
                revoked.set()

    class CountingConnection(models.HTTPConnection):
        def connect(self):
            super().connect()
            if source.reads and stop == "page_count":
                revoked.set()

        def getresponse(self):
            response = super().getresponse()
            if source.reads and stop == "page_delivery":
                revoked.set()
            return response

    def policy():
        if revoked.is_set():
            raise isolation.Unavailable("local_dumps_unknown")

    class Client(gate.Session):
        def send(self, path, body=None, **options):
            reply = super().send(path, body, **options)
            if path == "/v1/chat/completions" or (body or {}).get("method") == "tools/call":
                replies.append(reply[0])
                if reply[0] != 200:
                    assert reply == gate.REFUSED
            return reply

    def review(prompt, *, gate_port, client_key, **options):
        def process(*args, **kwargs):
            if kwargs.get("prefixes"):
                return _synthetic_relay(targets)
            kwargs["before_resume"]()
            text = Client(gate_port, client_key).review()
            return SimpleNamespace(output={"stdout": text.encode(), "stderr": b""},
                                   wait=lambda seconds: 0, close=lambda: None)

        monkeypatch.setattr(isolation, "_Process", process)
        return run(prompt, gate_port=gate_port, client_key=client_key, **options)

    monkeypatch.setattr(driver, "run", review)
    monkeypatch.setattr(isolation, "_check_local_dumps", policy)
    monkeypatch.setattr(models, "HTTPConnection", CountingConnection)
    monkeypatch.setattr(gateway, "HTTPConnection", GeneratingConnection)
    with gate._model([gate.asks("P1"), gate.says(gate.ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, driver, wire.CHAT)
        inputs = gate.PROMPT, ONE_PAGE, source.read, lambda: None, gate.BINDING
        if stop == "allowed":
            assert provider.review_counterparty(*inputs) == gate.ANSWER
            assert replies == [200, 200, 200] and provider.official_review_receipt["tool_count"] == 1
        else:
            with pytest.raises(models.ProviderError):
                provider.review_counterparty(*inputs)
            assert replies == ([409] if stop == "generation" else
                               [200, 200, 409] if stop == "followup" else [200, 409])
            assert provider.last_review_stage == host.UNAVAILABLE and provider.official_review_receipt is None
            assert driver.facts["stopped"] == "local_dumps_unknown"
    assert len(seen.tokenized) == (1 if stop in {"generation", "page_count"} else 2)
    assert len(seen) == (0 if stop == "generation" else 2 if stop == "allowed" else 1)
    assert ended == [7] and driver._running is driver._container._running is None


def test_host_cancelled_while_connecting_for_generation_sends_no_prompt(monkeypatch, windows_container):
    from app.services import official_review_gateway as gateway
    driver, *_ = windows_container
    actions = []

    class CancelOnConnect(gateway.HTTPConnection):
        def connect(self):
            super().connect()
            actions.append("connected")
            driver.cancel()

        def request(self, *args, **kwargs):
            actions.append("sent")
            return super().request(*args, **kwargs)

    def run(prompt, *, gate_port, client_key, check_prompt, **kwargs):
        check_prompt()
        reply = gate.Session(gate_port, client_key).ask([gate.USER], None)
        actions.append(reply[0])
        raise host.ReviewEnded("review_interrupted")

    monkeypatch.setattr(driver, "run", run)
    monkeypatch.setattr(gateway, "HTTPConnection", CancelOnConnect)
    with gate._model([gate.says(gate.ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, driver, wire.CHAT)
        with pytest.raises(models.ProviderError):
            provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None)
    assert actions == ["connected", 409]
    assert seen.tokenized == [gate.PROMPT] and not seen
    assert provider.last_review_stage == "review_interrupted" and provider.official_review_receipt is None


def _mac_driver(monkeypatch, tmp_path, popen):
    driver = host.ReviewHost(tmp_path, tmp_path / "node", PROFILE)
    driver._container = None
    ended = []
    monkeypatch.setattr(driver, "_verified", lambda: tmp_path / "synthetic-cli")
    monkeypatch.setattr(host, "_end", lambda process: ended.append(process))
    monkeypatch.setattr(host.subprocess, "Popen", popen)
    return driver, ended


def _mac_run(driver, before_request=None):
    return driver.run("SYN", protocol=wire.CHAT, gate_port=12345, client_key="SYN", page_choices={},
                      before_request=before_request, deadline=host.monotonic() + 30)


class _Answered:
    returncode = 0

    def __init__(self, *args, **kwargs):
        pass

    def communicate(self, payload=None, timeout=None):
        return b"{}", b""


@pytest.mark.skipif(sys.platform == "win32", reason="the macOS sandbox path; Windows runs in its container")
def test_an_interrupted_review_ends_and_the_next_one_is_served(monkeypatch, tmp_path):
    class Interrupted(_Answered):
        returncode = -9

        def communicate(self, payload=None, timeout=None):
            # A conversation takes the model while the Harness runs (from another thread in the product).
            driver.interrupt()
            return b"", b""

    driver, ended = _mac_driver(monkeypatch, tmp_path, Interrupted)
    with pytest.raises(host.ReviewEnded) as caught:
        _mac_run(driver)
    assert caught.value.stage == "review_interrupted" and ended and driver._running is None
    # Unlike cancel, nothing is latched: the next review is served as before.
    monkeypatch.setattr(host.subprocess, "Popen", _Answered)
    assert driver.available() is None or driver.available() == host.UNAVAILABLE
    assert _mac_run(driver).returncode == 0


@pytest.mark.skipif(sys.platform == "win32", reason="the macOS sandbox path; Windows runs in its container")
def test_an_interruption_while_the_review_prepares_ends_it_before_the_harness_starts(monkeypatch, tmp_path):
    def never(*args, **kwargs):
        pytest.fail("started the Harness after the review was interrupted")

    driver, _ = _mac_driver(monkeypatch, tmp_path, never)
    with pytest.raises(host.ReviewEnded) as caught:
        _mac_run(driver, before_request=driver.interrupt)
    assert caught.value.stage == "review_interrupted"
    # An interruption before a review began does not end it.
    driver.interrupt()
    monkeypatch.setattr(host.subprocess, "Popen", _Answered)
    assert _mac_run(driver).returncode == 0


def test_windows_interrupt_ends_only_the_running_job_and_the_next_review_gets_a_new_one(monkeypatch, windows_container):
    driver, targets, clock, kernel, ended = windows_container
    container = driver._container
    jobs = iter([7, 17])
    monkeypatch.setattr(isolation, "_job", lambda *args: next(jobs))
    kernel.TerminateJobObject = lambda job, code: ended.append(job) or True
    interrupt_now = [True]

    def process(*args, **kwargs):
        if kwargs.get("prefixes"):
            probes = [{**target, "outcome": "error", "code": "EACCES"} for target in targets]
            answers = {"READY": '{"port":12345}',
                       "CHECK": json.dumps({"probes": probes, "pipe": "HTTP/1.0 405", "dns": {"outcome": "timeout"}})}
            return SimpleNamespace(line=lambda tag, limit: answers[tag], wait=lambda seconds: 0, close=lambda: None)
        return SimpleNamespace(wait=lambda seconds: 0, close=lambda: None,
                               output={"stdout": bytearray(b"{}"), "stderr": bytearray()})

    def checked():
        if interrupt_now[0]:
            interrupt_now[0] = False
            driver.interrupt()

    monkeypatch.setattr(isolation, "_Process", process)
    monkeypatch.setattr(isolation, "_check_local_dumps", checked)
    with pytest.raises(models.ProviderError) as caught:
        driver.run("SYN", protocol=wire.CHAT, gate_port=12345, client_key="SYN",
                   page_choices={}, before_request=None, deadline=3.0)
    assert caught.value.stage == "review_interrupted"
    assert driver.facts["stopped"] == "cancelled" and driver.facts["interrupt_terminated"] is True
    assert ended.count(7) >= 1 and container._running is driver._running is None and not container._cancelled
    # The next review runs in a new Job and ends normally.
    clock[0] += 0.5
    result = driver.run("SYN", protocol=wire.CHAT, gate_port=12345, client_key="SYN",
                        page_choices={}, before_request=None, deadline=3.0)
    assert result.returncode == 0 and 17 in ended and "interrupt_terminated" not in driver.facts


def test_a_late_container_interrupt_leaves_a_review_that_began_after_it(monkeypatch, windows_container):
    driver, targets, clock, kernel, ended = windows_container
    container = driver._container
    kernel.TerminateJobObject = lambda job, code: ended.append(job) or True
    container._running, container._run_started = 7, 5.0
    # Decided at 4.0 by the host, delivered after the next review (begun at 5.0) published its Job.
    container.interrupt(4.0)
    assert 7 not in ended
    with container._guard:
        assert not container._ended()
    container.interrupt(6.0)
    assert 7 in ended


@installed
@pytest.mark.parametrize("split", [False, True], ids=["weak", "split"])
def test_optional_overlap_preserves_the_full_post_blind_proof(
        subset, client, make_case, import_models, split, monkeypatch):
    """Exercise the same real host, queue and assertions with two requests in flight."""
    from app.services.decisions import import_columns

    invoked = []
    ordinary = import_columns.first_answers

    def compare(provider, material, question, options, active):
        result = ordinary(provider, material, question, options, active, overlap=True)
        invoked.append(tuple(result) if result else ())
        return result

    monkeypatch.setattr(import_columns, "first_answers", compare)
    test_native_pair_reaches_only_post_blind_investigation(subset, client, make_case, import_models, split)
    assert invoked == [tuple(models._FIRST)]
