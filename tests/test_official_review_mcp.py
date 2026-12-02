"""The per-review gate serves its one source-read tool to the official host over MCP.

A scripted stand-in for the host and a scripted model endpoint drive the real
gate over loopback HTTP. Every prompt, heading and cell here is synthetic.
"""
from base64 import b64encode
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from types import SimpleNamespace

import pytest

from app.services import desktop_model_trial as models, official_review_wire as wire, pdf_cell_review
from app.services.cases import ServiceError
from app.services.official_review_gateway import OfficialReviewProvider


MODEL = models._RECHECK
TOOL = "mcp__fundstrace__read_source_witness"
# The name the gate serves over MCP is also the bare name of the plugin tool.
SERVED_TOOL = PLUGIN_TOOL = "read_source_witness"
DESCRIPTION = "Read one registered column page of the active source when more evidence is needed."
PROMPT = "合成复审：两份首答对“对方账号”所在列有分歧，请核对原列后作答。"
USER = {"role": "user", "content": [{"type": "text", "text": PROMPT}]}
OFFERS = {"P17": [17, 18], "P33": [33, 34]}
BINDING = {"case_id": 7, "import_id": "a" * 32, "revision": "synthetic-revision-1", "sha256": "b" * 64,
           "member_path": "table.csv", "header_row": 1}
HEADER = ["C17｜对方账号", "C18｜摘要"]
ROWS = {"R2": {"C17": ["text", "合成账号0017"], "C18": ["text", ""]},
        "R3": {"C17": ["text", "合成账号0025"], "C18": None}}
ANSWER = {"account_column": "C17"}
REFUSED = (409, b'{"error":"review_gateway_refused"}')


def _compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _digest(text):
    return sha256(text.encode()).hexdigest()


def _witness_text(page):
    return _compact({"page": page, "source_sha256": "b" * 64,
                     "revision_sha256": _digest("synthetic-revision-1"),
                     "header_cells": HEADER, "original_cells": ROWS})


def _schema(pages):
    return {"type": "object", "additionalProperties": False, "required": ["page"],
            "properties": {"page": {"type": "string", "enum": list(pages)}}}


def _native_request(turns, *, pages=tuple(OFFERS), name=TOOL):
    request = {"model": MODEL, "stream": True, "store": False, "max_tokens": 256,
               "stream_options": {"include_usage": True}, "messages": turns}
    if pages:
        request["tools"] = [{"type": "function", "function": {
            "name": name, "description": DESCRIPTION, "parameters": _schema(pages)}}]
    return request


def _round(page, call_id="call_1", name=TOOL):
    return [{"role": "assistant", "content": None, "tool_calls": [{
                "id": call_id, "type": "function", "function": {"name": name, "arguments": _compact({"page": page})}}]},
            {"role": "tool", "content": _witness_text(page), "tool_call_id": call_id}]


def _stream(*frames):
    return "".join("data: " + (frame if isinstance(frame, str) else json.dumps(frame)) + "\n\n"
                   for frame in frames).encode()


