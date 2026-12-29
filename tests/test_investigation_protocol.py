"""Synthetic investigations across the decision, MCP and model boundaries."""
import json
import sys
from types import SimpleNamespace

import pytest

from app import db
from app.services import desktop_model_trial as models, official_review_host, official_review_wire as wire
from app.services.decisions import evidence, import_queue, investigate
from app.services.official_review_gateway import OfficialReviewProvider
from test_automatic_table_import import preview
from test_decisions_import_queue import first_endpoints
from test_decisions_review import runtime  # noqa: F401
import test_official_review_mcp as gate
from test_official_review_submit import GOOD, SPEC, _both
from test_official_review_tools import FILES, GROUP, NODE, PROFILE, _schema, calls


class Host(gate.Host):
    def available(self):
        return None

    def run(self, material, **kwargs):
        self.prompt = material
        return super().run(material, **kwargs)


def _agent(replies, *, budget=None, change_answer=None, verdict=SPEC):
    reads = []

    def read(binding, target):
        reads.append(target["target"])
        return evidence.Finding("合成原格 SYN-002", {}, (("source", 2, 1),), False)

    def script(session):
        answer = session.review(prompt=host.prompt)
        return change_answer(answer) if change_answer else answer

    class Provider(OfficialReviewProvider):
        def review_counterparty(self, *args, **kwargs):
            return super().review_counterparty(*args, tool_budget=budget, **kwargs)

    host = Host(script)
    tool = evidence.Tool(300, read, "读本题原格", _schema())
    with gate._model(replies) as (port, seen):
        provider = Provider({gate.MODEL: ("127.0.0.1", port)}, host, wire.CHAT)
        result = investigate.agent(provider, SimpleNamespace(first={}), "合成卷宗", "去向",
                                   {"R1": "甲", "R2": "乙", "DEFER": "待核"}, {GROUP: tool},
                                   {GROUP: tool.target_schema}, {}, lambda: True, require_confidence=True,
                                   verdict=verdict)
    return result, provider, reads, seen


def test_refusal_then_one_read_then_submission_counts_only_evidence():
    result, provider, reads, seen = _agent([calls(GROUP, "G9"), calls(GROUP, "G2", "c2"),
                                            calls(wire.SUBMIT, GOOD, "c3")])
    assert reads == ["G2"] and result.answer == "R1" and len(seen) == 3
    assert "未执行" in seen[1]["messages"][-1]["content"]
    assert seen[2]["messages"][-1]["content"] == "合成原格 SYN-002"
    counts = result.counts
    assert counts["review_tool_calls"] == 3 and counts["review_tool_refused"] == 1
    assert counts["review_tools_executed"] == counts["review_tools_forwarded"] == 1
    assert provider.last_review_tool_progress == (1, 1)


@pytest.mark.parametrize("last,stage,reason", [
    (gate._stream(gate._chunk({"content": "{"}, "length")), "native_stream_incomplete", "investigation_interrupted"),
    (b"data: broken\n\n", "native_stream_unreadable", "investigation_unserved"),
    (gate.says([]), "proposal_shape_invalid", "investigation_reply_invalid"),
    (calls(wire.SUBMIT, GOOD, "c3"), "native_stream_rejected", "investigation_reply_invalid"),
], ids=["incomplete", "unreadable", "invalid", "withdrawn"])
def test_failed_early_answer_retry_keeps_the_path_and_counts_a_result_once(last, stage, reason):
    result, provider, reads, seen = _agent([calls(GROUP, "G2"), gate.says(GOOD), last])
    assert reads == ["G2"] and len(seen) == 3 and "tools" not in seen[2]
    assert result.answer is None and result.reason == reason and provider.official_review_receipt is None
    assert result.counts["review_stage_" + stage] == result.counts["review_early_answer"] == 1
    assert result.counts["review_terminal_matched"] == 0
    assert provider.last_review_tool_progress == (1, 1)


