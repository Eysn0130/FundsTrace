"""The set runner's number part answers by original places. Synthetic only, no model process."""
import pytest

from app.services.decisions import calibration, claims, heading_meaning, number_question
from scripts import decision_set_number, decision_set_run
from test_number_question import A, B, C, D, N, SHOP, _BAD, _NO, _YES, _book, _models, _reviewer, local  # noqa: F401


def _files(heading):
    # Every book is empty before its receipt: the equal payment is the receipt's by the balances too.
    return {"one.csv": _book(A, 1, ("08:00:00", SHOP, "出", 1), ("09:00:00", SHOP, "进", 300), ("10:00:00", N, "出", 300), ("18:00:00", SHOP, "进", 2)),
            "two.csv": _book(B, 1, ("08:00:00", SHOP, "出", 1), ("10:00:02", A, "进", 300), ("11:00:00", C, "出", 300), ("18:00:00", SHOP, "进", 2),
                             extra=[(heading, N)]),
            "three.csv": _book(C, 1, ("08:00:00", SHOP, "出", 1), ("11:00:02", B, "进", 300), ("12:00:00", D, "出", 300), ("18:00:00", SHOP, "进", 2))}


CASE = {"id": "s1", "files": ["one.csv", "two.csv", "three.csv"], "books": [A, B, C], "credits": [["one.csv", 3], ["two.csv", 3]]}


@pytest.mark.parametrize("heading,own", [("本户卡片", True), ("主卡号码", False)], ids=["settled", "another's"])
def test_a_case_is_answered_by_its_original_places(client, make_case, local, monkeypatch, heading, own):  # noqa: F811
    """What the program settles itself is told from a model's answer: a sealed run counts no model's yes there."""
    _models(local, monkeypatch, {"主卡号码": "OTHER"})
    monkeypatch.setattr(calibration, "ENTRIES", ())  # the shipped table: the run brings its own entry
    got = decision_set_number.answer(client, make_case("SYN set"), CASE, _files(heading), timeout=120)
    [attempt] = got.pop("attempts")
    assert attempt["outcome"] == ("adopted" if own else "undecided")
    assert got == {"id": "s1", "asked": not own, "path": None if own else "first", "settled": own, "earlier": [], "joined": [[["one.csv", 4], ["two.csv", 3]]] if own else [],
                   "routes": [[["one.csv", 3], [["one.csv", 4]] if own else []], [["two.csv", 3], [["two.csv", 4]]]], "reviewed": None, "review_path": None}


def _held_out(client, make_case, local, monkeypatch, said):  # noqa: F811
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.8)
    _reviewer(runtime, said)
    got = decision_set_number.answer(client, make_case("SYN set"), CASE, _files("主卡号码"), timeout=120)
    whole = {"joined": [[["one.csv", 4], ["two.csv", 3]]], "routes": [[["one.csv", 3], [["one.csv", 4]]], [["two.csv", 3], [["two.csv", 4]]]]}
    # The first models' agreement writes nothing: only the review's yes joins.
    given = whole if said is _YES else {"joined": [], "routes": [[["one.csv", 3], []], whole["routes"][1]]}
    assert {name: got[name] for name in ("asked", "path", *whole)} == {"asked": True, "path": "review", **given}
    return got["reviewed"], got["review_path"], whole


def test_a_held_out_run_also_says_what_the_review_alone_gives(client, make_case, local, monkeypatch):  # noqa: F811
    reviewed, path, whole = _held_out(client, make_case, local, monkeypatch, _YES)
    assert reviewed == whole and path == {"accepts": True, "reasons": [], "said_no": False}


def test_the_reviews_own_no_is_a_refusal(client, make_case, local, monkeypatch):  # noqa: F811
    reviewed, path, whole = _held_out(client, make_case, local, monkeypatch, _NO)
    assert reviewed == {"joined": [], "routes": [[["one.csv", 3], []], whole["routes"][1]]}
    assert path == {"accepts": False, "reasons": ["review_disagree"], "said_no": True}
    assert decision_set_number.SAID_NO == decision_set_run.REVIEW_SAID_NO


def test_a_malformed_reply_is_no_refusal(client, make_case, local, monkeypatch):  # noqa: F811
    reviewed, path, _ = _held_out(client, make_case, local, monkeypatch, _BAD)
    assert reviewed is None and path == {"accepts": False, "reasons": ["investigation_reply_invalid"], "said_no": False}


