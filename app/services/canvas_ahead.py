"""What the program reads before the model's first look, when a question names one of the case's documents.

QH-RX-739 退款到账了吗 is answered by neither the documents nor the books alone, and a small model often stops at one of
them or takes 739 for a payment's number. So the program reads both once: the document by its number or title, then the
books by that number and by the parties and amounts the document names. What it reads is always shown to the person, so
it goes by nothing looser than that. Where it is not sure which document is meant it says nothing and leaves the search
to the model.
"""
import re
from time import monotonic

from . import canvas_claims, canvas_library as library

# A year, a sum or a count is no number of a document.
_DIGITS = r"(\d{3,8})(?![\d.,，]|\s*[年月日元万亿块角分笔个条次天%])"
_SHORT = re.compile(rf"(?:登记|备案|立案|文书)(?:编?号)?(?:是|为|[：:])?\s*{_DIGITS}|案号(?:是|为|[：:])?\s*{_DIGITS}"
                    r"|(?<![\dA-Za-z_/.,-])(\d{3,8})\s*号(?:的)?(?:登记|备案|文书|合同|协议|函|决定|通知|判决|裁定|案)")
# 编号 by itself may as well be a payment's.
_LOOSE = re.compile(rf"编号(?:是|为|[：:])?\s*{_DIGITS}")
_PAYMENT = re.compile(r"(?:流水|交易|订单|凭证|单据?|卡|账|帐|手机|电话)(?:编?号码?)?(?:是|为|[：:])?\s*[A-Za-z_/-]*\d[\w/-]*\s*号?")
_MONEY = re.compile("[钱款付转收退还欠赔价汇]|到账|金额|流水|打过")  # Where a contract has the goods delivered is not asked of the books.
AMOUNTS, PARTIES, SECONDS = 3, 2, 20


class _Every(set):
    """The program's own conditions are not held to the question, nor do they use up what the model is asked once."""
    def __contains__(self, kind):
        return True


def numbers(question):
    """The numbers of documents the question names: whole ones, the short ones said for them (739 号登记), and those
    that are a document's only where one has them."""
    rest = library.NUMBER.sub(" ", _PAYMENT.sub(" ", question))
    short = list(dict.fromkeys("".join(found) for found in _SHORT.findall(rest)))
    return library.contracts(question), short, [one for one in dict.fromkeys(_LOOSE.findall(rest)) if one not in short]


def read(case, facts, run, sides):
    """`run` calls one of the canvas's own tools, so that its reading and refusals are the same as the model's.
    `sides` fills in who the case's own side is and returns the names of all others. Returns whether time ran out."""
    whole, short, loose = numbers(facts.question)
    known = library.documents(case)
    if known is not None and not known and not (whole or short) and canvas_claims.asks_papers(facts.question) and not canvas_claims._ELSEWHERE.search(facts.worded or facts.question):
        library.remember(facts, case, known.grant)
        facts.used = True  # Said once, so that the model does not go looking.
        facts.blocks.append(library.EMPTY)
        facts.documents.append(library.EMPTY)
        return
    # A file on the disk may be one of the case's documents: by its name, or by a number in it that a document has.
    filed = library.filed(known, library.called(facts))
    whole += [one for one in library.also(known, facts.files) if one not in whole]
    if not (whole or short or filed or known and (loose or library.titled(known, facts.question)[1])):
        return  # Most questions: the books are not opened for them.
    others = sides()
    found, whole = library.ahead(case, known, facts, whole, short, loose, others)
    if not (found or whole or short) or not _MONEY.search(library.ABOUT.sub(" ", facts.question)) or found and not canvas_claims.asks_books(facts.question):
        return
    if not (whole or short or loose) and len(library.titled(known, facts.question)[0]) == 2:
        return  # 合同 alone says little of whose: quoted, and what of it to look for in the books is left to the model.
    facts.papers, before, until = {*whole}, len(facts.blocks), monotonic() + SECONDS
    asked, facts.objected = facts.objected, _Every()

    def ask(**given):
        if monotonic() < until:
            run("case_db_summary", given)

    try:
        for number in whole[:2]:
            ask(trade_no=number)
            if number not in facts.trades:
                ask(summary=number)
        seen = any(one in facts.found() for one in facts.blocks[before:])
        parties = []
        if found:
            _of(found, facts, whole, others, ask)
        else:
            # The person named the other side in full: its dealings are asked of the books whatever becomes of the number.
            parties = _parties(facts.question, others, facts)[:PARTIES]
            for name in parties:
                ask(party=name)
        late = facts.late = monotonic() >= until
        if known is not None and not (found or seen or parties or late) and sum(
                bool(_MONEY.search(one)) for one in re.split("[？?。；;！!]|另外|顺便|还有|同时|以及|，再", facts.question)) < 2:
            facts.nowhere = (("知识库里有原件损坏的资料，能读的资料里没有这个编号，" if library._gone(doc for doc, _ in known.all) else "知识库里没有这个编号，") + ("流水的流水号和摘要里也没有，" if whole else "") + "换写法再找也没有。"
                             "用户另外点名了对方，就按这个对方查一次流水。没点名就现在结束，不要去查全案。")
    finally:
        facts.objected = asked
    facts.ahead.update(facts.blocks[before:])
    return late


