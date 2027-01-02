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
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace

import pytest

from app.services import desktop_model_trial as models, official_review_gateway as gateway, official_review_wire as wire, pdf_cell_review
from app.services.official_review_host import ReviewEnded
from app.services.cases import ServiceError
from app.services.official_review_gateway import OfficialReviewProvider


MODEL = models._RECHECK
TOOL = "mcp__fundstrace__read_source_witness"
# The name the gate serves over MCP is also the bare name of the plugin tool.
SERVED_TOOL = PLUGIN_TOOL = "read_source_witness"
DESCRIPTION = "Read one registered column page of the active source when more evidence is needed."
PROMPT = "合成复审：两份首答对“对方账号”所在列有分歧，请核对原列后作答。"
USER = {"role": "user", "content": [{"type": "text", "text": PROMPT}]}
RESPONSES_USER = {"role": "user", "content": [{"type": "input_text", "text": PROMPT}]}
# Page names here look like column numbers. A real model may then ask for the
# "next" page (P18 after P17), which the gate refuses as out of scope. Product
# callers all register one page named P1.
OFFERS = {"P17": [17, 18], "P33": [33, 34]}
BINDING = {"case_id": 7, "import_id": "a" * 32, "revision": "synthetic-revision-1", "sha256": "b" * 64,
           "member_path": "table.csv", "header_row": 1}
HEADER = ["C17｜对方账号", "C18｜摘要"]
ROWS = {"R2": {"C17": ["text", "合成账号0017"], "C18": ["text", ""]},
        "R3": {"C17": ["text", "合成账号0025"], "C18": None}}
ANSWER = {"account_column": "C17"}
REFUSED = (409, b'{"error":"review_gateway_refused"}')
# What the pinned client's version probe carries: the 2026-07-28 revision it prefers.
PROBE = {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28",
                   "io.modelcontextprotocol/clientInfo": {"name": "dsh-mcp-client", "version": "0.0.1"},
                   "io.modelcontextprotocol/clientCapabilities": {}}}
# The landing that sequence reaches: the probe is refused, the handshake settles on 2025-11-25.
LANDING = [{"method": "server/discover", "offered": "2026-07-28", "error": -32601},
           {"method": "initialize", "asked": "2025-11-25", "answered": "2025-11-25"}]


def _compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _digest(text):
    return sha256(text.encode()).hexdigest()


def _witness_text(page, rows=ROWS):
    return _compact({"page": page, "source_sha256": "b" * 64,
                     "revision_sha256": _digest("synthetic-revision-1"),
                     "header_cells": HEADER, "original_cells": rows})


def _rows_for_witness_of(size):
    """One synthetic cell padded until the witness text of P17 is exactly `size` bytes."""
    spare = size - len(_witness_text("P17", {"R2": {"C17": ["text", ""]}}).encode())
    return {"R2": {"C17": ["text", "x" * spare]}}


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


def _sent(request):
    """What the model must receive for a request the host sent: the gate's own body.

    The opening chat turn is plain text and the fixed decoding fields come last.
    """
    slot = "messages" if "messages" in request else "input"
    first = {"role": "user", "content": PROMPT} if slot == "messages" else RESPONSES_USER
    return {**request, slot: [first, *request[slot][1:]], "temperature": 0, "seed": 20261122, "cache_prompt": False,
            "chat_template_kwargs": {"enable_thinking": False},
            **({"parallel_tool_calls": False} if slot == "messages" and request.get("tools") else {})}


def _round(page, call_id="call_1", name=TOOL):
    return [{"role": "assistant", "content": None, "tool_calls": [{
                "id": call_id, "type": "function", "function": {"name": name, "arguments": _compact({"page": page})}}]},
            {"role": "tool", "content": _witness_text(page), "tool_call_id": call_id}]


def _responses_request(turns, *, name=TOOL):
    return {"model": MODEL, "stream": True, "store": False, "max_output_tokens": 256, "input": turns,
            "tools": [{"type": "function", "name": name, "description": DESCRIPTION, "parameters": _schema(OFFERS)}]}


def _responses_round(page, number, name):
    return [{"type": "function_call", "id": f"fc_{number}", "call_id": f"call_{number}", "name": name,
             "arguments": _compact({"page": page})},
            {"type": "function_call_output", "call_id": f"call_{number}", "output": _witness_text(page)}]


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


def _item_stream(item):
    """A completed Responses stream that carries one output item."""
    response = {"id": "resp_synthetic", "model": MODEL}
    frames = [{"type": "response.created", "response": response},
              {"type": "response.output_item.added", "output_index": 0, "item": {"id": item["id"]}},
              {"type": "response.output_item.done", "output_index": 0, "item": item},
              {"type": "response.completed", "response": {**response, "status": "completed", "output": [item]}}]
    return "".join(f"event: {frame['type']}\ndata: {json.dumps(frame)}\n\n" for frame in frames).encode()


def responds(answer):
    return _item_stream({"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
                         "content": [{"type": "output_text", "text": json.dumps(answer)}]})


def requests_page(page, number, name):
    return _item_stream({"type": "function_call", "id": f"fc_{number}", "call_id": f"call_{number}", "name": name,
                         "arguments": json.dumps({"page": page}), "status": "completed"})


class _Seen(list):
    def __init__(self):
        super().__init__()
        self.raw = []
        self.tokenized = []


class RawHTTPReply(bytes):
    """The entire HTTP response, including headers. Empty closes without replying."""


@contextmanager
def _model(replies, tokens_per_character=0.5):
    """A local model endpoint that plays the given streams in order.

    `seen` holds each request as parsed JSON and `seen.raw` the bytes as they arrived.
    The model server's tokenizer route answers by itself, at a fixed rate, and
    records the texts it was asked to count in `seen.tokenized`.
    """
    seen, queue = _Seen(), list(replies)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/tokenize":
                seen.tokenized.append(json.loads(raw)["content"])
                body = json.dumps({"tokens": [1] * int(len(seen.tokenized[-1]) * tokens_per_character)}).encode()
                mime = "application/json"
            else:
                seen.raw.append(raw)
                seen.append(json.loads(raw))
                body, mime = queue.pop(0), "text/event-stream"
                if isinstance(body, RawHTTPReply):
                    self.wfile.write(body)
                    return
            self.send_response(200)
            self.send_header("Content-Type", mime)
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
        # The revision the last handshake settled on. Like the pinned client, every
        # later MCP request names it in its MCP-Protocol-Version header.
        self.version = None

    def send(self, path, body=None, *, authorization=True, method="POST", version=True):
        headers = {"Content-Type": "application/json"}
        if authorization is True:
            headers["Authorization"] = "Bearer " + self.key
        elif authorization is not None:
            headers["Authorization"] = authorization
        if version is True and path == "/mcp" and self.version is not None:
            headers["MCP-Protocol-Version"] = self.version
        elif isinstance(version, str):
            headers["MCP-Protocol-Version"] = version
        conn = HTTPConnection("127.0.0.1", self.port, timeout=60)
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
        reply = json.loads(body)
        if method == "initialize" and status == 200 and "result" in reply:
            self.version = reply["result"]["protocolVersion"]
        return status, reply

    def notify(self, method):
        return self.send("/mcp", {"jsonrpc": "2.0", "method": method})

    def connect(self):
        """The sequence of the pinned client before the first model turn: a version probe
        offering 2026-07-28, the handshake it falls back to, a request for an event stream and
        the tool listing.

        A synthetic run of the pinned 0.2.3-alpha.2 host (4b399c39, MCP SDK 2.2.0) against the
        real gate on 2026-12-03 sent exactly these messages in this order.
        """
        assert self.rpc("server/discover", PROBE)[1]["error"]["code"] == -32601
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

    def connect_tools(self):
        """The tool listing after a handshake the script made itself."""
        assert self.send("/mcp", method="GET") == (405, b"")
        listed = self.rpc("tools/list")[1]["result"]["tools"]
        return [{"type": "function", "function": {"name": "mcp__fundstrace__" + tool["name"],
                                                  "description": tool["description"],
                                                  "parameters": tool["inputSchema"]}} for tool in listed]

    def call_tool(self, call):
        _, name, arguments = call
        status, reply = self.rpc("tools/call", {"name": name.removeprefix("mcp__fundstrace__"), "arguments": arguments})
        return status, reply["result"]["content"][0]["text"] if status == 200 else None

    def review(self, tools=None, *, prompt=PROMPT):
        """Answer every tool call of the model through MCP until it gives its final text."""
        tools = self.connect() if tools is None else tools
        turns = [{"role": "user", "content": [{"type": "text", "text": prompt}]}]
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

    def __init__(self, script, prompt=PROMPT, protocol=wire.CHAT, context_window=None):
        self.script, self.prompt, self.protocol = script, prompt, protocol
        if context_window is not None:
            # As the product host declares it. The gate then sizes prompts and pages.
            self.context_window = context_window

    def run(self, material, *, protocol, gate_port, client_key, page_choices, before_request, deadline):
        assert (material, protocol) == (self.prompt, self.protocol)
        return SimpleNamespace(returncode=0, stdout=self.script(Session(gate_port, client_key)).encode())


