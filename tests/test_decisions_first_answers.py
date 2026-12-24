"""G4: first answers with confidence, the shared gate and the distributed guards. Synthetic only."""
import math
import sys
from types import SimpleNamespace

import pytest

from app.services import decisions, desktop_model_trial as trial
from app.services.decisions import gates
from app.services.desktop_model_trial import Choice, ProviderError


ENDPOINTS = {"d1-2b": ("127.0.0.1", 49001), "d3-nano": ("127.0.0.1", 49002), "qwen35-9b": ("127.0.0.1", 49003)}
OPTIONS = {"C3": "第3列", "C5": "第5列", "DEFER": "原件不足"}


def provider_answering(monkeypatch, answer, *, usage=None):
    provider = trial._LoopbackProvider(ENDPOINTS)
    sent = []

    def request(tag, route, body):
        sent.append((tag, route, body))
        return {"answers": {"choice": answer}, "usage": usage or {"input_tokens": 9, "output_tokens": 0}}

    monkeypatch.setattr(provider, "_request", request)
    return provider, sent


def test_single_choice_returns_the_option_and_the_servers_confidence(monkeypatch):
    provider, sent = provider_answering(monkeypatch, {"choice": "C5", "confidence": 0.82,
                                                      "probabilities": {"C3": 0.1, "C5": 0.82, "DEFER": 0.08}})
    assert provider.single_choice("d1-2b", "表头 C3 C5", "哪一列是本方账号？", OPTIONS) == Choice("C5", 0.82)
    [(tag, route, body)] = sent
    assert (tag, route) == ("d1-2b", "/v1/systemone")
    assert body == {"state": "表头 C3 C5", "questions": {"choice": {
        "type": "choice", "instructions": "哪一列是本方账号？", "criteria": OPTIONS}}}


@pytest.mark.parametrize("stop", ["revoked", "deadline"])
def test_card_first_answer_rechecks_grant_and_time_before_sending(monkeypatch, stop):
    from app.services.decisions import calibration, card_queue, claims
    from test_decisions_runtime import serve

    unit = ("trace", "syn-q:card-v4", "rt-syn:review-v1")
    monkeypatch.setattr(calibration, "ENTRIES", (calibration.Entry(
        "trace", "SYN-COLUMN", "synthetic_path", unit[1], unit[2], .75, None, 300, 0, "c" * 64),))
    held = claims.Verified("supported", "SYN-COLUMN", "synthetic_path")

    seen, answers, connected, verified = [], {}, [], []
    server = serve(answers, seen)
    answers[server.server_port] = ("C5", .95)
    provider = trial._LoopbackProvider(dict.fromkeys(gates.FIRST, ("127.0.0.1", server.server_port)))

    class Connected(trial.HTTPConnection):
        def connect(self):
            super().connect()
            connected.append(self)

    def active():
        if connected:
            if stop == "revoked":
                return False
            provider.deadline = 0  # Time spent checking the card consumes this same lease.
        return True

    def ask(check):
        return card_queue._answer(provider, "SYN", "q", OPTIONS, "a" * 64, {}, {}, {}, check,
                                  lambda code: verified.append(code) or held, unit)

    monkeypatch.setattr(trial, "HTTPConnection", Connected)
    try:
        if stop == "revoked":
            assert ask(active) == "stale"
        else:
            with pytest.raises(ProviderError, match="model deadline reached"):
                ask(active)
        assert len(connected) == 1 and connected[0].sock is None and not seen and not verified
        if stop == "revoked":
            # A direct trial call on the same provider cannot inherit the cancelled question.
            assert provider.single_choice("d1-2b", "SYN direct", "q", OPTIONS) == Choice("C5", .95)
            assert ask(lambda: True).gate.passed
            assert [body["state"] for _, _, body in seen] == ["SYN direct", "SYN", "SYN"]
            assert verified == ["C5"]
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("confidence", [None, "0.9", True, math.nan, math.inf, -0.01, 1.01, [0.9]])
def test_missing_or_malformed_confidence_is_none(monkeypatch, confidence):
    answer = {"choice": "C3"} if confidence is None else {"choice": "C3", "confidence": confidence}
    provider, _ = provider_answering(monkeypatch, answer)
    assert provider.single_choice("d3-nano", "m", "q", OPTIONS) == Choice("C3", None)


@pytest.mark.parametrize("answer, usage", [
    ({"choice": "C9", "confidence": 0.9}, None),
    ({"choice": "C3", "confidence": 0.9, "error": "x"}, None),
    ("C3", None),
    ({"choice": "C3", "confidence": 0.9}, {"output_tokens": 3}),
])
def test_single_choice_rejects_an_answer_outside_the_question(monkeypatch, answer, usage):
    provider, _ = provider_answering(monkeypatch, answer, usage=usage)
    with pytest.raises(ProviderError):
        provider.single_choice("d1-2b", "m", "q", OPTIONS)


@pytest.mark.parametrize("tag, options", [("qwen35-9b", OPTIONS), ("d1-2b", {}), ("d1-2b", {"C1": 1})])
def test_single_choice_is_a_first_answer_question_with_labelled_options(monkeypatch, tag, options):
    provider, sent = provider_answering(monkeypatch, {"choice": "C3", "confidence": 0.9})
    with pytest.raises(ValueError):
        provider.single_choice(tag, "m", "q", options)
    assert sent == []


