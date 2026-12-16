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
REASONS = frozenset({"first_disagree", "first_abstained", "confidence_invalid", "confidence_below_gate"})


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


def _grounded(answer, threshold, abstain):
    """A first answer that names an option and passes the confidence gate on its own."""
    confidence = normalized_confidence(answer.confidence)
    return answer.choice not in abstain and confidence is not None and confidence >= threshold


def reviewable(first: Mapping[str, Choice], gate: Gate, *, threshold: float, abstain: Collection[str] = ()) -> bool:
    """The first round of review is asked only where the two first answers
    differ and at least one of them is a grounded choice (AGENTS: a decidable
    split, or one side grounded and the other pending)."""
    return gate.reason == "first_disagree" and any(_grounded(answer, threshold, abstain) for answer in first.values())


def review_vote(first: Mapping[str, Choice], review: str | None, *, threshold: float,
                abstain: Collection[str] = ()) -> Gate:
    """Two votes of three: the review's independent choice equals a first
    choice that is grounded on its own. The review reports no confidence; its
    reply only has to be one of the options. Two votes never replace the proof."""
    if type(review) is not str:
        return Gate(False, None, "review_invalid")
    if review in abstain:
        return Gate(False, None, "review_abstained")
    if not any(answer.choice == review and _grounded(answer, threshold, abstain) for answer in first.values()):
        return Gate(False, None, "review_disagree")
    return Gate(True, review, None)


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
