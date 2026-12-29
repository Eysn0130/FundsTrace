"""The person's own words for a time, read by the program. A month without a year is that month of every year the books cover."""
from calendar import monthrange
from datetime import date, timedelta
import re

_NUMERALS = {word: number for number, word in enumerate("零一二三四五六七八九十")}
_WEEKDAY = re.compile(r"(?:周|星期|礼拜)[一二三四五六日天末]")
_POINT = (r"(?:(?P<y>\d{4})(?:年|[-/.](?=\d)))?(?:(?P<m>\d{1,2})(?:月份?|[-/.](?=\d)|$)(?:(?P<d>\d{1,2})[日号]?|(?P<part>[初底末]|上旬|中旬|下旬))?)?")
_PARTS = {"初": (1, 10), "上旬": (1, 10), "中旬": (11, 20), "下旬": (21, 31), "底": (21, 31), "末": (21, 31)}
_QUARTER = re.compile(r"(?:(\d{4})年)?第?([1-4])季度")
_HALF = re.compile(r"(?:(\d{4})年)?([上下])半年")
SAMPLES = "如 三月、2026年3月5日、4月1日到4月15日、5月以后、每周二"
_WEEK = r"(?:周|星期|礼拜)"
_DAYS = "一二三四五六日"
# 周一三五 and 周一、三、五 go on without the word, but only before the end or what is known to follow a day: 周二三笔,
# 周二三十元 and 周五一共 name one day and something else.
_AFTER = (r"(?=$|[的都付收转支花有晚早、,，和与及跟到至各每总共合打汇进出流交往是在我他她本给从向谁哪什查列?？。！!]|上午|下午|中午|凌晨|白天|夜里|深夜"
          r"|来往|多少|几[笔次]|一[共起]|以外|之外|\d{1,2}[点时:])")
MORE = rf"(?:[二三四五六日]|一(?![共起]))+{_AFTER}"
# 上周二 and 第一个周二 are single days.
_WEEKLY = re.compile(rf"(?<![上下本这])(?<![上下本这]个)(?<![第一二三四五六七八九十两几0-9]个)(?:每周(?=周)|每一?个?|每?逢|所有|全部|各个?)?的?{_WEEK}(?:[一二三四五六日](?:{MORE})?|[天末])"
                     rf"(?:(?:[、,，和与及跟]|以及)(?:(?:每个?)?{_WEEK}(?:[一二三四五六日](?:{MORE})?|[天末])|{MORE})|[到至]{_WEEK}?[一二三四五六日天](?![月日号笔千万百个点年次十]))*"
                     rf"(?![一二三四五六七日天](?!共))(?:的?(?:全天|整天|当天|当日))?")
_TO_THE_END = re.compile(r"(?<=[日号月份年])(?:[到至](?:最后一天|最末一天|现在|目前|今天|今日|如今)(?:为止)?|至今(?![年天日]))")


class Unread(Exception):
    pass


def _digits(text):
    """三月十五日 as 3月15日."""
    def number(match):
        word = match[0]
        if "十" not in word:
            return "".join(str(_NUMERALS[c]) for c in word)
        tens, _, ones = word.partition("十")
        return str(_NUMERALS.get(tens, 1) * 10 + _NUMERALS.get(ones, 0))
    return re.sub(r"[零一二三四五六七八九十]+", number, text.replace("〇", "零"))


def _days(year, month, first=1, last=31):
    end = monthrange(year, month)[1]
    if first > end:
        raise ValueError
    return date(year, month, first), date(year, month, min(last, end))


def _point(text, year=None, month=None):
    """(first day, last day) of one written time, in the year given where it names none."""
    if match := _QUARTER.fullmatch(text):
        start = int(match[2]) * 3 - 2
        year = int(match[1] or year)
        return _days(year, start)[0], _days(year, start + 2)[1]
    if match := _HALF.fullmatch(text):
        year = int(match[1] or year)
        return (date(year, 1, 1), date(year, 6, 30)) if match[2] == "上" else (date(year, 7, 1), date(year, 12, 31))
    if month and (match := re.fullmatch(r"(\d{1,2})[日号]?", text)):
        return _days(year, month, int(match[1]), int(match[1]))
    if re.fullmatch(r"\d{4}", text):
        text += "年"
    match = re.fullmatch(_POINT, text)
    # A bare number is no month.
    if not match or not (match["y"] or match["m"]) or text.isdecimal():
        raise ValueError
    year = int(match["y"] or year)
    if not match["m"]:
        return date(year, 1, 1), date(year, 12, 31)
    if match["d"]:
        return _days(year, int(match["m"]), int(match["d"]), int(match["d"]))
    return _days(year, int(match["m"]), *_PARTS.get(match["part"], (1, 31)))


