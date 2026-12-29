"""Whether the days or the amounts a question names were the ones searched, and whether its hours were searched, and no others.

Only a question that is read to its last word is held to: one ask, with at most one period, one
plain limit on the single payment and one stretch of hours. Every word must be one of a short list (`_WORDS`). Any other question is left as it was.
A search that misses the condition is told to the model once, together with the hours (canvas_hours), and what is still
missed then is named in the answer.

An amount the model limits a search by, though nobody named one, leaves payments out as well. Where the question is read to its last
word and stands by itself, that is sent back like a wrong day. Elsewhere, and where a limit may be the model's way to find
what is meant (买房的首付), the answer says that nobody asked for it. A session in which an amount was named keeps it.
"""
from calendar import monthrange
from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata

from . import canvas_dates, canvas_hours, canvas_named

CENT = Decimal("0.01")  # Nobody pays less: from there on it is every payment.
_LIMITS = ("over", "at_least", "under", "at_most")
_UNIT = {"千": 1000, "万": 10_000, "亿": 100_000_000}
_COIN = r"(?:元|块钱?|人民币|美元|美金|港币|港元|欧元)"
_VALUE = r"(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?[千万亿]?|[一二两三四五六七八九十百千万零]+)" + _COIN + "?"
_APART = r"(?<![\d.,\-一二两三四五六七八九十百千万亿几数半零])"
# The limit stands before 的. 没有超过三万的付款 may also mean that there is none, and is not read.
_LIMIT = re.compile("|".join((
    rf"{_APART}(?P<low>{_VALUE})[到至](?P<high>{_VALUE})之间(?=的)", rf"(?:不超过|不高于|不多于|至多)(?P<at_most_a>{_VALUE})(?=的)",
    rf"(?:不低于|不少于|至少)(?P<at_least_a>{_VALUE})(?=的)", rf"(?:超过|大于|高于|多于)(?P<over_a>{_VALUE})(?=的)",
    rf"(?:不到|不足|低于|少于|小于)(?P<under_a>{_VALUE})(?=的)", rf"{_APART}(?P<at_least_b>{_VALUE})[及或]?以上(?=的)",
    rf"{_APART}(?P<at_most_b>{_VALUE})[及或]?以[下内](?=的)")))
# 5月中付出 is the middle of it. 5月中超过三万的 may be all of May, and is not read.
_PART = "[初底末]|[上中下]旬|中(?=[付转收支花])"
_MARK = rf"(?:\d{{4}}年(?:\d{{1,2}}月(?:份|\d{{1,2}}[日号]|{_PART})?)?|\d{{4}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}月(?:份|\d{{1,2}}[日号]|{_PART})?)"
# Whether 5月以后 has May in it nobody can tell: only a day takes 以后 and 以前.
_PERIOD = re.compile(rf"(?<![\d\-/.])从?{_MARK}(?:[到至~～—](?:{_MARK}|\d{{1,2}}[日号]))?(?:(?<=[年月日号])|(?![\d\-/.]))(?:以来|开始|起(?![诉初来])|(?<=[日号\d])(?:以后|之后|以前|之前|前(?![后一二两三四五六七八九十几\d])))?")
_TOTAL = "一共|总共|合计|总计|加起来|共"
_OUT, _IN = "付给|转给|付出去?|支出|转出去?|花|付款|付", "收款|收到|收进来?|收入|进账|转入|收"
_WAY = f"{_OUT}|{_IN}|转(?!账)"
_ASKING = "多少|哪几|几|哪些|哪|什么|谁"
_WORDS = re.compile(
    rf"(?P<way>{_WAY})|(?P<total>{_TOTAL})|(?P<asking>{_ASKING})|(?P<who>[他她]|本方|本人|这个账户|该账户|本案|N)|(?P<rest>请|帮我|给我|查一下|查查|看一下|看看|列出来?|列一下|"
    r"把|导出成?|Excel|有没有|单笔|金额|之间|期间|那天|当天|当日|这天|发生|流水|交易|转账|钱|笔|有|过|了|的|里|内|在|是|给|吗|呢)", re.I)


