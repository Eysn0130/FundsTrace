"""G5: the first round of review (the "+1"), synthetic only, no model process."""
from contextlib import contextmanager
from decimal import Decimal
import json

import pytest

from app import db
from app.services.decisions import gates, import_queue, review
from app.services.desktop_model_trial import Choice, ProviderError
from test_automatic_table_import import preview
from test_decisions_import_queue import DIRECTION, NO_DIRECTION, first_endpoints
from test_official_review_tools import agent_review, calls, gate as gateway, hands_in


def first(one, two):
    return {"d1-2b": Choice(*one), "d3-nano": Choice(*two)}


@pytest.mark.parametrize("answers, asked", [
    ((("C3", 0.9), ("C5", 0.9)), True),      # a decidable split
    ((("C3", 0.9), ("NONE", 0.9)), True),    # one grounded, one pending
    ((("C3", 0.5), ("NONE", 0.9)), True),    # disagreement even without a confident proposal
    ((("NONE", 0.9), ("NONE", 0.9)), False),  # both confidently abstain
    ((("NONE", 0.6), ("NONE", 0.9)), True),   # a weak agreement still needs review
    ((("C3", 0.5), ("C3", 0.6)), True),      # weak agreement
    ((("C3", 0.99), ("C3", 0.75)), False),
    ((("C3", 0.52), ("C3", 0.98)), True),
    ((("C3", 0.4), ("C5", 0.5)), True),
    ((("C3", None), ("C5", 0.9)), False),
])
def test_review_is_asked_on_a_split_or_weak_agreement(answers, asked):
    answers = first(*answers)
    gate = gates.first_agreement(answers, threshold=0.75, abstain={"NONE"})
    assert gates.reviewable(answers, gate, threshold=0.75, abstain={"NONE"}) is asked


@pytest.mark.parametrize("named, expected", [
    ("C3", gates.BlindTally(True, "C3", None)),
    ("C5", gates.BlindTally(False, None, "review_disagree")),  # C5's first answer is below the gate
    ("C7", gates.BlindTally(False, None, "review_disagree")),
    ("NONE", gates.BlindTally(False, None, "review_abstained")),
    (None, gates.BlindTally(False, None, "review_invalid")),
])
def test_historical_two_vote_tally_keeps_the_first_score_cutoff(named, expected):
    answers = first(("C3", 0.9), ("C5", 0.6))
    tally = gates.review_vote(answers, named, threshold=0.75, abstain={"NONE"})
    assert tally == expected and not isinstance(tally, gates.Gate)


class Host:
    def __init__(self, state=None):
        self.state = state

    def available(self):
        return self.state


class Provider:
    def __init__(self, firsts, reply, host=None):
        self.firsts, self.reply, self.host, self.prompts = firsts, reply, host or Host(), []

    def single_choice(self, tag, material, question, options):
        return Choice(*self.firsts[tag])

    def review_counterparty(self, prompt, offers, read, fresh, binding, *, tool_budget=None, answer_schema=None,
                            tools=(), thinking=False, reasoning=None):
        assert thinking is False
        self.reasoning = getattr(self, "reasoning", []) + [reasoning]
        self.prompts.append((prompt, offers, read, fresh, binding, answer_schema))
        if tools:
            assert "declarations" not in offers
            replies = [calls("column_profile", {"column": 3}), calls("direction_balance", {"column": 3}, "call_2"),
                       hands_in(self.reply["choice"])]
            return agent_review(self, replies, prompt, offers, read, fresh, binding, tools=tools,
                                answer_schema=answer_schema, thinking=thinking)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_the_review_reads_the_same_material_without_the_first_answers_or_tools():
    provider = Provider({}, {"choice": "C3"})
    options = {"C3": "[C3] 标记", "C5": "[C5] 对方", "NONE": "没有足够依据"}
    assert review.choice(provider, "原表材料", "哪一列是方向？", options) == "C3"
    [(prompt, offers, read, fresh, binding, schema)] = provider.prompts
    assert prompt.startswith("原表材料\n\n哪一列是方向？") and "d1-2b" not in prompt and "0.9" not in prompt
    assert (offers, read, fresh, binding) == ({}, None, None, None)
    assert schema["properties"]["choice"]["enum"] == ["C3", "C5", "NONE"]


