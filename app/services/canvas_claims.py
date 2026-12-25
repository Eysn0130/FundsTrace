"""What the case's papers say was paid, set against what the books have.

戊测试说退了多少，流水里实际是多少 asks both. The record says 600.00 and the ledger 500.00: a person who is given only one of
the two is misled. So the program finds the passage itself, reads who is said to have paid whom, and puts both numbers in
one line, each with where it stands, and says whether they are the same. It compares numbers only: whether both speak of
one and the same payment is the person's to say. Where it cannot tell who paid whom it compares nothing and says so.
"""
from decimal import Decimal
import re

from . import canvas_library as library, canvas_pairs

# Words for a paper, as 借款合同 or 还款期限, which ask of no payment.
_PAPER = re.compile(r"(?:借|还|付|退|收|汇|欠|贷|租|货)款(?:合同|协议|金额|期限|日期|方式|条件|时间|安排|计划|比例|编号|人|方|登记表|单|凭证|说明|条款|申请|到期)"
                    r"|支付(?:期限|日期|方式|条件|时间|安排|计划|比例)|收据|收条|借条|欠条|退款登记|交易(?:条件|条款)")
# Words that ask of money that moved, or of the books themselves.
_BOOKS = re.compile(r"流水|实际|账上|账面|账户|账号|卡号|银行|到账|到帐|入账|进账|转账|汇款|打款|往来|来往|交易|对得上|对不上|一致|相符|相等|核对|核实|查得到|能查|原件|第几行"
                    r"|(?:付|转|打|汇|还|退|收|给|支|花|借)(?:给|了|到|过|出|清|回|来|走|没|去|完|多少|几)|还没|支出|收入|付出|进来|出去|[付转打汇还退收]的?钱|笔(?!录|记|迹|误)|欠")
_CLAIM = re.compile("说|称|讲|表示|承认|陈述|供述|交代|自述|主张|提到|写")
_OF_PAPERS = re.compile("资料|文档|纪要|催告函|函件|公函|见证人|登记表|发票|条款|利率|附件")
_MAKES = re.compile("起草|草拟|撰写|代写|仿写|[写拟做]一?[份个封篇]|生成|制作|翻译|上传|导入|怎么用|如何用|模板|文件|附件|这[份个张]|上面|刚才|@|\.\w{3,4}(?!\w)")  # Or of a file that was handed over, not of the case's papers.
_PAYS = r"(?:支付|付|退还|退回|退|归还|返还|偿还|还(?![有是没])|转账|转|汇|打|交付|出借|借出|借给)"
_DENIED = re.compile(r"没有?(?!错)|未(?!来)|不曾|并非|不是|从来不|尚欠|拖欠|仍欠|还欠|还差")
_DAY = re.compile(r"(\d{4})\s*[-年/.]\s*(\d{1,2})\s*[-月/.]\s*(\d{1,2})")
_FINE = re.compile("违约金|逾期|滞纳金|利率|每日|日息|月息")
_STOP = "，。；;！!？?\n"
SHOWN = 4
TITLE = "**资料与流水对照**"


def asks_books(question):
    """Whether the question asks of payments, and not only of what a paper says."""
    return bool(_BOOKS.search(_PAPER.sub(" ", question)))


def asks_papers(question):
    return bool(library.contracts(question) or library.ABOUT.search(question) or _OF_PAPERS.search(question)
                or any(kind in question for kind in library._KINDS))


def nothing_there(case, question):
    """The answer to a question on the papers alone, of a case that has none. No model is needed to say so, and it takes
    one minutes to find out. "" where there is anything to read, or anything else is asked."""
    if not asks_papers(question) or asks_books(question) or _MAKES.search(question):
        return ""
    known = library.documents(case)
    return "" if known is None or known else library.EMPTY


