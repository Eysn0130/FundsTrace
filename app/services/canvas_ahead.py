"""What the program reads before the model's first look, when a question speaks of the case's documents.

退款到账了吗 is answered by neither the documents nor the books alone, and a small model often stops at one of them.
So both are read once by the program: the documents by the number or the words of the question, then the books by that
number and by the parties and amounts those documents name. The model is given the results and may read on.
"""
import re

from . import canvas_library as library

_SHORT = re.compile(r"(?:登记|备案|立案|文书|编号|案号)\D{0,3}(\d{3,8})(?!\d)|(?<![\dA-Za-z_/-])(\d{3,8})\s*号(?!码)")
_PAYMENT = re.compile(r"(?:流水|交易|订单|凭证|单据?|卡|账|帐)(?:编?号码?)?(?:是|为|[：:])?\s*[A-Za-z]*\d+\s*(?:号)?")
# Said of a paper: 催告函, 判决书. 书 and 函 end hardly any other word that is asked of the books.
PAPER = re.compile(rf"{library.ABOUT.pattern}|登记|文书|[一-鿿](?:函|书)(?![写面信店本])|借条|欠条|收据")
_SETTLED = re.compile(r"应不应|该不该|应该|应当|到账|退款|违约")
AMOUNTS, PARTIES = 3, 2


def numbers(question):
    """The numbers of papers the question names: whole ones, and the short ones said for them (739 号登记)."""
    rest = library.NUMBER.sub(" ", _PAYMENT.sub(" ", question))
    return library.contracts(question), list(dict.fromkeys(a or b for a, b in _SHORT.findall(rest)))


def wanted(question):
    whole, short = numbers(question)
    return bool(whole or short or PAPER.search(question) or _SETTLED.search(question))


def read(case, facts, run, prepare=lambda: None):
    """`run` calls one of the canvas's own tools, so that every condition, check and refusal is the same as the model's.
    `prepare` fills in who the case's own side and the others are."""
    whole, short = numbers(facts.question)
    named = bool(whole or short or PAPER.search(facts.question))
    documents, whole = library.ahead(case, facts, whole, short, named)
    facts.papers = {*whole}
    before = len(facts.blocks)
    for number in (whole or short)[:2]:
        _ask(facts, run, {"trade_no": number})
        if number.upper() not in facts.trades:
            _ask(facts, run, {"summary": number})
    if documents:
        prepare()  # The names of the other sides, to know them in the documents.
        from .canvas_answer import amounts_of
        text = "\n".join(clause for _, clauses in documents for clause in clauses)
        amounts = list(dict.fromkeys(amount for clause in library.telling(documents, facts.question, whole)
                                     for amount, _ in amounts_of(clause) if amount > 0))[:AMOUNTS]
        named = [name for name in facts.parties if name in text and name not in facts.own]
        parties = [name for name in named if not any(name != other and name in other for other in named)][:PARTIES]
        for amount in amounts:
            for given in [{"party": name} for name in parties] or [{}]:
                _ask(facts, run, {**given, "at_least": str(amount), "at_most": str(amount)})
        for name in parties:
            _ask(facts, run, {"party": name})
    if whole + short and not documents and not any(one.upper() in facts.trades for one in whole + short):
        facts.nowhere = "知识库和流水里都没有这个编号，换写法再找也没有。用户另外点名了对方，就按这个对方查一次流水。没点名就现在结束，不要去查全案。"
    facts.ahead.update(facts.blocks[before:])


def _ask(facts, run, given):
    before = len(facts.blocks), facts.repeats
    for _ in range(2):  # What is objected to once is done when asked again as it was.
        run("case_db_summary", given)
        if (len(facts.blocks), facts.repeats) != before:
            return