_PERIOD = "凌晨|清晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里|深夜|半夜"
# 一点三千元 and 一点50笔 say an amount and a number after the hour, and no minutes.
_CLOCK = rf"(?:({_PERIOD})的?)?(\d{{1,2}})(?::(\d{{2}})(?::\d{{2}})?|[点时]钟?(?:(半)|(\d{{1,2}})(?![\d.,千百万亿元块笔条个次人家])分?)?)"
_CLOCKS = re.compile(rf"(?:每天|(?P<nightly>每晚)|从)?{_CLOCK}(?P<after>以后|之后|后|起)?(?:(?:到|至|~|～|-|—+)(?P<next>第二天|次日|隔天|翌日)?的?{_CLOCK})?(?P<before>以前|之前|前)?(?:之间|期间|为止|止)?")
_EVENING = ("下午", "傍晚", "晚上", "夜里", "深夜")


def _clock(period, hour, minute, half, minutes):
    hour, minute = int(hour), 30 if half else int(minute or minutes or 0)
    if hour < 12 and (period in _EVENING and not (hour < 5 and period in ("夜里", "深夜")) or period == "中午" and hour < 5):
        hour += 12
    elif hour in (12, 24) and period in ("凌晨", "晚上", "夜里", "深夜", "半夜") or hour == 24:
        hour = 0
    if hour > 23 or minute > 59:
        raise Unread("钟点写得不对，请照 19:00 这样填 clock_from 和 clock_to。")
    return f"{hour:02}:{minute:02}"


def _until(begin, start, stop, following):
    """The second of two clocks. 晚上7点到9点 stays in the evening, 晚上10点到2点 runs past midnight."""
    if not stop[0] and not following and int(start[1]) != 12 and (start[0] == "中午" or start[0] in _EVENING and begin >= "12:00"):
        same = _clock(start[0], *stop[1:])
        if same > begin or int(stop[1]) == 12 and same < "01:00":
            return same
    end = _clock(*stop)
    if (following and end >= begin or int(stop[1]) == 12 and not (stop[0] or following) and begin >= "18:00" or end < begin and not following and stop[0] not in ("凌晨", "半夜") and begin < "18:00"):
        raise Unread("读不出钟点是哪一段，请写成 19:00 到 23:00 这样，跨夜写成 22:00 到次日 02:00。")
    return end


def clocks(text):
    """(the words left for the day, clock from or None, clock to or None)"""
    plain = re.sub(r"\s+", "", _digits(text))
    match = _CLOCKS.search(plain)
    if not match:
        return text, None, None
    start, stop = match.groups()[1:6], match.groups()[8:13]
    if match["nightly"]:
        start = ("晚上" if start[0] is None else start[0], *start[1:])
    rest = plain[:match.start()] + plain[match.end():]
    begin = _clock(*start)
    if begin < "01:00" and (not stop[1] and (match["after"] or match["before"]) or rest and int(start[1]) != 0 and start[0] != "凌晨"):
        # 晚上12点以后 has no end, and the night of 3月5日 at twelve is the 6th.
        raise Unread("半夜十二点前后请写清起止，如 3月6日 00:00 到 05:00。")
    if stop[1]:
        return rest, begin, _until(begin, start, stop, match["next"])
    if match["after"]:
        return rest, begin, "23:59"
    if match["before"]:
        return rest, "00:00", begin
    return rest, begin, begin if start[2] or start[3] or start[4] else begin[:3] + "59"


# 除了晚上10点到1点 and 晚上10点到1点的不算 say which hours not to look at. 不含工资 after them is about something else.
_NOT_THESE = r"除了|除去|除开|去掉|(?<!算)不算|不含|(?<!要)不要|不看|不包括|剔除|排除|扣除"
_NOT_BEFORE = re.compile(rf"(?:{_NOT_THESE}|(?<!在)不在|(?<!是)不是)(?:在|从|每天|每晚)*$")
_NOT_AFTER = re.compile(rf"^(?:这段|时间|时段|期间|的|流水|转账|交易|付款|收款|钱|都)*(?:以外|之外|除外|(?:{_NOT_THESE})(?:在内|了|的)*$)")
_CLAUSE = re.compile(r"[，,。；;？?！!]")


