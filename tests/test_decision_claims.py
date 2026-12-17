"""The shared shape of a domain's check of a model conclusion, and the calibration table that opens a unit."""
from dataclasses import replace
import json

import pytest

from app import db
from app.services.decisions import calibration, card_queue, claims, gates, queue
from app.services.desktop_model_trial import Choice
from test_product_card_queue import TEST_POLICY, _settled, _test_card, _trace, local  # noqa: F401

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
    def single_choice(self, tag, material, question, options):
        return Choice("C7", .98)


@pytest.mark.parametrize("check,passed,reason,kept", [
    (claims.Verified("supported", "TRACE-DEST", "synthetic_path", facts=(FACT,),
                     exclusions=(claims.Exclusion("column:6", FACT),), scope_digest=DIGEST),
     True, None, {"claim_rivals": 1, "claim_excluded": 1, "claim_facts": 1}),
    (claims.Verified("insufficient", "TRACE-DEST", reason="rival_unexcluded",
                     exclusions=(claims.Exclusion("column:6", None), claims.Exclusion("column:8", FACT))),
     False, "proof_failed", {"claim_rivals": 2, "claim_excluded": 1, "claim_facts": 0}),
    ("supported", True, None, {}),
])
def test_the_card_publishes_only_what_the_domain_check_supports(check, passed, reason, kept):
    """The card reads the shared check; the receipt keeps its counts, never its places."""
    decision = card_queue._answer(_Agreeing(), "材料", "问题", {"C7": "第 7 列", card_queue._ABSTAIN: "待核"}, DIGEST,
                                  {}, {}, {"case_id": 1}, lambda: True, lambda code: check, (.75, .90))
    assert isinstance(decision, queue.Decision)
    assert (decision.gate.passed, decision.gate.reason) == (passed, reason)
    assert {key: value for key, value in decision.counts.items() if key.startswith("claim_")} == kept


def test_a_malformed_domain_check_never_publishes():
    with pytest.raises(ValueError):
        card_queue._answer(_Agreeing(), "材料", "问题", {"C7": "第 7 列", card_queue._ABSTAIN: "待核"}, DIGEST,
                           {}, {}, {"case_id": 1}, lambda: True, lambda code: "proved", (.75, .90))


def test_claim_counts_reach_the_attempt_receipt(client, make_case, local, monkeypatch):  # noqa: F811
    cid, anchor, target = _trace(client, make_case)
    runtime = local()
    held = claims.Verified("supported", "TRACE-DEST", "synthetic_path", facts=(FACT,),
                           exclusions=(claims.Exclusion("column:6", FACT),), scope_digest=DIGEST)
    original = card_queue._answer
    monkeypatch.setattr(card_queue, "_answer", lambda *args: original(
        *args[:9], lambda code: held if args[9](code) == "supported" else "refuted", *args[10:]))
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
