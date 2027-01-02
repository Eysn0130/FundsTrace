"""The first round of review (the "+1" of 2+1), shared by the three domains.

Asked only where the two first answers differ or agree below the confidence gate.
The review model reads the same question and the same material as the
first answers, without their answers and without tools, and names one option.
The blind choice is recorded separately from the subsequent investigation.
Only that investigation can supply the reviewer's confidence and evidence.

The review runs in the official host. Until that host is available on this
machine nothing is asked, and the item's binding says so (`binding`), so that
the same question is asked again once it is.
"""
from dataclasses import replace
import os
import sys
from time import monotonic

from .. import case_database_review
from ..desktop_model_trial import ProviderError, _first_packet, first_review
from ..model_runtime import Unavailable
from ..official_review_wire import ANSWER_LIMIT, CONTEXT, REASONING_LIMIT, REASONING_MARGIN, Reasoning
from . import gates


# For a development run that measures an allowance before it is shipped: three numbers, "blind,tool,final".
# Read once, when the program starts, so that the reviewer's name below and every binding made from it carry the
# allowances the answers were reasoned with: an answer made under it can never pass for the shipped reviewer's.
# Never in a distributed build (the desktop passes no `FUNDS_TRACE_*` setting on, and a frozen program ignores it).
DEVELOPMENT_REASONING = "FUNDS_TRACE_REVIEW_REASONING"


def _allowances(shipped, environ=None, frozen=None):
    value = (os.environ if environ is None else environ).get(DEVELOPMENT_REASONING)
    if not value or (getattr(sys, "frozen", False) if frozen is None else frozen):
        return shipped
    parts = value.split(",")
    if len(parts) != 3 or not all(part.isascii() and part.isdigit() and len(part) <= 5 for part in parts):
        raise ValueError(f"{DEVELOPMENT_REASONING} takes three numbers of tokens: blind,tool,final")
    found = tuple(map(int, parts))
    # An allowance within the margin would mark every turn as cut off (`official_review_wire.REASONING_MARGIN`).
    if any(tokens > REASONING_LIMIT or 0 < tokens <= REASONING_MARGIN for tokens in found):
        raise ValueError(f"{DEVELOPMENT_REASONING}: 0, or more than {REASONING_MARGIN} and at most "
                         f"{REASONING_LIMIT} tokens a turn")
    return found


# Reasoning tokens the review model is given, by turn: for its blind answer; for a turn of an
# investigation that may still call a tool; for the turn of an investigation that can only answer.
# 0 is no reasoning. A value changes only on measured evidence (the tier is chosen on the development
# questions and confirmed on unseen ones before anything is calibrated with it), one value at a time.
# A turn whose reasoning uses its whole allowance is marked by the gate, and an answer given on such a turn is
# not adopted (`investigate.REASONING_SPENT`): reasoning is never cut off unnoticed.
BLIND_REASONING, TOOL_TURN_REASONING, FINAL_REASONING = _allowances((0, 0, 0))
# A different reviewer must get a fresh attempt, even when the host
# reports no weight metadata. Earlier decisions keep the recorded model.
# The three allowances, the window with its answer limit and the lent case tools are part of the name: an answer
# reasoned with another allowance, or over material of another length or shape, is another reviewer's.
REVIEW_VERSION = ("review-agent-v12-qwen35-9b-reasoning-"
                  f"{BLIND_REASONING}-{TOOL_TURN_REASONING}-{FINAL_REASONING}-cited-review"
                  f"-window-{CONTEXT}-{ANSWER_LIMIT}-{case_database_review.VERSION}")
RECHECK = "qwen35-9b"


def ready(provider):
    """Whether the review host can serve a review now."""
    host = getattr(provider, "host", None)
    try:
        return host is not None and host.available() is None
    except Exception:
        return False


def binding(runtime, *, measured=False, agree=None):
    """The binding key for the review round: "none" while the host is not ready,
    else its version, whether reviews are measured and, where agreeing answers
    are reviewed too (`agree`, the domain's opened fields), which fields. A
    settled answer under one key does not stop the question under another."""
    try:
        review = runtime.status().get("review") or {}
    except Exception:
        review = {}
    if review.get("state") != "ready":
        return "none"
    key = f"{REVIEW_VERSION}:{'measured' if measured else 'record'}"
    return key if agree is None else f"{key}:agree={agree}"


UNAVAILABLE = "review_isolation_unavailable"
UNSERVED = frozenset({UNAVAILABLE, "review_timeout", "review_interrupted", "input_over_budget"})


def failure_reason(provider, error):
    """A stopped host reports a stage, not a vote. Cancellation alone does not prove a timeout."""
    stage = getattr(provider, "last_review_stage", None)
    if stage in {"prompt_over_budget", "witness_over_budget", "tool_budget_exceeded", "native_response_over_budget"}:
        return "input_over_budget"
    # A named gateway refusal predates any time spent shutting down the
    # host. It is not an isolation failure and cannot count as a vote.
    if stage in MODEL_REFUSALS or stage in {"mcp_protocol_version_rejected", "mcp_request_unregistered",
                                            "native_stream_unreadable", "host_terminal_invalid",
                                            "host_terminal_mismatch"}:
        return "review_invalid"
    if stage in {"native_http_incomplete", "native_http_interrupted", "native_stream_incomplete",
                 "host_terminal_unavailable"}:
        return "review_interrupted"
    if stage == "native_http_timeout" or isinstance(error, TimeoutError) or error.args == ("model deadline reached",):
        return "review_timeout"
    # Shutdown can finish after the deadline even when the host stopped
    # before it. Older providers only expose the deadline itself.
    if stage in {"review_interrupted", UNAVAILABLE}:
        expired = getattr(provider, "last_review_deadline_reached", None)
        if expired is not None:
            return "review_timeout" if expired else stage
    deadline = getattr(provider, "deadline", None)
    if deadline is not None and monotonic() >= deadline:
        return "review_timeout"
    if (isinstance(error, InterruptedError) or stage == "review_interrupted"
            or getattr(error, "stage", None) == "review_interrupted"):
        return "review_interrupted"
    return UNAVAILABLE


