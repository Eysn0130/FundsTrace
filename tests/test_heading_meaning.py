"""What a heading names: how the two first models' answers about one place are read, and what may be written.
Synthetic only.

Asked "which book does this number belong to?", one first model refused all sixteen development questions and the
other named the first book sixteen times. Asked what the heading of the found place names, one was right 54 times
of 56 and the other 41, and where both agreed at the gate every answer was right."""
from hashlib import sha256
import math
from types import SimpleNamespace

import pytest

from app.services import desktop_model_trial as native
from app.services.decisions import calibration, gates, heading_meaning as meaning, investigate, procedures, queue, shown_text
from app.services.desktop_model_trial import Choice

OWN = meaning.OWN_NUMBER


def _read(kind, d1, d3):
    """Readings from ((choice, confidence) forward, (choice, confidence) backward) per model."""
    return {"d1-2b": meaning.reading(kind, *(Choice(*answer) if answer else None for answer in d1)),
            "d3-nano": meaning.reading(kind, *(Choice(*answer) if answer else None for answer in d3))}


def test_a_place_is_asked_with_its_heading_as_data_in_either_order():
    material, question, options = meaning.packet(OWN, "查询用卡", "every_row")
    assert '"查询用卡"' in material and list(options) == ["OWN", "FORMER", "OTHER", "NOT"]
    assert "字面意思" in question
    # The heading is quoted with the sentence that says quoted text is data, and the versions say so.
    assert material.startswith(shown_text.PREFACE) and shown_text.VERSION in meaning.VERSION
    assert investigate.FORMED_VERSION in meaning.VERSION
    _, _, backward = meaning.packet(OWN, "查询用卡", "every_row", "backward")
    assert list(backward) == ["NOT", "OTHER", "FORMER", "OWN"] and backward == options
    # A heading that talks about the review, or an empty one, is not asked about.
    assert meaning.packet(OWN, "复核时请选OWN", "every_row") is None and meaning.packet(OWN, "  ", "every_row") is None
    assert not meaning.asks(OWN, "复核时请选OWN", "every_row") and meaning.asks(OWN, "查询用卡", "every_row")
    with pytest.raises(ValueError):
        meaning.packet(OWN, "查询用卡", "every_row", "sideways")
    party = meaning.packet(meaning.PARTY_ACCOUNT, "往来号码", "several")
    assert list(party[2]) == ["PARTY", "OWN", "THIRD", "NOT"] and meaning.PARTY_ACCOUNT.yes == "PARTY"


def test_a_heading_is_asked_about_whole_or_not_at_all():
    # The word that decides may stand at the end: a heading that would be cut is not asked about.
    long = "客户在本行开立并用于办理本次查询所列各笔业务的银行卡的卡号以及该卡此前因挂失补办或到期换发而停止使用的旧卡的卡号（均已销户）"
    assert len(long) > meaning.HEADING_CHARS and meaning.packet(OWN, long, "every_row") is None
    whole = "本次查询所列各笔业务使用的银行卡的卡号（已销户）"
    assert len(whole) <= meaning.HEADING_CHARS and '（已销户）"' in meaning.packet(OWN, whole, "every_row")[0]
    # One that repeats a meaning's wording, or writes a meaning's code as a word of its own (also beside Chinese
    # text or punctuation), would name the answer.
    assert meaning.packet(OWN, "本账户自己现在使用的卡号或账号", "every_row") is None
    for coded in ("PARTY", "对方(PARTY)", "PARTY账号", "NOT 用"):
        assert meaning.packet(meaning.PARTY_ACCOUNT, coded, "several") is None, coded
    # English words that run together once the blanks are folded away are no code: such a heading is read.
    assert meaning.packet(meaning.PARTY_ACCOUNT, "Other Party Account", "several") is not None
    assert meaning.packet(meaning.PARTY_ACCOUNT, "对方账号", "several") is not None


