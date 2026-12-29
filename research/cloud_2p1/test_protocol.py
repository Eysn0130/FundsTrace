"""No model accuracy assertions. Fixed scripts isolate transport effects."""
import json
from types import SimpleNamespace

import pytest
from app.services import desktop_model_trial as trial
from app.services.decisions import card_queue, import_columns
from . import books, cards, examples, mapping, wire


def test_choice_order_is_the_only_changed_factor():
    first, _ = cards.pair(books.pairs()["p02"])
    order = dict(reversed(first.options.items()))
    second = SimpleNamespace(text=first.text, question=first.question, options=order)
    results = [wire.probe(packet, (("R2", .9), ("R3", .91)), "DEFER") for packet in (first, second)]
    a, b = results
    assert a["wire"] != b["wire"] and json.loads(a["wire"]) == json.loads(b["wire"])
    assert list(a["script"]) == list(b["script"]) == ["d1-2b", "d3-nano"]
    assert a["blind"]["schema"]["properties"]["choice"]["enum"] == list(first.options)
    assert b["blind"]["schema"]["properties"]["choice"]["enum"] == list(order)
    assert a["gate"] == b["gate"]


def test_stale_receipt_cannot_be_disclosed():
    from app.services.decisions import review
    packet = mapping.material(examples.MIX)
    with wire.scripted([("NEW", .91), ("NONE", .9)]) as (provider, recorded):
        result = import_columns.answer(provider, packet)
        provider.host = SimpleNamespace(available=lambda: None)
        provider.review_counterparty = lambda *a, **kw: {"choice": "direction"}
        body = recorded["d1-2b"][0][1]
        with pytest.raises(trial.ProviderError):
            trial.first_review(provider, result, body, None, after_blind=True)
        reviewed = review.with_review(provider, result, packet.text, packet.question, packet.options,
                                      threshold=import_columns.THRESHOLD, abstain=("NONE",))
        with pytest.raises(trial.ProviderError):
            trial.first_review(provider, reviewed, body+b" ", None, after_blind=True)
        assert trial.first_review(provider, reviewed, body, None, after_blind=True)
        with pytest.raises(trial.ProviderError):
            trial.first_review(provider, reviewed, body, None, after_blind=True)


def test_unknown_option_stops_before_second():
    with wire.scripted([("unoffered", .99), ("NEW", .99)]) as (provider, recorded):
        with pytest.raises(trial.ProviderError):
            import_columns.answer(provider, mapping.material(examples.MIX))
        assert len(recorded["d1-2b"]) == 1 and recorded["d3-nano"] == []


def test_no_provable_option_means_no_delivery():
    packet, inquiry = cards.pair(books.pairs()["p02"])
    with wire.scripted([("R2", .99), ("R2", .99)]) as (provider, recorded):
        checked = []
        def reject(code):
            checked.append(code)
            return "insufficient"
        status = card_queue._answer(provider, packet.text, packet.question, packet.options, inquiry.dossier.digest,
                                    {}, {}, {}, lambda: True, reject, inquiry=inquiry, precheck=True)
        assert checked == ["R2", "R3"] and status == "proof_failed"
        assert not any(recorded.values())


def test_status_contract_separates_missing_and_contradicted_evidence():
    from app.services.decisions import claims
    from . import harness, windows
    with pytest.raises(ValueError, match="^unregistered verification status$"):
        claims.checked("unsupported")
    cases = windows.sample()
    for code, status in {"RANGE": "supported", "R1": "refuted", "R2": "refuted",
                         "ALL": "refuted", "DEFER": "insufficient"}.items():
        assert claims.checked(harness.window_check(cases["t02"], code)).status == status
        assert claims.checked(harness.window_check(cases["t04"], code)).status == "insufficient"


@pytest.mark.parametrize("domain", ["import", "pair", "trace"])
def test_single_and_two_native_deliveries_and_threshold_boundary(domain):
    from . import windows
    packet, code = {
        "import": (mapping.material(examples.MIX), "direction"),
        "pair": (cards.pair(books.pairs()["p02"])[0], "R2"),
        "trace": (cards.destination(windows.sample()["t02"])[0], "ALL"),
    }[domain]
    votes = [(code, .75), (code, .92)]
    singles = wire.single_controls(packet, votes)
    accepted = wire.probe(packet, votes)
    below = wire.probe(packet, [(code, .7499), votes[1]])
    assert accepted["gate"]["passed"] and below["gate"]["reason"] == "confidence_below_gate"
    assert accepted["wire"] == below["wire"]
    for tag in ("d1-2b", "d3-nano"):
        assert singles[tag]["request_sha256"] == accepted["transport"][tag]["request_sha256"]
        assert singles[tag]["other_requests"] == 0