# Gateway refusals of what the model itself produced: an unparseable or ill-shaped proposal, a stream the gate
# rejected (a tool it did not lend, a name it did not offer), two calls in one turn. Asked again on the same input
# the same model answers the same: the attempt is settled as a bad answer. A refusal on the host's or protocol's
# side (mcp_*, host_terminal_*) is not the model's: it stays open, to be asked again once the host is fixed.
MODEL_REFUSALS = frozenset({"proposal_unparseable", "proposal_shape_invalid", "native_stream_rejected",
                            "native_parallel_calls", "tool_arguments_invalid", "verdict_invalid"})


def refused_answer(provider):
    """Whether the review ended because the gateway refused what the model itself produced."""
    return getattr(provider, "last_review_stage", None) in MODEL_REFUSALS


class _Unserved(Exception):
    """The host did not answer (as opposed to answering outside the options)."""


def freshness(active):
    """A release or replacement revokes every later turn, including MCP reads."""
    def check():
        if not active():
            raise ProviderError("review source revoked")
    return check


def choice(provider, text, question, options, *, active=None):
    """The review's own option code, or None for a reply that names no option.
    A runtime that cannot serve (`Unavailable`) is raised to the queue; any
    other host failure raises `_Unserved`."""
    codes = list(options)
    prompt = (text + "\n\n" + question + "\n选项：\n"
              + "\n".join(f"{code}：{label}" for code, label in options.items())
              + '\n只回答一个 JSON 对象，choice 的值为选项代号。')
    schema = {"type": "object", "properties": {"choice": {"type": "string", "enum": codes}},
              "required": ["choice"], "additionalProperties": False}
    try:
        check = None if active is None else freshness(active)
        answer = provider.review_counterparty(prompt, {}, None, check, None, answer_schema=schema, thinking=False,
                                              reasoning=Reasoning(0, BLIND_REASONING))
    except Unavailable:
        raise
    except (ProviderError, TimeoutError, InterruptedError) as error:
        raise _Unserved(failure_reason(provider, error)) from None
    value = answer["choice"] if type(answer) is dict and set(answer) == {"choice"} else None
    if BLIND_REASONING and reasoning_cut(getattr(provider, "official_review_receipt", None)):
        # Answered on reasoning the model server cut at its allowance: it names no option.
        return None
    return value if value in codes else None


def reasoning_cut(receipt):
    """Whether the turn that gave a review's answer reasoned up to its allowance (the gate marks such a turn):
    the model server ended the reasoning there and the answer rests on what was thought so far. That turn is the
    last one the model itself answered: the turn of an accepted hand-in, which offers tools, or the tool-free
    last turn; the gate's own closing turn after a hand-in is not one."""
    turns = receipt.get("native_turns", ()) if isinstance(receipt, dict) else ()
    turns = [turn for turn in turns if isinstance(turn, dict) and not turn.get("synthetic")]
    return bool(turns) and turns[-1].get("reasoning_spent") is True


def with_review(provider, decision, asked_text, question, options, *, threshold, abstain, measured=False,
                agree=False, active=None, always=False):
    """The decision with the first round of review added where it applies.

    `always`: also where both first answers are sure that they can't tell (`gates.reviewable`).

    `measured` is retained for import callers. Even a measured investigation
    cannot confer its threshold on a blind answer. Keep the matching category
    for existing confirmation-only hints and for comparison with old receipts.

    `agree`: the two first answers already passed the gate together and the
    domain may adopt three votes of three; the review answers the same question
    independently and its choice is recorded in `review` (the caller applies
    `gates.unanimous`). A host that cannot serve leaves the decision as it was:
    the agreeing answers stay a suggestion, never a failure.
    """
    if decision.gate.passed:
        if not agree or not ready(provider):
            return decision
        try:
            named = choice(provider, asked_text, question, options, active=active)
        except (_Unserved, Unavailable):
            return decision
        return replace(decision, review=named, counts={**decision.counts, "review_asked": 1})
    if not gates.reviewable(decision.first, decision.gate, threshold=threshold, abstain=abstain, always=always):
        return decision
    # The binding expected a review: a host that cannot serve now leaves the
    # item open (failed), never settled on the first answers alone.
    if not ready(provider):
        return replace(decision, review_gate=gates.Gate(False, None, UNAVAILABLE))
    exchange = first_review(provider, decision, _first_packet(asked_text, question, options), active)
    decision = replace(decision, counts={**decision.counts, "review_asked": 1})
    try:
        named = choice(provider, asked_text, question, options, active=active)
    except _Unserved as failure:
        # The blind vote keeps review_invalid for every refusal: an import column stays askable by the user.
        return replace(decision, review_gate=gates.Gate(False, None, failure.args[0]))
    tally = gates.review_vote(decision.first, named, threshold=threshold, abstain=abstain)
    pending = gates.Gate(False, None, tally.reason or "review_vote_unmeasured")
    result = replace(decision, review=named, review_gate=pending,
                     counts={**decision.counts, "blind_vote_matched": int(tally.passed)})
    if exchange is not None and named is not None:
        exchange.blind = result
    return result