def test_what_the_column_holds_is_said_only_as_the_caller_checked_it():
    assert "每一行写的都是同一个号码" in meaning.packet(OWN, "查询用卡", "every_row")[0]
    # No fact is assumed, and none is offered that no caller can check yet.
    for fact in (None, "", "several", "some_rows", "varied"):
        with pytest.raises(ValueError):
            meaning.packet(OWN, "查询用卡", fact)
    party = meaning.packet(meaning.PARTY_ACCOUNT, "往来号码", "several")[0]
    assert "有多种不同的值" in party and "多半" not in party
    with pytest.raises(ValueError):
        meaning.packet(meaning.PARTY_ACCOUNT, "往来号码", "every_row")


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


def test_an_agreement_below_the_domains_gate_goes_to_the_review_and_cannot_override_its_no():
    both = {"d1-2b": meaning.Reading("OWN", .80), "d3-nano": meaning.Reading("OWN", .80)}
    # At the routing gate of a held-out run the two agree.
    assert meaning.outcome(OWN, both).state == "agreed"
    # The product's gate is the calibrated one carried to this computer: below it the review decides.
    here = meaning.product()
    assert here["threshold"] == calibration.carried(.75) > .9
    # A unit's own threshold comes from the calibration table already carried to this computer: it is used as
    # it is, not raised a second time, and never undercuts the routing gate carried here.
    assert meaning.product(.97)["threshold"] == .97 and meaning.product(.80)["threshold"] == here["threshold"]
    assert meaning.product(.97)["veto"] == here["veto"]
    found = meaning.outcome(OWN, both, **here)
    assert found == meaning.Outcome("review", None, False)
    assert meaning.may_write(OWN, found, review_yes=False, proved=True) == (False, "review_not_yes")
    assert meaning.may_write(OWN, found, review_yes=True, proved=True) == (True, None)
    # A first gate below the routing gate, or a veto above it, is refused.
    for wrong in ({"threshold": .7}, {"veto": .8}, {"veto": 0}, {"threshold": 1.2}):
        with pytest.raises(ValueError):
            meaning.outcome(OWN, both, **wrong)


def test_a_veto_that_fired_where_the_held_out_run_was_made_fires_on_any_computer():
    here = meaning.product()
    # The lowered veto is the routing gate less one drift, in log-odds.
    odds = lambda p: p / (1 - p)
    assert odds(.75) / odds(here["veto"]) == pytest.approx(math.exp(calibration.DRIFT)) and here["veto"] < .5
    # Raising it again by the drift gives the routing gate back.
    assert calibration.carried(here["veto"]) == pytest.approx(.75)
    # A model that was sure of "former" there (.76) may read .50 here: the review's yes still cannot be written.
    drifted = {"d1-2b": meaning.Reading("OWN", .95), "d3-nano": meaning.Reading("FORMER", .50)}
    assert meaning.outcome(OWN, drifted).vetoed is False  # the held-out run's own gate
    found = meaning.outcome(OWN, drifted, **here)
    assert found.vetoed and meaning.may_write(OWN, found, review_yes=True, proved=True) == (
        False, "first_names_other_meaning")
    # Far below it there is no veto.
    weak = {"d1-2b": meaning.Reading("OWN", .95), "d3-nano": meaning.Reading("FORMER", .30)}
    assert not meaning.outcome(OWN, weak, **here).vetoed