@pytest.mark.parametrize("verdict", [SPEC, None])
def test_gateway_host_mismatch_is_retryable_even_after_a_corrected_submission(verdict):
    replies = [calls(wire.SUBMIT, {**GOOD, "basis": []}), calls(wire.SUBMIT, GOOD, "c2")] if verdict else [
        gate.says({"answer": "R1", "confidence": 0.8})]
    result, provider, reads, _ = _agent(replies, change_answer=lambda _: '{"answer":"R2"}', verdict=verdict)
    assert (result.reason, result.stage) == ("investigation_unserved", "host_terminal_mismatch")
    assert result.counts["review_verdict_refused"] == int(verdict is not None)
    assert result.counts["review_stage_host_terminal_mismatch"] == 1 and not reads
    assert provider.last_review_tool_progress == (0, 0) and provider.official_review_receipt is None


@pytest.mark.parametrize("name,bad,stage,path,tries", [
    # A tool's arguments may be corrected twice in a row; a final answer once.
    (GROUP, {"target": "G9"}, "tool_arguments_invalid", "review_tool_refused", 3),
    (wire.SUBMIT, {**GOOD, "basis": []}, "verdict_invalid", "review_verdict_refused", 2),
])
def test_refusals_past_their_limit_end_the_review_without_a_read(name, bad, stage, path, tries):
    result, provider, reads, seen = _agent([calls(name, bad, f"c{number}") for number in range(tries)], budget=1)
    assert result.reason == "investigation_reply_invalid" and result.counts["review_stage_" + stage] == 1
    assert result.counts[path] == tries and not reads and len(seen) == tries
    assert provider.last_review_tool_progress == (0, 0) and provider.official_review_receipt is None


def test_submission_does_not_spend_the_read_budget_and_the_forced_turn_has_no_tool():
    result, provider, reads, seen = _agent([calls(wire.SUBMIT, {**GOOD, "answer": "R9"}),
                                            calls(GROUP, "G2", "c2"), gate.says(GOOD)], budget=1)
    assert result.answer == "R1" and reads == ["G2"] and len(seen) == 3
    assert "tools" in seen[1] and "tools" not in seen[2]
    assert seen[2]["json_schema"] == next(t["function"]["parameters"] for t in seen[0]["tools"]
                                          if t["function"]["name"].endswith(wire.SUBMIT))
    assert result.counts["review_verdict_refused"] == result.counts["review_final_constrained"] == 1
    assert provider.last_review_tool_progress == (1, 1)


@pytest.mark.parametrize("failed", [False, True])
def test_plain_investigation_also_records_forced_answer_mode(failed):
    # The import queue lends evidence tools without a submit_verdict tool.
    final = b"data: broken\n\n" if failed else gate.says({"answer": "R1", "confidence": .75})
    result, _, reads, seen = _agent([calls(GROUP, "G2"), final], budget=1, verdict=None)
    assert reads == ["G2"] and "json_schema" in seen[1] and "tools" not in seen[1]
    assert result.reason == ("investigation_unserved" if failed else None)
    assert result.counts["review_final_constrained"] == 1 and result.counts["review_early_answer"] == 0
    assert result.counts["review_tools_executed"] == result.counts["review_tools_forwarded"] == 1


@pytest.mark.parametrize("call", [calls(GROUP, "G9", "c2"), calls(wire.SUBMIT, GOOD, "c2")], ids=["bad-target", "submit"])
def test_withdrawn_tools_cannot_be_called_even_to_submit_or_to_get_a_refusal(call):
    result, provider, reads, seen = _agent([calls(GROUP, "G2"), call], budget=1)
    assert reads == ["G2"] and len(seen) == 2 and "tools" not in seen[1]
    assert (result.reason, result.stage) == ("input_over_budget", "tool_budget_exceeded")
    assert result.counts["review_tool_refused"] == 0 and provider.official_review_receipt is None


def test_mixed_calls_after_a_refusal_are_never_run():
    result, provider, reads, seen = _agent([calls(GROUP, "G9"),
                                            _both((GROUP, {"target": "G2"}), (wire.SUBMIT, GOOD))])
    assert result.reason == "investigation_mixed_turn" and result.counts["review_stage_native_parallel_calls"] == 1
    assert result.counts["review_tool_refused"] == 1 and not reads and len(seen) == 2
    assert provider.last_review_tool_progress == (0, 0)


