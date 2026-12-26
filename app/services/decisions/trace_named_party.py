"""The other party a sentence names, in the column an original keeps for it: the question, and the check of its answer.

NOT TO BE CONNECTED. Both models agree on a name with a remark grown together with it (development cells, 2026-12-26), in
every wording tried: the text does not show where such a name begins. What a text does prove is a rule (`plain_party`).

The balances already prove every amount of the step. Open is one thing: whether the one name a cell writes beside other
words ("货款，…，合同…") is whom the money went to or came from. A model may judge that. It names no name, number or
amount of its own: the program cuts the name out of the cell, and the answer is only yes, no or not sure.

The check rests nothing on the answer. It reads the originals again and proves by itself that every amount closes by the
balances, that the marked text stands in its cell, that it is not the account's own holder or number nor a ledger of the
case, and that no listed word for somebody in between stands beside it. What the sentence means is judged, never proven:
that no word before the name was glued to it, that nobody stands between, that this is the other party. The claim
(``ASSESSED``), the step (``party_basis``) and the sentence shown say so.

The cell is quoted as data (``shown_text``), and it is asked about only where a closed list of payment words covers all of
it beside the name and numbers (``_plain``). With anything more nothing is asked and the step keeps its dot: a model that
follows a remark answers YES, and nothing in the check would tell."""
from hashlib import sha256
import re
import unicodedata
from typing import NamedTuple

from ... import analysis_snapshot, db
from ..cases import ServiceError
from . import claims, counterparty_numbers, evidence, party_mentions, party_text, registry, shown_text, trace_counterparty, trace_route  # noqa: F401 (its refusal reasons are used here)


CLAIM = "TRACE-NAMED-PARTY" + claims.ASSESSED
# v3: the cell is announced as data, and one that says more than its payment is not asked about.
# v4: a name tied to a thing, a project, an unnumbered contract or a wish is not asked about.
# v5: nor a person only a heading calls one, a company at the edge of the cell, or its wages, rent, freight and deposits.
VERSION = "trace-named-party-v5"
OPTIONS = {"YES": "标出的是一个完整的名称或号码，并且就是这笔钱的实际对方", "NO": "标出的不完整、多带了字，或不是这笔钱的实际对方",
           "DEFER": "原句不足以判断，保留待核"}
QUESTION = ("规则已按余额核定各笔金额，只差这一行的对方是谁。标出的名称或号码写在原表的对方栏里，"
            "按整句原意判断两点：标出的文字是不是恰好一个完整的名称或号码，不缺字，也没有带上句子里别的字；它是不是这笔钱的实际对方？"
            "两点都成立才选 YES。方向为支出时，对方是实际收到这笔钱的人；方向为收入时，是实际付出这笔钱的人。"
            "经手、代办、见证、介绍、转交的人，或原定后来改了的人，都不是。只看原句写明的意思，不猜。不能确定选 DEFER。")
claims.register_kinds({"trace_step_amounts", "trace_text_in_cell", "trace_name_not_own", "trace_no_listed_word"})
registry.register_reasons({"named_party_unavailable", "named_party_not_single", "named_party_taken_back",
                           "named_party_text_steers", "named_party_other_way"}, kind="improvable")