def _chunk(delta, finish=None):
    return {"id": "chatcmpl-synthetic", "model": MODEL,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


_USAGE = {"id": "chatcmpl-synthetic", "model": MODEL, "choices": [],
          "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


def says(answer):
    return _stream(_chunk({"role": "assistant", "content": json.dumps(answer)}), _chunk({}, "stop"), _USAGE, "[DONE]")


def asks(page, call_id="call_1", name=TOOL):
    call = {"index": 0, "id": call_id, "type": "function",
            "function": {"name": name, "arguments": json.dumps({"page": page})}}
    return _stream(_chunk({"role": "assistant", "content": None, "tool_calls": [call]}),
                   _chunk({}, "tool_calls"), _USAGE, "[DONE]")


@contextmanager
def _model(replies):
    """A local model endpoint that plays the given streams in order."""
    seen, queue = [], list(replies)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            body = queue.pop(0)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield server.server_port, seen
        finally:
            server.shutdown()
            thread.join()


class Session:
    """One run of the stand-in host: an MCP client plus the native model turns."""

    def __init__(self, port, key):
        self.port, self.key, self.sent = port, key, 0

    def send(self, path, body=None, *, authorization=True, method="POST"):
        headers = {"Content-Type": "application/json"}
        if authorization is True:
            headers["Authorization"] = "Bearer " + self.key
        elif authorization is not None:
            headers["Authorization"] = authorization
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, None if body is None else json.dumps(body).encode(), headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def rpc(self, method, params=None, **options):
        self.sent += 1
        message = {"jsonrpc": "2.0", "id": self.sent, "method": method}
        if params is not None:
            message["params"] = params
        status, body = self.send("/mcp", message, **options)
        return status, json.loads(body)

    def notify(self, method):
        return self.send("/mcp", {"jsonrpc": "2.0", "method": method})

    def connect(self):
        """What the pinned client sends before the first model turn: a version probe, the
        handshake it falls back to, a request for an event stream and the tool listing."""
        assert self.rpc("server/discover", {"_meta": {}})[1]["error"]["code"] == -32601
        assert self.rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                       "clientInfo": {"name": "synthetic-host", "version": "0"}})[0] == 200
        assert self.notify("notifications/initialized") == (202, b"")
        assert self.send("/mcp", method="GET") == (405, b"")
        listed = self.rpc("tools/list")[1]["result"]["tools"]
        return [{"type": "function", "function": {"name": "mcp__fundstrace__" + tool["name"],
                                                  "description": tool["description"],
                                                  "parameters": tool["inputSchema"]}} for tool in listed]

    def ask(self, turns, tools):
        """One native turn. Returns the status, then the final text or the requested call."""
        request = {"model": MODEL, "stream": True, "store": False, "max_tokens": 256,
                   "stream_options": {"include_usage": True}, "messages": turns}
        if tools is not None:
            request["tools"] = tools
        status, body = self.send("/v1/chat/completions", request)
        if status != 200:
            return status, None, None
        text, call_id, name, arguments = "", None, "", ""
        for line in body.decode().splitlines():
            if line.startswith("data: {"):
                for choice in json.loads(line[6:])["choices"]:
                    text += choice["delta"].get("content") or ""
                    for part in choice["delta"].get("tool_calls", ()):
                        call_id = part.get("id", call_id)
                        name += part["function"].get("name", "")
                        arguments += part["function"].get("arguments", "")
        return (status, text, None) if call_id is None else (status, None, (call_id, name, json.loads(arguments)))

    def call_tool(self, call):
        _, name, arguments = call
        status, reply = self.rpc("tools/call", {"name": name.removeprefix("mcp__fundstrace__"), "arguments": arguments})
        return status, reply["result"]["content"][0]["text"] if status == 200 else None

    def review(self, tools=None):
        """Answer every tool call of the model through MCP until it gives its final text."""
        tools = self.connect() if tools is None else tools
        turns = [USER]
        while True:
            status, text, call = self.ask(turns, tools or None)
            if status != 200:
                return ""
            if call is None:
                return text
            status, result = self.call_tool(call)
            if status != 200:
                return ""
            turns += [{"role": "assistant", "content": None, "tool_calls": [{
                          "id": call[0], "type": "function",
                          "function": {"name": call[1], "arguments": _compact(call[2])}}]},
                      {"role": "tool", "content": result, "tool_call_id": call[0]}]


class Host:
    install = SimpleNamespace(revision="synthetic-runtime")

    def __init__(self, script, prompt=PROMPT):
        self.script, self.prompt = script, prompt

    def run(self, material, *, protocol, gate_port, client_key, page_choices, before_request):
        assert (material, protocol) == (self.prompt, wire.CHAT)
        return SimpleNamespace(returncode=0, stdout=self.script(Session(gate_port, client_key)).encode())