def _one_night(match):
    """3月5日22:00到3月6日1:00 is one night, and is read as 到次日. Two days further apart are no hours of a day."""
    month, day, clock, later, end = match.groups()
    following = int(end) == int(day) + 1 and later in (None, month) or end in ("1", "01") and int(day) >= 28 and later != month
    return f"{month + '月' if month else ''}{day}日{clock}到次日" if following else match[0]


def hours(question):
    """The stretches of the day a question names: for each, the ways it reads as (from, to)."""
    return _stretches(question)[0]


_HOUR = re.compile(rf"{_PERIOD}|午夜|小时|\d{{1,2}}[点时:]")


def one_stretch(question):
    """Whether the question names one stretch and speaks of no other hour or part of the day."""
    found, rest = _stretches(question)
    return len(found) == 1 and not _HOUR.search(rest)


def _stretches(question):
    """(what `hours` gives, the question without them). The stretches of the day a question names from one clock to another, or from or up to one: for each, the ways it
    reads as (from, to). 晚上10点到1点 reads one way, 10点到11点 may be the evening's too. A single 晚上10点 is no stretch:
    whether it means the minute or the hour is not said."""
    plain = re.sub(r"\s+", "", _digits(re.sub("两(?=[点时])", "二", question))).replace("：", ":")
    plain = re.sub(r"(?<=[点时半分钟])(?:多|左右|过(?=[后到至以之]))|[，,、](?=[到至])", "", plain)
    plain = re.sub(rf"(?:(\d{{1,2}})月)?(\d{{1,2}})[日号]((?:{_PERIOD})?的?\d{{1,2}}[:点时][^，,。到至]{{0,5}})[到至](?:(\d{{1,2}})月)?(\d{{1,2}})[日号]", _one_night, plain)
    plain = re.sub(rf"({_CLOCK})[和与跟]({_CLOCK})(?=之间)", r"\1到\7", plain)
    found, rest = [], []
    for clause in _CLAUSE.split(plain):
        at = 0
        for match in _CLOCKS.finditer(clause):
            start, stop = match.groups()[1:6], match.groups()[8:13]
            if not (stop[1] or match["after"] or match["before"]) or _NOT_BEFORE.search(clause[:match.start()]) or _NOT_AFTER.search(clause[match.end():]):
                continue
            bare = start[0] is None and 0 < int(start[1]) <= 12 and start[2] is None
            ways = []
            for period in ("晚上",) if bare and match["nightly"] else (None, "晚上") if bare else (start[0],):
                try:
                    begin = _clock(period, *start[1:])
                    if stop[1]:
                        way = begin, _until(begin, (period, *start[1:]), stop, match["next"])
                    elif begin < "01:00":
                        continue  # 晚上12点以后 has no end.
                    else:
                        way = (begin, "23:59") if match["after"] else ("00:00", begin)
                except Unread:
                    continue
                if way not in ways:
                    ways.append(way)
            if ways:
                rest.append(clause[at:match.start()])
                at = match.end()
            if ways and ways not in found:
                found.append(ways)
        rest.append(clause[at:])
    return found, "，".join(rest)


def today():
    return date.today()


_YEAR = {"今年": 0, "去年": -1}


def years(text, first, last):
    """今年 and 去年 by the computer's date, where the books reach that year: 今年 where they end in it, 去年 where they
    hold it. Anywhere else the words stay, and nobody guesses which year is meant. 到最后一天 is the last day of the books."""
    def written(match):
        year = today().year + _YEAR[match[0]]
        return f"{year}年" if (last.year == year if match[0] == "今年" else first.year <= year <= last.year) else match[0]
    if not first or not last:
        return text
    # 从6月15日到最后一天 ends with the books.
    return re.sub("|".join(_YEAR), written, _TO_THE_END.sub("到{}年{}月{}日".format(*map(int, str(last)[:10].split("-"))), text))


def beyond(question, first, last):
    """What to say where the books do not reach the year such a word names."""
    left = [word for word in _YEAR if first and last and word in years(question, first, last)]
    return "".join(f"{word}按电脑日期是 {today().year + _YEAR[word]} 年，本案流水" + (
        f"只到 {last}。" if last.year < today().year + _YEAR[word] else f"从 {first} 到 {last}。") for word in left)


_ALWAYS = re.compile(r"(?:全部|所有|整个|全|不限)的?(?:时间|期间|日期|时段|时间段)|从(?:开始|头|第一天|最早|最开始)[到至](?:最后(?:一天)?|结束|尾|现在|最近)|(?:一直|有史)以来|一直|历史上?|历来|从来|至今|到现在|到目前为?止?")


