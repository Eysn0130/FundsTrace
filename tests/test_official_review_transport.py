"""Synthetic HTTP replies on the model side of the product review gateway."""
from contextlib import contextmanager
import json
from time import monotonic
from types import SimpleNamespace

import pytest

from app import db
from app.services import desktop_model_trial as models, official_review_gateway as gateway, official_review_wire as wire
from app.services.decisions import evidence, import_queue, investigate, review
from test_automatic_table_import import preview
from test_decisions_import_queue import NO_DIRECTION, first_endpoints, staged
from test_decisions_review import runtime  # noqa: F401
from test_investigation_protocol import Host
import test_official_review_mcp as gate
from test_official_review_submit import GOOD, SPEC
from test_official_review_tools import GROUP, _review, _schema, calls, hands_in


def _reply(body, *, mime="text/event-stream", length=None, status=200):
    length = len(body) if length is None else length
    return gate.RawHTTPReply((f"HTTP/1.1 {status} Synthetic\r\nContent-Type: {mime}\r\n"
                              f"Content-Length: {length}\r\n\r\n").encode() + body)


def _chunked(body, *, complete=True):
    # Even a complete SSE [DONE] in the first chunk does not finish an HTTP response.
    return gate.RawHTTPReply(
        b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n"
        + f"{len(body):x}\r\n".encode() + body + b"\r\n" + (b"0\r\n\r\n" if complete else b""))


@contextmanager
def _model(replies, firsts=None):
    host = Host(lambda session: session.review(prompt=host.prompt), context_window=16384)
    with gate._model(replies) as (port, seen):
        endpoints = {**(firsts or {}), gate.MODEL: ("127.0.0.1", port)}
        yield gateway.OfficialReviewProvider(endpoints, host, wire.CHAT), seen


@pytest.mark.parametrize("side", [0, 1])
@pytest.mark.parametrize("failure", ["short", "interrupted", "length", "oversize"])
def test_unfinished_native_pair_never_stages_or_survives_retry(client, make_case, runtime, side, failure):
    body = json.dumps({"usage": {"input_tokens": 110, "output_tokens": 0},
                       "answers": {"choice": {"choice": "direction", "confidence": .99}}}).encode()
    ok = _reply(body, mime="application/json")
    bad = {"short": _reply(body, length=len(body) + 1, mime="application/json"),
           "interrupted": _chunked(body, complete=False),
           "length": _reply(body, length=-1, mime="application/json"),
           "oversize": _reply(body, length=models._MAX_BYTES + 1, mime="application/json")}[failure]
    with (gate._model([bad if side == 0 else ok, ok]) as (one, a),
          gate._model([bad, ok] if side else [ok]) as (two, b),
          _model([], {"d1-2b": ("127.0.0.1", one), "d3-nano": ("127.0.0.1", two)}) as (provider, seen)):
        runtime(provider)
        case = make_case()
        view = preview(client, case, NO_DIRECTION)
        assert import_queue.settle(client.app, 15)
        assert not staged(client, case, view).raise_for_status().json()["decisions"]
        assert (len(a), len(b)) == (1, side) and len(provider.first_transport) < 2
        assert db.q_raw("select outcome,reason from model_attempts where case_id=? and position like '%:c3'",
                        [case]) == [{"outcome": "failed", "reason": "model_error"}]
        ask = {"revision": view["ready_evidence"]["revision"], "member_path": "table.csv",
               "header_row": 1, "field": "C3"}
        url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
        assert client.post(url, json=ask).raise_for_status().json() == {"queued": True}
        assert import_queue.settle(client.app, 15)
        assert (len(a), len(b)) == (2, side + 1) and len(set(a.raw + b.raw)) == 1 and not seen
        [suggestion] = staged(client, case, view).raise_for_status().json()["decisions"]
        assert (suggestion["field"], suggestion["admission"]) == ("direction", "confirm_required")


def _split(tag, *_):
    return models.Choice("direction" if tag == "d1-2b" else "NONE", .91)


