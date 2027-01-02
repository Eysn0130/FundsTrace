"""The final-answer tool (verdict-v2): handed in through one call, read by the gate, answered by its closing turn."""
import json
import sys

import pytest

from app.services import official_review_host as host, official_review_wire as wire
from app.services.official_review_gateway import OfficialReviewProvider
from app.services.decisions import investigate
import test_official_review_mcp as gate
from test_official_review_tools import FILES, GROUP, NODE, PROFILE, _review, _tool, calls

SPEC = investigate.VerdictSpec(("R0", "R1", "R2"), ("row:R1", "row:R2", "opening:balance"),
                               {"R1": ("R1",), "R2": ("R2",)})
SUBMISSION = investigate.Submission(("R1", "R2", "DEFER"), SPEC)
GOOD = {"answer": "R1", "confidence": 0.8, "basis": ["R1", "R0", "R1"],
        "excluded": [{"rival": "row:R2", "why": "amount_differs", "refs": ["R2"]}]}
ACCEPTED = {"answer": "R1", "basis": ["R0", "R1"], "excluded": [{"rival": "row:R2", "why": "amount_differs",
                                                                  "refs": ["R2"]}], "confidence": 0.8}


def _submit(schema=None, submission=SUBMISSION):
    return wire.ReviewTool(wire.SUBMIT, investigate.SUBMIT_DESCRIPTION,
                           investigate.submission_schema(submission) if schema is None else schema,
                           investigate._never, submission=submission)


def test_an_accepted_answer_ends_the_review_on_the_gates_own_closing_turn():
    tool, ran = _tool()
    answer, provider, seen = _review([calls(GROUP, "G1"), calls(wire.SUBMIT, GOOD, "call_2")], (tool, _submit()))

    assert (answer, ran, provider.last_review_stage) == (ACCEPTED, ["G1"], "terminal_matched")
    # Two model turns: the closing turn is the gate's, no request reaches the model for it.
    assert len(seen) == 2
    receipt = provider.official_review_receipt
    assert receipt["terminal_tool"] is True and receipt["verdict_refused"] == 0 and receipt["verdict_deduped"] == 1
    assert receipt["verdict_sha256"] == gate._digest(wire._json(ACCEPTED)) and receipt["comment_chars"] == 0
    assert receipt["tool_calls"][1]["target"] == {"accepted_sha256": receipt["verdict_sha256"]}
    assert [turn.get("synthetic", False) for turn in receipt["native_turns"]] == [False, False, True]
    assert receipt["tool_count"] == 2 and receipt["tool_calls"][1]["summary"] == {"accepted": True}
    assert "verdict_first_refusal" not in receipt


def test_a_refused_answer_is_told_which_kind_of_item_failed_and_may_come_once_more():
    bad = {**GOOD, "basis": ["R0"]}
    answer, provider, seen = _review([calls(wire.SUBMIT, bad), calls(wire.SUBMIT, GOOD, "call_2")], (_submit(),))

    assert answer == ACCEPTED
    assert seen[1]["messages"][-1] == {"role": "tool", "content": investigate.REFUSALS["contradiction"],
                                       "tool_call_id": "call_1"}
    receipt = provider.official_review_receipt
    assert (receipt["verdict_refused"], receipt["verdict_first_refusal"]) == (1, "contradiction")


def test_a_second_refusal_closes_the_review():
    bad = {**GOOD, "answer": "R9"}
    answer, provider, _ = _review([calls(wire.SUBMIT, bad), calls(wire.SUBMIT, bad, "call_2"),
                                   gate.says(ACCEPTED)], (_submit(),))
    assert (answer, provider.last_review_stage) == (None, "verdict_invalid")