@dataclass(frozen=True)
class Asked:
    """One condition the question names. `held`: what it takes in, days or points on the scale of amounts."""
    kind: str
    words: str
    fill: str
    held: frozenset = frozenset()
    open: bool = False  # No limit was named, and none may be there.
    ways: tuple = ()  # The hours, as the question may be read.
    endless: bool = False  # 晚上十点以后 names no end: what runs on past midnight is no other hour.


# 5月的呢 goes on from the question before it, and its limit with it.
_ALONE = re.compile(rf"{_WAY}|流水|交易|转账|发生")
_FOLLOWS = re.compile("呢|那天|当天|当日|这天|期间|之间")
_SMALL = re.compile("一[共下起直样些笔次个定般]|多少|多久|小时|小计|[大多]概|大约|第一")
# An account, a card or a payment's own number.
_NUMBER = re.compile(r"(?:尾号|账号|卡号|流水号|编号)[是为:]?[\dA-Za-z*-]+|(?<!\d)\d{10,}(?!\d)|[A-Za-z][A-Za-z-]*\d[\dA-Za-z-]*")
# 三 alone may be of a name: 吴三.
_SPOKEN = re.compile("[0-9十百千万亿半大小高低多少巨贵]|[一二两三四五六七八九零]{2}|[一二两三四五六七八九][元块]|超过|以[上下内]|不[到足]|整数|金额|数额|[￥¥$€£]")


def speaks(question, names=()):
    """Whether it may name an amount in any form, 大额 included. Dates, hours and the names of the books are none."""
    plain = re.sub(r"\s+", "", unicodedata.normalize("NFKC", question))
    for name in sorted({one for one in names if one and len(one) > 1}, key=len, reverse=True):
        plain = plain.replace(name, "N")
    plain = re.sub(r"[零〇一二三四五六七八九十]+(?=[年月日号点时])", lambda one: canvas_dates._digits(one[0]), plain)
    return bool(_SPOKEN.search(_SMALL.sub("", canvas_dates._CLOCKS.sub("", _PERIOD.sub("", _NUMBER.sub("", plain))))))


def _value(text):
    text = re.sub(r"(?:元|块钱?|人民币|美元|美金|港币|港元|欧元)$", "", text).replace(",", "")
    if match := re.fullmatch(r"(\d+(?:\.\d+)?)([千万亿])?", text):
        return Decimal(match[1]) * _UNIT.get(match[2], 1)
    # 三万五 leaves its last unit out, and 两三千 is no number: only what is written in full is read.
    total = section = number = 0
    last, zero = None, False
    for char in text.replace("两", "二"):
        if char in "一二三四五六七八九":
            if number:
                return None
            number = "一二三四五六七八九".index(char) + 1
        elif char == "零":
            zero = True
        elif char == "万":
            total, section, number, last = (section + number) * 10_000, 0, 0, None
        else:
            unit = {"十": 10, "百": 100, "千": 1000}[char]
            if last and unit >= last or not number and unit != 10:
                return None
            section, number, last = section + (number or 1) * unit, 0, unit
    if number and not zero and (last not in (None, 10) or total and last is None):
        return None
    return Decimal(total + section + number) or None


def stands(question):
    """Whether it says by itself what is asked for, and does not go on from the question before it."""
    plain = re.sub(r"\s+", "", question)
    return bool(_ALONE.search(plain)) and not _FOLLOWS.search(_PERIOD.sub("", re.sub("[到至].{1,12}之间|日(?:那|这)天", "", plain)))


def year(facts):
    """The days of a question that says 今年 or 去年, for a search that names none: a title without them would not show
    which year was taken."""
    if not facts.question or not facts.books or not re.search("今年|去年", facts.question):
        return None
    found = read(facts.question, *facts.books, {*facts.own, *facts.parties})
    return f"{found[0][0]}到{found[0][1]}" if found and found[0] else None


