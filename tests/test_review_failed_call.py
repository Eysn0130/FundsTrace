"""A call of a review tool that cannot be answered does not end the review, and the size of a call's receipt never
fails a read. Synthetic only.

The fault this file grew from: `direction_balance` on a column with a different value in every row (an amount or a
time under a heading nobody knows) kept more counts than a receipt may hold, the wrapper turned the successful read
into a failed tool, and every such import review ended with `investigation_tool_failed`."""
import json

import pytest

from app import db
from app.services import official_review_wire as wire
from app.services.decisions import evidence, evidence_import, import_queue, investigate
from app.services.decisions.investigate import as_review_tools
from app.services.desktop_model_trial import Choice
from app.services.official_review_gateway import OfficialReviewProvider
from test_automatic_table_import import preview
from test_decisions_review import Provider, runtime  # noqa: F401
from test_official_review_tools import calls, gate

# Twelve rows, the amount under a heading no rule knows, every amount different.
STATEMENT = ("交易时间,本方账号,本方户名,收付标志,动账数目,账户余额,对方账号,对方户名,摘要\n" + "".join(
    f"2026-07-{day:02d} 10:{day:02d}:11,6200000000000741,合成丙,{'收' if day % 2 else '付'},{1000 + 137 * day}.00,"
    f"{balance}.00,62000000000008{day:02d},合成对方{day},货款\n"
    for day, balance in zip(range(1, 13), (
        51137, 49863, 51274, 49726, 51411, 49589, 51548, 49452, 51685, 49315, 51822, 49178)))).encode("utf-8-sig")
_NO_TARGET = {"type": "object", "additionalProperties": False, "required": [], "properties": {}}


class Split(Provider):
    """The two first answers part on the open column, so that it is reviewed; the review plays `replies`."""

    def __init__(self, replies):
        super().__init__({}, {"choice": "NONE"})
        self.replies = replies

    def single_choice(self, tag, material, question, options):
        named = [key for key in options if key not in ("NEW", "NONE")]
        return Choice(named[0], .98) if tag == "d1-2b" else Choice("NEW", .94)

    def review_counterparty(self, prompt, offers, read, fresh, binding, *, tool_budget=None, answer_schema=None,
                            tools=(), thinking=False, reasoning=None):
        if not tools:
            return {"choice": "NONE"}
        # Through the real loopback gate, as `agent_review` plays it, and with what the gate's provider keeps of an
        # exchange (its stage, its paths, the failed tool), which an unfinished review is recorded from.
        fresh()
        host = gate.Host(lambda session: session.review(prompt=prompt), prompt=prompt, context_window=16384)
        with gate._model(self.replies) as (port, seen):
            inner = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host, wire.CHAT)
            try:
                return inner.review_counterparty(prompt, offers, read, fresh, binding, tools=tools,
                                                 answer_schema=answer_schema, thinking=thinking)
            finally:
                self.official_review_receipt, self.turns = inner.official_review_receipt, seen
                for kept in ("last_review_stage", "last_tool_failure", "last_review_paths", "last_review_tool_progress"):
                    setattr(self, kept, getattr(inner, kept))


def _attempt(case):
    [row] = db.q_raw("select outcome, reason, counts_json from model_attempts where case_id=?", [case])
    return row["outcome"], row["reason"], json.loads(row["counts_json"])


def test_the_balance_tool_answers_on_a_column_with_a_different_value_in_every_row(client, make_case, runtime):
    provider = Split([calls("column_profile", {"column": 5}), calls("direction_balance", {"column": 5}, "call_2"),
                      gate.says({"answer": "NONE"})])
    runtime(provider)
    case = make_case()
    preview(client, case, STATEMENT)
    assert import_queue.settle(client.app, 30)
    outcome, reason, counts = _attempt(case)
    # The review read both and ended with its own answer: nothing failed, nothing was left unread.
    assert (outcome, reason) == ("undecided", "review_abstained")
    assert (counts["review_tools_executed"], counts["review_tools_forwarded"]) == (2, 2)
    assert not any(key.startswith(("review_stage_", "review_failed_tool_", "review_tool_failure_")) for key in counts)
    balance = provider.official_review_receipt["tool_calls"][1]
    # Every value's counts were in the text the model read; the receipt keeps as many as fit and says how many there were.
    assert balance["tool"] == "direction_balance" and balance["summary"]["numbers_total"] > len(balance["summary"]["numbers"])
    assert balance["summary"]["numbers"]["rows"] == 12
    assert len(json.dumps(balance["summary"], ensure_ascii=True).encode()) <= investigate.SUMMARY_BYTES


def test_a_receipt_drops_figures_that_do_not_fit_and_never_fails_the_read():
    # More figures than a receipt holds, the mark that nothing was read last: it is kept, the others in order.
    big = evidence.Finding("合成结果", {**{f"n{i}": i for i in range(200)}, "refused": 1}, (), False)
    tool = evidence.Tool(300, lambda binding, target: big, "大", _NO_TARGET)
    [offered] = as_review_tools({"big": tool}, {"big": tool.target_schema}, {})
    text, summary = offered.run({})
    assert text == "合成结果" and summary["numbers_total"] == 201
    kept = list(summary["numbers"])
    assert kept[0] == "refused" and kept[1:] == [f"n{i}" for i in range(len(kept) - 1)] and 10 < len(kept) < 201
    assert len(json.dumps(summary, ensure_ascii=True).encode()) <= investigate.SUMMARY_BYTES
    # One more figure would not have fitted.
    more = {**summary, "numbers": {**summary["numbers"], f"n{len(kept) - 1}": len(kept) - 1}}
    assert len(json.dumps(more, ensure_ascii=True).encode()) > investigate.SUMMARY_BYTES