def test_the_reviewer_reasons_with_the_configured_allowances_and_is_named_after_them(monkeypatch):
    from app.services import official_review_wire as wire

    # As shipped until a tier is measured: no reasoning on any turn.
    assert (review.BLIND_REASONING, review.TOOL_TURN_REASONING, review.FINAL_REASONING) == (0, 0, 0)
    assert review.REVIEW_VERSION == "review-agent-v12-qwen35-9b-reasoning-0-0-0-cited-review-window-16384-7680-case-tools-v5"
    provider = Provider({}, {"choice": "C3"})
    assert review.choice(provider, "材料", "问", {"C3": "a", "NONE": "b"}) == "C3"
    assert provider.reasoning == [wire.Reasoning(0, 0)] and wire.check_reasoning(provider.reasoning[0]) is None
    # The blind answer offers no tool: its allowance is the one of a turn that can only answer.
    monkeypatch.setattr(review, "BLIND_REASONING", 2048)
    assert review.choice(provider, "材料", "问", {"C3": "a", "NONE": "b"}) == "C3"
    assert provider.reasoning[-1] == wire.Reasoning(0, 2048)


@pytest.mark.parametrize("reply", [{"choice": "C9"}, {"answer": "C3"}, "C3", {"choice": "C3", "extra": 1}])
def test_an_invalid_review_reply_names_nothing(reply):
    assert review.choice(Provider({}, reply), "材料", "问", {"C3": "a", "NONE": "b"}) is None


class Runtime:
    def __init__(self, provider, review_state="ready"):
        self.provider, self.review_state = provider, review_state

    def status(self):
        return {"state": "ready", "reason": None,
                "review": {"state": self.review_state,
                           "reason": None if self.review_state == "ready" else "review_isolation_unavailable"}}

    def facts(self):
        return {"parameters_sha256": "p" * 64, "build": "b1"}

    @contextmanager
    def lease(self, roles):
        assert tuple(roles) == ("d1-2b", "d3-nano")
        yield self.provider


@pytest.fixture
def runtime(client):
    def install(provider, review_state="ready"):
        client.app.state.model_runtime = Runtime(provider, review_state)
    yield install
    import_queue.settle(client.app, 10)
    if (queue := getattr(client.app.state, "decision_queue", None)) is not None:
        queue.close()
        del client.app.state.decision_queue
    if hasattr(client.app.state, "model_runtime"):
        del client.app.state.model_runtime


def direction_attempt(case):
    [row] = [row for row in db.q_raw("select position, outcome, reason, gate_passed, counts_json from model_attempts "
                                     "where case_id=?", [case]) if row["position"].endswith(":c3")]
    return row["outcome"], row["reason"], row["gate_passed"], json.loads(row["counts_json"]).get("review_asked")


class Answers(Provider):
    """Only the unresolved third physical column receives a claim."""

    def single_choice(self, tag, material, question, options):
        assert "self_account" not in options
        assert DIRECTION in options["direction"]
        assert question.startswith(("第3列", "第5列"))
        if question.startswith("第3列"):
            assert '待判 R1C3表头="标记"' in material
            return Choice(*self.firsts[tag])
        return Choice("NONE", 0.99)


@pytest.mark.parametrize("reply, expected", [
    ({"choice": "direction"}, ("undecided", "review_vote_unmeasured", False, 1)),
    ({"choice": "NEW"}, ("undecided", "review_disagree", False, 1)),
    ({"choice": "NONE"}, ("undecided", "review_abstained", False, 1)),
    ({"choice": "C9"}, ("failed", "review_invalid", False, 1)),
])
def test_an_import_split_is_reviewed_and_two_votes_are_recorded_not_staged(client, make_case, runtime, reply, expected):
    # The new-column choice is below the gate. Review agreeing with it is no second vote.
    provider = Answers({"d1-2b": ("direction", 0.9), "d3-nano": ("NEW", 0.6)}, reply)
    runtime(provider)
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert direction_attempt(case) == expected
    # Only the split was reviewed; the abstaining questions were not.
    assert "首判候选" not in provider.prompts[0][0]
    assert provider.prompts[0][4] is None
    if reply["choice"] in {"direction", "NEW", "NONE"}:
        assert len(provider.prompts) == 2
        assert "首判候选" in provider.prompts[1][0] and provider.prompts[1][4]["case_id"] == int(case)
        assert provider.prompts[1][4]["import_id"] == view["import_id"]
        assert provider.prompts[1][4]["region_last_row"] == 6
        assert 3 in provider.prompts[1][4]["columns"] and 4 not in provider.prompts[1][4]["columns"]
        assert [row["tool"] for row in provider.official_review_receipt["tool_calls"]] == [
            "column_profile", "direction_balance", "submit_verdict"]
        assert "SYN-A" not in repr(provider.official_review_receipt)
    else:
        assert len(provider.prompts) == 1
    assert client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions",
                      params={"revision": view["ready_evidence"]["revision"]}).json()["decisions"] == []


