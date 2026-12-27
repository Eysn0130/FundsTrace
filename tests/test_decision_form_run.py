"""The development run of the number question's headings, with stand-ins for all three models. Synthetic only."""
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from app import number_proof
from app.services.decisions import number_question
from app.services.desktop_model_trial import Stated
from test_number_question import A, B, C, N, SHOP, _book, _look, _reviewer, local  # noqa: F401
from test_product_card_queue import calibrate

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
# A question folder to rehearse before it goes to the real models, and which of its questions ("0:20"): one case after
# the other in one database becomes slow, so a large folder is rehearsed in parts.
FOLDER, PART = os.environ.get("FORM_QUESTIONS"), os.environ.get("FORM_PART", ":").split(":")


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    for name in ("decision_set_run", "decision_set_number", "decision_form_run"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    spec = importlib.util.spec_from_file_location("decision_form_run", SCRIPTS / "decision_form_run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _questions(folder):
    if FOLDER:
        return Path(FOLDER), [json.loads(line) for line in (Path(FOLDER) / "questions.jsonl").open()][slice(*(int(at) if at else None for at in PART))]
    one = _book(A, 1000, ("08:00:00", SHOP, "进", 1), ("09:00:00", SHOP, "进", 300), ("10:00:00", N, "出", 300), ("18:00:00", SHOP, "进", 2))
    two = _book(B, 2000, ("08:00:00", SHOP, "进", 1), ("10:00:02", A, "进", 300), ("11:00:00", C, "出", 300), ("18:00:00", SHOP, "进", 2),
                extra=[("账户状态", ""), ("主卡号码", N), ("开户网点", "")])
    at = folder / "cases/h0"
    at.mkdir(parents=True)
    (at / "one.csv").write_bytes(one)
    (at / "two.csv").write_bytes(two)
    return folder, [{"id": "h0", "files": ["one.csv", "two.csv"], "books": [A, B], "credits": []}]


def test_every_heading_gets_both_first_models_a_look_and_the_two_answers_twice(client, local, monkeypatch, tmp_path, runner):  # noqa: F811
    folder, questions = _questions(tmp_path)
    runtime = local()
    calibrate(monkeypatch, runtime, "pair", number_question.CLAIM, number_question.WITNESSED, number_question.questions()[0])
    if FOLDER:
        monkeypatch.setattr(runner, "PLACES", True)
        monkeypatch.setattr(number_proof, "_witnessed", number_proof._witnessed)  # Put back after the test.
    # Both first models are sure of another meaning: the review is asked all the same.
    runtime.single_choice = lambda tag, material, question, options: Stated("OTHER", .97, {"OWN": .01, "FORMER": .01, "OTHER": .97, "NOT": .01})
    # What the real runtime keeps of an exchange, from which the runner reads every option's probability.
    said = {"answers": {"choice": {"choice": "OTHER", "probabilities": {"OWN": .01, "FORMER": .01, "OTHER": .97, "NOT": .01}}}}
    runtime._first_review = SimpleNamespace(pair=SimpleNamespace(responses={"d1-2b": said, "d3-nano": said}))
    seen, failed = _reviewer(runtime, *[(_look("OWN"), ("OWN",) * 4) for _ in questions]), []
    monkeypatch.setattr(client.app.state, "model_runtime", runtime, raising=False)
    with runner.Recorder() as recorder:
        for question in questions:
            before = len(seen)
            try:
                answer, details, _ = runner.number(client, client.app, question, folder / "cases" / question["id"], recorder, 60)
                assert answer == {"asked": True} and len(details["looks"]) == len(details["blind"]) == len(details["reviews"]) == 1
                assert details["blind"][0]["table"] and details["reviews"][0]["table"] and details["reviews"][0]["received"]
                shown = seen[before + 1]
                assert "这张表的全部表头" in shown and len(seen) - before == 5
            except Exception as error:
                if not FOLDER:
                    raise
                failed.append((question["id"], repr(error)[:40]))
    assert not failed, f"{len(failed)} of {len(questions)}: {failed[:12]}"


def test_below_the_sealed_lines_the_review_is_not_asked(client, local, monkeypatch, tmp_path, runner):  # noqa: F811
    folder, [question] = _questions(tmp_path) if not FOLDER else pytest.skip("a rehearsal")
    runtime = local()
    calibrate(monkeypatch, runtime, "pair", number_question.CLAIM, number_question.WITNESSED, number_question.questions()[0])
    monkeypatch.setattr(runner, "LINES", True)
    for own, reviews in ((.69, 0), (.71, 1)):  # The line of D3-nano one allowance lower is .69998.
        stated = {"OWN": own, "FORMER": .01, "OTHER": .1, "NOT": .1}
        runtime.single_choice = lambda tag, material, question, options: Stated("OWN", own, stated)
        said = {"answers": {"choice": {"choice": "OWN", "probabilities": stated}}}
        runtime._first_review = SimpleNamespace(pair=SimpleNamespace(responses={"d1-2b": said, "d3-nano": said}))
        seen = _reviewer(runtime, (_look("OWN"), ("OWN",) * 4))
        monkeypatch.setattr(client.app.state, "model_runtime", runtime, raising=False)
        with runner.Recorder() as recorder:
            answer, details, _ = runner.number(client, client.app, question, folder / "cases" / question["id"], recorder, 60)
        assert answer == {"asked": True} and len(details["first"]) == 2
        assert [len(details[kept]) for kept in ("looks", "blind", "reviews")] == [reviews] * 3 and bool(seen) == bool(reviews)


def _run(client, monkeypatch, runner, runtime, folder, question):
    monkeypatch.setattr(client.app.state, "model_runtime", runtime, raising=False)
    with runner.Recorder() as recorder:
        return runner.number(client, client.app, question, folder / "cases" / question["id"], recorder, 60)


def test_only_what_the_program_itself_did_not_ask_is_not_asked(client, local, monkeypatch, tmp_path, runner):  # noqa: F811
    folder, [question] = _questions(tmp_path) if not FOLDER else pytest.skip("a rehearsal")
    runtime = local()
    calibrate(monkeypatch, runtime, "pair", number_question.CLAIM, number_question.WITNESSED, number_question.questions()[0])

    # A first model that fails in its first order: no reading, and still no "not asked".
    def gone(*_):
        raise TimeoutError
    runtime.single_choice = gone
    with pytest.raises(runner.frame.Unfinished, match="question_"):
        _run(client, monkeypatch, runner, runtime, folder, question)
    # A question the queue never took up.
    stated = {"OWN": .01, "FORMER": .01, "OTHER": .97, "NOT": .01}
    runtime.single_choice = lambda *_: Stated("OTHER", .97, stated)
    said = {"answers": {"choice": {"choice": "OTHER", "probabilities": stated}}}
    runtime._first_review = SimpleNamespace(pair=SimpleNamespace(responses={"d1-2b": said, "d3-nano": said}))
    monkeypatch.setattr(runner, "LINES", True)
    with monkeypatch.context() as away:
        away.setattr(number_question, "pending", lambda _case: ["number:never"])
        with pytest.raises(runner.frame.Unfinished, match="question_not_put"):
            _run(client, monkeypatch, runner, runtime, folder, question)
    # A heading the word list refuses: the program's own reason stands in the details.
    two = (folder / "cases/h0/two.csv").read_bytes()
    (folder / "cases/h0/two.csv").write_bytes(two.replace("主卡号码".encode(), "卡序号".encode()))
    answer, details, _ = _run(client, monkeypatch, runner, runtime, folder, question)
    assert answer == {"asked": False} and not details["first"] and details["attempts"] == [["undecided", number_question.OTHER]]
    assert (details["review"], details["places"]) == ("lines", "asked")


def test_a_look_whose_tool_failed_is_no_answer(client, local, monkeypatch, tmp_path, runner):  # noqa: F811
    folder, [question] = _questions(tmp_path) if not FOLDER else pytest.skip("a rehearsal")
    runtime = local()
    calibrate(monkeypatch, runtime, "pair", number_question.CLAIM, number_question.WITNESSED, number_question.questions()[0])
    stated = {"OWN": .97, "FORMER": .01, "OTHER": .001, "NOT": .01}
    runtime.single_choice = lambda *_: Stated("OWN", .97, stated)
    said = {"answers": {"choice": {"choice": "OWN", "probabilities": stated}}}
    runtime._first_review = SimpleNamespace(pair=SimpleNamespace(responses={"d1-2b": said, "d3-nano": said}))
    _reviewer(runtime, (_look("OWN"), ("OWN",) * 4))
    look = number_question.heading_meaning.look

    def failed(*args, **more):
        found = look(*args, **more)
        broken = number_question.investigate.AgentResult(None, "investigation_tool_failed", stage="tool")
        return found._replace(answer=None, reason=broken.reason, result=broken)
    monkeypatch.setattr(number_question.heading_meaning, "look", failed)
    with pytest.raises(runner.frame.Unfinished, match="investigation_tool_failed"):
        _run(client, monkeypatch, runner, runtime, folder, question)
