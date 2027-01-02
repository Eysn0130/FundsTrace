"""Synthetic DSH replay through the card decision, host handler and both model HTTP clients.

No listeners, worker threads, native model or stored transcript. The tokenizer stub supplies
a deterministic length for testing accounting, never an estimate of Qwen performance.
"""
from contextlib import nullcontext
from hashlib import sha256
from http.client import HTTPConnection, HTTPResponse
from io import BytesIO
import json
from types import SimpleNamespace

import pytest

from app.services import case_database_review, desktop_model_trial as models, inference_slot
from app.services import official_review_gateway as gateway, official_review_wire as wire
from app.services.decisions import card_queue, evidence, evidence_trace, procedures, trace_counterparty as role
from app.services.knowledge import lookup
import test_official_review_mcp as mcp
from test_official_review_tools import calls
from test_proven_destinations import A, C
from test_trace_proof_grades import HEADER


_YES = {"answer": "YES", "basis": ["C10"], "confidence": .96,
        "excluded": [{"rival": "own:self", "why": "account_differs", "refs": ["C2", "C10"]}]}
_NO = {"answer": "NO", "basis": ["C10"], "confidence": .82, "excluded": []}
_ROLE = "original_role_cells"
_CHAT = "/v1/chat/completions"
_TOKEN = "/tokenize"
_QUERY = "case_db_query"
# Distinct queries, including overlapping observation sets. A different WHERE clause needs its own read.
_READS = [(_ROLE, {}), ("number_places", {}), ("counterpart_cells", {}),
          *(("same_amount_rivals", {"window": w}) for w in ("day", "3days", "7days", "10days")),
          *((_QUERY, {"sql": "SELECT flow_no, amount, currency FROM ledger_rows WHERE " + clause})
            for clause in ("amount = 20.01", "way = '出'", "currency = 'CNY'", "flow_no = 3", "amount > 0"))]


def _spoken(name, target, index):
    # Like a streamed preamble followed by a call. In particular, never accept the mixed verdict.
    return mcp._stream(mcp._chunk({"role": "assistant", "content": "合成说明。"})) + calls(name, target, f"c{index}")


def _script(mixed=False):
    replies = [mcp.says({"choice": "DEFER"})]
    for i, (tool, target) in enumerate(_READS, 1):
        if mixed and i == 12:
            replies.append(_spoken(wire.SUBMIT, _NO, i))
        elif mixed and i == 2:
            replies.append(_spoken(tool, target, i))
        else:
            replies.append(calls(tool, target, f"c{i}"))
    return [*replies, mcp.says(_YES if mixed else _NO)]


class _Endpoints(dict):
    def __init__(self):
        super().__init__((tag, ("127.0.0.1", port)) for port, tag in enumerate((*models._FIRST, mcp.MODEL), 49001))
        self.slot = inference_slot.Slot()

    def inference_slot(self, port):
        assert port == self[mcp.MODEL][1]
        return self.slot

    def inference_profile(self):
        return {"prefix": inference_slot.POLICY, "backend": "cpu"}


class _NoWorker:
    """The test dispatches synchronously. Deadlines are checked by the real lease."""

    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass

    join = cancel = start


