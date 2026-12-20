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
from test_decisions_import_queue import first_endpoints
from test_decisions_review import runtime  # noqa: F401
from test_investigation_protocol import Host
import test_official_review_mcp as gate
from test_official_review_submit import GOOD, SPEC
from test_official_review_tools import GROUP, _schema, calls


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
    host = Host(lambda session: session.review(prompt=host.prompt), context_window=8192)
    with gate._model(replies) as (port, seen):
        endpoints = {**(firsts or {}), gate.MODEL: ("127.0.0.1", port)}
        yield gateway.OfficialReviewProvider(endpoints, host, wire.CHAT), seen


def test_interrupted_resubmission_preserves_three_deliveries_and_waits_for_user(client, make_case, runtime):
    # Two open columns lend all three tools, leaving one turn after three reads.
    raw = ("标记,另列,交易时间,交易金额,账号,对方账号,对方户名\n"
           "J,SYN-B,2026-01-01 10:00:00,100.25,SYN-A,SYN-C,乙\n"
           "D,SYN-D,2026-01-01 10:05:00,22.50,SYN-A,SYN-E,丙\n").encode()

    def choose(tag, material, question, options):
        return models.Choice("direction" if tag == "d1-2b" and question.startswith("第1列") else "NONE", .95)

    blind = gate.says({"choice": "NONE"})
    replies = [blind, calls("column_profile", {"column": 1}),
               calls("direction_balance", {"column": 1}, "c2"),
               calls("compare_columns", {"column": 1, "other": 2}, "c3"),
               gate.says([]), _chunked(gate.says({"answer": "direction"}), complete=False),
               blind, gate.says({"answer": "NONE"})]
    with first_endpoints(choose) as endpoints, _model(replies, endpoints) as (provider, seen):
        runtime(provider)
        case = make_case()
        view = preview(client, case, raw)
        assert import_queue.settle(client.app, 15)
        assert provider.deadline > monotonic() and len(seen) == 6
        assert "首判候选" not in seen[0]["messages"][0]["content"] and "tools" not in seen[0]
        assert "首判候选" in seen[1]["messages"][0]["content"]
        assert "tools" in seen[4] and "tools" not in seen[5] and "json_schema" in seen[5]
        assert seen[4]["messages"] == seen[5]["messages"]
        assert [turn["tool_call_id"] for turn in seen[5]["messages"] if turn["role"] == "tool"] == [
            "call_1", "c2", "c3"]

        def attempt():
            [row] = db.q_raw("select outcome, reason, counts_json from model_attempts where case_id=? "
                             "and position like '%:c1'", [case])
            return row["outcome"], row["reason"], json.loads(row["counts_json"])

        outcome, reason, counts = attempt()
        assert (outcome, reason, provider.last_review_stage) == (
            "failed", "investigation_interrupted", "native_http_incomplete")
        assert counts["review_stage_native_http_incomplete"] == counts["review_early_answer"] == 1
        assert counts["review_tools_executed"] == counts["review_tools_forwarded"] == 3
        assert counts["review_terminal_matched"] == counts["review_tool_calls"] == 0
        assert provider.official_review_receipt is None
        url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
        revision = view["ready_evidence"]["revision"]
        assert not client.get(url, params={"revision": revision}).raise_for_status().json()["decisions"]
        assert import_queue.enqueue(client.app, case, view["import_id"], view) == 0
        assert import_queue.settle(client.app, 15) and len(seen) == 6
        assert attempt() == (outcome, reason, counts)
        ask = {"revision": revision, "member_path": "table.csv", "header_row": 1, "field": "C1"}
        assert client.post(url, json=ask).raise_for_status().json() == {"queued": True}
        assert import_queue.settle(client.app, 15) and len(seen) == 8
        outcome, reason, counts = attempt()
        assert (outcome, reason) == ("undecided", "review_abstained")
        assert counts["review_terminal_matched"] == 1 and counts["review_early_answer"] == 0
        assert counts["review_tools_executed"] == counts["review_tools_forwarded"] == 0
        assert not client.get(url, params={"revision": revision}).raise_for_status().json()["decisions"]
        assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0


_FINAL = gate.says(GOOD)
_LIMIT = 128 * 1024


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
    assert seen[-1]["max_tokens"] == 8192 - 512 - len(seen.tokenized[-1]) // 2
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
