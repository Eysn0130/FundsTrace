"""Product evidence tools lent to one review: listed, checked, run, receipted and budgeted by the gate."""
import json
import os
from pathlib import Path
import sys
from threading import Event, Thread

import pytest

from app.services import desktop_model_trial as models, official_review_gateway as gateway, official_review_host as host, official_review_wire as wire
from app.services.official_review_gateway import OfficialReviewProvider
import test_official_review_mcp as gate

GROUP = "interval_closure"
STEP = "balance_recount"
TARGETS = ("G1", "G2")
FILES, NODE = os.environ.get("FUNDS_TRACE_REVIEW_FILES"), os.environ.get("FUNDS_TRACE_REVIEW_NODE")
PROFILE = Path(__file__).resolve().parents[1] / "desktop/review-runtime/profile"
# The end of every correction line: how often a call may still be corrected.
CORRECT = "请按工具说明改正后再调用；连续3次或累计5次不合规，本次复核即结束。"


def _schema(targets=TARGETS):
    return {"type": "object", "additionalProperties": False, "required": ["target"],
            "properties": {"target": {"type": "string", "enum": list(targets)}}}


def _tool(name=GROUP, targets=TARGETS, run=None, description="Count the synthetic group's interval closure.",
          schema=None):
    calls = []

    def default(arguments):
        calls.append(arguments.get("target", arguments))
        return f"{name}:{arguments.get('target', '')}:合成结论", {"reason": "closed", "rows": 2}

    tool = wire.ReviewTool(name, description, _schema(targets) if schema is None else schema, run or default)
    return tool, calls


def calls(name, target, call_id="call_1"):
    arguments = target if isinstance(target, dict) else {"target": target}
    call = {"index": 0, "id": call_id, "type": "function",
            "function": {"name": "mcp__fundstrace__" + name, "arguments": json.dumps(arguments)}}
    return gate._stream(gate._chunk({"role": "assistant", "content": None, "tool_calls": [call]}),
                        gate._chunk({}, "tool_calls"), gate._USAGE, "[DONE]")


def hands_in(answer, *basis, call_id="call_9"):
    """The final answer of an import investigation, on the lines it rests on: the heading where none is named."""
    return calls(wire.SUBMIT, {"answer": answer, "basis": list(basis) or ["HEADING"]}, call_id)


def _definition(tool):
    return {"type": "function", "function": {"name": "mcp__fundstrace__" + tool.name, "description": tool.description,
                                             "parameters": tool.input_schema}}


def _round(name, target, text, call_id="call_1"):
    arguments = target if isinstance(target, dict) else {"target": target}
    return [{"role": "assistant", "content": None, "tool_calls": [{
                "id": call_id, "type": "function",
                "function": {"name": "mcp__fundstrace__" + name, "arguments": gate._compact(arguments)}}]},
            {"role": "tool", "content": text, "tool_call_id": call_id}]


def _request(turns, tools, *, pages=()):
    """The host's request: every tool by the name the model sees, as the pinned host sorts them."""
    request = gate._native_request(turns, pages=pages)
    request["tools"] = sorted(request.get("tools", []) + [_definition(tool) for tool in tools],
                              key=lambda item: item["function"]["name"])
    return request


def _review(replies, tools, *, offers=None, window=None, tokens_per_character=0.5, **options):
    """A review that lends `tools`; by default it registers no source page."""
    offers = {} if offers is None else offers
    source = gate.Source()
    with gate._model(replies, tokens_per_character) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                          gate.Host(gate.Session.review, context_window=window), wire.CHAT)
        try:
            answer = provider.review_counterparty(gate.PROMPT, offers, source.read if offers else None,
                                                  (lambda: None), gate.BINDING if offers else None, tools=tools,
                                                  **options)
        except models.ProviderError:
            answer = None
    return answer, provider, seen


def test_a_lent_tool_is_listed_called_once_and_receipted():
    tool, ran = _tool()
    answer, provider, seen = _review([calls(GROUP, "G2"), gate.says(gate.ANSWER)], (tool,))

    assert (answer, provider.last_review_stage, ran) == (gate.ANSWER, "terminal_matched", ["G2"])
    text = f"{GROUP}:G2:合成结论"
    assert seen == [gate._sent(_request([gate.USER], [tool])),
                    gate._sent(_request([gate.USER, *_round(GROUP, "G2", text)], [tool]))]
    receipt = provider.official_review_receipt
    assert receipt["tools_lent"] == [GROUP] and receipt["tool_count"] == 1 and receipt["tool_budget"] == 2
    [call] = receipt["tool_calls"]
    assert {key: call[key] for key in ("tool", "target", "result_chars", "summary", "mcp_method")} == {
        "tool": GROUP, "target": {"target": "G2"}, "result_chars": len(text), "summary": {"reason": "closed", "rows": 2},
        "mcp_method": "tools/call"}
    assert call["result_sha256"] == gate._digest(text) and "witness" not in receipt


def test_tools_ride_beside_the_source_pages_in_one_listing():
    tool, _ = _tool()
    answer, provider, seen = _review([gate.asks("P17"), calls(GROUP, "G1", "call_2"), gate.says(gate.ANSWER)],
                                     (tool,), offers=gate.OFFERS)

    assert answer == gate.ANSWER
    assert seen[0] == gate._sent(_request([gate.USER], [tool], pages=tuple(gate.OFFERS)))
    receipt = provider.official_review_receipt
    assert receipt["witness"]["page"] == "P17" and [call["target"] for call in receipt["tool_calls"]] == [{"target": "G1"}]
    assert receipt["tool_count"] == 2
    assert provider.last_review_tool_progress == (1, 1)


def test_a_tool_the_review_did_not_lend_closes_it():
    tool, ran = _tool()
    answer, provider, _ = _review([calls("other_tool", "G1"), gate.says(gate.ANSWER)], (tool,))

    assert (answer, ran, provider.last_review_stage) == (None, [], "native_stream_rejected")
    assert provider.last_review_tool_progress == (0, 0)


def test_a_target_outside_the_lent_schema_is_answered_with_its_rule_and_spends_no_budget():
    # The model's server does not hold a call to the tool's schema: the gate refuses it with one fixed line,
    # runs nothing, and the next call may still use the whole budget.
    tool, ran = _tool()
    answer, provider, seen = _review([calls(GROUP, "G9"), calls(GROUP, "G2", "call_2"), gate.says(gate.ANSWER)],
                                     (tool,), tool_budget=1)

    assert (answer, ran) == (gate.ANSWER, ["G2"])
    refusal = seen[1]["messages"][-1]["content"]
    assert refusal == f"{GROUP} 未执行：target 须是所列取值之一：G1、G2。{CORRECT}"
    receipt = provider.official_review_receipt
    assert receipt["tool_refused"] == 1 and receipt["tool_count"] == 2
    assert receipt["tools_executed"] == receipt["tools_forwarded"] == 1
    assert provider.last_review_tool_progress == (1, 1)
    assert receipt["tool_calls"][0]["target"] == {"refused_shape": {"fields": {"target": {"type": "str", "length": 2}},
                                                                    "other_keys": 0}}
    assert receipt["tool_calls"][0]["summary"] == {"refused": True} and "G9" not in json.dumps(receipt)


def _wrong(count, first=1):
    return [calls(GROUP, f"G{9 - number % 2}", f"call_{number}") for number in range(first, first + count)]


