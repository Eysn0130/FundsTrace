"""The report of what the review adds: every case counted once in every layer. Synthetic run files only."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/review_contribution.py"


@pytest.fixture(scope="module")
def counted():
    spec = importlib.util.spec_from_file_location("review_contribution", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def detail(first, second, look=None, answers=(), reason=None, column=4, other=None):
    return {"readings": [[{"readings": {"d1-2b": [first], "d3-nano": [second]}}]],
            "looks": [{"answer": look, "seconds": 20}] if look else [],
            "reviews": [{"forward": answers[0], "backward": answers[1], "seconds": 10}] if answers else [],
            "attempts": [{"position": f"c{column}", "reason": reason, "counts": {"party_question": 1}},
                         *([{"position": "c3", "reason": other, "counts": {}}] if other else [])]}


CASES = {
    # truth, the program's column, details, the looked line: change, stopped, grade of judges, review and whole
    "both right": (4, 4, detail("PARTY", "PARTY", "PARTY", ("PARTY", "PARTY")), None, "unchanged", None, "right", "right", "right"),
    "recovered": (4, None, detail("PARTY", "THIRD"), {"yes": True}, "corrected", None, "open", "right", "open"),
    "vetoed rightly": (None, None, detail("PARTY", "PARTY", "THIRD"), None, "corrected", None, "wrong", "right", "right"),
    "vetoed wrongly": (4, None, detail("PARTY", "PARTY", "THIRD"), None, "worsened", None, "right", "wrong", "open"),
    "split by the order": (4, None, detail("PARTY", "PARTY", "PARTY", ("PARTY", "THIRD")), None, "worsened", None, "right", "open", "open"),
    "agreed with a wrong yes": (None, 4, detail("PARTY", "PARTY", "PARTY", ("PARTY", "PARTY")), None, "unchanged", None, "wrong", "wrong", "wrong"),
    "a right yes refused": (4, None, detail("PARTY", "PARTY", "PARTY", reason="review_citation_invalid"), None, "unchanged",
                            ("right_yes", "review_citation_invalid"), "right", "right", "open"),
    "a wrong yes refused": (None, None, detail("PARTY", "PARTY", reason="review_evidence_against"), None, "not_asked",
                            ("wrong_yes", "review_evidence_against"), "wrong", "open", "right"),
    # Another column of the table was refused: not this question's refusal.
    "another column refused": (4, 4, detail("PARTY", "PARTY", "PARTY", ("PARTY", "PARTY"), other="review_evidence_against"), None,
                               "unchanged", None, "right", "right", "right"),
    # The question was put about the wrong column: a yes is wrong, a no leaves the right one undecided.
    "a yes for the wrong column": (6, 4, detail("PARTY", "PARTY", "PARTY", ("PARTY", "PARTY")), None, "unchanged", None, "wrong", "wrong", "wrong"),
    "a no for the wrong column": (6, None, detail("THIRD", "THIRD", "THIRD"), None, "unchanged", None, "open", "open", "open"),
    "never answered": (4, None, None, None, "not_asked", None, "open", "open", "open"),
}


@pytest.mark.parametrize("name", CASES)
def test_one_case_by_layer(counted, name):
    truth, column, details, looked, change, stopped, judges, review, whole = CASES[name]
    answer = None if details is None else {"column": column}
    grades, changed, halted = counted.case(truth, answer, details, looked, "PARTY")
    assert (changed, halted, grades["judges"], grades["review"], grades["whole"]) == (change, stopped, judges, review, whole)


def test_every_layer_counts_every_case(counted):
    truths = {name: case[0] for name, case in CASES.items()}
    found, ids = counted.report(truths, {n: {"column": c[1]} for n, c in CASES.items() if c[2]}, {n: c[2] for n, c in CASES.items() if c[2]},
                                {n: c[3] for n, c in CASES.items() if c[3]}, "PARTY")
    assert found["cases"] == len(CASES) == sum(found["review_changes"].values()) and found["true"] == 9
    assert all(sum(layer.values()) == len(CASES) for layer in found["layers"].values())
    assert found["asked_without_mark"] == 0
    assert ids["whole_wrong"] == ["agreed with a wrong yes", "a yes for the wrong column"]
    assert found["program_stops"] == {"program_stopped_right_yes_review_citation_invalid": 1, "program_stopped_wrong_yes_review_evidence_against": 1}
    assert counted.seconds({n: c[2] for n, c in CASES.items() if c[2]}) == {"reviews": 9, "median": 30, "longest": 30}


def test_the_last_review_counts_where_an_earlier_one_did_not_end(counted):
    details = detail("PARTY", "PARTY", "PARTY", ("PARTY", "PARTY"))
    details["looks"].insert(0, None)
    assert counted.case(4, {"column": 4}, details, None)[0]["review"] == "right"
