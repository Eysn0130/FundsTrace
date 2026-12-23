"""The answer as the person is shown it.

A question about the books is answered by what the program read (`canvas_flows`, `canvas_library`), whole and in its
own words. The model chooses what to read. Its sentences are not shown beside the results: one that names the wrong
month, side or "largest" reads as well as a right one, and checking free text for that has no end.
"""
from decimal import Decimal
import re

from . import canvas_flows, canvas_library
from .canvas_flows import CURRENCIES

ANSWER_TOOL = "case_db_answer"
_SIGNS = "|".join(sorted(map(re.escape, {*CURRENCIES, *CURRENCIES.values()}), key=len, reverse=True))
_MONEY = re.compile(rf"(?P<before>{_SIGNS})?\s*(?<![\w.])(?P<number>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)"
                    rf"\s*(?P<unit>万|亿|千)?\s*(?P<after>{_SIGNS})?", re.I)
_DATES = re.compile(r"(?:(\d{4})\s*[-年/.]\s*)?(\d{1,2})\s*[-月/]\s*(\d{1,2})\s*日?(?!\d)")
_NOISE = re.compile(r"\d{4}\s*年(?:\s*\d{1,2}\s*月(?:份)?)?|\d{1,2}\s*月份?|\d{1,2}:\d{2}(?::\d{2})?|\d{1,2}\s*[点时分](?:钟)?|第\s*\d+\s*[行列页项笔条]"
                    r"|\d{9,}|[A-Za-z_]+[-_]?\d[\w-]*|\d+\s*(?:天|个月|周|年|行|列|页|项|小时|号)|(?:流水号|编号|序号)\D{0,3}\d+|^\s*\d+[.、)）]\s")
# Words that speak of this case's money, in digits or not.
_CLAIM = re.compile(r"[\d一二两三四五六七八九十百千]\s*(?:[万亿]|[wW](?![a-zA-Z])|元|块)|转[给账入出]|付[给了款]|汇[给款]|收到|借给|归还|还给|支出|收入|进账")
SHOWN, LARGEST = 3, 100_000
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
        names = {CURRENCIES.get(mark.upper(), CURRENCIES.get(mark, mark.upper())) for mark in (before, after) if mark}
        if len(names) > 1:
            # 700.00 元 USD: the plain word gives way to the code.
            names.discard("CNY")
        found.append((value, names.pop() if len(names) == 1 else None))
    return found


def amounts_of(clause):
    return _amounts(_NOISE.sub(" ", _DATES.sub(" ", clause)))


def _claims(text):
    return bool(_CLAIM.search(text) or amounts_of(text))


_PAID = re.compile(r"(?:转|付|打|汇|收)(?:给|了|到|过|款)|多少钱|流水")
_ASKS = re.compile(r"请问|请提供|请告[知诉]|请确认|哪一?[个年位家]|是指|您想|需要我")


def again(facts, text, described=False):
    """What to tell the model when it should read on before the person is answered, else None."""
    text = _CITED.sub("", text).strip()
    asked = facts.question
    if (canvas_library.numbers(asked) or canvas_library.ABOUT.search(asked)) and not facts.documents and (facts.used or described):
        return "用户还问到合同等资料。用 case_library_search 查原文。"
    if facts.documents and not facts.found() and not facts.flows and not facts.empties and _PAID.search(asked):
        return "用户还问了实际转了多少钱。用 case_db_summary 查流水。"
    if not facts.used:
        if described or facts.earlier and _claims(text):
            return "先别回答，也别问用户。用 case_db_summary 查，没说哪个账户就按本案全部本方账户。"
        return None
    if not facts.blocks and not facts.flows:
        return "刚才查到的数不会显示给用户。用 case_db_summary 填条件再查，或者在 case_db_query 里带上 flow_no。" + _reminder(facts)
    if _ASKS.search(text) and facts.empties and not facts.found():
        return "先别问用户。改条件再查一次，条件写全人名，不确定的条件不填。" + _reminder(facts)
    return None


def _reminder(facts):
    return f"本案出现过的对方有：{'、'.join(facts.parties)}。" if facts.parties else ""


def _whole(blocks):
    """Without the ones another carries whole, such as the same passages found by fewer words."""
    return [one for one in blocks if not any(
        one != other and (one in other or set(one.splitlines()) < set(other.splitlines())) for other in blocks)]


def answer(facts, text):
    if facts.used:
        return _results(facts, {int(number) for number in _CITED.findall(text)})
    text = _CITED.sub("", text).strip()
    if not text:
        return NOTHING
    if _claims(text):
        # Nothing was read for this question, so these are not its own findings.
        if facts.earlier:
            return "这一问没有重新查账，下面是上一次查到的结果。\n\n" + _results(facts.earlier, set())
        text += "\n\n以上内容没有与本案流水核对。"
    return text


def _results(facts, cited):
    """The results that answer. The model's choice may add to them, but leaves out nothing of a short answer:
    asked what came in and what went out, it may well name one of the two."""
    every = _whole(list(dict.fromkeys(facts.blocks)))
    cited = {facts.blocks[number - 1] for number in cited if 0 < number <= len(facts.blocks)}
    found = [one for one in every if one in facts.found()]
    empty = [one for one in every if one not in found and one not in facts.documents]
    kept = {*cited, *facts.documents, *(found if len(found) <= SHOWN else () if cited & {*found} else found[-SHOWN:]),
            *(() if found else empty[-SHOWN:])}
    shown = [one for one in every if one in kept]
    if not found and (listed := canvas_flows.listing(facts)):
        shown = [one for one in shown if one in facts.documents] + [listed]
    room, blocks = LARGEST, []
    for one in shown:
        room -= len(one.encode())
        if room < 0:
            blocks.append(f"结果太长，另有 {len(shown) - len(blocks)} 项没有列出。可以缩小范围再问。")
            break
        blocks.append(one)
    return "\n\n".join(filter(None, [*blocks, canvas_library.compared(facts)])) or NOTHING