def test_a_call_may_be_corrected_twice_in_a_row_and_the_third_closes_the_review():
    tool, ran = _tool()
    answer, provider, seen = _review([*_wrong(2), calls(GROUP, "G2", "call_3"), gate.says(gate.ANSWER)], (tool,),
                                     tool_budget=1)

    # Two corrections spend no budget: the one call the budget allows still runs.
    assert (answer, ran) == (gate.ANSWER, ["G2"])
    assert [turn["messages"][-1]["content"].endswith(CORRECT) for turn in seen[1:3]] == [True, True]
    receipt = provider.official_review_receipt
    assert (receipt["tool_refused"], receipt["tools_executed"], receipt["tool_count"]) == (2, 1, 3)

    answer, provider, _ = _review([*_wrong(3), gate.says(gate.ANSWER)], (tool,))
    assert (answer, ran, provider.last_review_stage) == (None, ["G2"], "tool_arguments_invalid")
    assert provider.last_review_paths["tool_refused"] == 3


def test_corrections_are_limited_over_the_whole_review_too():
    # A good call between two wrong ones starts the row anew; the count over the review goes on.
    targets = tuple(f"G{number}" for number in range(1, 7))

    def replies(wrong):
        script = []
        for number in range(wrong):
            script += _wrong(1, 2 * number + 1) + [calls(GROUP, targets[number], f"call_{2 * number + 2}")]
        return script

    tool, ran = _tool(targets=targets)
    answer, provider, _ = _review([*replies(wire.CORRECTIONS), gate.says(gate.ANSWER)], (tool,), tool_budget=9)
    assert (answer, ran) == (gate.ANSWER, list(targets[:wire.CORRECTIONS]))
    assert provider.official_review_receipt["tool_refused"] == wire.CORRECTIONS

    tool, ran = _tool(targets=targets)
    answer, provider, _ = _review([*replies(wire.CORRECTIONS), *_wrong(1, 99), gate.says(gate.ANSWER)], (tool,),
                                  tool_budget=9)
    assert (answer, provider.last_review_stage) == (None, "tool_arguments_invalid")
    assert provider.last_review_paths["tool_refused"] == wire.CORRECTIONS + 1


@pytest.mark.parametrize("sent", [False, True])
def test_failed_followup_counts_only_completed_work_and_next_review_starts_clean(monkeypatch, sent):
    from app.services import official_review_gateway as gateway

    class FailedFollowup(gateway.HTTPConnection):
        def request(self, method, path, body, headers):
            self.followup = json.loads(body)["messages"][-1]["role"] == "tool"
            if self.followup and not sent:
                raise OSError("synthetic failure before sending")
            return super().request(method, path, body, headers)

        def getresponse(self):
            response = super().getresponse()
            if self.followup:
                response.close()
                raise TimeoutError
            return response

    monkeypatch.setattr(gateway, "HTTPConnection", FailedFollowup)
    tool, ran = _tool()
    replies = [calls(GROUP, "G1")] + [gate.says(gate.ANSWER)] * (1 + int(sent))
    with gate._model(replies) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, gate.Host(gate.Session.review), wire.CHAT)
        with pytest.raises(models.ProviderError):
            provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None, tools=(tool,))
        assert ran == ["G1"] and len(seen) == 1 + int(sent)
        assert provider.official_review_receipt is None and provider.last_review_tool_progress == (1, int(sent))
        assert provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None, tools=(tool,)) == gate.ANSWER
        assert provider.official_review_receipt["tool_count"] == 0 and provider.last_review_tool_progress == (0, 0)


def test_the_last_call_the_budget_allows_withdraws_the_tools_and_constrains_the_answer():
    tool, _ = _tool()
    schema = {"type": "object", "additionalProperties": False, "required": ["account_column"],
              "properties": {"account_column": {"type": "string", "enum": ["C17", "C18"]}}}
    answer, provider, seen = _review([calls(GROUP, "G1"), gate.says(gate.ANSWER)], (tool,), tool_budget=1,
                                     answer_schema=schema)

    assert answer == gate.ANSWER
    final = seen[1]
    assert "tools" not in final and final["json_schema"] == schema
    receipt = provider.official_review_receipt
    assert receipt["native_turns"][1]["tools_withdrawn"] is True
    assert receipt["forwarding"]["answer_format"]["mode"] == "json_schema"


def test_a_call_beyond_the_budget_closes_the_review():
    tool, ran = _tool()
    answer, provider, _ = _review([calls(GROUP, "G1"), calls(GROUP, "G2", "call_2"), gate.says(gate.ANSWER)],
                                  (tool,), tool_budget=1)

    assert (answer, provider.last_review_stage, ran) == (None, "tool_budget_exceeded", ["G1"])


DEEP = [1]
for _ in range(20):
    DEEP = [DEEP]


class _Failure(Exception):
    def __init__(self, code):
        super().__init__("synthetic detail that must not reach the receipt")
        self.code = code


FAILED = (f"{GROUP} 这一次没有查成，是工具自身的原因，不等于没有查到。不要用同样的参数再查；"
          "可换参数、改用其他工具，或按已取得的证据作答。")


@pytest.mark.parametrize("outcome,code", [
    (RuntimeError("synthetic detail"), "unclassified"), (_Failure("outside_limits"), "outside_limits"),
    (_Failure("Not A Code!"), "unclassified"), (("", {}), "result_shape"), (("text", {"raw": "x" * 2000}), "result_shape"),
    (("text", "not a summary"), "result_shape"), (None, "result_shape"), (("text", {}, "more"), "result_shape"),
    (("text", {"n": float("nan")}), "result_shape"), (("text", {1: "integer key"}), "result_shape"),
    (("\ud800", {}), "result_shape"), (("text", {"deep": DEEP}), "result_shape")])
def test_a_call_that_fails_or_answers_out_of_shape_is_told_of_and_the_review_goes_on(outcome, code):
    ran = []

    def run(arguments):
        ran.append(arguments["target"])
        if arguments["target"] != "G1":
            return "合成结论", {"rows": 1}
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    tool, _ = _tool(run=run)
    answer, provider, seen = _review(
        [calls(GROUP, "G1"), calls(GROUP, "G1", "call_2"), calls(GROUP, "G2", "call_3"), gate.says(gate.ANSWER)],
        (tool,), tool_budget=4)

    # The call that failed is told of in one fixed line, and again without being run when it is repeated. Another
    # call of the same tool is still answered.
    assert (answer, ran) == (gate.ANSWER, ["G1", "G2"])
    assert [turn["messages"][-1]["content"] for turn in seen[1:4]] == [FAILED, FAILED, "合成结论"]
    receipt = provider.official_review_receipt
    assert (receipt["tool_unavailable"], receipt["tools_executed"], receipt["tool_refused"]) == (2, 1, 0)
    assert [call["summary"] for call in receipt["tool_calls"][:2]] == [
        {"unavailable": True, "failed": True, "code": code}] * 2
    # The failure is recorded once, with the tool's name and its fixed code; the repeated call adds a line, not a failure.
    assert receipt["tool_failures"] == [[GROUP, code]] == provider.last_review_paths["tool_failures"]
    # Nothing of the error, of the arguments or of a result is in what the model read or in the receipt.
    assert "synthetic detail" not in json.dumps(receipt) + json.dumps(seen[1:3], ensure_ascii=False)


def test_a_changed_original_still_ends_the_review_from_a_tool_the_answer_rests_on():
    def run(arguments):
        raise _Failure("source_changed")

    tool, _ = _tool(run=run)
    answer, provider, _ = _review([calls(GROUP, "G1"), gate.says(gate.ANSWER)], (tool,))

    assert (answer, provider.last_review_stage, provider.last_tool_failure) == (None, "tool_failed", "source_changed")
    assert provider.last_review_paths["tool_failures"] == [[GROUP, "source_changed"]]