def test_a_receipt_that_fits_is_left_as_it_is():
    small = evidence.Finding("合成结果", {"rows": 3, "proven": 2}, (("成员.csv", 2, 5),), False)
    tool = evidence.Tool(300, lambda binding, target: small, "小", _NO_TARGET)
    [offered] = as_review_tools({"small": tool}, {"small": tool.target_schema}, {})
    _text, summary = offered.run({})
    assert summary["numbers"] == {"rows": 3, "proven": 2} and "numbers_total" not in summary and "cited_total" not in summary


@pytest.mark.parametrize("error,code", [(RuntimeError("合成原格内容 SYN-CELL-77"), "unclassified"),
                                        (evidence.Unavailable("outside_limits"), "outside_limits")])
def test_a_failed_call_of_an_evidence_tool_is_told_in_one_line_and_counted_by_name_and_code(
        client, make_case, runtime, monkeypatch, error, code):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(evidence_import, "direction_balance", fail)
    provider = Split([calls("direction_balance", {"column": 5}), calls("column_profile", {"column": 5}, "call_2"),
                      gate.says({"answer": "NONE"})])
    runtime(provider)
    case = make_case()
    preview(client, case, STATEMENT)
    assert import_queue.settle(client.app, 30)
    outcome, reason, counts = _attempt(case)
    # The other tool was still read. "Cannot tell" after a read that did not come is unfinished, not an answer.
    assert (outcome, reason) == ("failed", "investigation_tool_failed")
    assert counts["review_stage_locating_tool_unread"] == 1 and counts["review_tools_executed"] == 1
    assert counts["review_tool_unavailable"] == 1
    assert counts["review_failed_tool_direction_balance"] == 1 and counts[f"review_tool_failure_{code}"] == 1
    told = provider.turns[1]["messages"][-1]["content"]
    assert told == ("direction_balance 这一次没有查成，是工具自身的原因，不等于没有查到。不要用同样的参数再查；"
                    "可换参数、改用其他工具，或按已取得的证据作答。")
    # Neither the line, nor any turn, nor the attempt's record holds the error's words.
    assert "SYN-CELL-77" not in json.dumps(provider.turns, ensure_ascii=False) + json.dumps(counts)


@pytest.mark.parametrize("fails", [True, False])
def test_an_answer_that_is_not_adopted_after_a_failed_read_is_unfinished_not_settled(
        client, make_case, runtime, monkeypatch, fails):
    def fail(*args, **kwargs):
        raise RuntimeError("合成")

    if fails:
        monkeypatch.setattr(evidence_import, "direction_balance", fail)
    # The model names the field all the same. Nothing lets the program adopt it.
    provider = Split([calls("direction_balance", {"column": 5}), gate.says({"answer": "amount"})])
    runtime(provider)
    case = make_case()
    preview(client, case, STATEMENT)
    assert import_queue.settle(client.app, 30)
    outcome, reason, counts = _attempt(case)
    if fails:
        # A read that did not come: the question is asked again, within the registry's limit.
        assert (outcome, reason, counts["review_stage_locating_tool_unread"]) == ("failed", "investigation_tool_failed", 1)
        assert counts["review_failed_tool_direction_balance"] == counts["review_tool_failure_unclassified"] == 1
    else:
        # Every read came: the same answer is a settled "not adopted", as before.
        assert (outcome, reason) == ("undecided", "review_vote_unmeasured")
        assert "review_stage_locating_tool_unread" not in counts


def test_a_review_ended_by_too_many_failed_calls_is_unfinished_and_counted_towards_the_limit(
        client, make_case, runtime, monkeypatch):
    ran = []

    def fail(*args, **kwargs):
        ran.append(1)
        raise RuntimeError("合成")

    monkeypatch.setattr(evidence_import, "direction_balance", fail)
    same = [calls("direction_balance", {"column": 5}, f"call_{number}") for number in range(1, 5)]
    provider = Split([*same, gate.says({"answer": "NONE"})])
    runtime(provider)
    case = make_case()
    preview(client, case, STATEMENT)
    assert import_queue.settle(client.app, 30)
    outcome, reason, counts = _attempt(case)
    # Run once, told three times, ended by the fourth line; the model never got to its answer.
    assert len(ran) == 1 and len(provider.turns) == wire.UNAVAILABLE_ANSWERS + 1
    assert (outcome, reason) == ("failed", "investigation_tool_failed")
    assert counts["review_stage_locating_tool_unread"] == 1 and "review_stage_tool_failed" not in counts
    assert counts["review_tool_unavailable"] == wire.UNAVAILABLE_ANSWERS + 1
    # Asked again only so often: this count is what the registry's limit goes by.
    assert counts["review_locating_unread_asked"] == 1


def test_failed_tools_are_counted_by_name_and_code_only():
    counts = investigate._paths({"tool_failures": [
        ["direction_balance", "summary_too_large"], ["direction_balance", "unclassified"], ["case_db_query", "busy"],
        ["Bad Name", "busy"], ["tool", "含内容"], ["tool"], "tool", ["x" * 46, "y" * 50]]})
    failed = {key: value for key, value in counts.items() if key.startswith(("review_failed_tool_", "review_tool_failure_"))}
    # A name too long for a count is counted as "other", never cut into what could be another's name.
    assert failed == {"review_failed_tool_direction_balance": 2, "review_tool_failure_summary_too_large": 1,
                      "review_tool_failure_unclassified": 1, "review_failed_tool_case_db_query": 1,
                      "review_tool_failure_busy": 1, "review_failed_tool_other": 1, "review_tool_failure_other": 1}
    assert all(len(key) <= 64 for key in failed)
    assert not any(key.startswith(("review_failed_tool_", "review_tool_failure_")) for key in investigate._paths({}))
