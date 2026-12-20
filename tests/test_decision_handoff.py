"""The reviewer sees transport-checked first answers only after its blind turn."""
from types import SimpleNamespace
from hashlib import sha256
import json

import pytest

from app.services import desktop_model_trial as trial
from app.services.decisions import gates, investigate, queue, review


TEXT = '待判 R1C2表头="计量标志" 样值 R2C2=" 001 " R3C2=null'
QUESTION = "该列用作什么？"
OPTIONS = {"direction": "方向", "status": "状态", "DEFER": "待核"}


class Recording:
    def __init__(self):
        self.first_transport = {}
        self.prompts = []
        self.host = SimpleNamespace(available=lambda: None)

    def single_choice(self, tag, text, question, options):
        raw = trial._json({"state": text, "questions": trial._choice_questions(question, options)}).encode()
        self.first_transport[tag] = {"request_sha256": sha256(raw).hexdigest(), "request_bytes": len(raw),
                                     "input_tokens": 79 if tag == "d1-2b" else 64, "output_tokens": 0}
        return trial.Choice("direction" if tag == "d1-2b" else "status", .95 if tag == "d1-2b" else .73)

    def review_counterparty(self, prompt, *args, **kwargs):
        self.prompts.append(prompt)
        if not kwargs.get("tools"):
            return {"choice": "DEFER"}
        raise trial.ProviderError("synthetic end")


def test_restored_first_answers_keep_their_receipts_without_a_second_call():
    store = {}
    first, again = Recording(), Recording()
    with trial.keeping_first_answers(store, "rt-syn"):
        expected = trial.first_answers(first, TEXT, QUESTION, OPTIONS, lambda: True)
    saved = {name: values.copy() for name, values in first.first_transport.items()}
    first.first_transport.clear()
    again.single_choice = lambda *_: pytest.fail("a completed vote was repeated")
    with trial.keeping_first_answers(store, "rt-syn"):
        assert trial.first_answers(again, TEXT, QUESTION, OPTIONS, lambda: True) == expected
    assert again.first_transport == saved
    assert TEXT not in repr(store)


def test_a_repeated_request_cannot_inherit_missing_transport():
    p = Recording()
    trial.first_answers(p, TEXT, QUESTION, OPTIONS, lambda: True)
    p.single_choice = lambda *_: trial.Choice("direction", .99)
    with pytest.raises(trial.ProviderError, match="transport"):
        trial.first_answers(p, TEXT, QUESTION, OPTIONS, lambda: True)


def test_receipt_is_bound_to_the_bytes_sent_before_a_dictionary_changes(monkeypatch):
    from test_decisions_import_queue import first_endpoints
    from app.services import official_review_gateway, official_review_wire

    payload = {"state": TEXT, "questions": trial._choice_questions(QUESTION, OPTIONS)}
    old = trial.HTTPConnection

    class AfterSend(old):
        def request(self, *a, **kw):
            super().request(*a, **kw)
            payload["state"] = "changed after serialization"

    monkeypatch.setattr(trial, "HTTPConnection", AfterSend)
    with first_endpoints(lambda *_: ("direction", .99)) as endpoints:
        provider = official_review_gateway.OfficialReviewProvider(endpoints, None, official_review_wire.CHAT)
        provider._request("d1-2b", "/v1/systemone", payload)
        assert payload["state"] != TEXT
        proof = provider.first_transport["d1-2b"]
        assert proof["request_sha256"] == trial.first_request_sha256(TEXT, QUESTION, OPTIONS)


@pytest.mark.parametrize("field,value", [
    ("request_sha256", "a" * 64), ("request_bytes", True), ("request_bytes", 1),
    ("output_tokens", 1), ("input_tokens", -1), ("input_tokens", True), ("absent", None),
])
def test_a_mismatched_transport_cannot_be_kept_or_count_as_an_agreement(field, value):
    first = Recording()
    real = first.single_choice

    def changed(tag, *packet):
        real(tag, *packet)
        if tag == "d3-nano":
            if field == "absent":
                first.first_transport.pop(tag)
            else:
                first.first_transport[tag][field] = value
        return trial.Choice("direction", .99)

    first.single_choice = changed
    store = {}
    with trial.keeping_first_answers(store, "rt-syn"), pytest.raises(trial.ProviderError):
        trial.first_answers(first, TEXT, QUESTION, OPTIONS, lambda: True)
    assert store == {}


def test_first_scores_trigger_and_blind_answer_are_separate_from_original_evidence(make_case):
    p = Recording()
    first = trial.first_answers(p, TEXT, QUESTION, OPTIONS, lambda: True)
    vote = gates.first_agreement(first, threshold=.75, abstain=("DEFER",))
    decision = queue.Decision(vote, first, {}, "c" * 64)
    blind = review.with_review(p, decision, TEXT, QUESTION, OPTIONS, threshold=.75, abstain=("DEFER",))
    assert blind.review == "DEFER" and not blind.review_gate.passed
    from app.services.decisions.evidence import Tool
    schema = {"type": "object", "required": [], "properties": {}, "additionalProperties": False}
    result = investigate.agent(p, blind, TEXT, QUESTION, OPTIONS,
                               {"look": Tool(80, None, "合成", schema)}, {"look": schema},
                               {"case_id": int(make_case())}, lambda: True)
    assert result.reason == "investigation_unserved"
    original, inquiry = p.prompts
    assert TEXT in original and TEXT in inquiry and QUESTION in inquiry
    for word in ("d1-2b", "d3-nano", "0.95", "0.73", "首判候选", "first_disagree"):
        assert word not in original and word in inquiry
    assert "独立盲判" in inquiry and "DEFER" in inquiry
    assert "79" in inquiry and "64" in inquiry
    assert trial.first_request_sha256(TEXT, QUESTION, OPTIONS) not in inquiry
    assert not any(word in json.dumps(result.counts) for word in ("001", "方向", "计量标志"))