def edges(facts, given):
    """The conditions, with the figure itself in or out as the word of the question has it: 超过一万 leaves it out and 一万以上
    takes it in, whichever of the two the model filled in."""
    if not facts.question or not facts.books or not any(name in given for name in _LIMITS):
        return given
    found, given = read(facts.question, *facts.books, {*facts.own, *facts.parties}), dict(given)
    for name, value in (found and found[1] or {}).items():
        twin = {"over": "at_least", "at_least": "over", "under": "at_most", "at_most": "under"}[name]
        if name not in given and given.get(twin) == value:
            given[name] = given.pop(twin)
    return given


def side(facts):
    """payer or payee, the side of the case's own accounts where the question names one way: 有没有超过三万的付款."""
    if not facts.question or not facts.books or read(facts.question, *facts.books, {*facts.own, *facts.parties}) is None:
        return None
    plain = _plain(facts.question, {*facts.own, *facts.parties})
    found = [match for match in _WORDS.finditer(plain) if match["way"]]
    if len(found) != 1 or re.fullmatch("转", way := found[0]["way"]):
        return None
    before, after = plain[:found[0].start()], plain[found[0].end():]
    # N付款 and 谁付款 are paid by those, 他付款 by whoever was spoken of, and what is 给本方 or 给我的 comes in.
    if re.search("[N谁他她]", before) or re.search("给?谁", after) and way not in ("付给", "转给") or re.search(
            "给(?:[他她]|本方|本人|本案|我(?![查看列导把])|这个账户|该账户)", plain):
        return None
    return "payer" if re.fullmatch(_OUT, way) else "payee"


def _plain(question, names):
    plain = re.sub(r"\s+", "", question).rstrip("？?。！!")
    # 有几笔，分别是什么？ asks for more of the same payments.
    plain = re.sub(r"(?<=几笔)[，,](?:分别)?(?:是(?:什么|哪些|哪几笔))$", "", plain)
    for name in sorted({one for one in names if one and len(one) > 1}, key=len, reverse=True):
        plain = plain.replace(name, "N")
    return plain


def read(question, first, last, names=()):
    """(period as (first day, last day), limit as {condition: amount}, ways of the hours), None for each that is not there, or
    None where the question is not read to its last word. `names`: the people it may speak of."""
    plain = _plain(question, names)
    plain = canvas_dates.years(plain, first, last)
    # Only the numerals of dates and hours: 三万五千 stays as it is written.
    plain = re.sub(r"[零〇一二三四五六七八九十]+(?=[年月日号点时])", lambda one: canvas_dates._digits(one[0]), plain)
    # Days before amounts: 2026-04-15 is no 4 to 15.
    periods, plain = _PERIOD.findall(plain), _PERIOD.sub("D", plain)
    hours = canvas_dates.hours(question)
    stretches, plain = [one[0] for one in canvas_dates._CLOCKS.finditer(plain)], canvas_dates._CLOCKS.sub("H", plain)
    limits, plain = [one.groupdict() for one in _LIMIT.finditer(plain)], _LIMIT.sub("A", plain)
    if max(len(periods), len(limits)) > 1 or len(stretches) > 1 or len(hours) != len(stretches):
        return None
    if not (periods or limits or hours) and not stands(question):
        return None
    if re.search("过了?D", plain):
        return None  # 过了5月 is after it.
    found = list(_WORDS.finditer(plain))
    if _WORDS.sub("", plain).strip("DHA") or any(sum(bool(one[kind]) for one in found) > 1 for kind in ("way", "total", "asking")) or plain.count("N") > 1:
        return None
    if limits and (re.search(rf"(?:{_TOTAL}).*A|谁", plain)):
        return None  # The limit may be meant of a sum.
    limit = span = None
    if limits:
        given = {name: _value(text) for name, text in limits[0].items() if text}
        if "low" in given:
            # 一到五万 may mean either, and 4到15 no amount at all.
            if not re.search(rf"{_COIN}$|[千万亿]", limits[0]["high"]) or re.search("[千万亿]", limits[0]["high"]) and not re.search("[千万亿]", limits[0]["low"]):
                return None
            given = {"at_least": given["low"], "at_most": given["high"]}
        limit = {re.sub("_[ab]$", "", name): value for name, value in given.items()}
        if None in limit.values() or len(limit) == 2 and limit["at_least"] > limit["at_most"]:
            return None
    if periods:
        if not first:
            return None
        try:
            spans = [span for span in canvas_dates.ranges(re.sub("月中(?!旬)", "月中旬", periods[0]), first, last) if span[0] <= last and span[1] >= first]
        except canvas_dates.Unread:
            return None
        if len(spans) != 1:
            return None  # Without a year it is the one year of the books that has these days.
        span, = spans
    return span, limit, hours[0] if hours else None