def test_physical_row_above_four_digits_does_not_widen_other_tool_arguments(client, make_case, runtime):
    # Only four ledger rows. The last one is far below the first three samples.
    data = NO_DIRECTION.replace(b"2026-01-01 10:09", b"\n" * 9995 + b"2026-01-01 10:09")
    last = len(data.splitlines())
    assert last == 10001
    assert not wire.integer_rule({"type": "integer", "minimum": 1, "maximum": last})
    replies = [gate.says({"choice": "NONE"}), calls("column_cell", {"column": 3, "row": last - 1}),
               calls("column_cell", {"column": 3, "row": last}, "last"), hands_in("NONE")]
    with first_endpoints(_split) as endpoints, _model(replies, endpoints) as (provider, seen):
        runtime(provider)
        preview(client, make_case(), data)
        assert import_queue.settle(client.app, 30) and len(seen) == 4
        assert "不是本表区的流水行" in seen[2]["messages"][-1]["content"]
        assert 'R10001C3="D"' in seen[3]["messages"][-1]["content"]
        assert provider.official_review_receipt["tool_refused"] == 1


@pytest.mark.parametrize("after_read", [False, True])
def test_changed_original_revokes_mcp_delivery_and_subsequent_turns(client, make_case, runtime, tmp_path, after_read):
    # The question shows rows 2 to 7; the last one is read by the tool alone.
    data = NO_DIRECTION + b"".join(b"2026-01-01 10:1%d:00,%d.00,%s,SYN-A,SYN-D\n" % (n, n, flag)
                                   for n, flag in ((5, b"J"), (6, b"J"), (7, b"D")))
    replies = [gate.says({"choice": "NONE"}), calls("column_cell", {"column": 3, "row": 9}),
               hands_in("NONE")]
    with first_endpoints(_split) as endpoints, _model(replies, endpoints) as (provider, seen):
        returned, tokenized_before_change = [], []

        def run(session):
            read = session.call_tool

            def change(call):
                if after_read:
                    response = read(call)
                [source] = (tmp_path / "data" / "uploads").glob("*.csv")
                assert source.read_bytes() == data
                # The gate measures a successful result before returning it to MCP.
                tokenized_before_change.extend(seen.tokenized)
                source.write_bytes(data.replace(b"7.00,D", b"7.00,J"))
                if not after_read:
                    response = read(call)
                returned.append(response)
                return response

            session.call_tool = change
            return session.review(prompt=provider.host.prompt)

        provider.host.script = run
        runtime(provider)
        case = make_case()
        view = preview(client, case, data)
        assert import_queue.settle(client.app, 15)
        if after_read:
            assert len(returned) == 1 and returned[0][0] == 200 and 'R9C3="D"' in returned[0][1]
        else:
            assert returned == [(409, None)] and "R9C3=" not in repr(seen.tokenized)
        assert seen.tokenized == tokenized_before_change
        assert len(seen) == 2 and "R9C3=" not in repr(seen)
        assert provider.official_review_receipt is None
        obsolete = staged(client, case, view)
        assert obsolete.status_code == 409 and obsolete.json()["error"]["code"] == "source_changed"
        assert not db.q_raw("select 1 from import_column_decisions where case_id=?", [case])