class Source:
    """The domain's registered pages. It records which ones were actually read."""

    def __init__(self, **changed):
        self.changed, self.reads = changed, []

    def read(self, page):
        self.reads.append(page)
        return {"范围": {**BINDING, **self.changed}, "列页": page, "表头": HEADER, "原行": ROWS}


def _review(replies, script=Session.review, *, source=None, offers=OFFERS, fresh=lambda: None, **options):
    source = source or Source()
    with _model(replies) as (port, seen):
        provider = OfficialReviewProvider({MODEL: ("127.0.0.1", port)}, Host(script), wire.CHAT)
        try:
            answer = provider.review_counterparty(PROMPT, offers, source.read if offers else None, fresh,
                                                  BINDING, **options)
        except models.ProviderError:
            answer = None
    return SimpleNamespace(answer=answer, receipt=provider.official_review_receipt,
                           stage=provider.last_review_stage, seen=seen, reads=source.reads)


def test_review_decides_directly_without_reading_the_source():
    done = _review([says(ANSWER)])

    assert (done.answer, done.stage, done.reads) == (ANSWER, "terminal_matched", [])
    assert done.seen == [_native_request([USER])]
    assert (done.receipt["tool_count"], done.receipt["tool_budget"]) == (0, 1)
    assert "witness" not in done.receipt
    assert done.receipt["mcp_methods"] == {
        "server/discover": 1, "initialize": 1, "notifications/initialized": 1, "tools/list": 1}


def test_review_without_registered_pages_is_listed_no_tool():
    listed = []

    def script(session):
        listed.extend(session.connect())
        return session.review(listed)

    done = _review([says(ANSWER)], script, offers={})

    assert (done.answer, listed) == (ANSWER, [])
    assert done.seen == [_native_request([USER], pages=())]


def test_review_reads_one_registered_page_through_mcp_then_decides():
    done = _review([asks("P17"), says(ANSWER)])

    assert (done.answer, done.stage, done.reads) == (ANSWER, "terminal_matched", ["P17"])
    assert done.seen == [_native_request([USER]), _native_request([USER, *_round("P17")])]
    assert done.receipt["tool_count"] == 1
    assert done.receipt["witness"] == {
        "tool": TOOL, "mcp_method": "tools/call", "page": "P17", "call_id_sha256": _digest("call_1"),
        "result_sha256": _digest(_witness_text("P17")), "headers": 2, "data_cells": 3,
        "source_sha256": "b" * 64, "revision_sha256": _digest("synthetic-revision-1")}
    assert done.receipt["mcp_methods"]["tools/call"] == 1


def test_second_tool_request_of_the_model_exceeds_the_default_budget():
    statuses = []

    def script(session):
        tools = session.connect()
        _, _, call = session.ask([USER], tools)
        statuses.append(session.call_tool(call)[0])
        # The refused turn never hands the host a second call to run.
        statuses.append(session.ask([USER, *_round("P17")], tools)[0])
        statuses.append(session.rpc("tools/call", {"name": SERVED_TOOL, "arguments": {"page": "P33"}})[0])
        return ""

    done = _review([asks("P17"), asks("P33", "call_2")], script)

    assert statuses == [200, 409, 409]
    assert (done.answer, done.receipt, done.stage) == (None, None, "tool_budget_exceeded")
    assert (done.reads, len(done.seen)) == (["P17"], 2)


def test_second_mcp_call_exceeds_the_default_budget():
    statuses = []

    def script(session):
        tools = session.connect()
        _, _, call = session.ask([USER], tools)
        statuses.extend(session.call_tool(call)[0] for _ in range(2))
        statuses.append(session.ask([USER, *_round("P17")], tools)[0])
        return json.dumps(ANSWER)

    done = _review([asks("P17"), says(ANSWER)], script)

    assert statuses == [200, 409, 409]
    assert (done.answer, done.receipt, done.stage) == (None, None, "tool_budget_exceeded")
    assert (done.reads, len(done.seen)) == (["P17"], 1)