def _points(marks, given, exact):
    """The amounts a search takes in, on a scale cut at every limit in play: just below, at and just above each.
    `exact`: the limits some payment is of. Where none is, 不到一千 and 一千以下 are the same payments."""
    low = [(Decimal(given[name]), edge) for name, edge in (("over", 1), ("at_least", 0)) if name in given]
    high = [(Decimal(given[name]), edge) for name, edge in (("under", -1), ("at_most", 0)) if name in given]
    return frozenset((mark, edge) for mark in marks for edge in (-1, 0, 1)
                     if (edge or mark in exact) and (mark, edge) >= (CENT, 0) and all((mark, edge) >= one for one in low) and all((mark, edge) <= one for one in high))


def _said(limit):
    words = {"over": "超过", "at_least": "不低于", "under": "不到", "at_most": "不高于"}
    return "金额" + "且".join(f"{words[name]} {value:,f}" for name, value in limit.items())


def _asked(facts, searches):
    """The conditions of the question that searches are held to, and the scale of the amounts."""
    from .canvas_answer import of_documents
    low, high = facts.books or (None, None)
    if not facts.question or not low or of_documents(facts) or not (found := read(facts.question, low, high, {*facts.own, *facts.parties})):
        return [], ()
    (span, limit, ways), asked = found, []
    marks = {*(limit or {}).values()} | {Decimal(one.given[name]) for one in searches for name in _LIMITS if name in one.given}
    if span:
        start, stop = span
        asked.append(Asked("days", f"{start}" if start == stop else f"{start} 至 {stop}", f"when 填 {start} 到 {stop}",
                           frozenset(range(max(start, low).toordinal(), min(stop, high).toordinal() + 1))))
    if limit:
        asked.append(Asked("amount", _said(limit), "，".join(f"{name} 填 {value:f}" for name, value in limit.items()), _points(marks, limit, facts.exact)))
    elif stands(facts.question) and not facts.spoken:
        asked.append(Asked("amount", "所有金额", "不填 over、at_least、under、at_most", _points(marks, {}, facts.exact), True))
    if ways:
        # Hours cut short are the business of canvas_hours. Here is whether there were any, and none beside them.
        asked.append(Asked("hours", "每天 " + canvas_hours.named([ways[0]]), canvas_hours.fill([ways[0]]), ways=tuple(ways), endless=_endless(facts.question)))
    return asked, (marks, next((one.held for one in asked if one.kind == "days"), None), ways and ways[0])


def _held(facts, one, kind, scale):
    """What a search takes in of this kind: all there is, where it has no such condition. `scale`: as `_asked` gives it."""
    marks, wanted, way = scale
    if kind == "amount":
        return _points(marks, one.given, facts.exact)
    if way and one.timed and one.days is not None and wanted and not one.days <= wanted and (nights := canvas_hours._nights(one, way)) <= wanted:
        return nights  # 5月6日 00:00 to 01:00 is the end of the night of the 5th.
    first, last = (day.toordinal() for day in facts.books)
    return frozenset(range(first, last + 1)) if one.days is None else frozenset(day for day in one.days if first <= day <= last)