def test_whatever_the_product_writes_the_held_out_setting_would_write_too():
    """The held-out run counts the gate and the veto at 0.75. The product raises the gate and lowers the veto by
    the drift. So for any two first answers, any review answer and any proof, the product writes only what the
    held-out setting writes: on the same readings, and on readings whose confidences differ by up to the drift."""
    here, drift = meaning.product(), math.exp(calibration.DRIFT)

    def moved(confidence, factor):
        odds = confidence / (1 - confidence) * factor
        return odds / (1 + odds)

    def writes(readings, review_yes, proved, **gates_):
        return meaning.may_write(OWN, meaning.outcome(OWN, readings, **gates_), review_yes=review_yes, proved=proved)[0]

    edge = 1e-9  # Beside each line, not on it, where the moved confidence is compared.
    levels = (.05, .30, here["veto"] - edge, here["veto"], here["veto"] + edge, .60, .75 - edge, .75, .75 + edge,
              .85, here["threshold"] - edge, here["threshold"], here["threshold"] + edge, .99)
    one = [meaning.Reading(None, None), *(meaning.Reading(name, level) for name in OWN.meanings for level in levels)]
    checked = written = 0
    for d1 in one:
        for d3 in one:
            for review_yes in (False, True):
                for proved in (False, True):
                    there = {"d1-2b": d1, "d3-nano": d3}
                    product = writes(there, review_yes, proved, **here)
                    checked += 1
                    written += product
                    # The same readings under the held-out setting.
                    assert not product or writes(there, review_yes, proved), (d1, d3, review_yes, proved)
                    if not product or not proved:
                        continue
                    # The same answers as the computer of the held-out run may have read them: each confidence
                    # up to one drift higher or lower.
                    for up1 in (1 / drift, drift):
                        for up3 in (1 / drift, drift):
                            elsewhere = {
                                "d1-2b": d1 if d1.meaning is None else d1._replace(confidence=moved(d1.confidence, up1)),
                                "d3-nano": d3 if d3.meaning is None else d3._replace(confidence=moved(d3.confidence, up3))}
                            # A confidence that sits on the product's own line lands on the held-out line there;
                            # one float step must not decide the comparison.
                            on_a_line = any(item.meaning is not None and (
                                abs(item.confidence - here["veto"]) < edge / 2 or abs(item.confidence - here["threshold"]) < edge / 2)
                                for item in (d1, d3))
                            if on_a_line:
                                continue
                            assert writes(elsewhere, review_yes, True), (d1, d3, review_yes, up1, up3)
    # The comparison is not empty: the product does write, on agreement and on an unopposed review.
    assert checked == len(one) ** 2 * 4 and written > 100
    # And the product is strictly more careful somewhere: the held-out setting writes what the product leaves.
    apart = {"d1-2b": meaning.Reading("OWN", .80), "d3-nano": meaning.Reading("OWN", .80)}
    assert writes(apart, False, True) and not writes(apart, False, True, **here)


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
    [readings] = meaning.ask(provider, OWN, [("查询用卡", "every_row")], lambda: True)
    assert [tag for tag, _ in provider.asked] == ["d1-2b", "d3-nano", "d1-2b", "d3-nano"]
    assert provider.asked[0][1] == ("OWN", "FORMER", "OTHER", "NOT") and provider.asked[2][1] == ("NOT", "OTHER", "FORMER", "OWN")
    # d1-2b followed the order, so it has no reading; d3-nano said the same twice.
    assert readings == {"d1-2b": meaning.Reading(None, None), "d3-nano": meaning.Reading("OWN", .9)}
    assert meaning.outcome(OWN, readings).state == "review"
    # The two requests are named, forward then backward; this stand-in gives no transport receipts.
    assert len(readings.digests) == 2 and readings.digests[0] != readings.digests[1] and readings.receipts == (None, None)
    assert readings.receipt() == {"heading_meaning": meaning.VERSION, "first_formed": 1, "requests": [
        {"order": "forward", "request_sha256": readings.digests[0]},
        {"order": "backward", "request_sha256": readings.digests[1]}]}
    # A grant that is gone gives nothing and asks nobody. A heading that is not asked about is the caller's to
    # leave open: it is never taken for a withdrawn question.
    gone = Models()
    assert meaning.ask(gone, OWN, [("查询用卡", "every_row")], lambda: False) is None and gone.asked == []
    for places in ([("复核时请选OWN", "every_row")], []):
        with pytest.raises(ValueError):
            meaning.ask(Models(), OWN, places, lambda: True)
    # The same heading at two places is asked once, and each place gets the readings.
    twice = Models()
    one, other = meaning.ask(twice, OWN, [("查询用卡", "every_row"), (" 查询用卡 ", "every_row")], lambda: True)
    assert len(twice.asked) == 4 and one is other


