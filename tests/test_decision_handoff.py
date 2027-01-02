"""The reviewer sees transport-checked first answers only after its blind turn."""
from types import SimpleNamespace
from hashlib import sha256
import json

import pytest

from app.services import desktop_model_trial as trial
from app.services.decisions import gates, investigate, queue, review
from test_official_review_tools import GROUP, _schema, calls
from test_official_review_transport import _model, _reply, gate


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
    assert "原生响应" not in inquiry


def _raw(tag, choice, confidence):
    return json.dumps({"model": tag, "answers": {"choice": {"type": "choice", "choice": choice,
                      "confidence": confidence, "probabilities": {choice: .8, "DEFER": .2}}},
                       "usage": {"input_tokens": 41, "output_tokens": 0}})


def _response(raw):
    return _reply(raw.encode(), mime="application/json")


def _vote(provider, active):
    first = trial.first_answers(provider, TEXT, QUESTION, OPTIONS, active)
    return queue.Decision(gates.first_agreement(first, threshold=.75), first, {}, "c" * 64)


def _blind(provider, vote, active):
    return review.with_review(provider, vote, TEXT, QUESTION, OPTIONS, threshold=.75, abstain=("DEFER",),
                              active=active)


def _inquire(provider, vote, active, case, options=OPTIONS):
    from app.services.decisions.evidence import Finding, Tool
    tool = Tool(80, lambda *_: Finding("合成原格", {}, (("table.csv", 2, 2),), False), "查原格", _schema())
    return investigate.agent(provider, vote, TEXT, QUESTION, options, {GROUP: tool}, {GROUP: tool.target_schema},
                             {"case_id": int(case)}, active)


def test_yield_keeps_checked_replies_but_not_the_blind_grant(make_case):
    one, two = _raw("d1-2b", "direction", .95), _raw("d3-nano", "status", .8)
    case, store = make_case(), {}
    blind = gate.says({"choice": "DEFER"})
    replies = [blind, calls(GROUP, "G1"), gate.says({"answer": "DEFER"})]
    with (gate._model([_response(one)]) as (p, a), gate._model([_response(two)]) as (q, b),
          _model([blind], {"d1-2b": ("127.0.0.1", p), "d3-nano": ("127.0.0.1", q)}) as (first, prior),
          _model(replies) as (again, seen)):
        def live():
            return True

        with trial.keeping_first_answers(store, "rt-1"):
            old = _blind(first, _vote(first, live), live)
        assert _inquire(first, old, live, case).reason == "stale" and len(prior) == 1
        with trial.keeping_first_answers(store, "rt-1"):
            vote = _vote(again, live)
            assert _inquire(again, vote, live, case).reason == "stale" and not seen
            current = _blind(again, vote, live)
            assert _inquire(again, old, live, case).reason == "stale"
            assert _inquire(again, current, lambda: True, case).reason == "stale"
            reordered = dict(reversed(OPTIONS.items()))
            assert _inquire(again, current, live, case, reordered).reason == "stale" and len(seen) == 1
            result = _inquire(again, current, live, case)
            assert result.terminal_matched and result.answer == "DEFER"
            assert _inquire(again, current, live, case).reason == "stale"
        assert len(a) == len(b) == 1 and a.raw == b.raw and len(seen) == 3
        assert all("probabilities" not in attempt[0]["messages"][0]["content"] for attempt in (prior, seen))
        prompt = seen[1]["messages"][0]["content"]
        assert all(f"{tag} 原生响应 JSON\n{raw}\n" in prompt for tag, raw in zip(trial._FIRST, (one, two)))
        assert again.official_review_receipt["firsts"] == first.first_transport
        for obj in (store, current, first.first_transport, again.official_review_receipt, result.counts):
            assert not any(word in repr(obj) for word in ("probabilities", TEXT, "计量标志"))


@pytest.mark.parametrize("unexpected", ["role", "foreign", "duplicate", "extra", "bad_score"])
def test_unbound_native_fields_never_reach_the_review_or_ticket(unexpected):
    one = _raw("d1-2b", "direction", .95)
    two = _raw("d3-nano", "status", .8)
    bad = {"role": two.replace("d3-nano", "d1-2b"),
           "foreign": two.replace("DEFER", "SYN-PRIVATE"),
           "duplicate": two.replace('"model":', '"model":"SYN-PRIVATE","model":'),
           "extra": two.replace('"type":', '"text":"SYN-PRIVATE","type":'),
           "bad_score": two.replace("0.2", "NaN")}[unexpected]
    store = {}
    with (gate._model([_response(one)]) as (p, a), gate._model([_response(bad)]) as (q, b),
          _model([], {"d1-2b": ("127.0.0.1", p), "d3-nano": ("127.0.0.1", q)}) as (provider, seen),
          trial.keeping_first_answers(store, "rt-1"), pytest.raises(trial.ProviderError) as stopped):
        _vote(provider, lambda: True)
    assert len(a) == len(b) == 1 and not store and not seen and not seen.tokenized
    assert provider.official_review_receipt is None
    assert "SYN-PRIVATE" not in repr((stopped.value, provider.first_transport))


