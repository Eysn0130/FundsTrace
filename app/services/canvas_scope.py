"""Explicit payment predicates in the question, before a tool supplies its own conditions."""

from dataclasses import dataclass
import re
import unicodedata

from . import canvas_asked, canvas_dates


# A quoted value can itself look like a filename, an account, an amount or a condition.
# Read its role before splitting paths. Keep actual filenames for the source reader.
_QUOTE = r'''(?:“[^”\n]*”|"[^"\n]*"|『[^』\n]*』|「[^」\n]*」|‘[^’\n]*’|'[^'\n]*'|《[^》\n]*》)'''
_TITLE = rf"(?:标题|表名|工作表名|页签名)(?:称|字)?(?:写成|写作|写为|改为|设为|用|为|叫做?|是|写)?\s*[：:=]?\s*{_QUOTE}"
_MEMO = r"""(?:摘要|备注|附言|用途)(?:里|中|上)?(?:(?P<negative>不)?(?:包含|含有?|带有?)|(?:写有|写着|为|是)?(?=\s*[：:]?\s*[“"『「‘'《]))"""
_PLAIN = r"""[^，。；,;?!？！“"『「‘'《\n]{1,60}?(?=的(?:本方)?(?:付款|收款|流水|交易|转账|支出|收入)|[，。；,;?!？！]|$)"""
_LITERAL = re.compile(rf"(?P<title>{_TITLE})|{_MEMO}\s*[：:]?\s*(?:(?P<quoted>{_QUOTE})|(?P<plain>{_PLAIN}))")
_HOLDER = re.compile(rf"(?:户名|姓名|名称|付款[人方]|收款[人方]|[转汇付打]?给|来自|收到)[是为:]*{_QUOTE}")
_LEAVE = re.compile(rf"(?:{canvas_asked._EXCLUDE}|非|不是|未包括|未包含|不在|未在|没有在|没在|未显示在|没有显示在)(?:币种(?:为|是)?)?$")
# In 画布外不含美元, 不含 introduces the next condition. It is a suffix
# only at the end of a clause, as in 人民币和美元不算。
_OUTSIDE = re.compile(r"的?(?:之外|以外|除外|外(?=的|[，,。；;？！?!]|$)|(?:不算|不要|不计|不含)(?=在内|[，,。；;？！?!]|$))")
_OPEN = re.compile(r"不限于?|不只(?:看|算|要)?|不要只(?:看|算|要)?|不仅(?:限于?)?")


def literals(question):
    """Return the words outside literal spans, a memo substring and any ambiguity."""
    memos = []
    issue = ""

    def take(match):
        nonlocal issue
        if not match["title"]:
            if match["negative"] or _LEAVE.search(question[:match.start()].rstrip()) or _OUTSIDE.match(question[match.end():]):
                issue = "无法确认要排除的摘要范围，请单独说明摘要条件。"
            memos.append(match["quoted"][1:-1] if match["quoted"] else match["plain"].strip())
        return " " * len(match[0])

    words = _LITERAL.sub(take, question)
    if memos and (len(set(memos)) != 1 or not memos[0].strip() or len(memos[0]) > 60):
        issue = "无法核对完整摘要条件，请指定一段不超过 60 字的摘要。"
    return words, memos[0] if memos else "", issue


COINS = {"人民币": "CNY", "软妹币": "CNY", "RMB": "CNY", "¥": "CNY", "美元": "USD", "美金": "USD",
         "美刀": "USD", "刀": "USD", "US$": "USD", "$": "USD", "港币": "HKD", "港元": "HKD", "港纸": "HKD",
         "HK$": "HKD", "欧元": "EUR", "€": "EUR", "英镑": "GBP", "£": "GBP", "日元": "JPY", "日币": "JPY",
         "澳元": "AUD", "加元": "CAD", "新元": "SGD", "新加坡元": "SGD", "韩元": "KRW", "澳门元": "MOP",
         "卢布": "RUB", "瑞士法郎": "CHF", "新西兰元": "NZD", "泰铢": "THB", "新台币": "TWD"}