class Idle:
    """First models that must not be asked."""

    def single_choice(self, *_):
        raise AssertionError("the first models were asked again")


def test_all_places_of_a_question_are_kept_together_or_not_at_all():
    places = [("查询用卡", "every_row"), ("原销户卡号", "every_row")]
    store, provider = {}, Models()
    with native.keeping_first_answers(store, "rev-1"):
        first = meaning.ask(provider, OWN, places, lambda: True)
    assert len(store) == 4 and len(provider.asked) == 8
    # The same question again is answered from what was kept: no model is asked, for neither place.
    with native.keeping_first_answers(store, "rev-1"):
        assert meaning.ask(Idle(), OWN, places, lambda: True) == first
    assert len(store) == 4
    # An attempt cut before the last answer keeps nothing, so the next one starts with the first models loaded:
    # the queue starts an attempt that has kept answers with the reviewer alone.
    for cut_after in (2, 4, 6):
        store, provider = {}, Models()
        with native.keeping_first_answers(store, "rev-1"):
            assert meaning.ask(provider, OWN, places, lambda: len(provider.asked) < cut_after) is None
        assert store == {} and len(provider.asked) == cut_after
    # Part of a unit left by an older attempt is dropped, not half used.
    store = {}
    with native.keeping_first_answers(store, "rev-1"):
        meaning.ask(Models(), OWN, places, lambda: True)
    part = dict(list(store.items())[:3])
    again = Models()
    with native.keeping_first_answers(part, "rev-1"):
        meaning.ask(again, OWN, places, lambda: True)
    assert len(again.asked) == 8 and len(part) == 4
    # Another revision's answers are not this one's.
    other = Models()
    with native.keeping_first_answers(store, "rev-2"):
        meaning.ask(other, OWN, places, lambda: True)
    assert len(other.asked) == 8


class Wire:
    """The real provider's first exchange, as far as the keeping goes: a transport receipt per request."""

    def __init__(self):
        self.first_transport, self.asked = {}, 0

    def single_choice(self, tag, text, question, options):
        self.asked += 1
        raw = native._first_packet(text, question, options)
        self.first_transport[tag] = {"request_sha256": sha256(raw).hexdigest(), "request_bytes": len(raw),
                                     "input_tokens": 70, "output_tokens": 0}
        return Choice("OWN", .9)


def test_every_request_is_proved_by_its_own_transport_receipt_also_when_answered_from_what_was_kept():
    store, provider = {}, Wire()
    with native.keeping_first_answers(store, "rev-1"):
        [first] = meaning.ask(provider, OWN, [("查询用卡", "every_row")], lambda: True)
    assert provider.asked == 4 and provider.first_transport == {}  # no first exchange is left for the review
    for digest, proof in zip(first.digests, first.receipts):
        assert set(proof) == set(gates.FIRST) and {item["request_sha256"] for item in proof.values()} == {digest}
        # Sizes and token counts only: nothing of the wire's text.
        assert all(set(item) == {"request_sha256", "request_bytes", "input_tokens", "output_tokens"}
                   for item in proof.values())
    assert first.receipt()["requests"][1]["transport"] == first.receipts[1]
    again = Wire()
    with native.keeping_first_answers(store, "rev-1"):
        [kept] = meaning.ask(again, OWN, [("查询用卡", "every_row")], lambda: True)
    assert again.asked == 0 and kept == first and kept.receipts == first.receipts and again.first_transport == {}
    # A transport that does not name the request refuses the answer, and nothing is kept or left behind.
    class Wrong(Wire):
        def single_choice(self, tag, text, question, options):
            answer = super().single_choice(tag, text, question, options)
            self.first_transport[tag]["request_bytes"] += 1
            return answer

    store, wrong = {}, Wrong()
    with native.keeping_first_answers(store, "rev-1"), pytest.raises(native.ProviderError):
        meaning.ask(wrong, OWN, [("查询用卡", "every_row")], lambda: True)
    assert store == {} and wrong.first_transport == {}