class _Replay(mcp.Session):
    install = SimpleNamespace(revision="synthetic")
    context_window = 16384
    defer_tokenization = True
    server_port = 49000

    def available(self):
        return None

    serve_forever = shutdown = available

    def __init__(self, patch, replies, endpoints=None):
        super().__init__(self.server_port, None)
        self.endpoints = endpoints or _Endpoints()
        self.replies = iter(replies)
        self.requests, self.events, self.runs = [], [], []
        self.valid = True
        self.provider = gateway.OfficialReviewProvider(self.endpoints, self, wire.CHAT)
        self.provider.begin_decision()

        def server(address, handler):
            assert address == ("127.0.0.1", 0)
            self.handler = handler
            return nullcontext(self)

        replay = self

        class Connection(HTTPConnection):
            def connect(self):
                self.sock = self
                replay.events.append("connect")

            def getpeername(self):
                return self.host, self.port

            def request(self, method, url, body, headers):
                assert method == "POST"
                assert replay.valid
                if url != "/v1/systemone" and headers.get("Authorization") != replay.endpoints.slot.headers()["Authorization"]:
                    pytest.fail("missing or foreign slot authorization")
                replay.events.append(url)
                replay.requests.append((self.port, url, body))
                self.url, self.body = url, body

            def getresponse(self):
                data = replay.reply(self.port, self.url, self.body)
                mime = "text/event-stream" if self.url == _CHAT else "application/json"
                head = f"HTTP/1.1 200 OK\r\nContent-Type: {mime}\r\nContent-Length: {len(data)}\r\n\r\n"
                response = HTTPResponse(SimpleNamespace(makefile=lambda mode: BytesIO(head.encode() + data)))
                response.begin()
                return response

            def close(self):
                self.sock = None

        patch.setattr(gateway, "LoopbackHTTPServer", server)
        patch.setattr(gateway, "Thread", _NoWorker)
        for module in (models, gateway):
            patch.setattr(module, "HTTPConnection", Connection)
            patch.setattr(module, "Timer", _NoWorker)

    def reply(self, port, url, raw):
        if url == "/v1/systemone":
            choice = {49001: "NO", 49002: "DEFER"}[port]
            return mcp._compact({"answers": {"choice": {"choice": choice, "confidence": .91}},
                                 "usage": {"input_tokens": 320, "output_tokens": 0}}).encode()
        if url == _TOKEN:
            size = self.count(json.loads(raw)["content"])
            return b'{"tokens":[' + b'1,' * (size - 1) + b'1]}'
        assert url == _CHAT
        return next(self.replies)

    def count(self, text):
        return len(text) // 2

    def run(self, material, *, protocol, gate_port, client_key, page_choices, before_request, deadline, check_prompt):
        assert protocol == wire.CHAT and not page_choices and deadline == self.provider.deadline
        self.key, self.version = client_key, None
        before_request()
        check_prompt(lambda: self.events.append("delivery"))
        return SimpleNamespace(returncode=0, stdout=self.review(prompt=material).encode())

    def send(self, path, body=None, *, method="POST"):
        data = mcp._compact(body).encode()
        version = f"MCP-Protocol-Version: {self.version}\r\n" if self.version and path == "/mcp" else ""
        head = (f"{method} {path} HTTP/1.0\r\nAuthorization: Bearer {self.key}\r\n"
                f"{version}Content-Length: {len(data)}\r\n\r\n")
        output = BytesIO()
        sock = SimpleNamespace(makefile=lambda *args: BytesIO(head.encode() + data), sendall=output.write)
        self.handler(sock, ("127.0.0.1", self.port), self)
        header, _, payload = output.getvalue().partition(b"\r\n\r\n")
        return int(header.split()[1]), payload

    def active(self):
        self.events.append("grant")
        return self.valid

    def bodies(self, path):
        return [raw for _, route, raw in self.requests if route == path]