COINS.update({code: code for code in set(COINS.values())})
_CODE = r"(?<![A-Za-z0-9_-])(?!(?:xls|pdf|ppt|csv|txt|doc|sql|zip|utc|gmt|tsv|wps|syn)(?![a-z]))[a-z]{3}(?![A-Za-z0-9_-])"
_WORD = "|".join(map(re.escape, sorted((s for s in COINS if not s.isalpha() or not s.isascii()), key=len, reverse=True)))
COIN = re.compile(rf"(?:{_WORD}|{_CODE})", re.I | re.A)
_JOIN = r"(?:以及|或者|和|及|与|或|、|,|/|\+|还有)"
_LIST = re.compile(rf"{COIN.pattern}(?:{_JOIN}{COIN.pattern})*", COIN.flags)
_DRAWING = re.compile(r"(?:当前)?(?:画布|(?<!上)图)(?:上(?!图)|内|中|里|外|以外|之外)|当前画布|(?:已|没有|没|尚未|未)上图|(?<=[在含除])画布")
_MORE = re.compile(r"的?(?:也|都|一起|一并)?(?:算上|算在内|包括在内|包含在内|在内)")
_UNCLEAR = "币种和统计范围需要分别核对，请明确要计入或排除的币种。"
_WHERE = "请明确要查询当前画布内的流水、画布外的流水，还是整个案件。"
# Only a stand-alone direction. No names, comparison, grouping by a party or
# further conditions may be inferred from "付款" inside a longer request.
_PAYMENT = re.compile(r"(?:请|帮我|只|仅|把|将|看|算|查询|列出|本方|全部|所有|的|里|中|逐笔|[，,：:])*+"
                      r"(?P<way>付款|支出|付出|转出|收款|收入|收进|转入)"
                      r"(?:的|中|部分|明细|记录|逐笔|一共|共|有|几笔|多少笔|多少钱|金额|合计|统计|"
                      r"导出|保存|列出|写入|为|成|到|至|excel|xlsx|[，,、：:？！?!。『』「」《》“”‘’\"'])*", re.I)


@dataclass(frozen=True)
class Currency:
    """A single set with one polarity. A missing currency never proves either membership or its complement."""
    codes: tuple
    excluded: bool = False

    def __str__(self):
        return ("不含" if self.excluded else "") + "、".join(self.codes)

    @property
    def spellings(self):
        """Include legacy labels in the predicate only. Group and report the recorded units."""
        return sorted({*self.codes, *(word for word, code in COINS.items() if code in self.codes)})


@dataclass(frozen=True)
class Selection:
    drawing: str = ""
    currency: Currency | None = None
    days: str = ""
    side: str = ""
    separate: str = ""
    issue: str = ""
    exclusions: tuple = ()

    @property
    def codes(self):
        return self.currency.codes if self.currency else ()

    @property
    def export_issue(self):
        return f"各项的{self.separate}条件不同，无法用一组条件导出，请分别指定范围。" if self.separate else ""


def _polarity(text, match):
    """Also return the extent to protect from the independent reader of exclusions."""
    before, after = text[:match.start()], text[match.end():]
    left, right = _LEAVE.search(before), _OUTSIDE.match(after)
    opened = any(word.end() == len(before) for word in _OPEN.finditer(before))
    start = left.start() if left else match.start()
    stop = match.end() + (right.end() if right else 0)
    return bool(left or right), opened, start, stop


def _masked(text, known):
    """Protect endpoint and serial spans without removing them from the subsequent party reader."""
    spans = [match.span() for match in _HOLDER.finditer(text)]
    spans.extend((one.start, one.start + len(one.words)) for one in canvas_asked.accounts(text))
    spans.extend(match.span() for match in canvas_asked._SAID.finditer(text))
    for name, labels in known.items():
        if name in labels and not COIN.fullmatch(name):
            spans.extend(match.span() for match in re.finditer(re.escape(name), text))
    if not spans:
        return text
    mask = list(text)
    for start, stop in spans:
        mask[start:stop] = "*" * (stop - start)
    return "".join(mask)