def test_the_last_turn_withdraws_every_tool_and_reads_its_text_answer_under_the_answer_schema():
    tool, _ = _tool()
    schema = investigate.submission_schema(SUBMISSION)
    answer, provider, seen = _review([calls(GROUP, "G1"), gate.says(GOOD)], (tool, _submit()), tool_budget=1,
                                     answer_schema=schema)
    assert answer == GOOD
    # The server holds a text answer to its schema, not a tool call to its parameters (seen 12-17).
    assert "tools" not in seen[1] and "json_schema" in seen[1] and "tool_choice" not in seen[1]
    receipt = provider.official_review_receipt
    assert (receipt["final_round_constrained"], receipt["terminal_tool"]) == (True, False)
    assert receipt["verdict_sha256"] == gate._digest(wire._json(ACCEPTED)) and receipt["verdict_deduped"] == 1
    assert receipt["native_turns"][1]["tools_withdrawn"] is True


def test_a_last_text_answer_that_does_not_hold_closes_the_review():
    tool, _ = _tool()
    answer, provider, _ = _review([calls(GROUP, "G1"), gate.says({**GOOD, "answer": "R9"})], (tool, _submit()),
                                  tool_budget=1, answer_schema=investigate.submission_schema(SUBMISSION))
    assert (answer, provider.last_review_stage) == (None, "verdict_invalid")
    assert provider.last_review_paths["final_round_constrained"] is True
    assert provider.last_review_paths["native_turns"][-1]["withdrawn_because"] == "budget"


def test_a_text_answer_is_recorded_as_not_handed_in():
    answer, provider, _ = _review([gate.says(ACCEPTED)], (_submit(),))
    assert answer == ACCEPTED and provider.official_review_receipt["terminal_tool"] is False


@pytest.mark.parametrize("tools", [
    # Only the final-answer tool takes structured arguments.
    lambda: (_tool(schema=investigate.submission_schema(SUBMISSION))[0],),
    # Its schema must be the one its specification generates, key for key.
    lambda: (_submit(schema={**investigate.submission_schema(SUBMISSION), "required": ["answer"]}),),
    lambda: (_submit(schema={**investigate.submission_schema(SUBMISSION), "additionalProperties": 0}),),
    lambda: (_submit(submission=None, schema=investigate.submission_schema(SUBMISSION)),),
    # One a question.
    lambda: (_submit(), _submit()),
])
def test_tools_the_gate_cannot_serve_exactly_are_refused(tools):
    with pytest.raises(ValueError):
        wire.check_tools(tools())


@pytest.mark.parametrize("protocol", [wire.CHAT, wire.RESPONSES])
def test_the_closing_turn_is_a_completed_stream_of_the_answer(protocol):
    assert wire.terminal(wire.closing(protocol, ACCEPTED), protocol) == ACCEPTED


def _both(*parts):
    return gate._stream(gate._chunk({"role": "assistant", "content": None, "tool_calls": [
        {"index": index, "id": f"call_{index}", "type": "function",
         "function": {"name": "mcp__fundstrace__" + name, "arguments": json.dumps(arguments)}}
        for index, (name, arguments) in enumerate(parts)]}), gate._chunk({}, "tool_calls"), gate._USAGE, "[DONE]")


def test_a_submission_beside_another_call_ends_the_review_under_its_own_stage():
    tool, ran = _tool()
    answer, provider, _ = _review([_both((GROUP, {"target": "G1"}), (wire.SUBMIT, GOOD)), gate.says(ACCEPTED)],
                                  (tool, _submit()))
    assert (answer, ran, provider.last_review_stage) == (None, [], "native_parallel_calls")


def test_the_responses_stream_names_a_second_call_the_same_way():
    call = {"type": "function_call", "id": "fc_1", "call_id": "c1", "name": "mcp__fundstrace__x", "arguments": "{}"}
    frames = [("response.created", {"type": "response.created", "response": {"id": "r", "model": wire._RECHECK,
                                                                              "status": "in_progress", "output": []}}),
              ("response.output_item.done", {"type": "response.output_item.done", "output_index": 0, "item": call}),
              ("response.output_item.done", {"type": "response.output_item.done", "output_index": 1,
                                             "item": {**call, "id": "fc_2"}})]
    raw = b"".join(f"event: {kind}\n".encode() + b"data: " + wire._json(frame).encode() + b"\n\n" for kind, frame in frames)
    with pytest.raises(wire.TerminalFailure) as failed:
        wire.terminal(raw, wire.RESPONSES)
    assert failed.value.stage == "native_parallel_calls"