def test_without_the_review_host_the_split_stays_with_the_first_answers(client, make_case, runtime):
    provider = Answers({"d1-2b": ("direction", 0.9), "d3-nano": ("NEW", 0.9)}, {"choice": "direction"}, host=Host("review_isolation_unavailable"))
    runtime(provider, review_state="unavailable")
    case = make_case()
    preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert direction_attempt(case) == ("undecided", "first_disagree", False, None)
    assert provider.prompts == []


def test_a_host_that_fails_during_review_keeps_the_question_open(client, make_case, runtime):
    provider = Answers({"d1-2b": ("direction", 0.9), "d3-nano": ("NONE", 0.9)}, ProviderError("official review unavailable"))
    runtime(provider)
    case = make_case()
    preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    # Not an invalid reply and not settled on the first answers: asked again on the user's next trigger.
    assert direction_attempt(case) == ("failed", "review_isolation_unavailable", False, 1)
    row = db.q_raw("select material_sha256 from model_attempts where case_id=? and position like '%:c3'", [case])
    assert row[0]["material_sha256"]


@pytest.mark.parametrize("at_stop,error,reason", [
    (False, ProviderError("official review unavailable"), "review_interrupted"),
    (True, ProviderError("official review unavailable"), "review_timeout"),
    (False, TimeoutError(), "review_timeout"),
    (False, ProviderError("model deadline reached"), "review_timeout"),
    (None, ProviderError("official review unavailable"), "review_timeout"),
])
def test_cleanup_time_does_not_reclassify_an_interrupted_review(monkeypatch, at_stop, error, reason):
    provider = Provider({}, error)
    provider.deadline = 61
    provider.last_review_stage = "review_interrupted"
    provider.last_review_deadline_reached = at_stop
    monkeypatch.setattr(review, "monotonic", lambda: 61.25)
    assert review.failure_reason(provider, error) == reason


def test_a_runtime_that_cannot_serve_the_review_is_not_enabled(client, make_case, runtime):
    from app.services.model_runtime import Unavailable

    provider = Answers({"d1-2b": ("direction", 0.9), "d3-nano": ("NEW", 0.9)}, Unavailable("insufficient_memory"))
    runtime(provider)
    case = make_case()
    preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert direction_attempt(case)[:2] == ("not_enabled", "model_not_enabled")


def test_a_host_gone_since_the_question_was_bound_keeps_it_open(client, make_case, runtime):
    provider = Answers({"d1-2b": ("direction", 0.9), "d3-nano": ("NEW", 0.9)}, {"choice": "direction"},
                       host=Host("review_isolation_unavailable"))
    runtime(provider)  # status says ready when the question is bound
    case = make_case()
    preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert direction_attempt(case)[:2] == ("failed", "review_isolation_unavailable") and provider.prompts == []


def test_a_measured_import_review_can_only_stage_a_proposal_after_investigation(client, make_case, runtime, monkeypatch):
    monkeypatch.setattr(import_queue, "REVIEW_MEASURED", True)
    provider = Answers({"d1-2b": ("direction", 0.9), "d3-nano": ("NEW", 0.9)}, {"choice": "direction"})
    runtime(provider)
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert direction_attempt(case)[:2] == ("suggested", None)
    assert len(provider.prompts) == 2 and "首判候选" in provider.prompts[-1][0]
    [decision] = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions",
                            params={"revision": view["ready_evidence"]["revision"]}).json()["decisions"]
    assert decision["column"] == 3 and decision["review"] == {"model": "qwen35-9b", "choice": "direction"}
    assert decision["admission"] == "confirm_required"
    assert not db.q_raw("select 1 from flows where case_id=?", [case])


