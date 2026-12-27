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


def _run(runner, folder, *, path, line):
    for name in ("answers.jsonl", "reviewed.jsonl"):
        (folder / name).touch()
    runner._write(folder / "details.jsonl", {"id": "a", "looks": [], "reviews": []})
    runner._write(folder / "details.jsonl", {"id": "b", "looks": [{"answer": "OWN"}], "reviews": [], **({"review_path": path} if path else {})})
    runner._write(folder / "details.jsonl", {"id": "stopped", "looks": [{}], "reviews": []})  # no answer line: run again
    for name in ("a", "b"):
        runner._write(folder / "answers.jsonl", {"id": name, "asked": True})
    if line:
        runner._write(folder / "reviewed.jsonl", {"id": "b"})
    return runner.unrecorded(folder)


@pytest.mark.parametrize("path,line,missing", [
    (None, False, ["b"]), ({"accepts": True, "reasons": []}, False, ["b"]), ({"accepts": True, "reasons": []}, True, []),
    ({"accepts": False, "reasons": ["review_disagree"], "said_no": True}, False, ["b"]),
    ({"accepts": False, "reasons": ["input_over_budget"], "said_no": False}, False, [])],
    ids=["without-held-out", "yes-not-written", "yes-written", "no-not-written", "broken-off"])
def test_a_run_whose_reviews_are_not_recorded_is_not_counted(runner, tmp_path, path, line, missing):
    assert _run(runner, tmp_path, path=path, line=line) == missing


def test_the_pass_after_the_counted_part_takes_the_asked_cases_the_lines_stopped(runner):
    answered = [{"id": name} for name in ("a", "b", "c", "d", "e", "g")]
    detailed = [
        {"id": "a", "first_requests": [{}], "looks": [], "reviews": [], "lines": True},     # asked, stopped by the lines
        {"id": "b", "first_requests": [{}], "looks": [{}], "reviews": [{}], "lines": True},  # the review was asked
        {"id": "c", "first_requests": [], "looks": [], "reviews": [], "lines": True},        # no model was asked
        {"id": "d", "first_requests": [{}], "looks": [{}], "reviews": [], "lines": True},    # a look that broke off: asked
        {"id": "e", "first_requests": [{}], "looks": [{}], "reviews": [{}], "lines": True},  # an earlier try of e ...
        {"id": "e", "first_requests": [{}], "looks": [], "reviews": [], "lines": True},      # ... and the one that counts
        {"id": "f", "first_requests": [{}], "looks": [], "reviews": [], "lines": True},      # in the details only: not answered
        # The review was not asked for another reason (its host was down): the lines stood, so it is not one.
        {"id": "g", "first_requests": [{}], "looks": [], "reviews": [], "lines": False},
    ]
    stopped = lambda detail: detail["lines"]
    assert runner.stopped_by_the_lines(answered, detailed, stopped) == ["a", "e"]
    assert runner.stopped_by_the_lines([], detailed, stopped) == [] and runner.stopped_by_the_lines(answered, [], stopped) == []


def _reading(form, d1, d3):
    """Details of one asked place, as the recorder writes them: per model [meaning, confidence, support, ratio, lead]."""
    return {"readings": [[{"readings": {"d1-2b": list(d1), "d3-nano": list(d3)}}]]}


def test_whether_the_lines_stopped_a_counted_case_is_read_from_its_own_readings(runner):
    from app.services.decisions import heading_meaning as form

    stopped = lambda detail: runner.lines_stopped(form, "number", detail)
    # D3-nano gives "own" too little, or too small a ratio over "somebody else's": stopped.
    assert stopped(_reading(form, ("OWN", .8, .8, 9., 9.), ("OWN", .85, .85, 9., 9.)))
    assert stopped(_reading(form, ("OWN", .8, .8, 9., 9.), ("OWN", .95, .95, 4., 9.)))
    # It gives "own" too small a lead over another meaning, such as "no account" (PR 847).
    assert stopped(_reading(form, ("OWN", .8, .8, 9., 9.), ("OWN", .95, .95, 9., 2.6)))
    # The lines stand: the form itself sends the place to the review. A ratio without bound is written as a word.
    assert not stopped(_reading(form, ("OWN", .8, .8, 9., 9.), ("OWN", .95, .95, 9., 9.)))
    assert not stopped(_reading(form, ("OWN", .8, .8, 9., 9.), ("OWN", .95, .95, "inf", 9.)))
    assert stopped(_reading(form, ("OWN", .8, .8, 9., 9.), ("OWN", .95, .95, "-inf", 9.)))
    # One stopped place among several is enough; a case without readings has none.
    two = {"readings": [[_reading(form, ("OWN", .8, .8, 9., 9.), ("OWN", .95, .95, 9., 9.))["readings"][0][0],
                         _reading(form, ("OWN", .8, .8, 9., 9.), ("OWN", .5, .5, 9., 9.))["readings"][0][0]]]}
    assert stopped(two) and not stopped({"readings": []}) and not stopped({}) and not stopped({"readings": [None]})
    # Import's kind has its own ratio line.
    party = _reading(form, ("PARTY", .8, .8, 9.), ("PARTY", .95, .95, 4.))
    assert not runner.lines_stopped(form, "import-party", party) and runner.lines_stopped(form, "number", party)
    assert set(runner.ASKS) == set(runner.KINDS) == set(runner.GIVEN)


