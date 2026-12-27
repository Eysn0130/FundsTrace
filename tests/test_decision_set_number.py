"""The set runner's number part answers by original places. Synthetic only, no model process."""
import pytest

from app.services.decisions import calibration, heading_meaning
from scripts import decision_set_number
from test_number_question import A, B, C, D, N, SHOP, _book, _look, _models, _reviewer, local  # noqa: F401


def _files(heading):
    return {"one.csv": _book(A, 1000, ("08:00:00", SHOP, "进", 1), ("09:00:00", SHOP, "进", 300), ("10:00:00", N, "出", 300), ("18:00:00", SHOP, "进", 2)),
            "two.csv": _book(B, 2000, ("08:00:00", SHOP, "进", 1), ("10:00:02", A, "进", 300), ("11:00:00", C, "出", 300), ("18:00:00", SHOP, "进", 2),
                             extra=[(heading, N)]),
            "three.csv": _book(C, 3000, ("08:00:00", SHOP, "进", 1), ("11:00:02", B, "进", 300), ("12:00:00", D, "出", 300), ("18:00:00", SHOP, "进", 2))}


CASE = {"id": "s1", "files": ["one.csv", "two.csv", "three.csv"], "books": [A, B, C], "credits": [["one.csv", 3], ["two.csv", 3]]}


@pytest.mark.parametrize("meaning", ["OWN", "OTHER"])
def test_a_case_is_answered_by_its_original_places(client, make_case, local, monkeypatch, meaning):  # noqa: F811
    _models(local, monkeypatch, {"本户卡片": meaning})
    monkeypatch.setattr(calibration, "ENTRIES", ())  # the shipped table: the run brings its own entry
    got = decision_set_number.answer(client, make_case("SYN set"), CASE, _files("本户卡片"), timeout=120)
    own = meaning == "OWN"
    [attempt] = got.pop("attempts")
    assert attempt["outcome"] == ("adopted" if own else "undecided")
    assert got == {"id": "s1", "asked": True, "path": "first", "joined": [[["one.csv", 4], ["two.csv", 3]]] if own else [],
                   "routes": [[["one.csv", 3], [["one.csv", 4]] if own else []], [["two.csv", 3], [["two.csv", 4]]]], "reviewed": None}


@pytest.mark.parametrize("meaning", ["OWN", "OTHER"])
def test_a_held_out_run_also_says_what_the_review_alone_gives(client, make_case, local, monkeypatch, meaning):  # noqa: F811
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    runtime, _ = _models(local, monkeypatch, {"本户卡片": "OWN"}, sure=.8)
    _reviewer(runtime, (_look(meaning), (meaning, meaning) if meaning == "OWN" else ()))
    got = decision_set_number.answer(client, make_case("SYN set"), CASE, _files("本户卡片"), timeout=120)
    whole = {"joined": [[["one.csv", 4], ["two.csv", 3]]], "routes": [[["one.csv", 3], [["one.csv", 4]]], [["two.csv", 3], [["two.csv", 4]]]]}
    assert {name: got[name] for name in ("asked", "path", *whole)} == {"asked": True, "path": "review", **whole}
    assert got["reviewed"] == (whole if meaning == "OWN" else {"joined": [], "routes": [[["one.csv", 3], []], whole["routes"][1]]})


def test_a_case_without_a_place_asks_no_model_and_an_unfinished_one_has_no_answer(client, make_case, local, monkeypatch):  # noqa: F811
    runtime, asked = _models(local, monkeypatch, {"本户卡片": "OWN"})
    got = decision_set_number.answer(client, make_case("SYN set"), CASE, _files("原卡号"), timeout=120)
    assert (got["asked"], got["path"], got["joined"], asked) == (False, None, [], [])

    def broken(*_):
        raise RuntimeError("synthetic")
    runtime.single_choice = broken
    with pytest.raises(decision_set_number.Unfinished, match="^question"):
        decision_set_number.answer(client, make_case("SYN set two"), CASE, _files("本户卡片"), timeout=120)
