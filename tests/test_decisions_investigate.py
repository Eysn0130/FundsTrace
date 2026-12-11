"""The review's stepwise investigation (G1') with a scripted review host and the import evidence tools."""
import pytest

from app.services.decisions import evidence, evidence_import, investigate, registry
from app.services.decisions.investigate import ReviewToolFailure, Step, as_review_tools, fixed, limited
from app.services.desktop_model_trial import ProviderError
from app.services.model_runtime import Unavailable
from test_decisions_evidence_import import _LEDGER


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
    monkeypatch.setattr(evidence_import, "_read", lambda binding: reads.append(dict(binding)) or _LEDGER)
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
    assert [tool.name for tool in offered] == ["column_profile", "declarations", "direction_balance"]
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
