"""What a question names outright, held to by the program whatever the model goes on to search.

A payment's own number is looked up by the program itself, before the model's first look. Where nothing else is asked, that
result is the whole answer, also where there is no such payment. A 周二 who is a party of the case is that person and no day
of the week. A result for the whole case never stands before one for what was named. A list is cut short only where the
question says how many. All of it goes by the question's words and the books, never by the model's plan.
"""
import re
import unicodedata

from . import canvas_dates, canvas_limits

_TOKEN = r"[A-Za-z0-9](?:[A-Za-z0-9_/-]*[A-Za-z0-9])?"
_CALLED = r"(?:(?:银行|交易|业务)?流水(?:编号|单号|号码?)|交易(?:编号|号码?))"
_SAID = re.compile(rf"{_CALLED}(?:是|为)?[:“\"']*\s*(?P<all>{_TOKEN}(?:[”\"']?(?:\s*[、,和与及跟]\s*|\s+)[“\"']?{_TOKEN})*)")
_THIS = re.compile(rf"(?<![A-Za-z0-9_/-])({_TOKEN})[”\"']?\s*(?:的)?[这那该](?:一)?[笔条]")
# 流水 SYN0999 and SYN0999 号交易 are said of a payment as well.
_OF = re.compile(rf"(?:流水|交易)[:“\"']*\s*({_TOKEN})(?![A-Za-z0-9_/-])|(?<![A-Za-z0-9_/-])({_TOKEN})\s*号?的?(?:流水|交易)(?!号|编号)")
_SPLIT = re.compile(rf"({_CALLED}(?:是|为)?[:“\"']*\s*[A-Za-z]{{1,8}})\s+(?=\d{{3}})")  # 流水号 SYN 0106.
_ANY = re.compile(rf"(?<![A-Za-z0-9_/.,-])({_TOKEN})(?![A-Za-z0-9_/-])")
_OTHER = re.compile(r"(?:账号|帐号|账户|帐户|卡号|卡|尾号|手机号?|电话|(?:订单|凭证|发票|支票|票据?)号?码?|合同(?:编?号)?|案号|文书号)(?:是|为)?[:“\"']*\s*$")
# A piece of a number, or a row of numbers, is no payment's own.
_PIECE = re.compile(r"开头|打头|结尾|末尾|尾号|包含|含有?|之间|[之以]后|[之以]前|前后|[到至~—]\s*[A-Za-z]*\d")
_MOVED = "(?:流水|交易|转账|付款|收款|汇款|支出|收入|记录|钱|款)"
# The numbers themselves (N), with what is said of them right there: 流水号 N 和 N 这笔付款. A word for payments anywhere else
# asks of others: N 对方的流水有多少.
_ITSELF = re.compile(rf"(?:{_CALLED}|流水|交易)?(?:是|为)?[:“”\"']*N号?[“”\"']*(?:[、,和与及跟][“”\"']*N号?[“”\"']*)*(?:的?[这那该](?:一)?[笔条]|都|各)?的?(?:{_MOVED}(?![人方多还]))?")
_WHO = "(?:对方|收款[人方]|付款[人方]|付方|收方|双方)"
_PAYMENT = re.compile("|".join((
    "请问|请|帮我|给我|查一?下|查询|查查|查|看一?下|看看|看|找一?下|找|告诉我|我想知道|想知道", _CALLED,
    rf"[这那该](?:一)?[笔条](?:{_MOVED}(?![人方多还]))?|什么(?:交易|流水)|(?:收入|支出|付款|收款)还是(?:收入|支出|付款|收款)|多少(?:钱|款)",
    "谁(?:付|转|打|汇|支付)(?:款|钱|账)?给(?:了)?谁|从谁到谁|谁(?:付|转|打|汇|收)(?:的|了|到)?(?:款|钱)?(?:的)?|(?:付|转|打|汇)给(?:了)?谁|是谁(?:的$|(?![的付转打汇收给]))|(?:付|转|打|汇|收)的?$",
    rf"{_WHO}(?:的?(?:户名|名字|姓名|账号))?(?=是|叫|$|[,、和])",
    "(?:付|转|打|汇|收)了?多少|多少|(?:金额|币种|时间|日期|摘要|备注|用途)(?!的.)|什么时候|什么时间|什么|何时|哪一?天|几点|几号|详情|详细|情况|信息|内容|明细|具体|"
    "原件|原文|原始|文件|材料|位置|哪里|哪儿|第几[行页]|哪一?[个份行页]|怎么[写回]|写|事|存不存在|存在|有没有|是不是|是|有|在|的|了|吗|呢|啊|干|做|为|到账|还是|和|及|与|[,、:;“”\"']")))
