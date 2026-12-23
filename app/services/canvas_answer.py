"""What the local model may say beside the program's own result.

The conclusion of a question about the books is the program's (`canvas_flows`). Each sentence the model adds is held
to the same facts: its amounts, their currency, who paid whom, counts, and which is the largest. A sentence that
does not agree, or that cannot be read, is left out; nothing is lost with it, as the program's result stands above.
"""
from decimal import Decimal
import re

from . import canvas_flows, canvas_library
from .canvas_flows import Flow, OWN_WORDS

ANSWER_TOOL = "case_db_answer"
_CURRENCY = {"人民币": "CNY", "元": "CNY", "块": "CNY", "¥": "CNY", "￥": "CNY", "RMB": "CNY", "美元": "USD", "美金": "USD", "$": "USD",
             "US$": "USD", "港币": "HKD", "港元": "HKD", "HK$": "HKD", "欧元": "EUR", "€": "EUR", "英镑": "GBP", "£": "GBP",
             "日元": "JPY", "澳元": "AUD", "加元": "CAD", "新元": "SGD", "韩元": "KRW", "卢布": "RUB", "澳门元": "MOP"}
_SIGNS = "|".join(sorted(map(re.escape, [*_CURRENCY, "CNY", "USD", "HKD", "EUR", "GBP", "JPY", "AUD", "CAD", "SGD", "KRW", "RUB", "MOP"]),
                         key=len, reverse=True))
_MONEY = re.compile(rf"(?P<before>{_SIGNS})?\s*(?<![\w.])(?P<number>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)"
                    rf"\s*(?P<unit>万|亿|千)?\s*(?P<after>{_SIGNS})?", re.I)
_DIGIT = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_COUNT = re.compile(r"(\d+|[一两二三四五六七八九十])\s*(?:笔|条|次|对|个对方|个人|家|方)")
_DATES = re.compile(r"(?:(\d{4})\s*[-年/.]\s*)?(\d{1,2})\s*[-月/]\s*(\d{1,2})\s*日?(?!\d)")
_NOISE = re.compile(r"\d{4}\s*年(?:\s*\d{1,2}\s*月(?:份)?)?|\d{1,2}\s*月份?|\d{1,2}:\d{2}(?::\d{2})?|\d{1,2}\s*[点时分](?:钟)?|第\s*\d+\s*[行列页项笔条]"
                    r"|\d{9,}|[A-Za-z_]+[-_]?\d[\w-]*|\d+\s*(?:天|个月|周|年|行|列|页|项|小时|号)|(?:流水号|编号|序号)\D{0,3}\d+|^\s*\d+[.、)）]\s")
_VERB = r"(?:转账|转|支付|付款|付|汇款|汇|打款|打钱|打|借|归还|还|退|给)"
_RELATION = re.compile(r"转|付|汇|打(?=[给来过钱款])|借|[归偿]?还(?=[给款清了钱没])|归还|退|收|支出|花|进账|出账|流入|流出|入账|来往|往来|欠|给")
_OUT = re.compile(r"支出|流出|付出|转出|出账|花(?:了|费|掉|出)")
_IN = re.compile(r"收入|流入|进账|入账|收进|收到|转入")
_TOP = re.compile(r"最(?:大|多|高|少|小|低|早|晚|后|近|新|先)|第一笔|头一笔|首笔")
_NOT = re.compile(r"没有|没(?=[给收付转还退])|未(?!知|查完|核|写|定)|并无|不存在|从未|无(?=[^法]*(?:记录|往来|流水|交易))")
_TOOL_TALK = re.compile(r"case_db|flow_no|fact_key|handle|下钻|D ?编号|调用|SQL|工具", re.I)
# Offers, openings, parts of the day the clock already says, and conclusions the books cannot carry.
_IDLE = re.compile(r"如需|如果您|请告[知诉]|请提供|我可以|我来|需要.*吗|完美|好的|[:：]\W*$|凌晨|[早晚]上|[上下中]午|傍晚|夜里|还清|结清|全额|欠")
_MATCHED = re.compile(r"一致|相符|吻合|相等|差额|对得上|对不上")
_DOCUMENT = re.compile(r"合同|协议|约定|条款|价款|资料|笔录|知识库")
SENTENCE_LINES = 3
SHOWN = 3
NOTHING = "这次没有得到能与流水核对的结果，请换个说法再问。"
_CITED = re.compile(r"\[{1,2}\s*R(\d{1,3})\s*\]{1,2}")


