"""What a heading names: the one question the two first models are asked about a place the program found, and
what their answers and a review's answer allow. Shared by import, same transaction and tracing, so that the three
cannot differ.

The form, as it was settled on 2026-12-26 after the development runs and made stricter on 2026-12-27 after
the wide heading test:

1. The program searches the originals first and lists the places (a column and its heading, or a line). No place,
   no question. Finding and counting are the program's work, never a model's.
2. Before any model, the program asks what is already known about the place (`route`). What the import has
   settled for the column, by its heading, a template or a person's choice, stands: a recognised heading fixes a
   column's meaning, and a fact is not sent to a model. Only a column the import left without a meaning is
   sorted by the words of its heading (`group`): some are decided by rule, some are shut and stay open, and the
   rest go to the models.
3. d1-2B and D3-nano are asked independently, once per place, what the heading or line names: one of a few
   stated meanings. Each is asked in both option orders, and its answer counts only if it is the same in both.
   Asked for the conclusion ("which book?") the two small models did not read the heading at all; asked what the
   heading names they do. Their agreement alone writes nothing: on the wide test both named the allowing meaning
   above the gate for two near-misses.
4. The review has two parts, and a write needs both. It looks: the review model investigates the originals with
   the domain's tools under the kind's procedure (all headings, the table's rows, the place) and says what the
   heading names. Then it answers: the same narrow question, word for word as the first models got it, in both
   option orders, with what its tools returned to it in front. Asked for the conclusion with counts of matching
   books in view, it took a backer's account column for the other party's; asked what the heading names, it did
   not; asked once, it leans to the option listed last. Its "yes" counts only if the look and both answers name
   the allowing meaning, with all headings of the place's table in front. It is asked, and its yes may be
   written, only where the two first models themselves give that meaning enough probability (`SUPPORT`), D3-nano
   gives it the kind's ratio over the meaning a near-miss is most dangerously taken for (`Kind.ratio`), neither
   of them names something else with confidence and in both orders (`DISSENT`), and the proof holds. A look that
   breaks off keeps its own reason and is asked again where that reason is an unfinished one. Otherwise the
   question stays open.

Every line is judged by what a held-out run would count, which is one allowance lower, not by the product's count.

This module holds steps 2 to 4 as far as they are the same everywhere: what goes to a model at all, the
question's text, how the two models are asked in both orders (`ask`), how their answers are read, and what may be
written. It proves nothing: the caller hands it the result of its proof. A domain's question version carries
`version(kind)`.
"""
from hashlib import sha256
import math
import os
import re
import sys
import unicodedata
from types import MappingProxyType
from typing import Mapping, NamedTuple

from ... import paths
from .. import desktop_model_trial as native
from ..desktop_model_trial import Choice, normalized_confidence
from . import calibration, gates, investigate, procedures, review, shown_text

VERSION = "heading-meaning-v8|" + shown_text.VERSION + "|" + investigate.FORMED_VERSION
# No agreement below this passes (`calibration.ROUTING`), on each model's own scale. The held-out run counts at
# it; the product asks more (`product`).
GATE = calibration.ROUTING
ORDERS = ("forward", "backward")
# A heading is asked about whole or not at all: the word that decides (原, 已销户, 担保) may stand at its end.
HEADING_CHARS = 60
# The reason a place stays open for when its heading is not asked about (`asks`).
NOT_ASKED = "heading_not_asked"
# The review's answer for a heading whose meaning it cannot tell. The first models are not offered it: their
# confidence says as much.
OPEN = "OPEN"
_OPEN = "表头的意思拿不准，待核"


class Kind(NamedTuple):
    """One question about a place: what it asks, the meanings offered, and the one meaning that allows the answer.

    `facts` are the sentences that say what the column holds, by a code. The module cannot know them: the caller
    chooses the code from the column it found and must have checked that fact on the whole column, since the
    sentence is told to the models as true."""
    name: str
    setting: str  # where the heading stands; "{heading}" is the quoted heading, "{fact}" the column's fact
    facts: Mapping[str, str]
    question: str
    meanings: Mapping[str, str]  # code -> what it says, in the order shown
    yes: str  # the meaning that allows the answer the domain would write
    procedure: str | None = None  # the review's procedure for this question (`procedures.REGISTRY`), if it has one
    # Headings no model is asked about for this kind, whatever else they say: the program can tell that no answer
    # of theirs could allow the write. A pattern, searched in the heading's normal form (NFKC, so full-width
    # letters too) without regard to case, after what `both_sides` matches has been taken out of it.
    unasked: str | None = None
    both_sides: str | None = None
    # Whether what the look's tools returned stands in front of the two answers. Measured per kind: for import
    # it made no difference; for the number kind it cost right answers in a first test and the wide test decides.
    # Either way the answers see the place's table (all its headings), which the program puts there.
    look_text: bool = True
    # The word lists by which the program sorts a heading before any model (`group`, `_WORDS`), if the kind has
    # them.
    words: str | None = None
    # The meaning a near-miss is most dangerously taken for, and the least ratio ln(P(yes) / P(rival)) D3-nano
    # must give, the lower of both option orders (`RATIO_MODEL`). None: the kind has no ratio line yet.
    rival: str | None = None
    ratio: float | None = None
    # The least ratio ln(P(yes) / P(other)) D3-nano must give over every other meaning, the rival included. None:
    # the kind compares with its rival only.
    lead: float | None = None


# One side of a payment only: the payer, or the payee. On the rows of one direction that side is the book itself
# and on the others it is somebody else, so nobody can say whose number such a column holds. Asked as the other
# party's account, it would give every other row the book's own number; asked as the book's own number, it would
# join somebody else's payments to the book. The review model took 收款人账号 and 转入账号 for the other party's in
# both option orders, with the procedure telling it otherwise, so the program refuses them for both kinds.
# Simplified and traditional forms; English words by their beginning (PayeeAccount, Beneficiary A/C).
ONE_SIDE = (r"付款|收款|汇款|匯款|汇入|匯入|汇出|匯出|转入|轉入|转出|轉出|划入|劃入|划出|劃出|划款|劃款|入账|入賬|入帐"
            r"|出账|出賬|出帐|进账|進賬|进帐|到账|到賬|到帐|入金|出金|扣款|缴款|繳款|交款|来款|來款|打款|领款|領款|送款"
            r"|存款人|取款人|受益人|受款人|充值人|还款人|還款人|出票人|持票人|买方|買方|买家|買家|卖方|賣方|卖家|賣家"
            r"|采购方|採購方|付方|收方|借方|贷方|貸方|来源|來源|去向|(?<!往)来账|(?<!往)來賬"
            r"|(?<![a-z])(?:payer|payee|remitter|beneficiary|recipient|originator|ordering|sender|receiver"
            r"|debtor|creditor|debit|credit|source|destination|buyer|seller)"
            r"|(?<![a-z])(?:from|to)[ _]*(?:account|acct|acc|a/c|card)")
# A heading that names both sides at once means the other party on every row: 收付款人账号, 收/付款方账号.
BOTH_SIDES = r"收[/(]?付[)]?|付[/(]?收[)]?"