def test_a_review_whose_calls_keep_failing_ends_as_a_failed_tool_and_cannot_go_round():
    ran = []

    def run(arguments):
        ran.append(arguments["target"])
        raise RuntimeError("synthetic detail")

    tool, _ = _tool(run=run)
    replies = [calls(GROUP, target, f"call_{number}") for number, target in enumerate(("G1", "G2", "G1", "G2", "G1"), 1)]
    answer, provider, seen = _review([*replies, gate.says(gate.ANSWER)], (tool,), tool_budget=9)

    # Three lines at most, the repeated calls among them: the fourth ends the review. Only two calls were ever run.
    assert (answer, provider.last_review_stage, provider.last_tool_failure) == (None, "tool_failed", "unclassified")
    assert ran == ["G1", "G2"] and len(seen) == wire.UNAVAILABLE_ANSWERS + 1
    assert provider.last_review_paths["tool_unavailable"] == wire.UNAVAILABLE_ANSWERS + 1
    # Two failures, and the line that ended the review.
    assert provider.last_review_paths["tool_failures"] == [[GROUP, "unclassified"]] * 3


WITHHELD = f"{GROUP} 的结果放不进剩余篇幅，未送达。工具已收回，请按已取得的证据作答；证据不足时选待核项。"


def test_a_tool_result_too_large_for_the_model_is_kept_out_whole_and_the_review_answers():
    # Never cut, and no longer the end of the review: the model is told, loses its tools and answers.
    tool, ran = _tool(run=lambda arguments: ("合" * 40000, {}))
    answer, provider, seen = _review([calls(GROUP, "G1"), gate.says(gate.ANSWER)], (tool,), tool_budget=3)

    assert (answer, provider.last_review_stage) == (gate.ANSWER, "terminal_matched")
    assert seen[1]["messages"][-1]["content"] == WITHHELD and "tools" not in seen[1]
    receipt = provider.official_review_receipt
    assert (receipt["tool_withheld"], receipt["tools_executed"], receipt["tools_forwarded"]) == (1, 0, 0)
    assert receipt["tool_calls"][0]["summary"] == {"withheld": True, "withheld_bytes": 120000}
    assert receipt["native_turns"][1]["withdrawn_because"] == "window"
    assert provider.last_review_tool_progress == (0, 0)


def test_a_call_after_the_window_was_found_full_closes_the_review():
    tool, _ = _tool(run=lambda arguments: ("合" * 40000, {}))
    answer, provider, _ = _review([calls(GROUP, "G1"), calls(GROUP, "G2", "call_2")], (tool,), tool_budget=3)

    assert (answer, provider.last_review_stage) == (None, "tool_budget_exceeded")


def _decision(replies, tools, *, tokens_per_character, **options):
    """A background decision's review: the model server counts every turn's text."""
    with gate._model(replies, tokens_per_character) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                          gate.Host(gate.Session.review, context_window=wire.CONTEXT), wire.CHAT)
        provider.begin_decision()
        try:
            answer = provider.review_counterparty(gate.PROMPT, {}, None, (lambda: None), None, tools=tools, **options)
        except models.ProviderError:
            answer = None
    return answer, provider, seen


def test_the_tools_are_withdrawn_before_the_window_fills_and_the_final_answer_keeps_its_share():
    # Each result fills about a third of the window. After the second, a third could not come in and still leave
    # the final answer its share: the tools are withdrawn and the model answers on what it read.
    size = (wire.CONTEXT - gateway._TEMPLATE_ALLOWANCE) // 3
    tool = wire.ReviewTool(GROUP, "Count the synthetic group's interval closure.", _schema(),
                           lambda arguments: ("合" * size, {"rows": 1}), limit=size)
    schema = {"type": "object", "additionalProperties": False, "required": ["answer"],
              "properties": {"answer": {"type": "string", "enum": ["YES", "NO"]}}}
    answer, provider, seen = _decision(
        [calls(GROUP, "G1"), calls(GROUP, "G2", "call_2"), gate.says({"answer": "YES"})], (tool,),
        tokens_per_character=1, tool_budget=9, answer_schema=schema)

    assert (answer, provider.last_review_stage) == ({"answer": "YES"}, "terminal_matched")
    assert "tools" in seen[1] and "tools" not in seen[2] and seen[2]["json_schema"] == schema
    receipt = provider.official_review_receipt
    turns = receipt["native_turns"]
    assert turns[2]["withdrawn_because"] == "window" and "withdrawn_because" not in turns[1]
    assert (receipt["tools_executed"], receipt["tool_withheld"]) == (2, 0)
    # Every turn's receipt says what the model server counted, and the last still has the final answer's share.
    counted = [turn["window_tokens"] for turn in turns]
    assert counted == sorted(counted) and wire.CONTEXT - gateway._TEMPLATE_ALLOWANCE - counted[-1] >= wire.FINAL_ANSWER_TOKENS
    assert seen[2]["max_tokens"] >= wire.FINAL_ANSWER_TOKENS


def test_a_result_that_would_take_the_final_answers_share_is_kept_out():
    # It would fit the window, but not beside the answer that must follow it.
    size = wire.CONTEXT - gateway._TEMPLATE_ALLOWANCE - wire.FINAL_ANSWER_TOKENS
    tool = wire.ReviewTool(GROUP, "Count the synthetic group's interval closure.", _schema(),
                           lambda arguments: ("合" * size, {"rows": 1}), limit=300)
    answer, provider, seen = _decision([calls(GROUP, "G1"), gate.says(gate.ANSWER)], (tool,),
                                       tokens_per_character=1, tool_budget=9)

    assert answer == gate.ANSWER and seen[1]["messages"][-1]["content"] == WITHHELD
    assert provider.official_review_receipt["tool_withheld"] == 1


def test_the_same_call_again_is_pointed_to_its_result_and_not_run_twice():
    # Seen with the real model: it asks the same thing again and again. The result is not delivered twice, and
    # the repeat still spends the budget, so the review cannot go round for ever.
    tool, ran = _tool()
    answer, provider, seen = _review(
        [calls(GROUP, "G1"), calls(GROUP, "G1", "call_2"), calls(GROUP, "G2", "call_3"), gate.says(gate.ANSWER)],
        (tool,), tool_budget=3)

    assert (answer, ran) == (gate.ANSWER, ["G1", "G2"])
    assert seen[2]["messages"][-1]["content"] == (
        f"{GROUP} 用同样的参数已在第 1 次调用查过，结果同前，不再重复。请换参数、改用其他工具，或按已取得的证据作答。")
    receipt = provider.official_review_receipt
    assert (receipt["tool_repeated"], receipt["tools_executed"], receipt["tool_count"]) == (1, 2, 3)
    assert receipt["tool_calls"][1]["summary"] == {"repeated": True, "of": 1}
    # The third call was the last the budget allowed: the answer came without tools.
    assert "tools" not in seen[3]


def test_a_second_repeat_withdraws_the_tools_and_the_model_answers():
    tool, ran = _tool()
    answer, provider, seen = _review(
        [calls(GROUP, "G1"), calls(GROUP, "G1", "call_2"), calls(GROUP, "G1", "call_3"), gate.says(gate.ANSWER)],
        (tool,), tool_budget=9)

    assert (answer, ran) == (gate.ANSWER, ["G1"])
    assert "tools" in seen[2] and "tools" not in seen[3]
    receipt = provider.official_review_receipt
    assert receipt["tool_repeated"] == wire.REPEATS and receipt["native_turns"][3]["withdrawn_because"] == "repeat"


class _Busy(Exception):
    code = "busy"