def _amounts(text):
    """(value, currency or None) of every number the sentence means as money."""
    found = []
    for match in _MONEY.finditer(text):
        number, before, after = match["number"], match["before"], match["after"]
        plain = Decimal(number.replace(",", ""))
        rest = text[match.end():].lstrip()
        if not (before or after or match["unit"]):
            if re.match(r"笔|条|次|对|个|家|方|%|％", rest) or "." not in number and "," not in number and plain < 100:
                continue
        elif match["unit"] and not (before or after) and re.match(r"笔|条|次|个", rest):
            continue
        value = plain * {"千": 1000, "万": 10_000, "亿": 100_000_000, None: 1}[match["unit"]]
        names = {_CURRENCY.get(mark.upper(), _CURRENCY.get(mark, mark.upper())) for mark in (before, after) if mark}
        if len(names) > 1:
            # 700.00 元 USD: the plain word gives way to the code.
            names.discard("CNY")
        found.append((value, names.pop() if len(names) == 1 else None))
    return found


class _Reader:
    def __init__(self, facts):
        self.facts = facts
        names = {side for f in facts.flows.values() for side in (f.payer, f.payee)}
        names |= {side for t in facts.totals for side in (t.payer, t.payee) if side}
        self.peers = {name for name in names if name and name not in facts.own and len(name) > 1}
        self.own = {name for name in facts.own if len(name) > 1} | set(OWN_WORDS)
        self.known = sorted(self.peers | self.own, key=len, reverse=True)
        self.all = [*facts.flows.values(), *facts.totals]

    def _marked(self, text):
        """The sentence with each party as ‹n›. 0 is any word for the own side."""
        parties = [None]
        for name in self.known:
            if name not in text:
                continue
            if name in OWN_WORDS:
                text = re.sub(re.escape(name) + "(?!们|人)", "‹0›", text)
            else:
                parties.append(name)
                text = text.replace(name, f"‹{len(parties) - 1}›")
        return text, parties

    def _is(self, claimed, fact, side):
        """Whether a claimed party (None any, 0 the own side, or a name) is on this side of the fact."""
        if claimed is None:
            return True
        name = getattr(fact, side)
        if claimed == 0:
            return fact.way == ("出" if side == "payer" else "入")
        return name == claimed

    def _pair(self, marked, parties):
        """(payer, payee) the clause states, None when it states none, False when it cannot be read."""
        name = lambda n: parties[int(n)] or 0  # noqa: E731
        p, gap = r"‹(\d+)›", r"[^‹›]{0,14}?"
        text = re.sub(r"[*`“”\"'（）()：:]", " ", marked)
        sides = [re.search(word + r"\D{0,4}?" + p, text) for word in ("付款(?:方|人)", "收款(?:方|人)")]
        if any(sides):
            return tuple(name(one[1]) if one else None for one in sides)
        for shape, order in (
                (rf"收了?\s*{p}\s*的?钱{gap}{p}", (1, 2)),
                (rf"从\s*{p}{gap}(?:收|得|进)", (1, None)),
                (rf"{p}{gap}从\s*{p}", (2, 1)),
                (rf"{p}\s*(?:收到|收取|收了|收|获得){gap}(?:来自|自|从)?\s*{p}", (2, 1)),
                (rf"从\s*{p}{gap}(?:到|给|至|入|向)\s*{p}", (1, 2)),
                (rf"{p}\s*(?:向|给|对)\s*{p}\s*{_VERB}(?!入)", (1, 2)),
                (rf"{p}{gap}{_VERB}{gap}(?:给|到|至|回|入|了|向|→)*\s*{p}", (1, 2)),
                (rf"{p}\s*(?:→|->)\s*{p}", (1, 2)),
                (rf"(?:向|给|对)\s*{p}\s*{_VERB}", (None, 1)),
                (rf"{_VERB}\S{{0,2}}?(?:给|到|至|向)了?\s*{p}", (None, 1)),
                (rf"来自\s*{p}", (1, None)),
                (rf"{p}\s*(?:收到|收款|收取|收了|收钱|收)", (None, 1)),
                (rf"{p}\s*(?:{_VERB}|支出|花)", (1, None))):
            if match := re.search(shape, text):
                rest = re.sub(shape, "", text, count=1)
                if re.search(p, rest) and _RELATION.search(rest):
                    return False
                return tuple(name(match[at]) if at else None for at in order)
        if _RELATION.search(re.sub(p, "", text)) and re.search(p, text):
            return False
        return None

    def _agrees(self, sentence):
        """Whether the sentence may stand beside the program's result."""
        facts, pair = self.facts, None
        # What a document says, and whether it matches, is quoted and compared by the program alone.
        if _TOOL_TALK.search(sentence) or _MATCHED.search(sentence) or facts.library and _DOCUMENT.search(sentence):
            return False
        clauses = [part for part in re.split(r"，|,(?!\d{3})", sentence) if part.strip()]
        if _NOT.search(sentence) and _RELATION.search(sentence) or re.search(r"没有(?:查到|找到)", sentence):
            return bool(facts.empties) and not _amounts(_NOISE.sub(" ", sentence))
        dates = set()
        for clause in clauses:
            marked, parties = self._marked(clause)
            named = [name or 0 for n, name in enumerate(parties) if f"‹{n}›" in marked]
            dates = {(int(month), int(day)) for _, month, day in _DATES.findall(clause)} or dates
            bare = _NOISE.sub(" ", _DATES.sub(" ", marked.replace("‹", " ‹").replace("›", "› ")))
            amounts = _amounts(re.sub(r"‹\d+›", " ", bare))
            found = self._pair(marked, parties)
            if found is False:
                return False
            if found:
                pair = found
            counts = {_DIGIT.get(n) or int(n) for n in _COUNT.findall(clause)}
            if counts - facts.counts:
                return False
            if not amounts:
                if _TOP.search(clause) and (named or _RELATION.search(clause)) and not any(
                        amounts_of(other) for other in clauses):
                    return False
                if found and not (self._some(found) and not self._some(found[::-1])) and not any(
                        amounts_of(other) for other in clauses):
                    return False
                continue
            for value, currency in amounts:
                candidates = [fact for fact in self.all if fact.amount == value]
                if currency:
                    candidates = [fact for fact in candidates if fact.currency.upper() == currency]
                elif len(facts.currencies) > 1:
                    candidates = [fact for fact in candidates if fact.currency.upper() == "CNY"]
                if pair:
                    candidates = [f for f in candidates if self._is(pair[0], f, "payer") and self._is(pair[1], f, "payee")]
                out, into = bool(_OUT.search(clause)), bool(_IN.search(clause))
                if not found and out != into:
                    candidates = [f for f in candidates if f.way == ("出" if out else "入")]
                candidates = [f for f in candidates if all(
                    self._is(one, f, "payer") or self._is(one, f, "payee") for one in named)]
                if dates and not any(not isinstance(f, Flow) for f in candidates):
                    candidates = [f for f in candidates if any(f.day.endswith(f"-{m:02}-{d:02}") for m, d in dates)]
                if _TOP.search(sentence):
                    candidates = [f for f in candidates if f in facts.tops]
                if not candidates and not (pair or named or out or into or _TOP.search(sentence)) and any(
                        number == value and (kept == currency or kept is None and len(facts.currencies) == 1
                                             or currency is None and len(facts.currencies) == 1)
                        for number, kept in facts.loose):
                    continue
                if not candidates:
                    return False
        return True

    def _some(self, pair):
        return any(self._is(pair[0], fact, "payer") and self._is(pair[1], fact, "payee") for fact in self.all)

    def recalled(self, text):
        """An answer from the question before: as written, less the sentences that do not agree."""
        lines, left = [], False
        for line in text.splitlines():
            head, bare = re.fullmatch(r"(\s*(?:(?:[-*+•#>]+|\d+[.、)）])\s+)?)(.*)", line).groups()
            said = [one for one in re.findall(r"[^。；;！？!?]+[。；;！？!?]?", bare)
                    if not (amounts_of(one) or _RELATION.search(one)) or self._agrees(one)]
            left = left or "".join(said) != bare
            if said or not bare:
                lines.append(head + "".join(said))
        return ("\n".join(lines).strip() + ("\n\n有的话与前面查到的流水对不上，没有显示。可以换个说法再问一次。" if left else "")).strip()

    def kept(self, text):
        """The plain sentences that agree. Lists, tables and headings only repeat what the program shows."""
        lines, fenced = [], False
        for line in text.splitlines():
            if line.strip().startswith("```"):
                fenced = not fenced
                continue
            if fenced or not line.strip() or re.match(r"\s*(?:[-*+•#>|]\s|\||#|\d+[.、)）]|\*\*[^*]{1,12}[:：])", line):
                continue
            sentences = [one for one in re.findall(r"[^。；;！？!?]+[。；;！？!?]?", line.strip())
                         if not _IDLE.search(one) and self._agrees(one)]
            if re.search(r"\w", "".join(sentences)):
                lines.append("".join(sentences))
        return "\n\n".join(lines[:SENTENCE_LINES])


