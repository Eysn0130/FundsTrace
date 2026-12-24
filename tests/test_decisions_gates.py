"""A blind match is a statistic. Only a checked investigation can resolve a split."""
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.services.decisions import calibration, card_queue, claims, evidence, gates, queue, review
from app.services.desktop_model_trial import Choice
from test_decisions_queue import Domain, Runtime, make_queue, receipt, run  # noqa: F401
from test_official_review_tools import agent_review, calls, gate


OPTIONS = {"R1": "第一行", "R2": "第二行", "R3": "第三行", "DEFER": "待核"}
UNIT = ("trace", "synthetic-question", "synthetic-model")
SCHEMA = {"type": "object", "required": [], "additionalProperties": False, "properties": {}}


@pytest.mark.parametrize("measured", [False, True])
def test_even_a_measured_blind_match_is_not_a_review_grant(measured):
    first = dict(zip(gates.FIRST, (Choice("R1", .99), Choice("R2", .96))))
    decision = queue.Decision(gates.first_agreement(first, threshold=.75), first, {}, "a" * 64)
    host = SimpleNamespace(available=lambda: None)
    provider = SimpleNamespace(host=host, review_counterparty=lambda *a, **kw: {"choice": "R1"})
    result = review.with_review(provider, decision, "原件", "哪一行？", OPTIONS, threshold=.75,
                                abstain=("DEFER",), measured=measured)
    assert result.review == "R1" and result.counts["review_asked"] == 1
    assert result.counts["blind_vote_matched"] == 1
    assert not result.review_gate.passed and result.review_gate.choice is None


def test_old_blind_gate_and_copied_counts_cannot_publish(make_case, make_queue):
    domain = Domain(make_case(), first=(("C5", .99), ("C3", .98)))
    item = domain.item()
    item.domain = "trace"
    item.authorize = lambda _: None

    def legacy(provider, evidence):
        decision = domain.answer(provider, evidence)
        return replace(decision, review="C5", review_gate=gates.Gate(True, "C5", None),
                       counts={"review_asked": 1, "review_tools_forwarded": 1, "review_cited": 1})

    item.answer = legacy
    assert run(make_queue(Runtime()), item) == [True]
    row = receipt(domain)
    assert (row["outcome"], row["reason"], row["gate_passed"]) == ("undecided", "review_evidence_missing", False)
    assert not domain.adopted


@pytest.mark.parametrize("score", [None, True, -1, 1.1, "0.99", float("nan"), float("inf")])
def test_review_confidence_must_be_the_reviewers_own_valid_number(score):
    result = gates.investigation_gate(Choice("R3", score), threshold=.90, cited=True)
    assert result == gates.Gate(False, None, "investigation_reply_invalid")


@pytest.mark.parametrize("first,blind,read,final,confidence,threshold,reason", [
    # R3 is the only answer supported by the originals. No first score is a reviewer score.
    (("R3", "R1"), "R3", "read", "R3", .89, .90, "confidence_below_gate"),
    (("R3", "R3"), "R3", "read", "R3", .90, .90, None),
    (("R1", "R2"), "R1", "read", "R3", .90, .90, None),
    (("R1", "R2"), "R1", "read", "R2", .99, .90, "proof_failed"),
    (("R1", "R2"), "DEFER", "read", "DEFER", .99, .90, "review_abstained"),
    (("R1", "R2"), "R3", "none", "R3", .99, .90, "review_evidence_missing"),
    (("R1", "R2"), "R3", "refused", "R3", .99, .90, "review_evidence_missing"),
    (("R1", "R2"), "R3", "uncited", "R3", .99, .90, "review_evidence_missing"),
    (("R1", "R2"), "R3", "mismatch", "R3", .99, .90, "review_evidence_missing"),
    (("R1", "R2"), "R3", "replayed", "R3", .99, .90, "review_evidence_missing"),
    # A real read is necessary even for this independent check of the routing floor (.75).
    (("R3", "R1"), "R1", "read", "R3", .70, .50, "confidence_below_gate"),
    (("R3", "R1"), "R1", "read", "R3", .80, .50, None),
    (("R3", "R1"), "R3", "read", "R3", .99, None, "review_vote_unmeasured"),
])
def test_card_investigation_requires_current_original_read_and_own_threshold(
        monkeypatch, first, blind, read, final, confidence, threshold, reason):
    entry = calibration.Entry(UNIT[0], "TRACE-DEST", "synthetic_path", *UNIT[1:], .98, threshold, 300, 0, "b" * 64)
    monkeypatch.setattr(calibration, "ENTRIES", (entry,))
    provider = SimpleNamespace(host=SimpleNamespace(available=lambda: None))
    firsts = {gates.FIRST[0]: Choice(first[0], .99), gates.FIRST[1]: Choice(first[1], .96)}
    provider.single_choice = lambda role, *_: firsts[role]
    prompts, reads = [], []

    def original(binding, target):
        reads.append(binding["case_id"])
        places = () if read == "uncited" else (("SYN", 3),)
        return evidence.Finding("合成第三行", {}, places, False)

    def respond(text, *args, **kwargs):
        prompts.append(text)
        if not kwargs.get("tools"):
            return {"choice": blind}
        replies = [] if read == "none" else [calls("route_bounds", {"bad": 1} if read == "refused" else {})]
        replies.append(gate.says({"answer": final, "confidence": confidence}))
        if read == "replayed":
            # An old, internally consistent transcript for the same question cannot replace a fresh read.
            return provider.previous
        reply = agent_review(provider, replies, text, *args, **kwargs)
        if read == "mismatch":
            provider.official_review_receipt["tool_calls"][0]["result_sha256"] = "0" * 64
        return reply

    provider.review_counterparty = respond
    tool = evidence.Tool(300, original, "回查合成原行", SCHEMA)

    def verify(code):
        if code == "R3":
            return claims.Verified("supported", "TRACE-DEST", "synthetic_path")
        return claims.Verified("refuted", "TRACE-DEST", reason="proof_failed")

    def ask():
        return card_queue._answer(provider, "合成原件", "哪一行？", OPTIONS, "a" * 64, {"route_bounds": tool},
                                  {"route_bounds": SCHEMA}, {"case_id": 1}, lambda: True, verify, UNIT)

    if read == "replayed":
        read = "read"
        assert ask().review_gate.passed
        provider.previous = {"answer": final, "confidence": confidence}
        read = "replayed"
        prompts.clear()
        reads.clear()
    result = ask()
    assert (result.review_gate.passed, result.review_gate.reason) == (reason is None, reason)
    assert (result.payload and result.payload.entry) == (calibration.lookup(*entry[:5]) if reason is None else None)
    assert result.review == blind
    # Even a refuted proposal remains distinct from the blind answer in memory.
    assert result.investigation == Choice(final, confidence)
    assert len(prompts) == 2 and "首判候选" not in prompts[0] and "首判候选" in prompts[1]
    assert reads == ([1] if read in {"read", "uncited", "mismatch"} else [])
    assert result.counts["review_asked"] == 1
    assert result.counts["review_cited"] == int(read == "read")
    assert result.counts["review_tools_forwarded"] == int(read not in {"none", "refused"})