def test_a_review_vote_on_a_rule_column_is_refused(client, make_case, runtime, monkeypatch):
    monkeypatch.setattr(import_queue, "REVIEW_MEASURED", True)
    # Column 4 is the own account by rule. Neither the target nor the field
    # can be proposed by a review, even with the synthetic measurement switch.
    provider = Answers({"d1-2b": ("direction", 0.9), "d3-nano": ("NEW", 0.6)},
                       {"choice": "self_account"})
    runtime(provider)
    case = make_case()
    preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert direction_attempt(case)[:2] == ("failed", "review_invalid")
    assert "self_account" not in provider.prompts[0][5]["properties"]["choice"]["enum"]
    assert db.q_raw("select position from import_column_decisions where case_id=?", [case]) == []
    assert db.q_raw("select position from model_attempts where case_id=? and position like '%:c4'", [case]) == []


@pytest.mark.parametrize("firsts, expected", [
    ((("direction", 0.49), ("direction", 0.68)), "review_disagree"),
    ((("direction", 0.90), ("direction", 0.68)), "review_vote_unmeasured"),
    ((("direction", 0.46), ("NEW", 0.67)), "review_disagree"),
])
def test_weak_answers_receive_a_blind_review_and_bound_tool_check_but_no_write(
        client, make_case, runtime, firsts, expected, monkeypatch):
    # An unmeasured question still cannot stage even three matching answers.
    monkeypatch.setattr(import_queue, "DIRECTION_HINT_VERSION", None)
    provider = Answers(dict(zip(gates.FIRST, firsts)), {"choice": "direction"})
    runtime(provider)
    cid = make_case()
    view = preview(client, cid, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert direction_attempt(cid) == ("undecided", expected, False, 1)
    blind, lookup = provider.prompts
    assert blind[4] is None and "首判候选" not in blind[0]
    assert '待判 R1C3表头="标记" 样值 R2C3="J" R4C3="D" R5C3="J"' in blind[0]
    assert lookup[4]["import_id"] == view["import_id"] and lookup[4]["columns"] == [3]
    assert "SYN-A" not in lookup[0] and "SYN-B" not in lookup[0]
    assert [row["tool"] for row in provider.official_review_receipt["tool_calls"]] == [
        "column_profile", "direction_balance", "submit_verdict"]
    [receipt] = db.q_raw("select counts_json from model_attempts where case_id=? and position like '%:c3'", [cid])
    counts = json.loads(receipt["counts_json"])
    # Two reads and the hand-in of the answer.
    assert (counts["review_tool_calls"], counts["review_tools_executed"], counts["review_tools_forwarded"]) == (3, 2, 2)
    assert counts["review_terminal_matched"] == 1
    assert db.q_raw("select position from import_column_decisions where case_id=?", [cid]) == []
    assert client.get(f"/api/v1/cases/{cid}/flows").raise_for_status().json()["total"] == 0


@pytest.mark.parametrize("old_review_measured", [False, True])
def test_narrowing_a_mixed_question_never_qualifies_a_weak_direction_match(
        client, make_case, runtime, monkeypatch, old_review_measured):
    monkeypatch.setattr(import_queue, "REVIEW_MEASURED", old_review_measured)
    provider = Answers({"d1-2b": ("direction", .90), "d3-nano": ("direction", .68)}, {"choice": "direction"})
    runtime(provider)
    case = make_case()
    # An unfamiliar note keeps two genuine questions after the expanded
    # direct role vocabulary took over 业务附言.
    view = preview(client, case, NO_DIRECTION.replace("对方".encode(), "交易明细附言".encode()))
    assert not any(e["column_index"] == "5" for e in view["table_summary"]["mapping_evidence"])
    assert import_queue.settle(client.app, 10)
    assert direction_attempt(case) == ("undecided", "review_vote_unmeasured", False, 1)
    blind, lookup = provider.prompts
    assert blind[5]["properties"]["choice"]["enum"] == ["direction", "NEW", "NONE"]
    assert "首判候选" not in blind[0] and lookup[4]["columns"] == [3, 5]
    assert not db.q_raw("select 1 from import_column_decisions where case_id=?", [case])


def test_the_resolved_note_leaves_only_a_nonwriting_direction_hint(client, make_case, runtime):
    from test_decisions_import_queue import staged

    provider = Answers({"d1-2b": ("direction", .90), "d3-nano": ("direction", .68)}, {"choice": "direction"})
    runtime(provider)
    case = make_case()
    view = preview(client, case, NO_DIRECTION.replace("对方".encode(), "业务附言".encode()))
    assert any(e["field"] == "summary" and e["column_index"] == "5" for e in view["table_summary"]["mapping_evidence"])
    assert import_queue.settle(client.app, 10)
    [hint] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (hint["column"], hint["field"], hint["admission"]) == (3, "direction", "confirm_required")
    assert provider.prompts[1][4]["columns"] == [3]
    assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0


@pytest.mark.parametrize("tail,allowed", [("D", True), ("J", True), ("20260821", False), ("", False)])
def test_only_the_whole_marker_column_can_be_suggested_after_a_weak_match(
        client, make_case, runtime, tail, allowed):
    provider = Answers({"d1-2b": ("direction", .90), "d3-nano": ("direction", .68)}, {"choice": "direction"})
    runtime(provider)
    case = make_case()
    raw = NO_DIRECTION.replace(b"4.00,D,", f"4.00,{tail},".encode())
    view = preview(client, case, raw)
    assert import_queue.settle(client.app, 15)
    result = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions",
                        params={"revision": view["ready_evidence"]["revision"]}).raise_for_status().json()
    if allowed:
        [proposal] = result["decisions"]
        assert (proposal["field"], proposal["column"], proposal["admission"]) == ("direction", 3, "confirm_required")
        blind, investigation = provider.prompts
        assert blind[4] is None and "首判候选" not in blind[0]
        assert investigation[4]["columns"] == [3] and "首判候选" in investigation[0]
        counts = proposal["material_counts"]
        assert counts["review_terminal_matched"] == 1 and counts["review_tools_forwarded"] == 2
        assert direction_attempt(case)[:2] == ("suggested", None)
    else:
        assert not result["decisions"]
    assert "direction" not in view["mapping"]
    assert not db.q_raw("select 1 from flows where case_id=?", [case])