@pytest.mark.skipif(not (FILES and NODE) or sys.platform not in ("darwin", "win32"),
                    reason="needs the reviewed Harness installation")
def test_the_real_harness_ends_on_the_gates_closing_turn(monkeypatch):
    monkeypatch.setattr(host, "WINDOWS_REVIEW", True)
    tool, ran = _tool()
    with gate._model([calls(GROUP, "G1"), calls(wire.SUBMIT, GOOD, "call_2")]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host.ReviewHost(FILES, NODE, PROFILE),
                                          wire.CHAT)
        answer = provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None, tools=(tool, _submit()))
    assert (answer, provider.last_review_stage, ran) == (ACCEPTED, "terminal_matched", ["G1"])
    assert len(seen) == 2
    receipt = provider.official_review_receipt
    assert receipt["terminal_tool"] is True and receipt["native_turns"][-1].get("synthetic") is True


# With the reviewed Harness, a rejected tool may be corrected. Only the tool submission needs a closing turn.
@pytest.mark.skipif(not (FILES and NODE) or sys.platform not in ("darwin", "win32"),
                    reason="needs the reviewed Harness installation")
@pytest.mark.parametrize("budget", [None, 1])
def test_the_real_harness_corrects_a_target_then_submits_by_the_offered_route(monkeypatch, budget):
    monkeypatch.setattr(host, "WINDOWS_REVIEW", True)
    tool, ran = _tool()
    schema = investigate.submission_schema(SUBMISSION)
    replies = [calls(GROUP, "G9"), calls(GROUP, "G2", "call_2"),
               gate.says(GOOD) if budget else calls(wire.SUBMIT, GOOD, "call_3")]
    with gate._model(replies) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host.ReviewHost(FILES, NODE, PROFILE),
                                          wire.CHAT)
        answer = provider.review_counterparty(gate.PROMPT, {}, None, (lambda: None), None, tools=(tool, _submit()),
                                              tool_budget=budget, answer_schema=schema)

    assert (answer, provider.last_review_stage, ran) == (GOOD if budget else ACCEPTED, "terminal_matched", ["G2"])
    assert len(seen) == 3 and "未执行" in seen[1]["messages"][-1]["content"]
    assert seen[2]["messages"][-1]["content"] == f"{GROUP}:G2:合成结论"
    receipt = provider.official_review_receipt
    assert receipt["tool_refused"] == 1 and receipt["tools_executed"] == receipt["tools_forwarded"] == 1
    if budget:
        assert "tools" not in seen[2] and seen[2]["json_schema"] == schema
        assert receipt["final_round_constrained"] and not receipt["terminal_tool"]
    else:
        assert receipt["terminal_tool"] and receipt["native_turns"][-1].get("synthetic") is True


@pytest.mark.skipif(not (FILES and NODE) or sys.platform not in ("darwin", "win32"),
                    reason="needs the reviewed Harness installation")
@pytest.mark.parametrize("confidence", [1.0, 0.00001])
def test_the_real_harness_can_correct_a_refused_submission(monkeypatch, confidence):
    monkeypatch.setattr(host, "WINDOWS_REVIEW", True)
    bad = {**GOOD, "answer": "R9"}
    corrected = {**GOOD, "confidence": confidence}
    with gate._model([calls(wire.SUBMIT, bad), calls(wire.SUBMIT, corrected, "call_2")]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host.ReviewHost(FILES, NODE, PROFILE),
                                          wire.CHAT)
        answer = provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None, tools=(_submit(),),
                                              tool_budget=1, answer_schema=investigate.submission_schema(SUBMISSION))
    assert answer == {**ACCEPTED, "confidence": confidence} and len(seen) == 2
    assert seen[1]["messages"][-1]["content"] == investigate.REFUSALS["out_of_range"]
    assert provider.official_review_receipt["verdict_refused"] == 1
    assert provider.last_review_tool_progress == (0, 0)


