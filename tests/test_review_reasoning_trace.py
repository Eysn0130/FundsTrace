"""Reasoning is never cut off unnoticed, and a tester can keep what a review asked and was told. Synthetic only.

Two faults this file grew from. The one reasoning test of the review model gave it 1,024 tokens and every answer
used them all: the model server ends the reasoning at the allowance and the model answers on what it had thought
so far, which looked like an answer reasoned to the end. And the one review that confirmed a wrong column inside
the Harness left digests and counts only: what it had asked and what it had been told could not be read again."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from app import db, paths
from app.services import desktop_model_trial as models, official_review_wire as wire
from app.services.decisions import evidence_import, import_queue, investigate, registry, review, review_trace
from app.services.official_review_gateway import OfficialReviewProvider
from test_automatic_table_import import preview
from test_decisions_review import runtime  # noqa: F401
from test_official_review_tools import GROUP, _tool, calls, gate, hands_in
from test_review_failed_call import STATEMENT, Split

PRIVATE = "SYN-private-reasoning-"
# The stand-in model server counts half a token a character: 60 characters are 30 tokens, 400 are 200.
SHORT = gate._stream(gate._chunk({"reasoning_content": PRIVATE + "short" + "x" * 33}))
LONG = gate._stream(gate._chunk({"reasoning_content": PRIVATE + "long" + "y" * 374}))
ALLOWANCE = 128


class Reasoned(Split):
    """`Split`, with the allowances and the tester's trace handed on to the real gate as the product hands them."""

    def review_counterparty(self, prompt, offers, read, fresh, binding, *, tool_budget=None, answer_schema=None,
                            tools=(), thinking=False, reasoning=None, trace=None):
        if not tools:
            return {"choice": "NONE"}
        fresh()
        host = gate.Host(lambda session: session.review(prompt=prompt), prompt=prompt, context_window=16384)
        with gate._model(self.replies) as (port, seen):
            inner = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host, wire.CHAT)
            try:
                return inner.review_counterparty(prompt, offers, read, fresh, binding, tools=tools,
                                                 answer_schema=answer_schema, thinking=thinking, reasoning=reasoning,
                                                 trace=trace)
            finally:
                self.official_review_receipt, self.turns = inner.official_review_receipt, seen
                for kept in ("last_review_stage", "last_tool_failure", "last_review_paths", "last_review_tool_progress"):
                    setattr(self, kept, getattr(inner, kept))


def _attempt(case):
    [row] = db.q_raw("select outcome, reason, counts_json from model_attempts where case_id=?", [case])
    return row["outcome"], row["reason"], json.loads(row["counts_json"])


def _settle(client, make_case, runtime, replies):  # noqa: F811
    provider = Reasoned(replies)
    runtime(provider)
    case = make_case()
    preview(client, case, STATEMENT)
    assert import_queue.settle(client.app, 30)
    return provider, _attempt(case)


def _investigation(reasoning, thoughts):
    """A review of two tool turns and a tool-free last turn at the gate itself; `thoughts` is each turn's reasoning."""
    tool, ran = _tool()
    replies = [thoughts[0] + calls(GROUP, "G1"), thoughts[1] + calls(GROUP, "G2", "call_2"),
               thoughts[2] + gate.says(gate.ANSWER)]
    with gate._model(replies) as (port, seen):
        provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                          gate.Host(gate.Session.review, context_window=16384), wire.CHAT)
        provider.begin_decision()
        answer = provider.review_counterparty(gate.PROMPT, {}, None, lambda: None, None, tools=(tool,),
                                              tool_budget=2, reasoning=reasoning)
    return answer, provider, seen


def test_the_gate_counts_each_turns_reasoning_on_the_model_server_and_marks_a_turn_that_used_it_all():
    answer, provider, seen = _investigation(wire.Reasoning(ALLOWANCE, ALLOWANCE), (SHORT, LONG, SHORT))
    assert answer == gate.ANSWER
    turns = provider.official_review_receipt["native_turns"]
    # One stream piece each: the number of pieces says nothing of how much was reasoned. The server's count does.
    assert [turn["reasoning_deltas"] for turn in turns] == [1, 1, 1]
    assert [turn["reasoning_tokens"] for turn in turns] == [30, 200, 30]
    assert [turn.get("reasoning_spent", False) for turn in turns] == [False, True, False]
    # The text was counted where it came from and went nowhere else: no later turn, no receipt.
    assert sum(PRIVATE in text for text in seen.tokenized) == 3
    assert all(PRIVATE.encode() not in raw for raw in seen.raw) and PRIVATE not in repr(provider.official_review_receipt)
    assert investigate._paths(provider.official_review_receipt)["review_reasoning_turns"] == 3
    assert investigate._paths(provider.official_review_receipt)["review_reasoning_spent"] == 1