def settle(case, facts, run, sides, stands):
    """What the papers say was paid, beside the books. Its reads are the program's own, like those above."""
    asked, facts.objected, before = facts.objected, _Every(), len(facts.blocks)
    try:
        canvas_claims.settle(case, facts, run, sides, stands)
    finally:
        facts.objected = asked
    facts.ahead.update(facts.blocks[before:])
    if facts.against.startswith(canvas_claims.TITLE) and STRANGERS in facts.blocks:
        # Both sides may be holders of the case's own accounts, and have now been looked up as such.
        facts.blocks.remove(STRANGERS)
        facts.documents.remove(STRANGERS)


STRANGERS = "资料里写到的人或单位，在本案流水的对方里没有认出，没有按资料里的金额去查。"


def _parties(text, others, facts):
    named = set()
    for name in sorted((name for name in {*others, *facts.own} if len(name) > 1), key=len, reverse=True):
        if name in text:
            named.add(name)
            text = text.replace(name, " ")  # 合成丁 is not named by 合成丁香公司, but may be beside it.
    return [name for name in others if name in named and name not in facts.own]


def _few(names):
    return f"“{'、'.join(names[:5])}”" + (f"等 {len(names)} 个对方" if len(names) > 5 else "")


def _of(found, facts, whole, others, ask):
    from .canvas_answer import amounts_of
    telling = library.telling(found, facts.question, whole)
    text = "\n".join(clause for _, clauses in found for clause in clauses)
    if meant := canvas_claims.meant(facts, others):
        # 笔录里说丁退了多少 asks of 丁, not of all others the record speaks of.
        only = [one for one in telling if any(name in one for name in meant)]
        telling, text = only or telling, "\n".join(only) or text
    parties = _parties(text, [name for name in others if len(name) > 1 and library.named(text, name, {*others, *facts.own})], facts)[:PARTIES]
    near = [name for name in _parties(text, others, facts) if name not in parties]
    amounts = {}
    for clause in telling:
        beside = [name for name in parties if name in clause]
        for one in amounts_of(clause):
            if one[0] > 0:
                amounts.setdefault(one, set()).update(beside or parties)
    amounts = dict(list(amounts.items())[:AMOUNTS])
    if not parties:
        if not amounts and not near:
            return
        # The same amount paid by someone else is no sign of this payment.
        facts.blocks.append(f"资料里有{_few(near)}的字样，但认不准是不是流水里的这个对方，没有按它去查。可以点名这个对方再问。" if near else
                            STRANGERS)
        facts.documents.append(facts.blocks[-1])
        return
    if not facts.agreed or facts.agreed.open:  # Else the whole of what was paid is set against the price.
        for (amount, currency), beside in amounts.items():
            for name in (one for one in parties if one in beside):
                ask(party=name, at_least=str(amount), at_most=str(amount), **({"currency": currency} if currency else {}))
    for name in parties:
        ask(party=name)
    if near:
        facts.blocks.append(f"资料里还有{_few(near)}的字样，没有按它去查。可以点名再问。")
        facts.documents.append(facts.blocks[-1])