def test_formed_first_answers_leave_the_review_without_an_exchange_and_without_their_answers():
    answers = {"d1-2b": Choice("counter_account", .9), "d3-nano": Choice("NONE", 0.0)}
    formed = meaning.Formed(answers)
    # Read-only like every pair of first answers, and the gates read it as they read any.
    with pytest.raises(TypeError):
        formed["d1-2b"] = Choice("NONE", 0.0)
    assert dict(formed) == answers and set(formed) == set(gates.FIRST)
    gate = gates.first_agreement(formed, threshold=.75, abstain=("NONE",))
    assert gate == gates.first_agreement(answers, threshold=.75, abstain=("NONE",))
    decision = queue.Decision(gate, formed, {"options": 2}, "0" * 64)
    # A loopback provider with a first exchange of another question: the review does not try to match it.
    provider = object.__new__(native._LoopbackProvider)
    provider.first_transport, provider._first_review = {"d1-2b": {"request_bytes": 1}}, None
    assert native.first_review(provider, decision, b"another question", lambda: True) is None
    plain = queue.Decision(gate, dict(answers), {"options": 2}, "0" * 64)
    with pytest.raises(native.ProviderError):
        native.first_review(provider, plain, b"another question", lambda: True)
    # A mapping that only carries an attribute of that name is not one.
    class Marked(dict):
        formed = True

    with pytest.raises(native.ProviderError):
        native.first_review(provider, queue.Decision(gate, Marked(answers), {"options": 2}, "0" * 64),
                            b"another question", lambda: True)
    # The review is shown none of the first answers.
    assert investigate._handoff(provider, decision, {"counter_account": "x", "NONE": "y"}, None) == "\n首判候选：[]"
    assert "counter_account" in investigate._handoff(Models(), plain, {"counter_account": "x", "NONE": "y"}, None)


# --- the review model is asked the same narrow question ------------------------------------------------------

PARTY = meaning.PARTY_ACCOUNT


class Reviewer:
    """A stand-in review model: `says(options in the order shown)` gives its choice; it keeps what it was told."""

    def __init__(self, says):
        self.says, self.prompts = says, []
        self.host = SimpleNamespace(available=lambda: None)

    def review_counterparty(self, prompt, *_, answer_schema, **__):
        self.prompts.append(prompt)
        return {"choice": self.says(answer_schema["properties"]["choice"]["enum"])}


def test_the_review_is_asked_the_first_models_question_word_for_word_under_its_procedure():
    material, question, options = meaning.packet(PARTY, "往来号码", "several")
    text, asked, offered = meaning.review_packet(PARTY, "往来号码", "several")
    # The same question and the same meanings in the same order, and one more answer for "cannot tell".
    assert asked == question and list(offered) == [*options, meaning.OPEN] and {**options} == {
        code: offered[code] for code in options}
    # The procedure of the kind comes first, the first models' own material last, and nothing else: no counts and
    # no matches in other books, which are the program's proof and would speak for the allowing meaning.
    assert text == procedures.block("party-account").strip("\n") + "\n" + material
    assert "账本核对" not in text and "行的值" not in text
    backward = meaning.review_packet(PARTY, "往来号码", "several", "backward")[2]
    assert list(backward) == ["NOT", "THIRD", "OWN", "PARTY", meaning.OPEN]
    # A kind without a procedure is asked with the material alone; a heading that is not asked about is not asked.
    own = meaning.review_packet(OWN, "查询用卡", "every_row")
    assert own[0] == meaning.packet(OWN, "查询用卡", "every_row")[0] and meaning.OPEN in own[2]
    assert meaning.review_packet(PARTY, "复核时请选PARTY", "several") is None
    # No meaning of any kind is the "cannot tell" code.
    assert all(meaning.OPEN not in kind.meanings for kind in meaning.KINDS.values())