@pytest.mark.parametrize("failure", ["missing", "legacy", "schema"])
def test_restored_import_tools_wait_for_explicit_retry(client, make_case, runtime, tmp_path, monkeypatch, failure):
    from app import paths
    from app.services.decisions import procedures

    name = import_queue.COLUMN_PROCEDURE
    original = procedures.path(name).read_bytes()
    blind = gate.says({"choice": "NONE"})
    replies = [blind, blind, calls("column_cell", {"column": 3, "row": 6}), hands_in("NONE")]
    with first_endpoints(_split) as endpoints, _model(replies, endpoints) as (provider, seen):
        runtime(provider)
        case = make_case()
        with monkeypatch.context() as patch:
            if failure == "schema":
                patch.setattr(wire, "integer_rule", lambda *a, **kw: False)
            else:
                patch.setattr(paths, "BUNDLE_DIR", tmp_path)
            view = preview(client, case, NO_DIRECTION)
            assert import_queue.settle(client.app, 15) and len(seen) == 1
        [row] = db.q_raw("select outcome,reason,counts_json from model_attempts where case_id=? "
                         "and position like '%:c3'", [case])
        assert (row["outcome"], row["reason"]) == ("failed", "investigation_tool_failed")
        counts = json.loads(row["counts_json"])
        stage = "tool_schema_invalid" if failure == "schema" else "procedure_mismatch"
        assert counts["review_stage_" + stage] == counts["review_asked"] == 1
        assert counts["first_answers"] == 2
        assert counts["review_terminal_matched"] == 0 and counts["columns_sent"] == 3
        if failure == "legacy":
            db.x("update model_attempts set outcome='undecided', counts_json='{}' where case_id=? "
                 "and position like '%:c3'", [case])
        assert procedures.path(name).read_bytes() == original
        assert not staged(client, case, view).raise_for_status().json()["decisions"]
        assert import_queue.enqueue(client.app, case, view["import_id"], view) == 0
        assert import_queue.settle(client.app, 15) and len(seen) == 1
        url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
        ask = {"revision": view["ready_evidence"]["revision"], "member_path": "table.csv",
               "header_row": 1, "field": "C3"}
        assert client.post(url, json=ask).raise_for_status().json() == {"queued": True}
        assert import_queue.settle(client.app, 15) and len(seen) == 4
        assert "R6C3=" in seen[-1]["messages"][-1]["content"] and provider.official_review_receipt
        assert client.post(url, json=ask).raise_for_status().json() == {"queued": False}