@pytest.mark.parametrize("tail,allowed", [("D", True), ("J", True), ("20260821", False), ("", False), ("支", False)])
def test_strong_direction_agreement_checks_even_unsampled_rows(client, make_case, runtime, tail, allowed):
    provider = Answers({"d1-2b": ("direction", .98), "d3-nano": ("direction", .99)}, {"choice": "direction"})
    runtime(provider)
    case = make_case()
    view = preview(client, case, NO_DIRECTION.replace(b"4.00,D,", f"4.00,{tail},".encode()))
    assert import_queue.settle(client.app, 15)
    result = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions",
                        params={"revision": view["ready_evidence"]["revision"]}).raise_for_status().json()
    assert bool(result["decisions"]) is allowed
    assert not provider.prompts
    assert "direction" not in view["mapping"]
    assert not db.q_raw("select 1 from flows where case_id=?", [case])


@pytest.mark.parametrize("cells, permitted", [
    (("取款", "存款"), True), (("收", "支"), True), (("D:借", "C:贷"), True),
    (("1-借", "2-贷", "1-借"), True), (("A-收入", "B-支出"), True),
    (("A-收入", "A-支出"), False), (("A-收入", "B:支出"), False),
    (("A-收入", "B-支出", "未处理"), False), (("0", "1"), False),
    (("支出", "贷"), False), (("D:借", "C:贷", ""), False),
])
def test_direction_shape_needs_one_consistent_codebook(cells, permitted):
    assert import_queue._flag_shape(cells) is permitted


@pytest.mark.parametrize("incoming,outgoing", [("贷", "借"), ("2-贷", "1-借"), ("J", "D")])
def test_a_blind_match_checks_unfamiliar_flags_against_the_full_balance_chain(
        client, make_case, runtime, incoming, outgoing):
    provider = Answers({"d1-2b": ("direction", .90), "d3-nano": ("direction", .68)}, {"choice": "direction"})
    runtime(provider)
    case = make_case()
    raw = ("交易时间,交易金额,标记,余额,对方账号,本方账号,币种\n"
           f"2026-01-01 10:01:00,100.00,{incoming},1100.00,SYN-C,00000123,CNY\n"
           f"2026-01-01 10:02:00,20.00,{outgoing},1080.00,SYN-D,00000123,CNY\n"
           f"2026-01-01 10:03:00,3.00,{outgoing},1077.00,SYN-E,00000123,CNY\n"
           f"2026-01-01 10:04:00,60.00,{outgoing},1137.00,SYN-F,00000123,CNY\n")
    preview(client, case, raw.encode())
    assert import_queue.settle(client.app, 15)
    assert len(provider.prompts) == 2
    assert "首判候选" not in provider.prompts[0][0] and "首判候选" in provider.prompts[1][0]
    assert direction_attempt(case)[:2] == ("undecided", "direction_balance_conflict")
    assert not db.q_raw("select 1 from flows where case_id=?", [case])