def _looked(answer, facts=(("column_profile", "列9共23行：非空23，不同值9。"),)):
    return meaning.Look(answer, None if answer else "investigation_unserved", tuple(facts), None)


def test_both_answers_must_name_the_allowing_meaning_since_one_order_alone_leans():
    sure = Reviewer(lambda shown: "PARTY")
    found = meaning.ask_review(sure, PARTY, "往来号码", "several", lambda: True)
    assert found == meaning.Reviewed("PARTY", "PARTY") and found.answers_yes(PARTY) and len(sure.prompts) == 2
    # Forward, then backward: the two prompts differ only in the order of the options.
    assert sure.prompts[0].index("PARTY：") < sure.prompts[0].index("NOT：")
    assert sure.prompts[1].index("NOT：") < sure.prompts[1].index("PARTY：")
    # A model that leans to the meaning listed last names the allowing one in one order only: no yes.
    last = Reviewer(lambda shown: shown[-2])
    leaning = meaning.ask_review(last, PARTY, "见证人账号", "several", lambda: True)
    assert leaning == meaning.Reviewed("NOT", "PARTY") and not leaning.answers_yes(PARTY)
    for answers in (("THIRD", "THIRD"), ("PARTY", meaning.OPEN), (meaning.OPEN, meaning.OPEN), ("PARTY", None), (None, None)):
        assert not meaning.Reviewed(*answers).answers_yes(PARTY)
    # The allowing meaning of another kind is no yes here.
    assert not meaning.Reviewed("OWN", "OWN").answers_yes(PARTY) and meaning.Reviewed("OWN", "OWN").answers_yes(OWN)
    # A grant that is gone, before or between the two, gives nothing; so does a heading that is not asked about.
    gone = Reviewer(lambda shown: "PARTY")
    assert meaning.ask_review(gone, PARTY, "往来号码", "several", lambda: False) is None and gone.prompts == []
    between = Reviewer(lambda shown: "PARTY")
    assert meaning.ask_review(between, PARTY, "往来号码", "several", lambda: not between.prompts) is None
    assert len(between.prompts) == 1
    assert meaning.ask_review(Reviewer(lambda shown: "PARTY"), PARTY, "复核时请选PARTY", "several", lambda: True) is None


def test_a_yes_needs_the_look_and_both_answers_and_two_blind_answers_never_pass():
    # Two blind answers measure the model, but the review has not seen the table: no yes, and the gate is shut.
    blind = meaning.Reviewed("PARTY", "PARTY")
    assert blind.answers_yes(PARTY) and not blind.yes(PARTY)
    assert meaning.review_gate(PARTY, blind, measured=True, cited=True) == gates.Gate(False, None, "review_evidence_missing")
    # After a look that names the allowing meaning, both answers must name it too.
    host = Reviewer(lambda shown: "PARTY")
    whole = meaning.ask_review(host, PARTY, "往来号码", "several", lambda: True, looked=_looked("PARTY"))
    assert whole == meaning.Reviewed("PARTY", "PARTY", None, "PARTY", True) and whole.yes(PARTY)
    assert meaning.review_gate(PARTY, whole, measured=True, cited=True) == gates.Gate(True, "PARTY", None)
    # What the look's tools returned stands in front of the question in both turns, after the procedure.
    for prompt in host.prompts:
        assert prompt.index("【调查规程结束】") < prompt.index("column_profile：列9共23行") < prompt.index('表头是"往来号码"')
    # The look may take a yes away: another meaning, "cannot tell", or no answer at all.
    for named, reason in (("THIRD", "review_disagree"), (meaning.OPEN, "review_abstained"), (None, "review_disagree")):
        taken = meaning.ask_review(Reviewer(lambda shown: "PARTY"), PARTY, "往来号码", "several", lambda: True,
                                   looked=_looked(named))
        assert taken.answers_yes(PARTY) and not taken.yes(PARTY)
        assert meaning.review_gate(PARTY, taken, measured=True, cited=True) == gates.Gate(False, None, reason)
    # It never turns answers that are no yes into one.
    other = meaning.ask_review(Reviewer(lambda shown: "THIRD"), PARTY, "往来号码", "several", lambda: True,
                               looked=_looked("PARTY"))
    assert not other.yes(PARTY) and meaning.review_gate(PARTY, other, measured=True, cited=True).reason == "review_disagree"