def _question(patch, replay, case=7, ticket=None):
    # Same shape as the public role exercise. No ledger service or knowledge library is opened.
    stamp = "2026-05-01 10:00:00"
    values = [stamp, A, "甲", "", "丙", "出", "20.01", "CNY", "80.02", "转账给 " + C]
    cells = [[n, h, v] for n, (h, v) in enumerate(zip(HEADER.split(","), values, strict=True), 1)]
    row = evidence_trace.CounterpartyRow("合成.csv", 1, 4, ("synthetic", 3), cells, 10, 4, 20,
                                         A, "out", "20.01", "CNY", stamp)
    dossier = evidence_trace.counterparty_dossier(row)
    scope = {"case_id": case, "analysis_revision": "synthetic-r1", "anchor_id": "2",
             "record_id": "3", "candidate": [10, 4, 20]}
    prepared = role.Prepared(row=row, dossier=dossier, spec=evidence_trace.counterparty_spec(row, dossier),
                             digest=dossier.digest, scope=scope, own_codes=("C2",),
                             role_places=(dossier.refs["C2"], dossier.refs["C6"]), proposal_only=False)

    def original(cid, anchor, revision):
        assert (cid, anchor, revision) == (case, "2", "synthetic-r1")
        replay.runs.append((_ROLE, {}))
        return prepared

    def stub(name, tool):
        def run(binding, target):
            assert {k: v for k, v in binding.items() if k != "seen"} == scope
            replay.runs.append((name, target))
            if name == _QUERY:
                return evidence.Finding("流水号 3，金额 20.01 CNY。", {"rows": 1}, (), False)
            return evidence.Finding(f"合成本行第4行，核对范围 {target.get('window', '本案')}，未见其它账本。",
                                    {"rows": 1}, (row.place,), False)
        return tool._replace(run=run)

    patch.setattr(role, "prepare", original)
    patch.setattr(lookup, "bind", lambda cid: SimpleNamespace(head="synthetic", case=cid))
    database = case_database_review.for_question(scope, replay.active)
    patch.setattr(case_database_review, "for_question", lambda *_, **__: {k: stub(k, t) for k, t in database.items()})
    tools = {k: stub(k, t) for k, t in evidence_trace.COUNTERPARTY_TOOLS.items()}
    tools[_ROLE] = role._role_cells(prepared, replay.active)

    def verify(code):
        # The frozen row explicitly names the payee in C10, not C2. No measured adoption gate.
        replay.events.append("verify")
        return "supported" if code == "YES" and cells[9][2] == "转账给 " + C and cells[1][2] != C else "refuted"

    with models.keeping_first_answers({} if ticket is None else ticket, (case, scope["analysis_revision"])):
        return card_queue._answer(replay.provider, dossier.text, role.QUESTION, evidence_trace.COUNTERPARTY_OPTIONS,
                                  dossier.digest, tools, {k: t.target_schema for k, t in tools.items()}, scope,
                                  replay.active, verify, inquiry=prepared)


@pytest.mark.parametrize("mixed", [False, True])
def test_replay(monkeypatch, mixed):
    replay = _Replay(monkeypatch, _script(mixed))
    decision = _question(monkeypatch, replay)
    proof = replay.provider.official_review_receipt
    # The mixed hand-in said NO and was refused: the YES after it was first named late.
    assert decision.review_gate.reason == ("review_named_late" if mixed else "proof_failed")
    assert not decision.review_gate.passed and decision.payload is None
    assert decision.review == "DEFER" and decision.investigation.choice == ("YES" if mixed else "NO")
    assert replay.runs == _READS[:11 if mixed else 12]
    assert proof["tools_executed"] == proof["tools_forwarded"] == len(replay.runs)
    assert proof["mcp_versions"] == mcp.LANDING and replay.events.count("verify") == 1
    assert decision.counts["review_cited"] == int(mixed)
    if mixed:
        assert decision.counts["review_basis_added"] == 1
    assert replay.events.count("grant") == (121 if mixed else 125)
    assert replay.events.count("delivery") == (102 if mixed else 106)
    first, second = replay.bodies("/v1/systemone")
    assert first == second
    assert [port for port, route, _ in replay.requests if route == "/v1/systemone"] == [49001, 49002]
    assert not replay.bodies("/apply-template")
    chat = list(map(json.loads, replay.bodies(_CHAT)))
    assert [body["cache_prompt"] for body in chat] == [False, False] + [True] * 11 + [False]
    blind, opened = [body["messages"][0]["content"] for body in chat[:2]]
    assert "首判候选" not in blind and "d1-2b" not in blind and "d3-nano" not in blind
    assert all(word in opened for word in ("d1-2b", "d3-nano", "first_disagree", procedures.block("trace-counterparty")))
    assert "tools" not in chat[-1] and chat[-1]["json_schema"] == next(
        tool["function"]["parameters"] for tool in chat[1]["tools"] if tool["function"]["name"].endswith(wire.SUBMIT))
    assert proof["native_turns"][-1]["withdrawn_because"] == ("early_answer" if mixed else "budget")
    if mixed:
        assert proof["native_turns"][-1]["early_answer"]["rejected"] == "mixed_submission"
        assert proof["native_turns"][1]["text_dropped"]
        assert chat[-1]["messages"] == chat[-2]["messages"]
    counted = replay.bodies(_TOKEN)
    assert len(set(counted)) == len(counted) == (13 if mixed else 14)
    assert next(replay.replies, None) is None
    # Reconstruct the count input independently, including the definitions on withdrawal.
    definitions = mcp._compact([item["function"] for item in chat[1]["tools"]])
    texts = [opened]
    for i, raw in enumerate(counted):
        if i >= 2:
            call, result = chat[i]["messages"][-2:]
            function = call["tool_calls"][0]["function"]
            texts.extend([function["name"] + function["arguments"], result["content"]])
            receipt = proof["tool_calls"][i - 2]
            assert receipt["result_sha256"] == sha256(result["content"].encode()).hexdigest()
            assert receipt["sequence"] == i - 1 and receipt["call_id_sha256"] == mcp._digest(f"c{i - 1}")
        content = "\n".join([*texts, definitions]) if i else blind
        assert raw == mcp._compact({"content": content, "add_special": False, "parse_special": False}).encode()
        assert chat[i]["max_tokens"] == 7680
        if i:
            assert proof["native_turns"][i - 1]["window_tokens"] == len(content) // 2
    assert chat[-1]["max_tokens"] == 7680
    # Five SQL conditions may happen to find the same row. This only becomes known
    # after all the distinct authorized reads. No new question can inherit their results.
    observations = [entry for entry in proof["tool_calls"] if entry["tool"] == _QUERY]
    assert len({entry["result_sha256"] for entry in observations}) == 1
    assert len({entry["target"]["sql"]["text_sha256"] for entry in observations}) == (4 if mixed else 5)


