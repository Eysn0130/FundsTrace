"""What the program reads before the model's first look, when a question names one of the case's documents.

QH-RX-739 退款到账了吗 is answered by neither the documents nor the books alone, and a small model often stops at one of
them or takes 739 for a payment's number. So the program reads both once: the document by its number or title, then the
books by that number and by the parties and amounts the document names. What it reads is always shown to the person, so
it goes by nothing looser than that. Where it is not sure which document is meant it says nothing and leaves the search
to the model.
"""
import re
from time import monotonic

from . import canvas_library as library

_SHORT = re.compile(r"(?:登记|备案|立案|文书|案)(?:编?号)?(?:是|为|[：:])?\s*(\d{3,8})(?!\d)|(?:编号)(?:是|为|[：:])?\s*(\d{3,8})(?!\d)"
                    r"|(?<![\dA-Za-z_/.,-])(\d{3,8})\s*号(?:的)?(?:登记|备案|文书|合同|协议|函|决定|通知|判决|裁定|案)")
_PAYMENT = re.compile(r"(?:流水|交易|订单|凭证|单据?|卡|账|帐|手机|电话)(?:编?号码?)?(?:是|为|[：:])?\s*(?:[A-Za-z]+[-_/]?)*\d[\w/-]*\s*号?")
_MONEY = re.compile("[钱款付转收退还欠赔价汇]|到账|金额|流水|打过")  # Where a contract has the goods delivered is not asked of the books.
AMOUNTS, PARTIES, SECONDS = 3, 2, 20


class _Every(set):
    """The program's own conditions are not held to the question, nor do they use up what the model is asked once."""
    def __contains__(self, kind):
        return True


def numbers(question):
    """The numbers of documents the question names: whole ones, and the short ones said for them (739 号登记)."""
    rest = library.NUMBER.sub(" ", _PAYMENT.sub(" ", question))
    return library.contracts(question), list(dict.fromkeys("".join(found) for found in _SHORT.findall(rest)))


def read(case, facts, run, sides):
    """`run` calls one of the canvas's own tools, so that its reading and refusals are the same as the model's.
    `sides` fills in who the case's own side is and returns the names of all others."""
    whole, short = numbers(facts.question)
    known = library.documents(case)
    if not (whole or short or known):
        return
    others = sides()
    found, whole = library.ahead(case, known, facts, whole, short, others)
    if not (found or whole or short) or not _MONEY.search(library.ABOUT.sub(" ", facts.question)):
        return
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
            parties = _parties(facts.question, others, facts)
            for name in parties:
                ask(party=name)
        if known is not None and not (found or seen or parties) and monotonic() < until:
            facts.nowhere = ("知识库里没有这个编号，" + ("流水的流水号和摘要里也没有，" if whole else "") + "换写法再找也没有。"
                             "用户另外点名了对方，就按这个对方查一次流水。没点名就现在结束，不要去查全案。")
    finally:
        facts.objected = asked
    facts.ahead.update(facts.blocks[before:])


def _parties(text, others, facts):
    named = [name for name in others if len(name) > 1 and name in text and name not in facts.own]
    return [name for name in named if not any(name != other and name in other for other in named)][:PARTIES]


def _of(found, facts, whole, others, ask):
    from .canvas_answer import amounts_of
    parties = _parties("\n".join(clause for _, clauses in found for clause in clauses), others, facts)
    amounts = list(dict.fromkeys(one for clause in library.telling(found, facts.question, whole)
                                 for one in amounts_of(clause) if one[0] > 0))[:AMOUNTS]
    if not parties:
        if not amounts:
            return
        # The same amount paid by someone else is no sign of this payment.
        facts.blocks.append("资料里写到的人或单位，在本案流水的对方里没有认出，没有按资料里的金额去查。")
        facts.documents.append(facts.blocks[-1])
        return
    if not facts.agreed or facts.agreed.open:  # Else the whole of what was paid is set against the price.
        for amount, currency in amounts:
            for name in parties:
                ask(party=name, at_least=str(amount), at_most=str(amount), **({"currency": currency} if currency else {}))
    for name in parties:
        ask(party=name)
