"""The way of an answer about a column, from the judges to a kept record without effect (2026-12-29)."""
from collections import Counter
import json

import pytest

from app.services.decisions import column_dry_run as dry
from app.services.decisions.column_facts import AGAINST, BOOK, NOTHING, OTHER, PROVED, SUPPORTED, Finding
from app.services.desktop_model_trial import Choice

MEANING = {"OTHER": OTHER, "BOOK": BOOK}


def finding(grade, answer=None):
    return Finding(grade, answer, Counter(found=1, missing=0))


def first(forward="OTHER", backward=None, *, second=None, sure=0.95):
    return {"forward": {"d1-2b": Choice(forward, sure), "d3-nano": Choice(second or forward, sure)},
            "backward": {"d1-2b": Choice(backward or forward, sure), "d3-nano": Choice(backward or forward, sure)}}


def both(choice):
    return {"forward": choice, "backward": choice}


@pytest.mark.parametrize("facts,answers,review,expected", [
    (finding(PROVED, OTHER), None, None, (dry.RULE, OTHER, None, "facts")),
    (finding(PROVED, OTHER), first("BOOK"), None, (dry.RULE, OTHER, None, "facts")),
    (finding(AGAINST), first(), both("OTHER"), (dry.OPEN, None, "facts_against", None)),
    (finding(SUPPORTED, OTHER), None, None, (dry.OPEN, None, "not_asked", None)),
    (finding(SUPPORTED, OTHER), first(), None, (dry.SUPPORTED, OTHER, None, "judges")),
    (finding(SUPPORTED, OTHER), first("BOOK"), None, (dry.OPEN, None, "facts_and_words_disagree", None)),
    (finding(SUPPORTED, OTHER), first("OPEN"), None, (dry.OPEN, None, "first_abstained", None)),
    (finding(SUPPORTED, OTHER), first(second="BOOK"), None, (dry.OPEN, None, "first_disagree", None)),
    (finding(SUPPORTED, OTHER), first("OTHER", "BOOK"), None, (dry.OPEN, None, "orders_disagree", None)),
    (finding(SUPPORTED, OTHER), first(sure=0.5), None, (dry.OPEN, None, "confidence_below_gate", None)),
    (finding(SUPPORTED, OTHER), first(sure=None), both("OTHER"), (dry.OPEN, None, "confidence_invalid", None)),
    (finding(SUPPORTED, OTHER), first(second="BOOK"), both("OTHER"), (dry.SUPPORTED, OTHER, None, "review")),
    (finding(SUPPORTED, OTHER), first(second="BOOK"), both("BOOK"), (dry.OPEN, None, "facts_and_words_disagree", None)),
    (finding(SUPPORTED, OTHER), first(), both("BOOK"), (dry.OPEN, None, "review_disagree", None)),
    (finding(SUPPORTED, OTHER), first(), both("OPEN"), (dry.OPEN, None, "review_abstained", None)),
    (finding(SUPPORTED, OTHER), first(), {"forward": "OTHER", "backward": "BOOK"}, (dry.OPEN, None, "review_orders_disagree", None)),
    (finding(SUPPORTED, OTHER), first(), {"forward": "OTHER"}, (dry.OPEN, None, "review_invalid", None)),
    (finding(NOTHING), first(), both("OTHER"), (dry.SUGGESTED, OTHER, "no_checked_fact", "judges")),
    (finding(NOTHING), first("THIRD"), None, (dry.SUGGESTED, "THIRD", "no_checked_fact", "judges")),
])
def test_only_facts_and_words_together_settle_a_question(facts, answers, review, expected):
    assert dry.settle(facts, answers, review, meaning=MEANING) == expected


@pytest.mark.parametrize("later,expected", [
    (finding(SUPPORTED, OTHER), (dry.SUPPORTED, None)), (finding(PROVED, OTHER), (dry.RULE, None)),
    (finding(NOTHING), (dry.OPEN, "support_gone")), (finding(AGAINST), (dry.OPEN, "refuted_later")),
    (finding(PROVED, BOOK), (dry.OPEN, "refuted_later")),
])
def test_a_kept_answer_stands_only_while_the_facts_name_it(later, expected):
    kept = dry.record("q", [1], finding(SUPPORTED, OTHER), dry.settle(finding(SUPPORTED, OTHER), first(), meaning=MEANING))
    found = dry.again(kept, later)
    assert (found.state, found.reason) == expected


def test_a_record_holds_no_original_and_no_effect(tmp_path):
    kept = dry.record("问题", ["6222000000000018"], finding(NOTHING), dry.settle(finding(NOTHING), first(), meaning=MEANING))
    dry.keep(tmp_path / "kept.jsonl", kept)
    text = (tmp_path / "kept.jsonl").read_text(encoding="utf-8")
    assert json.loads(text) == kept and kept["effective"] is False and "6222" not in text and "问题" not in text
    with pytest.raises(ValueError):
        dry.keep(tmp_path / "kept.jsonl", {**kept, "effective": True})


def test_one_order_alone_is_refused():
    with pytest.raises(ValueError):
        dry.settle(finding(SUPPORTED, OTHER), {"forward": first()["forward"]}, meaning=MEANING)