def test_offline_final_request_delta(monkeypatch):
    """Size a possible Windows control on copied bytes only. Never send the alternative."""
    replay = _Replay(monkeypatch, _script())
    decision = _question(monkeypatch, replay)
    assert decision.review_gate.reason == "proof_failed" and not decision.review_gate.passed
    turns = replay.provider.official_review_receipt["native_turns"]
    assert turns[-1]["withdrawn_because"] == "budget" and not turns[-1]["cache_prompt"]
    assert all(turn["cache_prompt"] for turn in turns[1:-1])
    bodies = replay.bodies(_CHAT)
    past, last = map(json.loads, bodies[-2:])
    assert past["messages"] == last["messages"][:-2] and "tools" in past and "tools" not in last
    # Even with a long shared JSON prefix the template may put tools BEFORE those
    # messages. Only the real server can say whether any prompt tokens would match.
    shadow = mcp._compact({**last, "cache_prompt": True}).encode()
    assert bodies[-1].count(b'"cache_prompt":false') == 1
    assert shadow == bodies[-1].replace(b'"cache_prompt":false', b'"cache_prompt":true')
    assert len(shadow) == len(bodies[-1]) - 1 and shadow not in bodies
    assert turns[-1]["forwarded_sha256"] == sha256(bodies[-1]).hexdigest()


def test_repeated_observations_do_not_grant_more_evidence(monkeypatch):
    # Four window choices above are distinct. Identical arguments here execute only once,
    # but the reviewer still sees two different call IDs and each fixed line is counted.
    replay = _Replay(monkeypatch, [mcp.says({"choice": "DEFER"}),
                                   *(calls(_ROLE, {}, f"r{i}") for i in range(3)), mcp.says(_YES)])
    decision = _question(monkeypatch, replay)
    proof = replay.provider.official_review_receipt
    assert decision.review_gate.reason == "review_vote_unmeasured" and not decision.review_gate.passed
    assert replay.runs == [(_ROLE, {})] and proof["tools_executed"] == proof["tools_forwarded"] == 1
    assert proof["tool_repeated"] == 2 and proof["native_turns"][-1]["withdrawn_because"] == "repeat"
    assert [x["summary"] for x in proof["tool_calls"][1:]] == [{"repeated": True, "of": 1}] * 2
    chat = list(map(json.loads, replay.bodies(_CHAT)))
    assert [body["cache_prompt"] for body in chat] == [False, False, True, True, False]
    assert len(set(replay.bodies(_TOKEN))) == 5
    assert [row["tool_call_id"] for row in chat[-1]["messages"][2::2]] == ["r0", "r1", "r2"]
    assert sum(C in row["content"] for row in chat[-1]["messages"][2::2]) == 1