class Source:
    """The domain's registered pages. It records which ones were actually read."""

    def __init__(self, rows=ROWS, **changed):
        self.rows, self.changed, self.reads = rows, changed, []

    def read(self, page):
        self.reads.append(page)
        return {"范围": {**BINDING, **self.changed}, "列页": page, "表头": HEADER, "原行": self.rows}


def _review(replies, script=Session.review, *, source=None, offers=OFFERS, fresh=lambda: None,
            protocol=wire.CHAT, window=None, tokens_per_character=0.5, **options):
    source = source or Source()
    with _model(replies, tokens_per_character) as (port, seen):
        provider = OfficialReviewProvider({MODEL: ("127.0.0.1", port)},
                                          Host(script, protocol=protocol, context_window=window), protocol)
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
    assert done.seen == [_sent(_native_request([USER]))]
    # Two registered pages: each may be read and one re-read.
    assert (done.receipt["tool_count"], done.receipt["tool_budget"]) == (0, 3)
    assert "witness" not in done.receipt
    assert done.receipt["mcp_methods"] == {
        "server/discover": 1, "initialize": 1, "notifications/initialized": 1, "tools/list": 1}
    assert done.receipt["mcp_versions"] == LANDING


def test_review_without_registered_pages_is_listed_no_tool():
    listed = []

    def script(session):
        listed.extend(session.connect())
        return session.review(listed)

    done = _review([says(ANSWER)], script, offers={})

    assert (done.answer, listed) == (ANSWER, [])
    assert done.seen == [_sent(_native_request([USER], pages=()))]


def test_review_reads_one_registered_page_through_mcp_then_decides():
    done = _review([asks("P17"), says(ANSWER)])

    assert (done.answer, done.stage, done.reads) == (ANSWER, "terminal_matched", ["P17"])
    assert done.seen == [_sent(_native_request([USER])), _sent(_native_request([USER, *_round("P17")]))]
    assert done.receipt["tool_count"] == 1
    assert done.receipt["witness"] == {
        "tool": TOOL, "mcp_method": "tools/call", "page": "P17", "call_id_sha256": _digest("call_1"),
        "result_sha256": _digest(_witness_text("P17")), "headers": 2, "data_cells": 3,
        "source_sha256": "b" * 64, "revision_sha256": _digest("synthetic-revision-1")}
    assert done.receipt["mcp_methods"]["tools/call"] == 1


@pytest.mark.parametrize("offers", [{"P17": [17, 18]}, OFFERS], ids=["one_page", "two_pages"])
def test_default_budget_is_the_registered_pages_plus_one(offers):
    pages = list(offers)
    within = [*pages, pages[0]]
    replies = [asks(page, f"call_{number}") for number, page in enumerate(within, 1)]

    done = _review([*replies, says(ANSWER)], offers=offers)

    assert (done.answer, done.stage, done.reads) == (ANSWER, "terminal_matched", within)
    assert (done.receipt["tool_count"], done.receipt["tool_budget"]) == (len(pages) + 1, len(pages) + 1)

    beyond = _review([*replies, asks(pages[-1], "call_9")], offers=offers)

    assert (beyond.answer, beyond.receipt, beyond.stage) == (None, None, "tool_budget_exceeded")
    assert beyond.reads == within


@pytest.mark.parametrize("budget", [1, None])
def test_out_of_scope_call_reports_the_scope_refusal_before_the_budget(budget):
    # The model reads P17, then asks for the unregistered P18. With a grant of
    # one read the call is also over budget; the scope refusal is reported.
    options = {} if budget is None else {"tool_budget": budget}

    done = _review([asks("P17"), asks("P18", "call_2")], offers={"P17": [17, 18]}, **options)

    assert (done.answer, done.receipt, done.stage, done.reads) == (None, None, "review_unavailable", ["P17"])


def test_call_beyond_an_explicit_grant_closes_the_review():
    statuses = []

    def script(session):
        tools = session.connect()
        _, _, call = session.ask([USER], tools)
        statuses.append(session.call_tool(call)[0])
        # The refused turn never hands the host a second call to run. What the
        # closed review refuses afterwards leaves the first stage in place.
        statuses.append(session.ask([USER, *_round("P17")], tools)[0])
        statuses.append(session.rpc("tools/call", {"name": SERVED_TOOL, "arguments": {"page": "P33"}})[0])
        statuses.append(session.rpc("resources/list")[0])
        statuses.append(session.rpc("server/discover")[0])
        statuses.append(session.send("/mcp", {"jsonrpc": "2.0", "method": "server/discover"})[0])
        return ""

    done = _review([asks("P17"), asks("P33", "call_2")], script, tool_budget=1)

    assert statuses == [200, 409, 409, 409, 409, 409]
    assert (done.answer, done.receipt, done.stage) == (None, None, "tool_budget_exceeded")
    assert (done.reads, len(done.seen)) == (["P17"], 2)


@pytest.mark.parametrize("budget", [1, 2])
def test_repeated_mcp_read_of_one_call_is_refused_under_any_budget(budget):
    statuses = []

    def script(session):
        tools = session.connect()
        _, _, call = session.ask([USER], tools)
        statuses.extend(session.call_tool(call)[0] for _ in range(2))
        statuses.append(session.ask([USER, *_round("P17")], tools)[0])
        return json.dumps(ANSWER)

    done = _review([asks("P17"), says(ANSWER)], script, tool_budget=budget)

    assert statuses == [200, 409, 409]
    assert (done.answer, done.receipt, done.stage) == (None, None, "review_unavailable")
    assert (done.reads, len(done.seen)) == (["P17"], 1)


def test_domain_budget_of_two_allows_two_reads_and_refuses_a_third():
    done = _review([asks("P17"), asks("P33", "call_2"), says(ANSWER)], tool_budget=2)

    assert (done.answer, done.reads) == (ANSWER, ["P17", "P33"])
    assert done.seen[2] == _sent(_native_request([USER, *_round("P17"), *_round("P33", "call_2")]))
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
    # The version probe is expected before the handshake only.
    {"jsonrpc": "2.0", "id": 9, "method": "server/discover"},
    {"jsonrpc": "2.0", "method": "server/discover"},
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
    assert (done.answer, done.stage, done.seen) == (None, "review_unavailable", [])


