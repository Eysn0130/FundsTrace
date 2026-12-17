"""The shared shape of a domain's check of a model conclusion, and the calibration table that opens a unit."""
from dataclasses import replace
import json

import pytest

from app import db
from app.services.decisions import calibration, card_queue, claims, gates, queue
from app.services.desktop_model_trial import Choice
from test_product_card_queue import TEST_POLICY, _settled, _test_card, _trace, calibrate, local  # noqa: F401

DIGEST = "a" * 64
claims.register_kinds({"synthetic_sole_row"})
FACT = claims.Fact("synthetic_sole_row", ((1, 7), (2, 9, 4)), {"rows": 1}, DIGEST)


def test_a_supported_claim_leaves_no_rival_standing():
    held = claims.Verified("supported", "PAIR-SAME", "closed_side", facts=(FACT,),
                           exclusions=(claims.Exclusion("row:R2", FACT), claims.Exclusion("absent:payee", FACT)),
                           scope_digest=DIGEST)
    assert claims.checked(held) is held and held.supported
    assert claims.counts(held) == {"claim_rivals": 2, "claim_excluded": 2, "claim_facts": 1}
    open_rival = held._replace(exclusions=(claims.Exclusion("row:R2", None),))
    with pytest.raises(ValueError):
        claims.checked(open_rival)
    waiting = claims.checked(open_rival._replace(status="insufficient", path=None, reason="rival_unexcluded"))
    assert not waiting.supported and claims.counts(waiting)["claim_excluded"] == 0


@pytest.mark.parametrize("value", [
    "proved",                                                                   # not a registered status
    claims.Verified("supported", "PAIR-SAME", "closed_side", reason="proof_failed"),   # a refusal beside support
    claims.Verified("insufficient", "PAIR-SAME", "closed_side"),                # a path without support
    claims.Verified("supported", None, "closed_side"),                          # a path without a claim type
    claims.Verified("supported", "PAIR-SAME", "closed_side",
                    facts=(claims.Fact("unregistered_kind", (), {}, DIGEST),)),
    claims.Verified("supported", "PAIR-SAME", "closed_side",
                    facts=(FACT._replace(numbers={"amount": "100.00"}),)),      # a value where a count belongs
    claims.Verified("supported", "PAIR-SAME", "closed_side",
                    facts=(FACT._replace(places=(("member", ("nested",)),)),)),
    claims.Verified("supported", "PAIR-SAME", "closed_side",
                    exclusions=(claims.Exclusion("第五行", FACT),)),
])
def test_a_malformed_check_is_refused(value):
    with pytest.raises(ValueError):
        claims.checked(value)


def test_an_earlier_status_string_is_still_a_check():
    assert claims.checked("supported").supported
    assert not claims.checked("refuted").supported and claims.checked("insufficient").claim is None


def _entry(**changes):
    entry = calibration.Entry("pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", "review-agent-v7", 0.8, 0.9,
                              40, 0, DIGEST)
    return entry._replace(**changes)


def test_nothing_is_calibrated_until_an_entry_is_reviewed():
    assert calibration.ENTRIES == ()
    assert calibration.lookup("pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", "review-agent-v7") is None


def test_an_entry_opens_exactly_its_own_unit():
    entry = _entry()
    found = lambda **key: calibration.lookup(**{"domain": "pair", "claim": "PAIR-SAME", "path": "closed_side",
                                                "question": "mirror-claim-v1", "model": "review-agent-v7", **key},
                                             entries=(entry,))
    assert found() is entry
    for other in ({"domain": "trace"}, {"claim": "PAIR-COUNT"}, {"path": "exclusive_number"},
                  {"question": "mirror-claim-v2"}, {"model": "review-agent-v8"}):
        assert found(**other) is None


@pytest.mark.parametrize("changes", [
    {"holdout_errors": 1}, {"holdout_adopted": 0}, {"first_threshold": 0}, {"review_threshold": 1.2},
    {"set_sha256": "unsealed"}, {"domain": "canvas"}, {"action": "merge"}, {"question": ""},
])
def test_an_entry_needs_a_clean_sealed_held_out_run(changes):
    with pytest.raises(ValueError):
        calibration.lookup("pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", "review-agent-v7",
                           entries=(_entry(**changes),))


def test_two_entries_cannot_claim_one_unit():
    with pytest.raises(ValueError):
        calibration.lookup("pair", "PAIR-SAME", "closed_side", "mirror-claim-v1", "review-agent-v7",
                           entries=(_entry(), _entry(first_threshold=0.9)))


class _Agreeing:
    confidence = .98

    def single_choice(self, tag, material, question, options):
        return Choice("C7", self.confidence)


UNIT = ("trace", "syn-question:card-v4", "rt-synthetic:review-v1")


def _unit_entry(**changes):
    entry = calibration.Entry("trace", "TRACE-DEST", "synthetic_path", UNIT[1], UNIT[2], .75, .90, 40, 0, DIGEST)
    return entry._replace(**changes)