@pytest.mark.parametrize("extra", [0, 1])
def test_one_more_token_withholds_the_whole_original(monkeypatch, extra):
    replay = _Replay(monkeypatch, [mcp.says({"choice": "DEFER"}), calls(_ROLE, {}), mcp.says(_YES)])
    # Exactly 16384 minus the 512 template allowance and the 1024 final reserve.
    counts = iter([420, 4000, 14848 + extra, 4100])
    replay.count = lambda text: next(counts)
    decision = _question(monkeypatch, replay)
    proof = replay.provider.official_review_receipt
    final = json.loads(replay.bodies(_CHAT)[-1])
    assert replay.runs == [(_ROLE, {})] and len(replay.bodies(_TOKEN)) == 3 + extra
    assert proof["tool_withheld"] == extra and proof["tools_forwarded"] == proof["tools_executed"] == 1 - extra
    assert proof["native_turns"][-1]["withdrawn_because"] == "window"
    assert not final["cache_prompt"] and "tools" not in final
    assert final["max_tokens"] == (7680 if extra else 1024)
    assert ("转账给 " + C in final["messages"][-1]["content"]) == (extra == 0)
    assert decision.review_gate.reason == ("review_evidence_missing" if extra else "review_vote_unmeasured")
    assert not decision.review_gate.passed


@pytest.mark.parametrize("displace", ["none", "other", "restart"])
def test_slot_owner_is_checked_again_between_tools(monkeypatch, displace):
    replay = _Replay(monkeypatch, [mcp.says({"choice": "DEFER"}), calls(_ROLE, {}),
                                   calls("number_places", {}, "c2"), calls(wire.SUBMIT, _YES, "c3")])
    count = replay.count

    def after_read(text):
        if len(replay.bodies(_TOKEN)) == 3:
            if displace == "other":
                with replay.endpoints.slot.turn(inference_slot.Scope(), 1) as turn:
                    assert not turn.reuse
                    turn.complete = True
            elif displace == "restart":
                replay.endpoints.slot = inference_slot.Slot()
        return count(text)

    replay.count = after_read
    decision = _question(monkeypatch, replay)
    assert decision.review_gate.reason == "review_vote_unmeasured" and not decision.review_gate.passed
    assert [json.loads(raw)["cache_prompt"] for raw in replay.bodies(_CHAT)] == [
        False, False, displace == "none", True]
    proof = replay.provider.official_review_receipt
    assert proof["terminal_tool"] and proof["native_turns"][-1]["synthetic"]
    assert proof["tools_executed"] == proof["tools_forwarded"] == 2


def test_wait_revocation_does_not_forward_a_completed_read(monkeypatch):
    replay = _Replay(monkeypatch, [mcp.says({"choice": "DEFER"}), calls(_ROLE, {})])
    slot, waits = replay.endpoints.slot, []
    lock = slot._lock

    class Contended:
        def acquire(self, *, timeout):
            waits.append(timeout)
            if len(waits) == 1:
                replay.valid = False
                return False
            return lock.acquire(timeout=timeout)

        def release(self):
            lock.release()

    count = replay.count

    def contend(text):
        if len(replay.bodies(_TOKEN)) == 3:
            monkeypatch.setattr(slot, "_lock", Contended())
        return count(text)

    replay.count = contend
    assert _question(monkeypatch, replay) == "stale"
    assert waits == [.1, .1] and len(replay.bodies(_CHAT)) == 2
    assert replay.provider.last_review_tool_progress == (1, 0)
    assert replay.provider.official_review_receipt is None and "verify" not in replay.events
    assert replay.provider._first_review is None and len(replay.bodies("/v1/systemone")) == 2