_CURRENCY = re.compile("元|块|人民币|美元|港币")

WEEK = "周[一二三四五六日天]"
# 每周二, 所有周二, 5月的周二, 周二那天 and 周一到周五 are days.
_DAY = re.compile(rf"(?<![每上下本这逢日号个按的)）])(?<!所有)(?<![到至])({WEEK})(?![(（]\d|那天|这天|当天|晚|夜|早|上午|下午|中午|凌晨|白天|[到至]周)")
_DATED = re.compile(r"\d[日号]|\d{1,4}[-./]\d{1,2}")
_BY_WEEKDAY = re.compile(r"dayname|dayofweek|isodow|weekday|yearweek|extract\s*\(\s*dow|date_part\s*\(\s*'(?:iso)?dow|\bdow\b|%[aAwu]", re.I)

_NUMERAL = "[0-9一二两三四五六七八九十百]+"
_COUNT = re.compile(
    rf"最(?:大|小|高|低|多|少|早|晚|后|新)|最近(?:的)?(?:{_NUMERAL}|几|那)?(?:[笔次条]|个(?![半月星礼季]))|第{_NUMERAL}[笔次条个]|首[笔次]|头{_NUMERAL}?[笔次条个]|头几|[前后]{_NUMERAL}(?![个天日周月年号点])|前几[笔次条名]|"
    rf"倒数|末[笔次尾]|(?<![有每哪这那同何样到之])(?<![0-9一二两三四五六七八九十百千万]){_NUMERAL}[笔条次](?!以上|以下|性)")
LISTED = 10  # As many as a list has where nobody says how many.
WHOLE = {"by", "order", "limit", "original", "money"}


def _even(question):
    return _SPLIT.sub(r"\1", unicodedata.normalize("NFKC", question).replace("，", ","))


def _dates(question):
    """Without blanks, and with 五月十二日 as 5月12日. 周二 stays as it is."""
    return re.sub(r"[零〇一二三四五六七八九十]+(?=[年月日号])", lambda one: canvas_dates._digits(one[0]), re.sub(r"\s", "", question))


def numbers(question):
    """(the numbers it calls a payment's own, others that are one if the books have them)."""
    plain = _even(question)
    if _PIECE.search(plain):
        return [], []
    said = [one for match in _SAID.finditer(plain) for one in re.findall(_TOKEN, match["all"]) if re.search(r"\d", one)]
    this = [one for shape in (_THIS, _OF) for match in shape.finditer(plain) if (one := next(filter(None, match.groups()))) and re.search("[A-Za-z]", one)
            and re.search(r"\d{3}", one) and not re.search("[-_/]", one) and not _OTHER.search(plain[:match.start()])]
    named = list(dict.fromkeys(one.upper() for one in (*said, *this)))
    rest = [match[1].upper() for match in _ANY.finditer(plain) if not _OTHER.search(plain[:match.start()]) and (
        re.search("[A-Za-z]", match[1]) and re.search(r"\d{3}", match[1]) or re.fullmatch(r"\d{10,}", match[1]))]
    return named, [one for one in dict.fromkeys(rest) if one not in named]


def only(question, named):
    """Whether it asks for nothing but what the payments of these numbers are, read to its last word."""
    plain = re.sub(r"\s+", " ", _even(question)).upper()
    for one in sorted(named, key=len, reverse=True):
        plain = re.sub(rf"(?<![A-Z0-9_/-]){re.escape(one)}(?![A-Z0-9_/-])", "\0", plain)
    plain = re.sub(r"\s+", "", plain).replace("N", "?").replace("\0", "N").strip("?。.!")
    return not _CURRENCY.sub("", _PAYMENT.sub("", _ITSELF.sub("", plain, count=1))).strip("?。.!")


def look(facts, run, held):
    """The program's own search by each number. `held`: which of some numbers a payment has."""
    named, perhaps = numbers(facts.question)
    if not named and not perhaps:
        return
    there = held([*named, *perhaps])
    facts.numbers = [*named, *(one for one in perhaps if one in there)][:5]
    if not facts.numbers:
        return
    facts.only = only(facts.question, facts.numbers)
    original = bool(re.search("原件|原文|原格|原始|怎么写", facts.question))
    for one in facts.numbers:
        run("case_db_summary", {"trade_no": one, **({"original": True} if original and one in there else {})})
        if one not in there:
            # Asked for as a payment's number, it may stand in a summary.
            kept = facts.kept()
            run("case_db_summary", {"summary": one})
            if not facts.searches or facts.searches[-1].given.get("summary") != one or facts.searches[-1].block not in facts.found():
                facts.back(kept)