def test_a_comment_that_does_not_fit_is_dropped_and_receipted_not_handed_back():
    spec = SPEC._replace(comment=True)
    submission = investigate.Submission(("R1", "R2", "DEFER"), spec)
    long = {**GOOD, "comment": "长" * (investigate.COMMENT_CHARS + 1)}
    answer, provider, seen = _review([calls(wire.SUBMIT, long)], (_submit(submission=submission),))
    assert answer == ACCEPTED and len(seen) == 1
    receipt = provider.official_review_receipt
    assert receipt["comment_dropped"] is True and receipt["verdict_refused"] == 0


def test_a_refused_hand_in_leaves_no_digest_of_its_values_only_its_shape():
    # A synthetic long number written where a record code belongs: refused, and nothing in the receipt
    # digests it (a digest of a short, fixed-shape JSON with one number in it can be enumerated back).
    number = "6200000000000000017"
    bad = {**GOOD, "basis": [number], "extra": number}
    answer, provider, _ = _review([calls(wire.SUBMIT, bad), calls(wire.SUBMIT, GOOD, "call_2")], (_submit(),))

    assert answer == ACCEPTED
    receipt = provider.official_review_receipt
    shown = json.dumps(receipt, ensure_ascii=False)
    assert number not in shown
    for value in (bad, {"basis": [number]}, [number], number, {**bad, "extra": None}):
        assert gate._digest(wire._json(value)) not in shown
    assert receipt["tool_calls"][0]["target"] == {"refused_shape": {
        "fields": {"answer": {"type": "str", "length": 2}, "basis": {"type": "list", "length": 1},
                   "excluded": {"type": "list", "length": 1}, "confidence": {"type": "float"}},
        "other_keys": 1}}


def test_the_comment_stays_out_of_the_verdict_digest():
    with_comment, without = {**ACCEPTED, "comment": "6200000000000000017"}, dict(ACCEPTED)
    assert investigate.verdict_digest(with_comment) == investigate.verdict_digest(without)
    assert investigate.verdict_digest(without) == gate._digest(wire._json(ACCEPTED))


def _text(content):
    return gate._stream(gate._chunk({"role": "assistant", "content": content}), gate._chunk({}, "stop"), gate._USAGE,
                        "[DONE]")


@pytest.mark.parametrize("early", [
    # Seen 12-17: prose around a fenced object, on a turn that still offered tools; and a bare object.
    "核对完毕，结论如下：\n```json\n" + json.dumps({"answer": "R1", "confidence": 0.8}) + "\n```",
    json.dumps(GOOD)])
def test_an_answer_written_before_the_budget_is_spent_is_asked_again_under_the_answer_schema(early):
    tool, _ = _tool()
    answer, provider, seen = _review([calls(GROUP, "G1"), _text(early), gate.says(GOOD)], (tool, _submit()),
                                     answer_schema=investigate.submission_schema(SUBMISSION))

    assert answer == GOOD and len(seen) == 3
    assert provider.last_review_tool_progress == (1, 1)
    assert "tools" in seen[1] and "tools" not in seen[2] and "json_schema" in seen[2]
    receipt = provider.official_review_receipt
    assert (receipt["final_round_constrained"], receipt["terminal_tool"]) == (True, False)
    turn = receipt["native_turns"][1]
    assert (turn["tools_withdrawn"], turn["withdrawn_because"]) == (True, "early_answer")
    assert set(turn["early_answer"]) == {"forwarded_sha256", "response_sha256"} and len(receipt["native_turns"]) == 2
    assert "R1" not in json.dumps(turn["early_answer"])


def test_the_budget_turn_says_why_its_tools_were_withdrawn():
    tool, _ = _tool()
    _, provider, _ = _review([calls(GROUP, "G1"), gate.says(GOOD)], (tool, _submit()), tool_budget=1,
                             answer_schema=investigate.submission_schema(SUBMISSION))
    assert provider.official_review_receipt["native_turns"][1]["withdrawn_because"] == "budget"