def unasked(facts, block):
    """Whether these payments are none the question asks for: it asks what a paper says, and the paper is quoted."""
    question = facts.question
    if not question or block in facts.tied and block in facts.found() or asks_books(question):
        return False
    quoted = [one for one in facts.documents if "**资料《" in one]
    rest = re.sub("一共|总共|合计|共计|总额|金额|是多少|多少钱|多少", " ", question)
    return any(library._shared(rest, "\n".join(line for line in one.splitlines() if line.startswith(">"))) for one in quoted) and (
        asks_papers(question) or not any(name in question for name in {*facts.parties, *facts.own}))


def _direction(text, names):
    """(payer, payee) as the sentence has it, with None for the one it leaves out, or None."""
    said = sorted({name for name in names if len(name) > 1 and name in text}, key=len, reverse=True)
    if not said:
        return None
    one = "(" + "|".join(map(re.escape, said)) + ")"
    gap = lambda n: rf"[^{_STOP}]{{0,{n}}}?"  # noqa: E731
    for shape, turned in ((rf"{one}{gap(10)}(?:向|从|由|跟|找){one}{gap(4)}(?:收|(?<!出)借(?![给出])|拿)", True),
                          (rf"{one}{gap(8)}收(?:到|取|了)?了?{one}", True),
                          (rf"{one}{gap(10)}(?:向|给|对){one}{gap(10)}{_PAYS}", False), (rf"{one}{gap(14)}{_PAYS}{gap(6)}{one}", False)):
        found = {(match[2], match[1]) if turned else (match[1], match[2]) for match in re.finditer(shape, text) if match[1] != match[2]}
        if found:
            return found.pop() if len(found) == 1 else None
    if len(said) == 1:
        if re.search(rf"收(?:到|取|了)了?{one}", text):
            return said[0], None
        if re.search(rf"{one}{gap(10)}收(?:到|取|了)", text):
            return None, said[0]
        if re.search(rf"{one}{gap(14)}{_PAYS}", text):
            return said[0], None
    return None


def _halves(passage):
    """(what was asked, what was answered) of an exchange, ("", all of it) of anything else."""
    parts = re.split(r"\n(?=\S{0,8}?(?:答|A)\s*[：:])", passage, maxsplit=1)
    return tuple(parts) if len(parts) == 2 else ("", passage)


def _amounts(passage):
    """(the amounts the passage says, whether it says them of money not paid)."""
    from .canvas_answer import amounts_of
    asked, told = _halves(passage)
    found = [(one, amounts_of(one)) for one in re.split(f"(?<=[{_STOP}，])", told) if not _FINE.search(one)]
    if not any(amounts for _, amounts in found) and re.match(r"\S{0,8}?(?:答|A)\s*[：:]\s*(?:是|对|有(?!没)|嗯|没错|属实)", told) and not _DENIED.search(told):
        found = [(asked, amounts_of(asked))]
    said = {}
    for clause, amounts in found:
        for one in amounts:
            if one[0] > 0:
                said.setdefault(one, clause != asked and bool(_DENIED.search(clause)))
    return said


def _spoken(clauses, names):
    """甲方 and 乙方 of a contract by the names it gives them."""
    known = {}
    text = "\n".join(clauses)
    for side in "甲乙丙":
        for written in (*re.findall(rf"{side}方[^：:\n]{{0,10}}[：:]\s*(\S[^\n　，,；;。]*)", text),
                        *re.findall(rf"(?:^|[\n　，,；;])\s*([^\s　：:，,；;。]{{2,30}})[（(](?:以?下?简?称)?[“\"]?{side}方", text)):
            written = written.strip()
            if name := next((one for one in sorted(names, key=len, reverse=True) if written.startswith(one) or written.endswith(one)), None):
                known.setdefault(side + "方", set()).add(name)
    return {side: owners.pop() for side, owners in known.items() if len(owners) == 1}


def _named_in(question, names):
    """The parties the question names, in full or by the end of a name that is no other's."""
    text = re.sub(r"[\s“”\"'「」]", "", question)
    near = {name for name in names if len(name) > 1 and re.sub(canvas_pairs._FIRM, "", name)[-2:] in text}
    forms = canvas_pairs._surfaces(near)
    said = re.findall("|".join(map(re.escape, sorted(forms, key=len, reverse=True))), text) if forms else []
    for form in sorted(set(said), key=len, reverse=True):
        text = text.replace(form, forms[form])
    return list(dict.fromkeys(forms[form] for form in said)), text


