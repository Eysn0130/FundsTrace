"""The review's stepwise investigation (G1') with a scripted review host and the import evidence tools."""
import json

import pytest

from app.services.decisions import evidence, evidence_import, evidence_pair, evidence_trace, investigate, registry
from app.services.decisions.investigate import ReviewToolFailure, Step, as_review_tools, fixed, limited
from app.services.desktop_model_trial import ProviderError
from app.services.model_runtime import Unavailable
from test_decisions_evidence_import import _LEDGER
from test_decisions_evidence_pair import _GROUP
from test_decisions_evidence_trace import _LEDGER as _TRACE_LEDGER


OPTIONS = {"C2": "第2列", "C5": "第5列", "none": "无法判断"}
BINDING = {"columns": [2, 5, 6]}


class Host:
    """Answers each review call from a script and keeps what it was asked."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.asked = []

    def review_counterparty(self, prompt, offers, read, fresh, binding, *, answer_schema=None):
        assert offers == {} and read is None and fresh is None and binding is None
        self.asked.append((prompt, answer_schema))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def tools(monkeypatch):
    reads = []
    monkeypatch.setattr(evidence_import, "_read", lambda binding: reads.append(
        {key: value for key, value in binding.items() if key != "seen"}) or _LEDGER)  # "seen": the run's own
    schemas = {name: evidence_import.schema(name, BINDING["columns"]) for name in evidence_import.TOOLS}
    return evidence_import.TOOLS, schemas, reads


def _run(host, tools, steps, **extra):
    found, schemas, _reads = tools
    return investigate.investigate(host, prompt="原问与首轮材料", options=OPTIONS, tools=found, schemas=schemas,
                                   binding=BINDING, steps=steps, **extra)


def test_fixed_steps_run_each_named_tool_on_the_chosen_target_and_end_with_the_answer(tools):
    host = Host({"tool": "column_profile", "target": {"column": 5}},
                {"tool": "compare_columns", "target": {"column": 5, "other": 6}},
                {"answer": "C5"})
    done = _run(host, tools, fixed("column_profile", "compare_columns"))
    assert done.answer == "C5" and done.reason is None
    assert [step["reply"] for step in done.steps] == ["look", "look", "answer"]
    assert [step.get("tool") for step in done.steps] == ["column_profile", "compare_columns", None]
    assert tools[2] == [BINDING, BINDING]
    # The second step reads the first finding; the third reads both.
    profile = evidence_import.TOOLS["column_profile"].run(BINDING, {"column": 5}).text
    assert profile in host.asked[1][0] and profile in host.asked[2][0]
    # A fixed look offers its one tool only and cannot answer; the last step can only answer.
    first, last = host.asked[0][1], host.asked[2][1]
    assert first["properties"]["tool"]["enum"] == ["column_profile"] and "answer" not in first["properties"]
    assert first["properties"]["target"]["properties"]["column"]["enum"] == [2, 5, 6]
    assert last["properties"] == {"answer": {"type": "string", "enum": list(OPTIONS)}}
    assert done.cited and all(place[0] == "SYN/ledger.csv" for place in done.cited)


def test_limited_choice_may_answer_early_and_offers_every_tool_of_the_question(tools):
    host = Host({"tool": "declarations", "target": {}}, {"answer": "none"})
    done = _run(host, tools, limited(tuple(evidence_import.TOOLS), 3))
    assert done.answer == "none" and len(done.steps) == 2
    shapes = host.asked[0][1]["anyOf"]
    assert [shape["properties"].get("tool", {}).get("enum") for shape in shapes] == [
        [name] for name in evidence_import.TOOLS] + [None]
    assert shapes[-1]["required"] == ["answer"]


def test_the_receipt_chain_keeps_digests_counts_and_places_never_text(tools):
    host = Host({"tool": "column_profile", "target": {"column": 5}}, {"answer": "C5"})
    done = _run(host, tools, fixed("column_profile"))
    look = done.steps[0]
    assert set(look) == {"step", "offered", "may_answer", "prompt_sha256", "prompt_chars", "reply", "tool",
                         "target", "finding_sha256", "numbers", "cited", "truncated"}
    assert all(type(value) is int for value in look["numbers"].values())
    assert "6222020200112233445" not in repr(done.steps)


@pytest.mark.parametrize("reply", [
    {"answer": "C5"},                                  # a fixed look cannot answer
    {"tool": "compare_columns", "target": {"column": 5, "other": 6}},  # not this step's tool
    {"tool": "column_profile", "target": {"column": 3}},               # outside the question's columns
    {"tool": "column_profile", "target": {"column": True}},
    "C5",
])
def test_a_reply_outside_the_step_ends_the_investigation_without_running_a_tool(tools, reply):
    done = _run(Host(reply), tools, fixed("column_profile"))
    assert (done.answer, done.reason) == (None, "investigation_reply_invalid")
    assert tools[2] == [] and done.steps[0]["reply"] == "invalid"


def test_a_stale_original_and_a_failing_tool_end_with_their_codes(tools, monkeypatch):
    def gone(_binding):
        raise evidence.Unavailable("stale")
    monkeypatch.setattr(evidence_import, "_read", gone)
    done = _run(Host({"tool": "declarations", "target": {}}), tools, fixed("declarations"))
    assert done.reason == "stale" and done.steps[0]["tool_failure"] == "stale"

    def limited_out(_binding):
        raise evidence.Unavailable("outside_limits")
    monkeypatch.setattr(evidence_import, "_read", limited_out)
    done = _run(Host({"tool": "declarations", "target": {}}), tools, fixed("declarations"))
    assert done.reason == "investigation_tool_failed"


def test_an_unserved_host_ends_the_item_but_an_unavailable_runtime_is_raised(tools):
    assert _run(Host(ProviderError("host")), tools, fixed("declarations")).reason == "investigation_unserved"
    with pytest.raises(Unavailable):
        _run(Host(Unavailable("runtime_failed")), tools, fixed("declarations"))


def test_time_and_text_budgets_stop_before_asking(tools):
    host = Host()
    assert _run(host, tools, fixed("declarations"), deadline=0).reason == "investigation_timeout"
    done = _run(host, tools, fixed("declarations"), max_chars=10)
    assert done.reason == "input_over_budget" and done.steps[0]["reply"] == "not_asked" and host.asked == []


def test_a_tool_not_offered_for_the_question_leaves_the_step_to_answer(tools):
    found, schemas, _reads = tools
    host = Host({"answer": "C2"})
    done = investigate.investigate(host, prompt="原问", options=OPTIONS, tools=found,
                                   schemas={**schemas, "compare_columns": None}, binding=BINDING,
                                   steps=fixed("compare_columns"))
    assert done.answer == "C2" and host.asked[0][1]["required"] == ["answer"]
    assert done.steps[0] == {"step": 1, "offered": [], "reply": "skipped"}


def test_a_fixed_look_not_offered_is_passed_and_the_next_look_still_runs(tools):
    found, schemas, reads = tools
    host = Host({"tool": "declarations", "target": {}}, {"answer": "C2"})
    done = investigate.investigate(host, prompt="原问", options=OPTIONS, tools=found,
                                   schemas={**schemas, "compare_columns": None}, binding=BINDING,
                                   steps=fixed("compare_columns", "declarations"))
    assert [step["reply"] for step in done.steps] == ["skipped", "look", "answer"]
    assert done.answer == "C2" and len(reads) == 1


@pytest.mark.parametrize("reply", [{"answer": ["C5"]}, {"answer": 5}, {"answer": {"x": 1}}])
def test_an_answer_that_is_no_option_code_is_an_invalid_reply(tools, reply):
    done = _run(Host(reply), tools, (Step(()),))
    assert (done.answer, done.reason) == (None, "investigation_reply_invalid")


def test_a_target_the_domain_refuses_is_an_invalid_reply(tools):
    # The schema lets the same column twice through; the tool itself refuses it.
    done = _run(Host({"tool": "compare_columns", "target": {"column": 5, "other": 5}}), tools,
                fixed("compare_columns"))
    assert done.reason == "investigation_reply_invalid" and done.steps[0]["tool_failure"] == "target_invalid"


def test_an_over_budget_refusal_of_the_host_counts_as_over_budget(tools):
    class Over(Host):
        last_review_stage = "prompt_over_budget"
    assert _run(Over(ProviderError("over")), tools, fixed("declarations")).reason == "input_over_budget"


def test_same_pair_steps_take_record_numbers_and_cite_registered_records(monkeypatch):
    monkeypatch.setattr(evidence_pair, "_read", lambda binding: _GROUP)
    schemas = {name: evidence_pair.schema(name, len(_GROUP.records)) for name in evidence_pair.TOOLS}
    options = {"same": "同一笔", "two": "两笔", "pending": "待核"}
    host = Host({"tool": "group_list", "target": {}}, {"tool": "compare_numbers", "target": {"record": 1, "other": 2}},
                {"answer": "same"})
    done = investigate.investigate(host, prompt="原问", options=options, tools=evidence_pair.TOOLS, schemas=schemas,
                                   binding={"case_id": 1}, steps=fixed("group_list", "compare_numbers"))
    assert done.answer == "same" and ("S1", 1) in done.cited and all(len(place) == 2 for place in done.cited)
    for target in ({"record": 4}, {"record": 1.0}, {"record": "1"}):
        refused = investigate.investigate(Host({"tool": "same_time", "target": target}), prompt="原问",
                                          options=options, tools=evidence_pair.TOOLS, schemas=schemas,
                                          binding={"case_id": 1}, steps=fixed("same_time"))
        assert refused.reason == "investigation_reply_invalid"


def test_trace_steps_take_a_window_by_name(monkeypatch):
    monkeypatch.setattr(evidence_trace, "_read", lambda binding: _TRACE_LEDGER)
    schemas = {name: evidence_trace.schema(name) for name in evidence_trace.TOOLS}
    options = {"5": "第5条出账", "pending": "待核"}
    host = Host({"tool": "window_outflows", "target": {"window": "3days"}}, {"answer": "pending"})
    done = investigate.investigate(host, prompt="原问", options=options, tools=evidence_trace.TOOLS, schemas=schemas,
                                   binding={"case_id": 1}, steps=fixed("window_outflows"))
    assert done.answer == "pending" and done.steps[0]["target"] == {"window": "3days"}
    assert done.cited and all(place[0] == "S" for place in done.cited)
    refused = investigate.investigate(Host({"tool": "window_outflows", "target": {"window": "month"}}),
                                      prompt="原问", options=options, tools=evidence_trace.TOOLS, schemas=schemas,
                                      binding={"case_id": 1}, steps=fixed("window_outflows"))
    assert refused.reason == "investigation_reply_invalid"


def test_steps_must_end_with_an_answer_and_name_known_tools(tools):
    with pytest.raises(ValueError):
        _run(Host(), tools, (Step(("declarations",)),))
    with pytest.raises(ValueError):
        _run(Host(), tools, fixed("no_such_tool"))
    with pytest.raises(ValueError):
        limited(("declarations",), 0)


def test_the_reasons_are_registered():
    for code in investigate.REASONS:
        registry._check("import", "p", "0" * 64, "undecided", code, None, {}, None, None)


def test_host_tools_bind_the_question_and_refuse_targets_outside_it(tools):
    found, schemas, reads = tools
    offered = as_review_tools(found, {**schemas, "compare_columns": None}, BINDING)
    assert [tool.name for tool in offered] == ["column_profile", "declarations", "direction_balance", "value_places",
                                               "number_run"]
    profile = offered[0]
    assert profile.input_schema == schemas["column_profile"] and profile.description
    text, summary = profile.run({"column": 5})
    assert text == evidence_import.TOOLS["column_profile"].run(BINDING, {"column": 5}).text
    assert summary["tool"] == "column_profile" and summary["target"] == {"column": 5}
    assert "6222020200112233445" not in repr(summary)
    with pytest.raises(ReviewToolFailure) as refused:
        profile.run({"column": 3})
    assert refused.value.args == ("target_invalid",)
    with pytest.raises(ReviewToolFailure):
        profile.run({"column": 5, "case_id": 2})
    compare = as_review_tools(found, schemas, BINDING)[1]
    with pytest.raises(ReviewToolFailure) as refused:
        compare.run({"column": 5, "other": 5})
    assert refused.value.args[0] == "target_invalid" and "column" in refused.value.args[1]


def test_host_tools_report_a_stale_original_by_its_code(tools, monkeypatch):
    found, schemas, _reads = tools

    def gone(_binding):
        raise evidence.Unavailable("stale")
    monkeypatch.setattr(evidence_import, "_read", gone)
    with pytest.raises(ReviewToolFailure) as failed:
        as_review_tools(found, schemas, BINDING)[0].run({"column": 5})
    assert failed.value.args == ("stale",)


def test_the_program_may_end_the_looks_or_require_another(tools):
    calls = []

    def enough(name, target, finding):
        calls.append(name)
        return name == "compare_columns" or (False if name == "declarations" else None)

    host = Host({"tool": "declarations", "target": {}},
                {"tool": "compare_columns", "target": {"column": 5, "other": 6}},
                {"answer": "C5"})
    done = _run(host, tools, limited(tuple(evidence_import.TOOLS), 4), enough=enough)
    assert done.answer == "C5" and calls == ["declarations", "compare_columns"]
    # After declarations the next look could not answer; after compare_columns the answer came at once.
    assert "anyOf" in host.asked[1][1] and all("answer" not in shape["properties"] for shape in host.asked[1][1]["anyOf"])
    assert host.asked[2][1]["required"] == ["answer"] and len(done.steps) == 3
    assert [step.get("enough") for step in done.steps] == [False, True, None]


def test_a_host_summary_stays_within_its_size_and_counts_the_places_it_drops(monkeypatch):
    many = evidence.Finding("长清单", {"rows": 40}, tuple(("成员/很长的中文路径名称示例.xlsx", row, 3) for row in range(40)),
                            False)
    tool = evidence.Tool(1500, lambda binding, target: many, "清单", {"type": "object", "additionalProperties": False,
                                                                     "required": [], "properties": {}})
    [offered] = as_review_tools({"listing": tool}, {"listing": tool.target_schema}, {})
    _text, summary = offered.run({})
    assert len(json.dumps(summary, ensure_ascii=True).encode()) <= investigate.SUMMARY_BYTES
    assert summary["cited_total"] == 40 and 0 < len(summary["cited"]) < 40



def test_a_required_look_survives_a_passed_step_and_true_ends_fixed_looks(tools):
    found, schemas, _reads = tools
    plan = (Step(("declarations",), True), Step(("compare_columns",), True), Step(("declarations",), True), Step(()))
    host = Host({"tool": "declarations", "target": {}}, {"answer": "C5"})
    done = investigate.investigate(host, prompt="原问", options=OPTIONS, tools=found,
                                   schemas={**schemas, "compare_columns": None}, binding=BINDING, steps=plan,
                                   enough=lambda *_: False)
    # Step 2 is passed; step 3 still has to look, so an answer there is refused.
    assert [step["reply"] for step in done.steps] == ["look", "skipped", "invalid"]
    host = Host({"tool": "declarations", "target": {}}, {"answer": "C2"})
    done = _run(host, tools, fixed("declarations", "column_profile", "compare_columns"), enough=lambda *_: True)
    assert done.answer == "C2" and [step["reply"] for step in done.steps] == ["look", "answer"]


def test_looks_that_run_out_still_answer_and_a_short_summary_lists_every_place(tools):
    host = Host({"tool": "column_profile", "target": {"column": 5}}, {"answer": "C5"})
    done = _run(host, tools, limited(("column_profile",), 1), enough=lambda *_: False)
    assert done.answer == "C5" and done.steps[0]["enough"] is False
    found, schemas, _reads = tools
    _text, summary = as_review_tools(found, schemas, BINDING)[0].run({"column": 5})
    assert "cited_total" not in summary and summary["cited"]


def test_a_summary_too_large_without_places_counts_the_figures_it_drops():
    # It used to fail the tool, and with it the review (tests/test_review_failed_call.py has the import case).
    big = evidence.Finding("x", {f"n{i}": i for i in range(200)}, (), False)
    tool = evidence.Tool(300, lambda binding, target: big, "大", {"type": "object", "additionalProperties": False,
                                                                 "required": [], "properties": {}})
    [offered] = as_review_tools({"big": tool}, {"big": tool.target_schema}, {})
    text, summary = offered.run({})
    assert text == "x" and summary["numbers_total"] == 200 and 0 < len(summary["numbers"]) < 200
    assert len(json.dumps(summary, ensure_ascii=True).encode()) <= investigate.SUMMARY_BYTES


def test_without_the_programs_word_the_answer_stays_with_a_first_answer_or_abstains(tools):
    host = Host({"tool": "column_profile", "target": {"column": 5}}, {"answer": "C5"})
    done = _run(host, tools, limited(("column_profile",), 1), enough=lambda *_: None, narrow=("none", "C2"))
    assert (done.answer, done.reason) == (None, "investigation_reply_invalid")
    assert host.asked[0][1]["anyOf"][-1]["properties"]["answer"]["enum"] == ["C2", "none"]
    assert host.asked[1][1]["properties"]["answer"]["enum"] == ["C2", "none"]
    assert done.steps[-1]["narrowed"] == ["C2", "none"] and "C5" not in host.asked[1][0].split("作答")[-1]
    host = Host({"tool": "column_profile", "target": {"column": 5}}, {"answer": "C2"})
    assert _run(host, tools, limited(("column_profile",), 1), enough=lambda *_: None,
                narrow=("none", "C2")).answer == "C2"


def test_a_true_reading_frees_the_answer_and_narrowing_needs_the_reading(tools):
    host = Host({"tool": "column_profile", "target": {"column": 5}}, {"answer": "C5"})
    done = _run(host, tools, limited(("column_profile",), 2), enough=lambda *_: True, narrow=("none", "C2"))
    assert done.answer == "C5" and "narrowed" not in done.steps[-1]
    with pytest.raises(ValueError):
        _run(Host(), tools, fixed("declarations"), narrow=("none",))
    with pytest.raises(ValueError):
        _run(Host(), tools, fixed("declarations"), enough=lambda *_: None, narrow=("other",))


def test_an_early_answer_is_told_its_narrowed_codes_and_false_then_true_frees_it(tools):
    host = Host({"answer": "C5"})
    done = _run(host, tools, limited(("column_profile",), 2), enough=lambda *_: None, narrow=("none", "C2"))
    asked = host.asked[0][0].split("证据已足够时")[-1]
    assert "C2" in asked and "none" in asked and "C5" not in asked and "第5列" not in asked
    assert done.reason == "investigation_reply_invalid" and done.steps[0]["narrowed"] == ["C2", "none"]
    readings = iter([False, True])
    host = Host({"tool": "column_profile", "target": {"column": 5}},
                {"tool": "column_profile", "target": {"column": 6}}, {"answer": "C5"})
    done = _run(host, tools, limited(("column_profile",), 3), enough=lambda *_: next(readings),
                narrow=("none", "C2"))
    # The look after False cannot answer and is not marked narrowed; after True the answer is free.
    assert "narrowed" not in done.steps[1] and done.answer == "C5"


def test_false_to_the_last_look_and_a_passed_step_keep_the_answer_narrowed(tools):
    found, schemas, _reads = tools
    host = Host({"tool": "column_profile", "target": {"column": 5}}, {"answer": "C2"})
    done = _run(host, tools, limited(("column_profile",), 1), enough=lambda *_: False, narrow=("none", "C2"))
    assert done.answer == "C2" and done.steps[-1]["narrowed"] == ["C2", "none"]
    plan = (Step(("column_profile",), True), Step(("compare_columns",), True), Step(()))
    host = Host({"tool": "column_profile", "target": {"column": 5}}, {"answer": "none"})
    done = investigate.investigate(host, prompt="原问", options=OPTIONS, tools=found,
                                   schemas={**schemas, "compare_columns": None}, binding=BINDING, steps=plan,
                                   enough=lambda *_: None, narrow=("none", "C2"))
    assert [step["reply"] for step in done.steps] == ["look", "skipped", "answer"]
    assert done.steps[-1]["narrowed"] == ["C2", "none"]
    with pytest.raises(ValueError):
        _run(Host(), tools, fixed("declarations"), enough=lambda *_: None, narrow="none")


@pytest.mark.parametrize("error,reason", [(TimeoutError(), "investigation_timeout"),
                                          (InterruptedError(), "investigation_interrupted")])
def test_an_interrupted_evidence_tool_cannot_proceed_to_an_answer(tools, monkeypatch, error, reason):
    def interrupted(_binding):
        raise error
    monkeypatch.setattr(evidence_import, "_read", interrupted)
    host = Host({"tool": "declarations", "target": {}}, {"answer": "C5"})
    reply = _run(host, tools, fixed("declarations"))
    assert reply.answer is None and reply.reason == reason
    assert len(host.asked) == 1


def test_gateway_interruption_only_reports_timeout_when_the_deadline_has_expired(tools):
    host = Host(ProviderError("host"), ProviderError("host"))
    host.last_review_stage = "review_interrupted"
    assert _run(host, tools, fixed("declarations")).reason == "investigation_interrupted"
    host.deadline = 0
    assert _run(host, tools, fixed("declarations")).reason == "investigation_timeout"


@pytest.mark.parametrize("cells,whole", [(20, True), (60, False)])
def test_a_reading_of_many_cells_still_lists_every_one_where_they_fit(cells, whole):
    from app.services.decisions import evidence

    places = tuple(("S1", 1 + n % 2, n) for n in range(cells))
    tool = evidence.Tool(300, lambda _binding, _target: evidence.OriginalCells("合成原格", {"present_cells": cells}, places, False), "读原格",
                         {"type": "object", "additionalProperties": False, "required": [], "properties": {}})
    summary = as_review_tools({"compare_cells": tool}, {"compare_cells": tool.target_schema}, BINDING)[0].run({})[1]
    # The gate takes it for a reading of the original only then (`official_review_gateway._sent`).
    assert (summary["original_cells"] == len(summary["cited"]) and "cited_total" not in summary) == whole
    assert len(json.dumps(summary)) <= 1024
