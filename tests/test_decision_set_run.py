"""The set runner's files: what counts as answered, and the seal. Synthetic only. The run itself needs the
real models and is rehearsed on development cases."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/decision_set_run.py"


@pytest.fixture(scope="module")
def runner():
    spec = importlib.util.spec_from_file_location("decision_set_run", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_an_answer_is_a_whole_line_and_a_line_cut_by_a_stop_is_none(runner, tmp_path):
    answers = tmp_path / "answers.jsonl"
    assert runner._lines(answers) == []
    runner._write(answers, {"id": "a", "asked": True, "column": 4})
    runner._write(answers, {"id": "b", "asked": False, "column": None})
    with open(answers, "a", encoding="utf-8") as out:
        out.write('{"id": "c", "asked": tr')  # the computer stopped here
    assert [entry["id"] for entry in runner._lines(answers)] == ["a", "b"]
    # Each line is the contract's own: nothing is added to an answer.
    assert json.loads(answers.read_text("utf-8").splitlines()[0]) == {"id": "a", "asked": True, "column": 4}


@pytest.mark.parametrize("shape", ["mapping", "files", "list"])
def test_the_seal_is_checked_before_any_case_and_a_file_that_differs_stops_the_run(runner, tmp_path, shape):
    (tmp_path / "cases/x").mkdir(parents=True)
    table = tmp_path / "cases/x/table.csv"
    table.write_bytes("交易时间,交易金额\n".encode())
    assert runner._sealed(tmp_path) is None  # no seal: nothing to check
    digest = sha256(table.read_bytes()).hexdigest()
    listed = {"mapping": {"cases/x/table.csv": digest}, "files": {"files": {"cases/x/table.csv": digest}},
              "list": [{"path": "cases/x/table.csv", "sha256": digest.upper()}]}[shape]
    (tmp_path / "seal.json").write_text(json.dumps(listed))
    assert runner._sealed(tmp_path) == 1
    table.write_bytes("交易时间,交易金额,摘要\n".encode())
    with pytest.raises(SystemExit) as stopped:
        runner._sealed(tmp_path)
    # The message names a position in the list, never a file of the set.
    assert "table.csv" not in str(stopped.value) and "cases" not in str(stopped.value)
    table.unlink()
    with pytest.raises(SystemExit):
        runner._sealed(tmp_path)


def test_the_kinds_are_what_the_command_offers(runner):
    assert set(runner.KINDS) == {"import-party", "number"} and all(callable(run) for run in runner.KINDS.values())


def test_a_run_does_not_start_while_a_model_or_the_review_host_is_missing(runner):
    ready = {"state": "ready", "reason": None, "review": {"state": "ready", "reason": None}}
    assert runner._ready(ready)
    assert not runner._ready({**ready, "state": "unavailable", "reason": "models_missing"})
    assert not runner._ready({**ready, "review": {"state": "pending", "reason": "review_isolation_unavailable"}})
    assert not runner._ready({"state": "ready"}) and not runner._ready(None)
    # A run of the first models alone needs no review host.
    assert runner._ready({**ready, "review": {"state": "pending", "reason": "review_isolation_unavailable"}}, first_only=True)
    assert not runner._ready({**ready, "state": "unavailable"}, first_only=True)


def test_the_reviews_own_answer_is_written_only_for_a_yes_of_the_path_or_a_no_of_the_review(runner):
    line = runner.review_line
    # The review path gave the answer: the column.
    assert line({"review_path_accepts": 1}, 5) == ({"asked": True, "path": "review", "column": 5},
                                                   {"accepts": True, "reasons": []})
    # The review itself said no: a refusal, which counts as a refused near-miss.
    for reason in ("review_disagree", "review_abstained"):
        written, why = line({"review_path_accepts": 0, f"review_path_{reason}": 1, "review_tool_calls": 2}, 5)
        assert written == {"asked": True, "path": "review", "column": None} and why["said_no"] and why["reasons"] == [reason]
    # It ended otherwise: no answer of its own, so no line; the reason stays in the details. A yes that only the
    # program's proof stopped is one of these and stays visible there.
    for reason in ("review_invalid", "investigation_reply_invalid", "input_over_budget", "review_evidence_missing",
                   "second_book_gone"):
        written, why = line({"review_path_accepts": 0, f"review_path_{reason}": 1}, 5)
        assert written is None and why == {"accepts": False, "reasons": [reason], "said_no": False}
    # A 0 without a reason is not taken for a refusal.
    assert line({"review_path_accepts": 0}, 5) == (None, {"accepts": False, "reasons": [], "said_no": False})


def test_the_pass_after_the_counted_part_takes_the_asked_cases_the_review_never_saw(runner):
    answered = [{"id": name} for name in ("a", "b", "c", "d", "e")]
    detailed = [
        {"id": "a", "first_requests": [{}], "looks": [], "reviews": []},        # asked, stopped by the lines
        {"id": "b", "first_requests": [{}], "looks": [{}], "reviews": [{}]},    # the review was asked
        {"id": "c", "first_requests": [], "looks": [], "reviews": []},          # no model was asked
        {"id": "d", "first_requests": [{}], "looks": [{}], "reviews": []},      # a look that broke off: asked
        {"id": "e", "first_requests": [{}], "looks": [{}], "reviews": [{}]},    # an earlier try of e ...
        {"id": "e", "first_requests": [{}], "looks": [], "reviews": []},        # ... and the one that counts
        {"id": "f", "first_requests": [{}], "looks": [], "reviews": []},        # in the details only: not answered
    ]
    assert runner.stopped_by_the_lines(answered, detailed) == ["a", "e"]
    assert runner.stopped_by_the_lines([], detailed) == [] and runner.stopped_by_the_lines(answered, []) == []


def test_beyond_the_lines_the_review_is_asked_and_nothing_else_changes(runner):
    from collections import namedtuple
    from types import SimpleNamespace

    Plan = namedtuple("Plan", "outcome first_yes ask_review")
    calls = []

    def plan(kind, readings, first_threshold=None):
        calls.append((kind, readings, first_threshold))
        return Plan(*readings)

    form = SimpleNamespace(plan=plan)
    kept, beyond = runner.beyond_the_lines(form)
    assert kept is plan and form.plan is plan  # the form is changed only by the pass itself, and put back
    # A place the lines stopped: the review is asked; the outcome, by which the program refuses, is the same.
    assert beyond("kind", ("unsupported", False, False), .75) == Plan("unsupported", False, True)
    # A place the review is asked about anyway, and an agreement that is the answer, are left as they are.
    assert beyond("kind", ("review", False, True)) == Plan("review", False, True)
    assert beyond("kind", ("agreed", True, False)) == Plan("agreed", True, True)
    assert calls[0] == ("kind", ("unsupported", False, False), .75)


def test_what_the_review_said_beyond_the_lines(runner):
    line = runner.looked_line
    look = lambda reason=None: {"answer": None if reason else "OWN", "reason": reason}
    said = lambda passed, reason=None: {"said": [passed, reason]}
    # The review itself said yes, for every place it was asked about.
    assert line([look()], [said(True)]) == (True, None)
    assert line([look(), look()], [said(True), said(True)]) == (True, None)
    # It said no: it named another meaning, or said it cannot tell. One no among several places is a no.
    assert line([look()], [said(False, "review_disagree")]) == (False, "review_disagree")
    assert line([look()], [said(False, "review_abstained")]) == (False, "review_abstained")
    assert line([look(), look()], [said(True), said(False, "review_disagree")]) == (False, "review_disagree")
    # It ended otherwise: no answer of the review, with the reason.
    for reason in ("review_invalid", "review_evidence_missing", "review_timeout", "input_over_budget"):
        assert line([look()], [said(False, reason)]) == (None, reason)
    assert line([look("investigation_timeout")], []) == (None, "investigation_timeout")
    assert line([look("investigation_reply_invalid")], [said(False, "investigation_reply_invalid")]) == (
        None, "investigation_reply_invalid")
    # It was not asked, or the question was withdrawn meanwhile.
    assert line([], []) == (None, "review_not_asked") and line([look()], []) == (None, "review_not_asked")
    assert line([None], []) == (None, "stale") and line([look()], [None]) == (None, "stale")
    # What a case's answer holds, per kind, for the comparison with the counted part.
    assert runner.GIVEN == {"import-party": ("column",), "number": ("joined", "routes")} and set(runner.GIVEN) == set(runner.KINDS)