def amounts_of(clause):
    return _amounts(_NOISE.sub(" ", _DATES.sub(" ", clause)))


_PAID = re.compile(r"(?:转|付|打|汇|收)(?:给|了|到|过|款)|多少钱|流水")
_ASKS = re.compile(r"请问|请提供|请告[知诉]|请确认|哪一?[个年位家]|是指|您想|需要我")


def again(facts, text, described=False):
    """What to tell the model when its answer should not be the last word, else None."""
    text = _CITED.sub("", text).strip()
    asked = facts.question
    if (canvas_library.numbers(asked) or canvas_library.ABOUT.search(asked)) and not facts.library and (facts.used or described):
        return "用户还问到合同等资料。用 case_library_search 查原文，再用一两句话回答。"
    if facts.library and not facts.flows and not facts.totals and not facts.empties and _PAID.search(asked):
        return "用户还问了实际转了多少钱。用 case_db_summary 查流水，再用一两句话回答。"
    if not text and (facts.used or described):
        return "还没有答复用户。要查就接着调用 case_db_summary，查够了就用一两句话回答。" + _reminder(facts)
    if not facts.used:
        return ("先别问用户。用 case_db_summary 按本案全部本方账户查，再用一两句话回答。"
                if described and _ASKS.search(text) else None)
    if _ASKS.search(text) and facts.empties and not facts.totals:
        return "先别问用户。改条件再查一次，条件写全人名，不确定的条件不填。" + _reminder(facts)
    if not facts.library and re.search(r"\w", text) and not _Reader(facts).kept(text) and (amounts_of(text) or _RELATION.search(text)):
        return ("刚才写的金额、付款方或收款方与查到的结果对不上，没有显示给用户。看清结果里谁付给谁，"
                "方向查反了就换 money 再查，然后用一两句话回答。")
    return None