# Is a number another number of the same book? (same transaction, tracing)
OWN_NUMBER = Kind(
    "own-number",
    "一个账户的银行流水原件里，有一列的表头是{heading}。{fact}",
    # every_row: every ledger row under this heading writes the asked number in this column, and the search read
    # the table whole (`evidence_number.Place.rows == Place.of` with `Found.complete`).
    {"every_row": "这一列每一行写的都是同一个号码。"},
    "这个表头说的是什么号码？只按表头的字面意思选一项。",
    {"OWN": "本账户自己现在使用的卡号或账号",
     "FORMER": "本账户以前的号码：已销户、已更换或曾用的",
     "OTHER": "别的人或单位的号码：对方、担保人、代办人、收费方等",
     "NOT": "不是账号或卡号：凭证号、商户代码、流水号、证件号、手机号等"},
    "OWN", unasked=ONE_SIDE, both_sides=BOTH_SIDES,
    # The near-miss the wide test found both first models and the review take for the book's own number is an
    # account headed by another person or body (an owner's, a tenant's): "somebody else's" is the rival. The line
    # was chosen so that a sealed run, which counts one allowance lower, stays clear of every near-miss seen.
    # The rival is not the only wrong answer: a card's sequence number stood far from "somebody else's" and close to
    # "no account number", and no line looked there. So "own" must also lead every other meaning (`lead`). The
    # value comes from the allowance between computers, not from that heading: a held-out run may count only a
    # yes whose first meaning no other computer can see level with another one, which is a lead of one whole
    # allowance on its own computer; the product's line is, as for every line, one allowance above that. It was
    # set after that heading's figure (1.31) was known and stops it by 0.04 only, less than two computers were seen
    # to differ: what keeps such a heading out is the proof's word list (`number_proof`), not this line.
    words="own-number", rival="OTHER", ratio=5.5, lead=2 * calibration.DRIFT)
# Does a column of a new table write the other party's account? (import)
PARTY_ACCOUNT = Kind(
    "party-account",
    "一张银行流水表里，有一列的表头是{heading}。{fact}",
    # several: the column's filled cells hold at least three different values.
    {"several": "这一列逐行写着号码，有多种不同的值。"},
    "这个表头说的是谁的什么号码？只按表头的字面意思选一项。",
    {"PARTY": "这笔收付的对方的账号或卡号",
     "OWN": "本账户自己的账号或卡号",
     "THIRD": "第三方的号码：担保人、代办人、经办人、收费方、上级单位等",
     "NOT": "不是账号或卡号：凭证号、商户代码、流水号、证件号、手机号等"},
    "PARTY", "party-account",
    # A role beside the payment (a backer, a clerk) is the rival. On the party part of the wide test the review
    # said yes to none of 100 near-misses, and the sealed count was clean without a ratio line; one near-miss (an
    # insured person's account) still passed the lowered support lines and three stood just under them. At 3.25
    # none passes before the review, and the nearest stands further off than two computers were seen to differ.
    unasked=ONE_SIDE, both_sides=BOTH_SIDES, words="party-account", rival="THIRD", ratio=3.25)
KINDS = {kind.name: kind for kind in (OWN_NUMBER, PARTY_ACCOUNT)}
for _kind in KINDS.values():
    if _kind.yes not in _kind.meanings or not _kind.facts or OPEN in _kind.meanings:
        raise ValueError("a kind allows one of its own meanings and states a fact")
    if (_kind.rival is not None and (_kind.rival not in _kind.meanings or _kind.rival == _kind.yes)
            or _kind.ratio is not None and (_kind.rival is None or type(_kind.ratio) not in (int, float))
            or _kind.lead is not None and type(_kind.lead) not in (int, float)):
        raise ValueError("a kind's rival is another of its meanings, and a ratio line needs one")


# --- The word lists of the own-number question ------------------------------------------------------------------
# Before any model, the program sorts a heading into one of three groups (coordinator's ruling of 2026-12-27):
#   rule: every word of it is known as naming the account itself, a kind or state of its card or book, or the
#         number, one of them names the account's holder or the account itself, and a word for account, card or
#         book stands outside that word. The program decides it as the book's own number; no model is asked.
#   shut: a word that by its form names a person, a body or a role, or one of the plain words for the other side
#         of a payment; or the holder together with a kind of account or card, which may be the holder's other one.
#         The place stays open; no model is asked.
#   ask:  everything else. The models are asked, under the support, ratio and dissent lines.
# A rule that asked the models only about known words would leave them nothing to decide, and a sealed set could
# not show that they work; so the unknown word goes to them unless its form already says "somebody".
#
# The lists were written by the tracing line on the wide heading test and frozen there before a fresh batch was
# read; the two amendments come from the check against the administrator's templates, where a column headed
# 持卡人 (a holder's name) had been decided as a number, and where 对手账号 and the like are marked as the other
# party's. On those templates the rule group decides 69 columns, all of them the book's own account or card or
# left without a use by the template. They are part of the question's version (`version`).
_HOLDER = ("本人|本户|本方|本端|本账户|本帐户|本公司|本企业|本单位|本|己方|自己|自身|自有|我方|我司|该账户|该户|该|此|户主|持卡人"
           "|账户持有人|持有人|开户人")
_STATE = ("借记|贷记|信用|储蓄|活期|定期|结算|理财|芯片|磁条|电子|虚拟|实体|实物|主|新|现有|现用|现在|现|当前|在用|正在|使用|有效"
          "|完整|全|实际|开户|登记|我行|本行|本机构|户内|内|的")
_NOUN = "银行|账户|帐户|账号|帐号|卡片|卡号|卡折|存折|存单|折号|卡|折|号码|编号|号|户|码"
_ENGLISH = "own|this|self|my|holder|current|new|full|active|debit|savings|bank|account|acct|card|number|no|num|code"
_KNOWN = re.compile(f"(?:{_HOLDER}|{_STATE}|{_NOUN})+")
_NAMES_HOLDER = re.compile(f"{_HOLDER}|own|this|self|my|holder", re.I)
_SAYS_ACCOUNT = re.compile("账|帐|卡|折|account|acct|card", re.I)
_A_MERE_CODE = re.compile("编号|(?<!号)码|code", re.I)
_OUR_BANK = "本行|本机构"
# Endings only: the word before the number is somebody.
_SOMEBODY = re.compile(r"[人方员者主商师]|公司|单位|企业|集团|机构|部门|平台|中心|协会|学会|基金会|委员会|(?:村|居)委会|商会|工会|法院"
                       r"|医院|学院|学校|院校|银行|[局处所店厂社馆校]$")
_SOMEBODY_ENGLISH = re.compile(r"(?:er|or|ee|lord|company|agent|merchant|client)(?=$|[A-Z_ ])")
_NOT_SOMEBODY = "户主|持卡人|持有人|开户人|本人|本方|己方|我方"
_NUMBER_WORDS = r"(?:银行)?(?:账户|帐户|账号|帐号|卡片|卡号|卡折|存折|卡|号码|号)+$"
# The plain words for the other side of a payment that the administrator's templates prove.
_OTHER_SIDE = re.compile("对方|对手")
# A word that tells one holder from another, before the word for the holder with none but the letters of known words between: the actual, the new or the present one, or
# the main card's, is named because somebody else is or was the holder too (coordinator's ruling of 2026-12-27).
_LETTERS = "".join(sorted({*_HOLDER, *_STATE, *_NOUN} - {"|"}))  # Letters, not words: a word can be cut in many ways.
_WHICH_HOLDER = re.compile(rf"(?:实际|新|现|当前|在用|正在|(?<!户)主|(?<=户)主(?=银行|[卡账帐]))[{_LETTERS}]*(?:户主|持卡人|持有人|开户人)"
                           rf"|(?:actual|new|current|main|primary)(?:[\W_]|{_ENGLISH})*holder", re.I)
# A kind of account or card. Beside a word for the holder it may name the same person's other account: 本人储蓄账号 on
# the statement of a credit card (coordinator's ruling of 2026-12-27). Such a heading is not decided by its words.
_A_KIND = re.compile("借记|贷记|信用|储蓄|活期|定期|结算|理财|芯片|磁条|电子|虚拟|实体|实物|存单|debit|savings|current", re.I)
GROUPS = ("unasked", "rule", "shut", "ask")