# NO is no code to look for: "NO.123" numbers a document.
_ANSWERS = ("YES", "DEFER", *OPTIONS.values())
# All that may stand beside the name in a cell that is asked about: what was paid, for which numbered paper, on what
# terms, who paid and who received. A closed list on purpose: a remark in any wording, language or spelling holds something
# else, wherever it stands in the cell. A word that judges the name, the cell or an answer (是, 系, 对, 确认 alone) never
# joins it, and neither does one that ties somebody to a thing, a project, a contract or a wish of theirs ("项目", "货物",
# "要求", "的"): whom that names need not be whom the money went to.
_KIND = "安装|施工|检测|检验|设计|仓储|租赁|运输|水电|物业|保洁|培训|技术|推广|印刷|测试|监理|搬运|装卸"
_PAYMENT_WORD = re.compile("|".join((
    party_mentions._MONEY, f"(?:{_KIND})(?:费用?|款)", "房租|工资|奖金|报酬|佣金|利息|保证金|预付款|进度款|结算款|工程款|水电费", "(?:第[一二三四五六七八九十]+[期批次笔]|首[期付]|末期|[上本下]?月|[年月日号]|季度|年度|[元角分万]|人民币|计|共计?|合计)",
    "按约|按期|按时", "本[次笔期]|该笔|此笔|这笔|全部|全额|部分|剩余|余下|统一|直接|现金|转账|汇款|电汇|支票",
    "确认(?:已经?)?(?:收到|收款|收讫)|(?:已经?|均已?|现已?)?(?:收到|收讫|收取|收款|收|领走|领取|领讫|付清|付讫|结清|结讫|结给|结来|付给|付来|付至|付到|付与|付|支付给?|"
    "汇给|汇来|汇至|汇入|转给|转来|转至|转入|交来|交给|交付给?|缴纳|缴来|缴|到账|入账)", "已",
    "应|由|向|给|至|到|所", "借款|往来款", "(?:收款|付款|领款|交款|缴款)(?:人|方|单位)?",
)))
# A paper says nothing of the party only where its number stands with it.
_PAPER = re.compile("(?:按照?|依据?|凭|根据)?(?:合同|协议|订单|发票|收据|票据|凭证|单)(?:编?号)?[ :]*(?=[A-Za-z0-9-]*[0-9]{4})[A-Za-z0-9-]+(?:项下)?")
# What stands directly at a name or number may say what it is; anywhere else ("X，本人账户") it is somebody else's account.
_LABEL_BEFORE = re.compile("(?:账号|账户|卡号|户号|户名)[ :(]*$")
_CALLED_AFTER = re.compile(r" *\((?:个人|本人)\)")
# What the named party did for the money: the one who sold is paid, the one who bought pays, each for its own kind of money
# only ("所施工项目的材料款" may be the supplier's). A repair, a freight or a lease is named from either side.
_THING = "(?:货物|商品|产品|设备|材料|项目|工程|车辆|房屋|劳务|服务|场地)?的?"
_GOODS_MONEY = "货款|设备款|材料款|定金|订金|尾款|余款|预付款"
_DEED = re.compile(f"所(?:(?P<sold>销售|出售|供应|提供)|(?P<built>施工|承建)|(?P<fitted>安装)|(?P<made>加工|制作)|(?P<bought>采购|购买|订购)|维修|运输|租赁){_THING}")
_DEEDS = {"sold": ("out", _GOODS_MONEY), "built": ("out", "工程款|施工费|施工款|进度款|结算款|定金|尾款|余款|预付款"), "fitted": ("out", "安装费|安装款"),
          "made": ("out", "加工费|加工款"), "bought": ("in", _GOODS_MONEY)}
_WORD_CHARS = 14
# Directly before the name these two say whose payment it is; anywhere else they say what something is.
_IS_BEFORE_NAME = re.compile("(?:(?<=[人方位])为|系)$")
_PLAIN_MARKS = re.compile(r"[ ,、:()\-/.¥]+")
# The number of a paper: a few letters first, then at least four digits. A word with a digit at its end is none.
_PAPER_NUMBER = re.compile("[A-Za-z]{0,3}-?[0-9][0-9-]*")
_NUMBERED = re.compile(r"(?<![A-Za-z])NO[.:]? ?(?=[0-9]{4})", re.I)


# Which way the money went for the party a cell names, read from where the verbs stand: who is paid stands after the paying
# word or before the receiving one, who paid stands after the receiving word or before the paying one.
_VERB = re.compile("(?P<pay>支付|缴纳|[付汇转交结缴])|(?P<take>收到|收|领)")
# Papers and kinds of money whose name only holds such a word.
_NO_VERB = re.compile("收据|预付款|首付款?|结算款|应[付收]款|结清|结讫")
# What may stand between the name and its verb. After anything else ("甲货款已付") or a mark or space ("甲，已付货款") it may
# as well be the account that acted.
_FILL = re.compile("(?:已经?|均已?|现已?|应|按约定?|按期|按时|[按依凭](?:合同|协议|订单|单号|发票)?(?:编?号)?|确认|全部|全额|部分|统一|直接|本人|个人|所|于|"
                   "[0-9A-Za-z/.-])*$")
_ROLE = "(?:(?P<out>收款|领款)|(?P<in>付款|交款|缴款|汇款))(?:人|方|单位|户名|账户|账号|卡号)"
_ROLE_BEFORE, _ANY_ROLE = re.compile(f"{_ROLE}[为系 :(]*$"), re.compile(_ROLE + "|[收付]款 *:")
_BOTH = frozenset(("in", "out"))
# A longer cell is no note of one payment.
_CELL_CHARS = 300