def test_native_decisions_keep_their_code_only_shape(monkeypatch):
    provider, _ = provider_answering(monkeypatch, {"choice": "Y", "confidence": 0.7})
    assert provider._native("d1-2b", "m", {"choice": {"type": "choice", "instructions": "q",
                                                      "criteria": {"Y": "是", "N": "否"}}}) == {"choice": "Y"}


def answers(first, second):
    return {"d1-2b": Choice(*first), "d3-nano": Choice(*second)}


@pytest.mark.parametrize("first, second, gate", [
    (("C3", 0.9), ("C3", 0.75), gates.Gate(True, "C3", None)),
    (("C3", 0.9), ("C5", 0.9), gates.Gate(False, None, "first_disagree")),
    (("DEFER", 0.99), ("DEFER", 0.99), gates.Gate(False, None, "first_abstained")),
    (("C3", None), ("C3", 0.99), gates.Gate(False, None, "confidence_invalid")),
    (("C3", 0.74), ("C3", 0.99), gates.Gate(False, None, "confidence_below_gate")),
])
def test_gate_needs_agreement_and_both_confidences_over_the_callers_threshold(first, second, gate):
    assert gates.first_agreement(answers(first, second), threshold=0.75, abstain={"DEFER"}) == gate


@pytest.mark.parametrize("first, threshold", [
    ({"d1-2b": Choice("C3", 0.9)}, 0.75),
    ({"d1-2b": Choice("C3", 0.9), "qwen35-9b": Choice("C3", 0.9)}, 0.75),
    ({"d1-2b": Choice("C3", 0.9), "d3-lite": Choice("C3", 0.9)}, 0.75),
    ({"d1-2b": ("C3", 0.9), "d3-nano": Choice("C3", 0.9)}, 0.75),
    ({"d1-2b": Choice("C3", 0.9), "d3-nano": Choice("C3", 0.9)}, 0),
    ({"d1-2b": Choice("C3", 0.9), "d3-nano": Choice("C3", 0.9)}, True),
    ({"d1-2b": Choice("C3", 0.9), "d3-nano": Choice("C3", 0.9)}, 1.5),
])
def test_gate_rejects_anything_but_two_first_answers_and_a_real_threshold(first, threshold):
    with pytest.raises(ValueError):
        gates.first_agreement(first, threshold=threshold)


@pytest.fixture
def distributed(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)


def test_distributed_backend_refuses_a_direct_review(monkeypatch, distributed):
    provider = trial._LoopbackProvider(ENDPOINTS)
    monkeypatch.setattr(provider, "_request", lambda *_: pytest.fail("direct review reached a model"))
    with pytest.raises(ProviderError):
        provider._completion("材料", {"type": "object"})
    with pytest.raises(ProviderError):
        provider.recheck({"domain": "pair", "records": {"R1": {}}, "candidates": ["R1"]}, [], [])


def test_distributed_backend_builds_no_direct_provider(monkeypatch, distributed):
    with pytest.raises(ProviderError):
        trial._direct(ENDPOINTS)
    monkeypatch.setattr(trial, "_LoopbackProvider", lambda _: pytest.fail("direct provider built"))
    # The trace explanation swallows the refusal and keeps the rule receipt.
    result = {"packet": {"packet_sha256": "d", "facts": {}}, "receipt": {}}
    monkeypatch.setattr(trial, "_current", lambda prepare, digest: {"packet_sha256": "d", "facts": {}, "records": []})
    monkeypatch.setattr(trial, "_source_positions", lambda packet: {})
    monkeypatch.setattr(trial.trace_explanation, "prepare",
                        lambda *_: SimpleNamespace(material="m", schema={}, validated_text=lambda answer: answer))
    trial.explain_trace(lambda _: None, ENDPOINTS, result)
    assert "explanation" not in result and "explanation_calls" not in result


def test_the_official_provider_still_reviews_in_a_distributed_backend(monkeypatch, distributed):
    from app.services.official_review_gateway import OfficialReviewProvider

    provider = OfficialReviewProvider(ENDPOINTS, SimpleNamespace(), "chat")
    monkeypatch.setattr(provider, "_review", lambda *args, **kwargs: {"choice": "C3"})
    assert provider._completion("材料", {"type": "object"}, before_request=None) == {"choice": "C3"}


@pytest.mark.parametrize("runtime, trial_config, product", [
    (None, None, False), (object(), None, True), (None, (ENDPOINTS,), True)])
def test_product_cards_follow_the_model_runtime_and_the_source_trial(runtime, trial_config, product):
    state = SimpleNamespace(model_runtime=runtime, desktop_model_trial=trial_config)
    assert decisions.product_cards(state) is product
    assert decisions.runtime_present(SimpleNamespace()) is False


@pytest.mark.parametrize("value", [math.nan, True, 1.1, -0.1, "0.9"])
def test_the_gate_itself_rejects_a_confidence_a_provider_would_not_give(value):
    first = {"d1-2b": Choice("C6", 0.8), "d3-nano": Choice("C6", value)}
    assert gates.first_agreement(first, threshold=0.75) == gates.Gate(False, None, "confidence_invalid")