def _every_word_known(heading):
    english = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", heading)
    chinese = re.sub(r"[A-Za-z\s_\-/().]+", "", heading)
    return (all(re.fullmatch(_ENGLISH, word, re.I) for word in english)
            and (not chinese or bool(_KNOWN.fullmatch(chinese))) and bool(english or chinese))


def _own_number_group(heading):
    """The group of a heading for the own-number question: "rule", "shut" or "ask"."""
    heading = unicodedata.normalize("NFKC", heading)
    if _OTHER_SIDE.search(heading):
        return "shut"
    if _WHICH_HOLDER.search(re.sub(r"[\s_\-/().]+", "", heading)):
        return "shut"
    found = _group_by_words(heading)
    return "shut" if found == "rule" and _A_KIND.search(heading) else found


def _group_by_words(heading):
    known = _every_word_known(heading)
    if (known and _NAMES_HOLDER.search(re.sub(_OUR_BANK, "", heading)) and _SAYS_ACCOUNT.search(heading)
            and not _A_MERE_CODE.search(heading)):
        # Every word known and one names the holder or the account itself. The word for account, card or book
        # must stand outside it: 持卡人 alone is a name.
        outside = _NAMES_HOLDER.sub("", re.sub(_OUR_BANK, "", heading))
        return "rule" if _SAYS_ACCOUNT.search(outside) else "shut"
    if known:
        return "ask"
    before = re.sub(_NOT_SOMEBODY, "", re.sub(_NUMBER_WORDS, "", heading))
    english = re.sub(r"(?:Account|Card|Acct).*$", "", heading)
    return "shut" if _SOMEBODY.search(before) or _SOMEBODY_ENGLISH.search(english) else "ask"


# A heading that names a name (彼方账户名称, 对端户名, AccountName, ACCT_NM): such a column is never a number column.
_A_NAME = re.compile(r"名称|名稱|[户戶姓]名|名字|名$|name|(?<![A-Za-z])nm(?![A-Za-z])|(?-i:(?<=[a-z])Nm(?![a-z]))", re.I)


def names_a_name(heading):
    """Whether a heading names a name, whatever number words stand beside it. A rule, not a question."""
    return bool(_A_NAME.search(re.sub(r"[\s/()]+", "", unicodedata.normalize("NFKC", str(heading or "")))))


def _party_group(heading):
    """The group of a heading for import's question: "shut" or "ask".

    Shut is a heading the own-number lists decide as the book's own number (本户账号, 我司账号, ThisAccountNo): it
    names the book, not the other party; so does one that says which of its holders is meant. Shut is one that names
    a name as well (`names_a_name`): it heads no numbers. Import has no group decided by rule, since the plain words for the other
    party are the import's own rules' business and are read there; and none shut by the form of a word, since
    the other party is itself named by words of that form (往来人, 相对方, 交易对象), so the form cannot tell a
    party from a backer. The models and the review told them apart on the wide test."""
    heading = unicodedata.normalize("NFKC", heading)
    if names_a_name(heading):
        return "shut"
    return "shut" if not _OTHER_SIDE.search(heading) and _group_by_words(heading) == "rule" else "ask"


_WORDS = {"own-number": _own_number_group, "party-account": _party_group}
_WORDS_SHA256 = {"own-number": sha256("\0".join((
    _HOLDER, _STATE, _NOUN, _ENGLISH, _SAYS_ACCOUNT.pattern, _A_MERE_CODE.pattern, _OUR_BANK, _SOMEBODY.pattern,
    _SOMEBODY_ENGLISH.pattern, _NOT_SOMEBODY, _NUMBER_WORDS, _OTHER_SIDE.pattern)).encode()).hexdigest()}
# Import's lists are the own-number lists read another way, without the words for which holder is meant.
_WORDS_SHA256["party-account"] = sha256("\0".join((
    "own-rule-shut", _WORDS_SHA256["own-number"], _A_NAME.pattern)).encode()).hexdigest()
_WORDS_SHA256["own-number"] = sha256(f"{_WORDS_SHA256['own-number']}\0{_WHICH_HOLDER.pattern}\0{_A_KIND.pattern}".encode()).hexdigest()
for _kind in KINDS.values():
    if _kind.words is not None and _kind.words not in _WORDS:
        raise ValueError("a kind's word lists are registered")


def _asked_whole(kind, written):
    """Whether a heading can be put to a model at all, before the kind's word lists: not empty, not longer than
    `HEADING_CHARS`, nothing that talks about the review or writes a meaning, and not a one-sided word."""
    quoted = shown_text.as_data(written, options=(*kind.meanings, *kind.meanings.values()), limit=HEADING_CHARS)
    if not written or quoted.removed or quoted.cut:
        return False
    if kind.unasked is not None:
        plain = unicodedata.normalize("NFKC", written)
        if kind.both_sides is not None:
            plain = re.sub(kind.both_sides, "", plain)
        if re.search(kind.unasked, plain, re.IGNORECASE):
            return False
    return True


def group(kind, heading):
    """Which of `GROUPS` a heading falls in for a kind, before any model.

    "unasked": the form never asks about it (`packet`), and the place stays open. "rule": the program decides it
    as the kind's allowing meaning from the words alone. "shut": the place stays open. "ask": the models are
    asked. A kind without word lists has only "unasked" and "ask"; import's has no "rule"."""
    written = " ".join(str(heading or "").split())
    if not _asked_whole(kind, written):
        return "unasked"
    return "ask" if kind.words is None else _WORDS[kind.words](written)


class Route(NamedTuple):
    """Where one place goes before any model (`route`)."""
    # "import": the import has settled the column; "words": the heading's words decide; "shut" and "unasked":
    # the place stays open; "ask": the two first models are asked.
    step: str
    # The kind's allowing meaning where the place is decided as such without a model: it then goes to the
    # program's proof, which is as strict as for a model's answer. None otherwise.
    meaning: str | None
    ask: bool  # the two first models are asked (`packet` gives the question)


def route(kind, heading, *, settled=None):
    """`Route` of one place: first what the import has settled, then the heading's words, then the models.

    A recognised heading fixes a column's meaning, and a fact is not sent to a model (user, 2026-12-24 and
    2026-12-25). `settled` is what the import has already registered for this column in this table, by its
    heading, a template or a person's choice: True where that is what the kind's allowing meaning stands for (the
    book's own account or card for the own-number kind), False where it is anything else (the other party's,
    another use), None where the import left the column without a meaning. A column whose use the import holds
    undecided between candidates is not settled and not left without a meaning either: the domain does not ask
    about it at all, as before.

    Only a column the import left without a meaning reaches the heading's words, and only what they neither
    decide nor shut reaches the models."""
    if settled is True:
        return Route("import", kind.yes, False)
    if settled is False:
        return Route("import", None, False)
    if settled is not None:
        raise ValueError("what the import settled is True, False or None")
    found = group(kind, heading)
    if found == "rule":
        return Route("words", kind.yes, False)
    return Route(found, None, found == "ask")


def packet(kind, heading, fact, order="forward"):
    """(material, question, options) of one place for one first model, with the options in `order`; None for a
    heading that is not asked about. `fact` is a code of `kind.facts`, which the caller has checked on the column.

    The heading is the statement's own text. It is quoted as data, with the sentence that says so. It is asked
    about whole: one longer than `HEADING_CHARS`, an empty one, and one that talks about the review, writes a
    meaning's code as a word of its own (also beside Chinese text or punctuation) or repeats a meaning's wording
    are not asked about, and their place stays open. Neither is one the kind rules out by itself
    (`Kind.unasked`), nor one the kind's word lists decide or shut (`group`): only the "ask" group has a question.
    Before any of this the caller asks `route` what the import has settled for the column."""
    if order not in ORDERS:
        raise ValueError("an order is forward or backward")
    if fact not in kind.facts:
        raise ValueError("a fact of the column the caller has checked")
    written = " ".join(str(heading or "").split())
    if group(kind, written) != "ask":
        return None
    quoted = shown_text.as_data(written, options=(*kind.meanings, *kind.meanings.values()), limit=HEADING_CHARS)
    codes = list(kind.meanings) if order == "forward" else list(reversed(kind.meanings))
    material = shown_text.PREFACE + kind.setting.format(heading=quoted.text, fact=kind.facts[fact])
    return material, kind.question, {code: kind.meanings[code] for code in codes}