@pytest.mark.parametrize("retry", [False, True], ids=["invalid-calls-past-the-limit", "unreadable-followup"])
def test_same_preview_retries_a_broken_exchange_but_not_invalid_calls_past_the_limit(client, make_case, runtime, retry):
    raw = ("标记,另列,交易时间,交易金额,账号,对方账号,对方户名\n"
           "J,SYN-B,2026-01-01 10:00:00,100.25,SYN-A,SYN-C,乙\n"
           "D,SYN-D,2026-01-01 10:05:00,22.50,SYN-A,SYN-E,丙\n").encode()
    host = Host(lambda session: session.review(prompt=host.prompt))
    bad = {"column": 1, "other": 1}
    blind = gate.says({"choice": "NONE"})
    # Two judges sure that they can't tell are reviewed as well: the second column has a review of its own.
    beside = [blind, calls(wire.SUBMIT, {"answer": "NONE", "basis": ["HEADING"]}, "b1")]
    first = [blind, calls("compare_columns", bad), *([b"data: broken\n\n"] if retry else [
        calls("compare_columns", bad, "c2"), calls("compare_columns", bad, "c3")])]
    again = [blind, calls("compare_columns", {"column": 1, "other": 2}),
             calls(wire.SUBMIT, {"answer": "NONE", "basis": ["HEADING"]}, "c2")] if retry else []
    replies = [*first, *beside, *again]
    def choose(tag, material, question, options):
        return models.Choice("direction" if tag == "d1-2b" and question.startswith("第1列") else "NONE", .95)

    with gate._model(replies) as (port, seen), first_endpoints(choose) as endpoints:
        provider = OfficialReviewProvider({**endpoints, gate.MODEL: ("127.0.0.1", port)}, host, wire.CHAT)
        runtime(provider)
        case = make_case()
        view = preview(client, case, raw)
        assert import_queue.settle(client.app, 15)
        [row] = db.q_raw("select outcome, reason, counts_json from model_attempts where case_id=? "
                         "and position like '%:c1'", [case])
        counts = json.loads(row["counts_json"])
        if retry:
            assert (row["outcome"], row["reason"]) == ("failed", "investigation_unserved")
            assert counts["review_stage_native_stream_unreadable"] == 1 and counts["review_tool_refused"] == 1
        else:
            assert (row["outcome"], row["reason"]) == ("undecided", "investigation_reply_invalid")
            assert counts["review_stage_tool_arguments_invalid"] == 1 and counts["review_tool_refused"] == 3
        assert counts["review_tools_executed"] == counts["review_tools_forwarded"] == 0
        assert "两个不同的列号" in seen[len(first) - 1]["messages"][-1]["content"]
        # Nothing was asked again by itself, and the second column's review came to its own end.
        assert len(seen) == len(first) + len(beside)
        [other] = db.q_raw("select reason, counts_json from model_attempts where case_id=? and position like '%:c2'", [case])
        assert other["reason"] == "review_abstained" and json.loads(other["counts_json"])["review_terminal_matched"] == 1
        url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
        revision = view["ready_evidence"]["revision"]
        ask = {"revision": revision, "member_path": "table.csv", "header_row": 1, "field": "C1"}
        assert client.post(url, json=ask).raise_for_status().json() == {"queued": retry}
        assert import_queue.settle(client.app, 15) and len(seen) == len(first) + len(beside) + len(again)
        if retry:
            assert "不同2" in seen[-1]["messages"][-1]["content"]
            [renewed] = db.q_raw("select reason, counts_json from model_attempts where case_id=? "
                                 "and position like '%:c1'", [case])
            assert renewed["reason"] == "review_abstained"
            fresh = json.loads(renewed["counts_json"])
            assert fresh["review_tool_refused"] == 0 and fresh["review_terminal_matched"] == 1
            assert fresh["review_tools_executed"] == fresh["review_tools_forwarded"] == 1
        assert not client.get(url, params={"revision": revision}).raise_for_status().json()["decisions"]
        assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0


def test_a_boolean_in_the_host_terminal_does_not_match_a_numeric_confidence():
    answer = {**GOOD, "confidence": 1.0}
    result, provider, _, _ = _agent([calls(wire.SUBMIT, answer)],
                                     change_answer=lambda text: json.dumps({**json.loads(text), "confidence": True}))
    assert result.reason == "investigation_unserved" and result.stage == "host_terminal_mismatch"
    assert provider.official_review_receipt is None


