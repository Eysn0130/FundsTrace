"""The whole way of an answer about a column, without effect: judges, review, the program's check, a kept record.

It measures the judges, the review and the check together. It touches no case and no session: ``keep`` appends to a
file the caller names, and every record says ``effective: False``. Nothing in the program calls it.

The facts lead. What they prove needs no judge, what they speak against no judge can carry. In between, an answer is
``supported`` only where the judges (or the review of their dispute) name the same answer as the facts; without a fact
that would differ if it were wrong, it stays a suggestion to the user.
"""
from collections.abc import Collection, Mapping
import hashlib
import json
from typing import NamedTuple

from . import column_facts, gates

VERSION = "column-dry-run-v1"
RULE, SUPPORTED, SUGGESTED, OPEN = "rule", "supported", "suggested", "open"
FORWARD, BACKWARD = "forward", "backward"


class Outcome(NamedTuple):
    state: str
    answer: str | None
    reason: str | None  # why it is not settled
    by: str | None  # "facts", "judges" or "review"


def judged(first: Mapping[str, Mapping], review: Mapping[str, str] | None, *, threshold: float,
           abstain: Collection[str]) -> tuple[str | None, str | None, str | None]:
    """(choice, reason, by) of the judges asked in both orders, and of the review where there was one.

    A review that ran must say the same in both orders. It confirms an agreement or decides a dispute; it never
    replaces a missing or malformed first answer."""
    if set(first) != {FORWARD, BACKWARD}:
        raise ValueError("the judges are asked in both orders")
    passed = {order: gates.first_agreement(answers, threshold=threshold, abstain=abstain) for order, answers in first.items()}
    invalid = any(gate.reason == "confidence_invalid" for gate in passed.values())
    choices = {gate.choice for gate in passed.values()}
    agreed = next(iter(choices)) if len(choices) == 1 and None not in choices else None
    reason = None if agreed else next((gate.reason for gate in passed.values() if gate.reason), "orders_disagree")
    if invalid:
        return None, "confidence_invalid", None
    if review is None:
        return agreed, reason, "judges" if agreed else None
    said = {review.get(FORWARD), review.get(BACKWARD)}
    if len(said) != 1 or not all(isinstance(choice, str) for choice in said):
        return None, "review_invalid" if None in said else "review_orders_disagree", None
    [choice] = said
    if choice in abstain:
        return None, "review_abstained", None
    if agreed and choice != agreed:
        return None, "review_disagree", None
    return choice, None, "judges" if agreed else "review"


def settle(finding: column_facts.Finding, first=None, review=None, *, threshold: float = 0.9,
           meaning: Mapping[str, str], abstain: Collection[str] = ("OPEN",)) -> Outcome:
    """What would become of the question. ``meaning`` maps the options that answer it to the answers of the facts;
    any other option says that the column is something else, which these facts cannot check."""
    if finding.grade == column_facts.PROVED:
        return Outcome(RULE, finding.answer, None, "facts")
    if finding.grade == column_facts.AGAINST:
        return Outcome(OPEN, None, "facts_against", None)
    if first is None:
        return Outcome(OPEN, None, "not_asked", None)
    choice, reason, by = judged(first, review, threshold=threshold, abstain=abstain)
    if choice is None:
        return Outcome(OPEN, None, reason, None)
    answer = meaning.get(choice)
    if finding.grade == column_facts.SUPPORTED:
        if answer == finding.answer:
            return Outcome(SUPPORTED, answer, None, by)
        return Outcome(OPEN, None, "facts_and_words_disagree", None)
    return Outcome(SUGGESTED, answer or choice, "no_checked_fact", by)


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def record(question: str, evidence, finding: column_facts.Finding, outcome: Outcome) -> dict:
    """What is kept: no cell of the original, only its digest, so that the check can be made again on it."""
    return {"version": VERSION, "effective": False, "question_sha256": digest(question), "evidence_sha256": digest(evidence),
            "grade": finding.grade, "finding": finding.answer, "facts": {name: count for name, count in sorted(finding.facts.items()) if count},
            **outcome._asdict()}


def again(kept: Mapping, finding: column_facts.Finding) -> Outcome:
    """The kept answer after the case changed: it stands only while the facts still name it."""
    if kept["state"] not in (RULE, SUPPORTED):
        return Outcome(kept["state"], kept["answer"], kept["reason"], kept["by"])
    if finding.grade == column_facts.PROVED and finding.answer == kept["answer"]:
        return Outcome(RULE, finding.answer, None, "facts")
    if kept["state"] == SUPPORTED and finding.grade == column_facts.SUPPORTED and finding.answer == kept["answer"]:
        return Outcome(SUPPORTED, kept["answer"], None, kept["by"])
    refuted = finding.grade == column_facts.AGAINST or finding.answer not in (None, kept["answer"])
    return Outcome(OPEN, None, "refuted_later" if refuted else "support_gone", None)


def keep(path, kept: Mapping) -> None:
    if kept.get("effective") is not False:
        raise ValueError("a dry run keeps nothing effective")
    with open(path, "a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(kept, ensure_ascii=False, sort_keys=True) + "\n")