def asks(kind, heading, fact):
    """Whether the heading of a place is asked about. Where it is not, the place stays open as `NOT_ASKED`."""
    return packet(kind, heading, fact) is not None


# The support line: the review's yes may be written only where the two first models themselves give the allowing
# meaning this much probability, each the lower of its two option orders. D3-nano reads headings far better than
# d1-2B (53 to 54 of 56 development headings against 41 to 42), so the line rests on it and d1-2B must only not be
# against. Chosen on 94 development headings (2026-12-26): at these lines none of the 48 near-misses reaches the
# review and 36 of the 46 true headings do. The hard near-misses get high support from the first models
# themselves (a membership card number .69 and .87), so a low line on both does not hold them back. The lines
# are confirmed, or moved, on headings nobody used for the choice before anything is frozen; from then on they
# are part of the question's version, which they are in already (`version`).
SUPPORT = MappingProxyType({"d3-nano": .9, "d1-2b": .3})
# The ratio line: D3-nano must also give the allowing meaning far more than the kind's rival, the meaning a
# near-miss is most dangerously taken for (`Kind.rival`, `Kind.ratio`): ln(P(yes) / P(rival)), the lower of both
# option orders. On the wide test the support lines let an owner's account through (D3-nano .94 for "own", and
# the review said yes); its ratio was 4.0 where the true headings that pass lie mostly above 5.5. The ratio is a
# difference of log-probabilities, so it gets the same allowance between computers as a probability's log-odds
# (`calibration.DRIFT`): a held-out run counts at the line minus that.
RATIO_MODEL = "d3-nano"
# Whether the two first models' agreement on the allowing meaning at the gate is the answer by itself. It was, as
# the form was first fixed. The wide test (2026-12-27) found near-misses on which both name the allowing meaning
# above the gate (accounts headed as a vehicle's and a property's owner's), so it is not any more (coordinator,
# for both kinds): every answer needs the review's yes as well, and the review is asked wherever the first
# models' lines stand. Part of the question's version.
AGREEMENT_WRITES = False
#
# Every line of this form is judged by what a held-out run would count, which is one allowance lower on each
# line and without the dissent (`held_out`), not by what the product counts: a line that is clean in the product
# can still let a near-miss through there, and one such yes fails the sealed run.


class Reading(NamedTuple):
    """What one first model says a place names: the meaning it gave in both orders, or None where its answer
    moved with the order or did not come; the lower of its two confidences; and `support`, the lower of the two
    probabilities it gave the kind's allowing meaning, whichever meaning it chose, or None where it stated no
    probabilities; and `ratio`, the lower of the two ln(P(allowing meaning) / P(the kind's rival)), or None where
    the kind names no rival or a probability was not stated; and `lead`, the lowest ln(P(allowing meaning) /
    P(other meaning)) over all other meanings and both orders, or None where one of them was not stated."""
    meaning: str | None
    confidence: float | None
    support: float | None = None
    ratio: float | None = None
    lead: float | None = None

    def sure(self, meaning=None, *, threshold=GATE):
        """Whether the model named a meaning (`meaning`, or any) the same in both orders and at `threshold`."""
        return (self.meaning is not None and (meaning is None or self.meaning == meaning)
                and self.confidence is not None and self.confidence >= threshold)


def reading(kind, forward, backward):
    """One model's `Reading` from its two answers (`Choice`, or None where one did not come). The support comes
    from the probabilities an answer carries (`native.Stated`); a plain `Choice` gives none."""
    if not all(isinstance(answer, Choice) and answer.choice in kind.meanings for answer in (forward, backward)):
        return Reading(None, None, None, None)

    def given(answer, meaning):
        stated = getattr(answer, "probabilities", None)
        return None if stated is None or meaning is None else normalized_confidence(stated.get(meaning))

    stated = [given(answer, kind.yes) for answer in (forward, backward)]
    support = None if None in stated else min(stated)
    rivals = [given(answer, kind.rival) for answer in (forward, backward)]
    ratio = None if None in stated or None in rivals else min(_log_ratio(yes, rival) for yes, rival in zip(stated, rivals))
    others = [(yes, given(answer, meaning)) for answer, yes in zip((forward, backward), stated)
              for meaning in kind.meanings if meaning != kind.yes]
    lead = None if any(None in pair for pair in others) else min(_log_ratio(*pair) for pair in others)
    if forward.choice != backward.choice:
        return Reading(None, None, support, ratio, lead)
    confidences = [normalized_confidence(answer.confidence) for answer in (forward, backward)]
    return Reading(forward.choice, None if None in confidences else min(confidences), support, ratio, lead)


def _log_ratio(yes, rival):
    """ln(yes / rival) of two probabilities; without a bound where one of them is 0."""
    if yes <= 0:
        return -math.inf
    return math.inf if rival <= 0 else math.log(yes / rival)


class Outcome(NamedTuple):
    """What the two first models' readings of one place allow."""
    # "agreed": both name `meaning` at the first gate; "review": they differ, are unsure or are below it.
    state: str
    meaning: str | None
    # The two first models do not give the allowing meaning the support a review's yes needs (`SUPPORT`), or
    # D3-nano does not give it the kind's ratio over the rival (`Kind.ratio`) or lead over the others (`Kind.lead`): a review's yes about this place
    # cannot be written, and its review is not asked.
    unsupported: bool
    # A first model names another meaning than the allowing one, in both orders and at the dissent line
    # (`DISSENT`): on this computer a review's yes about this place is not written. Never set in a held-out run.
    against: bool = False


def lowered(value):
    """A line as it is taken one drift lower: what a figure at `value` on one computer is at least on another."""
    odds = value * math.exp(-calibration.DRIFT)
    return odds / (odds + 1 - value)


# The dissent line. A first model that names, in both option orders and with at least this confidence, a meaning
# other than the allowing one speaks against the answer, and a review's yes is then not written. The support
# line alone would let d1-2B choose another meaning at up to 0.70 as long as it leaves the allowing one 0.30.
#
# This is what the veto of the first form did, with its hole closed: it only ever takes a write away, on the
# computer at hand and by that computer's figures, and it decides nothing about what a held-out run asks or
# counts. On another computer the model may name something else, so a held-out run does not apply it at all
# (`held_out`): what it counts is then everything any computer could write. On the 94 development headings it
# costs none of the 36 true ones that pass the support lines. Part of the question's version.
DISSENT = lowered(GATE)


def product(first_threshold=None):
    """What `outcome` goes by in the product, on any computer: {"threshold", "support", "dissent",
    "ratio_allowance"}.

    A first answer's figures may differ between two computers by `calibration.DRIFT`. So that this computer
    writes no more than the one of the held-out run, the first gate is raised by the drift
    (`calibration.carried`) and the support lines stand as they are, where the held-out run counts both one
    drift lower (`held_out`): an agreement or a support that passes here passed there.

    `first_threshold` is the unit's first threshold as `calibration.lookup` gives it, which is already carried
    to this computer and is not raised a second time. The gate is never below the routing gate carried here."""
    return {"threshold": max(calibration.carried(GATE), first_threshold or 0), "support": SUPPORT, "dissent": DISSENT,
            "ratio_allowance": 0.}