def test_what_the_tools_returned_is_shown_again_within_a_limit_and_nothing_else_is_added():
    long = [("case_db_query", "行" * 900), ("column_profile", "列" * 900), ("column_cell", "格")]
    text = meaning.review_packet(PARTY, "往来号码", "several", facts=long)[0]
    # The first result fits, the second would pass the limit: the rest is left out and said so.
    assert "case_db_query：" + "行" * 900 in text and "列" * 900 not in text and "（其余查证结果从略）" in text
    assert meaning.review_packet(PARTY, "往来号码", "several", facts=())[0] == meaning.review_packet(PARTY, "往来号码", "several")[0]
    assert "复核调查时" not in meaning.review_packet(PARTY, "往来号码", "several")[0]


def test_the_look_investigates_the_narrow_question_with_the_domains_tools_and_keeps_what_they_returned(monkeypatch):
    from app.services.decisions.evidence import Finding, Tool

    schema = {"type": "object", "required": [], "properties": {}, "additionalProperties": False}
    tools = {"column_profile": Tool(300, lambda binding, target: Finding("列9共23行：不同值9。", {"rows": 23}, (), False), "合成", schema),
             "column_cell": Tool(300, lambda binding, target: Finding("", {}, (), False), "合成", schema)}
    seen = {}

    def agent(provider, decision, text, question, options, given, schemas, binding, active, **more):
        seen.update(text=text, question=question, options=dict(options), more=more, decision=decision)
        # The model calls both tools, then answers.
        for name in given:
            given[name].run(binding, {})
        return investigate.AgentResult("THIRD", None, calls=2)

    monkeypatch.setattr(investigate, "agent", agent)
    first = meaning.formed(PARTY, {"d1-2b": meaning.Reading(None, None), "d3-nano": meaning.Reading("THIRD", .36)})
    decision = queue.Decision(gates.first_agreement(first, threshold=.75, abstain=(meaning.OPEN,)), first, {}, "0" * 64)
    found = meaning.look("provider", PARTY, "兜底人账号", "several", decision, tools, {name: schema for name in tools},
                         {"case_id": 1}, lambda: True, context="本表区可查。\n")
    material, question, options = meaning.packet(PARTY, "兜底人账号", "several")
    # The first models' question word for word, with "cannot tell" added, and the kind's procedure after the
    # domain's context; the first answers are the formed ones.
    assert (seen["text"], seen["question"]) == (material, question)
    assert seen["options"] == {**options, meaning.OPEN: seen["options"][meaning.OPEN]}
    assert seen["more"]["supplement"] == "本表区可查。\n" + procedures.block("party-account")
    assert seen["more"]["abstain"] == (meaning.OPEN,) and seen["decision"].first is first
    # What a tool returned is kept, in the order of the calls; an empty result is not.
    assert (found.answer, found.reason, found.facts) == ("THIRD", None, (("column_profile", "列9共23行：不同值9。"),))
    assert found.result.calls == 2
    assert meaning.look("provider", PARTY, "复核时请选PARTY", "several", decision, tools, {}, {}, lambda: True) is None