def test_reasoning_just_short_of_its_allowance_counts_as_used_up():
    # The server's count of the text can fall a few tokens short of the allowance it cut at.
    near = gate._stream(gate._chunk({"reasoning_content": "z" * 2 * (ALLOWANCE - wire.REASONING_MARGIN)}))
    under = gate._stream(gate._chunk({"reasoning_content": "z" * 2 * (ALLOWANCE - wire.REASONING_MARGIN - 1)}))
    _, provider, _ = _investigation(wire.Reasoning(ALLOWANCE, ALLOWANCE), (near, under, under))
    assert [turn.get("reasoning_spent", False) for turn in provider.official_review_receipt["native_turns"]] == [
        True, False, False]


def test_a_turn_without_an_allowance_is_never_marked_and_a_review_without_reasoning_has_the_counts_it_had():
    _, provider, seen = _investigation(wire.Reasoning(0, ALLOWANCE), (b"", b"", SHORT))
    turns = provider.official_review_receipt["native_turns"]
    assert ["reasoning_tokens" in turn for turn in turns] == [False, False, True]
    assert not any(turn.get("reasoning_spent") for turn in turns)
    _, plain, _ = _investigation(None, (b"", b"", b""))
    counts = investigate._paths(plain.official_review_receipt)
    assert "review_reasoning_turns" not in counts and "review_reasoning_spent" not in counts
    assert not any("reasoning_tokens" in turn for turn in plain.official_review_receipt["native_turns"])


def test_a_count_that_cannot_be_had_marks_the_turn(monkeypatch):
    request = OfficialReviewProvider._request

    def uncounted(self, tag, route, payload, **options):
        if route == "/tokenize" and PRIVATE in payload["content"]:
            return {"tokens": "not a list"}
        return request(self, tag, route, payload, **options)

    monkeypatch.setattr(OfficialReviewProvider, "_request", uncounted)
    _, provider, _ = _investigation(wire.Reasoning(0, ALLOWANCE), (b"", b"", SHORT))
    last = provider.official_review_receipt["native_turns"][-1]
    assert last["reasoning_spent"] is True and "reasoning_tokens" not in last


@pytest.mark.parametrize("thought,reason", [(LONG, investigate.REASONING_SPENT), (SHORT, "review_abstained")])
def test_an_import_answer_given_after_its_reasoning_was_cut_off_is_not_adopted(
        client, make_case, runtime, monkeypatch, thought, reason):  # noqa: F811
    # An import review answers on a turn that still offers its tools: that turn's allowance is the tool turns'.
    monkeypatch.setattr(review, "TOOL_TURN_REASONING", ALLOWANCE)
    provider, (outcome, recorded, counts) = _settle(client, make_case, runtime, [
        SHORT + calls("column_profile", {"column": 5}), thought + hands_in("NONE")])
    assert (outcome, recorded) == ("undecided", reason)
    assert counts["review_reasoning_turns"] == 2 and counts["review_reasoning_spent"] == int(thought is LONG)
    assert counts["review_terminal_matched"] == 1 and counts["review_tools_executed"] == 1
    assert PRIVATE not in json.dumps(counts) + repr(provider.official_review_receipt)
    assert all(PRIVATE not in json.dumps(turn, ensure_ascii=False) for turn in provider.turns)


def test_reasoning_cut_off_on_an_earlier_turn_is_counted_and_does_not_void_a_later_answer(
        client, make_case, runtime, monkeypatch):  # noqa: F811
    monkeypatch.setattr(review, "TOOL_TURN_REASONING", ALLOWANCE)
    _, (outcome, recorded, counts) = _settle(client, make_case, runtime, [
        LONG + calls("column_profile", {"column": 5}), SHORT + hands_in("NONE")])
    assert (outcome, recorded) == ("undecided", "review_abstained") and counts["review_reasoning_spent"] == 1


