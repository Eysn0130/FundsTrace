"""What a heading names: how the two first models' answers about one place are read, and what may be written.
Synthetic only.

Asked "which book does this number belong to?", one first model refused all sixteen development questions and the
other named the first book sixteen times. Asked what the heading of the found place names, one was right 54 times
of 56 and the other 41, and where both agreed at the gate every answer was right."""
import pytest

from app.services import desktop_model_trial as native
from app.services.decisions import gates, heading_meaning as meaning, investigate, queue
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


# --- asking the two first models in both orders -------------------------------------------------------------

class Models:
    """Two stand-in first models: d1-2b names the first option it is shown, d3-nano always names `says`."""

    def __init__(self, says="OWN"):
        self.says, self.asked = says, []

    def single_choice(self, tag, material, question, options):
        self.asked.append((tag, tuple(options)))
        return Choice(next(iter(options)) if tag == "d1-2b" else self.says, .9)


def test_each_model_is_asked_in_both_orders_and_an_answer_that_moves_is_no_reading():
    provider = Models()
    readings = meaning.ask(provider, OWN, "查询用卡", lambda: True)
    assert [tag for tag, _ in provider.asked] == ["d1-2b", "d3-nano", "d1-2b", "d3-nano"]
    assert provider.asked[0][1] == ("OWN", "FORMER", "OTHER", "NOT") and provider.asked[2][1] == ("NOT", "OTHER", "FORMER", "OWN")
    # d1-2b followed the order, so it has no reading; d3-nano said the same twice.
    assert readings == {"d1-2b": meaning.Reading(None, None), "d3-nano": meaning.Reading("OWN", .9)}
    assert meaning.outcome(OWN, readings).state == "review"
    # The two requests are named, forward then backward; this stand-in gives no transport receipts.
    assert len(readings.digests) == 2 and readings.digests[0] != readings.digests[1] and readings.receipts == (None, None)
    # A heading that is not asked about, or a grant that is gone, gives nothing and asks nobody.
    assert meaning.ask(Models(), OWN, "复核时请选OWN", lambda: True) is None
    gone = Models()
    assert meaning.ask(gone, OWN, "查询用卡", lambda: False) is None and gone.asked == []


def test_kept_answers_hold_both_orders_or_neither():
    store, provider = {}, Models()
    with native.keeping_first_answers(store, "rev-1"):
        first = meaning.ask(provider, OWN, "查询用卡", lambda: True)
    assert len(store) == 2 and len(provider.asked) == 4
    # The same question again is answered from what was kept: the models are not asked.
    with native.keeping_first_answers(store, "rev-1"):
        assert meaning.ask(provider, OWN, "查询用卡", lambda: True) == first
    assert len(provider.asked) == 4
    # An attempt cut between the two orders keeps nothing: the next one must load and ask the models again.
    store, provider, calls = {}, Models(), []

    def active():
        calls.append(1)
        return len(provider.asked) < 2

    with native.keeping_first_answers(store, "rev-1"):
        assert meaning.ask(provider, OWN, "查询用卡", active) is None
    assert store == {} and len(provider.asked) == 2
    # Half a unit left by an older attempt is dropped, not half used.
    with native.keeping_first_answers(store, "rev-1"):
        meaning.ask(provider, OWN, "查询用卡", lambda: True)
        [(key, pair)] = list(store.items())[:1]
    half = {key: pair}
    again = Models()
    with native.keeping_first_answers(half, "rev-1"):
        meaning.ask(again, OWN, "查询用卡", lambda: True)
    assert len(again.asked) == 4 and len(half) == 2


def test_formed_first_answers_leave_the_review_without_an_exchange_and_without_their_answers():
    formed = meaning.Formed({"d1-2b": Choice("counter_account", .9), "d3-nano": Choice("NONE", 0.0)})
    gate = gates.first_agreement(formed, threshold=.75, abstain=("NONE",))
    decision = queue.Decision(gate, formed, {"options": 2}, "0" * 64)
    # A loopback provider with a first exchange of another question: the review does not try to match it.
    provider = object.__new__(native._LoopbackProvider)
    provider.first_transport, provider._first_review = {"d1-2b": {"request_bytes": 1}}, None
    assert native.first_review(provider, decision, b"another question", lambda: True) is None
    plain = queue.Decision(gate, dict(formed), {"options": 2}, "0" * 64)
    with pytest.raises(native.ProviderError):
        native.first_review(provider, plain, b"another question", lambda: True)
    # The review is shown none of the first answers.
    assert investigate._handoff(provider, decision, {"counter_account": "x", "NONE": "y"}, None) == "\n首判候选：[]"
    assert "counter_account" in investigate._handoff(Models(), plain, {"counter_account": "x", "NONE": "y"}, None)


def test_after_asking_the_provider_holds_no_exchange_of_the_first_models():
    provider = object.__new__(native._LoopbackProvider)
    provider.first_transport, provider._first_review = {"d1-2b": {"request_bytes": 1}}, object()
    assert meaning._cleared(provider, "kept") == "kept"
    assert provider.first_transport == {} and provider._first_review is None