def test_interrupted_resubmission_preserves_three_deliveries_and_waits_for_user(client, make_case, runtime, monkeypatch):
    # Two open columns lend all three tools, leaving one turn after three reads.
    raw = ("标记,另列,交易时间,交易金额,账号,对方账号,对方户名\n"
           "J,SYN-B,2026-01-01 10:00:00,100.25,SYN-A,SYN-C,乙\n"
           "D,SYN-D,2026-01-01 10:05:00,22.50,SYN-A,SYN-E,丙\n").encode()

    received = {}

    def choose(tag, material, question, options):
        if question.startswith("第1列"):
            received[tag] = {"state": material, "questions": {"choice": {
                "type": "choice", "instructions": question, "criteria": options}}}
        return models.Choice("direction" if tag == "d1-2b" and question.startswith("第1列") else "NONE", .95)

    blind = gate.says({"choice": "NONE"})
    replies = [blind, calls("column_profile", {"column": 1}),
               calls("direction_balance", {"column": 1}, "c2"),
               calls("compare_columns", {"column": 1, "other": 2}, "c3"),
               gate.says([]), _chunked(gate.says({"answer": "direction", "basis": ["HEADING"]}), complete=False),
               blind, hands_in("NONE"),  # the other column, which both judges call NONE: reviewed too
               blind, hands_in("NONE")]
    with first_endpoints(choose) as endpoints, _model(replies, endpoints) as (provider, seen):
        # Capture the first column before the next review replaces the provider's last receipt.
        stages, review = [], provider._review

        def capture(*args, **kwargs):
            try:
                return review(*args, **kwargs)
            finally:
                stages.append((len(seen), provider.last_review_stage, provider.official_review_receipt is None))

        monkeypatch.setattr(provider, "_review", capture)
        runtime(provider)
        case = make_case()
        view = preview(client, case, raw)
        assert import_queue.settle(client.app, 15)
        assert provider.deadline > monotonic() and len(seen) == 8
        assert (6, "native_http_incomplete", True) in stages
        assert (8, "terminal_matched", False) in stages
        assert "首判候选" not in seen[0]["messages"][0]["content"] and "tools" not in seen[0]
        prompt = seen[1]["messages"][0]["content"]
        assert "首判候选" in prompt
        state, tail = prompt.removeprefix("首判请求 state 原文\n").split("\n首判请求 questions JSON\n", 1)
        questions = json.loads(tail.splitlines()[0])
        assert questions["choice"]["type"] == "choice" and "direction" in questions["choice"]["criteria"]
        assert "可补查的参照列号" in tail and "SYN-A" not in prompt
        restored = models._json({"state": state, "questions": questions}).encode()
        assert set(received) == {"d1-2b", "d3-nano"}
        assert all(models._json(request).encode() == restored for request in received.values())
        assert "tools" in seen[4] and "tools" not in seen[5] and "json_schema" in seen[5]
        assert seen[4]["messages"] == seen[5]["messages"]
        assert [turn["tool_call_id"] for turn in seen[5]["messages"] if turn["role"] == "tool"] == [
            "call_1", "c2", "c3"]

        def attempt(column="c1"):
            [row] = db.q_raw("select outcome, reason, counts_json from model_attempts where case_id=? "
                             "and position like ?", [case, "%:" + column])
            return row["outcome"], row["reason"], json.loads(row["counts_json"])

        outcome, reason, counts = attempt()
        assert (outcome, reason) == ("failed", "investigation_interrupted")
        assert attempt("c2")[:2] == ("undecided", "review_abstained")  # the last two requests were its review
        assert counts["review_stage_native_http_incomplete"] == counts["review_early_answer"] == 1
        assert counts["review_tools_executed"] == counts["review_tools_forwarded"] == 3
        assert counts["review_terminal_matched"] == counts["review_tool_calls"] == 0
        url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
        revision = view["ready_evidence"]["revision"]
        assert not client.get(url, params={"revision": revision}).raise_for_status().json()["decisions"]
        assert import_queue.enqueue(client.app, case, view["import_id"], view) == 0
        assert import_queue.settle(client.app, 15) and len(seen) == 8
        assert attempt() == (outcome, reason, counts)
        ask = {"revision": revision, "member_path": "table.csv", "header_row": 1, "field": "C1"}
        assert client.post(url, json=ask).raise_for_status().json() == {"queued": True}
        assert import_queue.settle(client.app, 15) and len(seen) == 10
        outcome, reason, counts = attempt()
        assert (outcome, reason) == ("undecided", "review_abstained")
        assert counts["review_terminal_matched"] == 1 and counts["review_early_answer"] == 0
        assert counts["review_tools_executed"] == counts["review_tools_forwarded"] == 0
        assert not client.get(url, params={"revision": revision}).raise_for_status().json()["decisions"]
        assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0


_FINAL = gate.says(GOOD)
_TOKENS = wire.ANSWER_LIMIT  # What a turn of this short conversation may write.
_LIMIT = _TOKENS * 512


def _packed(pieces, *, call=False, thought=()):
    """The stream as llama-server packs it: one chunk for each token, each with the whole envelope."""
    def chunk(delta, finish=None):
        return json.dumps({"choices": [{"finish_reason": finish, "index": 0, "delta": delta}], "created": 1767312000,
                           "id": "chatcmpl-" + "S" * 32, "model": gate.MODEL, "system_fingerprint": "b12548-f8caa5ea3",
                           "object": "chat.completion.chunk"}, ensure_ascii=False, separators=(",", ":"))

    head = {"role": "assistant", "content": None}
    if call:
        head["tool_calls"] = [{"index": 0, "id": "S" * 32, "type": "function",
                               "function": {"name": "mcp__fundstrace__submit_verdict", "arguments": ""}}]
    return gate._stream(chunk(head), *[chunk({"reasoning_content": piece}) for piece in thought], *[chunk({"tool_calls": [{"index": 0, "function": {"arguments": piece}}]} if call
                                             else {"content": piece}) for piece in pieces],
                        chunk({}, "tool_calls" if call else "stop"),
                        {**gate._USAGE, "id": "chatcmpl-" + "S" * 32}, "[DONE]")