def _reminder(facts):
    return f"本案出现过的对方有：{'、'.join(facts.parties)}。" if facts.parties else ""


def _whole(blocks):
    """Without the ones another carries whole, such as the same passages found by fewer words."""
    return [one for one in blocks if not any(
        one != other and (one in other or set(one.splitlines()) < set(other.splitlines())) for other in blocks)]


def answer(facts, text):
    """The answer as the person is shown it."""
    cited = [int(number) for number in _CITED.findall(text)]
    text = _CITED.sub("", text)
    if not facts.used:
        # Nothing of the case was read for this question.
        if not text.strip():
            return NOTHING
        if facts.earlier:
            return _Reader(facts.earlier).recalled(text)
        if amounts_of(text):
            text = text.rstrip() + "\n\n以上金额没有与本案流水核对。"
        return text
    blocks = _shown(facts, {facts.blocks[number - 1] for number in cited if 0 < number <= len(facts.blocks)})
    if not blocks and (listed := canvas_flows.listing(facts)):
        blocks = [listed]
    said = _Reader(facts).kept(text)
    return "\n\n".join(filter(None, [*blocks, canvas_library.compared(facts), said])) or NOTHING


def _shown(facts, cited):
    """The results that answer. The model's choice may add to them, but leaves out nothing of a short answer:
    asked what came in and what went out, it may well name one of the two."""
    every = _whole(list(dict.fromkeys(facts.blocks)))
    documents = [one for one in every if one in facts.documents]
    found = [one for one in every if one not in documents and not one.startswith("**没有查到")]
    empty = [one for one in every if one not in documents and one not in found]
    kept = {*cited, *documents, *(found if len(found) <= SHOWN else () if cited & {*found} else found[-SHOWN:]),
            *(() if found else empty[-SHOWN:])}
    return [one for one in every if one in kept]