def _names_it(text, name, known):
    """Whether the text speaks of this party, not of one whose longer name begins alike."""
    return library.named(text, name, known) or any(
        not canvas_pairs._LONGER.match(text[found.end():]) and not any(other != name and name in other and other in text for other in known)
        for found in re.finditer(re.escape(name), text))


def meant(facts, others):
    """The others, not of the own side, that the question names."""
    return [name for name in _named_in(facts.question, {*others, *facts.own})[0] if name not in facts.own]


def settle(case, facts, run, sides, stands):
    """Reads what the papers say of the payments asked for, and the books for the same, and sets `facts.against`.
    `stands(payer, payee, amount, currency)` counts the payments that way and gives the times of those of that amount."""
    question = facts.question
    if not question or not asks_books(question) or re.search("摘要|备注|附言", question):
        return
    papers = asks_papers(question) or bool(facts.read)
    if not papers and not _CLAIM.search(question):
        return
    known = library.documents(case)
    if known is None or not known and not papers and not _CLAIM.search(question):
        return
    others = sides()
    own = {name for name in facts.own if not re.fullmatch(r"[\d*]+", name)}
    named, text = _named_in(question, {*others, *own})
    asked = [name for name in named if name not in own]
    spoken = any(re.search(rf"{re.escape(name)}[^{_STOP}，]{{0,6}}?(?:{_CLAIM.pattern})", text) for name in named)
    if not (papers or spoken) or not named and not facts.read:
        return
    if not known:
        facts.against = library.EMPTY
        return
    way = next(filter(None, (_direction(one, named) for one in re.split(f"[{_STOP}]", text))), None)
    lines, quoted, unclear = {}, {}, []
    for doc, clauses in known.all:
        if facts.read and doc["id"] not in facts.read:
            continue
        if facts.agreed and not facts.agreed.open and doc["name"] == facts.agreed.document:
            continue  # Its price is set against the books already.
        whole = "\n".join(clauses)
        if any(name not in whole for name in asked):
            continue
        near = {name for name in others if len(name) > 1 and name in whole} | own
        alias = _spoken(clauses, near)
        for passage in clauses:
            words = passage
            for side, name in alias.items():
                words = words.replace(side, name)
            amounts = _amounts(words)
            if not amounts or not all(_names_it(words, name, near) for name in asked) or named and not any(name in words for name in named):
                continue
            before, after = _halves(words)
            told = _direction(after, near) or _direction(before, near)
            if told is None and way and re.search(_PAYS, words) and all(one is None or one in words for one in way):
                told = way
            if told and way:
                if any(a and b and a != b for a, b in zip(told, way)):
                    continue  # Of the other way round.
                # A side the passage leaves out is taken from the question only where it can be no other's.
                told = tuple(one or (asked_for if asked_for and (asked_for in words or own == {asked_for}) else None)
                             for one, asked_for in zip(told, way))
            quoted.setdefault(doc["id"], (doc, []))[1].append(passage)
            if told is None:
                unclear.append(doc["name"])
                continue
            for amount, denied in amounts.items():
                lines.setdefault((doc["id"], told, amount), (doc["name"], told, amount, denied, set(_DAY.findall(words))))
    for doc, passages in quoted.values():
        there = "\n".join(facts.documents)
        if missing := [one for one in dict.fromkeys(passages) if any(line not in there for line in library.shown(one))]:
            block = library._quoted(doc, missing)
            facts.used = True
            facts.blocks.append(block)
            facts.documents.append(block)
    if not lines:
        names = "、".join(asked[:3])
        if unclear:
            facts.against = f"资料《{'》《'.join(dict.fromkeys(unclear))}》里的金额看不出是谁付给谁，没有和流水比对，请看原文。"
        elif asked and not facts.agreed:
            facts.against = f"资料里没有找到写明 {names} 这笔钱金额的原文，没有和流水比对。"
        return
    said = [_line(one, own, facts, run, stands) for one in list(lines.values())[:SHOWN]]
    if len(lines) > SHOWN:
        said.append(f"- 资料里另有 {len(lines) - SHOWN} 处金额没有逐一比对，请看原文。")
    facts.against = "\n".join([TITLE, "", *said]) + "\n\n这里只比数字，是不是同一笔钱请看两边的原文。"