@pytest.mark.parametrize("stage,reason", [
    ("mcp_protocol_version_rejected", "review_invalid"),
    ("host_terminal_mismatch", "review_invalid"),
    ("proposal_shape_invalid", "review_invalid"),
    ("native_stream_incomplete", "review_interrupted"),
    ("tool_timeout", "investigation_timeout"),
    ("tool_interrupted", "investigation_interrupted"),
    ("after_lookup", "investigation_timeout"),
])
def test_failed_gateway_exchange_keeps_the_original_mapping_cell_retryable(
        client, make_case, runtime, monkeypatch, stage, reason):
    from app.services.decisions import evidence_import
    from app.services.official_review_gateway import OfficialReviewProvider

    class ReviewHost(gateway.Host):
        def available(self):
            return None

        def run(self, material, **kwargs):
            self.prompt = material
            return super().run(material, **kwargs)

    def script(session):
        if stage == "mcp_protocol_version_rejected":
            session.connect()
            assert session.rpc("tools/list", version="1900-01-01")[0] == 400
            return ""
        text = session.review(prompt=host.prompt)
        if stage == "after_lookup" and "首判候选" in host.prompt:
            provider.deadline = 0  # The native reply arrived, but the host missed the deadline.
        return json.dumps({"choice": "NEW"}) if stage == "host_terminal_mismatch" else text

    def interrupted(*args, **options):
        raise TimeoutError if stage == "tool_timeout" else InterruptedError

    host = ReviewHost(script, context_window=16384)
    firsts = Answers({"d1-2b": ("direction", .95), "d3-nano": ("NEW", .91)}, None)
    replies = [gateway.says({"choice": "direction"})]
    if stage == "proposal_shape_invalid":
        replies = [gateway.says(["direction"])]
    elif stage == "native_stream_incomplete":
        replies = [gateway._stream(gateway._chunk({"content": "{"}, "length"))]
    elif stage.startswith("tool_"):
        monkeypatch.setattr(evidence_import, "column_profile", interrupted)
        replies.append(calls("column_profile", {"column": 3}))
    elif stage == "after_lookup":
        replies += [calls("column_profile", {"column": 3}), hands_in("direction")]
    with gateway._model(replies) as (port, seen), first_endpoints(firsts.single_choice) as endpoints:
        provider = OfficialReviewProvider({**endpoints, gateway.MODEL: ("127.0.0.1", port)}, host, gateway.wire.CHAT)
        runtime(provider)
        case = make_case()
        view = preview(client, case, NO_DIRECTION)
        assert import_queue.settle(client.app, 10)
        if stage == "after_lookup":
            assert provider.last_review_stage == "review_interrupted"
            [row] = db.q_raw("select counts_json from model_attempts where case_id=? and position like '%:c3'", [case])
            counts = json.loads(row["counts_json"])
            assert counts["review_tools_executed"] == counts["review_tools_forwarded"] == 1
            assert counts["review_tool_calls"] == counts["review_terminal_matched"] == 0
        else:
            assert provider.last_review_stage == ("tool_failed" if stage.startswith("tool_") else stage)
        assert provider.official_review_receipt is None
        assert direction_attempt(case) == ("failed", reason, False, 1)
        url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
        revision = view["ready_evidence"]["revision"]
        assert client.get(url, params={"revision": revision}).raise_for_status().json()["decisions"] == []
        assert len(seen) == (0 if stage == "mcp_protocol_version_rejected" else len(replies))
        firsts.firsts["d3-nano"] = ("direction", .93)
        # An expired lease cannot deliver fresh votes. The next user request
        # leases a new provider while keeping the same model configuration.
        runtime(OfficialReviewProvider({**endpoints, gateway.MODEL: ("127.0.0.1", port)}, host, gateway.wire.CHAT))
        ask = {"revision": revision, "member_path": "table.csv", "header_row": 1, "field": "C3"}
        assert client.post(url, json=ask).raise_for_status().json() == {"queued": True}
        assert import_queue.settle(client.app, 10)
        assert direction_attempt(case)[:2] == ("suggested", None)
        assert client.get(f"/api/v1/cases/{case}/flows").raise_for_status().json()["total"] == 0