def _endless(question):
    return any(match["after"] and not match.groups()[9] for match in canvas_dates._CLOCKS.finditer(re.sub(r"\s+", "", canvas_dates._digits(question))))


def _within(one, way, endless):
    """Whether a search looks at no hour beside the stretch."""
    asked = frozenset().union(*canvas_hours._minutes(*way))
    (_, evening), *late = one.parts
    if not endless:
        return evening | frozenset().union(*(found for _, found in late)) <= asked
    # The night after it may stand by itself: 00:00 to 05:00.
    return evening <= asked or min(evening) == 0 and max(evening) < min(asked)


def _monthly(one, ask, held):
    """A table by months has a line for each whole month that is asked for."""
    if ask.kind != "days" or one.given.get("by") != "月份" or not ask.held <= held:
        return False
    return not re.search(r"-\d\d-(?!01)\d\d(?: |$)", ask.words[:11]) and _month_end(ask.words)


def _month_end(words):
    year, month, day = map(int, words[-10:].split("-"))
    return day == monthrange(year, month)[1]


def _look(facts, searches):
    """(the conditions no search keeps to, {position of a search: the kinds it has wrong})"""
    asked, scale = _asked(facts, searches)
    if not asked:
        return [], {}

    def inside(one, ask):
        if ask.kind == "hours":
            return one.timed and any(_within(one, way, ask.endless) for way in ask.ways)
        held = _held(facts, one, ask.kind, scale)
        return held <= ask.held or _monthly(one, ask, held)
    # One payment looked up by its number is no search for those of the question.
    looked = {at: one for at, one in enumerate(searches) if "trade_no" not in one.given}
    wrong = {at: kinds for at, one in looked.items() if (kinds := {ask.kind for ask in asked if not inside(one, ask)})}
    right = [one for at, one in looked.items() if at not in wrong]

    def kept(ask):
        """Whether one search, or several together under no more conditions than it, went through the whole of it."""
        if ask.open and not any({*_LIMITS} & one.given.keys() for one in looked.values()):
            return True
        return any(ask.kind == "hours" or ask.held <= frozenset().union(*(
            _held(facts, other, ask.kind, scale) for other in right if _rest(other, ask.kind) <= _rest(one, ask.kind))) for one in right)
    missing = [ask for ask in asked if not kept(ask)]
    if missing:
        for at, one in looked.items():
            if at not in wrong and (short := {ask.kind for ask in missing if ask.kind != "hours"}):
                wrong[at] = short  # Cut short.
    return missing, wrong


def _rest(one, *kinds):
    return {key: value for key, value in one.holds() if not ("amount" in kinds and key in _LIMITS)}.items()


def short(facts):
    """(the conditions of the question no search keeps to, the searches to take back for it)"""
    if not facts.searches:
        return [], []  # What a free query was limited to is not known here.
    missing, wrong = _look(facts, facts.searches)
    return missing, [facts.searches[at] for at in sorted(wrong)] if missing else []


def search(facts):
    """The program's own search for a question read to its last word, where no search kept to the days and hours it names, or None."""
    if not any(one.kind in ("days", "hours") for one in short(facts)[0]) or not read(facts.question, *facts.books, {*facts.own, *facts.parties})[0]:
        return None
    names = {*facts.own, *facts.parties}
    if re.search("[N谁他她]", _plain(facts.question, names)):
        return None
    (start, stop), limit, ways = read(facts.question, *facts.books, names)
    if ways and len(ways) > 1:
        return None  # 十点 may be of the morning or the evening.
    return {"when": f"{start}至{stop}" if start != stop else f"{start}", **{name: f"{value:f}" for name, value in (limit or {}).items()},
            **({"clock_from": ways[0][0], "clock_to": ways[0][1]} if ways else {}), **({one: "本方"} if (one := side(facts)) else {})}