@pytest.mark.parametrize("answer", ["NONE", "amount"])
def test_a_read_that_did_not_come_outweighs_reasoning_that_was_cut_off(client, make_case, runtime, monkeypatch, answer):  # noqa: F811
    # An answer given while a call could not be answered is unfinished and asked again, whether it says "cannot
    # tell" or names a use the program then does not adopt. That its reasoning was cut off as well changes nothing
    # of it: the question must not be filed as settled.
    def fail(*args, **kwargs):
        raise RuntimeError("合成")

    monkeypatch.setattr(evidence_import, "direction_balance", fail)
    monkeypatch.setattr(review, "TOOL_TURN_REASONING", ALLOWANCE)
    _, (outcome, recorded, counts) = _settle(client, make_case, runtime, [
        SHORT + calls("direction_balance", {"column": 5}), LONG + hands_in(answer)])
    assert (outcome, recorded) == ("failed", "investigation_tool_failed")
    assert counts["review_stage_locating_tool_unread"] == 1 and counts["review_reasoning_spent"] == 1


@pytest.mark.parametrize("thought", [LONG, SHORT])
def test_an_answer_that_names_a_use_is_withheld_only_when_its_reasoning_was_cut_off(
        client, make_case, runtime, monkeypatch, thought):  # noqa: F811
    # Every read came. With whole reasoning the named use goes on to the domain, which settles it by its own
    # rules; with cut-off reasoning the investigation hands no answer on at all.
    monkeypatch.setattr(review, "TOOL_TURN_REASONING", ALLOWANCE)
    handed = []
    agent = investigate.agent

    def seen(*args, **kwargs):
        handed.append(agent(*args, **kwargs))
        return handed[-1]

    monkeypatch.setattr(import_queue.investigate, "agent", seen)
    _, (outcome, recorded, counts) = _settle(client, make_case, runtime, [
        SHORT + calls("direction_balance", {"column": 5}), thought + hands_in("amount")])
    [result] = handed
    if thought is LONG:
        assert (result.answer, result.reason) == (None, investigate.REASONING_SPENT)
        assert (outcome, recorded) == ("undecided", investigate.REASONING_SPENT)
    else:
        assert (result.answer, result.reason) == ("amount", None)
        assert (outcome, recorded) == ("undecided", "review_vote_unmeasured")
    assert counts["review_reasoning_spent"] == int(thought is LONG) and "review_stage_locating_tool_unread" not in counts


def test_a_review_withdrawn_while_its_reasoning_is_counted_ends_as_withdrawn_not_as_cut_off():
    # The count is one more request to the model server. A review that was withdrawn meanwhile must end as such.
    active = True
    request = OfficialReviewProvider._request

    def fresh():
        if not active:
            raise models.ProviderError("review source revoked")

    def counted(self, tag, route, payload, **options):
        nonlocal active
        if route == "/tokenize" and PRIVATE in payload["content"]:
            active = False
        return request(self, tag, route, payload, **options)

    tool, ran = _tool()
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(OfficialReviewProvider, "_request", counted)
        with gate._model([SHORT + calls(GROUP, "G1"), gate.says(gate.ANSWER)]) as (port, seen):
            provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)},
                                              gate.Host(gate.Session.review, context_window=16384), wire.CHAT)
            provider.begin_decision()
            with pytest.raises(models.ProviderError):
                provider.review_counterparty(gate.PROMPT, {}, None, fresh, None, tools=(tool,), tool_budget=2,
                                             reasoning=wire.Reasoning(ALLOWANCE, ALLOWANCE))
    # The tool was never run for a withdrawn review, and no turn is marked as cut off.
    assert ran == [] and len(seen) == 1
    assert not any(turn.get("reasoning_spent") for turn in (provider.last_review_paths or {}).get("native_turns", ()))


def test_a_blind_answer_given_after_its_reasoning_was_cut_off_names_no_option(monkeypatch):
    monkeypatch.setattr(review, "BLIND_REASONING", ALLOWANCE)

    prompt = "合成材料\n\n选哪一项？\n选项：\nA：甲\nB：乙\n只回答一个 JSON 对象，choice 的值为选项代号。"

    def blind(thought):
        host = gate.Host(lambda session: session.review(prompt=prompt), prompt=prompt, context_window=16384)
        with gate._model([thought + gate.says({"choice": "A"})]) as (port, _):
            provider = OfficialReviewProvider({gate.MODEL: ("127.0.0.1", port)}, host, wire.CHAT)
            provider.begin_decision()
            return review.choice(provider, "合成材料", "选哪一项？", {"A": "甲", "B": "乙"})

    assert blind(SHORT) == "A" and blind(LONG) is None
    # Without an allowance the blind answer does not look at a receipt at all.
    monkeypatch.setattr(review, "BLIND_REASONING", 0)

    class Stale:
        official_review_receipt = {"native_turns": [{"reasoning_spent": True}]}

        def review_counterparty(self, *args, **kwargs):
            return {"choice": "B"}

    assert review.choice(Stale(), "合成材料", "选哪一项？", {"A": "甲", "B": "乙"}) == "B"