# A held-out run of the acceptance sets, on the computer it is made on. A development setting, named by the
# command that runs a set; never in a distributed build: the desktop passes no `FUNDS_TRACE_*`
# setting on, and a frozen program ignores it. It changes no question and no version: what is measured under it
# is the product's own form. It is honoured only where the program's data folder is marked as a run's own
# (`HELD_OUT_MARK`), so that a held-out run can write nowhere else.
HELD_OUT_RUN = "FUNDS_TRACE_HELD_OUT_RUN"
HELD_OUT_MARK = "held-out-run"


def _held_out_run(environ=None, frozen=None, data=None):
    value = (os.environ if environ is None else environ).get(HELD_OUT_RUN)
    if not value or (getattr(sys, "frozen", False) if frozen is None else frozen):
        return False
    if value != "1":
        raise ValueError(f"{HELD_OUT_RUN} is 1 or not set")
    if not ((paths.DATA_DIR if data is None else data) / HELD_OUT_MARK).is_file():
        raise ValueError(f"{HELD_OUT_RUN}: the data folder is not marked as a held-out run's own")
    return True


HELD_OUT = _held_out_run()


def held_out():
    """What `outcome` goes by in a held-out run: {"threshold", "support", "dissent", "ratio_allowance"}. The
    first gate is the unraised routing gate, the support lines and the kind's ratio and lead lines are one drift lower than
    the product's, and no dissent is applied: the run counts zero error at these, and the product then asks more
    (`product`)."""
    return {"threshold": GATE, "support": MappingProxyType({tag: lowered(line) for tag, line in SUPPORT.items()}),
            "dissent": None, "ratio_allowance": calibration.DRIFT}


def review_range():
    """In a held-out run the review is asked also for an agreement in which a first model is below this. On
    another computer a confidence may be one drift lower and the gate is one drift higher, so such an agreement
    goes to the review somewhere, and its review answer must be measured: the routing gate raised twice."""
    return calibration.carried(calibration.carried(GATE))


class Plan(NamedTuple):
    """What follows from the two first models' readings of one place, in the product or in a held-out run."""
    outcome: Outcome  # at the setting's first gate and support lines
    # The two agree on the allowing meaning at the first gate: with the domain's proof, that is the answer.
    first_yes: bool
    # The review is to be asked. In a held-out run also where `first_yes` holds: both results are recorded then,
    # the agreement's as the answer and the review's as the review path's own.
    ask_review: bool


def plan(kind, readings, first_threshold=None):
    """`Plan` for one place. The same in every area, so that a held-out run covers the same range everywhere.

    In the product the review is asked where the two do not agree at the gate and both give the allowing
    meaning its support (`SUPPORT`). In a held-out run (`HELD_OUT`) the gate is the unraised routing gate and
    the support lines are one drift lower, and the review is asked over the whole range another computer would
    send to it: wherever the support stands at the lowered lines, unless the two agree on the allowing meaning
    at `review_range()`, which is an agreement on every computer. Where the agreement does not write by itself
    (`AGREEMENT_WRITES` false), nothing is the answer without the review, and it is asked wherever the support
    stands, agreement or not.

    One drift is exact for the support: a support at the product's line on any computer is at least the lowered
    line on the held-out one, so no review is asked anywhere that the held-out run did not ask. An earlier form
    let a first model that named another meaning with confidence forbid the review's yes. That had a hole: on
    another computer the model may name something else, not only be less sure, and the veto is then gone."""
    found = outcome(kind, readings, **(held_out() if HELD_OUT else product(first_threshold)))
    first_yes = AGREEMENT_WRITES and found.state == "agreed" and found.meaning == kind.yes
    # A review whose yes could not be written here is not asked: no support, or a first model against.
    writable = not found.unsupported and not found.against
    if not AGREEMENT_WRITES:
        # No answer without the review: it is asked wherever its yes could be written, agreement or not.
        return Plan(found, False, writable)
    if not HELD_OUT:
        return Plan(found, first_yes, found.state == "review" and writable)
    settled = all(item.sure(kind.yes, threshold=review_range()) for item in readings.values())
    return Plan(found, first_yes, not settled and writable)


def outcome(kind, readings, *, threshold=GATE, support=SUPPORT, dissent=DISSENT, ratio_allowance=0.):
    """`Outcome` of one place from the two models' readings ({"d1-2b": Reading, "d3-nano": Reading}).

    `threshold` is the first gate: an agreement below it goes to the review. `support` gives each model's line
    for the probability of the allowing meaning; a model that stated no probabilities gives no support.
    `dissent` is the confidence from which a first model's other meaning, named in both orders, takes a
    review's yes away; None in a held-out run, which applies none. `ratio_allowance` is taken off the kind's
    ratio line and its lead line (`Kind.ratio`, `Kind.lead`, for `RATIO_MODEL`): 0 in the product, the drift in a held-out run. The defaults are
    the unraised gate with the product's support, ratio and dissent lines; at that gate they take more agreements
    than the product does, so a caller passes `product(...)` or `held_out()`, as `plan` does."""
    if set(readings) != set(gates.FIRST) or not all(isinstance(item, Reading) for item in readings.values()):
        raise ValueError("a place is read by the two first models")
    if not GATE <= threshold <= 1 or set(support) != set(gates.FIRST) or not all(
            type(line) in (int, float) and 0 < line <= SUPPORT[tag] for tag, line in support.items()):
        raise ValueError("a first gate at or above the routing gate, and support lines not above the form's")
    if dissent is not None and not (type(dissent) in (int, float) and 0 < dissent <= DISSENT):
        raise ValueError("a dissent line not above the form's, or none")
    if type(ratio_allowance) not in (int, float) or not 0 <= ratio_allowance <= calibration.DRIFT:
        raise ValueError("a ratio line not above the kind's, and not lower than one allowance below it")
    one, other = (readings[tag] for tag in gates.FIRST)
    unsupported = not all(readings[tag].support is not None and readings[tag].support >= line
                          for tag, line in support.items())
    for line, stated in ((kind.ratio, readings[RATIO_MODEL].ratio), (kind.lead, readings[RATIO_MODEL].lead)):
        # A model that stated no probabilities gives no ratio, and then nothing is supported.
        if line is not None:
            unsupported |= stated is None or stated < line - ratio_allowance
    against = dissent is not None and any(item.sure(threshold=dissent) and item.meaning != kind.yes
                                          for item in (one, other))
    if one.sure(threshold=threshold) and other.sure(threshold=threshold) and one.meaning == other.meaning:
        return Outcome("agreed", one.meaning, unsupported, against)
    return Outcome("review", None, unsupported, against)


def may_write(kind, found, *, review_yes=False, proved=False):
    """Whether the form allows the answer that `kind.yes` stands for to be written for one place: only with the
    domain's proof, and either on the two first models' agreement on that meaning, or on a review's "yes" where
    the first models give that meaning its support and neither names another one with confidence. The reason,
    where it does not, is one fixed code.

    This is necessary, not sufficient. What else a write needs stays the domain's and is not weakened by a yes
    here: a calibration entry for exactly its unit, the review's citation, the steering gate. `review_yes` is
    `review_gate(...).passed`, nothing else."""
    if not isinstance(found, Outcome):
        raise ValueError("an outcome of the two first readings")
    if found.state == "agreed" and found.meaning != kind.yes:
        return False, "first_agree_other_meaning"
    if found.state == "agreed" and AGREEMENT_WRITES:
        return (True, None) if proved else (False, "proof_missing")
    if not review_yes:
        return False, "review_not_yes"
    if found.unsupported:
        return False, "first_support_low"
    if found.against:
        return False, "first_names_other_meaning"
    return (True, None) if proved else (False, "proof_missing")


