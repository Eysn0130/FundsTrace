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
