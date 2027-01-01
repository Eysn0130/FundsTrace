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
_CLOCKS = re.compile(rf"(?:每天|(?P<nightly>每晚)|从)?{_CLOCK}(?P<after>以后|之后|后|起)?(?:(?:[1一]?直?[到至]|~|～|-|—+)(?P<next>第[二2]天|次日|隔天|翌日)?的?{_CLOCK})?(?P<before>以前|之前|前)?(?:之间|期间|为止|止)?")
_EVENING = ("下午", "傍晚", "晚上", "夜里", "深夜")


def _clock(period, hour, minute, half, minutes):
    hour, minute = int(hour), 30 if half else int(minute or minutes or 0)
    if hour < 12 and (period in _EVENING and not (hour < 5 and period in ("夜里", "深夜")) or period == "中午" and hour < 5 or period == "半夜" and hour > 8):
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


# 周二三十元以上 is Tuesday and thirty: a number goes with its unit. 周一二三千元 may be read more than one way and stays unread.
_DAY_AND_AMOUNT = re.compile(rf"({_WEEK}[一二三四五六日天])(?=[一二两三四五六七八九](?:[十百千万亿][零一二两三四五六七八九十百千万亿]*)?[多几]?(?:元|块|以上|以下|以内))")
_DAY_AND_CLOCK = re.compile(rf"({_WEEK}[一二三四五六日天])(?=[一二两三四五六七八九十]+(?:(?:到|至|~|-|—+)[一二两三四五六七八九十]+)?[点时](?![间候]))")


_BARE_CLOCK = re.compile(r"(?<![\d:：.,月年日号笔点分一二两三四五六七八九十百千万])(\d{1,2}|[一二两三四五六七八九十]{1,3})(到|至|~|-|—+)(?=(?:\d{1,2}|[一二两三四五六七八九十]{1,3})[点时](?![间候]))")


def clocked(text):
    """周二三到五点 is Tuesday from three to five o'clock, and neither Tuesday and Wednesday nor twenty-three o'clock."""
    return _BARE_CLOCK.sub(r"\1点\2", _DAY_AND_CLOCK.sub(r"\1的", _DAY_AND_AMOUNT.sub(r"\1的", text)))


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
    plain = re.sub(r"\s+", "", _digits(re.sub("两(?=[点时])", "二", clocked(question)))).replace("：", ":")
    plain = re.sub(r"(?<=[点时半分钟])(?:多|左右|过(?=[后到至以之]))|[，,、](?=[到至])", "", plain)
    plain = re.sub(rf"(?:(\d{{1,2}})月)?(\d{{1,2}})[日号]((?:{_PERIOD})?的?\d{{1,2}}[:点时][^，,。到至]{{0,5}})[到至](?:(\d{{1,2}})月)?(\d{{1,2}})[日号]", _one_night, plain)
    plain = re.sub(rf"({_CLOCK})[和与跟]({_CLOCK})(?=之间)", r"\1到\7", plain)
    # 晚上十点以后、早上六点以前 is one stretch.
    plain = re.sub(rf"({_CLOCK})(?:以后|之后|后)[、，,]*((?:第[二2]天|次日|隔天|翌日)?的?{_CLOCK})(?=(?:以|之)?前)", r"\1到\7", plain)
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


# 春节, 端午, 七夕, 中秋 and 重阳 of each year from 2010 on, as month and day.
_MOON = {year: line.split() for year, line in enumerate("""0214 0616 0816 0922 1016;0203 0606 0806 0912 1005;0123 0623 0823 0930 1023;0210 0612 0813 0919 1013;0131 0602 0802 0908 1002
0219 0620 0820 0927 1021;0208 0609 0809 0915 1009;0128 0530 0828 1004 1028;0216 0618 0817 0924 1017;0205 0607 0807 0913 1007;0125 0625 0825 1001 1025;0212 0614 0814 0921 1014
0201 0603 0804 0910 1004;0122 0622 0822 0929 1023;0210 0610 0810 0917 1011;0129 0531 0829 1006 1029;0217 0619 0819 0925 1018;0206 0609 0808 0915 1008;0126 0528 0826 1003 1026
0213 0616 0816 0922 1016;0203 0605 0805 0912 1005;0123 0624 0824 1001 1024;0211 0612 0812 0919 1012;0131 0601 0801 0908 1001;0219 0620 0820 0927 1020;0208 0610 0810 0916 1009
0128 0530 0828 1004 1027;0215 0618 0817 0924 1017;0204 0607 0807 0913 1007;0124 0527 0826 1002 1026;0212 0614 0814 0920 1014""".replace("\n", ";").split(";"), 2010)}
_FIXED = {"元旦": "0101", "情人节": "0214", "妇女节": "0308", "劳动节": "0501-0505", "五一": "0501-0505", "儿童节": "0601", "六一": "0601", "国庆": "1001-1007", "双十一": "1111",
          "双11": "1111", "双十二": "1212", "双12": "1212", "平安夜": "1224", "618": "0618", "六一八": "0618", "圣诞": "1225"}
