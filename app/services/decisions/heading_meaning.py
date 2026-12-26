"""What a heading names: the one question the two first models are asked about a place the program found, and
what their answers and a review's answer allow. Shared by import, same transaction and tracing, so that the three
cannot differ.

The form, as it was settled on 2026-12-26 after the development runs:

1. The program searches the originals first and lists the places (a column and its heading, or a line). No place,
   no question. Finding and counting are the program's work, never a model's.
2. d1-2B and D3-nano are asked independently, once per place, what the heading or line names: one of a few
   stated meanings. Each is asked in both option orders, and its answer counts only if it is the same in both.
   Asked for the conclusion ("which book?") the two small models did not read the heading at all; asked what the
   heading names they do.
3. Where both name the same meaning at the gate, the program forms the answer from the meaning. A write still
   needs the domain's own proof on the originals.
4. Where they differ or are unsure, the review investigates. Its "yes" may be written only if neither first model
   said, at the gate and in both orders, that the place names something else, and the proof holds. Otherwise the
   question stays open.

This module holds steps 2 to 4 as far as they are the same everywhere: the question's text, how the two models
are asked in both orders (`ask`), how their answers are read, and what may be written. It proves nothing: the
caller hands it the result of its proof.
"""
from hashlib import sha256
from typing import Mapping, NamedTuple

from .. import desktop_model_trial as native
from ..desktop_model_trial import Choice, normalized_confidence
from . import gates, shown_text

VERSION = "heading-meaning-v1"
# No agreement below this passes (`calibration.ROUTING`); kept here as the same number, on each model's own scale.
GATE = .75
ORDERS = ("forward", "backward")


class Kind(NamedTuple):
    """One question about a place: what it asks, the meanings offered, and the one meaning that allows the answer."""
    name: str
    setting: str  # one sentence that says where the heading stands; "{heading}" is the quoted heading
    question: str
    meanings: Mapping[str, str]  # code -> what it says, in the order shown
    yes: str  # the meaning that allows the answer the domain would write


# Is a number another number of the same book? (same transaction, tracing)
OWN_NUMBER = Kind(
    "own-number",
    "一个账户的银行流水原件里，有一列的表头是{heading}。这一列每一行写的都是同一个号码。",
    "这个表头说的是什么号码？只按表头的字面意思选一项。",
    {"OWN": "本账户自己现在使用的卡号或账号",
     "FORMER": "本账户以前的号码：已销户、已更换或曾用的",
     "OTHER": "别的人或单位的号码：对方、担保人、代办人、收费方等",
     "NOT": "不是账号或卡号：凭证号、商户代码、流水号、证件号、手机号等"},
    "OWN")
# Does a column of a new table write the other party's account? (import)
PARTY_ACCOUNT = Kind(
    "party-account",
    "一张银行流水表里，有一列的表头是{heading}。这一列逐行写着号码，各行多半不同。",
    "这个表头说的是谁的什么号码？只按表头的字面意思选一项。",
    {"PARTY": "这笔收付的对方的账号或卡号",
     "OWN": "本账户自己的账号或卡号",
     "THIRD": "第三方的号码：担保人、代办人、经办人、收费方、上级单位等",
     "NOT": "不是账号或卡号：凭证号、商户代码、流水号、证件号、手机号等"},
    "PARTY")
KINDS = {kind.name: kind for kind in (OWN_NUMBER, PARTY_ACCOUNT)}


def packet(kind, heading, order="forward"):
    """(material, question, options) of one place for one first model, with the options in `order`. The heading is
    the statement's own text: quoted as data, and one that talks about the review is not asked about (None)."""
    if order not in ORDERS:
        raise ValueError("an order is forward or backward")
    quoted = shown_text.as_data(" ".join(str(heading or "").split()), options=tuple(kind.meanings), limit=40)
    if quoted.removed or not str(heading or "").strip():
        return None
    codes = list(kind.meanings) if order == "forward" else list(reversed(kind.meanings))
    return kind.setting.format(heading=quoted.text), kind.question, {code: kind.meanings[code] for code in codes}


class Reading(NamedTuple):
    """What one first model says a place names: the meaning it gave in both orders, or None where its answer
    moved with the order or did not come; and the lower of its two confidences."""
    meaning: str | None
    confidence: float | None

    def sure(self, meaning=None):
        """Whether the model named a meaning (`meaning`, or any) the same in both orders and at the gate."""
        return (self.meaning is not None and (meaning is None or self.meaning == meaning)
                and self.confidence is not None and self.confidence >= GATE)