def test_no_refusal_line_carries_any_value_the_model_sent(database):  # the pair tool's reader opens the case database
    # A synthetic long number in every kind of refused argument: a tool's enumerated target, a handle, a target
    # the domain refuses, and a final answer. Each refusal says which rule, never what was sent.
    from app.services.decisions import evidence_pair
    from app.services.decisions.investigate import ReviewToolFailure

    number = "6222000011112222"
    handle = {"type": "object", "additionalProperties": False, "required": ["a"],
              "properties": {"a": {"type": "string", "pattern": "^(R[0-9]{1,2}|@[1-9][0-9]{0,3}\\.[1-9][0-9]{0,8})$",
                                   "maxLength": 16}}}

    def domain(arguments):
        try:
            evidence_pair.named(1, {"seen": frozenset()}, arguments["a"], {})
        except evidence_pair.ArgumentError as error:
            raise ReviewToolFailure("target_invalid", str(error)) from None
        return "合成结论", {"rows": 1}

    cases = [((_tool()[0],), calls(GROUP, number)),
             ((_tool("look", schema=handle)[0],), calls("look", {"a": "@1." + number})),
             ((_tool("look", schema=handle, run=domain)[0],), calls("look", {"a": "@9.12345678"})),
             ((_submit(),), calls(wire.SUBMIT, {**GOOD, "basis": [number], number: number}))]
    for tools, call in cases:
        _, provider, seen = _review([call, gate.says(gate.ANSWER)], tools)
        refusal = seen[1]["messages"][-1]["content"]
        assert "未执行" in refusal or refusal in investigate.REFUSALS.values(), refusal
        for sent in (number, "12345678"):
            assert sent not in refusal and sent not in json.dumps(provider.official_review_receipt), refusal


def _original():
    from app.services.decisions import evidence
    from test_official_review_tools import _schema

    ran = []

    def read(_binding, args):
        ran.append(args["target"])
        return evidence.OriginalCells("合成原格", {}, (("table.csv", 2, 1),), False)

    tool = evidence.Tool(300, read, "读本题原格", _schema())
    [lent] = investigate.as_review_tools({GROUP: tool}, {GROUP: tool.target_schema}, {})
    return lent, ran


def _mixed_turn(name=wire.SUBMIT, *, complete=True, call_id="call_2", arguments=GOOD):
    call = {"index": 0, "id": call_id, "type": "function",
            "function": {"name": "mcp__fundstrace__" + name, "arguments": json.dumps(arguments)}}
    frames = [gate._chunk({"role": "assistant", "content": "SYN early text"}),
              gate._chunk({"tool_calls": [call]}), gate._chunk({}, "tool_calls"), gate._USAGE]
    return gate._stream(*frames, *(["[DONE]"] if complete else []))


def test_mixed_hand_in_discards_both_parts_before_a_single_constrained_answer():
    tool, ran = _original()
    fresh = {"answer": "R2", "basis": ["R2"], "excluded": [], "confidence": .8}
    answer, provider, seen = _review([calls(GROUP, "G1"), _mixed_turn(), gate.says(fresh)], (tool, _submit()),
                                     answer_schema=investigate.submission_schema(SUBMISSION))
    assert answer == fresh and ran == ["G1"]
    assert len(seen) == 3 and "tools" not in seen[-1] and "json_schema" in seen[-1]
    assert seen[1]["messages"] == seen[-1]["messages"]
    receipt = provider.official_review_receipt
    assert receipt["terminal_tool"] is False and receipt["final_round_constrained"]
    assert receipt["native_turns"][-1]["early_answer"]["rejected"] == "mixed_submission"
    assert "SYN early text" not in json.dumps(receipt)
    assert provider.last_review_tool_progress == (1, 1)