def test_counterparty_rivals_cannot_read_a_stale_question(client, make_case, monkeypatch):
    from app.services.decisions import evidence_pair, evidence_trace
    from test_decisions_evidence_trace import _counterparty_case

    _, binding = _counterparty_case(client, make_case)
    tool = evidence_trace.COUNTERPARTY_TOOLS["same_amount_rivals"]
    target = {"window": "day"}
    with pytest.raises(evidence.Unavailable, match="stale"):
        tool.run({**binding, "candidate": [3, 0, 3]}, target)
    monkeypatch.setattr(evidence_pair, "load", lambda *_a, **_kw: pytest.fail("read after revocation"))
    with pytest.raises(evidence.Unavailable, match="stale"):
        tool.run({**binding, "analysis_revision": "expired"}, target)


@pytest.mark.parametrize("official", [False, pytest.param(True, marks=pytest.mark.skipif(
    not (FILES and NODE) or sys.platform not in ("darwin", "win32"), reason="needs the reviewed Harness installation"))])
def test_registered_procedure_presents_the_bound_question_and_returns_evidence(client, make_case, monkeypatch, official):
    from app.services.decisions import evidence_pair, evidence_trace, procedures
    from test_decisions_evidence_trace import _counterparty_case, _OWN

    case, binding = _counterparty_case(client, make_case)
    [record] = evidence_pair.load(case, [binding["record_id"]], neighbours=False).records
    entry, _, cells = evidence_pair.originals(case, [record], allow_document_header=True)[int(record.id)]
    row = evidence_trace.CounterpartyRow(entry["member_path"], entry["header_scope"], entry["source_row"],
                                         record.source, cells, *binding["candidate"], _OWN, "out", "100.00", "CNY",
                                         "2026-01-05 11:00:00")
    dossier = evidence_trace.counterparty_dossier(row)
    spec = evidence_trace.counterparty_spec(row, dossier)
    tools = evidence_trace.COUNTERPARTY_TOOLS
    submit = {"answer": "DEFER", "basis": ["C3"], "confidence": 0.5, "excluded": []}

    def ask():
        return investigate.agent(provider, SimpleNamespace(first={}), dossier.text, "是不是对方",
                                 evidence_trace.COUNTERPARTY_OPTIONS, tools,
                                 {key: tool.target_schema for key, tool in tools.items()}, binding,
                                 lambda: True, require_confidence=True, verdict=spec)

    host = (official_review_host.ReviewHost(FILES, NODE, PROFILE) if official else
            Host(lambda session: session.review(prompt=host.prompt)))
    with gate._model([calls("counterpart_cells", {}), calls(wire.SUBMIT, submit, "c2")]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host, wire.CHAT)
        result = ask()
        assert result.answer == "DEFER" and result.verdict.basis == ("C3",)
        prompt = seen[0]["messages"][0]["content"]
        assert prompt.count(procedures.block("trace-counterparty")) == 1
        assert dossier.text in prompt and "disable-model-invocation" not in prompt
        assert "仍有工具" in prompt and "工具全部撤下" in prompt and "原第3行" in seen[1]["messages"][-1]["content"]
        assert "写的对方是别人" in seen[1]["messages"][-1]["content"]
        assert result.counts["review_tools_executed"] == result.counts["review_tools_forwarded"] == 1
        assert _OWN not in json.dumps(provider.official_review_receipt)
        monkeypatch.setitem(procedures.REGISTRY, "trace-counterparty", "0" * 64)
        refused = ask()
        assert refused.reason == "investigation_tool_failed" and refused.counts["review_stage_procedure_mismatch"] == 1
        assert len(seen) == 2


def test_revocation_before_the_early_retry_keeps_the_first_path():
    # The first answer has arrived, but the grant expires before a retry can be sent.
    host = Host(lambda session: session.review(prompt=host.prompt))
    tool = evidence.Tool(300, lambda *_: pytest.fail("unexpected read"), "查证", _schema())
    with gate._model([gate.says(GOOD)]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host, wire.CHAT)
        result = investigate.agent(provider, SimpleNamespace(first={}), "合成卷宗", "去向",
                                   {"R1": "甲", "R2": "乙", "DEFER": "待核"}, {GROUP: tool},
                                   {GROUP: tool.target_schema}, {}, lambda: not seen, require_confidence=True,
                                   verdict=SPEC)
    assert result.reason == "stale" and len(seen) == 1 and provider.official_review_receipt is None
    assert result.counts["review_early_answer"] == 1 and result.counts["review_terminal_matched"] == 0