_LUNAR = {"春节": (0, -1, 6), "过年": (0, -1, 6), "除夕": (0, -1, -1), "元宵": (0, 14, 14), "端午": (1, 0, 0), "七夕": (2, 0, 0), "中秋": (3, 0, 0), "重阳": (4, 0, 0)}
_FEAST = "|".join(sorted([*_FIXED, *_LUNAR, "清明"], key=len, reverse=True))
_HOLIDAY = re.compile(rf"(?:(\d{{4}})年的?)?(?:(?<![\u4e00-\u9fff])|(?<=[年在从到至于是他她我方时了和及与跟或的日号月]))(?<!\d)(?P<name>{_FEAST})(?!\d)(?![共起万千百元块笔个次条月日号一二两三四五六七八九十])节?(?:(?:小?长?假期?间?|放假)(?:的?那[几两三]天)?)?(?:期间|当天|当日|那天)?")


def _feast(name, year):
    if name in _FIXED:
        return tuple(date(year, int(one[:2]), int(one[2:])) for one in (_FIXED[name].split("-") * 2)[:2])
    if name == "清明":
        day = int(year % 100 * 0.2422 + 4.81) - year % 100 // 4
        return date(year, 4, day), date(year, 4, day)
    which, first, last = _LUNAR[name]
    if year not in _MOON:
        return None
    day = date(year, int(_MOON[year][which][:2]), int(_MOON[year][which][2:]))
    return day + timedelta(first), day + timedelta(last)


def _days_off(day):
    """The days off around a feast of one day: with the weekend beside it, or three days where it falls on one. On a Tuesday
    or Thursday they are set anew each year, and nothing is said."""
    before, after = {0: (2, 0), 2: (0, 0), 4: (0, 2), 5: (0, 2), 6: (1, 1)}.get(day.weekday(), (None, None))
    return None if before is None else (day - timedelta(before), day + timedelta(after))


def _written(first, last):
    one, other = (f"{day.year}年{day.month}月{day.day}日" for day in (first, last))
    return one if first == last else f"{one}到{other}"