def test_a_failure_that_may_pass_is_tried_again_before_it_counts(monkeypatch):
    monkeypatch.setattr(gateway, "_RETRY_PAUSES", (0, 0))
    tries = []

    def run(arguments):
        tries.append(arguments["target"])
        if len(tries) < 3:
            raise _Busy
        return "合成结论", {"rows": 1}

    tool, _ = _tool(run=run)
    answer, provider, _ = _review([calls(GROUP, "G1"), gate.says(gate.ANSWER)], (tool,))

    assert (answer, tries) == (gate.ANSWER, ["G1"] * 3)
    assert provider.official_review_receipt["tools_executed"] == 1


def test_a_tool_the_review_needs_that_stays_busy_is_tried_three_times_then_told_of(monkeypatch):
    monkeypatch.setattr(gateway, "_RETRY_PAUSES", (0, 0))
    tries = []

    def run(arguments):
        tries.append(1)
        raise _Busy

    tool, _ = _tool(run=run)
    answer, provider, seen = _review([calls(GROUP, "G1"), gate.says(gate.ANSWER)], (tool,))

    assert (answer, len(tries), seen[1]["messages"][-1]["content"]) == (gate.ANSWER, 3, FAILED)
    assert provider.official_review_receipt["tool_failures"] == [[GROUP, "busy"]]


LOOKUP = "knowledge_search"
UNAVAILABLE = (f"{LOOKUP} 现在不可用，这一步没有查成，不等于没有查到。不要再调用它；"
               "请改用其他工具，或按已取得的证据作答。")


def _lookup(run, name=LOOKUP):
    return wire.ReviewTool(name, "Look up the synthetic library.", _schema(), run, optional=True)


def test_an_optional_tool_that_cannot_answer_is_told_of_and_the_review_goes_on(monkeypatch):
    monkeypatch.setattr(gateway, "_RETRY_PAUSES", (0, 0))
    tries = []

    def fail(arguments):
        tries.append(1)
        raise _Failure("knowledge_unavailable")

    tool, ran = _tool()
    answer, provider, seen = _review(
        [calls(LOOKUP, "G1"), calls(LOOKUP, "G2", "call_2"), calls(GROUP, "G1", "call_3"), gate.says(gate.ANSWER)],
        (tool, _lookup(fail)), tool_budget=4)

    # Tried again, then told. The second call of it is answered without running it; the needed tool still runs.
    assert (answer, ran, len(tries)) == (gate.ANSWER, ["G1"], 3)
    assert [turn["messages"][-1]["content"] for turn in seen[1:3]] == [UNAVAILABLE, UNAVAILABLE]
    receipt = provider.official_review_receipt
    assert (receipt["tool_unavailable"], receipt["tools_executed"], receipt["tool_refused"]) == (2, 1, 0)
    assert [call["summary"] for call in receipt["tool_calls"][:2]] == [
        {"unavailable": True, "code": "knowledge_unavailable"}, {"unavailable": True}]
    assert "synthetic detail" not in json.dumps(receipt)


def test_an_optional_tool_that_answers_out_of_shape_is_told_of_like_one_that_cannot_answer():
    tool, ran = _tool()
    answer, provider, seen = _review(
        [calls(LOOKUP, "G1"), calls(GROUP, "G1", "call_2"), gate.says(gate.ANSWER)],
        (tool, _lookup(lambda arguments: ("", {}))), tool_budget=4)

    assert (answer, ran, seen[1]["messages"][-1]["content"]) == (gate.ANSWER, ["G1"], UNAVAILABLE)
    receipt = provider.official_review_receipt
    assert receipt["tool_calls"][0]["summary"] == {"unavailable": True, "code": "result_shape"}
    assert receipt["tool_failures"] == [[LOOKUP, "result_shape"]]


def test_lines_for_unavailable_tools_and_for_failed_calls_count_together_towards_the_end():
    def fail(arguments):
        raise _Failure("unclassified_fault")

    tool, _ = _tool(run=fail)
    lent = (tool, *(_lookup(fail, f"lookup_{number}") for number in range(2)))
    replies = [calls("lookup_0", "G1"), calls(GROUP, "G1", "call_2"), calls("lookup_1", "G1", "call_3"),
               calls(GROUP, "G2", "call_4")]
    answer, provider, seen = _review([*replies, gate.says(gate.ANSWER)], lent, tool_budget=9)

    assert (answer, provider.last_review_stage, len(seen)) == (None, "tool_failed", 4)
    assert provider.last_review_paths["tool_unavailable"] == wire.UNAVAILABLE_ANSWERS + 1
    assert provider.last_review_paths["tool_failures"] == [
        ["lookup_0", "unclassified_fault"], [GROUP, "unclassified_fault"], ["lookup_1", "unclassified_fault"],
        [GROUP, "unclassified_fault"]]


def test_an_optional_tool_whose_question_was_withdrawn_still_ends_the_review():
    def stale(arguments):
        raise _Failure("stale")

    answer, provider, _ = _review([calls(LOOKUP, "G1"), gate.says(gate.ANSWER)], (_lookup(stale),))
    assert (answer, provider.last_review_stage, provider.last_tool_failure) == (None, "tool_failed", "stale")


@pytest.mark.parametrize("code", ["investigation_timeout", "investigation_interrupted", "source_unavailable",
                                  "source_unreadable", "source_changed", "source_missing", "region_not_in_preview"])
def test_time_an_interruption_or_a_changed_original_ends_the_review_from_an_optional_tool_too(monkeypatch, code):
    # None of these is a tool that merely could not answer: the review is not told "not searched" and does not
    # go on. It ends under the code itself, at once, so that an interruption is asked again as one and a
    # changed original is never followed by another read.
    monkeypatch.setattr(gateway, "_RETRY_PAUSES", (0, 0))
    tries = []

    def fail(arguments):
        tries.append(1)
        raise _Failure(code)

    tool, ran = _tool()
    answer, provider, seen = _review([calls(LOOKUP, "G1"), calls(GROUP, "G1", "call_2"), gate.says(gate.ANSWER)],
                                     (tool, _lookup(fail)), tool_budget=4)
    assert (answer, provider.last_review_stage, provider.last_tool_failure) == (None, "tool_failed", code)
    assert (len(tries), ran) == (1, [])


def test_a_review_told_too_often_that_tools_are_unavailable_ends_as_a_failed_tool():
    def fail(arguments):
        raise _Failure("unclassified_fault")

    lent = tuple(_lookup(fail, f"lookup_{number}") for number in range(wire.UNAVAILABLE_ANSWERS + 1))
    replies = [calls(tool.name, "G1", f"call_{number}") for number, tool in enumerate(lent, 1)]
    answer, provider, _ = _review([*replies, gate.says(gate.ANSWER)], lent, tool_budget=9)

    assert (answer, provider.last_review_stage) == (None, "tool_failed")
    assert provider.last_review_paths["tool_unavailable"] == wire.UNAVAILABLE_ANSWERS + 1


def test_two_tools_keep_their_order_and_each_its_own_targets():
    first, _ = _tool()
    second, ran = _tool(STEP, ("S1",), description="Recount the synthetic balance step.")
    answer, provider, seen = _review([calls(STEP, "S1"), gate.says(gate.ANSWER)], (first, second))

    assert (answer, ran) == (gate.ANSWER, ["S1"])
    assert seen[0] == gate._sent(_request([gate.USER], [first, second]))


