"""The whole way of an answer about a column, without effect: judges, review, the program's check, a kept record.

It measures the judges, the review and the check together. It touches no case and no session: ``keep`` appends to a
file the caller names, and every record says ``effective: False``. Nothing in the program calls it.

The answer about the column says which rows are worth checking and what the user is asked. It settles nothing by
itself: only a row joined to a payment the case already holds (``column_rows``) is settled, and the others stay open.
Nothing is taken back later: the joins are worked out again whenever the case changes.
"""
from collections.abc import Collection, Mapping
import hashlib
import json
from typing import NamedTuple

from . import column_rows, gates

VERSION = "column-dry-run-v2"
FORWARD, BACKWARD = "forward", "backward"


class Outcome(NamedTuple):
    answer: str | None  # what the column is, for the check and for the question to the user
    reason: str | None  # why there is no answer
    by: str | None  # "judges" or "review"
    rows: list  # one `column_rows.Row` for each row of the table, empty without an answer the rows can be checked by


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


def settle(rows, statements, whole, first, review=None, *, threshold: float = 0.9, meaning: Mapping[str, str],
           abstain: Collection[str] = ("OPEN",), book=None, company=None) -> Outcome:
    """What would become of the question. ``meaning`` maps the options to the answers rows can be checked by; any
    other option says that the column is something else, and joins no row."""
    choice, reason, by = judged(first, review, threshold=threshold, abstain=abstain)
    if choice is None:
        return Outcome(None, reason, None, [])
    answer = meaning.get(choice)
    found = column_rows.join(rows, statements, whole, answer, book=book, company=company) if answer else []
    return Outcome(answer or choice, None, by, found)


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def record(question: str, evidence, total: int, outcome: Outcome) -> dict:
    """What is kept: no cell of the original, only its digest and how many rows ended how, out of all of them."""
    return {"version": VERSION, "effective": False, "question_sha256": digest(question), "evidence_sha256": digest(evidence),
            "answer": outcome.answer, "reason": outcome.reason, "by": outcome.by, "rows": total,
            "states": dict(sorted(column_rows.counts(outcome.rows).items()))}


def keep(path, kept: Mapping) -> None:
    if kept.get("effective") is not False:
        raise ValueError("a dry run keeps nothing effective")
    with open(path, "a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(kept, ensure_ascii=False, sort_keys=True) + "\n")
