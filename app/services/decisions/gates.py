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