def whole(facts):
    """Whether the question is read to its last word, and so says by itself what a right search is."""
    return bool(_asked(facts, facts.searches)[0])


def replaced(facts, cut):
    """Whether the model, sent back, kept to every condition of the question, hours searched whole included, and whoever the
    slips in `cut` asked about is still asked about. What days or hours a slip had does not matter."""
    if not facts.searches or canvas_hours.short(facts)[0] or short(facts)[0]:
        return False
    return all(any(_rest(one, "amount") >= _rest(old, "amount") for one in facts.searches) for old in cut)


def dropped(facts):
    """The searches that missed a condition and were followed by the same one with it."""
    missing, wrong = _look(facts, facts.searches)
    asked, scale = _asked(facts, facts.searches)
    if missing or not asked:
        return []
    kinds = [one.kind for one in asked if one.kind != "hours"]

    def same(one, other, kinds):
        return (_rest(one, *kinds) == _rest(other, *kinds) and ("days" in kinds or one.days == other.days)
                and ("hours" in kinds or (one.start, one.stop) == (other.start, other.stop)))
    for at, kind in [(at, kind) for at in range(len(facts.searches)) if at not in wrong for kind in kinds]:
        # 4月1日到4月10日 before 4月1日到4月15日 was a slip. 4月 and 5月 before 4月到5月 are its parts.
        one = facts.searches[at]
        mine = _held(facts, one, kind, scale)
        for other in facts.searches[at + 1:]:
            whole = _held(facts, other, kind, scale)
            parts = [held for part in facts.searches if same(part, other, {kind}) and (held := _held(facts, part, kind, scale)) < whole]
            if mine < whole and same(one, other, {kind}) and frozenset().union(*parts) != whole:
                wrong[at] = {*wrong.get(at, ()), kind}
    return [facts.searches[at] for at, kinds in wrong.items() if any(
        later not in wrong and same(other, facts.searches[at], kinds) for later, other in enumerate(facts.searches) if later > at)]


def told(facts, alone=None):
    """What to say of the conditions no search kept to. `alone`: a search that goes into a file."""
    searches = [alone] if alone else facts.searches
    missing, wrong = _look(facts, searches) if searches else ([], {})
    if wrong and len(wrong) == len(searches):
        nearest = min(wrong.values(), key=len)
        missing = [one for one in missing if one.kind in nearest]
    if missing:
        return f"没有确认按问到的{'、'.join(one.words for one in missing)}查全，以上结果可能不全，或含有不符合的流水。"
    return _added(facts, searches)


def _added(facts, searches):
    """What to say of a limit the question names in no way, where no other search has the payments beyond it."""
    from .canvas_answer import of_documents
    if not facts.question or facts.spoken or facts.pieces or of_documents(facts) or speaks(facts.question, {*facts.own, *facts.parties}):
        return ""
    if canvas_named.first(facts):
        return ""  # All that this person was paid stands first.
    marks = {Decimal(one.given[name]) for one in searches for name in _LIMITS if name in one.given}
    every, found = _points(marks, {}, facts.exact), []

    def wider(other, one):
        return (_rest(other, "amount") <= _rest(one, "amount") and (other.days is None or one.days is not None and one.days <= other.days)
                and (not other.timed or (other.start, other.stop) == (one.start, one.stop)))
    for one in searches:
        limit = {name: Decimal(one.given[name]) for name in _LIMITS if name in one.given}
        if limit and "trade_no" not in one.given and frozenset().union(*(
                _points(marks, other.given, facts.exact) for other in searches if wider(other, one))) != every:
            found.append(_said(limit))
    return f"问题没有说金额，以上有结果只查了{'、'.join(dict.fromkeys(found))}的流水，其他金额的没有列出。" if found else ""