def always(text):
    """Whether the words mean the books from end to end: 全部时间, 从开始到最后."""
    return bool(_ALWAYS.fullmatch(re.sub(r"\s+", "", text)))


def weekly(text):
    """(the words left, the days of the week named, 1 to 7, as written), or None where there are none or they cannot be read."""
    plain = re.sub(r"\s+", "", text)
    found = [*_WEEKLY.finditer(plain)]
    if len(found) != 1:
        return None
    match, days = found[0], set()
    rest = plain[:match.start()] + plain[match.end():]
    if _WEEKDAY.search(rest):
        return None
    written = re.sub("每一?个?|每?逢|所有|全部|各个?|周(?=[一二三四五六日天末])|星期|礼拜|的?(?:全天|整天|当天|当日)$|的", "", match[0])
    if any([*run] != sorted(run, key="一二三四五六日".index) or len({*run}) < len(run) for run in re.findall("[一二三四五六日]+", written)):
        return None
    for one in re.finditer(r"([一二三四五六日天末])(?:[到至]([一二三四五六日天]))?", written):
        start, stop = (one[1] or "").replace("天", "日"), (one[2] or "").replace("天", "日")
        if start == "末":
            days |= {6, 7}
        else:
            low = _DAYS.index(start) + 1
            high = _DAYS.index(stop) + 1 if stop else low
            days |= {*range(low, high + 1)} if low <= high else {*range(low, 8), *range(1, high + 1)}
    return rest, frozenset(days), match[0]


def on(days, spans, first, last):
    """Each day of the spans within the books that is one of these days of the week. The night before the books is one, too."""
    start = first - timedelta(1)
    return sorted({day for a, b in spans for at in range((min(b, last) - max(a, start)).days + 1) if (day := max(a, start) + timedelta(at)).isoweekday() in days})


def week_words(days):
    return "每" + "、".join("周" + _DAYS[day - 1] for day in sorted(days))


def ranges(text, first, last):
    """[(first day, last day)] the words mean within books that run from `first` to `last`."""
    plain = re.sub(r"\s+|的?时候|当天|那天|期间|之间|整个|全月", "", _digits(years(text, first, last)))
    if _WEEKDAY.search(re.sub(r"\s", "", text)):
        raise Unread(f"“{text}”是星期或人名，不是日期。是人名就填 payer、payee 或 party。")
    try:
        open_end = re.fullmatch(r"从?(.+?)(?:以后|之后|以来|起|开始)", plain)
        open_start = re.fullmatch(r"(?:截至|截止到?|到)?(.+?)(?:以前|之前|前)", plain)
        # 截至、为止 take the day in, and 月底前 the whole month.
        until = re.fullmatch(r"(?:截至|截止到?|到)([^到至~～—]+?)(?:为止|止)?|([^到至~～—]+?)(?:为止|止)", plain) if not open_start else (
            open_start if re.search(r"[底末]$", open_start[1]) else None)
        plain = re.sub(r"(?:为止|止)$", "", plain)
        pair = re.fullmatch(r"从?(.+?)(?:到|至|~|～|—+|--+)(.+?)", plain) or re.fullmatch(
            r"(\d{4}-\d{1,2}-\d{1,2})-(\d{4}-\d{1,2}-\d{1,2})", plain)
        named = re.search(r"\d{4}(?=年|[-/.])|^\d{4}$", plain)
        found = []
        for year in [None] if named else range(first.year, last.year + 1):
            if open_end:
                start, end = _point(open_end[1], year)
                found.append((end + timedelta(1) if "之后" in plain and start == end else start, max(last, end)))
            elif until:
                end = _point(until[1] or until[2], year)[1]
                found.append((min(first, end), end))
            elif open_start:
                found.append((min(first, _point(open_start[1], year)[0]), _point(open_start[1], year)[0] - timedelta(1)))
            elif pair:
                start = _point(pair[1], year or (int(named[0]) if named else None))
                # 4月1日到15日 and 2025年12月到次年 are told apart by what the second part writes.
                end = _point(pair[2], start[0].year, start[0].month if re.fullmatch(r"\d{1,2}[日号]", pair[2]) else None)
                if end[1] < start[0]:
                    end = _point(pair[2], start[0].year + 1)
                found.append((start[0], end[1]))
            else:
                found.append(_point(re.sub(r"^在|^于", "", plain), year))
        return found
    except (ValueError, TypeError, OverflowError):
        raise Unread(f"读不出“{text}”是哪段时间，请照用户的原话写，{SAMPLES}。钟点填 clock_from 和 clock_to。") from None