def test_domain_budget_of_two_allows_two_reads_and_refuses_a_third():
    done = _review([asks("P17"), asks("P33", "call_2"), says(ANSWER)], tool_budget=2)

    assert (done.answer, done.reads) == (ANSWER, ["P17", "P33"])
    assert done.seen[2] == _native_request([USER, *_round("P17"), *_round("P33", "call_2")])
    assert (done.receipt["tool_count"], done.receipt["tool_budget"]) == (2, 2)
    assert [item["page"] for item in done.receipt["witnesses"]] == ["P17", "P33"]
    assert done.receipt["witness"] == done.receipt["witnesses"][0]
    assert done.receipt["mcp_methods"]["tools/call"] == 2

    third = _review([asks("P17"), asks("P33", "call_2"), asks("P17", "call_3")], tool_budget=2)

    assert (third.answer, third.stage, third.reads) == (None, "tool_budget_exceeded", ["P17", "P33"])
    with pytest.raises(ValueError):
        _review([], tool_budget=0)


@pytest.mark.parametrize("message", [
    {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
     "params": {"name": "read_other_source", "arguments": {"page": "P17"}}},
    {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
     "params": {"name": SERVED_TOOL, "arguments": {"page": "P17"}, "task": {}}},
    {"jsonrpc": "2.0", "id": 9, "method": "resources/list"},
    {"jsonrpc": "2.0", "id": 9, "method": "tools/unknown", "params": {}},
    {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}},
])
def test_unregistered_mcp_tool_or_method_fails_the_review(message):
    refused = []

    def script(session):
        tools = session.connect()
        refused.append(session.send("/mcp", message))
        return session.review(tools)

    done = _review([says(ANSWER)], script)

    assert refused == [REFUSED]
    assert (done.answer, done.receipt, done.stage) == (None, None, "mcp_request_unregistered")
    assert (done.seen, done.reads) == ([], [])


@pytest.mark.parametrize("message", [
    [{"jsonrpc": "2.0", "id": 9, "method": "ping"}],
    {"jsonrpc": "2.0", "id": None, "method": "ping"},
    {"jsonrpc": "2.0", "id": True, "method": "ping"},
    {"id": 9, "method": "ping"},
    {"jsonrpc": "2.0", "id": 9, "method": "tools/list", "params": []},
])
def test_batch_or_malformed_json_rpc_message_is_not_served(message):
    refused = []

    def script(session):
        tools = session.connect()
        refused.append(session.send("/mcp", message))
        return session.review(tools)

    done = _review([says(ANSWER)], script)

    assert refused == [REFUSED]
    assert (done.answer, done.seen) == (None, [])


def test_tool_name_outside_the_registered_names_fails_the_review():
    done = _review([asks("P17", name="mcp__fundstrace__read_other_source"), says(ANSWER)])

    assert (done.answer, done.receipt, done.stage) == (None, None, "native_stream_rejected")
    assert done.reads == []


def test_mcp_call_must_answer_the_page_the_model_asked_for():
    statuses = []

    def script(session):
        tools = session.connect()
        statuses.append(session.rpc("tools/call", {"name": SERVED_TOOL, "arguments": {"page": "P17"}})[0])
        return session.review(tools)

    early = _review([says(ANSWER)], script)

    def other_page(session):
        tools = session.connect()
        call_id, name, _ = session.ask([USER], tools)[2]
        statuses.append(session.call_tool((call_id, name, {"page": "P33"}))[0])
        return ""

    swapped = _review([asks("P17")], other_page)

    def without_request_id(session):
        tools = session.connect()
        session.ask([USER], tools)
        statuses.append(session.send("/mcp", {"jsonrpc": "2.0", "method": "tools/call", "params": {
            "name": SERVED_TOOL, "arguments": {"page": "P17"}}})[0])
        return ""

    unanswerable = _review([asks("P17")], without_request_id)

    assert statuses == [409, 409, 409]
    assert [(done.answer, done.reads) for done in (early, swapped, unanswerable)] == [(None, [])] * 3