def _months(day, back):
    """The same day that many months before, or the last of a shorter month."""
    year, month = divmod(day.year * 12 + day.month - 1 - back, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


_MANY = r"[0-9]{1,3}|[一二两三四五六七八九十]{1,3}|半"
_RELATIVE = re.compile("|".join((
    rf"(?P<week>上上|上|本|这一?)个?{_WEEK}(?P<day>[一二三四五六日天末](?![月日号年万千百元块笔]))?", r"(?P<month>上上|上|本|这一?)(?:个?月)(?!份?额)份?", r"(?P<season>上上|上|本|这一?)(?:个|一)?季度?(?!节)",
    r"(?P<year>今年|本年度?|去年|上一?年|前年)", r"(?P<at>今天|今日|昨天|昨日|大前天|前天)",
    rf"(?:最近|近|过去)的?(?P<many>{_MANY})(?P<unit>天|日|个?(?:周|星期|礼拜)|个?月|年)(?!前|以前|之前|多|来?[内里]?最)[内里来]?")))
_PARTS_OF_YEAR = re.compile(r"(?P<y>\d{4}年)?的?(?:(?<![周期拜0-9])第?(?P<q>[1-4一二三四])季度|(?<![一-龥])?(?P<h>[上下])半年)")


def _relative(match):
    now, back = today(), {"上上": 2, "上": 1}
    if match["week"]:
        monday = now - timedelta(now.weekday() + 7 * back.get(match["week"], 0))
        if not match["day"]:
            return _written(monday, monday + timedelta(6))
        if match["day"] == "末":
            return _written(monday + timedelta(5), monday + timedelta(6))
        day = monday + timedelta(_DAYS.index(match["day"].replace("天", "日")))
        return _written(day, day)
    if match["month"]:
        month = _months(now.replace(day=1), back.get(match["month"], 0))
        return f"{month.year}年{month.month}月"
    if match["season"]:
        first = _months(now.replace(day=1), (now.month - 1) % 3 + 3 * back.get(match["season"], 0))
        return _written(first, _months(first, -3) - timedelta(1))
    if match["year"]:
        return f"{now.year - {'去年': 1, '上年': 1, '上一年': 1, '前年': 2}.get(match['year'], 0)}年"
    if match["at"]:
        day = now - timedelta({"昨": 1, "前": 2, "大": 3}.get(match["at"][0], 0))
        return _written(day, day)
    unit, many = match["unit"].lstrip("个"), match["many"]
    if many == "半":
        first = _months(now, 6) if unit == "年" else now - timedelta(15 if unit == "月" else 0)
        return _written(first + timedelta(1), now) if unit in "年月" else match[0]
    many = int(_digits(many.replace("两", "二")))
    if not many:
        return match[0]
    first = _months(now, many * (12 if unit == "年" else 1)) if unit in "年月" else now - timedelta(many * (1 if unit in "天日" else 7))
    return _written(first + timedelta(1), now)


def _calendar(text, first=None, last=None):
    """(the text with the words of the calendar written as dates, [(word, dates)]). Counted from the computer's date, whatever the
    books hold. A holiday without a year is that of the one year in which the books have it."""
    found = []

    def put(match, days):
        if days != match[0]:
            found.append((match[0], days))
        return days

    def holiday(match):
        years = [int(match[1])] if match[1] else [year for year in range(first.year, last.year + 1) if (span := _feast(match["name"], year)) and span[0] <= last and span[1] >= first] if first else []
        if not years and first:
            years = [last.year]
        span = _feast(match["name"], years[0]) if len(years) == 1 else None
        if span and re.search("(?:当[天日]|那天)$", match[0]):
            day = span[0] + timedelta(match["name"] in ("春节", "过年"))  # 五一当天 is one day, not the days off.
            span = (day, day)
        elif span and "假" in match[0] and match["name"] in ("清明", "端午", "中秋", "元旦"):
            span = _days_off(span[0])
        return put(match, _written(*span)) if span else match[0]

    def part(match):
        low, high = ((1, 6) if match["h"] == "上" else (7, 12)) if match["h"] else (3 * (at := int(_digits(match["q"]))) - 2, 3 * at)
        return f"{match['y'] or ''}{low}月到{match['y'] or ''}{high}月"
    def between(match):
        ends = [holiday(one) for one in (_HOLIDAY.fullmatch(match["a"]), _HOLIDAY.fullmatch(match["b"])) if one]
        if len(ends) < 2 or not all("年" in one for one in ends):
            return match[0]
        low, high = (tuple(date(*map(int, day)) for day in re.findall(r"(\d+)年(\d+)月(\d+)日", one)) for one in ends)
        start, stop = (low[-1] + timedelta(1) if match["after"] else low[0]), (high[0] - timedelta(1) if match["before"] else high[-1])
        del found[-2:]
        return put(match, _written(start, stop)) if start <= stop else match[0]
    month = r"(?P<m>(?:\d{4}年)?(?:\d{1,2}|[一二三四五六七八九十]{1,2})月)份?"
    text = re.sub(rf"{month}的?(?P<h>[前后上下])半个?月", lambda one: f"{one['m']}1日到{one['m']}15日" if one["h"] in "前上" else f"{one['m']}16日到{one['m']}底", text)
    # 到5月为止 has all before it as well.
    text = re.sub(rf"(?<![月日号年底\d从])[到至]{month}(?P<d>(?:\d{{1,2}}|[一二三四五六七八九十]{{1,3}})[日号]|底)?(?:为止|止)", lambda one: f"截至{one['m']}{one['d'] or ''}", text)
    text = re.sub(rf"(?P<a>(?:\d{{4}}年)?(?:{_FEAST})节?)(?P<after>过后|之后|以后|后)?[到至](?P<b>(?:\d{{4}}年)?(?:{_FEAST})节?)(?:(?P<before>之前|以前|前)|中间|之间|期间)?", between, text)
    text = _RELATIVE.sub(lambda match: put(match, _relative(match)), text)
    text = re.sub(r"(?<=\d年)的(?=\d{1,2}月|[上下]半年|第?[1-4一二三四]季度)|(?<=\d月)的(?=\d{1,2}[日号]|[初底末]|[上中下]旬)", "", text)
    return _HOLIDAY.sub(holiday, _PARTS_OF_YEAR.sub(part, text)), found


def years(text, first, last):
    """The words of the calendar, 今年, 上个月, 最近七天 and 端午节, as dates. 到最后一天 is the last day of the books."""
    if not first or not last:
        return text
    return _calendar(_TO_THE_END.sub("到{}年{}月{}日".format(*map(int, str(last)[:10].split("-"))), text), first, last)[0]


def beyond(question, first, last):
    """Which dates such words were taken for, and whether the books reach them."""
    if not first or not last:
        return ""
    first, last = (date.fromisoformat(str(one)[:10]) for one in (first, last))
    said = []
    for word, days in dict(_calendar(re.sub(r"\s", "", question), first, last)[1]).items():
        spans = ranges(days, first, last)
        low, high = spans[0]
        told = f"{low.year} 年" if days == f"{low.year}年" else f"{low}" if low == high else f"{low} 至 {high}"
        holiday = re.match(_FEAST, re.sub(r"^\d{4}年", "", word))
        out = f"，本案流水只到 {last}" if low > last else f"，本案流水从 {first} 到 {last}" if high < first else ""
        if out or not days == f"{low.year}年":
            said.append(f"“{word}”按 {told} 查{out}。" if holiday else f"{word}按电脑日期是 {told}{out}。")
    return "".join(said)


_ALWAYS = re.compile(r"(?:全部|所有|整个|全|不限)的?(?:时间|期间|日期|时段|时间段)|从(?:开始|头|第一天|最早|最开始)[到至](?:最后(?:一天)?|结束|尾|现在|最近)|(?:一直|有史)以来|一直|历史上?|历来|从来|至今|到现在|到目前为?止?")


def always(text):
    """Whether the words mean the books from end to end: 全部时间, 从开始到最后."""
    return bool(_ALWAYS.fullmatch(re.sub(r"\s+", "", text)))


def weekly(text):
    """(the words left, the days of the week named, 1 to 7, as written), or None where there are none or they cannot be read."""
    plain = clocked(re.sub(r"\s+", "", text))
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


_D = r"[0-9零〇一二三四五六七八九十]{1,3}"
DAY_POINT = rf"(?:(?:[0-9零〇一二三四五六七八九]{{4}}年)?{_D}月{_D}[日号]|\d{{4}}[-./]\d{{1,2}}[-./]\d{{1,2}})"
_JOIN_DAYS = r"(?:以及|或者|和|与|及|或|、|,|，)"
DAY_LIST = re.compile(rf"(?<!\d)(?:{DAY_POINT}|{_D}月{_D})(?:{_JOIN_DAYS}(?:{DAY_POINT}|{_D}[日号]))+(?!\d)")


def listed_days(text):
    """Spell out each calendar day in a list. A year or month can be written only once."""
    year = month = ""
    result = []
    for piece in re.split(_JOIN_DAYS, _digits(text)):
        if re.fullmatch(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}", piece):
            y, m, day = re.split("[-./]", piece)
            year, month = y + "年", m + "月"
        else:
            point = re.fullmatch(r"(\d{4}年)?(\d{1,2}月)?(\d{1,2})[日号]?", piece)
            if not point:
                raise Unread(f"无法核对“{text}”里的全部日期，请逐个写明年月日。")
            year, month, day = point[1] or year, point[2] or month, point[3]
        result.append(f"{year}{month}{day}日")
    return tuple(dict.fromkeys(result))


def ranges(text, first, last):
    """[(first day, last day)] the words mean within books that run from `first` to `last`."""
    written = years(re.sub(r"\s", "", text), first, last)
    if DAY_LIST.fullmatch(written):
        return sorted({span for day in listed_days(written) for span in ranges(day, first, last)})
    plain = re.sub(r"\s+|的?时候|当天|那天|期间|之间|整个|全月", "", _digits(written))
    if _WEEKDAY.search(written):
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
