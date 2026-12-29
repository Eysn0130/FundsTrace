"""The first-answer gate shared by the three domains.

Two independent first answers must name the same option and each must report
a confidence at or above the caller's threshold. A missing or malformed
confidence never passes. The gate does not prove anything about the original:
each domain checks its own program proof before adopting.
"""
from collections.abc import Collection, Mapping
from typing import NamedTuple

from ..desktop_model_trial import Choice, normalized_confidence


FIRST = ("d1-2b", "d3-nano")
REASONS = frozenset({"first_disagree", "first_abstained", "confidence_invalid", "confidence_below_gate", "first_closing"})


class Gate(NamedTuple):
    passed: bool
    choice: str | None
    reason: str | None


def first_agreement(first: Mapping[str, Choice], *, threshold: float, abstain: Collection[str] = ()) -> Gate:
    if type(threshold) not in (int, float) or not 0 < threshold <= 1:
        raise ValueError("gate threshold must be in (0, 1]")
    if len(first) != 2 or set(first) != set(FIRST) or not all(
            isinstance(answer, Choice) for answer in first.values()):
        raise ValueError("gate needs the two first answers")
    # An incomplete reply is retried; only complete replies can disagree for good.
    confidences = [normalized_confidence(answer.confidence) for answer in first.values()]
    if any(value is None for value in confidences):
        return Gate(False, None, "confidence_invalid")
    choices = {answer.choice for answer in first.values()}
    if len(choices) != 1:
        return Gate(False, None, "first_disagree")
    [choice] = choices
    if choice in abstain:
        return Gate(False, None, "first_abstained")
    if min(confidences) < threshold:
        return Gate(False, None, "confidence_below_gate")
    return Gate(True, choice, None)


def contested(gate: Gate, closing: Collection[str]) -> Gate:
    """The gate of an agreement on an answer that settles nothing and ends the question (`closing`), taken back so
    that the review is asked: a mistake the two share is as sure as a right answer, and nothing after it would show it."""
    return Gate(False, None, "first_closing") if gate.passed and gate.choice in closing else gate


def reviewable(first: Mapping[str, Choice], gate: Gate, *, threshold: float, abstain: Collection[str] = (),
               always: bool = False) -> bool:
    """Review disagreements and weak agreements, including a weak
    decision to abstain. Malformed replies stay on the retry path.

    `always`: a sure decision to abstain is reviewed as well."""
    if gate.reason == "first_closing":
        return True
    if gate.reason == "first_abstained":
        return always or any(answer.confidence < threshold for answer in first.values())
    return gate.reason in {"first_disagree", "confidence_below_gate"}


class BlindTally(NamedTuple):
    """The old vote count, deliberately a different type from an action Gate."""
    passed: bool
    choice: str | None
    reason: str | None


def review_vote(first: Mapping[str, Choice], review: str | None, *, threshold: float,
                abstain: Collection[str] = ()) -> BlindTally:
    """Historical two-of-three tally only, including the original first-score cutoff.

    This measures agreement with a first answer. The blind answer supplies
    no confidence and this tally must never be used as an adoption gate.
    """
    if type(review) is not str:
        return BlindTally(False, None, "review_invalid")
    if review in abstain:
        return BlindTally(False, None, "review_abstained")
    for answer in first.values():
        confidence = normalized_confidence(answer.confidence)
        if answer.choice == review and confidence is not None and confidence >= threshold:
            return BlindTally(True, review, None)
    return BlindTally(False, None, "review_disagree")


def investigation_gate(answer: Choice, *, threshold: float, cited: bool) -> Gate:
    """Only the investigating reviewer's own score can meet its calibrated threshold."""
    if type(threshold) not in (int, float) or not 0 < threshold <= 1:
        raise ValueError("gate threshold must be in (0, 1]")
    confidence = normalized_confidence(answer.confidence)
    if confidence is None:
        return Gate(False, None, "investigation_reply_invalid")
    if confidence < threshold:
        return Gate(False, None, "confidence_below_gate")
    if cited is not True:
        return Gate(False, None, "review_evidence_missing")
    return Gate(True, answer.choice, None)


def unanimous(first: Mapping[str, Choice], gate: Gate, review: str | None, *, abstain: Collection[str] = ()) -> Gate:
    """Three votes of three: the two first answers passed the gate together and
    the review, asked the same question without their answers, named the same
    option. Kept apart from `review_vote` (two of three), which never makes an
    item unanimous."""
    if not gate.passed:
        return Gate(False, None, gate.reason)
    if type(review) is not str:
        return Gate(False, None, "review_invalid")
    if review in abstain:
        return Gate(False, None, "review_abstained")
    if review != gate.choice:
        return Gate(False, None, "review_disagree")
    return Gate(True, review, None)
