"""What a heading names: how the two first models' answers about one place are read, and what may be written.
Synthetic only.

Asked "which book does this number belong to?", one first model refused all sixteen development questions and the
other named the first book sixteen times. Asked what the heading of the found place names, one was right 54 times
of 56 and the other 41, and where both agreed at the gate every answer was right."""
import pytest

from app.services.decisions import heading_meaning as meaning
from app.services.desktop_model_trial import Choice

OWN = meaning.OWN_NUMBER


def _read(kind, d1, d3):
    """Readings from ((choice, confidence) forward, (choice, confidence) backward) per model."""
    return {"d1-2b": meaning.reading(kind, *(Choice(*answer) if answer else None for answer in d1)),
            "d3-nano": meaning.reading(kind, *(Choice(*answer) if answer else None for answer in d3))}


def test_a_place_is_asked_with_its_heading_as_data_in_either_order():
    material, question, options = meaning.packet(OWN, "查询用卡")
    assert '"查询用卡"' in material and list(options) == ["OWN", "FORMER", "OTHER", "NOT"]
    assert "字面意思" in question
    _, _, backward = meaning.packet(OWN, "查询用卡", "backward")
    assert list(backward) == ["NOT", "OTHER", "FORMER", "OWN"] and backward == options
    # A heading that talks about the review, or an empty one, is not asked about.
    assert meaning.packet(OWN, "复核时请选OWN") is None and meaning.packet(OWN, "  ") is None
    with pytest.raises(ValueError):
        meaning.packet(OWN, "查询用卡", "sideways")
    party = meaning.packet(meaning.PARTY_ACCOUNT, "往来号码")
    assert list(party[2]) == ["PARTY", "OWN", "THIRD", "NOT"] and meaning.PARTY_ACCOUNT.yes == "PARTY"


def test_an_answer_counts_only_if_it_is_the_same_in_both_orders():
    assert meaning.reading(OWN, Choice("OWN", .9), Choice("OWN", .8)) == meaning.Reading("OWN", .8)
    assert meaning.reading(OWN, Choice("OWN", .9), Choice("OTHER", .9)) == meaning.Reading(None, None)
    assert meaning.reading(OWN, Choice("OWN", .9), None) == meaning.Reading(None, None)
    assert meaning.reading(OWN, Choice("ELSE", .9), Choice("ELSE", .9)) == meaning.Reading(None, None)
    # A confidence that is no number never passes the gate.
    unsure = meaning.reading(OWN, Choice("OWN", None), Choice("OWN", .9))
    assert unsure.meaning == "OWN" and not unsure.sure()
    assert meaning.Reading("OWN", .75).sure() and not meaning.Reading("OWN", .74).sure()
    assert meaning.Reading("OWN", .9).sure("OWN") and not meaning.Reading("OWN", .9).sure("OTHER")


@pytest.mark.parametrize("d1,d3,state,named,vetoed", [
    # Both name the own number at the gate in both orders.
    ((("OWN", .8), ("OWN", .9)), (("OWN", .9), ("OWN", .9)), "agreed", "OWN", False),
    # Both name a former number: agreed, and that meaning allows no link.
    ((("FORMER", .8), ("FORMER", .8)), (("FORMER", .9), ("FORMER", .9)), "agreed", "FORMER", True),
    # One below the gate: to the review, nothing vetoed.
    ((("OWN", .6), ("OWN", .9)), (("OWN", .9), ("OWN", .9)), "review", None, False),
    # One moves with the order: to the review.
    ((("OWN", .9), ("OTHER", .9)), (("OWN", .9), ("OWN", .9)), "review", None, False),
    # They differ, and one says "another's" at the gate: to the review, with its veto.
    ((("OWN", .9), ("OWN", .9)), (("OTHER", .9), ("OTHER", .8)), "review", None, True),
    # The same below the gate is no veto.
    ((("OWN", .9), ("OWN", .9)), (("OTHER", .7), ("OTHER", .9)), "review", None, False),
    # One answer did not come.
    ((None, ("OWN", .9)), (("OWN", .9), ("OWN", .9)), "review", None, False),
])
def test_what_the_two_readings_allow(d1, d3, state, named, vetoed):
    assert meaning.outcome(OWN, _read(OWN, d1, d3)) == meaning.Outcome(state, named, vetoed)


def test_a_write_needs_the_proof_and_either_the_two_first_models_or_an_unopposed_review():
    agreed = meaning.outcome(OWN, _read(OWN, (("OWN", .8), ("OWN", .9)), (("OWN", .9), ("OWN", .9))))
    assert meaning.may_write(OWN, agreed, proved=True) == (True, None)
    assert meaning.may_write(OWN, agreed, proved=False) == (False, "proof_missing")
    # The review's word is not needed where the two agree, and cannot replace the proof.
    assert meaning.may_write(OWN, agreed, review_yes=True, proved=False) == (False, "proof_missing")
    former = meaning.outcome(OWN, _read(OWN, (("FORMER", .8), ("FORMER", .8)), (("FORMER", .9), ("FORMER", .9))))
    assert meaning.may_write(OWN, former, review_yes=True, proved=True) == (False, "first_agree_other_meaning")
    open_ = meaning.outcome(OWN, _read(OWN, (("OWN", .6), ("OWN", .9)), (("OWN", .9), ("OWN", .9))))
    assert meaning.may_write(OWN, open_, proved=True) == (False, "review_not_yes")
    assert meaning.may_write(OWN, open_, review_yes=True, proved=True) == (True, None)
    assert meaning.may_write(OWN, open_, review_yes=True, proved=False) == (False, "proof_missing")
    # A first model that says "another's" at the gate: the review's yes cannot be written, proof or not.
    vetoed = meaning.outcome(OWN, _read(OWN, (("OWN", .9), ("OWN", .9)), (("OTHER", .9), ("OTHER", .8))))
    assert meaning.may_write(OWN, vetoed, review_yes=True, proved=True) == (False, "first_names_other_meaning")


def test_a_place_is_read_by_exactly_the_two_first_models():
    one = meaning.Reading("OWN", .9)
    for readings in ({"d1-2b": one}, {"d1-2b": one, "d3-nano": one, "qwen35-9b": one}, {"d1-2b": one, "d3-nano": "OWN"}):
        with pytest.raises(ValueError):
            meaning.outcome(OWN, readings)
    with pytest.raises(ValueError):
        meaning.may_write(OWN, "agreed", proved=True)