def reading(kind, forward, backward):
    """One model's `Reading` from its two answers (`Choice`, or None where one did not come)."""
    if not all(isinstance(answer, Choice) and answer.choice in kind.meanings for answer in (forward, backward)):
        return Reading(None, None)
    if forward.choice != backward.choice:
        return Reading(None, None)
    confidences = [normalized_confidence(answer.confidence) for answer in (forward, backward)]
    return Reading(forward.choice, None if None in confidences else min(confidences))


class Outcome(NamedTuple):
    """What the two first models' readings of one place allow."""
    # "agreed": both name `meaning` at the gate; "review": they differ, are unsure or are below the gate.
    state: str
    meaning: str | None
    # A first model named, at the gate and in both orders, a meaning other than the one that allows the answer:
    # a review's "yes" about this place cannot be written.
    vetoed: bool


def outcome(kind, readings):
    """`Outcome` of one place from the two models' readings ({"d1-2b": Reading, "d3-nano": Reading})."""
    if set(readings) != set(gates.FIRST) or not all(isinstance(item, Reading) for item in readings.values()):
        raise ValueError("a place is read by the two first models")
    one, other = (readings[tag] for tag in gates.FIRST)
    vetoed = any(item.sure() and item.meaning != kind.yes for item in (one, other))
    if one.sure() and other.sure() and one.meaning == other.meaning:
        return Outcome("agreed", one.meaning, vetoed)
    return Outcome("review", None, vetoed)


def may_write(kind, found, *, review_yes=False, proved=False):
    """Whether the answer that `kind.yes` allows may be written for one place: only with the domain's proof, and
    either on the two first models' agreement on that meaning, or on a review's "yes" that no first model
    contradicts at the gate. The reason, where it may not, is one fixed code."""
    if not isinstance(found, Outcome):
        raise ValueError("an outcome of the two first readings")
    if found.state == "agreed":
        if found.meaning != kind.yes:
            return False, "first_agree_other_meaning"
        return (True, None) if proved else (False, "proof_missing")
    if not review_yes:
        return False, "review_not_yes"
    if found.vetoed:
        return False, "first_names_other_meaning"
    return (True, None) if proved else (False, "proof_missing")


class Formed(dict):
    """The first answers a domain records for its own question, formed by the program from the two models' readings
    of a place. The models were asked what a heading names, not the domain's question: the review that follows has
    no exchange of theirs to match (`desktop_model_trial.first_review`) and is shown none of their answers
    (`investigate._handoff`), so that it reads the heading by itself."""
    formed = True


class Readings(dict):
    """{"d1-2b": Reading, "d3-nano": Reading} of one place, with the proof of every request behind them: `digests`
    are the two requests (forward, backward) and `receipts` the transport receipts of each, as the provider gave
    them, or None where it gives none. A domain records all of them, not only the last."""
    digests: tuple = ()
    receipts: tuple = ()


def ask(provider, kind, heading, active):
    """Ask the two first models what `heading` names, each in both option orders: `Readings`; None when `active`
    says the grant is gone, or the heading is not asked about (`packet`).

    Under a queue's kept answers (`keeping_first_answers`) the two orders are one unit. They are kept only when
    both came: a cut between them leaves nothing kept, so the next attempt loads the first models again and never
    asks one order of models that are not loaded. After it, the provider holds no exchange of the first models:
    the review's question is another one."""
    packets = [packet(kind, heading, order) for order in ORDERS]
    if None in packets:
        return None
    kept = native._kept_first.get()
    bodies = [native._first_packet(*item) for item in packets]
    digests = [sha256(body).hexdigest() for body in bodies]
    whole = kept is None or all((kept[1], digest) in kept[0] for digest in digests)
    if not whole:
        kept[0].clear()  # Half a unit is none.
    answers, receipts, pairs = [], [], []
    for item, body, digest in zip(packets, bodies, digests):
        if whole:
            answers.append(native.first_answers(provider, *item, active))
        else:
            held = {}
            with native.keeping_first_answers(held, kept[1]):
                answers.append(native.first_answers(provider, *item, active))
            pairs.append(((kept[1], digest), held.get((kept[1], digest))))
        if answers[-1] is None:
            return _cleared(provider, None)
        transport = getattr(provider, "first_transport", None)
        receipts.append(None if transport is None else native._transport_receipts(transport, digest, len(body)))
    if not whole:
        kept[0].update(pairs)
    forward, backward = answers
    found = Readings({tag: reading(kind, forward.get(tag), backward.get(tag)) for tag in gates.FIRST})
    found.digests, found.receipts = tuple(digests), tuple(receipts)
    return _cleared(provider, found)


def _cleared(provider, result):
    if isinstance(provider, native._LoopbackProvider):
        provider._first_review = None
    transport = getattr(provider, "first_transport", None)
    if transport:
        transport.clear()
    return result