def _spoken_call(name=GROUP, target="G2", *, text="SYN early text", call_id="call_2"):
    """A sentence and then one evidence call, as the review model writes it."""
    call = {"index": 0, "id": call_id, "type": "function",
            "function": {"name": "mcp__fundstrace__" + name, "arguments": json.dumps({"target": target})}}
    return gate._stream(gate._chunk({"role": "assistant", "content": text}), gate._chunk({"tool_calls": [call]}),
                        gate._chunk({}, "tool_calls"), gate._USAGE, "[DONE]")


@pytest.mark.parametrize("text", ["SYN early text", json.dumps({**GOOD, "answer": "R2"})], ids=["sentence", "an answer"])
def test_text_before_an_evidence_call_is_dropped_and_the_call_is_served(text):
    tool, ran = _tool()
    answer, provider, seen = _review([_spoken_call(target="G1", text=text, call_id="call_1"),
                                      calls(wire.SUBMIT, GOOD, "call_2")], (tool, _submit()),
                                     answer_schema=investigate.submission_schema(SUBMISSION))
    # The answer is the one handed in; what stood beside the call is nowhere.
    assert answer == ACCEPTED and ran == ["G1"] and len(seen) == 2
    receipt = provider.official_review_receipt
    assert receipt["native_turns"][0]["text_dropped"] is True and "text_dropped" not in receipt["native_turns"][1]
    for kept in (seen[1]["messages"], receipt):
        assert text not in json.dumps(kept, ensure_ascii=False)
    assert investigate._paths(provider.last_review_paths)["review_text_dropped"] == 1


def test_a_call_with_text_passes_the_same_checks_as_one_without():
    tool, ran = _tool()
    # Arguments outside the schema are answered with their line.
    answer, _, seen = _review([_spoken_call(target="elsewhere", call_id="call_1"), calls(wire.SUBMIT, GOOD, "call_2")],
                              (tool, _submit()), answer_schema=investigate.submission_schema(SUBMISSION))
    assert answer == ACCEPTED and ran == [] and "未执行" in seen[1]["messages"][-1]["content"]


def test_text_and_a_call_on_the_turn_without_tools_end_the_review():
    tool, ran = _tool()
    answer, provider, _ = _review([calls(GROUP, "G1"), _spoken_call()], (tool, _submit()), tool_budget=1,
                                  answer_schema=investigate.submission_schema(SUBMISSION))
    assert (answer, ran, provider.last_review_stage) == (None, ["G1"], "native_stream_rejected")


@pytest.mark.parametrize("reply", [_spoken_call("other_tool"), _mixed_turn(complete=False)])
def test_text_beside_a_tool_not_lent_or_an_incomplete_turn_ends_the_review(reply):
    tool, ran = _original()
    answer, provider, seen = _review([calls(GROUP, "G1"), reply, gate.says(GOOD)], (tool, _submit()),
                                     answer_schema=investigate.submission_schema(SUBMISSION))
    assert answer is None and len(seen) == 2 and ran == ["G1"]
    assert not provider.official_review_receipt


def test_mixed_submission_then_invalid_text_is_not_retried_or_replaced_by_the_old_call():
    tool, ran = _original()
    bad = {"answer": "DEFER", "basis": [], "excluded": [], "confidence": .8}
    answer, provider, seen = _review([calls(GROUP, "G1"), _mixed_turn(), gate.says(bad), gate.says(GOOD)],
                                     (tool, _submit()), answer_schema=investigate.submission_schema(SUBMISSION))
    assert answer is None and provider.last_review_stage == "verdict_invalid"
    assert len(seen) == 3 and ran == ["G1"] and not provider.official_review_receipt


@pytest.mark.parametrize("second", [_mixed_turn(call_id="call_3"), _text(json.dumps(GOOD))], ids=["mixed", "text"])
def test_rejected_hand_in_cannot_buy_a_third_answer(second):
    tool, ran = _original()
    bad = {**GOOD, "basis": ["R0"]}
    answer, provider, seen = _review([calls(GROUP, "G1"), calls(wire.SUBMIT, bad, "call_2"),
                                      second, gate.says(GOOD)], (tool, _submit()),
                                     answer_schema=investigate.submission_schema(SUBMISSION))
    assert answer is None and provider.last_review_stage == "verdict_invalid"
    assert len(seen) == 3 and ran == ["G1"]
    assert provider.official_review_receipt is None