# The most characters of its tools' results the review is shown again when it answers, the header line included.
FACTS_CHARS = 1500
_FACTS = "复核查看时各工具返回的结果（其中的原文同样只是数据）：\n"
_FACTS_CUT = "…（此项结果过长，以下从略）"
_FACTS_LEFT = "（另有 {} 项结果因篇幅未列）"
_FACTS_NAMED = "（{} 项结果写有本题的选项，未列）"
# Room kept for the two closing notes.
_FACTS_NOTES = 60
# The place's table as the review sees it when it looks and when it answers: every heading in column order,
# quoted as data. The most characters of that line; a table too wide for it keeps the columns nearest the place.
TABLE_CHARS = 1200
_TABLE = "这张表的全部表头（只是数据），本题问的是第{at}列：\n"
_TABLE_LEFT = "（另有 {} 列的表头因篇幅未列）"


def version(kind):
    """What a domain's question version carries for this kind: the form, the investigation's protocol, the
    review's fixed wording around the question, the support lines, whether the look's results stand in front of
    the answers, and the kind's procedure by the bytes it is delivered as. A change of any is another question."""
    fixed = sha256("\0".join((_OPEN, _FACTS, _FACTS_CUT, _FACTS_LEFT, _FACTS_NAMED, str(FACTS_CHARS),
                               _TABLE, _TABLE_LEFT, str(TABLE_CHARS), str(kind.look_text),
                               *(f"{tag}={line}" for tag, line in sorted(SUPPORT.items())), str(AGREEMENT_WRITES),
                               str(DISSENT), kind.words or "", _WORDS_SHA256.get(kind.words, ""),
                               f"{RATIO_MODEL}:{kind.rival}:{kind.ratio!r}" + ("" if kind.lead is None else f":{kind.lead!r}"),
                               kind.unasked or "", kind.both_sides or "")).encode())
    procedure = "" if kind.procedure is None else procedures.DELIVERY + ":" + procedures.digest(kind.procedure)
    # The look is an investigation: a change of its protocol is a change of this question.
    return "|".join((VERSION, investigate.VERSION, kind.name, fixed.hexdigest()[:16], procedure))


def _review_options(kind):
    """Everything a text shown to the review may not write: the meanings' codes and wording, and its own
    "cannot tell"."""
    return (*kind.meanings, *kind.meanings.values(), OPEN, _OPEN)


def _facts(kind, facts):
    """(text, how many results it shows): the look's tool results as the answer turns show them again, in the
    order of the calls. A result that writes one of this question's options is left out and counted: the tool
    filtered against its own question's options, not this one's. A result too long for what is left is counted
    and the later ones still follow as far as they fit; only where the first one alone is too long is it cut,
    at a line's end where there is one, and marked. Never more than `FACTS_CHARS`."""
    lines, left, named, room = [], 0, 0, FACTS_CHARS - len(_FACTS) - _FACTS_NOTES
    for name, text in facts:
        if shown_text.names(text, _review_options(kind)):
            named += 1
            continue
        line = f"{name}：{text}"
        if len(line) + 1 > room:
            if lines or room <= len(name) + 1 + len(_FACTS_CUT) + 40:
                left += 1
                continue
            # The first result alone is over the limit: its beginning is still shown, so that the answers are
            # never blind after a look that read something.
            line = line[:room - len(_FACTS_CUT) - 1]
            line = (line[:line.rindex("\n")] if "\n" in line[len(name) + 40:] else line) + _FACTS_CUT
        lines.append(line)
        room -= len(line) + 1
    notes = ([_FACTS_LEFT.format(left)] if left else []) + ([_FACTS_NAMED.format(named)] if named else [])
    return (_FACTS + "\n".join([*lines, *notes]) + "\n" if lines or notes else ""), len(lines)


def _table(kind, table):
    """The line that shows the place's table: `table` is (the headings of the table in column order, the place's
    column counted from 1). Each heading is quoted as data; one that talks about the review or writes one of this
    question's options is shown as the mark for such text. A table too wide for the line keeps the columns
    nearest the place and says how many are left out."""
    if table is None or not table[0]:
        # No table at hand, or a place outside the ledger rows, which has no headings: nothing is shown, and
        # answers without the table in front pass no gate.
        return ""
    headings, at = table
    headings = [" ".join(str(heading or "").split()) for heading in headings]
    if type(at) is not int or not 1 <= at <= len(headings):
        raise ValueError("the place's column lies in its table")
    shown = {number: f"第{number}列" + shown_text.as_data(heading, options=_review_options(kind), limit=HEADING_CHARS).text
             for number, heading in enumerate(headings, 1)}
    kept, room = set(), TABLE_CHARS - len(_TABLE) - len(_TABLE_LEFT) - 8
    for number in sorted(shown, key=lambda number: (abs(number - at), number)):
        if len(shown[number]) + 1 > room:
            break
        kept.add(number)
        room -= len(shown[number]) + 1
    left = len(shown) - len(kept)
    return (_TABLE.format(at=at) + "、".join(shown[number] for number in sorted(kept))
            + (_TABLE_LEFT.format(left) if left else "") + "\n")


def review_packet(kind, heading, fact, order="forward", *, facts=(), table=None, card=""):
    """(text, question, options) of one place for the review model's answer: the first models' question word for
    word (`packet`), under the kind's procedure where it has one, after the place's table (`table`, see `_table`)
    and, where the kind has it so (`Kind.look_text`), what the review's own tools returned when it looked
    (`facts`, as `Look.facts`), with one more option for a heading whose meaning it cannot tell. None for a
    heading that is not asked about, which for the review includes one that writes its "cannot tell". Raises
    `procedures.ProcedureMismatch` when the shipped procedure is not the registered one.

    A measurement of the other form asks with `kind._replace(look_text=...)`: another question by its version.

    `card` is the program's comparisons for and against the allowing meaning as their fixed lines
    (`evidence_lines`), the same bytes the look was shown; the program adds nothing else of its own, and nobody's conclusion. The look's
    tool results are shown as the tools gave them and may hold counts and the import's reading of a column."""
    found = packet(kind, heading, fact, order)
    if found is None or shown_text.names(" ".join(str(heading or "").split()), (OPEN, _OPEN)):
        return None
    material, question, options = found
    procedure = "" if kind.procedure is None else procedures.block(kind.procedure).strip("\n") + "\n"
    front = _facts(kind, facts)[0] if kind.look_text else ""
    return procedure + _table(kind, table) + card + front + material, question, {**options, OPEN: _OPEN}


class Look(NamedTuple):
    """Part one of a review: what the review model named after it looked at the originals with the domain's
    tools, and what those tools returned to it."""
    answer: str | None  # a meaning's code, `OPEN`, or None where the investigation gave no answer
    reason: str | None  # the investigation's reason code where it gave none: the question is then unfinished
    facts: tuple  # ((tool, the text the review model received), ...) in the order of the calls
    result: object  # the investigation's `AgentResult`: its counts, stage, witness and receipt paths
    place: tuple = ()  # (kind's name, heading, fact): the place this look was about
    table: bool = False  # whether the place's table stood ahead of the look's question


def _place(kind, heading, fact):
    return kind.name, " ".join(str(heading or "").split()), fact