def test_tool_name_outside_the_registered_names_fails_the_review():
    done = _review([asks("P17", name="mcp__fundstrace__read_other_source"), says(ANSWER)])

    assert (done.answer, done.receipt, done.stage) == (None, None, "native_stream_rejected")
    assert done.reads == []


def test_mcp_call_without_a_matching_open_call_is_refused_without_reading():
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
    assert [done.stage for done in (early, swapped, unanswerable)] == [
        "review_unavailable", "review_unavailable", "mcp_request_unregistered"]


def test_mcp_read_is_served_up_to_the_size_limit_and_refused_above_it():
    limit = 64 * 1024
    fits = Source(rows=_rows_for_witness_of(limit))

    done = _review([asks("P17"), says(ANSWER)], source=fits)

    assert len(_witness_text("P17", fits.rows).encode()) == limit
    assert (done.answer, done.reads) == (ANSWER, ["P17"])
    assert done.receipt["witness"]["result_sha256"] == _digest(_witness_text("P17", fits.rows))

    over = _review([asks("P17"), says(ANSWER)], source=Source(rows=_rows_for_witness_of(limit + 1)))

    assert (over.answer, over.receipt, over.stage) == (None, None, "review_unavailable")
    assert (over.reads, len(over.seen)) == (["P17"], 1)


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


@pytest.mark.parametrize("revoke_at", ["read", "tokenize"])
def test_revoked_witness_never_returns_to_the_host_or_a_later_model_turn(monkeypatch, revoke_at):
    active, statuses = True, []
    request = OfficialReviewProvider._request

    class Revoked(Source):
        def read(self, page):
            nonlocal active
            answer = super().read(page)
            if revoke_at == "read":
                active = False
            return answer

    def tokenized(self, tag, route, payload, **options):
        nonlocal active
        answer = request(self, tag, route, payload, **options)
        if revoke_at == "tokenize" and route == "/tokenize" and "original_cells" in payload["content"]:
            active = False
        return answer

    def fresh():
        if not active:
            raise models.ProviderError("synthetic source revoked")

    def script(session):
        _, _, call = session.ask([USER], session.connect())
        statuses.append(session.call_tool(call)[0])
        return ""

    monkeypatch.setattr(OfficialReviewProvider, "_request", tokenized)
    done = _review([asks("P17")], script, source=Revoked(), fresh=fresh, window=16384)
    assert (done.answer, done.receipt, done.reads, statuses) == (None, None, ["P17"], [409])
    assert len(done.seen) == 1
    assert len(done.seen.tokenized) == (1 if revoke_at == "read" else 2)


