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