def read(words, *, memo=False, known=None, exclusions=()):
    """Return the shared selection and the remaining words. Separate questions can have different currencies."""
    rest = re.sub(r"\s+", "", unicodedata.normalize("NFKC", words))
    text = _masked(rest, known or {})

    def remove(start, stop):
        nonlocal text, rest
        text = text[:start] + " " + text[stop:]
        rest = rest[:start] + " " + rest[stop:]

    drawing, currency, separate = "", None, ""
    drawings = list(_DRAWING.finditer(text))
    if drawings:
        if len(drawings) > 1:
            return Selection(issue=_WHERE), text
        mark = drawings[0]
        outside, opened, start, stop = _polarity(text, mark)
        negative = mark[0].endswith("外") or mark[0].startswith(("未", "尚未", "没有", "没"))
        if opened or outside and negative or mark[0].endswith("内") and text[mark.end():].startswith("外"):
            return Selection(issue=_WHERE), text
        drawing = "画布外" if negative or outside else "当前画布"
        remove(start, stop)
    lists = list(_LIST.finditer(text))
    if len(lists) > 1:
        # 人民币转出多少，美元收入多少 is two clauses. Never turn it into one cross product.
        if not all(re.search(r"[收付转支进出]|多少|几笔", text[a.end():b.start()]) for a, b in zip(lists, lists[1:])):
            return Selection(issue=_UNCLEAR), text
        separate = "币种"
    elif lists:
        mark = lists[0]
        exclude, opened, start, stop = _polarity(text, mark)
        if opened:
            return Selection(issue=_UNCLEAR), text
        # Do not accept only the recognisable prefix or suffix of a list.
        if (re.match(rf"{_JOIN}(?:[A-Za-z]+|[一-鿿]{{1,5}}[币元镑铢])", text[stop:])
                or re.search(rf"(?:[A-Za-z]+|[一-鿿]{{1,5}}[币元镑铢]){_JOIN}$", text[:start])):
            return Selection(issue=_UNCLEAR), text
        if not _MORE.match(text[stop:]):
            codes = {COINS.get(word.upper(), word.upper()) for word in COIN.findall(mark[0])}
            currency = Currency(tuple(sorted(codes)), exclude)
            remove(start, stop)
    days = ""
    if period := canvas_dates.DAY_LIST.search(text):
        before, after = text[:period.start()], text[period.end():]
        if (_LEAVE.search(before) or _OUTSIDE.match(after) or re.match("以前|以后|之前|之后|至|到", after)
                or re.search(r"[到至~～—]$", before)):
            return Selection(issue="无法核对这组日期的起止或排除范围，请逐个指定要计入的日期。"), text
        if re.search(r"各|分别|还是|对比|比较", text):
            separate = "日期"
        else:
            if re.search(r"\d+[年月日号]|\d{4}[-./]\d{1,2}[-./]\d{1,2}", before + " " + after):
                return Selection(issue="多组日期无法用同一个范围核对，请分别查询。"), text
            days = period[0]
            remove(*period.span())
    elif len(re.findall(canvas_dates.DAY_POINT, text)) > 1 and re.search(
            rf"{canvas_dates.DAY_POINT}.*?[收付转支？?；;、,和与及或].*?{canvas_dates.DAY_POINT}", text):
        separate = "日期"
    side = ""
    if (drawing or currency or days or memo or exclusions) and (one := _PAYMENT.fullmatch(text.replace(" ", ""))):
        side = "payer" if one["way"] in ("付款", "支出", "付出", "转出") else "payee"
    return Selection(drawing, currency, days, side, separate, exclusions=exclusions), rest


@dataclass(frozen=True)
class Receipt:
    """One complete, individually listed result, bound to the preceding registration."""
    side: str
    selection: Selection
    flows: frozenset


PREVIOUS = "无法核实上一次结果的完整流水范围或笔数，请重新指定查询条件后再查。"
_PAST = r"(?:刚才|刚刚|上一(?:次|问|条|轮|个|步)|上次|(?<![年月日号\d])之前|前面|上面|上述|(?<![元万亿\d])以上)"
_RECORDS = r"(?:付款|转账|流水|交易|收款|支出|收入|记录|款项)"
_COUNT = r"[一二两三四五六七八九十0-9]{1,4}"
_REFERENCE = re.compile(
    rf"{_PAST}的?(?:查到|查询|查[出的]|列出|找到|统计|筛选|给出|[这那]?(?:{_COUNT}|几)?笔|结果|明细|清单|表格|[这那]?些{_RECORDS})"
    rf"|(?:刚才|刚刚|前面|上面|上述|上一问|上一轮)的?{_RECORDS}"
    rf"|(?:^|把|将|只要|只看|仅要)[这那](?:些|几笔|{_COUNT}笔)(?:的?{_RECORDS})?(?:的?明细|逐笔|导出|写入|保存|做成|列出)")
_REPEAT = re.compile(
    rf"(?:请|帮我|仅|只看|只要|只|把|将|导出|列出|显示|查看|查询|查一下|给我|再|用|按)*+"
    rf"(?:{_PAST}(?:的)?(?:查到|查询到?|查出(?:来)?|查|列出|找到|统计|筛选出?|给出)?的?)?"
    rf"(?:这|那)?(?:(?P<count>{_COUNT})笔|(?P<single>笔)|些|几笔)?(?:的)?(?P<way>{_RECORDS})?"
    rf"(?:的|查询|结果|清单|明细|详情|逐笔|记录|呢|列出|列一下|显示|全部|有几笔|是多少|一共|多少|钱|金额|"
    rf"做成|表格?|导出|保存|另存|生成|写入|为|到|至|成|excel|xlsx|[，,？?。！!：:「」『』《》“”‘’\"'])+", re.I)


def previous(words, receipt):
    """None for an independent question. A reference with other conditions needs its own proof."""
    text = re.sub(r"\s+", "", words)
    if not _REFERENCE.search(text):
        return None
    match = _REPEAT.fullmatch(text)
    if not receipt or not match:
        return PREVIOUS
    number = "1" if match["single"] else match["count"]
    if number and int(canvas_dates._digits(number.replace("两", "二"))) != len(receipt.flows):
        return PREVIOUS
    if match["way"] in ("付款", "支出", "收款", "收入") and (
            (match["way"] in ("付款", "支出")) != (receipt.side == "payer")):
        return PREVIOUS
    return ""