def test_beyond_the_lines_the_review_is_asked_and_the_form_still_refuses_the_write(runner):
    from app.services.decisions import heading_meaning as form

    kind = form.OWN_NUMBER
    low = {"d1-2b": form.Reading("OWN", .8, .8, 9., 9.), "d3-nano": form.Reading("OWN", .85, .85, 9., 9.)}
    high = {"d1-2b": form.Reading("OWN", .8, .8, 9., 9.), "d3-nano": form.Reading("OWN", .95, .95, 9., 9.)}
    plan, gate = form.plan, form.review_gate
    with runner.Recorder() as recorder:
        # As the product runs it: the lines stop the place, and the recorder says so.
        assert not form.plan(kind, low).ask_review and form.plan(kind, high).ask_review
        assert recorder.plans == [[False, False, False], [False, True, True]]
        recorder.clear()
        # Beyond the lines: the review is asked about the stopped place too. The outcome is the form's own, and
        # by it the form refuses the write whatever the review says.
        recorder.beyond = True
        beyond = form.plan(kind, low)
        assert beyond.ask_review and beyond.outcome == plan(kind, low).outcome and beyond.outcome.unsupported
        assert form.may_write(kind, beyond.outcome, review_yes=True, proved=True) == (False, "first_support_low")
        assert form.plan(kind, high) == plan(kind, high)
        assert recorder.plans == [[False, False, True], [False, True, True]]
        # The wiring's own verdict on a review is kept, one per review, for a measured unit only.
        yes = form.Reviewed("OWN", "OWN", None, look="OWN", looked=True, shown=1, received=1, table=True)
        no = form.Reviewed(None, None, None, look="OTHER", looked=True, shown=1, received=1, table=True)
        assert not form.review_gate(kind, yes, measured=False, cited=True).passed and recorder.gates == []
        assert not form.review_gate(kind, yes, measured=True, cited=False).passed
        assert recorder.gates == [[False, "review_evidence_missing"]]
        assert form.review_gate(kind, yes, measured=True, cited=True).passed and recorder.gates == [[True, None]]
        form.review_gate(kind, no, measured=True, cited=True)
        assert recorder.gates == [[True, None], [False, "review_disagree"]]
    assert form.plan is plan and form.review_gate is gate  # put back


def test_what_the_review_said_beyond_the_lines(runner):
    line = runner.looked_line
    look = lambda reason=None: {"answer": None if reason else "OWN", "reason": reason}
    review = {"forward": "OWN"}
    # The review itself said yes, for every place it was asked about.
    assert line([look()], [review], [[True, None]]) == (True, None)
    assert line([look(), look()], [review, review], [[True, None], [True, None]]) == (True, None)
    # It said no: it named another meaning, or said it cannot tell. One no among several places is a no.
    assert line([look()], [review], [[False, "review_disagree"]]) == (False, "review_disagree")
    assert line([look()], [review], [[False, "review_abstained"]]) == (False, "review_abstained")
    assert line([look(), look()], [review, review], [[True, None], [False, "review_disagree"]]) == (False, "review_disagree")
    # It ended otherwise: no answer of the review, with the reason. A citation the wiring did not find is one.
    for reason in ("review_invalid", "review_evidence_missing", "review_timeout", "input_over_budget", "investigation_timeout"):
        assert line([look()], [review], [[False, reason]]) == (None, reason)
    assert line([look()], [review], [[False, "review_disagree"], [False, "review_evidence_missing"]]) == (
        None, "review_evidence_missing")
    # A look that broke off before any verdict; a look asked again after one that broke off counts by its verdict.
    assert line([look("investigation_timeout")], [], []) == (None, "investigation_timeout")
    assert line([look("investigation_timeout"), look()], [review], [[True, None]]) == (True, None)
    # It was not asked, or the question was withdrawn meanwhile.
    assert line([], [], []) == (None, "review_not_asked") and line([look()], [], []) == (None, "review_not_asked")
    assert line([None], [], []) == (None, "stale") and line([look()], [None], [[True, None]]) == (None, "stale")


def test_a_case_of_the_pass_is_written_whatever_became_of_it_and_only_a_real_fault_stops_the_pass(runner):
    outcome = runner.looked_outcome
    stopped, stood = [[False, False, True]], [[False, True, True]]
    seen = ([{"answer": "OWN", "reason": None}], [{"forward": "OWN"}], [[True, None]])
    # The lines stopped the case again and the program gave the counted answer: what the review said.
    assert outcome(None, stopped, False, True, *seen) == (True, None, False)
    assert outcome(None, stopped, False, True, seen[0], seen[1], [[False, "review_disagree"]]) == (False, "review_disagree", False)
    # This time the first models' answers let the lines stand: no look beyond the lines, and no stop, also where
    # the program then gives another answer than the counted part did.
    assert outcome(None, stood, False, True, *seen) == (None, "lines_stood", False)
    assert outcome(None, stood, True, True, *seen) == (None, "lines_stood", False)
    assert outcome(None, [*stood, *stopped], False, True, *seen) == (True, None, False)  # one stopped place is enough
    # The lines stopped it and the program gave another answer all the same: written, and the pass stops.
    assert outcome(None, stopped, True, True, *seen) == (None, "answer_differs", True)
    # No model was asked this time; the review ran on another start; the case broke.
    assert outcome(None, [], False, True, [], [], []) == (None, "not_asked_again", False)
    assert outcome(None, stopped, False, False, *seen) == (None, "another_start", False)
    assert outcome(runner.Unfinished("review_unfinished"), stopped, False, True, *seen) == (None, "review_unfinished", False)
    assert outcome(TimeoutError("anything of the case"), [], False, True, [], [], []) == (None, "TimeoutError", False)
    assert runner.GIVEN == {"import-party": ("column",), "number": ("joined", "routes")}