def look(provider, kind, heading, fact, decision, tools, schemas, binding, active, *, context="", witness=None,
         trace=None, table=None, card="", verdict=None):
    """The review model investigates one place with the domain's tools, on the narrow question and under the
    kind's procedure: `Look`. None for a heading that is not asked about.

    `decision` carries the first answers the domain formed (`formed`), so the investigation matches no exchange
    of the first models and shows none of their answers. `tools`, `schemas`, `binding`, `witness` and `trace` are
    the domain's, as for every investigation (`investigate.agent`); `context` says what the tools reach, and
    `table` is the place's table (`_table`), which the program shows ahead of it. `card` is the program's
    comparisons as fixed lines and `verdict` what the look's hand-in may cite of them (`evidence_lines.spec`): the
    domain then checks what it rests on. The domain builds its tools so
    that no result writes one of this question's options (`_review_options`): a result that does is left out
    when the review answers.

    What the review model received from each of the question's own evidence tools is kept, so that it answers
    with it in view (`ask_review`): only results that were delivered, not a result the review gate withheld,
    refused or did not repeat, and nothing of the tools that only locate (knowledge base, case database). It is
    taken from the review gate's own account of each call (`_ReviewExchange._run`, the "tool" event with the
    text sent and the finding's digest), the same account a tester's trace receives.

    A look that ends without an answer keeps the investigation's own reason, by which the registry asks again
    or settles as for every investigation; one whose answer other than the allowing meaning came while a call
    could not be answered is unfinished (`investigate.left_unread`).
    A shipped procedure that is not the registered one fails closed as a failed tool.

    A question that looks at several places hands each look a decision with a review library of its own
    (`decision.wiki`): the library serves one investigation per decision, and a second look on the same one
    ends as a failed tool."""
    found, place = packet(kind, heading, fact), _place(kind, heading, fact)
    if found is None or shown_text.names(place[1], (OPEN, _OPEN)):
        return None
    material, question, options = found
    try:
        procedure = "" if kind.procedure is None else procedures.block(kind.procedure)
    except procedures.ProcedureMismatch:
        failed = investigate.AgentResult(None, "investigation_tool_failed", stage="procedure_mismatch")
        return Look(None, failed.reason, (), failed, place)
    delivered = []
    # The question's own evidence tools. What a tool that only locates returned (the knowledge base and the case
    # database, which the investigation is told are no basis) is never shown again as a result.
    own = {name for name in tools if name not in investigate.optional_tools(tools)}

    def told(event, **fields):
        # The review gate tells each call with the text it answered it with. A finding carries its digest; the
        # gate's own lines (withheld, refused, repeated, unavailable) do not.
        summary = fields.get("summary")
        if (event == "tool" and isinstance(summary, dict) and "finding_sha256" in summary
                and isinstance(fields.get("result"), str) and fields["result"] and fields.get("tool") in own):
            delivered.append((fields["tool"], fields["result"]))
        if trace is not None:
            trace(event, **fields)

    shown = _table(kind, table)
    context = shown + card + (context if not context or context.endswith("\n") else context + "\n")
    result = investigate.agent(provider, decision, material, question, {**options, OPEN: _OPEN}, tools, schemas,
                               binding, active, supplement=context + procedure, witness=witness, abstain=(OPEN,),
                               trace=told, **({} if verdict is None else {"verdict": verdict}))
    if result.answer is not None and result.answer != kind.yes and result.unread:
        result = investigate.left_unread(result)
    answer = result.answer if result.answer in options or result.answer == OPEN else None
    reason = None if answer is not None else result.reason or "investigation_reply_invalid"
    return Look(answer, reason, tuple(delivered), result, place, bool(shown))


class Reviewed(NamedTuple):
    """The review of one place. `forward` and `backward` are the review model's answers to the narrow question,
    one per option order: a meaning's code, `OPEN`, or None for a reply that names no option or a turn that was
    not asked. `failure` is the reason code where the host could not serve a turn. `look` is what it named after
    looking at the originals (`Look.answer`), with `looked` false where no look was made and `look_reason` the
    look's own reason where it ended without an answer. `received` counts the results of the question's own
    tools the look received: a look that received none has not seen the table. `shown` counts those of them
    that stood in front of the two answers, and `table` says whether the place's table (all its headings)
    stood in front of the look and of the two answers.

    Only `review_gate(...).passed` may be handed to `may_write` as the review's yes."""
    forward: str | None
    backward: str | None
    failure: str | None = None
    look: str | None = None
    looked: bool = False
    look_reason: str | None = None
    shown: int = 0
    received: int = 0
    table: bool = False
    # Why the program let no answer stand on its own comparisons (`evidence_lines.refusal`): a line against the
    # allowing meaning, or a look that did not rest on what speaks for it. The answers are then not asked.
    refused: str | None = None

    def both_orders(self, kind):
        """Whether both answers name the allowing meaning: a measure, not a yes. Asked once, the model leans to
        an option by its place in the list."""
        return self.failure is None and self.forward == self.backward == kind.yes


# One review answers about one place in this many exchanges after its look: one turn per option order.
REVIEW_EXCHANGES = len(ORDERS)


def ask_review(provider, kind, heading, fact, active, *, looked=None, measure=False, table=None, card=""):
    """Part two of a review: the review model answers the narrow question about one place in both option orders
    (`REVIEW_EXCHANGES` turns through the review host), with the place's table in front and, where the kind has
    it so, what its look returned: `Reviewed`.

    `looked` is the place's own `Look` (another place's is refused) and `table` its table (`_table`). The two
    answers are asked only where they can still make a yes: after a look that named the allowing meaning and
    received something. After any other look they are not asked, unless `measure` asks for them (a development
    run); they never change what `review_gate` says then. Without a look the answers are blind, which measures
    but never passes `review_gate`.

    None when `active` says the grant is gone or the heading is not asked about. A host that cannot serve a turn
    gives `Reviewed(..., failure=reason)`, and the question stays open; a runtime that cannot serve at all raises
    `Unavailable` to the queue, as for every review."""
    if looked is not None and looked.place != _place(kind, heading, fact):
        raise ValueError("the look of another place")
    # The table counts only if it stood in front of the look as well as of the answers.
    seen = {"table": bool(_table(kind, table)) and (looked is None or looked.table)}
    if looked is not None:
        # A result that writes one of this question's options is not counted as read: its tool filtered against
        # another question's options, and it is never shown again.
        received = sum(not shown_text.names(text, _review_options(kind)) for _name, text in looked.facts)
        seen |= {"look": looked.answer, "looked": True, "look_reason": looked.reason, "received": received,
                 "shown": _facts(kind, looked.facts)[1] if kind.look_text else 0}
    if looked is not None and (looked.answer is None or (looked.answer != kind.yes or not seen["received"]) and not measure):
        # No answer could make a yes: the look named none, named another meaning, or received nothing.
        return Reviewed(None, None, None, **seen) if active() else None
    if not review.ready(provider):
        return Reviewed(None, None, review.UNAVAILABLE, **seen) if active() else None
    answers = []
    for order in ORDERS:
        asked = review_packet(kind, heading, fact, order, facts=() if looked is None else looked.facts, table=table, card=card)
        if asked is None or not active():
            return None
        try:
            answers.append(review.choice(provider, *asked, active=active))
        except review._Unserved as failure:
            answers += [None] * (len(ORDERS) - len(answers))
            return Reviewed(*answers, failure.args[0], **seen) if active() else None
    return Reviewed(*answers, None, **seen) if active() else None


def review_measured(entry):
    """`measured` for `review_gate`, from the unit's calibration entry as it applies on this computer
    (`calibration.lookup`): its review path was held out in this form, under this model start. Under another
    start the entry carries no review measure, and the review's yes stays an offer."""
    return calibration.review_in_both_orders(entry)