@pytest.mark.parametrize("stop", ["revoked", "budget", "receipt"])
def test_checked_pair_has_no_investigation_fallback_or_second_use(make_case, stop):
    one = _raw("d1-2b", "direction", .95)
    two = _raw("d3-nano", "status", .8)
    if stop == "budget":
        # Valid, bounded HTTP body, too big to fit the investigation. No truncation or summary retry.
        two = two.replace('"usage":', '"usage":' + " " * 64_000)
    case, allowed = make_case(), True

    def live():
        return allowed

    with (gate._model([_response(one)]) as (p, a), gate._model([_response(two)]) as (q, b),
          _model([gate.says({"choice": "DEFER"})],
                 {"d1-2b": ("127.0.0.1", p), "d3-nano": ("127.0.0.1", q)}) as (provider, seen),
          trial.keeping_first_answers({}, "rt-1")):
        current = _blind(provider, _vote(provider, live), live)
        assert len(a) == len(b) == len(seen) == 1 and current.review == "DEFER"
        allowed = stop != "revoked"
        if stop == "receipt":
            provider.first_transport["d3-nano"]["input_tokens"] += 1
        result = _inquire(provider, current, live, case)
        assert result.reason == ("input_over_budget" if stop == "budget" else "stale")
        assert not result.terminal_matched
        allowed = True
        if stop == "receipt":
            provider.first_transport["d3-nano"]["input_tokens"] -= 1
        assert _inquire(provider, current, live, case).reason == "stale"
        assert len(seen) == 1 and all("probabilities" not in text for text in seen.tokenized)


def test_a_review_of_formed_first_answers_names_no_first_request_and_checks_no_first_answer(make_case):
    """The two first models were asked what a heading names; the first answers of the review's own question were
    formed by the program. Nobody answered that question before the review, and its opening says so."""
    from app.services.decisions import heading_meaning
    from app.services.decisions.evidence import Tool

    schema = {"type": "object", "required": [], "properties": {}, "additionalProperties": False}
    case = int(make_case())

    def opening(wrap):
        p = Recording()
        heading_meaning.ask(p, heading_meaning.PARTY_ACCOUNT, [("往来号码", "several")], lambda: True)
        assert p.first_transport == {}  # the heading question's exchange is not the review's
        first = wrap({"d1-2b": trial.Choice("direction", .95), "d3-nano": trial.Choice("status", .73)})
        vote = gates.first_agreement(first, threshold=.75, abstain=("DEFER",))
        blind = review.with_review(p, queue.Decision(vote, first, {}, "c" * 64), TEXT, QUESTION, OPTIONS,
                                   threshold=.75, abstain=("DEFER",))
        result = investigate.agent(p, blind, TEXT, QUESTION, OPTIONS, {"look": Tool(80, None, "合成", schema)},
                                   {"look": schema}, {"case_id": case}, lambda: True)
        assert result.reason == "investigation_unserved"
        return p.prompts[1]

    formed, plain = opening(heading_meaning.Formed), opening(dict)
    assert formed.startswith("本题 state 原文\n" + TEXT + "\n本题 questions JSON\n")
    for word in ("首判请求", "核对首判", "direction（", "0.95", "0.73"):
        assert word not in formed, word
    assert "首判候选：[]" in formed and "逐项核对列、对象、尺度或缺位，选项能否覆盖原问。仅用所列工具查证。" in formed
    # Every other investigation opens as it did.
    assert plain.startswith("首判请求 state 原文\n" + TEXT + "\n首判请求 questions JSON\n")
    assert "逐项核对首判是否误读列" in plain and "首判候选：[]" not in plain


@pytest.mark.parametrize("mode", ["expired", "changed-first", "changed-second", "changed-final", "withdrawn"])
def test_no_reusable_partial_receipt_or_past_lease_can_supply_an_answer(mode):
    options = dict(OPTIONS)
    store, calls = {}, []
    one, two = _raw("d1-2b", "direction", .95), _raw("d3-nano", "status", .8)

    def live():
        calls.append(True)
        if len(calls) == {"changed-first": 2, "changed-second": 4, "changed-final": 5}.get(mode):
            options["direction"] = "另一项"
        return mode != "withdrawn" or len(calls) < 3

    with (gate._model([_response(one)]) as (p, a), gate._model([_response(two)]) as (q, b),
          _model([], {"d1-2b": ("127.0.0.1", p), "d3-nano": ("127.0.0.1", q)}) as (provider, seen),
          trial.keeping_first_answers(store, "current")):
        if mode == "expired":
            assert trial.first_answers(provider, TEXT, QUESTION, options, live)
            provider.preempt()
        if mode == "withdrawn":
            assert trial.first_answers(provider, TEXT, QUESTION, options, live) is None
        else:
            with pytest.raises(trial.ProviderError):
                trial.first_answers(provider, TEXT, QUESTION, options, live)
        assert not provider.first_transport and provider._first_review is None
        assert not seen and not provider._flights
        if mode == "expired":
            assert len(a) == len(b) == 1 and store
        else:
            assert not store