@pytest.mark.parametrize("version,model", [
    ("review-agent-v5-no-thinking", "qwen35-4b"),
    ("review-agent-v11-qwen35-9b-reasoning-0-0-0-cited-review", "qwen35-9b"),
    ("review-agent-v10-qwen35-9b-reasoning-0-0-0-cited-review", "qwen35-9b"),
    ("review-agent-v9-qwen35-9b-reasoning-0-0-0-cited-review", "qwen35-9b"),
    ("review-agent-v8-qwen35-9b-reasoning-0-0-0-staged-time", "qwen35-9b"),
])
def test_a_previous_review_cannot_settle_the_same_question_after_the_upgrade(
        client, make_case, runtime, monkeypatch, version, model):
    provider = Answers({"d1-2b": ("direction", 0.91), "d3-nano": ("direction", 0.46)}, {"choice": "NONE"})
    runtime(provider)
    case = make_case()
    with monkeypatch.context() as previous:
        # Keep identical model-runtime facts to test the reviewer binding itself.
        previous.setattr(review, "REVIEW_VERSION", version)
        previous.setattr(review, "RECHECK", model)
        view = preview(client, case, NO_DIRECTION)
        assert import_queue.settle(client.app, 10)
        assert len(provider.prompts) == 2  # Blind abstention followed by an original-cell investigation.
        assert not db.q_raw("select 1 from import_column_decisions where import_id=?", [view["import_id"]])

    provider.reply = {"choice": "direction"}
    import_queue.enqueue(client.app, case, view["import_id"], view)
    assert import_queue.settle(client.app, 10)
    assert len(provider.prompts) == 4
    assert provider.prompts[0][0] == provider.prompts[2][0]
    assert "首判候选" not in provider.prompts[2][0] and "首判候选" in provider.prompts[3][0]
    [entry] = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions",
                         params={"revision": view["ready_evidence"]["revision"]}).raise_for_status().json()["decisions"]
    assert entry["review"] == {"model": "qwen35-9b", "choice": "direction"}
    assert entry["admission"] == "confirm_required" and not db.q_raw("select 1 from flows")

def test_low_confidence_blind_match_cannot_survive_an_unserved_investigation(client, make_case, runtime):
    from app.services.desktop_model_trial import ProviderError

    class Interrupted(Answers):
        def review_counterparty(self, *args, **kwargs):
            if kwargs.get("tools"):
                self.interrupted = True
                self.last_review_stage = "review_interrupted"
                raise ProviderError("synthetic interruption")
            return super().review_counterparty(*args, **kwargs)

    provider = Interrupted({"d1-2b": ("direction", .90), "d3-nano": ("direction", .68)}, {"choice": "direction"})
    runtime(provider)
    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 15) and provider.interrupted
    assert direction_attempt(case)[:2] == ("failed", "investigation_interrupted")
    assert not db.q_raw("select 1 from import_column_decisions where import_id=?", [view["import_id"]])
    assert not db.q_raw("select 1 from flows where case_id=?", [case])


def test_cold_weak_direction_requires_its_actual_investigation_attempt(client, make_case, runtime, monkeypatch):
    from test_decisions_import_queue import staged

    provider = Answers({"d1-2b": ("direction", .9), "d3-nano": ("direction", .68)}, {"choice": "direction"})
    runtime(provider)
    cid = make_case()
    view = preview(client, cid, NO_DIRECTION)
    assert import_queue.settle(client.app, 15)
    monkeypatch.setattr(import_queue, "_plans", {})
    monkeypatch.setattr(import_queue, "_skipped", {})
    current = staged(client, cid, view).raise_for_status().json()
    [offer] = current["decisions"]
    assert offer["status"] == "suggested" and offer["gate"]["investigation_binding"]
    # An older terminal vote on the same location retains its history
    # without an investigation. The proposal alone cannot replace the receipt.
    db.x("""update model_attempts set counts_json='{"review_asked":1,"blind_vote_matched":1}'
            where case_id=? and position=?""", [cid, offer["position"]])
    for _ in range(2):
        history = staged(client, cid, view).raise_for_status().json()
        assert [d["status"] for d in history["decisions"]] == ["superseded"]
        [cell] = [q for q in history["questions"] if q.get("column") == 3]
        assert (cell["state"], cell["reason_class"]) == ("undecided", "unfinished")
    assert len(provider.prompts) == 2 and not db.q_raw("select 1 from flows")


