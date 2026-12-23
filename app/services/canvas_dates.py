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
SAMPLES = "如 三月、2026年3月5日、4月1日到4月15日、5月以后"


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
_CLOCK = rf"(?:({_PERIOD})的?)?(\d{{1,2}})(?::(\d{{2}})(?::\d{{2}})?|[点时]钟?(?:(半)|(\d{{1,2}})分?)?)"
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


def ranges(text, first, last):
    """[(first day, last day)] the words mean within books that run from `first` to `last`."""
    plain = re.sub(r"\s+|的?时候|当天|那天|期间|之间|整个|全月", "", _digits(text))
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