def test_the_reason_is_registered_as_unfinished():
    assert investigate.REASONING_SPENT in investigate.REASONS
    assert registry.reason_class(investigate.REASONING_SPENT) == "unfinished"
    registry._check("import", "p", "0" * 64, "undecided", investigate.REASONING_SPENT, None, {}, None, None)


# --- the development allowance ------------------------------------------------------------------------------

def test_the_shipped_reviewer_reasons_on_no_turn():
    assert (review.BLIND_REASONING, review.TOOL_TURN_REASONING, review.FINAL_REASONING) == (0, 0, 0)
    assert "-reasoning-0-0-0-" in review.REVIEW_VERSION


@pytest.mark.parametrize("value,found", [(None, (0, 0, 0)), ("", (0, 0, 0)), ("0,512,2048", (0, 512, 2048)),
                                         ("0,0,16384", (0, 0, 16384)), ("17,0,0", (17, 0, 0))])
def test_a_development_run_names_three_allowances(value, found):
    environ = {} if value is None else {review.DEVELOPMENT_REASONING: value}
    assert review._allowances((0, 0, 0), environ, False) == found


@pytest.mark.parametrize("value", ["512", "0,512", "0,512,2048,1", "0,-1,2", "a,b,c", "0, 512,2048", "0,512,16385",
                                   "0,512,999999", "0,1,2048", "0,512,16", "16,0,0"])
def test_a_malformed_development_allowance_stops_the_program_and_is_never_guessed(value):
    with pytest.raises(ValueError):
        review._allowances((0, 0, 0), {review.DEVELOPMENT_REASONING: value}, False)


def test_a_distributed_build_ignores_the_development_allowance():
    assert review._allowances((0, 0, 0), {review.DEVELOPMENT_REASONING: "0,512,2048"}, True) == (0, 0, 0)


def test_the_reviewers_name_carries_the_development_allowances():
    # Read once at start: the name, and so every binding and model revision made from it, is another reviewer's.
    code = ("import app; from app.services.decisions import review; "
            "print(review.REVIEW_VERSION, review.TOOL_TURN_REASONING, review.FINAL_REASONING)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         cwd=Path(__file__).resolve().parent.parent,
                         env={**os.environ, review.DEVELOPMENT_REASONING: "0,512,2048"}).stdout.split()
    assert "-reasoning-0-512-2048-" in out[0] and out[1:] == ["512", "2048"] and out[0] != review.REVIEW_VERSION


# --- the tester's trace -------------------------------------------------------------------------------------

@pytest.fixture
def traced(tmp_path_factory, monkeypatch):
    folder = tmp_path_factory.mktemp("review-trace")
    monkeypatch.setenv(review_trace.ENV, str(folder))
    return folder


def _lines(folder):
    files = sorted(folder.iterdir())
    return [[json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()] for file in files]


