"""The way of an answer about a column, from the judges to a kept record without effect (2026-12-29)."""
from decimal import Decimal
import json

import pytest

from app.services.decisions import column_dry_run as dry
from app.services.desktop_model_trial import Choice

MEANING = {"OTHER": "OTHER", "BOOK": "BOOK"}
ROWS = [(1, "A", Decimal("10"), "out"), (1, "B", Decimal("20"), "out")]
STATEMENTS, WHOLE = {"A": [(1, "X", Decimal("10"), "in")]}, {("A", 1)}


def first(forward="OTHER", backward=None, *, second=None, sure=0.95):
    return {"forward": {"d1-2b": Choice(forward, sure), "d3-nano": Choice(second or forward, sure)},
            "backward": {"d1-2b": Choice(backward or forward, sure), "d3-nano": Choice(backward or forward, sure)}}


def both(choice):
    return {"forward": choice, "backward": choice}


def settled(answers, review=None, **options):
    return dry.settle(ROWS, STATEMENTS, WHOLE, answers, review, meaning=MEANING, **options)


@pytest.mark.parametrize("answers,review,expected", [
    (first(), None, ("OTHER", None, "judges")),
    (first(), both("OTHER"), ("OTHER", None, "judges")),
    (first(second="BOOK"), both("OTHER"), ("OTHER", None, "review")),
    (first("THIRD"), None, ("THIRD", None, "judges")),
    (first("OPEN"), None, (None, "first_abstained", None)),
    (first(second="BOOK"), None, (None, "first_disagree", None)),
    (first("OTHER", "BOOK"), None, (None, "orders_disagree", None)),
    (first(sure=0.5), None, (None, "confidence_below_gate", None)),
    (first(sure=None), both("OTHER"), (None, "confidence_invalid", None)),
    (first(), both("BOOK"), (None, "review_disagree", None)),
    (first(), both("OPEN"), (None, "review_abstained", None)),
    (first(), {"forward": "OTHER", "backward": "BOOK"}, (None, "review_orders_disagree", None)),
    (first(), {"forward": "OTHER"}, (None, "review_invalid", None)),
])
def test_the_judges_and_the_review_name_the_column(answers, review, expected):
    assert settled(answers, review)[:3] == expected


def test_the_answer_settles_only_the_rows_it_can_join():
    assert [row.state for row in settled(first()).rows] == ["joined", "no_whole_statement"]
    assert [row.state for row in settled(first("BOOK")).rows] == ["other_way", "no_whole_statement"]
    assert settled(first("THIRD")).rows == [] == settled(first("OPEN")).rows


def test_a_record_counts_every_row_and_holds_no_original_and_no_effect(tmp_path):
    kept = dry.record("问题", ROWS, len(ROWS), settled(first()))
    assert kept["states"] == {"joined": 1, "no_whole_statement": 1} and kept["rows"] == 2
    dry.keep(tmp_path / "kept.jsonl", kept)
    text = (tmp_path / "kept.jsonl").read_text(encoding="utf-8")
    assert json.loads(text) == kept and kept["effective"] is False and "问题" not in text and "Decimal" not in text
    with pytest.raises(ValueError):
        dry.keep(tmp_path / "kept.jsonl", {**kept, "effective": True})


def test_one_order_alone_is_refused():
    with pytest.raises(ValueError):
        settled({"forward": first()["forward"]})
