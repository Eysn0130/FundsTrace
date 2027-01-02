"""The set runner's files: what counts as answered, and the seal. Synthetic only. The run itself needs the
real models and is rehearsed on development cases."""
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(__file__).resolve().parents[1] / "scripts/decision_set_run.py"


@pytest.fixture(scope="module")
def runner():
    sys.path.insert(0, str(SCRIPT.parent))  # as when it is started: the number part lies beside it
    spec = importlib.util.spec_from_file_location("decision_set_run", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    sys.path.remove(str(SCRIPT.parent))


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


@pytest.mark.parametrize("agreement,counts,only", [
    ("review_vote_unmeasured", {"review_path_offer_only": 1}, True), ("review_basis_offer_only", {"review_path_offer_only": 1}, True),
    # The judges' own agreement, whatever the review's basis was, and a review whose basis carries it.
    ("first_vote_unmeasured", {"review_path_offer_only": 1}, False), ("review_vote_unmeasured", {}, False)])
def test_a_yes_that_would_stay_an_offer_is_not_what_the_program_gives(runner, agreement, counts, only):
    item = {"field": "counter_account", "column": 4, "agreement": agreement, "receipt_matches": True}
    assert runner.evidence.offer_only(item, [{"position": "c4", "counts": counts}]) is only
    assert not runner.evidence.offer_only(item, [{"position": "c5", "counts": {"review_path_offer_only": 1}}])
    # Another question's receipt says nothing about this suggestion.
    assert not runner.evidence.offer_only({**item, "receipt_matches": False}, [{"position": "c4", "counts": counts}])


RUN = {"held_out": True, "program": "p", "timeout": 7200, "range": [1, 2]}


def _run(runner, folder, *, path=None, lines=1, run=RUN, second=RUN):
    """A folder with case a, whose review was not asked, and case b, whose review was."""
    for name in ("answers.jsonl", "reviewed.jsonl"):
        (folder / name).touch()
    runner._write(folder / "details.jsonl", {"id": "a", "looks": [], "reviews": [], "run": run})
    runner._write(folder / "details.jsonl", {"id": "b", "looks": [{"answer": "OWN"}], "reviews": [], "run": second, **({"review_path": path} if path else {})})
    runner._write(folder / "details.jsonl", {"id": "stopped", "looks": [{}], "reviews": [], "run": run})  # no answer line: run again
    for name in ("a", "b"):
        runner._write(folder / "answers.jsonl", {"id": name, "asked": True})
    for _ in range(lines):
        runner._write(folder / "reviewed.jsonl", {"id": "b"})
    # These isolated review controls predate the attempt log. They alone cannot qualify a run.
    assert runner.uncountable(folder)
    return runner._review_problems(folder)


YES, NO = {"accepts": True, "reasons": []}, {"accepts": False, "reasons": ["review_disagree"], "said_no": True}
BROKEN = {"accepts": False, "reasons": ["input_over_budget"], "said_no": False}


@pytest.mark.parametrize("path,lines,found", [
    (YES, 1, {}), (NO, 1, {}), (BROKEN, 0, {}), (None, 0, {"review_not_recorded": ["b"]}), (YES, 0, {"review_not_recorded": ["b"]}),
    (NO, 0, {"review_not_recorded": ["b"]}), (YES, 2, {"review_line_wrong": ["b"]}), (BROKEN, 1, {"review_line_wrong": ["b"]})])
def test_a_run_whose_reviews_are_not_recorded_is_not_counted(runner, tmp_path, path, lines, found):
    assert _run(runner, tmp_path, path=path, lines=lines) == found


def test_a_run_without_the_sealed_setting_or_with_two_settings_is_not_counted(runner, tmp_path):
    loose, other, wider = {**RUN, "held_out": False}, {**RUN, "program": "q"}, {**RUN, "range": [1, 9]}
    for at, (run, second, found) in enumerate(((loose, loose, {"not_held_out": ["a", "b"]}), (RUN, other, {"another_setting": ["b"]}), (RUN, wider, {}))):
        (folder := tmp_path / str(at)).mkdir()
        assert _run(runner, folder, path=YES, run=run, second=second) == found


def test_what_a_stop_left_half_done_is_put_right_before_the_next_case(runner, tmp_path):
    answers, reviewed = tmp_path / "answers.jsonl", tmp_path / "reviewed.jsonl"
    runner._write(answers, {"id": "a"})
    for name in ("a", "b"):  # stopped before b had its answer line
        runner._write(reviewed, {"id": name, "asked": True})
    with open(answers, "a", encoding="utf-8") as out:
        out.write('{"id": "c", "ask')
    with open(tmp_path / "details.jsonl", "ab") as out:
        out.write('{"id": "c", "file": "一'.encode()[:-1])  # inside a character
    runner._mend(tmp_path)
    runner._write(tmp_path / "details.jsonl", {"id": "e", "file": "一\u2028二"})
    assert runner._lines(tmp_path / "details.jsonl") == [{"id": "e", "file": "一\u2028二"}]
    runner._write(answers, {"id": "d"})
    assert [entry["id"] for entry in runner._lines(answers)] == ["a", "d"]
    assert [entry["id"] for entry in runner._lines(reviewed)] == ["a"]
    assert runner._lines(tmp_path / "dropped.jsonl") == [{"id": "b", "asked": True}]


def test_a_held_out_set_names_every_file_of_its_cases(runner, tmp_path):
    cases = [{"id": "x", "files": ["one.csv", "two.csv"]}, {"id": "y", "first": ["one.csv"], "table": "t.csv"}]
    names = ["cases/x/one.csv", "cases/x/two.csv", "cases/y/one.csv", "cases/y/t.csv"]
    (tmp_path / "seal.json").write_text(json.dumps(dict.fromkeys(names, "0")))
    assert runner._unlisted(tmp_path, cases) == []
    (tmp_path / "seal.json").write_text(json.dumps([{"path": name, "sha256": "0"} for name in names[1:]]))
    assert runner._unlisted(tmp_path, cases) == ["one.csv"]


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
    # This time the first models' answers let the lines stand: what the review said on the product's own path is the
    # look, and no stop, also where the program then gives another answer than the counted part did.
    assert outcome(None, stood, False, True, *seen) == outcome(None, stood, True, True, *seen) == (True, "lines_stood", False)
    assert outcome(None, stood, False, True, seen[0], seen[1], [[False, "review_disagree"]]) == (False, "lines_stood", False)
    # Without an answer of the review there its own reason stands; not asked, or on another start, it is asked again.
    assert outcome(None, stood, False, True, seen[0], seen[1], [[False, "review_invalid"]]) == (None, "review_invalid", False)
    assert outcome(None, stood, False, True, [], [], []) == (None, "review_not_asked", False)
    assert outcome(None, stood, False, False, *seen) == (None, "another_start", False)
    assert {"review_not_asked", "another_start"} < set(runner.NOT_LOOKED) and "review_invalid" not in runner.NOT_LOOKED
    assert outcome(None, [*stood, *stopped], False, True, *seen) == (True, None, False)  # one stopped place is enough
    # The lines stopped it and the program gave another answer all the same: written, and the pass stops.
    assert outcome(None, stopped, True, True, *seen) == (None, "answer_differs", True)
    # No model was asked this time; the review ran on another start; the case broke.
    assert outcome(None, [], False, True, [], [], []) == (None, "not_asked_again", False)
    assert outcome(None, stopped, False, False, *seen) == (None, "another_start", False)
    assert outcome(runner.Unfinished("review_unfinished"), stopped, False, True, *seen) == (None, "review_unfinished", False)
    assert outcome(TimeoutError("anything of the case"), [], False, True, [], [], []) == (None, "TimeoutError", False)
    assert runner.GIVEN == {"import-party": ("column",), "number": ("joined", "routes")}


def test_a_failed_case_asks_nothing_more_before_the_next_one(runner, client, make_case, monkeypatch):
    from types import SimpleNamespace

    from app.services.decisions import import_queue
    dropped, idle, case = [], [True], make_case("SYN set")
    monkeypatch.setattr(client.app.state, "decision_queue", SimpleNamespace(drop_case=dropped.append), raising=False)
    monkeypatch.setattr(import_queue, "settle", lambda app, timeout: idle[0])
    runner._drain(client.app, RuntimeError("synthetic"))
    assert case in dropped
    # An import that runs on, or a question that does: the run stops.
    for error, waits in ((runner.Unfinished("import_timeout"), True), (RuntimeError("synthetic"), False)):
        idle[0] = waits
        with pytest.raises(SystemExit):
            runner._drain(client.app, error)


BAD = '{"party_question": 1, "review_path_accepts": 0, "review_path_review_invalid": 1}'


@pytest.mark.parametrize("outcome,reason,counts,ends", [
    ("failed", "model_timeout", "{}", False), ("stale", "evidence_changed", "{}", False), ("undecided", "first_support_low", "{}", True),
    ("failed", "review_invalid", BAD, True), ("failed", "review_invalid", "{}", False),
    ("failed", "investigation_tool_failed", '{"review_stage_locating_tool_unread": 1}', False),
    ("failed", "investigation_tool_failed", "{}", False)],
    ids=["failed", "stale", "answered", "the-models-bad-reply", "a-bad-reply-without-its-counts", "left-unread", "a-tool-without-its-stage"])
def test_an_import_question_that_did_not_end_is_no_answer(runner, client, make_case, monkeypatch, outcome, reason, counts, ends):
    """The table's own question decides, and a finished one of the first files does not stand in for it."""
    from types import SimpleNamespace

    from app import db
    from app.services.decisions import heading_meaning, import_queue
    made = make_case("SYN set")
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    monkeypatch.setattr(runner, "_preview", lambda *_: {"import_id": "i", "ready_evidence": {"revision": "f" * 64}, "columns": ["a"], "mapping": {}})
    monkeypatch.setattr(import_queue, "settle", lambda *_: True)
    rows = [{"position": "e" * 12 + ":0:1:c1", "outcome": "undecided", "reason": "review_disagree", "gate_passed": None, "runtime_revision": "r",
             "counts_json": '{"review_path_accepts": 0, "review_path_review_disagree": 1}'},
            {"position": "f" * 12 + ":0:1:c1", "outcome": outcome, "reason": reason, "gate_passed": None, "runtime_revision": "r", "counts_json": counts}]
    monkeypatch.setattr(db, "q_raw", lambda *_: rows)
    replies = SimpleNamespace(post=lambda *_, **__: SimpleNamespace(json=lambda: {"id": made}),
                              get=lambda *_, **__: SimpleNamespace(status_code=200, json=lambda: {"revision": "f" * 64, "decisions": []}))
    recorder = SimpleNamespace(clear=lambda: None, first_requests=[{}], readings=[], plans=[],
                               looks=[{}] if reason == "review_invalid" else [], reviews=[])
    ask = lambda: runner.import_party(replies, None, {"first": [], "table": "t"}, Path("."), recorder, 1)
    if ends:
        _, details, reviewed = ask()
        assert [one["position"] for one in details["attempts"]] == ["c1"] and reviewed is None
        assert details.get("review_path") == (None if counts == "{}" else {"accepts": False, "reasons": ["review_invalid"], "said_no": False})
    else:
        with pytest.raises(runner.Unfinished, match="review_unfinished" if reason == "review_invalid" else "question_" + reason) as ended:
            ask()
        # Only what the product itself asks again, and only so often, is left unread; what was given stands in either case.
        assert ended.value.unread is ("locating_tool_unread" in counts) and ended.value.found[0]["column"] is None


HELD = ("--held-out", "--start", "cpu", "--timeout", "7200")


def _incomplete(call, *more):
    with pytest.raises(SystemExit) as stopped:
        call(*more)
    assert stopped.value.code == 3


def _set(tmp_path, names, kind="number"):
    root = tmp_path / "set"
    root.mkdir(exist_ok=True)
    rows, files = [], {}
    for name in names:
        case = root / "cases" / name
        case.mkdir(parents=True, exist_ok=True)
        (case / "one.csv").write_text(name)
        files[f"cases/{name}/one.csv"] = sha256(name.encode()).hexdigest()
        rows.append({"id": name, "files": ["one.csv"], "books": ["SYN"], "credits": []} if kind == "number" else
                    {"id": name, "first": [], "table": "one.csv"})
    (root / "questions.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    files["questions.jsonl"] = sha256((root / "questions.jsonl").read_bytes()).hexdigest()
    (root / "seal.json").write_text(json.dumps(files))


def test_a_run_from_its_first_case_to_its_end_and_a_restart_under_another_setting(runner, client, tmp_path, monkeypatch, capsys):
    """The run loop itself, with stand-ins for the models and for a case's own steps."""
    from types import SimpleNamespace

    from app.services import model_runtime
    from app.services.decisions import heading_meaning, import_queue
    for name in ("FUND_DATA_DIR", "MPLCONFIGDIR", "FUNDS_TRACE_LICENSE_SECRET", "FUNDS_TRACE_HELD_OUT_RUN"):
        monkeypatch.setenv(name, "synthetic")
    _set(tmp_path, ("a", "b"))
    backend = ["vulkan"]
    (tmp_path / "runtime.json").write_text(json.dumps({"weights": {"d3": {"sha256": "1"}}}))
    ready = {"state": "ready", "review": {"state": "ready"}}
    monkeypatch.setattr(model_runtime, "from_bootstrap", lambda config: SimpleNamespace(
        status=lambda: ready, facts=lambda: {"backend": backend[0]}, close=lambda: None))
    monkeypatch.setattr(import_queue, "settle", lambda *_: True)
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    broken = [True]

    def case(client, app, question, folder, recorder, timeout):
        if question["id"] == "b" and broken[0]:
            raise RuntimeError("synthetic")
        return ({"asked": True, "path": "review", "joined": [], "routes": []}, {"looks": [{}], "reviews": [{}], "review_path": NO},
                {"asked": True, "path": "review", "joined": [], "routes": []})
    monkeypatch.setitem(runner.KINDS, "number", case)
    out = tmp_path / "out"
    call = ["run", "number", "--set", str(tmp_path / "set"), "--out", str(out), "--runtime", str(tmp_path / "runtime.json")]
    start = lambda *more: (monkeypatch.setattr("sys.argv", [*call, *more]), runner.main())
    held = HELD
    with pytest.raises(SystemExit, match="--start"):
        start("--held-out")
    # A start that gave no answer, under another setting: its details stay and do not count against the answers after them.
    _incomplete(start, *held, "--last", "1")
    backend[0] = "cpu"
    _incomplete(start, *held)
    assert "END; 1 of this range not answered" in capsys.readouterr().out
    assert [one["id"] for one in runner._lines(out / "failed-details.jsonl")] == ["a", "b"]
    with pytest.raises(SystemExit, match="another program"):
        start("--timeout", "7200")
    broken[0] = False
    root = tmp_path / "set"
    kept = (root / "questions.jsonl").read_text()
    (root / "questions.jsonl").write_text(kept + "\n")  # another set, with the same ids
    with pytest.raises(SystemExit, match="seal.json"):
        start(*held)
    files = json.loads((root / "seal.json").read_text())
    files["questions.jsonl"] = sha256((root / "questions.jsonl").read_bytes()).hexdigest()
    (root / "seal.json").write_text(json.dumps(files))
    with pytest.raises(SystemExit, match="another program"):
        start(*held)
    _set(tmp_path, ("a", "b"))
    start(*held)
    assert "END; 0 of" in capsys.readouterr().out and runner.uncountable(out) == {}
    assert [one["id"] for one in runner._lines(out / "reviewed.jsonl")] == ["a", "b"]
    # The same cases without the sealed setting, in a folder of their own: answered, and not to be counted.
    call[5] = str(tmp_path / "loose")
    with pytest.raises(SystemExit) as ended:
        start()
    assert ended.value.code == 3 and "not_held_out in 2 cases" in capsys.readouterr().out
    (tmp_path / "set/seal.json").unlink()
    with pytest.raises(SystemExit, match="seal.json"):
        start(*held)


def _started(runner, tmp_path, monkeypatch, case, *, backend="cpu", kind="number"):
    """The run loop over one case, with stand-ins for the models: (start it, read a file of its folder). ``backend``: the
    start its review runs on, or a list whose first entry is it."""
    from types import SimpleNamespace

    from app.services import model_runtime
    from app.services.decisions import heading_meaning, import_queue
    for name in ("FUND_DATA_DIR", "MPLCONFIGDIR", "FUNDS_TRACE_LICENSE_SECRET", "FUNDS_TRACE_HELD_OUT_RUN"):
        monkeypatch.setenv(name, "synthetic")
    _set(tmp_path, ("a",), kind)
    (tmp_path / "runtime.json").write_text(json.dumps({"weights": {"d3": {"sha256": "1"}}}))
    monkeypatch.setattr(model_runtime, "from_bootstrap", lambda config: SimpleNamespace(
        status=lambda: {"state": "ready", "review": {"state": "ready"}}, facts=lambda: {"backend": backend if type(backend) is str else backend[0]}, close=lambda: None))
    monkeypatch.setattr(import_queue, "settle", lambda *_: True)
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    monkeypatch.setitem(runner.KINDS, kind, lambda *_: case())
    out, held = tmp_path / "out", HELD

    def start(*more):
        monkeypatch.setattr("sys.argv", ["run", kind, "--set", str(tmp_path / "set"), "--out", str(out),
                                         "--runtime", str(tmp_path / "runtime.json"), *(more or held)])
        runner.main()

    def read(name):
        path = out / name
        return [json.loads(line) for line in path.read_text("utf-8").splitlines()] if path.exists() else []
    return start, read


GIVEN = {"asked": True, "path": "review", "joined": [], "routes": []}


@pytest.mark.parametrize("interrupted", [False, True])
def test_a_set_run_releases_its_runtime_queue_and_start_settings(runner, client, tmp_path, monkeypatch, interrupted):
    from app.services import model_runtime, qwen_device
    from app.services.decisions import queue

    state = client.app.state
    assert getattr(state, "model_runtime", None) is None and getattr(state, "decision_queue", None) is None
    probe, parameters = qwen_device.probe, model_runtime.PARAMETERS
    keys = ("FUND_DATA_DIR", "MPLCONFIGDIR", "FUNDS_TRACE_HELD_OUT_RUN")
    made = []

    def case():
        made.append(queue.for_app(client.app))
        if interrupted:
            raise KeyboardInterrupt()
        return GIVEN, {"review_path": BROKEN}, None

    start, _ = _started(runner, tmp_path, monkeypatch, case)
    # The fixture installed its own synthetic environment before the run.
    monkeypatch.delenv("MPLCONFIGDIR")
    initial = {key: os.environ.get(key) for key in keys}
    if interrupted:
        with pytest.raises(KeyboardInterrupt):
            start()
    else:
        start()
    assert made and all(worker._closed for worker in made)
    assert getattr(state, "model_runtime", None) is None
    assert getattr(state, "decision_queue", None) is None
    assert qwen_device.probe is probe and model_runtime.PARAMETERS is parameters
    assert {key: os.environ.get(key) for key in keys} == initial


@pytest.mark.parametrize("name", ["decision_queue", "model_runtime"])
def test_a_set_run_cannot_take_another_owner_s_services(runner, client, tmp_path, monkeypatch, name):
    from app.services import qwen_device

    other, probe = object(), qwen_device.probe
    monkeypatch.setattr(client.app.state, name, other, raising=False)
    start, _ = _started(runner, tmp_path, monkeypatch, lambda: pytest.fail("attempted to use another owner"))
    with pytest.raises(SystemExit, match="already attached"):
        start()
    assert getattr(client.app.state, name) is other
    assert qwen_device.probe is probe


def _left(runner, joined=()):
    """What a kind raises for a case whose review a tool could not serve."""
    ended = {"accepts": False, "reasons": ["investigation_tool_failed"], "said_no": False}
    return runner.Unfinished("question_investigation_tool_failed", reasons=["question_investigation_tool_failed"], unread=True,
                             found=({**GIVEN, "joined": list(joined)}, {"looks": [{}], "reviews": [], "review_path": ended}, None))


def test_a_case_left_unread_is_asked_again_twice_and_not_a_third_time_over_restarts(runner, client, tmp_path, monkeypatch):
    calls = []

    def case():
        calls.append(True)
        raise RuntimeError("synthetic") if len(calls) == 2 else _left(runner, joined=[[len(calls)]])
    start, read = _started(runner, tmp_path, monkeypatch, case)
    _incomplete(start), _incomplete(start), _incomplete(start)
    # A fault in between uses up none of the two repeats, and nothing is answered yet.
    assert read("answers.jsonl") == [] and [one.get("code") for one in read("failed.jsonl")] == ["review_unread", None, "review_unread"]
    start()
    # Each start is a new process of the loop: the count comes from the log. The third time what the program gives is the answer.
    assert read("answers.jsonl") == [{"id": "a", **GIVEN, "joined": [[4]]}] and read("reviewed.jsonl") == []
    assert read("details.jsonl")[0]["unread"] is True and runner.uncountable(tmp_path / "out") == {}
    start(), start()
    assert len(calls) == 4
    log = read("starts.jsonl")
    ends = [one for one in log if one["event"] == "end"]
    assert [(one["attempt"], one["outcome"], one["unread"]) for one in ends] == [
        (1, "unread", True), (2, "no_answer", False), (3, "unread", True), (4, "answered", True)]
    # What an attempt gave stands in the log also where the case was asked again.
    assert [one["answer"] and one["answer"]["joined"] for one in ends] == [[[1]], None, [[3]], [[4]]]
    assert [one["event"] for one in log] == ["run", "ask", "end"] * 4 + ["run", "run"]
    assert all(one["pass"] == "counted" for one in log if one["event"] != "run")


def test_a_case_cut_off_is_asked_again_and_a_stop_after_its_answer_is_not(runner, client, tmp_path, monkeypatch):
    calls = []

    class Cut(BaseException):
        pass

    def case():
        calls.append(True)
        if len(calls) < 5:
            raise Cut  # the computer stops: nothing of the attempt is written
        return GIVEN, {"looks": [{}], "reviews": [{}], "review_path": NO}, GIVEN
    start, read = _started(runner, tmp_path, monkeypatch, case)
    for _ in range(4):
        with pytest.raises(Cut):
            start()
    end = runner.Log.end

    def cut(self, name, outcome, **more):
        raise Cut
    monkeypatch.setattr(runner.Log, "end", cut)
    with pytest.raises(Cut):
        start()
    monkeypatch.setattr(runner.Log, "end", end)
    start()
    assert len(calls) == 5 and [one["id"] for one in read("answers.jsonl")] == ["a"]
    log = read("starts.jsonl")
    assert [one["attempt"] for one in log if one["event"] == "ask"] == [1, 2, 3, 4, 5]
    [ended] = [one for one in log if one["event"] == "end"]
    assert (ended["attempt"], ended["outcome"], ended["answer"], ended["review"]) == (5, "answered", GIVEN, GIVEN)


def test_a_case_on_another_start_gives_its_answer_to_the_log_only(runner, client, tmp_path, monkeypatch):
    start, read = _started(runner, tmp_path, monkeypatch, lambda: (GIVEN, {"looks": [{}], "reviews": [{}], "review_path": NO}, None),
                           backend="vulkan")
    _incomplete(start)
    [ended] = [one for one in read("starts.jsonl") if one["event"] == "end"]
    assert (ended["outcome"], ended["code"], ended["answer"]) == ("no_answer", "another_start", GIVEN)
    assert read("answers.jsonl") == [] and [one["code"] for one in read("failed.jsonl")] == ["another_start"]


def test_answers_without_the_log_or_asked_under_another_setting_are_refused(runner, client, tmp_path, monkeypatch):
    def case():
        raise _left(runner)
    start, read = _started(runner, tmp_path, monkeypatch, case)
    _incomplete(start)
    with pytest.raises(SystemExit, match="another program"):
        start("--held-out", "--start", "vulkan", "--timeout", "7200")
    assert len(read("failed.jsonl")) == 1
    # A lost log would begin the count of repeats anew, whichever other file still speaks of a case.
    (tmp_path / "out/starts.jsonl").unlink()
    kept = {path.name: path.read_bytes() for path in (tmp_path / "out").glob("*.jsonl")}
    assert set(name for name, content in kept.items() if content) == {"failed.jsonl", "failed-details.jsonl"}
    for name in ("answers.jsonl", "details.jsonl", "failed.jsonl", "first.jsonl", "dropped.jsonl"):
        for path in (tmp_path / "out").glob("*.jsonl"):
            path.unlink()
        runner._write(tmp_path / "out" / name, {"id": "a"})
        for log in (False, True):
            if log:
                (tmp_path / "out/starts.jsonl").touch()  # there, and empty
            with pytest.raises(SystemExit, match="missing or empty"):
                start()


@pytest.mark.parametrize("kind", ["number", "import-party"])
def test_every_pass_writes_its_time_limit_and_no_start_goes_on_with_another(runner, client, tmp_path, monkeypatch, kind):
    given = []

    def case():
        if not given:
            raise RuntimeError("synthetic")
        return given[0]
    start, read = _started(runner, tmp_path, monkeypatch, case, kind=kind)
    monkeypatch.setattr(runner, "stopped_by_the_lines", lambda *_: ["a"])
    held, limit = ("--held-out", "--start", "cpu"), ("--timeout", "7200")
    kept = lambda: {path.name: path.read_bytes() for path in (tmp_path / "out").glob("*.jsonl")}

    def refused():
        before = kept()
        for other in ((), ("--timeout", "7201")):  # The first one is the runner's own 900.
            for more in ((), ("--looked",), ("--first-only", "--no-repack")):
                with pytest.raises(SystemExit, match="another time limit"):
                    start(*held, *more, *other)
        assert kept() == before
    _incomplete(start, *held, *limit)
    assert read("answers.jsonl") == [] and len(read("failed.jsonl")) == 1
    (tmp_path / "out/reviewed.jsonl").touch()
    refused()  # Even where nothing was answered under it.
    base = GIVEN if kind == "number" else {"asked": True, "column": None}
    more = {} if kind == "number" else {"decisions": [], "attempts": [], "import_evidence": {
        "readback": True, "rule_column": None, "keeper_only": False, "verified_column": None}}
    given.append(({**base, "path": "first"}, {"looks": [], "reviews": [], "readings": [], **more}, None))
    start(*held, *limit)
    _incomplete(start, *held, "--looked", *limit)
    refused()
    assert [(one["run"]["timeout"], one["run"].get("looked", False)) for one in read("starts.jsonl") if one["event"] == "run"] == [
        (7200, False), (7200, False), (7200, True)]
    assert read("details.jsonl")[-1]["run"]["timeout"] == read("looked-details.jsonl")[-1]["run"]["timeout"] == 7200
    # A folder of the runner before this, whose log names no limit: its answers do not say which one they had.
    log = [json.loads(line) for line in (tmp_path / "out/starts.jsonl").read_text("utf-8").splitlines()]
    for one in log:
        one.get("run", {}).pop("timeout", None)
    (tmp_path / "out/starts.jsonl").write_text("".join(json.dumps(one) + "\n" for one in log))
    details = read("details.jsonl")
    details[-1]["run"].pop("timeout")
    (tmp_path / "out/details.jsonl").write_text("".join(json.dumps(one) + "\n" for one in details))
    with pytest.raises(SystemExit, match="another program"):
        start(*held, *limit)
    with pytest.raises(SystemExit, match="time limit"):
        start(*held, "--looked", *limit)


def test_the_first_models_own_run_writes_its_time_limit(runner, client, tmp_path, monkeypatch):
    start, read = _started(runner, tmp_path, monkeypatch, lambda: ({**GIVEN, "path": "first"}, {"looks": [], "reviews": []}, None))
    own = ("--held-out", "--start", "cpu", "--first-only", "--no-repack")
    start(*own, "--timeout", "7200")
    assert [one["run"]["timeout"] for one in read("starts.jsonl") if one["event"] == "run"] == [7200] == [read("first.jsonl")[0]["run"]["timeout"]]
    with pytest.raises(SystemExit, match="another time limit"):
        start(*own)


def test_a_look_beyond_the_lines_that_did_not_end_is_made_up_with_the_same_limit(runner, client, tmp_path, monkeypatch, capsys):
    calls, given = [], ({**GIVEN, "path": "first"}, {"looks": [], "reviews": [], "readings": []}, None)

    def case():
        calls.append(True)
        if len(calls) == 1:
            return given  # the counted part
        raise RuntimeError("synthetic") if len(calls) == 3 else _left(runner)
    start, read = _started(runner, tmp_path, monkeypatch, case)
    start()
    monkeypatch.setattr(runner, "stopped_by_the_lines", lambda *_: ["a"])
    look = lambda: start(*HELD, "--looked")
    for left in (1, 1, 1, 0, 0):
        _incomplete(look) if left else look()
        assert f"END; {left} of the 1 cases the lines stopped not looked at" in capsys.readouterr().out
        assert len(read("looked.jsonl")) == 1 - left
    # Two repeats for a tool, none counted for the fault in between, and the counted files are as they were.
    assert len(calls) == 5 and read("looked.jsonl") == [{"id": "a", "yes": None, "reason": "question_investigation_tool_failed"}]
    assert [one["outcome"] for one in read("starts.jsonl") if one["event"] == "end" and one["pass"] == "looked"] == [
        "unread", "no_answer", "unread", "answered"]
    assert len(read("answers.jsonl")) == 1 and read("failed.jsonl") == []


def test_a_look_that_ended_with_an_error_keeps_what_the_program_gave(runner, client, tmp_path, monkeypatch):
    """A wrong link written in such an attempt must not disappear, also where a stop comes before the end in the log."""
    calls, wrong = [], [["one.csv", 1], ["two.csv", 2]]

    def case():
        calls.append(True)
        if len(calls) == 1:
            return {**GIVEN, "path": "first"}, {"looks": [], "reviews": []}, None
        error = _left(runner, joined=[wrong]) if len(calls) != 3 else runner.Unfinished(
            "question_model_error", reasons=["question_model_error"], found=({**GIVEN, "joined": [wrong]}, {}, GIVEN))
        raise error
    start, read = _started(runner, tmp_path, monkeypatch, case)
    start()
    monkeypatch.setattr(runner, "stopped_by_the_lines", lambda *_: ["a"])
    look = lambda: start(*HELD, "--looked")
    _incomplete(look), _incomplete(look), _incomplete(look)
    end = runner.Log.end
    monkeypatch.setattr(runner.Log, "end", lambda *_, **__: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        look()
    monkeypatch.setattr(runner.Log, "end", end)
    look()
    ends = [one for one in read("starts.jsonl") if one["event"] == "end" and one["pass"] == "looked"]
    assert [(one["outcome"], one["unread"]) for one in ends] == [
        ("unread", True), ("no_answer", False), ("unread", True), ("answered", True)] and len(calls) == 5
    for kept in (ends, read("looked-details.jsonl")):
        assert [one["answer"]["joined"] for one in kept] == [[wrong]] * 4
        assert [one["review"] for one in kept] == [None, GIVEN, None, None]


def test_a_look_left_unread_on_another_start_uses_up_no_repeat(runner, client, tmp_path, monkeypatch):
    calls, backend = [], ["cpu"]

    def case():
        calls.append(True)
        if len(calls) == 1:
            return {**GIVEN, "path": "first"}, {"looks": [], "reviews": []}, None
        raise _left(runner)
    start, read = _started(runner, tmp_path, monkeypatch, case, backend=backend)
    start()
    monkeypatch.setattr(runner, "stopped_by_the_lines", lambda *_: ["a"])
    look = lambda: start(*HELD, "--looked")
    outcomes = lambda: [one["outcome"] for one in read("starts.jsonl") if one["event"] == "end" and one["pass"] == "looked"]
    backend[0] = "vulkan"
    _incomplete(look), _incomplete(look), _incomplete(look)
    assert outcomes() == ["no_answer"] * 3 and read("looked.jsonl") == []
    backend[0] = "cpu"
    _incomplete(look), _incomplete(look)
    assert read("looked.jsonl") == []
    backend[0] = "vulkan"
    _incomplete(look)  # the limit is reached, and still this start says nothing for the other
    assert read("looked.jsonl") == []
    backend[0] = "cpu"
    look(), look()
    assert outcomes() == [*["no_answer"] * 3, "unread", "unread", "no_answer", "answered"] and len(read("looked.jsonl")) == 1


def test_a_case_the_lines_let_through_in_the_look_is_asked_until_the_review_answers(runner, client, tmp_path, monkeypatch):
    calls, said = [], [(None, "review_not_asked", False), (True, "lines_stood", False)]

    def case():
        calls.append(True)
        return {**GIVEN, "path": "first"}, {"looks": [], "reviews": []}, None
    start, read = _started(runner, tmp_path, monkeypatch, case)
    start()
    monkeypatch.setattr(runner, "stopped_by_the_lines", lambda *_: ["a"])
    monkeypatch.setattr(runner, "looked_outcome", lambda *_: said.pop(0))
    _incomplete(start, *HELD, "--looked")
    for _ in range(2):
        start(*HELD, "--looked")
    assert len(calls) == 3 and said == [] and read("looked.jsonl") == [{"id": "a", "yes": True, "reason": "lines_stood"}]


@pytest.mark.parametrize("reasons,answered", [
    (None, True), (["question_review_isolation_unavailable"], True), (["review_unfinished"], True),
    (["question_model_error"], False), (["question_review_isolation_unavailable", "question_model_timeout"], False),
    ([], False)], ids=["answered", "no-review", "review-unfinished", "a-model-failed", "one-of-two", "the-import-failed"])
def test_a_run_of_the_first_models_asks_again_where_one_gave_no_answer(runner, client, tmp_path, monkeypatch, reasons, answered):
    def case():
        if reasons is not None:
            raise runner.Unfinished("code", reasons=reasons)
        return GIVEN, {}, None
    start, read = _started(runner, tmp_path, monkeypatch, case)
    start("--first-only")
    assert [one["id"] for one in read("first.jsonl")] == ["a"] * answered and len(read("failed.jsonl")) == (not answered)
    start("--first-only")
    log = read("starts.jsonl")
    assert sum(one["event"] == "ask" for one in log) == (1 if answered else 2)
    assert {(one["outcome"], one["pass"]) for one in log if one["event"] == "end"} == {("answered" if answered else "no_answer", "first")}


PART = """
import json, os, pathlib, sys, time
sys.path.insert(0, {scripts!r})
import decision_set_run as runner
if "--part" in sys.argv:
    args = runner._arguments()
    runner._end_with(args.part)
    with open({log!r}, "a") as out:
        out.write(json.dumps([args.first, args.last, args.fresh, args.held_out, os.getpid()]) + "\\n")
    time.sleep({wait})
    for at in range(args.first - 1, args.last):
        if at not in {failed}:
            runner._write(pathlib.Path(args.out) / "answers.jsonl", {{"id": str(at)}})
    raise SystemExit({codes}.get(args.first, 0))
runner.main()
"""


def _parts(tmp_path, *more, codes=None, wait=0, cases=7, failed=()):
    import subprocess
    (tmp_path / "out").mkdir(exist_ok=True)
    _set(tmp_path, [str(at) for at in range(cases)])
    if "--held-out" in more:
        more = (*more, "--timeout", "7200", "--start", "cpu")
    script = tmp_path / "part.py"
    script.write_text(PART.format(scripts=str(ROOT / "scripts"), log=str(tmp_path / "log"), wait=wait, codes=codes or {}, failed=list(failed)))
    return subprocess.Popen([sys.executable, str(script), "number", "--set", str(tmp_path / "set"), "--out", str(tmp_path / "out"),
                             "--runtime", "none", *more], stdout=subprocess.PIPE, text=True), lambda: [
        json.loads(line) for line in (tmp_path / "log").read_text().splitlines()] if (tmp_path / "log").exists() else []


def test_a_long_range_is_run_in_parts_each_by_a_process_of_its_own(tmp_path):
    process, seen = _parts(tmp_path, "--fresh", "3", "--held-out", "--first", "2")
    assert process.wait(60) == 0
    assert [entry[:4] for entry in seen()] == [[2, 4, 0, True], [5, 7, 0, True]] and len({entry[4] for entry in seen()}) == 2


@pytest.mark.parametrize("held,code,parts,ends", [(True, 3, 1, 3), (False, 3, 3, 3), (False, 1, 1, 1)],
                         ids=["a-sealed-run-not-to-be-counted", "a-development-run", "a-part-that-broke"])
def test_a_part_that_does_not_end_well_ends_the_run(tmp_path, held, code, parts, ends):
    process, seen = _parts(tmp_path, "--fresh", "3", *(["--held-out"] if held else []), codes={1: code})
    assert process.wait(60) == ends and len(seen()) == parts


def test_the_last_line_speaks_of_the_whole_range_and_a_finished_part_is_not_started_again(tmp_path):
    process, seen = _parts(tmp_path, "--fresh", "3", failed=[1])
    assert "END of all parts; 1 of the whole range not answered" in process.communicate(timeout=60)[0] and len(seen()) == 3
    process, seen = _parts(tmp_path, "--fresh", "3")
    assert "END of all parts; 0 of the whole range" in process.communicate(timeout=60)[0]
    assert [entry[:2] for entry in seen()[3:]] == [[1, 3]]
    process, seen = _parts(tmp_path, "--fresh", "3")  # nothing is open: the last part checks the folder
    assert process.wait(60) == 0 and [entry[:2] for entry in seen()[4:]] == [[7, 7]]


@pytest.mark.parametrize("last,why", [(None, "1 of this range not answered"), ("other", "more than one setting"), ("one", None)])
def test_a_pass_beyond_the_lines_starts_no_part_unless_the_whole_range_is_counted_alike(runner, tmp_path, last, why):
    (tmp_path / "out").mkdir()
    for at in range(7):
        if at < 6 or last:
            runner._write(tmp_path / "out/answers.jsonl", {"id": str(at)})
            runner._write(tmp_path / "out/details.jsonl", {"id": str(at), "run": {"start": last if at == 6 else "one", "range": [at, at]}})
    process, seen = _parts(tmp_path, "--fresh", "3", "--looked", "--held-out", "--start", "cpu")
    said = process.communicate(timeout=60)[0]
    assert len(seen()) == (0 if why else 3) and (process.returncode == 0) == (why is None)
    assert ("END of all parts; 0 of the whole range not looked at" in said) == (why is None)


@pytest.mark.skipif(sys.platform == "win32", reason="asks for a process by a signal")
def test_a_part_does_not_outlive_the_run_that_started_it(tmp_path):
    process, seen = _parts(tmp_path, "--fresh", "3", wait=60)
    deadline = time.monotonic() + 30
    while not (tmp_path / "log").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.2)
    process.kill()
    process.wait(20)
    [part] = seen()
    while time.monotonic() < deadline:
        try:
            os.kill(part[4], 0)
        except OSError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the part still runs")


def test_audit_reconciles_every_original_case_and_attempt(runner, client, tmp_path, monkeypatch):
    """Each edit is applied to the same successful output. Nothing is re-asked to repair inconsistent proof."""
    calls = []

    def case():
        calls.append(1)
        if len(calls) == 1:
            raise _left(runner)
        return GIVEN, {"looks": [{}], "reviews": [{}], "review_path": NO}, GIVEN

    start, read = _started(runner, tmp_path, monkeypatch, case)
    _incomplete(start)
    start()
    out = tmp_path / "out"
    assert runner.uncountable(out) == {}
    assert [item["ids"] for item in read("starts.jsonl") if item["event"] == "run"] == [["a"], ["a"]]
    assert read("failed-details.jsonl")[0]["answer"] == GIVEN
    variants = [
        ("answers", lambda rows: []), ("answers", lambda rows: rows * 2),
        ("answers", lambda rows: [{"id": "a", "column": None}]),
        ("answers", lambda rows: [{**rows[0], "id": "other"}]),
        ("answers", lambda rows: [{**rows[0], "routes": [[["one.csv", 2], []]]}]),
        ("details", lambda rows: []), ("details", lambda rows: rows * 2),
        ("details", lambda rows: [{**rows[0], "start": {"backend": "vulkan"}}]),
        ("details", lambda rows: [{**rows[0], "start_as_expected": False}]),
        ("details", lambda rows: [{**rows[0], "review_path": {**NO, "accepts": True}}]),
        ("reviewed", lambda rows: []), ("reviewed", lambda rows: rows * 2),
        ("reviewed", lambda rows: [{**rows[0], "id": "other"}]),
        ("reviewed", lambda rows: [{**rows[0], "routes": [[["one.csv", 2], []]]}]),
        ("starts", lambda rows: []), ("starts", lambda rows: rows[:-1]), ("starts", lambda rows: rows + rows[-1:]),
        ("starts", lambda rows: rows[0:1] + rows[2:]),
        ("starts", lambda rows: [{**row, "answer": None} if row.get("outcome") == "unread" else row for row in rows]),
        ("starts", lambda rows: [{**row, "ids": ["a", "unanswered"]} if row["event"] == "run" else row for row in rows]),
        ("failed", lambda rows: []), ("failed-details", lambda rows: []),
        ("failed-details", lambda rows: [{**rows[0], "answer": None}]),
    ]
    for stem, change in variants:
        path = out / (stem + ".jsonl")
        baseline = path.read_bytes()
        path.write_text("".join(json.dumps(row) + "\n" for row in change(read(path.name))))
        assert runner.uncountable(out), stem
        path.write_bytes(baseline)
    assert runner.uncountable(out) == {}
    runner._write(out / "dropped.jsonl", {"id": "a", **GIVEN})
    assert runner.uncountable(out)
    _incomplete(start)
    assert len(calls) == 2


def test_a_partial_range_never_shrinks_the_whole_roster(runner, client, tmp_path, monkeypatch):
    start, read = _started(runner, tmp_path, monkeypatch, lambda: (GIVEN, {"review_path": BROKEN}, None))
    _set(tmp_path, ("a", "b", "c"))
    start(*HELD, "--first", "2", "--last", "2")
    out = tmp_path / "out"
    assert [row["id"] for row in read("answers.jsonl")] == ["b"]
    assert read("starts.jsonl")[0]["ids"] == ["a", "b", "c"]
    assert "missing_answer" in runner.uncountable(out)
    start()
    assert [row["id"] for row in read("answers.jsonl")] == ["b", "a", "c"]
    assert runner.uncountable(out) == {}


def test_a_single_earlier_yes_survives_a_later_no_and_the_look_summary_is_checked(runner, client, tmp_path, monkeypatch):
    calls = []

    def case():
        calls.append(1)
        if len(calls) == 1:
            return {**GIVEN, "path": "first"}, {"looks": [], "reviews": []}, None
        if len(calls) == 2:
            raise _left(runner)
        return GIVEN, {"review_path": NO}, GIVEN

    start, read = _started(runner, tmp_path, monkeypatch, case)
    start()
    monkeypatch.setattr(runner, "stopped_by_the_lines", lambda *_: ["a"])
    monkeypatch.setattr(runner.Recorder, "gates", property(lambda _self:
                        [[True, None], [False, "review_disagree"]] if len(calls) == 2 else [[False, "review_disagree"]]))
    monkeypatch.setattr(runner, "looked_outcome", lambda error, *_:
                        (None, "unread", False) if error else (False, "review_disagree", False))
    _incomplete(start, *HELD, "--looked")
    out = tmp_path / "out"
    assert "missing_look" in runner.uncountable(out)
    start(*HELD, "--looked")
    assert read("looked.jsonl") == [{"id": "a", "yes": False, "reason": "review_disagree", "any_yes": True}]
    assert runner.uncountable(out) == {}
    assert read("looked-details.jsonl")[0]["gates"][0] == [True, None]
    # Dropping either the first detail or the keeper's warning must block a superficially clean last answer.
    for name, rows in (("looked-details.jsonl", read("looked-details.jsonl")[1:]),
                       ("looked.jsonl", [{"id": "a", "yes": False, "reason": "review_disagree"}])):
        before = (out / name).read_bytes()
        (out / name).write_text("".join(json.dumps(row) + "\n" for row in rows))
        assert runner.uncountable(out)
        (out / name).write_bytes(before)
    assert len(calls) == 3


def test_a_cut_answer_preserves_the_interrupted_review_and_does_not_hide_later_corruption(runner, client, tmp_path, monkeypatch):
    start, read = _started(runner, tmp_path, monkeypatch, lambda: (GIVEN, {"review_path": NO}, GIVEN))
    write = runner._write
    fragment = b'{"id": "a", "asked": tr'

    def cut(path, entry):
        if path.name == "answers.jsonl":
            with path.open("ab") as output:
                output.write(fragment)
            raise KeyboardInterrupt
        write(path, entry)

    monkeypatch.setattr(runner, "_write", cut)
    with pytest.raises(KeyboardInterrupt):
        start()
    monkeypatch.setattr(runner, "_write", write)
    start()
    out = tmp_path / "out"
    assert read("dropped.jsonl") == read("reviewed.jsonl") == [{"id": "a", **GIVEN}]
    assert [entry["attempt"] for entry in read("details.jsonl")] == [1, 2]
    assert (out / "answers.jsonl").read_bytes().startswith(fragment + b"\n")
    assert (out / "answers.jsonl.cut-1").read_bytes() == fragment
    assert runner.uncountable(out) == {}
    (out / "answers.jsonl.cut-1").write_bytes(fragment[:-1])
    assert runner.uncountable(out)
    (out / "answers.jsonl.cut-1").write_bytes(fragment)
    with (out / "answers.jsonl").open("ab") as output:
        output.write(fragment + b"\n")
    _incomplete(start)
    assert runner.uncountable(out)
    assert len(read("details.jsonl")) == 2


def test_development_options_remain_available_in_practice(runner, client, tmp_path, monkeypatch):
    start, read = _started(runner, tmp_path, monkeypatch, lambda: (GIVEN, {"review_path": BROKEN}, None))
    _incomplete(start, "--device", "synthetic", "--split", "--timeout", "23")
    [detail] = read("details.jsonl")
    assert detail["run"]["development_device"] == "synthetic" and detail["run"]["development_split"]
    assert detail["run"]["timeout"] == 23 and not detail["run"]["held_out"]
    assert read("answers.jsonl") == [{"id": "a", **GIVEN}]
    problems = runner.uncountable(tmp_path / "out")
    assert problems["not_held_out"] == problems["wrong_timeout"] == problems["development_start"] == ["a"]


@pytest.mark.parametrize("looked", [False, True])
def test_a_cut_after_failure_details_cannot_grant_a_third_unread_retry(runner, client, tmp_path, monkeypatch, looked):
    calls = []

    def case():
        if looked and not calls:
            calls.append("counted")
            return {**GIVEN, "path": "first"}, {"looks": [], "reviews": []}, None
        calls.append("unread")
        raise _left(runner)

    start, read = _started(runner, tmp_path, monkeypatch, case)
    if looked:
        start()
        monkeypatch.setattr(runner, "stopped_by_the_lines", lambda *_: ["a"])
    flags = (*HELD, "--looked") if looked else HELD
    end = runner.Log.end
    monkeypatch.setattr(runner.Log, "end", lambda *_args, **_kw: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        start(*flags)
    monkeypatch.setattr(runner.Log, "end", end)
    _incomplete(start, *flags)
    start(*flags)
    start(*flags)
    assert calls.count("unread") == 3
    assert [row["outcome"] for row in read("starts.jsonl") if row["event"] == "end" and row["unread"]] == [
        "unread", "unread", "answered"]
    assert runner.uncountable(tmp_path / "out") == {}


def test_a_cut_after_the_final_look_details_needs_only_the_summary(runner, client, tmp_path, monkeypatch):
    calls = []

    def case():
        calls.append(1)
        return {**GIVEN, "path": "first"}, {"looks": [], "reviews": []}, None

    start, read = _started(runner, tmp_path, monkeypatch, case)
    start()
    monkeypatch.setattr(runner, "stopped_by_the_lines", lambda *_: ["a"])
    monkeypatch.setattr(runner.Recorder, "gates", property(lambda _self: [[True, None]]))
    monkeypatch.setattr(runner, "looked_outcome", lambda *_: (True, "lines_stood", False))
    write = runner._write

    def cut(path, entry):
        if path.name == "looked.jsonl":
            raise KeyboardInterrupt
        write(path, entry)

    monkeypatch.setattr(runner, "_write", cut)
    with pytest.raises(KeyboardInterrupt):
        start(*HELD, "--looked")
    assert read("looked.jsonl") == []
    monkeypatch.setattr(runner, "_write", write)
    start(*HELD, "--looked")
    assert read("looked.jsonl") == [{"id": "a", "yes": True, "reason": "lines_stood", "any_yes": True}]
    assert len(calls) == 2 and runner.uncountable(tmp_path / "out") == {}