DIRECTED = [{"amount": Decimal(amount), "payer_account": "SYN-A" if way == "J" else "", "payee_account": "" if way == "J" else "SYN-A"}
            for amount, way in (("100.25", "J"), ("22.50", "D"), ("3.00", "J"), ("4.00", "D"))]


@pytest.mark.parametrize("second", [.68, .95])
@pytest.mark.parametrize("forget", [True, False])
def test_frozen_manual_direction_is_rechecked_as_the_users_decision(
        client, make_case, database, runtime, second, forget, monkeypatch):
    from test_cross_source_support import cold_reopen
    from test_decisions_import_queue import staged
    from test_folder_evidence import complete
    from test_import_column_apply import active_sources
    from test_import_column_decision import repreview

    case = make_case()
    provider = Answers({"d1-2b": ("direction", .90), "d3-nano": ("direction", second)}, {"choice": "direction"})
    first_calls = []
    original_choice = provider.single_choice

    def single_choice(tag, material, question, options):
        if question.startswith("第3列"):
            first_calls.append(tag)
        return original_choice(tag, material, question, options)

    provider.single_choice = single_choice
    runtime(provider)
    original = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 15)
    [offer] = staged(client, case, original).raise_for_status().json()["decisions"]
    assert offer["column"] == 3 and offer["status"] == "suggested"
    if second < .75:
        assert offer["material_counts"]["review_terminal_matched"] == 1
    choice = {"receipt_id": offer["position"], "confirmed_by_user": True}
    current = repreview(client, case, original, column_decisions=[choice]).raise_for_status().json()
    assert import_queue.settle(client.app, 15)
    result = complete(client, case, current, ready=True)["result"]
    # The user named the column, so D is 贷 (in) and J is 借 (out) in all four rows (ruling of 2026-12-28 on D and J).
    assert result["ok"] == 4 and result["model_mapping"][0]["basis"] == "manual_override"
    assert db.q_raw("select amount,payer_account,payee_account from flows where case_id=? order by trade_time", [case]) == DIRECTED
    [saved] = db.q_raw("select * from import_column_memory")
    if forget:
        assert client.delete(f"/api/v1/import-column-memory/{saved['header_sha256']}/direction").status_code == 204
    before = db.q_raw("select * from import_column_memory")
    assert before == ([] if forget else [saved])
    cold_reopen(database)
    source = original["import_id"]
    url = f"/api/v1/cases/{case}/imports/{source}/column-decisions/apply"
    body = {"manual_review": True, "preview_only": True}
    first, latest = (v["ready_evidence"]["revision"] for v in (original, current))
    assert first != latest
    assert client.post(url, json={**body, "ready_revision": first}).status_code == 409
    if second == .95 and forget:
        # The receipt has no live column selector when the new reading
        # cannot reproduce a formerly accepted direction.
        with monkeypatch.context() as changed:
            changed.setattr(import_queue, "_direction_refusal", lambda *_args, **_kwargs: "column_role_conflict")
            refused = client.post(url, json={**body, "ready_revision": latest})
            assert refused.status_code == 422
            error = refused.json()["error"]
            assert error["code"] == "column_decision_invalid"
            assert "原批次已保留" in error["message"] and "重新导入" in error["message"]
            assert active_sources(case) == [source]
    response = client.post(url, json={**body, "ready_revision": latest}).raise_for_status().json()
    assert not response["committed"] and response["preview"]["mapping"]["direction"] == current["mapping"]["direction"]
    assert active_sources(case) == [source]
    assert db.q_raw("select amount,payer_account,payee_account from flows where case_id=? order by trade_time", [case]) == DIRECTED

    assert response["preview"]["ready_evidence"]["revision"] not in (first, latest)
    assert db.q_raw("select * from import_column_memory") == before
    assert import_queue.settle(client.app, 15)
    first_calls.clear()
    another = make_case("SYN subsequent header")
    preview(client, another, NO_DIRECTION)
    assert import_queue.settle(client.app, 15)
    assert sorted(first_calls) == (list(gates.FIRST) if forget else [])
    assert db.q_raw("select * from import_column_memory") == before