def test_a_yes_that_only_the_proof_stopped_is_no_refusal(client, make_case, local, monkeypatch):  # noqa: F811
    """The proof is gone once the review has answered: the review said yes, so it refused nothing."""
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.6)
    _reviewer(runtime, _YES)
    answers, verified, said = heading_meaning.ask_review, number_question._verified, []

    def answered(*args, **kwargs):
        said.append(True)
        return answers(*args, **kwargs)
    monkeypatch.setattr(heading_meaning, "ask_review", answered)
    monkeypatch.setattr(number_question, "_verified", lambda *args: (
        (claims.Verified("insufficient", claim=number_question.CLAIM, reason="proof_failed"), None) if said else verified(*args)))
    got = decision_set_number.answer(client, make_case("SYN set"), CASE, _files("主卡号码"), timeout=120)
    assert said and got["joined"] == [] and got["reviewed"] is None
    assert got["review_path"] == {"accepts": False, "reasons": ["proof_failed"], "said_no": False}


def test_a_case_without_a_place_asks_no_model_and_an_unfinished_one_has_no_answer(client, make_case, local, monkeypatch):  # noqa: F811
    runtime, asked = _models(local, monkeypatch, {"主卡号码": "OWN"})
    got = decision_set_number.answer(client, make_case("SYN set"), CASE, _files("原卡号"), timeout=120)
    assert (got["asked"], got["path"], got["joined"], asked) == (False, None, [], [])

    def broken(*_):
        raise RuntimeError("synthetic")
    runtime.single_choice = broken
    with pytest.raises(decision_set_number.Unfinished, match="^question"):
        decision_set_number.answer(client, make_case("SYN set two"), CASE, _files("主卡号码"), timeout=120)


def test_a_review_over_its_budget_is_an_answer_without_one_of_the_review(client, make_case, local, monkeypatch):  # noqa: F811
    """On the same input it would be over it again: the case is answered, and is no refusal."""
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.8)
    _reviewer(runtime, _YES)
    asked = heading_meaning.ask_review
    monkeypatch.setattr(heading_meaning, "ask_review", lambda *args, **kwargs: asked(*args, **kwargs)._replace(
        forward=None, backward=None, failure="input_over_budget"))
    got = decision_set_number.answer(client, make_case("SYN set"), CASE, _files("主卡号码"), timeout=120)
    assert got["asked"] and got["joined"] == [] and got["reviewed"] is None and [one["outcome"] for one in got["attempts"]] == ["over_budget"]
    assert got["review_path"] == {"accepts": False, "reasons": ["input_over_budget"], "said_no": False}


def test_a_yes_the_write_refuses_is_no_line_of_the_review(client, make_case, local, monkeypatch):  # noqa: F811
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.8)
    _reviewer(runtime, _YES)
    monkeypatch.setattr(number_question.number_proof, "confirm", lambda *_, **__: number_question.number_proof.Answer(False, "proof_failed"))
    got = decision_set_number.answer(client, make_case("SYN set"), CASE, _files("主卡号码"), timeout=120)
    assert got["joined"] == [] and got["reviewed"] is None and not got["review_path"]["accepts"] and not got["review_path"]["said_no"]


def _tool_fails(monkeypatch):
    look = heading_meaning.look
    monkeypatch.setattr(heading_meaning, "look", lambda *args, **kwargs: (
        lambda found: found._replace(result=found.result._replace(unread=True)))(look(*args, **kwargs)))


def test_a_review_a_tool_could_not_serve_says_so_and_what_the_program_gave(client, make_case, local, monkeypatch):  # noqa: F811
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.8)
    _reviewer(runtime, _NO)
    _tool_fails(monkeypatch)
    with pytest.raises(decision_set_number.Unfinished, match="^question_investigation_tool_failed$") as ended:
        decision_set_number.answer(client, make_case("SYN set"), CASE, _files("主卡号码"), timeout=120)
    assert ended.value.unread and ended.value.found["joined"] == [] and ended.value.found["path"] == "review"
    assert ended.value.found["review_path"] == {"accepts": False, "reasons": ["investigation_tool_failed"], "said_no": False}


def test_a_yes_after_a_tool_failed_is_an_answer(client, make_case, local, monkeypatch):  # noqa: F811
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.8)
    _reviewer(runtime, _YES)
    _tool_fails(monkeypatch)
    got = decision_set_number.answer(client, make_case("SYN set"), CASE, _files("主卡号码"), timeout=120)
    assert got["joined"] and got["review_path"]["accepts"]