def _ask(check, unit=UNIT, provider=None):
    return card_queue._answer(provider or _Agreeing(), "材料", "问题", {"C7": "第 7 列", card_queue._ABSTAIN: "待核"},
                              DIGEST, {}, {}, {"case_id": 1}, lambda: True, lambda code: check, unit)


HELD = claims.Verified("supported", "TRACE-DEST", "synthetic_path", facts=(FACT,),
                       exclusions=(claims.Exclusion("column:6", FACT),), scope_digest=DIGEST)


def test_an_empty_table_adopts_nothing():
    assert calibration.ENTRIES == ()
    decision = _ask(HELD)
    assert (decision.gate.passed, decision.gate.reason) == (False, "first_vote_unmeasured")
    assert calibration.binding(*UNIT) == "unmeasured" and not calibration.reviews_measured(*UNIT)


@pytest.mark.parametrize("unit", [
    ("trace", "syn-question:card-v4|tools-v2", UNIT[2]),     # another question version
    ("trace", UNIT[1], "rt-other:review-v1"),                # another model configuration
    ("pair", UNIT[1], UNIT[2]),                              # another domain
    ("trace", UNIT[1], None),                                # a runtime that cannot name its revision
    None,                                                    # no unit at all
])
def test_an_entry_opens_only_its_own_question_and_model(monkeypatch, unit):
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(),))
    assert _ask(HELD).gate.passed
    decision = _ask(HELD, unit)
    assert (decision.gate.passed, decision.gate.reason) == (False, "first_vote_unmeasured")


@pytest.mark.parametrize("check", [
    "supported",                                                         # the earlier bare status names no unit
    HELD._replace(path=None),                                            # a claim type without its path
    HELD._replace(path="other_path"),                                    # another path of the same claim type
    HELD._replace(claim="TRACE-INTERVAL"),                               # another claim type on the same path
])
def test_only_the_checked_claim_type_and_path_open_the_unit(monkeypatch, check):
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(),))
    decision = _ask(check)
    assert (decision.gate.passed, decision.gate.reason) == (False, "first_vote_unmeasured")


def test_the_binding_changes_with_the_entries_of_its_unit():
    entry = _unit_entry()
    assert calibration.binding(*UNIT, entries=(entry,)) != "unmeasured"
    assert (calibration.binding(*UNIT, entries=(entry,))
            != calibration.binding(*UNIT, entries=(entry._replace(first_threshold=.8),)))
    # An entry of another question or model leaves this unit's binding alone.
    assert calibration.binding(*UNIT, entries=(entry._replace(model="rt-other:review-v1"),)) == "unmeasured"
    assert calibration.reviews_measured(*UNIT, entries=(entry,))
    assert not calibration.reviews_measured(*UNIT, entries=(entry._replace(review_threshold=None),))


def test_the_model_configuration_names_the_runtime_and_the_reviewer():
    class Runtime:
        def __init__(self, facts):
            self._facts = facts

        def facts(self):
            return self._facts

    synthetic = Runtime({"backend": "synthetic"})
    model = calibration.model_revision(synthetic, "review-v1")
    assert model.startswith("rt-") and model.endswith(":review-v1")
    assert calibration.model_revision(synthetic, "review-v2") != model
    assert calibration.model_revision(Runtime({"backend": "synthetic", "parameters_sha256": "b" * 64}),
                                      "review-v1") != model
    assert calibration.model_revision(Runtime({}), "review-v1") is None


def test_an_agreement_below_the_units_threshold_is_reviewed_not_adopted(monkeypatch):
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(first_threshold=.99),))
    decision = _ask(HELD)
    # No review host here: the weak agreement is left for review, never adopted.
    assert not decision.gate.passed and decision.gate.reason == "confidence_below_gate"
    assert decision.review_gate is not None and not decision.review_gate.passed


def test_a_unit_threshold_below_the_routing_threshold_never_lowers_it(monkeypatch):
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(first_threshold=.5),))
    provider = _Agreeing()
    provider.confidence = .6
    decision = _ask(HELD, provider=provider)
    assert not decision.gate.passed and decision.gate.reason == "confidence_below_gate"


@pytest.mark.parametrize("check,passed,reason,kept", [
    (claims.Verified("supported", "TRACE-DEST", "synthetic_path", facts=(FACT,),
                     exclusions=(claims.Exclusion("column:6", FACT),), scope_digest=DIGEST),
     True, None, {"claim_rivals": 1, "claim_excluded": 1, "claim_facts": 1}),
    (claims.Verified("insufficient", "TRACE-DEST", reason="rival_unexcluded",
                     exclusions=(claims.Exclusion("column:6", None), claims.Exclusion("column:8", FACT))),
     False, "proof_failed", {"claim_rivals": 2, "claim_excluded": 1, "claim_facts": 0}),
    ("supported", False, "first_vote_unmeasured", {}),
])
def test_the_card_publishes_only_what_the_domain_check_supports(monkeypatch, check, passed, reason, kept):
    """The card reads the shared check; the receipt keeps its counts, never its places."""
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(),))
    decision = _ask(check)
    assert isinstance(decision, queue.Decision)
    assert (decision.gate.passed, decision.gate.reason) == (passed, reason)
    assert {key: value for key, value in decision.counts.items() if key.startswith("claim_")} == kept