def _ways(cell, named, mentions):
    """The way of the row the cell speaks of, from the named party's place: {"out"} where it was paid, {"in"} where it paid,
    nothing where the cell has no verb. Both unless everything that bears on it agrees: then the cell is not asked about."""
    if len(cell) > _CELL_CHARS:
        return _BOTH
    for item in mentions:  # a name's or number's own characters are no verbs
        if item.end <= named.start or item.start >= named.end:
            cell = cell[:item.start] + " " * (item.end - item.start) + cell[item.end:]
    before, after = (_NO_VERB.sub(" ", unicodedata.normalize("NFKC", text)) for text in (cell[:named.start], cell[named.end:]))
    found = set()
    if deed := _DEED.match(after.lstrip(" ,:")):
        after = after.lstrip(" ,:")[deed.end():]
        way, own_money = _DEEDS.get(deed.lastgroup, (None, None))
        if not way or re.search("[款费金租资酬息]", re.sub(own_money + "|(?<!往)[收付汇来转交领]款", "", before + "\n" + after)):
            return _BOTH
        found.add(way)
    # "汇款：甲" and "转账：甲" name who sent it as often as whom it was sent to.
    if _DEED.search(before) or _DEED.search(after) or re.search("(?:[汇转]款|转账|电汇) *: *$", before):
        return _BOTH
    if role := _ROLE_BEFORE.search(before):
        found.add("out" if role["out"] else "in")
        before = before[:role.start()]
    if _ANY_ROLE.search(before) or _ANY_ROLE.search(after):
        return _BOTH
    # "应甲要求货款付其本户": paid at the wish of the one who is paid.
    if before.endswith("应") and (wish := re.match("要求(.*)付其本?(?:户|账户|人)", after)):
        return _BOTH if _VERB.search(before + wish[1] + after[wish.end():]) else {"out"}
    if "其" in after or "其" in before:
        return _BOTH
    ahead, behind = list(_VERB.finditer(before)), list(_VERB.finditer(after))
    last = re.search("[至到按依凭与和及向给由应系]?[ :(]*$", before)[0][:1].strip()
    # "付款由甲", "付款应甲要求": the verb before says what was done, not to whom.
    if ahead and last in ("由", "应", "系", "按", "依", "凭"):
        return _BOTH
    for verb in ahead:
        # "转入甲" may be into its account or from it, "收款至甲账户" is no receipt from it.
        if re.match("[^付汇转交结缴收领]*入", before[verb.end():]) or verb["take"] and re.search("[至到给]", before[verb.end():]):
            return _BOTH
        found.add("out" if verb["pay"] else "in")
        if before.startswith("来", verb.end()):
            found.add("in")
    if behind:
        between = re.sub(r"^ *\((?:个人|本人)\)", "", after[:behind[0].start()])
        if not _FILL.match(between) or last in ("至", "到", "按", "依", "凭", "与", "和", "及"):
            return _BOTH
        for verb in behind:
            if last == "给" and verb["take"]:
                return _BOTH
            # "向甲付款": the verb after the name is the account's own.
            found.add("out" if bool(verb["pay"]) == (last in ("向", "给")) else "in")
    return found


def _payment_words(text):
    """Whether the text is a row of the words. Read from every place a word can end at, so that a cell that repeats words
    of several readings (已收款: one word, two or three) takes no longer than another."""
    ends = {0}
    for at in range(len(text)):
        if at in ends:
            ends.update(end for end in range(at + 1, min(len(text), at + _WORD_CHARS) + 1) if _PAYMENT_WORD.fullmatch(text, at, end))
    return len(text) in ends


def _plain(cell, mentions):
    """Whether the cell writes one payment and nothing else beside the names and numbers cut from it."""
    parts, at = [], 0
    for item in sorted(mentions, key=lambda item: item.start):
        before = unicodedata.normalize("NFKC", cell[at:item.start])
        parts.append(_LABEL_BEFORE.sub("", _IS_BEFORE_NAME.sub("", before) if item.kind != "number" else before))
        at = item.end + (len(called[0]) if item.kind != "number" and (called := _CALLED_AFTER.match(
            unicodedata.normalize("NFKC", cell[item.end:]))) else 0)
    parts.append(unicodedata.normalize("NFKC", cell[at:].rstrip("。 ")))
    for part in parts:
        part = _DEED.sub(" ", _PAPER.sub(lambda paper: " " + re.sub("[^A-Za-z0-9-]", "", paper[0]) + " ", _NUMBERED.sub("", part)))
        for run in re.findall("[A-Za-z0-9-]*[A-Za-z][A-Za-z0-9-]*", part):
            if not _PAPER_NUMBER.fullmatch(run) or sum(map(str.isdigit, run)) < 4 or not shown_text.token(run):
                return False
        if not all(map(_payment_words, _PLAIN_MARKS.split(re.sub("[A-Za-z0-9-]*[0-9][A-Za-z0-9-]*", " ", part)))):
            return False
    return True