@pytest.mark.parametrize("revoked", [False, True])
def test_correction_starts_only_the_sse_envelope_before_the_new_answer(monkeypatch, revoked):
    from http.client import HTTPConnection
    from threading import Event
    from app.services.desktop_model_trial import ProviderError

    headers = Event()
    closed = Event()
    getresponse = HTTPConnection.getresponse

    def response(connection, *args, **kwargs):
        result = getresponse(connection, *args, **kwargs)
        if (result.getheader("Content-Type") == "text/event-stream"
                and result.getheader("Content-Length") is None):
            assert result.status == 200 and result.getheader("Connection") == "close"
            headers.set()
        return result

    def active():
        if closed.is_set():
            raise ProviderError("synthetic grant withdrawn")

    monkeypatch.setattr(HTTPConnection, "getresponse", response)
    tool, ran = _original()
    fresh = {"answer": "R2", "basis": ["R2"], "excluded": [], "confidence": .8}
    with gate._model([calls(GROUP, "G1"), _mixed_turn(), gate.says(fresh)]) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, gate.Host(gate.Session.review), wire.CHAT)
        provider.begin_decision()
        forward = provider._forward

        def slower(*args, **kwargs):
            if len(seen) == 2:
                assert headers.wait(3)
                if revoked:
                    closed.set()
            return forward(*args, **kwargs)

        monkeypatch.setattr(provider, "_forward", slower)

        def review():
            return provider.review_counterparty(gate.PROMPT, {}, None, active, None, tools=(tool, _submit()),
                                                answer_schema=investigate.submission_schema(SUBMISSION))

        if revoked:
            with pytest.raises(ProviderError):
                review()
            assert len(seen) == 2 and provider.official_review_receipt is None
        else:
            assert review() == fresh and len(seen) == 3
            assert provider.last_review_stage == "terminal_matched"
            assert "tools" not in seen[-1] and seen[-1]["messages"] == seen[-2]["messages"]
        assert headers.is_set() and ran == ["G1"]


@pytest.mark.parametrize("then,requests", [(gate.says(GOOD), 4), (_mixed_turn(call_id="call_3"), 3), (calls(wire.SUBMIT, GOOD, "call_3"), 3)],
                         ids=["text", "mixed", "alone"])
def test_a_mixed_hand_in_before_any_original_is_given_back_and_never_accepted_without_a_reading(then, requests):
    tool, ran = _tool()  # its results cite no original cell
    answer, provider, seen = _review([calls(GROUP, "G1"), _mixed_turn(), then, gate.says(GOOD)],
                                     (tool, _submit()), answer_schema=investigate.submission_schema(SUBMISSION))
    assert answer is None and ran == ["G1"] and not provider.official_review_receipt
    assert seen[2]["messages"][-1]["content"] == investigate.HANDED_BACK["read_first"] and "SYN early text" not in repr(seen)
    assert provider.last_review_stage == "native_stream_rejected" and len(seen) == requests


@pytest.mark.parametrize("last", [_mixed_turn(call_id="call_4"), calls(wire.SUBMIT, GOOD, "call_4")], ids=["mixed", "alone"])
def test_a_mixed_hand_in_is_saved_once_the_original_was_read(last):
    tool, ran = _original()
    answer, provider, seen = _review([_mixed_turn(call_id="call_1"), calls(GROUP, "G1", "call_2"), last, gate.says(GOOD)],
                                     (tool, _submit()), answer_schema=investigate.submission_schema(SUBMISSION))
    assert answer["answer"] == "R1" and ran == ["G1"]
    receipt = provider.official_review_receipt
    assert receipt["verdict_handed_back"] == ["read_first"] and receipt["verdict_refused"] == 0
    assert investigate._receipt_reads(receipt, (tool, _submit())) == 1