def _long(tokens):
    """One answer written in so many tokens: blanks between the parts of a JSON object carry nothing."""
    return ["{", *[" "] * (tokens - 2), json.dumps(GOOD)[1:]]


@pytest.mark.parametrize("call", [True, False], ids=["tool-turn", "answer-turn"])
def test_a_reply_within_its_tokens_is_read_whole_without_reasoning(call):
    reply = _packed(_long(_TOKENS), call=call)
    assert models._MAX_BYTES < 200 * _TOKENS < len(reply) < _LIMIT
    replies = [calls(GROUP, "G1"), *([] if call else [_FINAL]), _chunked(reply), *([gate.says(GOOD)] if call else [])]
    with _model(replies) as (provider, seen):
        result = _investigate(provider)
    sent = seen[1 if call else 2]
    assert sent["max_tokens"] == _TOKENS and ("tools" in sent) is call and "reasoning_budget_tokens" not in sent
    assert (provider.last_review_stage, result.reason, result.answer) == ("terminal_matched", None, "R1")


def test_a_reasoning_turn_that_fills_its_allowance_is_read_whole():
    # Every token of the reasoning and of the answer in a chunk of its own, as many as the request allows.
    allowance, tokens = 2048, models._PREDICT  # What a review without tools may write.
    thought = ["思"] * allowance
    answer = ["{", *[" "] * (tokens - 2), json.dumps(gate.ANSWER, ensure_ascii=False)[1:]]
    reply = _packed(answer, thought=thought)
    assert models._MAX_BYTES < (tokens + allowance) * 200 < len(reply) < (tokens + allowance) * 512
    found, provider, seen = _review([_chunked(reply)], (), window=16384, reasoning=wire.Reasoning(0, allowance))
    assert seen[0]["max_tokens"] == tokens + allowance and seen[0]["reasoning_budget_tokens"] == allowance
    assert found == gate.ANSWER and provider.last_review_stage == "terminal_matched"
    [turn] = provider.official_review_receipt["native_turns"]
    assert turn["reasoning_deltas"] == allowance and "思" not in repr(provider.official_review_receipt)


def test_a_reply_that_goes_on_past_its_tokens_is_cut_before_it_ends():
    # The stream has no end: only the limit can stop the reading.
    reply = _chunked(_packed(_long(3 * _TOKENS)), complete=False)
    with _model([calls(GROUP, "G1"), _FINAL, reply]) as (provider, _):
        result = _investigate(provider)
    assert (provider.last_review_stage, result.reason) == ("native_response_over_budget", "input_over_budget")
    assert result.answer is None and provider.official_review_receipt is None


@pytest.mark.parametrize("asked,limit", [
    ({"max_tokens": 256}, 128 * 1024), ({"max_output_tokens": 1}, 128 * 1024), ({"max_tokens": 1024}, 1024 * 512),
    ({"max_tokens": 7680 + 2048, "reasoning_budget_tokens": 2048}, 9728 * 512), ({"max_tokens": 10 ** 9}, 32768 * 512),
])
def test_the_bytes_a_reply_may_have_follow_the_tokens_its_request_allows(asked, limit):
    assert gateway._reply_limit(json.dumps(asked).encode()) == limit


def _investigate(provider):
    def read(binding, target):
        return evidence.Finding("合成原格", {}, (("source", 2, 1),), False)

    tool = evidence.Tool(300, read, "读本题原格", _schema())
    provider.begin_decision()
    return investigate.agent(provider, SimpleNamespace(first={}), "合成卷宗", "去向",
                             {"R1": "甲", "R2": "乙", "DEFER": "待核"}, {GROUP: tool},
                             {GROUP: tool.target_schema}, {}, lambda: True, require_confidence=True,
                             verdict=SPEC)