# Money the named company itself is paid or pays. Rent, wages, freight, a fee or a deposit may go to somebody else.
_ITS_OWN_MONEY = re.compile("货款|设备款|材料款|工程款|往来款|定金|订金|尾款|余款|预付款|进度款|结算款|款项|[收付汇转交缴领]款")
# All that may stand between the last mark and the party: nothing, or whose name or number it is, in one form for each way.
# Any other word there may name the account's own side ("到账账号", "应付款单位", "支付账户", "货款由") or whoever handed the
# money in ("交款人"), and no list of such words is complete.
_SIDE = {"out": "收款", "in": "付款"}
_NAMED_AS = {way: re.compile(f"(?:户名|{side}(?:人|方|单位))?") for way, side in _SIDE.items()}
_NUMBERED_AS = {way: re.compile(f"(?:{side})?(?:账号|账户|卡号)") for way, side in _SIDE.items()}
# Elsewhere in the cell: where the money arrived, who has yet to pay or be paid, another instalment, the holder in person,
# and a clause that breaks off before the one it speaks of.
_NOT_THIS = re.compile("[到入]账|应[收付]款|剩余|余下|下个?月|下期|本人|[由应向给至到]\\s*(?=[,。、;:|()]|$)")
# The number beside these is the customer's with the supplier, no bank account.
_METERED = re.compile("水电|物业|户号")


def plain_party(heading, value, way):
    """The party this cell writes beside nothing but what was paid, or None: one complete number labelled as an account
    ("货款，收款账号：6222…"), or one name ("收款单位：甲公司，货款"). The column is headed as the other end, what stands
    directly before the party has one of a few forms (``_NAMED_AS``), every other word is one of the closed list, and all fit
    the row's direction. Whether a name is whole the text cannot show: the caller has to know it from the case."""
    found = party_mentions.mentions(value) or []
    if len(found) != 1 or not party_text.headed(heading, way):
        return None
    [mention] = found
    text, before = value[mention.start:mention.end], unicodedata.normalize("NFKC", value[:mention.start])
    if party_mentions.between(value, mention, found) or _steers(value, heading) or not _ways(value, mention, found) <= {way}:
        return None
    led = re.split(f"[{party_text._MARKS})]", re.sub("[ :(]+$", "", before))[-1].strip()
    if (not (_NUMBERED_AS if mention.kind == "number" else _NAMED_AS)[way].fullmatch(led)
            or _NOT_THIS.search(before + "|" + unicodedata.normalize("NFKC", value[mention.end:]))):
        return None
    if mention.kind == "number":
        return party_text.Party(text, None) if (
            not _METERED.search(value) and not party_text.is_other_number(heading, before, text) and not counterparty_numbers.multiple_accounts(text)) else None
    beside = before + "\n" + unicodedata.normalize("NFKC", value[mention.end:])
    if (party_text.may_be_another(text) or re.search("[款费金租资酬息]", _ITS_OWN_MONEY.sub("", beside))
            or mention.kind == "person" and not party_mentions.is_placed(value, mention)):
        return None
    return party_text.Party(None, text)


def _steers(cell, *beside):
    """Whether the asked cell says more than its one payment, or a text shown with it talks about the review."""
    return (not _plain(cell, party_mentions.mentions(cell) or ())
            or any(shown_text.kept(text, _ANSWERS)[1] for text in (cell, *beside)))


class Prepared(NamedTuple):
    reason: str | None = None
    named: object = None
    dossier: evidence.Dossier | None = None
    scope: dict | None = None
    digest: str | None = None
    places: tuple = ()
    result: dict | None = None
    window: object = None


def _hash(value):
    return sha256(evidence._dump(value).encode()).hexdigest()