def test_a_basis_that_does_not_carry_its_answer_is_given_back_once_with_what_would():
    tool, _ran = _original()
    submission = investigate.Submission(("HELD", "OPEN"), investigate.VerdictSpec(
        ("SIGN", "CLOSE", "HEADING"), (), {"HELD": ("HEADING", "SIGN")}, citable={"HELD": ("HEADING", "SIGN"), "OPEN": ()}), False)
    say = lambda basis, at: calls(wire.SUBMIT, {"answer": "HELD", "basis": basis}, at)
    for wrong in (["HEADING"], ["HEADING", "SIGN", "CLOSE"]):
        answer, provider, seen = _review([calls(GROUP, "G1"), say(wrong, "call_2"), say(["HEADING", "SIGN"], "call_3")],
                                         (tool, _submit(submission=submission)), answer_schema=investigate.submission_schema(submission))
        assert answer == {"answer": "HELD", "basis": ["SIGN", "HEADING"]}
        assert seen[2]["messages"][-1]["content"] == investigate.HANDED_BACK["basis_unsupported"]
        assert provider.official_review_receipt["verdict_handed_back"] == ["basis_unsupported"]
    # A basis named only after a refusal of any kind is marked, one that stays as it was isn't.
    for first, added in (([], True), (["FOO"], True), ("SIGN", True), (["HEADING", "SIGN", "FOO"], None)):
        answer, provider, _seen = _review([calls(GROUP, "G1"), say(first, "call_2"), say(["HEADING", "SIGN"], "call_3")],
                                          (tool, _submit(submission=submission)), answer_schema=investigate.submission_schema(submission))
        assert answer == {"answer": "HELD", "basis": ["SIGN", "HEADING"]}
        receipt = provider.official_review_receipt
        assert receipt["verdict_refused"] == 1 and receipt.get("verdict_basis_added") is added
        assert investigate._paths(receipt).get("review_basis_added") == (1 if added else None)
    # A mixed hand-in refused after the reading counts as the first one too; so does one written as text.
    first, whole = {"answer": "HELD", "basis": ["HEADING"]}, {"answer": "HELD", "basis": ["SIGN", "HEADING"]}
    for refused, added in ((_mixed_turn(arguments=first), True), (gate.says(first), True),
                           (_mixed_turn(arguments=whole), None), (gate.says(whole), None)):
        answer, provider, _seen = _review([calls(GROUP, "G1"), refused, gate.says(whole)], (tool, _submit(submission=submission)),
                                          answer_schema=investigate.submission_schema(submission))
        assert answer == whole and provider.official_review_receipt.get("verdict_basis_added") is added
    # The second time it is taken as it came: the domain refuses the answer, and the look isn't lost.
    answer, provider, _seen = _review([calls(GROUP, "G1"), say(["HEADING", "SIGN", "CLOSE"], "call_2"), say(["HEADING", "SIGN", "CLOSE"], "call_3")],
                                      (tool, _submit(submission=submission)), answer_schema=investigate.submission_schema(submission))
    assert set(answer["basis"]) == {"HEADING", "SIGN", "CLOSE"}


@pytest.mark.parametrize("last,added", [("HELD", None), ("OPEN", True)])
def test_another_answer_on_the_codes_refused_for_the_first_is_marked(last, added):
    tool, _ran = _original()
    submission = investigate.Submission(("HELD", "OPEN"), investigate.VerdictSpec(
        ("SIGN", "HEADING"), (), {"HELD": ("HEADING",)}, citable={"HELD": ("HEADING",), "OPEN": ("HEADING", "SIGN")}), False)
    hand = lambda answer, at: calls(wire.SUBMIT, {"answer": answer, "basis": ["HEADING", "SIGN"]}, at)
    answer, provider, _seen = _review([calls(GROUP, "G1"), hand("HELD", "call_2"), hand(last, "call_3")],
                                      (tool, _submit(submission=submission)), answer_schema=investigate.submission_schema(submission))
    receipt = provider.official_review_receipt
    assert answer["answer"] == last and receipt["verdict_handed_back"] == ["basis_unsupported"]
    assert receipt.get("verdict_basis_added") is added