def of_numbers(facts):
    """[the results for the numbers the question names], or [] where not each of them has one."""
    found = []
    for one in facts.numbers:
        mine = [search.block for search in facts.searches if {key: str(value).upper() for key, value in search.holds()} in (
            {"trade_no": one}, {"summary": one}) and not search.timed and search.days is None]
        if not any(search.block in mine and "trade_no" in search.given for search in facts.searches):
            return []
        found += mine
    return list(dict.fromkeys(found))


def answered(facts):
    return facts.only and bool(of_numbers(facts))


def people(facts, names):
    """{周二: the parties called so}, for a word that may be a day of the week as well. Beside a date, or beside a day no party
    is called by, it is the day."""
    plain = _dates(facts.question)
    asked = {word: sorted(one for one in names if re.search(rf"{word}(?:$|先生|女士|[(（])", one)) for word in dict.fromkeys(_DAY.findall(plain))}
    if _DATED.search(plain) or not all(asked.get(word) for word in re.findall(WEEK, plain)):
        return {}
    return asked


def person(facts):
    """[the conditions of the search for each such person whom nothing was searched by]"""
    asked = []
    for word, called in facts.weekdays.items():
        name = called[0] if len(called) == 1 else word
        if not any(_about(one, word, called) for one in facts.searches):
            spans = canvas_limits._PERIOD.findall(_dates(facts.question))
            asked.append({"party": name, **({"when": spans[0]} if len(spans) == 1 else {})})
    return asked


def _about(one, word, called):
    return any(word in (value := str(one.given.get(key, ""))) or value and value in called for key in ("payer", "payee", "party"))


def reading(facts, given):
    """What a result's title says of such a word, where the question has not the whole name."""
    plain = re.sub(r"\s", "", facts.question)
    said = [f"问话里的“{word}”按本案的“{'、'.join(called[:3])}”查，不是按星期{word[-1]}查" for word, called in facts.weekdays.items()
            if not any(one in plain for one in called) and any(word in (value := str(given.get(key, ""))) or value and value in called for key in ("payer", "payee", "party"))]
    return f"（{'；'.join(said)}）" if said else ""


def by_weekday(facts, sql):
    """Whether a free query took such a person for the day."""
    return bool(facts.weekdays and _BY_WEEKDAY.search(sql))


def rows(question, given):
    """The conditions, with a list as long as any other where the question does not say how many. More is never left out unsaid."""
    if not question or "limit" not in given or given.get("original") or _COUNT.search(re.sub(r"\s", "", _even(question))):
        return given
    return {**given, "limit": max(given["limit"], LISTED)}


def _conditions(one):
    held = {key: value for key, value in one.given.items() if key not in WHOLE and not (key in ("payer", "payee", "party") and value == "本方")}
    return held, one.days is not None, one.timed


def everything(one):
    """Whether it looked at the case as a whole."""
    held, days, timed = _conditions(one)
    return not held and not days and not timed


def named(facts, one):
    """Whether every condition it had is of the question's own words, and it had one."""
    held, days, timed = _conditions(one)
    if not held and not days or timed:
        return False
    plain = re.sub(r"\s", "", facts.question)
    if days:
        spans = [match[0] for match in canvas_limits._PERIOD.finditer(_dates(plain))]
        try:
            found = canvas_dates.ranges(spans[0], *facts.books) if len(spans) == 1 else ()
        except canvas_dates.Unread:
            return False
        low, high = (day.toordinal() for day in facts.books) if all(facts.books) else (0, 0)
        if not found or one.days != frozenset(day for a, b in found for day in range(max(a.toordinal(), low - 1), min(b.toordinal(), high) + 1)):
            return False
    # 周二 names 测试周二, by the end of the name.
    return all(str(value).upper() in plain.upper() or key in ("payer", "payee", "party") and any(value[at:] in plain for at in range(1, len(value) - 1))
               for key, value in held.items() if key in ("payer", "payee", "party", "summary", "trade_no")) and held.keys() <= {
                   "payer", "payee", "party", "summary", "trade_no"}