def test_version_probe_before_the_handshake_is_answered_without_failing_the_review():
    seen = {}

    def script(session):
        seen["probe"] = session.rpc("server/discover", {"supportedVersions": ["2026-01-01"]})
        seen["initialize"] = session.rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                                        "clientInfo": {"name": "synthetic-host", "version": "0"}})
        seen["initialized"] = session.notify("notifications/initialized")
        seen["stream"] = session.send("/mcp", method="GET")
        seen["ping"] = session.rpc("ping")
        seen["tools"] = session.rpc("tools/list")
        tools = [{"type": "function", "function": {"name": TOOL, "description": DESCRIPTION,
                                                   "parameters": _schema(OFFERS)}}]
        text = session.ask([USER], tools)[1]
        seen["end"] = session.send("/mcp", method="DELETE")
        return text

    done = _review([says(ANSWER)], script)

    assert seen["probe"] == (200, {"jsonrpc": "2.0", "id": 1, "error": {"code": -32601, "message": "Method not found"}})
    assert seen["initialize"] == (200, {"jsonrpc": "2.0", "id": 2, "result": {
        "protocolVersion": "2025-11-25", "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "fundstrace", "version": "1"}}})
    assert seen["initialized"] == (202, b"")
    assert seen["stream"] == seen["end"] == (405, b"")
    assert seen["ping"] == (200, {"jsonrpc": "2.0", "id": 3, "result": {}})
    assert seen["tools"] == (200, {"jsonrpc": "2.0", "id": 4, "result": {"tools": [{
        "name": SERVED_TOOL, "description": DESCRIPTION, "inputSchema": _schema(OFFERS)}]}})
    assert (done.answer, done.stage) == (ANSWER, "terminal_matched")
    assert done.receipt["mcp_methods"] == {
        "server/discover": 1, "initialize": 1, "notifications/initialized": 1, "ping": 1, "tools/list": 1}
    # The fallback is on record: a probe without a version envelope, then the handshake.
    assert done.receipt["mcp_versions"] == [
        {"method": "server/discover", "offered": None, "error": -32601},
        {"method": "initialize", "asked": "2025-11-25", "answered": "2025-11-25"}]


@pytest.mark.parametrize("asked", ["2024-11-05", "2025-11-25", "2026-01-01"])
def test_second_handshake_is_refused_and_cannot_change_the_settled_revision(asked):
    # There is no renegotiation within a session. A second initialize, even one
    # naming the settled revision in its header, fails the review.
    replies = []

    def script(session):
        tools = session.connect()
        replies.append(session.rpc("initialize", {"protocolVersion": asked, "capabilities": {},
                                                  "clientInfo": {"name": "synthetic-host", "version": "0"}})[0])
        # Nothing is served afterwards, with or without a header.
        replies.append(session.send("/mcp", {"jsonrpc": "2.0", "id": 9, "method": "tools/list"}, version=None)[0])
        return session.review(tools)

    done = _review([asks("P17"), says(ANSWER)], script)

    assert replies == [409, 409]
    assert (done.answer, done.receipt, done.stage, done.reads) == (None, None, "mcp_request_unregistered", [])


@pytest.mark.parametrize("message", [
    {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": SERVED_TOOL, "arguments": {"page": "P17"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
], ids=["tools_list", "tools_call", "initialized_notice"])
def test_mcp_request_before_the_handshake_is_refused(message):
    replies = []

    def script(session):
        replies.append(session.send("/mcp", message)[0])
        # The failed review serves nothing more, the handshake included.
        replies.append(session.send("/mcp", {"jsonrpc": "2.0", "id": 2, "method": "server/discover"})[0])
        return ""

    done = _review([asks("P17"), says(ANSWER)], script)

    assert replies == [409, 409]
    assert (done.answer, done.receipt, done.stage, done.reads, done.seen) == (
        None, None, "mcp_request_unregistered", [], [])


def test_review_that_never_handshakes_cannot_read_over_mcp():
    # The reviewer's sequence: no probe, no initialize, then a listing and a read
    # without any version header.
    statuses = []

    def script(session):
        statuses.append(session.send("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})[0])
        tools = [{"type": "function", "function": {"name": TOOL, "description": DESCRIPTION,
                                                   "parameters": _schema(OFFERS)}}]
        statuses.append(session.ask([USER], tools)[0])
        statuses.append(session.rpc("tools/call", {"name": SERVED_TOOL, "arguments": {"page": "P17"}})[0])
        return ""

    done = _review([asks("P17"), says(ANSWER)], script)

    assert statuses == [409, 409, 409]
    assert (done.answer, done.receipt, done.stage, done.reads) == (None, None, "mcp_request_unregistered", [])
    assert "mcp_versions" not in (done.receipt or {})


def test_probe_and_ping_are_served_before_the_handshake():
    replies = []

    def script(session):
        replies.append(session.rpc("ping")[0])
        replies.append(session.rpc("server/discover", PROBE)[1]["error"]["code"])
        return session.review()

    done = _review([says(ANSWER)], script)

    assert replies == [200, -32601]
    assert (done.answer, done.stage) == (ANSWER, "terminal_matched")


def test_handshake_asking_the_probe_only_revision_lands_on_a_listed_revision_and_is_recorded():
    # 2026-07-28 has no initialize handshake. A client that asks for it there is
    # offered the latest listed revision, as for any version outside the list.
    answered = []

    def script(session):
        assert session.rpc("server/discover", PROBE)[1]["error"]["code"] == -32601
        answered.append(session.rpc("initialize", {"protocolVersion": "2026-07-28", "capabilities": {},
                                                   "clientInfo": {"name": "synthetic-host", "version": "0"}}))
        assert session.notify("notifications/initialized") == (202, b"")
        return session.review(session.connect_tools())

    done = _review([says(ANSWER)], script)

    assert answered[0][1]["result"]["protocolVersion"] == "2025-11-25"
    assert (done.answer, done.stage) == (ANSWER, "terminal_matched")
    assert done.receipt["mcp_versions"] == [
        LANDING[0], {"method": "initialize", "asked": "2026-07-28", "answered": "2025-11-25"}]


VERSION_REJECTED = (400, {"jsonrpc": "2.0", "error": {
    "code": -32000, "message": "Bad Request: Unsupported protocol version"}, "id": None})


def test_mcp_requests_after_the_handshake_carry_the_settled_revision():
    headers = []

    def script(session):
        tools = session.connect()
        headers.append(session.version)
        return session.review(tools)

    done = _review([asks("P17"), says(ANSWER)], script)

    assert headers == ["2025-11-25"]
    assert (done.answer, done.stage, done.reads) == (ANSWER, "terminal_matched", ["P17"])


@pytest.mark.parametrize("version", [
    None, "2025-06-18", "2026-07-28", "", "2025-11-25,2025-11-25", "2025-11-25 2025-11-25", "2025-11-2",
], ids=["absent", "listed_other", "probe_revision", "empty", "repeated", "doubled", "truncated"])
@pytest.mark.parametrize("method", ["notifications/initialized", "tools/list", "ping", "tools/call"])
def test_mcp_request_without_the_settled_revision_header_gets_400_and_fails_the_review(version, method):
    replies = []

    def script(session):
        assert session.rpc("server/discover", PROBE)[0] == 200
        assert session.rpc("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                          "clientInfo": {"name": "synthetic-host", "version": "0"}})[0] == 200
        message = {"jsonrpc": "2.0", "method": method}
        if method != "notifications/initialized":
            message["id"] = 9
        if method == "tools/call":
            message["params"] = {"name": SERVED_TOOL, "arguments": {"page": "P17"}}
        status, body = session.send("/mcp", message, version=version)
        replies.append((status, json.loads(body)))
        # The failed review serves nothing more, whatever the header.
        replies.append(session.send("/mcp", {"jsonrpc": "2.0", "id": 10, "method": "ping"}))
        return ""

    done = _review([says(ANSWER)], script)

    assert replies == [VERSION_REJECTED, REFUSED]
    assert (done.answer, done.receipt, done.stage, done.seen) == (
        None, None, "mcp_protocol_version_rejected", [])


@pytest.mark.parametrize("version", ["2025-11-25 ", " 2025-11-25", "\t2025-11-25\t", "  2025-11-25  "],
                         ids=["trailing", "leading", "tabs", "both"])
def test_whitespace_around_the_header_value_is_not_part_of_it(version):
    # RFC 9110 field values exclude the optional whitespace around them.
    replies = []

    def script(session):
        tools = session.connect()
        replies.append(session.send("/mcp", {"jsonrpc": "2.0", "id": 9, "method": "ping"}, version=version)[0])
        return session.review(tools)

    done = _review([says(ANSWER)], script)

    assert replies == [200]
    assert (done.answer, done.stage) == (ANSWER, "terminal_matched")


@pytest.mark.parametrize("body", [b"{not json", b"\xff\xfe\x00", b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]'],
                         ids=["broken_json", "not_utf8", "batch"])
def test_bad_header_is_reported_before_the_body_is_read(body):
    replies = []

    def script(session):
        session.connect()
        conn = HTTPConnection("127.0.0.1", session.port, timeout=10)
        try:
            conn.request("POST", "/mcp", body, {"Content-Type": "application/json",
                                                "Authorization": "Bearer " + session.key,
                                                "MCP-Protocol-Version": "2025-06-18"})
            response = conn.getresponse()
            replies.append((response.status, json.loads(response.read())))
        finally:
            conn.close()
        return ""

    done = _review([], script)

    assert replies == [VERSION_REJECTED]
    assert done.stage == "mcp_protocol_version_rejected"


def test_two_header_lines_are_not_the_settled_revision():
    replies = []

    def script(session):
        session.connect()
        conn = HTTPConnection("127.0.0.1", session.port, timeout=10)
        try:
            conn.putrequest("POST", "/mcp")
            body = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}).encode()
            for name, value in (("Content-Type", "application/json"), ("Authorization", "Bearer " + session.key),
                                ("MCP-Protocol-Version", "2025-11-25"), ("MCP-Protocol-Version", "2025-11-25"),
                                ("Content-Length", str(len(body)))):
                conn.putheader(name, value)
            conn.endheaders(body)
            response = conn.getresponse()
            replies.append((response.status, json.loads(response.read())))
        finally:
            conn.close()
        return ""

    done = _review([], script)

    assert replies == [VERSION_REJECTED]
    assert done.stage == "mcp_protocol_version_rejected"


@pytest.mark.parametrize("version, served", [(None, True), ("2025-03-26", True), ("2025-11-25", False)])
def test_header_is_optional_only_for_revisions_that_predate_it(version, served):
    # MCP-Protocol-Version arrived in 2025-06-18. A handshake that settles on an
    # earlier revision may omit it, but a header it does send must match.
    replies = []

    def script(session):
        assert session.rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                          "clientInfo": {"name": "synthetic-host", "version": "0"}})[0] == 200
        assert session.version == "2025-03-26"
        replies.append(session.send("/mcp", {"jsonrpc": "2.0", "id": 9, "method": "tools/list"}, version=version)[0])
        if not served:
            return ""
        tools = [{"type": "function", "function": {"name": TOOL, "description": DESCRIPTION,
                                                   "parameters": _schema(OFFERS)}}]
        return session.review(tools)

    done = _review([says(ANSWER)] if served else [], script)

    assert replies == [200 if served else 400]
    assert done.stage == ("terminal_matched" if served else "mcp_protocol_version_rejected")


def test_version_probe_header_before_the_handshake_is_not_checked():
    def script(session):
        assert session.rpc("server/discover", PROBE, version="2026-07-28")[1]["error"]["code"] == -32601
        return session.review()

    done = _review([says(ANSWER)], script)

    assert (done.answer, done.stage) == (ANSWER, "terminal_matched")
    # The script's own probe, then the stand-in host's probe and handshake.
    assert done.receipt["mcp_versions"] == [LANDING[0], *LANDING]


@pytest.mark.parametrize("asked, answered", [
    ("2025-11-25", "2025-11-25"), ("2025-06-18", "2025-06-18"), ("2025-03-26", "2025-03-26"),
    ("2024-11-05", "2024-11-05"), ("2024-10-07", "2025-11-25"), ("2026-01-01", "2025-11-25"),
    ("2026-07-28", "2025-11-25"), ("9999-12-31", "2025-11-25"),
])
def test_handshake_echoes_a_listed_revision_and_answers_any_other_with_the_latest(asked, answered):
    replies = []

    def script(session):
        replies.append(session.rpc("initialize", {"protocolVersion": asked, "capabilities": {},
                                                  "clientInfo": {"name": "synthetic-host", "version": "0"}}))
        return ""

    done = _review([], script)

    assert replies[0][1]["result"]["protocolVersion"] == answered
    assert done.stage == "review_unavailable" and done.seen == []


@pytest.mark.parametrize("params", [
    {}, {"protocolVersion": None}, {"protocolVersion": 20251125}, {"protocolVersion": ["2025-11-25"]},
    {"protocolVersion": "latest"}, {"protocolVersion": "2025-11-25 "}, {"protocolVersion": "２０２５-11-25"},
    {"protocolVersion": "2025-11-25" * 40},
])
def test_handshake_without_a_dated_protocol_version_is_refused(params):
    refused = []

    def script(session):
        session.rpc("server/discover", PROBE)
        refused.append(session.send("/mcp", {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": params}))
        # Nothing is served after the refusal.
        refused.append(session.send("/mcp", {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}))
        return ""

    done = _review([says(ANSWER)], script)

    assert refused == [REFUSED, REFUSED]
    assert (done.answer, done.receipt, done.stage, done.seen) == (None, None, "review_unavailable", [])


@pytest.mark.parametrize("method", ["ping", "tools/list", "server/discover"])
def test_nothing_is_served_after_the_answer(method):
    statuses = []

    def script(session):
        text = session.review()
        statuses.append(session.rpc(method)[0])
        return text

    done = _review([says(ANSWER)], script)

    assert statuses == [409]
    assert (done.answer, done.receipt, done.stage) == (None, None, "review_unavailable")


def test_get_and_delete_without_the_key_get_405_and_leave_the_review_alone():
    answered = []

    def script(session):
        for method in ("GET", "DELETE"):
            answered.append(session.send("/mcp", method=method, authorization=None))
            answered.append(session.send("/v1/chat/completions", method=method, authorization="Bearer " + "0" * 48))
        return session.review()

    done = _review([says(ANSWER)], script)

    assert answered == [(405, b"")] * 4
    assert (done.answer, done.stage) == (ANSWER, "terminal_matched")
    assert done.receipt["mcp_methods"] == {
        "server/discover": 1, "initialize": 1, "notifications/initialized": 1, "tools/list": 1}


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
    assert (done.answer, done.reads, done.seen) == (ANSWER, [], [_sent(_native_request([USER]))])
    assert done.receipt["mcp_methods"]["tools/list"] == 1


def test_refusal_does_not_wait_for_the_body_or_consume_the_authorized_review():
    def script(session):
        # A client can wait for the status before sending a body. The
        # transport must finish the refusal independently of the review.
        conn = HTTPConnection("127.0.0.1", session.port, timeout=5)
        try:
            conn.putrequest("POST", "/mcp")
            conn.putheader("Content-Length", "64")
            conn.endheaders()
            response = conn.getresponse()
            assert (response.status, response.read()) == REFUSED
            return session.review()
        finally:
            conn.close()

    done = _review([says(ANSWER)], script)
    assert (done.answer, done.reads, done.seen) == (ANSWER, [], [_sent(_native_request([USER]))])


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
    assert done.seen == [_sent(_native_request([USER], name=PLUGIN_TOOL)),
                         _sent(_native_request([USER, *_round("P17", name=PLUGIN_TOOL)], name=PLUGIN_TOOL))]
    assert done.receipt["witness"] == {
        "tool": PLUGIN_TOOL, "page": "P17", "call_id_sha256": _digest("call_1"),
        "result_sha256": _digest(_witness_text("P17")), "headers": 2, "data_cells": 3,
        "source_sha256": "b" * 64, "revision_sha256": _digest("synthetic-revision-1")}
    assert "mcp_methods" not in done.receipt

    twice = _review([asks("P17", name=PLUGIN_TOOL), asks("P33", "call_2", PLUGIN_TOOL)], _plugin_review,
                    tool_budget=1)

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
        session.connect()
        tools = _native_request([], name=PLUGIN_TOOL)["tools"]
        statuses.append(session.call_tool(session.ask([USER], tools)[2])[0])
        return ""

    crossed = [_review([asks("P17"), says(ANSWER)], mcp_name_over_plugin_endpoint),
               _review([asks("P17", name=PLUGIN_TOOL), says(ANSWER)], plugin_name_over_mcp)]

    assert statuses == [409]
    assert [(done.answer, done.stage, done.reads) for done in crossed] == [(None, "review_unavailable", [])] * 2


@pytest.mark.parametrize("offered, called", [(PLUGIN_TOOL, TOOL), (TOOL, PLUGIN_TOOL)])
def test_tool_call_under_the_registered_name_not_offered_is_a_rejected_stream(offered, called):
    statuses = []

    def script(session):
        statuses.append(session.ask([USER], _native_request([], name=offered)["tools"])[0])
        return ""

    done = _review([asks("P17", name=called)], script)

    assert statuses == [409]
    assert (done.answer, done.stage, done.reads) == (None, "native_stream_rejected", [])


@pytest.mark.parametrize("name", [TOOL, PLUGIN_TOOL])
def test_tool_call_in_a_review_that_offers_no_tool_stays_review_unavailable(name):
    done = _review([asks("P17", name=name)], lambda session: session.review([]), offers={})

    assert (done.answer, done.stage, done.reads) == (None, "review_unavailable", [])
    assert done.seen == [_sent(_native_request([USER], pages=()))]


def _responses_review(session, name):
    """The stand-in host on the Responses protocol. Each tool name reads over its own transport."""
    tools = _responses_request([], name=name)["tools"]
    if name == TOOL:
        tools = [{"type": "function", **tool["function"]} for tool in session.connect()]
    turns = [RESPONSES_USER]
    while True:
        status, body = session.send("/v1/responses", {**_responses_request(turns), "tools": tools})
        if status != 200:
            return ""
        frames = [json.loads(line[6:]) for line in body.decode().splitlines() if line.startswith("data: ")]
        item = frames[-1]["response"]["output"][0]
        if item["type"] == "message":
            return item["content"][0]["text"]
        page = json.loads(item["arguments"])["page"]
        if name == TOOL:
            status, text = session.call_tool((item["call_id"], item["name"], {"page": page}))
        else:
            status, text = session.send("/read_source_witness", {
                "page": page, "tool_call_id": item["call_id"] + "|" + item["id"]})
            text = text.decode()
        if status != 200:
            return ""
        turns = turns + [{"type": "function_call", "id": item["id"], "call_id": item["call_id"],
                          "name": item["name"], "arguments": _compact({"page": page})},
                         {"type": "function_call_output", "call_id": item["call_id"], "output": text}]


@pytest.mark.parametrize("name, pages", [(PLUGIN_TOOL, ["P17"]), (TOOL, ["P17"]), (TOOL, ["P17", "P33"])])
def test_responses_protocol_reads_through_the_gate(name, pages):
    replies = [requests_page(page, number, name) for number, page in enumerate(pages, 1)]
    rounds = [turn for number, page in enumerate(pages, 1) for turn in _responses_round(page, number, name)]

    done = _review([*replies, responds(ANSWER)], lambda session: _responses_review(session, name),
                   protocol=wire.RESPONSES, tool_budget=len(pages))

    assert (done.answer, done.stage, done.reads) == (ANSWER, "terminal_matched", pages)
    assert done.seen[0] == _sent(_responses_request([RESPONSES_USER], name=name))
    assert done.seen[-1] == _sent(_responses_request([RESPONSES_USER, *rounds], name=name))
    assert (done.receipt["protocol"], done.receipt["tool_count"], done.receipt["tool_budget"]) == (
        "openai-responses", len(pages), len(pages))
    read = done.receipt.get("witnesses", [done.receipt["witness"]])
    assert [(item["tool"], item["page"], item.get("mcp_method")) for item in read] == [
        (name, page, "tools/call" if name == TOOL else None) for page in pages]
    assert read[0]["call_id_sha256"] == _digest("call_1")
    assert ("mcp_methods" in done.receipt) == (name == TOOL)


def test_responses_follow_up_names_the_mcp_tool():
    call = wire.WitnessCall("call_1", "P17", "fc_1", name=TOOL)
    tool = {"type": "function", "name": TOOL, "description": DESCRIPTION, "parameters": _schema(["P17"])}
    payload = {"model": MODEL, "stream": True, "store": False, "max_output_tokens": 256, "tools": [tool],
               "input": [{"role": "user", "content": [{"type": "input_text", "text": PROMPT}]},
                         {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": TOOL,
                          "arguments": '{"page":"P17"}'},
                         {"type": "function_call_output", "call_id": "call_1", "output": "{}"}]}

    assert wire.approved_request(payload, wire.RESPONSES, PROMPT, ["P17"], call, "{}", tool=TOOL) is not None
    assert wire.approved_request({**payload, "tools": [{**tool, "name": "read_other_source"}]},
                                 wire.RESPONSES, PROMPT, ["P17"], call, "{}", tool=TOOL) is None
    assert wire.approved_request(payload, wire.RESPONSES, PROMPT, ["P17"], call, "{}", tool=PLUGIN_TOOL) is None
    # The tool name is never implied.
    with pytest.raises(TypeError):
        wire.approved_request(payload, wire.RESPONSES, PROMPT, ["P17"], call, "{}")
    with pytest.raises(TypeError):
        wire.WitnessCall("call_1", "P17", "fc_1")


IMAGE_QUESTION = "合成：读出该原格的可见内容。"
IMAGE_USER = {"role": "user", "content": [{"type": "text", "text": IMAGE_QUESTION}]}
IMAGE_TOOL = {"type": "function", "function": {"name": PLUGIN_TOOL, "description": pdf_cell_review.DESCRIPTION,
                                               "parameters": _schema(["P1"])}}
PNG = b"synthetic-png-bytes"


def _image_request(turns, tools):
    return {**_native_request(turns, pages=()), "tools": tools}


def _image_review(replies, script, *, active=lambda: True):
    """One image review through the product's approved-cell entry, which sets its read grant."""
    with _model(replies) as (port, seen):
        provider = pdf_cell_review.PixelProvider({MODEL: ("127.0.0.1", port)}, Host(script, IMAGE_QUESTION),
                                                 wire.CHAT, "e" * 48)
        scope = SimpleNamespace(case="7", source="a" * 32, question=IMAGE_QUESTION, pixel_hash="f" * 64,
                                pixels=lambda label: (PNG, (40, 12)), fresh=lambda: None,
                                claim_once=lambda directory: None)
        cell = pdf_cell_review.ApprovedCell(scope, lambda: provider, None, active)
        try:
            answer = cell.observe("7", "a" * 32)["proposal"]
        except ServiceError:
            answer = None
    return answer, provider, seen


def test_image_review_keeps_the_plugin_tool_and_lists_nothing_over_mcp():
    encoded, digest = b64encode(PNG).decode(), sha256(PNG).hexdigest()
    listed = []

    def script(session):
        listed.append(session.connect())
        assert session.send("/v1/chat/completions", _image_request([IMAGE_USER], [IMAGE_TOOL]))[0] == 200
        status, body = session.send("/read_source_witness", {"page": "P1", "tool_call_id": "call_1"})
        assert (status, json.loads(body)) == (200, {"page": "P1", "width": 40, "height": 12, "sha256": digest,
                                                   "png": encoded})
        note = (f"Image sha256:{digest}; request preview 40x12px. "
                "It may be resized or re-encoded; source dimensions, format, and byte size may differ.")
        turns = [IMAGE_USER,
                 {"role": "assistant", "content": None, "tool_calls": [{
                     "id": "call_1", "type": "function",
                     "function": {"name": PLUGIN_TOOL, "arguments": '{"page":"P1"}'}}]},
                 {"role": "tool", "content": note, "tool_call_id": "call_1"},
                 {"role": "user", "content": [{"type": "text", "text": "Attached image(s) from tool result:"},
                                              {"type": "image_url", "image_url": {
                                                  "url": "data:image/png;base64," + encoded}}]}]
        assert session.send("/v1/chat/completions", _image_request(turns, []))[0] == 200
        return json.dumps({"reading": "合成读数"})

    answer, provider, seen = _image_review([asks("P1", name=PLUGIN_TOOL), says({"reading": "合成读数"})], script)

    assert (answer, listed, len(seen)) == ({"reading": "合成读数"}, [[]], 2)
    assert (provider.official_review_receipt["tool_count"], provider.official_review_receipt["tool_budget"]) == (1, 1)
    assert provider.official_review_receipt["witness"]["png_sha256"] == digest
    assert "tool" not in provider.official_review_receipt["witness"]


def test_image_review_refuses_a_read_over_mcp():
    statuses = []

    def script(session):
        session.connect()
        statuses.append(session.send("/v1/chat/completions", _image_request([IMAGE_USER], [IMAGE_TOOL]))[0])
        statuses.append(session.rpc("tools/call", {"name": SERVED_TOOL, "arguments": {"page": "P1"}})[0])
        return ""

    answer, provider, seen = _image_review([asks("P1", name=PLUGIN_TOOL)], script)

    assert statuses == [200, 409]
    assert (answer, provider.official_review_receipt, provider.last_review_stage) == (
        None, None, "mcp_request_unregistered")


def test_image_revoked_during_encoding_does_not_reach_the_host(monkeypatch):
    active, replies = True, []

    def encode(raw):
        nonlocal active
        active = False
        return b64encode(raw)

    def script(session):
        assert session.send("/v1/chat/completions", _image_request([IMAGE_USER], [IMAGE_TOOL]))[0] == 200
        replies.append(session.send("/read_source_witness", {"page": "P1", "tool_call_id": "call_1"}))
        return ""

    monkeypatch.setattr(pdf_cell_review, "b64encode", encode)
    answer, provider, seen = _image_review([asks("P1", name=PLUGIN_TOOL)], script, active=lambda: active)
    assert replies == [REFUSED] and len(seen) == 1
    assert answer is provider.official_review_receipt is None


def test_image_review_grants_one_read_and_refuses_a_second():
    encoded, digest = b64encode(PNG).decode(), sha256(PNG).hexdigest()
    statuses = []

    def script(session):
        statuses.append(session.send("/v1/chat/completions", _image_request([IMAGE_USER], [IMAGE_TOOL]))[0])
        statuses.append(session.send("/read_source_witness", {"page": "P1", "tool_call_id": "call_1"})[0])
        note = (f"Image sha256:{digest}; request preview 40x12px. "
                "It may be resized or re-encoded; source dimensions, format, and byte size may differ.")
        turns = [IMAGE_USER,
                 {"role": "assistant", "content": None, "tool_calls": [{
                     "id": "call_1", "type": "function",
                     "function": {"name": PLUGIN_TOOL, "arguments": '{"page":"P1"}'}}]},
                 {"role": "tool", "content": note, "tool_call_id": "call_1"},
                 {"role": "user", "content": [{"type": "text", "text": "Attached image(s) from tool result:"},
                                              {"type": "image_url", "image_url": {
                                                  "url": "data:image/png;base64," + encoded}}]}]
        statuses.append(session.send("/v1/chat/completions", _image_request(turns, []))[0])
        return ""

    answer, provider, seen = _image_review([asks("P1", name=PLUGIN_TOOL), asks("P1", "call_2", PLUGIN_TOOL)], script)

    assert statuses == [200, 200, 409]
    assert (answer, provider.official_review_receipt, provider.last_review_stage) == (
        None, None, "tool_budget_exceeded")
    assert len(seen) == 2


SUFFIX = "\n请按上面字段原样给一个JSON对象。"
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["account_column"],
          "properties": {"account_column": {"enum": ["C17", "C18"]}}}


def _completion(replies, script, **options):
    """A review entered the way the three domains enter it: no source binding of its own."""
    counted = []
    with _model(replies) as (port, seen):
        provider = OfficialReviewProvider({MODEL: ("127.0.0.1", port)}, Host(script, PROMPT + SUFFIX), wire.CHAT)
        try:
            answer = provider._completion(PROMPT, SCHEMA, on_generation=lambda: counted.append(1), **options)
        except models.ProviderError:
            answer = None
    return SimpleNamespace(answer=answer, counted=counted, stage=provider.last_review_stage, seen=seen)


def _plain(session):
    session.connect()
    return session.ask([{"role": "user", "content": [{"type": "text", "text": PROMPT + SUFFIX}]}], None)[1] or ""


def test_domain_review_needs_no_source_check_and_reports_one_generation():
    done = _completion([says(ANSWER)], _plain)

    assert (done.answer, done.stage, done.counted) == (ANSWER, "terminal_matched", [1])


def test_generation_is_not_reported_when_the_host_returns_other_text():
    done = _completion([says(ANSWER)], lambda session: _plain(session) and json.dumps({"account_column": "C18"}))

    assert (done.answer, done.stage, done.counted) == (None, "host_terminal_mismatch", [])


ONE_PAGE = {"P1": [17, 18]}


def _client_estimate(rows, reads=1):
    """What the host's model client counts for a one-page review at 3.5 characters a token:
    the prompt, the tool definition, and each call with its page."""
    call = TOOL + _compact({"page": "P1"})
    tool = _compact([{"name": TOOL, "description": DESCRIPTION, "parameters": _schema(ONE_PAGE)}])
    page = _witness_text("P1", rows)
    return sum(-(-len(text) * 2 // 7) for text in (PROMPT, tool, *[call, page] * reads))


def _rows_for_estimate_of(total):
    rows = _rows_for_witness_of(len(_witness_text("P1", {"R2": {"C17": ["text", ""]}}).encode()))
    spare = (total - _client_estimate(rows)) * 7 // 2
    rows = {"R2": {"C17": ["text", "x" * spare]}}
    while _client_estimate(rows) < total:
        rows["R2"]["C17"][1] += "x"
    assert _client_estimate(rows) == total
    return rows


@pytest.mark.parametrize("over", [0, 1])
def test_page_is_sized_by_the_estimate_of_the_hosts_model_client(over):
    limit = 16384 - 256 - 4096
    done = _review([asks("P1"), says(ANSWER)], source=Source(_rows_for_estimate_of(limit + over)), offers=ONE_PAGE,
                   window=16384, tokens_per_character=0.1)

    if over:
        assert (done.answer, done.receipt, done.stage) == (None, None, "witness_over_budget")
        assert len(done.seen) == 1
    else:
        assert (done.answer, done.stage) == (ANSWER, "terminal_matched")
        # The model server counted the prompt, the call and the page as the gate wrote them.
        page = _witness_text("P1", _rows_for_estimate_of(limit))
        assert done.seen.tokenized == [PROMPT, "\n".join([PROMPT, TOOL + _compact({"page": "P1"}), page])]


def test_page_beyond_the_models_own_context_is_refused_before_the_model_reads_it():
    done = _review([asks("P1"), says(ANSWER)], source=Source(_rows_for_witness_of(17000)), offers=ONE_PAGE,
                   window=16384, tokens_per_character=1.0)

    assert (done.answer, done.receipt, done.stage) == (None, None, "witness_over_budget")
    assert len(done.seen) == 1


def test_prompt_the_review_cannot_carry_never_reaches_the_host():
    started = []

    def script(session):
        started.append(1)
        return Session.review(session)

    done = _review([says(ANSWER)], script, offers={}, window=16384, tokens_per_character=900.0)

    assert (done.answer, done.receipt, done.stage, started, list(done.seen)) == (
        None, None, "prompt_over_budget", [], [])


def test_host_without_a_declared_window_keeps_only_the_page_size_limit():
    done = _review([asks("P1"), says(ANSWER)], source=Source(_rows_for_witness_of(60000)), offers=ONE_PAGE)

    assert (done.answer, done.stage, done.seen.tokenized) == (ANSWER, "terminal_matched", [])


def test_review_of_a_bound_source_is_refused_without_its_freshness_check():
    with _model([says(ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({MODEL: ("127.0.0.1", port)}, Host(Session.review), wire.CHAT)
        with pytest.raises(ValueError):
            provider.review_counterparty(PROMPT, {}, None, None, BINDING)
        with pytest.raises(ValueError):
            provider.review_counterparty(PROMPT, ONE_PAGE, Source().read, None, BINDING)
    assert list(seen) == []


def test_receipt_carries_what_the_host_says_isolated_the_run():
    with _model([says(ANSWER)]) as (port, _seen):
        review_host = Host(Session.review)
        review_host.facts = {"isolation": "synthetic"}
        provider = OfficialReviewProvider({MODEL: ("127.0.0.1", port)}, review_host, wire.CHAT)
        assert provider.review_counterparty(PROMPT, {}, None, lambda: None, None) == ANSWER
    assert provider.official_review_receipt["isolation"] == {"isolation": "synthetic"}


def test_stage_the_host_names_for_an_unfinished_review_is_kept():
    class Ended(models.ProviderError):
        stage = "review_interrupted"

    class Interrupted(Host):
        def run(self, *args, **kwargs):
            raise Ended("synthetic")

    with _model([]) as (port, _seen):
        provider = OfficialReviewProvider({MODEL: ("127.0.0.1", port)}, Interrupted(None), wire.CHAT)
        with pytest.raises(models.ProviderError):
            provider.review_counterparty(PROMPT, {}, None, lambda: None, None)
    assert provider.last_review_stage == "review_interrupted"


def test_nothing_reaches_the_model_server_before_the_source_is_found_current():
    def stale():
        raise models.ProviderError("source changed")

    done = _review([says(ANSWER)], offers=ONE_PAGE, fresh=stale, window=16384)

    assert (done.answer, done.receipt) == (None, None)
    assert (list(done.seen), done.seen.tokenized) == ([], [])


def test_expiry_during_preflight_is_an_interruption_before_any_model_request():
    with _model([says(ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({MODEL: ("127.0.0.1", port)}, Host(Session.review, context_window=16384),
                                          wire.CHAT)

        def expires():
            provider.deadline = monotonic() - 1

        with pytest.raises(models.ProviderError, match="deadline"):
            provider.review_counterparty(PROMPT, {}, None, expires, BINDING)
    assert provider.last_review_stage == "review_interrupted" and provider.official_review_receipt is None
    assert not seen and not seen.tokenized


@pytest.mark.parametrize("tokenize", [True, False])
def test_revocation_inside_connect_closes_the_socket_without_sending(monkeypatch, tokenize):
    active, actions = True, []

    class RevokingConnection(HTTPConnection):
        def connect(self):
            nonlocal active
            super().connect()
            active = False
            actions.append("connected")

        def request(self, *args, **kwargs):
            actions.append("sent")
            return super().request(*args, **kwargs)

        def close(self):
            if self.sock is not None:
                actions.append("closed")
            super().close()

    def fresh():
        if not active:
            raise models.ProviderError("synthetic source revoked")

    monkeypatch.setattr(models if tokenize else gateway, "HTTPConnection", RevokingConnection)
    done = _review([says(ANSWER)], offers={}, fresh=fresh, window=16384 if tokenize else None)
    assert actions == ["connected", "closed"]
    assert not done.seen and not done.seen.tokenized
    assert done.answer is done.receipt is None and done.stage != "terminal_matched"


def test_late_connection_cannot_use_the_next_reviews_grant_or_send_its_prompt(monkeypatch):
    connecting, release, closed = Event(), Event(), Event()
    sent, clients, statuses = [], [], []

    class SlowFirst(HTTPConnection):
        def connect(self):
            super().connect()
            self.old = not connecting.is_set()
            if self.old:
                connecting.set()
                release.wait(8)

        def request(self, *args, **kwargs):
            if not self.old:
                # The new session already owns its socket. Resume the abandoned
                # thread while that new socket is still in use.
                release.set()
                if not closed.wait(5):
                    raise OSError("synthetic stalled connection")
            sent.append("old" if self.old else "new")
            return super().request(*args, **kwargs)

        def close(self):
            super().close()
            if self.old:
                closed.set()

    def abandon(session):
        client = Thread(target=lambda: statuses.append(session.ask([USER], None)[0]), daemon=True)
        clients.append(client)
        client.start()
        assert connecting.wait(3)
        raise ReviewEnded("review_interrupted")

    monkeypatch.setattr(gateway, "HTTPConnection", SlowFirst)
    with _model([says(ANSWER), says(ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({MODEL: ("127.0.0.1", port)}, Host(abandon), wire.CHAT)
        try:
            with pytest.raises(ReviewEnded):
                provider.review_counterparty(PROMPT, {}, None, lambda: None, BINDING)
            assert provider.last_review_stage == "review_interrupted" and provider.official_review_receipt is None
            provider.host = Host(lambda session: session.review(prompt="SYN-new"), prompt="SYN-new")
            assert provider.review_counterparty("SYN-new", {}, None, lambda: None, BINDING) == ANSWER
        finally:
            release.set()
            for client in clients:
                client.join(5)
    assert closed.is_set() and sent == ["new"] and statuses == [409]
    assert [turn["messages"][0]["content"] for turn in seen] == ["SYN-new"]
    assert provider.official_review_receipt["source_prompt_sha256"] == _digest("SYN-new")


def test_non_thinking_reply_is_not_delivered_after_revocation(monkeypatch):
    active, replies = True, []

    class RevokedAfterSend(HTTPConnection):
        def getresponse(self):
            nonlocal active
            response = super().getresponse()
            active = False
            return response

    def fresh():
        if not active:
            raise models.ProviderError("synthetic source revoked")

    def script(session):
        replies.append(session.send("/v1/chat/completions", _native_request([USER], pages=())))
        return ""

    monkeypatch.setattr(gateway, "HTTPConnection", RevokedAfterSend)
    done = _review([says(ANSWER)], script, offers={}, fresh=fresh)
    assert replies == [REFUSED] and len(done.seen) == 1
    assert done.answer is done.receipt is None


@pytest.mark.parametrize("elapsed", [False, True])
@pytest.mark.parametrize("stage", ["review_interrupted", "review_isolation_unavailable"])
def test_interruption_uses_the_deadline_at_host_exit_before_gateway_cleanup(monkeypatch, elapsed, stage):
    from app.services.decisions import review

    clock = [100.0]
    monkeypatch.setattr(gateway, "monotonic", lambda: clock[0])
    monkeypatch.setattr(models, "monotonic", lambda: clock[0])
    monkeypatch.setattr(review, "monotonic", lambda: clock[0])
    shutdown = gateway.LoopbackHTTPServer.shutdown

    class Interrupted(Host):
        def run(self, material, **kwargs):
            clock[0] = kwargs["deadline"] - (0 if elapsed else 0.25)
            raise ReviewEnded(stage)

    def cleanup(server):
        clock[0] += 0.5
        shutdown(server)

    monkeypatch.setattr(gateway.LoopbackHTTPServer, "shutdown", cleanup)
    provider = OfficialReviewProvider({}, Interrupted(None), wire.CHAT)
    with pytest.raises(ReviewEnded) as failure:
        provider.review_counterparty(PROMPT, {}, None, lambda: None, None)
    assert clock[0] > provider.deadline and provider.last_review_stage == stage
    assert review.failure_reason(provider, failure.value) == ("review_timeout" if elapsed else stage)
    assert provider.last_review_deadline_reached is elapsed
    assert provider.official_review_receipt is None


def test_nothing_reaches_the_model_server_while_the_host_is_unavailable():
    class Away(Host):
        def available(self):
            return "review_isolation_unavailable"

    with _model([says(ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({MODEL: ("127.0.0.1", port)}, Away(Session.review, context_window=16384),
                                          wire.CHAT)
        with pytest.raises(models.ProviderError):
            provider.review_counterparty(PROMPT, {}, None, lambda: None, None)
    assert provider.last_review_stage == "review_isolation_unavailable"
    assert (list(seen), seen.tokenized) == ([], [])


def test_first_failure_the_gate_recorded_outlives_the_hosts_reason():
    class Ended(models.ProviderError):
        stage = "review_interrupted"

    class Interrupting(Host):
        def run(self, material, **kwargs):
            self.script(Session(kwargs["gate_port"], kwargs["client_key"]))
            raise Ended("synthetic")

    with _model([asks("P1"), asks("P1", "call_2"), says(ANSWER)]) as (port, _seen):
        provider = OfficialReviewProvider({MODEL: ("127.0.0.1", port)}, Interrupting(Session.review), wire.CHAT)
        with pytest.raises(models.ProviderError):
            provider.review_counterparty(PROMPT, ONE_PAGE, Source().read, lambda: None, BINDING, tool_budget=1)
    assert provider.last_review_stage == "tool_budget_exceeded"


def _late_review(replies, *, late, offers=ONE_PAGE, script=Session.review, **options):
    """A review whose host returns after (or before) the gate's deadline."""
    holder = {}

    class Late(Host):
        def run(self, material, **kwargs):
            done = super().run(material, **kwargs)
            if late:
                holder["provider"].deadline = monotonic() - 1
            return done

    source = Source()
    with _model(replies) as (port, _seen):
        provider = holder["provider"] = OfficialReviewProvider(
            {MODEL: ("127.0.0.1", port)}, Late(script), wire.CHAT)
        try:
            answer = provider.review_counterparty(PROMPT, offers, source.read if offers else None,
                                                  lambda: None, BINDING, **options)
        except models.ProviderError:
            answer = None
    return answer, provider.last_review_stage


def _stop_after_page(session):
    # The host exits before forwarding the page. A second POST with no scripted
    # reply would instead break the model connection before the host exits.
    status, _, call = session.ask([USER], session.connect())
    assert status == 200 and session.call_tool(call)[0] == 200
    return ""


def test_unfinished_review_after_the_deadline_is_interrupted():
    assert _late_review([asks("P1")], late=True, script=_stop_after_page) == (None, "review_interrupted")


def test_named_failure_outlives_the_deadline():
    replies = [asks("P1"), asks("P1", "call_2"), says(ANSWER)]
    assert _late_review(replies, late=True, tool_budget=1) == (None, "tool_budget_exceeded")


def test_unfinished_review_before_the_deadline_stays_unavailable():
    assert _late_review([asks("P1")], late=False, script=_stop_after_page) == (None, "review_unavailable")


@pytest.mark.parametrize("late", [False, True])
def test_model_disconnect_after_the_page_precedes_host_exit(late):
    assert _late_review([asks("P1"), RawHTTPReply()], late=late) == (None, "native_http_interrupted")


def test_even_a_valid_final_answer_must_arrive_before_the_deadline():
    assert _late_review([says(ANSWER)], late=False) == (ANSWER, "terminal_matched")
    assert _late_review([says(ANSWER)], late=True) == (None, "review_interrupted")