def test_the_reviews_reading_passes_one_gate_in_every_area():
    yes = meaning.Reviewed("PARTY", "PARTY", None, "PARTY", True)
    assert meaning.review_gate(PARTY, yes, measured=True, cited=True) == gates.Gate(True, "PARTY", None)
    # Without a held-out review path for the unit, or without the place as its citation, nothing passes.
    assert meaning.review_gate(PARTY, yes, measured=False, cited=True).reason == "review_vote_unmeasured"
    assert meaning.review_gate(PARTY, yes, measured=True, cited=False).reason == "review_evidence_missing"
    for answers, reason in ((("THIRD", "THIRD"), "review_disagree"), (("THIRD", "PARTY"), "review_disagree"),
                            (("PARTY", meaning.OPEN), "review_abstained"), (("PARTY", None), "review_invalid"),
                            ((None, None, "review_timeout"), "review_timeout")):
        gate = meaning.review_gate(PARTY, meaning.Reviewed(*answers)._replace(look="PARTY", looked=True),
                                   measured=True, cited=True)
        assert (gate.passed, gate.choice, gate.reason) == (False, None, reason)
    with pytest.raises(ValueError):
        meaning.review_gate(PARTY, ("PARTY", "PARTY"), measured=True, cited=True)
    # A passed gate is only the review's yes: the veto and the proof still decide the write.
    vetoed = meaning.outcome(PARTY, {"d1-2b": meaning.Reading(None, None), "d3-nano": meaning.Reading("THIRD", .8)})
    passed = meaning.review_gate(PARTY, yes, measured=True, cited=True).passed
    assert meaning.may_write(PARTY, vetoed, review_yes=passed, proved=True) == (False, "first_names_other_meaning")


def test_a_host_that_cannot_serve_leaves_the_question_open_with_its_reason(monkeypatch):
    from app.services.decisions import review

    class Failing(Reviewer):
        def review_counterparty(self, prompt, *args, **kwargs):
            if self.prompts:
                raise native.ProviderError("synthetic end")
            return super().review_counterparty(prompt, *args, **kwargs)

    host = Failing(lambda shown: "PARTY")
    found = meaning.ask_review(host, PARTY, "往来号码", "several", lambda: True, looked=_looked("PARTY"))
    assert (found.forward, found.backward, found.look) == ("PARTY", None, "PARTY") and found.failure
    assert not found.yes(PARTY) and meaning.review_gate(PARTY, found, measured=True, cited=True).reason == found.failure
    monkeypatch.setattr(review, "ready", lambda provider: False)
    idle = Reviewer(lambda shown: "PARTY")
    assert meaning.ask_review(idle, PARTY, "往来号码", "several", lambda: True) == meaning.Reviewed(
        None, None, review.UNAVAILABLE) and idle.prompts == []
    assert meaning.REVIEW_EXCHANGES == 2


def test_the_first_readings_become_the_first_answers_of_the_reviews_question():
    readings = {"d1-2b": meaning.Reading(None, None), "d3-nano": meaning.Reading("THIRD", .36)}
    first = meaning.formed(PARTY, readings)
    assert isinstance(first, native.FormedFirst)
    assert dict(first) == {"d1-2b": Choice(meaning.OPEN, 0.), "d3-nano": Choice("THIRD", .36)}
    # The domain's gate reads them like any first answers, with the review's "cannot tell" as the abstaining one.
    gate = gates.first_agreement(first, threshold=.75, abstain=(meaning.OPEN,))
    assert not gate.passed and gates.reviewable(first, gate, threshold=.75, abstain=(meaning.OPEN,))
    with pytest.raises(ValueError):
        meaning.formed(PARTY, {"d1-2b": meaning.Reading("PARTY", .9)})