def _prepare(case_id, anchor_id, revision):
    window = trace_route._read(case_id, anchor_id, revision)
    if not window:
        return Prepared("window_unavailable")
    result = trace_route.rule_result(case_id, window)
    if not result or result.get("open_peer") != trace_route.UNREAD:
        return Prepared("window_unproved" if not result else "named_party_unavailable")
    unread = [key for key, why in window.peers.items() if why == trace_route.UNREAD]
    if len(unread) != 1 or unread[0] not in window.asked:
        return Prepared("named_party_not_single")
    named = window.asked[unread[0]]
    from .. import tracing
    if tracing.party_refused(case_id, trace_route.judgment_of(named)):
        return Prepared("named_party_taken_back")
    at = [row["id"] for row in window.rows].index(named.row_id)
    row, place = window.rows[at], window.cited[at]
    if _steers(named.value, named.heading, row.get("self_name") or "", row["currency"] or ""):
        return Prepared("named_party_text_steers")
    if not _ways(named.value, named, party_mentions.mentions(named.value) or ()) <= {"out" if at else "in"}:
        return Prepared("named_party_other_way")
    # With the name taken as the party, nothing else may be open.
    settled = trace_route.rule_result(case_id, trace_route.with_judged(window, trace_route.judgment_of(named)))
    if (not settled or settled.get("open_peer") or settled["row_ids"] != result["row_ids"]
            or any(settled["proof"][key] != result["proof"][key] for key in ("lower", "upper", "total", "currency", "allocations"))):
        return Prepared("window_unproved")
    text = named.value[named.start:named.end]
    head = {"说明": shown_text.PREFACE, "标出内容所在格": f"C{named.column}", "标出的内容": text, "对方栏表头": named.heading, "整格原文": named.value,
            "本方户名": row.get("self_name"), "方向": "支出" if at else "收入", "金额": str(row["amount"]), "币种": row["currency"]}
    dossier = evidence.dossier(VERSION, head, {"R0": {"原行": named.source_row, "place": place,
                                                      "cells": [[named.column, named.heading, named.value]]}},
                               {"own:self": "标出的其实是本方自己", "between:other": "标出的人只是经手、代办或见证，实际对方是别人"}, OPTIONS)
    if dossier.over:
        return Prepared("input_over_budget")
    dossier = dossier._replace(refs={f"C{named.column}": (*place, named.column)})
    scope = {"case_id": case_id, "analysis_revision": revision, "anchor_id": str(anchor_id), "record_id": str(named.row_id),
             "candidate": [named.column, named.start, named.end]}
    return Prepared(None, named, dossier, scope, _hash([VERSION, shown_text.VERSION, scope, window.digest, settled, dossier.digest]),
                    window.cited, settled, window)


def prepare(case_id, anchor_id, revision):
    """The one question this step leaves, bound to its originals, or why there is none."""
    with db.read_lock():
        try:
            return _prepare(case_id, int(anchor_id), revision)
        except evidence.Unavailable as exc:
            return Prepared(exc.args[0])
        except ServiceError as exc:
            if exc.status not in (404, 409):
                raise
            return Prepared("source_unavailable")


def verify(case_id, anchor_id, revision, digest, choice):
    """Check an answer against freshly read originals. Proven: the amounts, the marked text in its cell, that it is not
    the account itself, that no listed word stands beside it. Judged: that the sentence means the other party."""
    fresh = prepare(case_id, anchor_id, revision)
    if fresh.reason:
        return claims.Verified("insufficient", CLAIM, reason=fresh.reason)
    if type(digest) is not str or fresh.digest != digest:
        return claims.Verified("insufficient", CLAIM, reason="evidence_changed")
    if type(choice) is not str or choice != "YES":
        return claims.Verified("insufficient", CLAIM, reason="role_unproved", scope_digest=digest)
    [cell] = fresh.dossier.refs.values()
    proved = lambda kind, places, **numbers: claims.Fact(kind, places, numbers, digest)
    own = proved("trace_name_not_own", (cell,), names=1)
    return claims.Verified(
        "supported", CLAIM, path="named_in_sentence", scope_digest=digest,
        facts=(proved("trace_step_amounts", fresh.places, records=len(fresh.places)),
               proved("trace_text_in_cell", (cell,), names=1), own, proved("trace_no_listed_word", (cell,), cells=1)),
        exclusions=(claims.Exclusion("own:self", own),))


def publish(case_id, canvas_id, anchor_id, revision, digest, ticket):
    """Write an adopted YES back, within the caller's transaction: the same reading once more, then the step's answer.
    The amounts of the receipt are the rule's; the judgment adds where the name stands and nothing else.

    ``ticket`` is that of the open step the question was asked for (``trace_route._tickets``): an answer of the user, a
    step taken off or a canvas deleted meanwhile leaves nothing to write."""
    from .. import tracing
    held = trace_route._tickets(case_id, canvas_id, [int(anchor_id)], analysis_snapshot.revision(case_id)).get(int(anchor_id))
    if not held or held["ticket"] != ticket:
        return False
    fresh = prepare(case_id, anchor_id, revision)
    if fresh.reason or fresh.digest != digest:
        return False
    receipt = {**fresh.result, "policy": trace_route.POLICY, "analysis_revision": revision, "pending_reason": held["reason"],
               "source_sha256": fresh.window.digest, "judged": trace_route.judgment_of(fresh.named)}
    return tracing.publish_route(case_id, canvas_id, int(anchor_id), receipt, fresh.window.verdicts)