def test_a_traced_review_keeps_its_queries_their_results_the_reasoning_and_how_it_ended(
        client, make_case, runtime, monkeypatch, traced):  # noqa: F811
    monkeypatch.setattr(review, "TOOL_TURN_REASONING", ALLOWANCE)
    sql = "select count(*) as n from import_rows where c5 is not null"
    provider, (outcome, recorded, counts) = _settle(client, make_case, runtime, [
        SHORT + calls("column_profile", {"column": 5}), calls("case_db_query", {"sql": sql}, "call_2"),
        LONG + hands_in("NONE")])
    assert (outcome, recorded) == ("undecided", investigate.REASONING_SPENT)
    [events] = _lines(traced)
    assert [event["step"] for event in events] == list(range(1, len(events) + 1))
    kinds = [event["event"] for event in events]
    assert kinds == ["turn", "tool", "turn", "tool", "turn", "tool", "end"]
    first, profile, _, query, last, handed, end = events
    assert first["reasoning"].startswith(PRIVATE) and first["reasoning_allowance"] == ALLOWANCE
    assert (first["reasoning_tokens"], first["reasoning_spent"]) == (30, False)
    assert profile["tool"] == "column_profile" and profile["arguments"] == {"column": 5}
    # The result is the text the model was sent, whole.
    assert profile["result"] == provider.turns[1]["messages"][-1]["content"] and "动账数目" in profile["result"]
    assert query["tool"] == "case_db_query" and query["arguments"] == {"sql": sql} and "12" in query["result"]
    assert last["reasoning_spent"] is True and last["reasoning"].startswith(PRIVATE + "long")
    assert handed["tool"] == "submit_verdict"
    assert (end["answer"], end["reason"], end["terminal_matched"]) == (None, investigate.REASONING_SPENT, True)
    assert end["counts"]["review_tools_executed"] == 2
    # One file, named by a random id: nothing of the case in its name, and nothing of the trace anywhere else.
    [file] = traced.iterdir()
    assert file.name.startswith("review-") and file.name.endswith(".jsonl") and "-import-" in file.name
    assert PRIVATE not in json.dumps(counts) + repr(provider.official_review_receipt)


def test_a_failed_call_is_traced_with_its_one_line(client, make_case, runtime, monkeypatch, traced):  # noqa: F811
    def fail(*args, **kwargs):
        raise RuntimeError("合成原格内容 SYN-CELL-77")

    monkeypatch.setattr(evidence_import, "direction_balance", fail)
    _settle(client, make_case, runtime, [calls("direction_balance", {"column": 5}), hands_in("NONE")])
    [events] = _lines(traced)
    told, handed = [event for event in events if event["event"] == "tool"]
    assert handed["tool"] == "submit_verdict"
    assert told["result"].startswith("direction_balance 这一次没有查成") and told["summary"]["failed"] is True
    assert events[-1]["event"] == "end" and events[-1]["reason"] == "investigation_tool_failed"