def test_interrupted_stream_and_identical_same_and_cross_case_reentry():
    # This ticket stays current. A revoked ticket in the separate wait test is never resubmitted.
    endpoints, ticket = _Endpoints(), {}
    with pytest.MonkeyPatch.context() as patch:
        incomplete = calls(wire.SUBMIT, _YES, "c2").split(b"data: [DONE]")[0]
        replay = _Replay(patch, [mcp.says({"choice": "DEFER"}), calls(_ROLE, {}), incomplete], endpoints)
        interrupted = _question(patch, replay, ticket=ticket)
        assert interrupted.review_gate.reason == "investigation_interrupted" and interrupted.investigation is None
        assert replay.provider.last_review_stage == "native_stream_incomplete"
        assert replay.provider.last_review_tool_progress == (1, 1)
        assert replay.provider.official_review_receipt is None and "verify" not in replay.events
        assert replay.provider._first_review is None
        first = replay.bodies("/v1/systemone")
        assert len(first) == 2

    # Same ticket may reuse its complete pair only. Even identical packets on a new ticket
    # must go to both first judges. No blind answer, grant, original or KV flag survives.
    for case, owner in ((7, ticket), (7, {}), (8, {}), (7, {})):
        with pytest.MonkeyPatch.context() as patch:
            repeated = _Replay(patch, [mcp.says({"choice": "DEFER"}), calls(_ROLE, {}),
                                       calls(wire.SUBMIT, _YES, "c2")], endpoints)
            answer = _question(patch, repeated, case, owner)
            assert repeated.bodies("/v1/systemone") == ([] if owner is ticket else first)
            assert repeated.runs == [(_ROLE, {})] and repeated.events.count("verify") == 1
            assert answer.review_gate.reason == "review_vote_unmeasured" and not answer.review_gate.passed
            assert repeated.provider._first_review is None
            assert [json.loads(body)["cache_prompt"] for body in repeated.bodies(_CHAT)] == [False, False, True]


@pytest.mark.parametrize("last, reason, stage", [
    (mcp.says({**_YES, "confidence": True}), "investigation_reply_invalid", "verdict_invalid"),
    (mcp.says({**_YES, "basis": ["C99"]}), "investigation_reply_invalid", "verdict_invalid"),
    (mcp.says(_YES).split(b"data: [DONE]")[0], "investigation_interrupted", "native_stream_incomplete"),
])
def test_refused_or_incomplete_correction_never_credits_the_mixed_vote(monkeypatch, last, reason, stage):
    replay = _Replay(monkeypatch, [mcp.says({"choice": "DEFER"}), calls(_ROLE, {}),
                                   _spoken(wire.SUBMIT, _YES, 2), last])
    decision = _question(monkeypatch, replay)
    assert decision.review_gate.reason == reason and not decision.review_gate.passed
    assert decision.investigation is None and "verify" not in replay.events
    assert replay.provider.last_review_stage == stage and replay.provider.official_review_receipt is None
    assert replay.provider.last_review_tool_progress == (1, 1)
    assert len(replay.bodies(_CHAT)) == 4 and len(replay.bodies(_TOKEN)) == 3


def test_time_withdrawal_keeps_the_shorter_deadline_and_an_abstention_unresolved(monkeypatch):
    abstain = {"answer": "DEFER", "basis": ["C10"], "confidence": .9, "excluded": []}
    replay = _Replay(monkeypatch, [mcp.says({"choice": "DEFER"}), calls(_ROLE, {}), mcp.says(abstain)])
    short = gateway.monotonic() + 419
    count = replay.count

    def shorten(text):
        if len(replay.bodies(_TOKEN)) == 3:
            assert replay.provider.deadline > short
            replay.provider.deadline = short
        return count(text)

    replay.count = shorten
    answer = _question(monkeypatch, replay)
    assert replay.provider.deadline == short and "verify" not in replay.events
    assert answer.review_gate.reason == "review_abstained" and not answer.review_gate.passed
    proof = replay.provider.official_review_receipt
    assert proof["native_turns"][-1]["withdrawn_because"] == "time"
    last = json.loads(replay.bodies(_CHAT)[-1])
    assert not last["cache_prompt"] and "tools" not in last and "json_schema" in last