def test_tools_without_arguments_or_with_two_closed_arguments_are_served():
    listing, _ = _tool("declarations", schema={"type": "object", "additionalProperties": False, "required": [],
                                               "properties": {}})
    pair_schema = {"type": "object", "additionalProperties": False, "required": ["column", "other"],
                   "properties": {"column": {"type": "integer", "enum": [3, 4]},
                                  "other": {"type": "integer", "enum": [3, 4]}}}
    pairs, ran = _tool("compare_columns", schema=pair_schema)
    answer, provider, seen = _review([calls("declarations", {}), calls("compare_columns", {"column": 3, "other": 4},
                                                                        "call_2"), gate.says(gate.ANSWER)],
                                     (listing, pairs))

    assert answer == gate.ANSWER and ran == [{"column": 3, "other": 4}]
    assert seen[0] == gate._sent(_request([gate.USER], [listing, pairs]))
    assert [call["target"] for call in provider.official_review_receipt["tool_calls"]] == [{}, {"column": 3, "other": 4}]


@pytest.mark.parametrize("arguments", [{"column": 3}, {"column": 3, "other": 5}, {"column": True, "other": 4},
                                       {"column": "3", "other": 4}, {"column": 3, "other": 4, "more": 1}])
def test_arguments_outside_the_closed_schema_are_refused_and_three_in_a_row_close_the_review(arguments):
    schema = {"type": "object", "additionalProperties": False, "required": ["column", "other"],
              "properties": {"column": {"type": "integer", "enum": [1, 3]}, "other": {"type": "integer", "enum": [4]}}}
    tool, ran = _tool("compare_columns", schema=schema)
    answer, provider, seen = _review([calls("compare_columns", arguments), gate.says(gate.ANSWER)], (tool,))

    assert (answer, ran, provider.official_review_receipt["tool_refused"]) == (gate.ANSWER, [], 1)
    assert seen[1]["messages"][-1]["content"].startswith("compare_columns 未执行：")
    answer, provider, _ = _review([calls("compare_columns", arguments, f"call_{number}") for number in (1, 2, 3)]
                                  + [gate.says(gate.ANSWER)], (tool,))
    assert (answer, ran, provider.last_review_stage) == (None, [], "tool_arguments_invalid")


@pytest.mark.parametrize("column", [0, 1000, "3", True, 3.0])
def test_a_bounded_integer_is_held_to_its_range_by_the_gate(column):
    schema = {"type": "object", "additionalProperties": False, "required": ["column"],
              "properties": {"column": {"type": "integer", "minimum": 1, "maximum": 999}}}
    tool, ran = _tool("number_places", schema=schema)
    answer, provider, seen = _review([calls("number_places", {"column": column}),
                                      calls("number_places", {"column": 7}, "call_2"), gate.says(gate.ANSWER)], (tool,))

    assert (answer, ran) == (gate.ANSWER, [{"column": 7}])
    assert "column 须是 1 到 999 之间的整数。" in seen[1]["messages"][-1]["content"]
    assert provider.official_review_receipt["tool_calls"][1]["target"] == {"column": 7}


def _open(**rule):
    return {"type": "object", "additionalProperties": False, "required": ["target"], "properties": {"target": rule}}


@pytest.mark.parametrize("bad", [
    lambda: (_tool("Read")[0],),
    lambda: (_tool("a" * 48)[0],),
    lambda: (_tool("read_source_witness")[0],),
    lambda: (_tool(targets=())[0],),
    lambda: (_tool(targets=("G1", "G1"))[0],),
    lambda: (_tool(targets=("x" * 97,))[0],),
    lambda: (_tool(description="d" * 401)[0],),
    lambda: (_tool()[0], _tool()[0]),
    lambda: (_tool(schema=_open(type="string"))[0],),
    lambda: (_tool(schema=_open(type="number", enum=[1.5]))[0],),
    lambda: (_tool(schema=_open(type="integer", enum=[True]))[0],),
    lambda: (_tool(schema={**_schema(), "additionalProperties": True})[0],),
    lambda: (_tool(schema={**_schema(), "required": []})[0],),
    lambda: ("not a tool",),
])
def test_tools_that_cannot_be_served_exactly_are_refused_before_the_review(bad):
    with pytest.raises(ValueError):
        wire.check_tools(bad())


def test_without_tools_the_review_is_unchanged():
    done = gate._review([gate.says(gate.ANSWER)])

    assert done.seen == [gate._sent(gate._native_request([gate.USER]))]
    assert "tools_lent" not in done.receipt and "tool_calls" not in done.receipt


# The real Harness against the gate: it lists the lent tool over MCP, offers it to the model
# under its MCP name and calls it through the gate. Same switch as the other contract tests.

@pytest.mark.skipif(not (FILES and NODE) or sys.platform not in ("darwin", "win32"),
                    reason="needs the reviewed Harness installation")