def _line(claim, own, facts, run, stands):
    from .canvas_flows import OWN, plain
    name, (payer, payee), (value, currency), denied, days = claim
    lead = f"- 资料《{plain(name)}》写的是 {currency or '（未写币种）'} {value:,.2f}。"
    if denied:
        return lead + "那一句说的是没有付、没有退或尚欠，没有和流水的数比对。"
    alone = (payer or payee) in own and not (payer and payee)  # Only the own side is told: whom it dealt with is not.
    given = {"payer": payer, "payee": payee} if alone else {"payer": payer or OWN, "payee": payee or OWN}
    given = {key: one for key, one in given.items() if one}
    who = (f"{payer} 付出" if payer else f"{payee} 收到") if alone else f"{payer or OWN} 付给 {payee or OWN}"
    before, unfinished = dict(facts.paid), set(facts.unfinished)
    facts.paid.clear()
    run("case_db_summary", {**given, "at_least": str(value), "at_most": str(value)} if alone else given)
    fresh = dict(facts.paid)
    facts.paid.update({**before, **fresh})
    if facts.unread or facts.unfinished - unfinished:
        return lead + "流水这次没有查完，没有比对。"
    count, times = stands(given.get("payer"), given.get("payee"), value, currency)
    same = "、".join(times[:3]) + (f" 等 {len(times)} 笔" if len(times) > 3 else "")
    if alone:
        return lead + (f"流水里 {who}的钱里有 {len(times)} 笔正好是这个数（{same}）。" + _dated(days, times) if times else
                       f"流水里 {who}的钱里没有一笔是这个数，**两边对不上**。")
    if not count:
        return lead + f"流水里没有查到 {who} 的流水，**两边对不上**。"
    sums = [one for (a, b), many in fresh.items() for one in many if (not payer or a == payer) and (not payee or b == payee)]
    found = f"其中有 {len(times)} 笔正好是这个数（{same}）。" + _dated(days, times) if times else "其中没有一笔正好是这个数。"
    if not sums or None in sums:
        return lead + f"流水里 {who} 的合计还不确定，有待核或没有计入的，没有比对合计。" + found
    totals = {}
    for one in sums:
        so_far = totals.get(one.currency.upper(), (0, Decimal(0)))
        totals[one.currency.upper()] = so_far[0] + one.count, so_far[1] + one.amount
    lead += f"流水里 {who} 合计 " + "、".join(f"{code or '未写币种'} {total:,.2f}（{n} 笔）" for code, (n, total) in sorted(totals.items())) + "，"
    code = (currency or (next(iter(totals)) if len(totals) == 1 else "")).upper()
    if code not in totals:
        return lead + ("**币种不同**，没有比对。" if currency else "资料没有写币种，没有比对。")
    n, total = totals[code]
    if total == value:
        return lead + "**两数相等**。" + _dated(days, times)
    return lead + f"比资料{'多' if total > value else '少'} {code} {abs(total - value):,.2f}，**两数不相等**。" + (found if n > 1 else "")


def _dated(days, times):
    """A day the paper gives beside the amount, where none of the payments of that amount is of that day."""
    if len(days) != 1 or not times:
        return ""
    (year, month, day), = days
    day = f"{int(year):04}-{int(month):02}-{int(day):02}"
    return "" if any(when.startswith(day) or when == "未写时间" for when in times) else (
        f"**日期不同**：资料写的是 {day}，流水是 {'、'.join(when[:10] for when in times[:3])}。")
