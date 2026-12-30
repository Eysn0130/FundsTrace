"""A second look at a question that does not know how the first one read it.

`canvas_kept` reads each condition by its own rule, and a rule can be wrong without knowing it: 六一八 was read as 六一, and
晚上十点到第二天早上六点 as ending at midnight. Here only the numbers are taken from the question, by nothing of those rules, and
each must be found again in what was really searched: in its days, hours, amounts, or how many it lists. One that is not is
named before any figure.
"""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re
import unicodedata

_DIGIT = {word: number for number, word in enumerate("零一二三四五六七八九")} | {"〇": 0, "两": 2}
_TENS = {"十": 10, "百": 100, "千": 1000, "万": 10 ** 4, "亿": 10 ** 8}
_CHINESE = "〇零一二两三四五六七八九十百千万亿"
_NUMBER = re.compile(rf"\d[\d,]*(?:\.\d+)?[十百千万亿]*|[{_CHINESE}]+")
_WEEK = re.compile("(?:周|星期|礼拜)[一二三四五六日天末1-7](?:(?:[、,和及到至-]|(?:周|星期|礼拜))*[一二三四五六日天末1-7](?![\\d月日号点时笔天个万千百十]))*")
# 一共, 一下 and 统一 count nothing. 一笔 and 两个账户 are said of any answer.
_NO_NUMBER = re.compile(r"(?<![\d十百千万])一(?:共|下|直|些|起|般|定|样|切|并|律|旦|会儿?|边|点儿|道|块儿?|来|贯|向|方|手|遍|眼|辈子|番|概|致|概而论|览)|(?:统|唯|同|之|万|第)一(?!笔|次)|[另某哪每逐单同这那进出]一|一(?:五一十|来二去|清二楚|干二净)|"
                        r"(?<!第)(?<![\d零一二三四五六七八九十百千万])[一两二1-2][笔次条个家人位名种样类项份张回头边方者侧]|第[二2]天|三方|百分|万一|四舍五入|千万别|十分|半")
_CARDINAL = "笔次条个家人位名种样类项份张回"


def _value(text):
    """5000, 1.2万, 三万五 and 六十. None for what is no number, as 六一八, which are digits said one by one."""
    text = text.replace(",", "")
    if match := re.fullmatch(r"(\d+(?:\.\d+)?)([十百千万亿]*)", text):
        value = Decimal(match[1])
        for unit in match[2]:
            value *= _TENS[unit]
        return value
    total = part = last = 0
    unit = 1
    for at, one in enumerate(text):
        if one in _DIGIT:
            if at and text[at - 1] in _DIGIT and text[at - 1] not in "零〇":
                return None
            last = _DIGIT[one]
        elif (unit := _TENS[one]) >= 10 ** 4:
            total, part, last = (total + part + last) * unit, 0, 0
        else:
            part, last = part + (last or 1) * unit, 0
    # 三万五 is 35,000.
    if last and len(text) > 1 and text[-2] in "百千万亿":
        last *= _TENS[text[-2]] // 10
    return Decimal(total + part + last)


def _dates(day):
    yield from (day.year, day.year % 100, day.month, day.day)


def _found(one):
    """(the numbers a search was made with, its days written without a mark: 618)"""
    numbers, words = {Decimal(0)}, set()
    for first, last in one.when:
        for day in (first, last, first - timedelta(1), last + timedelta(1)):
            numbers.update(_dates(day))
            words |= {f"{day.month}{day.day}", f"{day.month:02}{day.day:02}", f"{day:%Y%m%d}", f"{day:%Y%m}", f"{day.year}"} | ({"11"} if (day.month, day.day) == (10, 1) else set())
        months = (last.year - first.year) * 12 + last.month - first.month
        long = (last - first).days + 1
        numbers.update((long, long - 1, long // 7, months, months + 1, *((first.month + at - 1) % 12 + 1 for at in range(min(months, 12) + 1)), (first.month + 2) // 3, (last.month + 2) // 3))
    for clock in filter(None, (one.start, one.stop)):
        hour, minute = map(int, clock.split(":")[:2])
        after = (hour * 60 + minute + 1) % 1440
        for hour, minute in ((hour, minute), divmod(after, 60)):
            numbers.update((hour, hour % 12, (hour % 12) or 12, hour or 24, minute))
    for key in ("over", "under", "at_least", "at_most"):
        try:
            value = Decimal(str(one.given[key]))
        except (KeyError, InvalidOperation):
            continue
        numbers.add(value)
    if one.given.get("limit"):
        numbers.add(Decimal(int(one.given["limit"])))
    said = " ".join(str(one.given.get(key, "")) for key in ("payer", "payee", "party", "summary", "trade_no", "file", "without", "without_summary"))
    words |= {match[0] for match in _NUMBER.finditer(said)}
    return numbers, words


def numbers(question, names, searches):
    """The numbers of the question, in its own words, that none of these searches was made with. `names`: whose digits count nothing."""
    text = unicodedata.normalize("NFKC", question)
    for name in sorted(filter(None, names), key=len, reverse=True):
        text = text.replace(name, "|")
    text = re.sub(r"(\d)[块元](\d)[毛角]?(?!\d)", r"\1.\2元", text)
    text = _NO_NUMBER.sub("|", _WEEK.sub("|", re.sub(r"\s", "", text)))
    found, words = set(), set()
    for one in searches:
        some, said = _found(one)
        found |= some
        words |= said
    missing = []
    for match in _NUMBER.finditer(text):
        value, plain = _value(match[0]), "".join(str(_DIGIT.get(one, one)) for one in match[0].replace(",", ""))
        if value in found or plain in words or match[0] in words:
            continue
        # 三千到五千 as 3到5千, and 两三万.
        rest = re.match("[到至~-]" + rf"[\d{_CHINESE}.]*([百千万亿])", text[match.end():])
        if value is not None and rest and value * _TENS[rest[1]] in found:
            continue
        after = re.match(rf"[多几来]?(?:[{_CARDINAL}]|块|元|[年月日号点时分天周]|个月|季度|以[上下内]|万|千|成|倍|%)?", text[match.end():])[0]
        missing.append(match[0] + after)
    return list(dict.fromkeys(missing))