def test_the_real_harness_lists_calls_and_answers_with_a_lent_tool(monkeypatch):
    monkeypatch.setattr(host, "WINDOWS_REVIEW", True)
    tool, ran = _tool()
    with gate._model([calls(GROUP, "G2"), gate.says(gate.ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host.ReviewHost(FILES, NODE, PROFILE),
                                          wire.CHAT)
        answer = provider.review_counterparty(gate.PROMPT, {}, None, (lambda: None), None, tools=(tool,))

    assert (answer, provider.last_review_stage, ran) == (gate.ANSWER, "terminal_matched", ["G2"])
    # The host offered exactly the lent definition, under its MCP name.
    assert seen[0]["tools"] == [_definition(tool)]
    assert provider.official_review_receipt["tool_calls"][0]["target"] == {"target": "G2"}


def test_a_name_of_47_characters_is_accepted():
    wire.check_tools((_tool("a" * 47)[0],))


def test_the_host_order_is_by_name_not_by_lending_order():
    zeta, _ = _tool("zeta_tool")
    alpha, ran = _tool("alpha_tool")
    answer, provider, seen = _review([calls("alpha_tool", "G1"), gate.says(gate.ANSWER)], (zeta, alpha),
                                     offers=gate.OFFERS)

    assert (answer, ran) == (gate.ANSWER, ["G1"])
    names = [item["function"]["name"] for item in seen[0]["tools"]]
    assert names == sorted(names) == ["mcp__fundstrace__alpha_tool", "mcp__fundstrace__read_source_witness",
                                      "mcp__fundstrace__zeta_tool"]
    assert provider.official_review_receipt["tool_calls"][0]["sequence"] == 1


def test_parallel_calls_are_refused_and_no_tool_runs():
    tool, ran = _tool()
    parts = [{"index": index, "id": f"call_{index}", "type": "function", "function": {
                 "name": "mcp__fundstrace__" + GROUP, "arguments": json.dumps({"target": target})}}
             for index, target in enumerate(("G1", "G2"))]
    both = gate._stream(gate._chunk({"role": "assistant", "content": None, "tool_calls": parts}),
                        gate._chunk({}, "tool_calls"), gate._USAGE, "[DONE]")
    answer, provider, _ = _review([both, gate.says(gate.ANSWER)], (tool,))

    assert (answer, ran, provider.last_review_stage) == (None, [], "native_parallel_calls")


def test_a_page_read_as_the_last_allowed_call_also_withdraws_the_lent_tools():
    tool, ran = _tool()
    answer, provider, seen = _review([gate.asks("P17"), gate.says(gate.ANSWER)], (tool,), offers=gate.OFFERS,
                                     tool_budget=1)

    assert (answer, ran) == (gate.ANSWER, [])
    assert "tools" not in seen[1] and provider.official_review_receipt["native_turns"][1]["tools_withdrawn"] is True


def test_tool_definitions_count_against_both_limits_and_a_large_result_is_refused():
    many = tuple(_tool(f"tool_{number:02d}", description="d" * 400)[0] for number in range(34))
    answer, provider, _ = _review([gate.says(gate.ANSWER)], many, window=8192)
    assert (answer, provider.last_review_stage) == (None, "prompt_over_budget")

    # Past the host's own count of the conversation: kept out whole, and the review answers.
    tool, _ = _tool(run=lambda arguments: ("合" * 13500, {}))
    answer, provider, seen = _review([calls(GROUP, "G1"), gate.says(gate.ANSWER)], (tool,), window=8192)
    assert (answer, seen[1]["messages"][-1]["content"]) == (gate.ANSWER, WITHHELD)


def test_the_model_side_count_includes_the_lent_definitions():
    tool, _ = _tool()
    with gate._model([gate.says(gate.ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                          gate.Host(gate.Session.review, context_window=16384), wire.CHAT)
        assert provider.review_counterparty(gate.PROMPT, {}, None, (lambda: None), None, tools=(tool,)) == gate.ANSWER
    assert tool.description in seen.tokenized[0]


def test_a_review_that_lends_tools_needs_its_freshness_check():
    tool, _ = _tool()
    provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", 9)}, gate.Host(gate.Session.review), wire.CHAT)
    with pytest.raises(ValueError):
        provider.review_counterparty(gate.PROMPT, {}, None, None, None, tools=(tool,))


@pytest.mark.skipif(not (FILES and NODE) or sys.platform not in ("darwin", "win32"),
                    reason="needs the reviewed Harness installation")
def test_the_real_harness_orders_several_lent_tools_beside_the_pages(monkeypatch):
    monkeypatch.setattr(host, "WINDOWS_REVIEW", True)
    group, _ = _tool()
    step, ran = _tool(STEP, ("S1",), description="Recount the synthetic balance step.")
    source = gate.Source()
    with gate._model([calls(STEP, "S1"), gate.says(gate.ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host.ReviewHost(FILES, NODE, PROFILE),
                                          wire.CHAT)
        answer = provider.review_counterparty(gate.PROMPT, gate.OFFERS, source.read, (lambda: None), gate.BINDING,
                                              tools=(group, step))

    assert (answer, provider.last_review_stage, ran) == (gate.ANSWER, "terminal_matched", ["S1"])
    assert [item["function"]["name"] for item in seen[0]["tools"]] == [
        "mcp__fundstrace__balance_recount", "mcp__fundstrace__interval_closure", "mcp__fundstrace__read_source_witness"]


def test_a_summary_may_use_tuples_and_the_result_a_list_pair():
    tool, _ = _tool(run=lambda arguments: ["合成结论", {"cited": (("table.csv", 2, 3),), "numbers": (1, 2)}])
    answer, provider, _ = _review([calls(GROUP, "G1"), gate.says(gate.ANSWER)], (tool,))

    assert answer == gate.ANSWER
    assert provider.official_review_receipt["tool_calls"][0]["summary"] == {"cited": [["table.csv", 2, 3]],
                                                                            "numbers": [1, 2]}


def test_decision_thinking_is_private_and_each_turn_uses_remaining_context(monkeypatch):
    monkeypatch.setattr(wire, "CONTEXT", 8192)  # Short of the answer limit, so each turn has less left.
    # The pinned host requests 256 as always. Only the local gate authorizes
    # thinking; neither the host nor the next model turn gets that stream.
    tool, ran = _tool()
    private = "SYN-private-thinking"
    thought = gate._stream(gate._chunk({"reasoning_content": private}))
    received = []

    def host_script(session):
        send = session.send

        def observe(path, *args, **kwargs):
            status, body = send(path, *args, **kwargs)
            if path == "/v1/chat/completions":
                received.append(body)
            return status, body

        session.send = observe
        return session.review()

    replies = [thought + calls(GROUP, "G1"), thought + calls(GROUP, "G2", "call_2"),
               thought + gate.says(gate.ANSWER)]
    with gate._model(replies) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                          gate.Host(host_script, context_window=16384), wire.CHAT)
        result = provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None,
                                             tools=(tool,), thinking=True, tool_budget=2)
    assert result == gate.ANSWER and ran == ["G1", "G2"]
    assert len(seen) == len(received) == 3
    assert all(private.encode() not in data for data in received + seen.raw)
    receipt = provider.official_review_receipt
    assert private not in repr(receipt)
    assert receipt["tool_count"] == 2 and receipt["forwarding"]["fixed_fields"]["chat_template_kwargs"] == {
        "enable_thinking": True}
    assert all(turn["chat_template_kwargs"] == {"enable_thinking": True} for turn in seen)
    assert "tools" not in seen[-1]
    budgets = [turn["max_tokens"] for turn in seen]
    assert budgets == [turn["max_tokens"] for turn in receipt["native_turns"]]
    assert 8192 > budgets[0] > budgets[1] > budgets[2] > 256
    for sent, recorded in zip(seen, receipt["native_turns"], strict=True):
        assert sent["reasoning_budget_tokens"] == sent["max_tokens"] - 256
        assert recorded["reasoning_budget_tokens"] == sent["reasoning_budget_tokens"]
        assert "reasoning_budget_tokens" in recorded["added_fields"]


@pytest.mark.parametrize("reasoning", [True, {"content": "not text"}, ["bad"]])
def test_malformed_reasoning_never_becomes_an_answer(reasoning):
    bad = gate._stream(gate._chunk({"reasoning_content": reasoning})) + gate.says(gate.ANSWER)
    answer, provider, _ = _review([bad], (), window=16384, thinking=True)
    assert answer is None and provider.last_review_stage == "native_stream_unreadable"
    assert provider.official_review_receipt is None


_PRIVATE = "SYN-private-reasoning"
_THOUGHT = gate._stream(gate._chunk({"reasoning_content": _PRIVATE}))


def _investigation(reasoning, *, thinks=None):
    """A background investigation of two tool turns and a final answer. The stub model reasons on
    the turns `thinks` names (by default the turns the allowance covers)."""
    tools_turn, final_turn = thinks or (bool(reasoning and reasoning.tools), bool(reasoning and reasoning.answer))
    tool, ran = _tool()
    replies = [(_THOUGHT if tools_turn else b"") + calls(GROUP, "G1"),
               (_THOUGHT if tools_turn else b"") + calls(GROUP, "G2", "call_2"),
               (_THOUGHT if final_turn else b"") + gate.says(gate.ANSWER)]
    with gate._model(replies) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                          gate.Host(gate.Session.review, context_window=16384), wire.CHAT)
        provider.begin_decision()
        try:
            answer = provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None, tools=(tool,),
                                                  tool_budget=2, reasoning=reasoning)
        except models.ProviderError:
            answer = None
    return answer, provider, seen, ran


def test_fixed_reasoning_is_granted_by_turn_on_top_of_the_answer_and_never_leaves_the_gate():
    answer, plain, unreasoned, _ = _investigation(None)
    assert answer == gate.ANSWER
    answer, provider, seen, ran = _investigation(wire.Reasoning(512, 1024))
    assert answer == gate.ANSWER and ran == ["G1", "G2"] and len(seen) == 3
    assert "tools" in seen[1] and "tools" not in seen[2]
    # The same allowance on every turn of its kind, whatever the conversation already holds.
    assert [turn["reasoning_budget_tokens"] for turn in seen] == [512, 512, 1024]
    # The answer keeps what it had without reasoning: the text a review may send does not shrink.
    assert [turn["max_tokens"] for turn in seen] == [
        before["max_tokens"] + granted for before, granted in zip(unreasoned, (512, 512, 1024), strict=True)]
    assert all(turn["chat_template_kwargs"] == {"enable_thinking": True} for turn in seen)
    # No later turn carries the reasoning of an earlier one, and the receipt holds counts only.
    assert all(_PRIVATE.encode() not in raw for raw in seen.raw)
    receipt = provider.official_review_receipt
    assert _PRIVATE not in repr(receipt)
    assert receipt["forwarding"]["reasoning"] == {"tools": 512, "answer": 1024}
    assert [turn["reasoning_deltas"] for turn in receipt["native_turns"]] == [1, 1, 1]
    assert "chat_template_kwargs" not in receipt["forwarding"]["fixed_fields"]
    for sent, recorded in zip(seen, receipt["native_turns"], strict=True):
        assert recorded["reasoning_budget_tokens"] == sent["reasoning_budget_tokens"]
        assert recorded["max_tokens"] == sent["max_tokens"]
        assert "reasoning_budget_tokens" in recorded["added_fields"]
    assert "reasoning" not in plain.official_review_receipt["forwarding"]


def test_a_turn_without_an_allowance_is_sent_as_a_review_without_reasoning_sends_it():
    _, plain, unreasoned, _ = _investigation(None)
    answer, provider, seen, _ = _investigation(wire.Reasoning(0, 1024))
    assert answer == gate.ANSWER
    assert seen.raw[:2] == unreasoned.raw[:2] and seen.raw[2] != unreasoned.raw[2]
    assert seen[2]["reasoning_budget_tokens"] == 1024
    turns = provider.official_review_receipt["native_turns"]
    assert [turn["reasoning_budget_tokens"] for turn in turns] == [0, 0, 1024]
    assert ["reasoning_deltas" in turn for turn in turns] == [False, False, True]
    assert all("reasoning_budget_tokens" not in turn["added_fields"] for turn in turns[:2])
    # No allowance at all is no reasoning: the requests and the receipt's account of them are the old ones.
    answer, provider, seen, _ = _investigation(wire.Reasoning(0, 0))
    assert answer == gate.ANSWER and seen.raw == unreasoned.raw
    assert provider.official_review_receipt["forwarding"] == plain.official_review_receipt["forwarding"]
    assert all("reasoning_budget_tokens" not in turn for turn in provider.official_review_receipt["native_turns"])


def test_reasoning_on_a_turn_that_was_granted_none_is_refused():
    answer, provider, _, _ = _investigation(wire.Reasoning(512, 0), thinks=(True, True))
    assert answer is None and provider.last_review_stage == "native_stream_unreadable"
    assert provider.official_review_receipt is None


def test_a_long_private_stream_fits_only_the_reply_of_a_reasoning_turn():
    long = gate._stream(*[gate._chunk({"reasoning_content": "SYN" * 64})] * (models._MAX_BYTES // 256 + 1))
    assert len(long) > models._MAX_BYTES
    answer, provider, _ = _review([long + gate.says(gate.ANSWER)], (), window=16384,
                                  reasoning=wire.Reasoning(0, 2048))
    assert answer == gate.ANSWER and provider.last_review_stage == "terminal_matched"
    answer, provider, _ = _review([long + gate.says(gate.ANSWER)], (), window=16384)
    assert answer is None


@pytest.mark.parametrize("allowance", [
    (0, 1024), 2048, wire.Reasoning(-1, 0), wire.Reasoning(True, 0), wire.Reasoning(0, 1.5),
    wire.Reasoning(0, wire.REASONING_LIMIT + 1)])
def test_an_allowance_outside_the_registered_range_is_refused_before_anything_is_sent(allowance):
    with pytest.raises(ValueError):
        wire.check_reasoning(allowance)
    with gate._model([gate.says(gate.ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                          gate.Host(gate.Session.review, context_window=16384), wire.CHAT)
        with pytest.raises(ValueError):
            provider.review_counterparty(gate.PROMPT, {}, None, None, None, reasoning=allowance)
    assert not seen and not seen.tokenized


def test_fixed_reasoning_excludes_the_whole_context_mode_and_the_responses_protocol():
    for protocol, options in ((wire.CHAT, {"thinking": True}), (wire.RESPONSES, {})):
        provider = OfficialReviewProvider({}, gate.Host(gate.Session.review, context_window=16384), protocol)
        with pytest.raises(ValueError):
            provider.review_counterparty(gate.PROMPT, {}, None, None, None, reasoning=wire.Reasoning(0, 1024),
                                         **options)


def test_the_largest_allowance_fits_the_context_the_review_server_is_started_with():
    from app.services import model_runtime

    assert wire.CONTEXT + wire.REASONING_LIMIT == model_runtime.AGENT_CONTEXT
    assert ("--ctx-size", str(model_runtime.AGENT_CONTEXT)) in zip(
        model_runtime.PARAMETERS["recheck"], model_runtime.PARAMETERS["recheck"][1:])


def agent_review(runtime, replies, prompt, offers, read, fresh, binding, **kwargs):
    """Play one product investigation through the real loopback MCP gateway."""
    assert kwargs["tools"] and kwargs["thinking"] is False
    assert binding and not offers and read is None
    fresh()
    host = gate.Host(lambda session: session.review(prompt=prompt), prompt=prompt, context_window=16384)
    with gate._model(replies) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host, wire.CHAT)
        answer = provider.review_counterparty(prompt, offers, read, fresh, binding, **kwargs)
        runtime.official_review_receipt = provider.official_review_receipt
        runtime.turns = seen
        return answer


def test_revocation_during_an_mcp_read_blocks_the_result_before_tokenization():
    active = True

    def check():
        if not active:
            raise models.ProviderError("review source revoked")

    def revoke(_arguments):
        nonlocal active
        active = False
        return "SYN-after-revocation", {"rows": 3}

    tool, _ = _tool(run=revoke)
    replies = [calls(GROUP, "G1"), gate.says(gate.ANSWER)]
    with gate._model(replies) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                          gate.Host(gate.Session.review, context_window=16384), wire.CHAT)
        with pytest.raises(models.ProviderError):
            provider.review_counterparty(gate.PROMPT, {}, None, check, None, tools=(tool,), thinking=True)
    assert len(seen) == len(seen.tokenized) == 1
    assert "SYN-after-revocation" not in repr(seen.tokenized)
    assert provider.official_review_receipt is None


def test_interrupted_host_does_not_wait_for_or_forward_an_unfinished_tool():
    started, release, finished = Event(), Event(), Event()
    statuses, clients = [], []

    def slow_tool(_arguments):
        started.set()
        release.wait(4)
        finished.set()
        return "SYN-late-evidence", {"rows": 3}

    def stop_during_tool(session):
        _, _, call = session.ask([gate.USER], session.connect())
        client = Thread(target=lambda: statuses.append(session.call_tool(call)[0]), daemon=True)
        clients.append(client)
        client.start()
        assert started.wait(2)
        raise host.ReviewEnded("review_interrupted")

    tool, _ = _tool(run=slow_tool)
    with gate._model([calls(GROUP, "G1")]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                          gate.Host(stop_during_tool, context_window=16384), wire.CHAT)
        try:
            with pytest.raises(host.ReviewEnded):
                provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None, tools=(tool,))
            assert not finished.is_set()
        finally:
            release.set()
            for client in clients:
                client.join(5)
        assert statuses == [409] and len(seen.tokenized) == len(seen) == 1
        assert provider.last_review_stage == "review_interrupted" and provider.official_review_receipt is None
        assert provider.last_review_tool_progress == (0, 0)


def test_thinking_uses_one_absolute_budget_and_respects_shorter_grants(monkeypatch):
    from app.services import official_review_gateway as gateway

    # This clock value exposes rounding when a full allowance is added
    # to the short deadline before subtracting the original allowance.
    start = 707.998920273
    monkeypatch.setattr(models, "monotonic", lambda: start)
    provider = OfficialReviewProvider({}, gate.Host(None), wire.CHAT)
    monkeypatch.setattr(provider, "_review", lambda *args, **kwargs: provider.deadline)
    call = lambda thinking: provider.review_counterparty(gate.PROMPT, {}, None, None, None, thinking=thinking)
    short = call(False)
    assert short == start + models._SECONDS
    monkeypatch.setattr(gateway, "monotonic", lambda: short - 1)
    assert call(True) == start + wire.THINKING_SECONDS
    assert call(True) == start + wire.THINKING_SECONDS
    provider.deadline = short - 0.5
    assert call(True) == short - 0.5
    provider.deadline = short
    monkeypatch.setattr(gateway, "monotonic", lambda: short)
    assert call(True) == short


def test_background_decision_shares_one_deadline_and_reports_its_actual_non_thinking_wire(monkeypatch):
    monkeypatch.setattr(wire, "CONTEXT", 8192)  # Short of the answer limit, so each turn has less left.
    tool, ran = _tool()
    with gate._model([calls(GROUP, "G1"), gate.says(gate.ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                          gate.Host(gate.Session.review, context_window=16384), wire.CHAT)
        initial = provider.deadline
        provider.begin_decision()
        deadline = provider.deadline
        # The first answers have their own allowance; the whole decision has one limit.
        assert deadline == initial + (wire.FIRST_SECONDS - models._SECONDS)
        assert provider.decision_deadline == initial + (wire.DECISION_SECONDS - models._SECONDS)
        provider.begin_decision()
        assert provider.deadline == deadline
        answer = provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None,
                                              tools=(tool,), thinking=False, tool_budget=1)
        # An investigation may use the rest of the decision, never more.
        assert answer == gate.ANSWER and ran == ["G1"] and provider.deadline == provider.decision_deadline
    receipt = provider.official_review_receipt
    assert receipt["forwarding"]["fixed_fields"]["chat_template_kwargs"] == {"enable_thinking": False}
    assert len(seen) == 2
    for sent, recorded in zip(seen, receipt["native_turns"], strict=True):
        assert sent["temperature"] == 0 and sent["chat_template_kwargs"] == {"enable_thinking": False}
        assert "reasoning_budget_tokens" not in sent and "reasoning_budget_tokens" not in recorded
        assert 8192 > sent["max_tokens"] == recorded["max_tokens"] > 256
    assert seen[1]["max_tokens"] < seen[0]["max_tokens"]
    expired = OfficialReviewProvider({}, gate.Host(gate.Session.review), wire.CHAT)
    expired.deadline = 0
    expired.begin_decision()
    assert expired.deadline == 0 and not expired.decision


def test_each_review_stage_of_a_decision_gets_its_time_within_one_limit(monkeypatch):
    from app.services import official_review_gateway as gateway

    clock = [1000.0]
    monkeypatch.setattr(models, "monotonic", lambda: clock[0])
    monkeypatch.setattr(gateway, "monotonic", lambda: clock[0])
    provider = OfficialReviewProvider({}, gate.Host(None), wire.CHAT)
    monkeypatch.setattr(provider, "_review", lambda *args, **kwargs: provider.deadline)
    blind = lambda: provider.review_counterparty(gate.PROMPT, {}, None, None, None)
    probe = lambda: provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None, tools=(_tool()[0],))
    provider.begin_decision()
    limit = 1000 + wire.DECISION_SECONDS
    assert provider.deadline == 1000 + wire.FIRST_SECONDS and provider.decision_deadline == limit
    # The first answers took a hundred seconds. The blind review starts its own allowance now.
    clock[0] += 100
    assert blind() == clock[0] + wire.REVIEW_SECONDS
    # The investigation may run to the decision's limit, far beyond the old five minutes.
    clock[0] += 200
    assert probe() == limit and limit - clock[0] > 1200
    # Near the limit a stage is never granted past it.
    clock[0] = limit - 60
    assert blind() == limit
    # A stage that begins after the time ran out, or after the conversation took the model, gets nothing.
    clock[0] = limit + 1
    assert blind() == limit
    late = OfficialReviewProvider({}, gate.Host(None), wire.CHAT)
    monkeypatch.setattr(late, "_review", lambda *args, **kwargs: late.deadline)
    late.begin_decision()
    late.preempt()
    cut = late.deadline
    assert late.review_counterparty(gate.PROMPT, {}, None, None, None) == cut


def test_with_little_time_left_the_review_gets_its_result_and_must_answer(monkeypatch):
    tool, ran = _tool()
    with gate._model([calls(GROUP, "G1"), gate.says(gate.ANSWER)]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                          gate.Host(gate.Session.review, context_window=16384), wire.CHAT)
        provider.begin_decision()
        # Less is left than one more tool turn and the final answer need, though the tool budget allows more.
        monkeypatch.setattr(wire, "DECISION_SECONDS", wire.TURN_SECONDS + wire.FINAL_SECONDS - 30)
        provider.decision_deadline = provider._initial_deadline - models._SECONDS + wire.DECISION_SECONDS
        answer = provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None,
                                              tools=(tool,), thinking=False, tool_budget=3)
        assert answer == gate.ANSWER and ran == ["G1"]
    turns = provider.official_review_receipt["native_turns"]
    assert "tools" in seen[0] and "tools" not in seen[1]
    assert turns[1].get("tools_withdrawn") is True and "tools_withdrawn" not in turns[0]


def test_a_target_the_domain_refuses_is_answered_with_its_line_and_counts_as_a_refusal():
    from app.services.decisions.investigate import ReviewToolFailure

    def refuse(arguments):
        if arguments["target"] == "G1":
            raise ReviewToolFailure("target_invalid", "target 须是结果里列出过的记录。")
        return "合成结论", {"rows": 1}

    tool, _ = _tool(run=refuse)
    answer, provider, seen = _review([calls(GROUP, "G1"), calls(GROUP, "G2", "call_2"), gate.says(gate.ANSWER)],
                                     (tool,), tool_budget=1)

    assert answer == gate.ANSWER
    assert seen[1]["messages"][-1]["content"] == f"{GROUP} 未执行：target 须是结果里列出过的记录。{CORRECT}"
    receipt = provider.official_review_receipt
    assert receipt["tool_refused"] == 1 and receipt["tool_calls"][0]["target"] == {"target": "G1"}
    answer, provider, _ = _review([calls(GROUP, "G1", f"call_{number}") for number in (1, 2, 3)]
                                  + [gate.says(gate.ANSWER)], (tool,))
    assert (answer, provider.last_review_stage) == (None, "tool_arguments_invalid")


@pytest.mark.parametrize("tokens, budget", [(100, 7680), (8192, 7680), (8193, 7679), (15616, 256), (15617, None)])
def test_a_longer_window_gives_evidence_room_and_the_answer_no_more_than_before(monkeypatch, tokens, budget):
    provider = OfficialReviewProvider({}, gate.Host(gate.Session.review, context_window=16384), wire.CHAT)
    provider.decision = True
    exchange = gateway._ReviewExchange(provider, "x", {}, None, lambda: None, None)
    monkeypatch.setattr(provider, "_request", lambda *_args, **_kwargs: {"tokens": [0] * tokens})
    if budget is None:
        with pytest.raises(ValueError):
            exchange.measure("x")
    else:
        exchange.measure("x")
        assert exchange.answer_budget == budget