@pytest.mark.parametrize("reply,stage,reason", [
    (_chunked(_FINAL, complete=False), "native_http_incomplete", "investigation_interrupted"),
    (_reply(_FINAL, length=len(_FINAL) + 1), "native_http_incomplete", "investigation_interrupted"),
    (gate.RawHTTPReply(), "native_http_interrupted", "investigation_interrupted"),
    (_reply(_FINAL, mime="text/event-stream-extra"), "native_stream_unreadable", "investigation_unserved"),
    (_reply(_FINAL, length=-1), "native_stream_unreadable", "investigation_unserved"),
    (gate.RawHTTPReply(b"not HTTP\r\n\r\n"), "native_stream_unreadable", "investigation_unserved"),
    (_reply(_FINAL, status=503), "review_unavailable", "investigation_unserved"),
    (_reply(_FINAL.ljust(_LIMIT + 1)), "native_response_over_budget", "input_over_budget"),
    (_chunked(_FINAL.ljust(_LIMIT + 1)), "native_response_over_budget", "input_over_budget"),
    (gate.says([]), "proposal_shape_invalid", "investigation_reply_invalid"),
    (_reply(_FINAL.ljust(_LIMIT), mime="text/event-stream; charset=utf-8"), "terminal_matched", None),
    (_chunked(_FINAL), "terminal_matched", None),
], ids=["lost-chunk", "short-length", "disconnected", "wrong-type", "bad-length", "bad-status", "http-error",
        "length-limit", "chunk-limit", "bad-proposal", "exact-limit", "complete"])
def test_only_a_complete_bounded_resubmission_can_be_handed_in(reply, stage, reason):
    with _model([calls(GROUP, "G1"), _FINAL, reply]) as (provider, seen):
        result = _investigate(provider)
    assert len(seen) == 3 and "tools" not in seen[-1]
    assert seen[-1]["max_tokens"] == min(16384 - 512 - len(seen.tokenized[-1]) // 2, 7680)
    assert (provider.last_review_stage, result.reason) == (stage, reason)
    assert result.counts["review_early_answer"] == 1 and result.partial == (1, 1)
    assert review.refused_answer(provider) is (reason == "investigation_reply_invalid")
    if reason is None:
        assert result.answer == "R1" and result.terminal_matched
        assert provider.official_review_receipt["terminal_tool"] is False
    else:
        assert result.stage == stage and result.answer is result.verdict is provider.official_review_receipt is None
        assert not result.terminal_matched and result.calls == 0


@pytest.mark.parametrize("stop", ["socket_timeout", "deadline", "late_cleanup"])
def test_time_of_failure_survives_host_cleanup(monkeypatch, stop):
    replies = [calls(GROUP, "G1"), _FINAL, _chunked(_FINAL, complete=False)]
    with _model(replies) as (provider, seen):
        if stop == "socket_timeout":
            class Timeout(gateway.HTTPConnection):
                def getresponse(self):
                    response = super().getresponse()
                    if len(seen) == 3:
                        response.close()
                        raise TimeoutError
                    return response
            monkeypatch.setattr(gateway, "HTTPConnection", Timeout)
        else:
            # Simulate the deadline either at the truncated read or only once
            # the host has already received the gateway's refusal.
            def clock():
                if len(seen) == 3 and (stop == "deadline" or returned):
                    return provider.deadline
                return monotonic()

            def host_script(session):
                nonlocal returned
                answer = session.review(prompt=provider.host.prompt)
                returned = True
                return answer

            returned = False
            provider.host.script = host_script
            monkeypatch.setattr(gateway, "monotonic", clock)
        result = _investigate(provider)
    assert len(seen) == 3 and result.partial == (1, 1)
    assert result.answer is provider.official_review_receipt is None
    assert result.counts["review_early_answer"] == 1 and not result.terminal_matched
    if stop == "late_cleanup":
        assert (result.stage, result.reason) == ("native_http_incomplete", "investigation_interrupted")
    else:
        assert (result.stage, result.reason) == ("native_http_timeout", "investigation_timeout")