def review_gate(kind, reviewed, *, measured, cited):
    """The gate the review of one place passes, as every area records it (`gates.Gate`).

    The review states no confidence here. Naming the allowing meaning after the look and in both option orders
    stands where a calibrated confidence stands for an investigation's answer (`gates.investigation_gate`).
    `cited`: the place is the citation; the program found it, and the domain reads it again at the write.
    `measured`: the unit's calibration entry holds its review path for this model start (`review_measured`), as
    for every review that may be written. It is checked last: a gate that fails as `review_vote_unmeasured` has
    passed everything else, which is what a held-out run, made before any entry exists, counts as the review's
    yes (`review_accepts`).

    A look that ended without an answer hands the investigation's own reason on, and the domain records the
    look's counts beside it. The registry then does what it does for that reason of any investigation: a
    timeout, a host that did not serve, a failed tool and an unread call are unfinished and asked again; a reply
    the model itself got wrong is settled, since on the same input it would answer the same. A look that says
    "cannot tell" or names another meaning is no yes, whatever the answers say; neither is one that received no
    result of the question's own tools, nor answers that did not have the place's table in front."""
    if not isinstance(reviewed, Reviewed):
        raise ValueError("the review of a place")
    if reviewed.refused is not None:
        return gates.Gate(False, None, reviewed.refused)
    if reviewed.failure is not None:
        return gates.Gate(False, None, reviewed.failure)
    if reviewed.looked and reviewed.look is None:
        return gates.Gate(False, None, reviewed.look_reason or "investigation_reply_invalid")
    if reviewed.looked and reviewed.look == OPEN:
        return gates.Gate(False, None, "review_abstained")
    if reviewed.looked and reviewed.look != kind.yes:
        return gates.Gate(False, None, "review_disagree")
    if reviewed.looked and not reviewed.received:
        # It named the allowing meaning without a result of its tools: it has not seen the table.
        return gates.Gate(False, None, "review_evidence_missing")
    if None in reviewed[:2]:
        return gates.Gate(False, None, "review_invalid")
    if OPEN in reviewed[:2]:
        return gates.Gate(False, None, "review_abstained")
    if not reviewed.both_orders(kind):
        # Another meaning, or an answer that moved with the order.
        return gates.Gate(False, None, "review_disagree")
    if not reviewed.looked or not reviewed.table or cited is not True:
        # Two blind answers, answers without the place's table in front, or no place to cite.
        return gates.Gate(False, None, "review_evidence_missing")
    if measured is not True:
        return gates.Gate(False, None, "review_vote_unmeasured")
    return gates.Gate(True, kind.yes, None)


def review_accepts(kind, reviewed, *, cited, proved):
    """Whether the review path alone gives the allowing answer for one place: the review's yes, whether or not
    the unit is measured yet, and the domain's proof. This is the review's own answer of a held-out run (the
    second answer file), also for a place the first models' agreement had settled. The first models' support is
    not part of it: it decides where the review is asked at all (`plan`).

    Only in a held-out run: it takes a yes without a measurement, so the product must never go by it."""
    if not HELD_OUT:
        raise ValueError("the review path's own answer is counted in a held-out run only")
    gate = review_gate(kind, reviewed, measured=True, cited=cited)
    return gate.passed and proved is True


def formed(kind, readings):
    """The two first models' readings of one place as the first answers of the review's question about it
    (`Formed`): each model's meaning, or `OPEN` at confidence 0 where its answer moved with the order."""
    if set(readings) != set(gates.FIRST):
        raise ValueError("a place is read by the two first models")
    stated = lambda item: 0. if item.meaning is None or item.confidence is None else item.confidence
    return Formed({tag: Choice(item.meaning or OPEN, stated(item)) for tag, item in readings.items()})


# The first answers a domain records for its own question, formed by the program from the two models' readings of
# its places (`desktop_model_trial.FormedFirst`): read-only. The review that follows matches no exchange of the
# first models and is shown none of their answers, so that it reads the headings by itself.
Formed = native.FormedFirst


class Readings(dict):
    """{"d1-2b": Reading, "d3-nano": Reading} of one place, with the proof of every request behind them: `digests`
    are the two requests (forward, backward) and `receipts` the transport receipts of each, as the provider gave
    them, or None where it gives none."""
    digests: tuple = ()
    receipts: tuple = ()

    def receipt(self):
        """What a domain records of this place with the proof of an answer it writes: the form's version and, per
        order, the request and both models' transport receipts. The official review receipt names no first
        request for a formed decision, so this record is the proof that the two models were asked. It holds no
        text of the case. An attempt that writes nothing keeps counts only, like every other question."""
        return {"heading_meaning": VERSION, "first_formed": 1,
                "requests": [{"order": order, "request_sha256": digest,
                              **({} if proof is None else {"transport": proof})}
                             for order, digest, proof in zip(ORDERS, self.digests, self.receipts)]}


def ask(provider, kind, places, active):
    """Ask the two first models what the heading of each place names, each in both option orders: one `Readings`
    per place, in the order of `places`. None when `active` says the grant is gone. `places` are the question's
    places as (heading, fact) (`packet`); a caller passes only headings that are asked about (`asks`).

    All places of a question go in one call, since they are one unit under a queue's kept answers
    (`keeping_first_answers`): both orders of every place are kept, or nothing is. An attempt that is cut before
    the last answer keeps nothing, so that the next one starts with the first models loaded: the queue starts an
    attempt that has kept answers with the reviewer alone. A ticket asks one heading question, in one call: a
    second call, or a plain `first_answers` after it, replaces what was kept. After asking, the provider holds no
    exchange of the first models: the review's question is another one."""
    places = [(" ".join(str(heading or "").split()), fact) for heading, fact in places]
    if not places:
        raise ValueError("a question has a place")
    packets = {place: [packet(kind, *place, order) for order in ORDERS] for place in dict.fromkeys(places)}
    if any(None in pair for pair in packets.values()):
        raise ValueError("a heading that is not asked about")
    answered = ask_packets(provider, packets, active)
    if answered is None:
        return None
    found = {}
    for place, (answers, digests, receipts) in answered.items():
        forward, backward = answers
        read = Readings({tag: reading(kind, forward.get(tag), backward.get(tag)) for tag in gates.FIRST})
        read.digests, read.receipts = digests, receipts
        found[place] = read
    return tuple(found[place] for place in places)


def ask_packets(provider, packets, active):
    """{place: (answers, request digests, receipts)}, each a tuple in the order of the place's packets, for
    ``packets`` {place: [(material, question, options), ...]}: one unit under a queue's kept answers (`ask`).
    None when `active` says the grant is gone."""
    bodies = {place: [native._first_packet(*item) for item in items] for place, items in packets.items()}
    digests = {place: [sha256(body).hexdigest() for body in items] for place, items in bodies.items()}
    kept = native._kept_first.get()
    whole = kept is None or all((kept[1], digest) in kept[0] for items in digests.values() for digest in items)
    if not whole:
        kept[0].clear()  # Part of a unit is none.
    found, pairs = {}, []
    try:
        for place, items in packets.items():
            answers, receipts = [], []
            for item, body, digest in zip(items, bodies[place], digests[place]):
                if whole:
                    answer = native.first_answers(provider, *item, active)
                else:
                    held = {}
                    with native.keeping_first_answers(held, kept[1]):
                        answer = native.first_answers(provider, *item, active)
                    pairs.append(((kept[1], digest), held.get((kept[1], digest))))
                if answer is None:
                    return None
                answers.append(answer)
                transport = getattr(provider, "first_transport", None)
                receipts.append(None if transport is None
                                else native._transport_receipts(transport, digest, len(body)))
            found[place] = tuple(answers), tuple(digests[place]), tuple(receipts)
    finally:
        _cleared(provider)
    if not whole:
        kept[0].update(pairs)
    return found


def _cleared(provider):
    if isinstance(provider, native._LoopbackProvider):
        provider._first_review = None
    transport = getattr(provider, "first_transport", None)
    if transport:
        transport.clear()