def test_a_malformed_domain_check_never_publishes():
    with pytest.raises(ValueError):
        _ask("proved")


def test_claim_counts_reach_the_attempt_receipt(client, make_case, local, monkeypatch):  # noqa: F811
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    calibrate(monkeypatch, runtime, "trace", "TRACE-DEST", "synthetic_path", card_queue.question_version(TEST_POLICY))
    held = HELD
    original = card_queue._answer
    monkeypatch.setattr(card_queue, "_answer", lambda *args: original(
        *args[:9], lambda code: held if claims.checked(args[9](code)).supported else "refuted", *args[10:]))
    _test_card(client, cid, anchor, target)
    row = _settled(client, cid, "trace")
    assert row["outcome"] == "adopted" and len(runtime.published) == 1
    counts = json.loads(row["counts_json"])
    assert (counts["claim_rivals"], counts["claim_excluded"], counts["claim_facts"]) == (1, 1, 1)
    assert not db.q_raw("select 1 from model_attempts where case_id=? and counts_json like '%synthetic_sole_row%'", [cid])


def test_the_question_version_names_every_part_it_depends_on_in_order():
    from app.services.decisions import card_queue

    assert card_queue.question_version("mirror-pairs-v31") == "mirror-pairs-v31:card-v4"
    assert (card_queue.question_version("trace-v3", "trace-dossier-v1", "evidence-trace-v3", "verdict-v1")
            == "trace-v3:card-v4|trace-dossier-v1|evidence-trace-v3|verdict-v1")
    # Another tool set is another question.
    assert card_queue.question_version("p", "a", "b") != card_queue.question_version("p", "a", "c")
    for bad in ("", "a|b", 3):
        with pytest.raises(ValueError):
            card_queue.question_version("p", bad)


class _Split:
    """Two first answers on different options, each sure of its own."""
    def __init__(self, choices):
        self.choices = choices

    def single_choice(self, tag, material, question, options):
        return Choice(self.choices[tag], self.choices.get("confidence", .98))


def _investigated(monkeypatch, vote, answer, confidence):
    """A review round that names `vote` (two of three) and an investigation that ends on `answer`."""
    from types import SimpleNamespace
    from app.services.decisions import investigate, review

    def with_review(provider, decision, *args, **kwargs):
        named = gates.review_vote(decision.first, vote, threshold=card_queue._THRESHOLD, abstain=("DEFER",))
        return replace(decision, review=vote, review_gate=named)

    monkeypatch.setattr(review, "with_review", with_review)
    monkeypatch.setattr(investigate, "agent", lambda *args, **kwargs: SimpleNamespace(
        reason=None, answer=answer, confidence=confidence, counts={}))


def _ask_split(check, first=None):
    options = {"C7": "第 7 列", "C8": "第 8 列", card_queue._ABSTAIN: "待核"}
    provider = _Split(first or {"d1-2b": "C7", "d3-nano": "C8"})
    return card_queue._answer(provider, "材料", "问题", options, DIGEST, {}, {}, {"case_id": 1}, lambda: True,
                              check, UNIT)


@pytest.mark.parametrize("confidence,passed,reason", [
    (.7, False, "confidence_below_gate"),   # above the unit's .5, below the routing .75
    (.8, True, None),
])
def test_the_investigation_threshold_never_falls_below_the_routing_threshold(monkeypatch, confidence, passed, reason):
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(review_threshold=.5),))
    _investigated(monkeypatch, "C8", "C7", confidence)
    decision = _ask_split(lambda code: HELD if code == "C7" else "insufficient")
    assert (decision.review_gate.passed, decision.review_gate.reason) == (passed, reason)


def test_each_lookup_reads_the_check_of_the_option_it_adopts(monkeypatch):
    """The review's two of three named C8, whose check holds in a calibrated unit but below its review
    threshold; the investigation then ended on C7, whose check holds on an uncalibrated path. C7 is
    looked up by its own check, never by C8's."""
    monkeypatch.setattr(calibration, "ENTRIES", (_unit_entry(review_threshold=.99),))
    _investigated(monkeypatch, "C8", "C7", .99)
    checks = {"C8": HELD, "C7": HELD._replace(path="other_path")}
    decision = _ask_split(lambda code: checks[code])
    assert (decision.review_gate.passed, decision.review_gate.reason) == (False, "review_vote_unmeasured")