@pytest.mark.parametrize("changed", [
    {"revision": "synthetic-revision-2"}, {"sha256": "c" * 64}, {"case_id": 8},
])
def test_read_after_the_bound_scope_changed_is_refused(changed):
    source = Source(**changed)

    done = _review([asks("P17"), says(ANSWER)], source=source)

    assert (done.answer, done.receipt, done.stage) == (None, None, "review_unavailable")
    assert (source.reads, len(done.seen)) == (["P17"], 1)


def test_read_is_not_attempted_once_the_revision_is_stale():
    state = {"stale": False}
    statuses = []

    def fresh():
        if state["stale"]:
            raise ServiceError(409, "synthetic_scope_changed", "合成：原件修订已更新")

    def script(session):
        tools = session.connect()
        _, _, call = session.ask([USER], tools)
        state["stale"] = True
        statuses.append(session.call_tool(call)[0])
        return ""

    source = Source()
    with pytest.raises(ServiceError):
        _review([asks("P17")], script, source=source, fresh=fresh)

    assert (statuses, source.reads) == ([409], [])


def test_version_probe_is_answered_without_failing_the_review():
    seen = {}

    def script(session):
        seen["probe"] = session.rpc("server/discover", {"supportedVersions": ["2026-01-01"]})
        seen["initialize"] = session.rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                                        "clientInfo": {"name": "synthetic-host", "version": "0"}})
        seen["newer"] = session.rpc("initialize", {"protocolVersion": "2026-01-01"})[1]["result"]["protocolVersion"]
        seen["initialized"] = session.notify("notifications/initialized")
        seen["stream"] = session.send("/mcp", method="GET")
        seen["ping"] = session.rpc("ping")
        seen["tools"] = session.rpc("tools/list")
        tools = [{"type": "function", "function": {"name": TOOL, "description": DESCRIPTION,
                                                   "parameters": _schema(OFFERS)}}]
        text = session.ask([USER], tools)[1]
        seen["late_probe"] = session.rpc("server/discover")[0]
        seen["end"] = session.send("/mcp", method="DELETE")
        return text

    done = _review([says(ANSWER)], script)

    assert seen["probe"] == (200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "Method not found"}})
    assert seen["initialize"] == (200, {"jsonrpc": "2.0", "id": 2, "result": {
        "protocolVersion": "2025-11-25", "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "fundstrace", "version": "1"}}})
    assert seen["newer"] == "2025-06-18"
    assert seen["initialized"] == (202, b"")
    assert seen["stream"] == seen["end"] == (405, b"")
    assert seen["ping"] == (200, {"jsonrpc": "2.0", "id": 4, "result": {}})
    assert seen["tools"] == (200, {"jsonrpc": "2.0", "id": 5, "result": {"tools": [{
        "name": SERVED_TOOL, "description": DESCRIPTION, "inputSchema": _schema(OFFERS)}]}})
    assert seen["late_probe"] == 200
    assert (done.answer, done.stage) == (ANSWER, "terminal_matched")
    assert done.receipt["mcp_methods"] == {
        "server/discover": 2, "initialize": 2, "notifications/initialized": 1, "ping": 1, "tools/list": 1}


def test_nothing_but_the_version_probe_is_served_after_the_answer():
    statuses = []

    def script(session):
        text = session.review()
        statuses.append(session.rpc("ping")[0])
        return text

    done = _review([says(ANSWER)], script)

    assert statuses == [409]
    assert (done.answer, done.receipt) == (None, None)


@pytest.mark.parametrize("authorization", [None, "Bearer " + "0" * 48, "Basic c3ludGhldGlj", ""])
def test_missing_or_wrong_authorization_is_refused_and_serves_nothing(authorization):
    refused = []

    def script(session):
        assert authorization != "Bearer " + session.key
        for method in ("server/discover", "initialize", "tools/list"):
            refused.append(session.send("/mcp", {"jsonrpc": "2.0", "id": 1, "method": method},
                                        authorization=authorization))
        refused.append(session.send("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": SERVED_TOOL, "arguments": {"page": "P17"}}}, authorization=authorization))
        refused.append(session.send("/v1/chat/completions", _native_request([USER]), authorization=authorization))
        return session.review()

    done = _review([says(ANSWER)], script)

    assert refused == [REFUSED] * 5
    # Only the key holder can advance or fail the review.
    assert (done.answer, done.reads, done.seen) == (ANSWER, [], [_native_request([USER])])
    assert done.receipt["mcp_methods"]["tools/list"] == 1


def _plugin_review(session, name=PLUGIN_TOOL):
    """The profile that still loads the plugin tool: no MCP, the bare name, its own read endpoint."""
    tools = _native_request([], name=name)["tools"]
    turns = [USER]
    while True:
        status, text, call = session.ask(turns, tools)
        if status != 200 or call is None:
            return text or ""
        call_id, called, arguments = call
        status, _ = session.send("/read_source_witness", {"page": arguments["page"], "tool_call_id": call_id})
        if status != 200:
            return ""
        turns = turns + _round(arguments["page"], call_id, called)


def test_plugin_tool_name_is_still_accepted_during_the_transition():
    done = _review([asks("P17", name=PLUGIN_TOOL), says(ANSWER)], _plugin_review)

    assert (done.answer, done.reads) == (ANSWER, ["P17"])
    assert done.seen == [_native_request([USER], name=PLUGIN_TOOL),
                         _native_request([USER, *_round("P17", name=PLUGIN_TOOL)], name=PLUGIN_TOOL)]
    assert done.receipt["witness"] == {
        "tool": PLUGIN_TOOL, "page": "P17", "call_id_sha256": _digest("call_1"),
        "result_sha256": _digest(_witness_text("P17")), "headers": 2, "data_cells": 3,
        "source_sha256": "b" * 64, "revision_sha256": _digest("synthetic-revision-1")}
    assert "mcp_methods" not in done.receipt

    twice = _review([asks("P17", name=PLUGIN_TOOL), asks("P33", "call_2", PLUGIN_TOOL)], _plugin_review)

    assert (twice.answer, twice.stage, twice.reads) == (None, "tool_budget_exceeded", ["P17"])

    statuses = []

    def reads_again(session):
        call_id = session.ask([USER], _native_request([], name=PLUGIN_TOOL)["tools"])[2][0]
        statuses.extend(session.send("/read_source_witness", {"page": "P17", "tool_call_id": call_id})[0]
                        for _ in range(2))
        return ""

    repeated = _review([asks("P17", name=PLUGIN_TOOL)], reads_again)

    assert (statuses, repeated.answer, repeated.reads) == ([200, 409], None, ["P17"])


def test_each_tool_name_is_answered_only_over_its_own_transport():
    statuses = []

    def mcp_name_over_plugin_endpoint(session):
        return _plugin_review(session, TOOL)

    def plugin_name_over_mcp(session):
        tools = _native_request([], name=PLUGIN_TOOL)["tools"]
        statuses.append(session.call_tool(session.ask([USER], tools)[2])[0])
        return ""

    def model_calls_the_name_not_offered(session):
        statuses.append(session.ask([USER], _native_request([], name=PLUGIN_TOOL)["tools"])[0])
        return ""

    crossed = [_review([asks("P17"), says(ANSWER)], mcp_name_over_plugin_endpoint),
               _review([asks("P17", name=PLUGIN_TOOL), says(ANSWER)], plugin_name_over_mcp),
               _review([asks("P17")], model_calls_the_name_not_offered)]

    assert statuses == [409, 409]
    assert [(done.answer, done.reads) for done in crossed] == [(None, [])] * 3


def test_responses_follow_up_names_the_mcp_tool():
    call = wire.WitnessCall("call_1", "P17", "fc_1", TOOL)
    tool = {"type": "function", "name": TOOL, "description": DESCRIPTION, "parameters": _schema(["P17"])}
    payload = {"model": MODEL, "stream": True, "store": False, "max_output_tokens": 256, "tools": [tool],
               "input": [{"role": "user", "content": [{"type": "input_text", "text": PROMPT}]},
                         {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": TOOL,
                          "arguments": '{"page":"P17"}'},
                         {"type": "function_call_output", "call_id": "call_1", "output": "{}"}]}

    assert wire.allowed_request(payload, wire.RESPONSES, PROMPT, ["P17"], call, "{}")
    assert not wire.allowed_request({**payload, "tools": [{**tool, "name": "read_other_source"}]},
                                    wire.RESPONSES, PROMPT, ["P17"], call, "{}")
    assert not wire.allowed_request(payload, wire.RESPONSES, PROMPT, ["P17"], call, "{}", tool=PLUGIN_TOOL)


def test_image_review_keeps_the_plugin_tool_and_lists_nothing_over_mcp():
    png, size = b"synthetic-png-bytes", (40, 12)
    encoded, digest = b64encode(png).decode(), sha256(png).hexdigest()
    question = "合成：读出该原格的可见内容。"
    user = {"role": "user", "content": [{"type": "text", "text": question}]}
    tool = {"type": "function", "function": {"name": PLUGIN_TOOL, "description": pdf_cell_review.DESCRIPTION,
                                             "parameters": _schema(["P1"])}}
    listed = []

    def request(turns, tools):
        return {**_native_request(turns, pages=()), "tools": tools}

    def script(session):
        listed.append(session.rpc("tools/list")[1]["result"]["tools"])
        status, body = session.send("/v1/chat/completions", request([user], [tool]))
        assert status == 200
        status, body = session.send("/read_source_witness", {"page": "P1", "tool_call_id": "call_1"})
        assert (status, json.loads(body)) == (200, {"page": "P1", "width": 40, "height": 12, "sha256": digest,
                                                   "png": encoded})
        note = (f"Image sha256:{digest}; request preview 40x12px. "
                "It may be resized or re-encoded; source dimensions, format, and byte size may differ.")
        turns = [user,
                 {"role": "assistant", "content": None, "tool_calls": [{
                     "id": "call_1", "type": "function",
                     "function": {"name": PLUGIN_TOOL, "arguments": '{"page":"P1"}'}}]},
                 {"role": "tool", "content": note, "tool_call_id": "call_1"},
                 {"role": "user", "content": [{"type": "text", "text": "Attached image(s) from tool result:"},
                                              {"type": "image_url", "image_url": {
                                                  "url": "data:image/png;base64," + encoded}}]}]
        assert session.send("/v1/chat/completions", request(turns, []))[0] == 200
        return json.dumps({"reading": "合成读数"})

    with _model([asks("P1", name=PLUGIN_TOOL), says({"reading": "合成读数"})]) as (port, seen):
        provider = pdf_cell_review.PixelProvider({MODEL: ("127.0.0.1", port)}, Host(script, question),
                                                 wire.CHAT, "e" * 48)
        answer = provider._review(question, ["P1"], lambda page: (png, size), lambda: None,
                                  SimpleNamespace(pixel_hash="f" * 64))

    assert (answer, listed, len(seen)) == ({"reading": "合成读数"}, [[]], 2)
    assert provider.official_review_receipt["tool_count"] == 1
    assert provider.official_review_receipt["witness"]["png_sha256"] == digest