def test_without_the_setting_nothing_is_traced_and_no_folder_is_made(client, make_case, runtime, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.delenv(review_trace.ENV, raising=False)
    written = []
    monkeypatch.setattr(review_trace, "open", lambda *args, **kwargs: written.append(args) or open(*args, **kwargs),
                        raising=False)
    _, (outcome, recorded, _) = _settle(client, make_case, runtime, [
        calls("column_profile", {"column": 5}), hands_in("NONE")])
    assert (outcome, recorded) == ("undecided", "review_abstained")
    assert review_trace.sink("import", lambda: True) is None and not written
    assert not any("review-trace" in path.name for path in db.DATA_DIR.rglob("*"))


def test_only_a_folder_outside_the_case_data_and_the_program_is_taken(tmp_path, monkeypatch):
    def named(value, **options):
        return review_trace.folder({review_trace.ENV: value} if value is not None else {}, **options)

    outside = tmp_path / "trace"
    outside.mkdir()
    assert named(str(outside)) == outside.resolve()
    assert named(None) is None and named("") is None
    assert named("relative/folder") is None and named(str(tmp_path / "missing")) is None
    # Inside the case data, inside the program's own folder, or holding either of them.
    data = tmp_path / "data"
    (data / "review-traces").mkdir(parents=True)
    monkeypatch.setattr(paths, "DATA_DIR", data)
    assert named(str(data)) is None and named(str(data / "review-traces")) is None
    # The folder the database really uses counts as well, where a test or a setting moved it.
    other = tmp_path / "other-data"
    other.mkdir()
    monkeypatch.setattr(db, "DATA_DIR", other)
    assert named(str(other)) is None
    assert named(str(tmp_path)) is None  # holds the data folder
    inside = paths.ROOT / "tests"
    assert named(str(inside)) is None and named(str(paths.ROOT)) is None and named(str(paths.ROOT.parent)) is None
    # A link into the case data is the case data.
    link = tmp_path / "link"
    link.symlink_to(data / "review-traces", target_is_directory=True)
    assert named(str(link)) is None
    assert named(str(outside)) == outside.resolve()


def test_a_distributed_build_never_traces(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert review_trace.folder({review_trace.ENV: str(tmp_path)}) is None
    assert review_trace.sink("import", lambda: True, environ={review_trace.ENV: str(tmp_path)}) is None


def test_nothing_is_written_once_the_review_is_no_longer_current(tmp_path):
    current = True
    trace = review_trace.sink("pair", lambda: current, environ={review_trace.ENV: str(tmp_path)})
    trace("tool", tool="t", result="合成一")
    current = False
    trace("end", reason="stale")
    [events] = _lines(tmp_path)
    assert [event["event"] for event in events] == ["tool"]


def test_a_trace_stops_at_its_limit_and_one_that_cannot_be_written_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(review_trace, "REVIEW_BYTES", 400)
    trace = review_trace.sink("trace", lambda: True, environ={review_trace.ENV: str(tmp_path)})
    for step in range(20):
        trace("tool", result="合成" * 20, n=step)
    [events] = _lines(tmp_path)
    assert events[-1]["event"] == "trace_full" and len(events) < 20
    assert sum(file.stat().st_size for file in tmp_path.iterdir()) <= 400 + 64
    # A folder that is full takes no further review; a folder that has gone takes nothing and raises nothing.
    monkeypatch.setattr(review_trace, "FOLDER_BYTES", 10)
    assert review_trace.sink("trace", lambda: True, environ={review_trace.ENV: str(tmp_path)}) is None
    monkeypatch.setattr(review_trace, "FOLDER_BYTES", 10 ** 9)
    gone = tmp_path / "gone"
    gone.mkdir()
    lost = review_trace.sink("trace", lambda: True, environ={review_trace.ENV: str(gone)})
    gone.rmdir()
    lost("tool", result="合成")

    def broken():
        raise RuntimeError("合成")

    review_trace.sink("trace", broken, environ={review_trace.ENV: str(tmp_path)})("tool", result="合成")


def test_a_full_trace_still_says_how_the_review_ended(tmp_path, monkeypatch):
    monkeypatch.setattr(review_trace, "REVIEW_BYTES", 6000)
    trace = review_trace.sink("import", lambda: True, environ={review_trace.ENV: str(tmp_path)})
    for step in range(40):
        trace("tool", result="合成" * 60, n=step)
    trace("tool", result="合成")  # After it is full nothing more of the review is kept.
    trace("end", answer=None, reason="review_abstained", counts={"k": "合成" * 4000})
    [events] = _lines(tmp_path)
    assert [event["event"] for event in events[-2:]] == ["trace_full", "end"]
    assert events[-1]["reason"] == "review_abstained" and events[-1]["shortened"] is True and "counts" not in events[-1]
    assert sum(file.stat().st_size for file in tmp_path.iterdir()) <= 6000


@pytest.mark.skipif(os.name == "nt", reason="file modes and links of this kind are POSIX")
def test_a_trace_file_is_the_testers_alone_and_is_not_written_through_a_link(tmp_path):
    trace = review_trace.sink("import", lambda: True, environ={review_trace.ENV: str(tmp_path)})
    trace("tool", result="合成")
    [file] = tmp_path.iterdir()
    assert file.stat().st_mode & 0o777 == 0o600
    # A link planted under the file's name is not followed: nothing reaches its target.
    elsewhere = tmp_path.parent / "elsewhere.txt"
    elsewhere.write_text("")
    file.unlink()
    file.symlink_to(elsewhere)
    trace("tool", result="合成二")
    assert elsewhere.read_text() == ""


def test_an_investigation_that_raises_is_traced_by_the_kind_of_its_error(tmp_path):
    seen = []

    class Broken:
        first_transport = {}

    def boom(*args, **kwargs):
        raise models.ProviderError("合成原格内容 SYN-CELL-88")

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(investigate, "_agent", boom)
        with pytest.raises(models.ProviderError):
            investigate.agent(Broken(), None, "t", "q", {}, {}, {}, {}, lambda: True,
                              trace=lambda event, **fields: seen.append((event, fields)))
    assert seen == [("end", {"raised": "ProviderError"})]


def test_nothing_is_traced_once_the_exchange_is_closed():
    from app.services import official_review_gateway as gateway

    seen = []
    exchange = gateway._ReviewExchange.__new__(gateway._ReviewExchange)
    exchange.trace, exchange.closed = (lambda event, **fields: seen.append(event)), False
    exchange._trace("turn")
    exchange.closed = True
    exchange._trace("turn")
    assert seen == ["turn"]


def test_a_trace_names_its_domain():
    with pytest.raises(ValueError):
        review_trace.sink("Import Review", lambda: True, environ={})
