"""Whether the days and amounts a question names were the ones searched, and whether its hours were searched at all.

Held to what the words say for certain: a period with its month or year written out, and a plain limit on the single payment.
What is left out, cut short, too wide or turned round is told to the model once, together with the hours (canvas_hours), and
named in the answer where it stays so.
"""
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal
import re

from . import canvas_dates, canvas_hours

_LIMITS = ("over", "at_least", "under", "at_most")
_UNIT = {"千": 1000, "万": 10_000, "亿": 100_000_000}
_VALUE = r"(?<![\d.,一二两三四五六七八九十百千万亿几数半零])(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?[千万亿]?|[一二两三四五六七八九十百千万零]+)(?:元|块钱?|人民币|美元|美金|港币|港元|欧元)?"
_NOT = r"(?:不|没有?|未)"
# Longest first: 不超过 before 超过.
_BEFORE = [(rf"{_NOT}(?:超过|大于|高于|多于)|至多", "at_most"), (rf"{_NOT}(?:低于|少于|小于)|至少", "at_least"),
           (r"超过|大于|高于|多于", "over"), (r"不到|不足|低于|少于|小于", "under")]
_AFTER = [(r"(?:及|或|含)?以上", "at_least"), (r"(?:及|或|含)?(?:以下|以内)", "at_most")]
# After the limit something must follow that it is the limit of. 他付给周二的超过三万吗 asks about a sum.
_OF = r"(?=(?:之间)?(?:的(?!对方|人|户|公司|账户|单位|商户)|有|付|收|支|转|流水|交易))"
_LIMIT = re.compile("|".join(
    [rf"(?P<between>(?P<low>{_VALUE})(?:到|至|~|～|-|—)(?P<high>{_VALUE})){_OF}",
     rf"(?P<at_least_c>{_VALUE})(?:及|或|含)?以上(?P<at_most_c>{_VALUE[_VALUE.index(')') + 1:]})(?:及|或|含)?以[下内]{_OF}"]
    + [rf"(?:{words})(?P<{name}_a>{_VALUE}){_OF}" for words, name in _BEFORE]
    + [rf"(?P<{name}_b>{_VALUE})(?:{words}){_OF}" for words, name in _AFTER]))
_LOOSE = re.compile(rf"(?:超过|大于|高于|多于|低于|少于|小于|不到|不足|至多|至少){_VALUE}|{_VALUE}(?:及|或|含)?(?:以上|以下|以内)")
# A sum, a balance or somebody's total is no limit on the single payment, and 除了 asks for the rest.
_NO_LIMIT = re.compile(r"总|合计|累计|一共|共计|加起来|余额|平均|每[个人天月年次]|除|不算|不含|不要|不看|不包括|剔除|排除|扣|去掉|其余|其他|其它|剩下")

_MARK = r"(?:\d{4}年(?:\d{1,2}月(?:\d{1,2}[日号])?|[上下]半年|第?[1-4]季度)?|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}月(?:\d{1,2}[日号])?)(?:[上中下]旬)?份?"
_PERIOD = re.compile(rf"从?(?P<one>{_MARK})(?:(?:到|至|~|～|—)(?P<two>{_MARK}|\d{{1,2}}[日号]))?(?P<open>以后|之后|以来|以前|之前|为止|起|前(?!\d))?")
# Words beside a date that make it another one, or no period at all: 去年5月, 每月, 4到5月, 5月底, 5月第一周, 5月前10天.
_OTHER_BEFORE = re.compile(r"(?:[去今明前本上次当]年?|每年?|[\d到至、和\-/.]|截至|截止到?|到)$")
_OTHER_AFTER = re.compile(r"^(?:[初底末中\d/.\-]|的?(?:第|头|上半|下半|前|后|最后|最初|周)|左右|前后|到|至|~|～|—|、(?!\d{1,2}月)\d)")
_ONE_PAYMENT = re.compile(r"[那这]一?笔|流水号|编号|借.*还|后来|然后")
_MORE = re.compile(r"[，,。；;？?！!、]|其中|另外|还有|以及|分别|各|同时|占|相比|对比|比[^例]")


@dataclass(frozen=True)
class Asked:
    """One condition the question names. `held`: what it takes in, days or points on the scale of amounts."""
    kind: str
    words: str
    fill: str
    held: frozenset = frozenset()


def one_ask(question):
    """Whether the question asks one thing, so that all its conditions belong together."""
    plain = re.sub(r"\s+|(?<=\d),(?=\d{3})", "", question)
    # ，分别是什么？ asks for more of the same payments.
    plain = re.sub(r"[，,](?:分别|都|一共|合计|加起来)*(?:是|有|付给|付了|收了)*(?:什么|哪些|哪几笔|谁|多少|几笔)(?:钱|付的|收的)*(?=[，,？?。]|$)", "", plain)
    return not _MORE.search(plain.rstrip("，,。；;？?！!"))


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


def limits(question):
    """[{name of the condition: amount}] for each limit on the single payment, or [] where one cannot be read for certain."""
    plain = re.sub(r"\s+", "", question)
    found = []
    for clause in re.split(r"[，。；;？?！!]|,(?!\d{3})", plain):
        for match in _LIMIT.finditer(clause):
            if _NO_LIMIT.search(clause[:match.start()]) or re.match(r"的?(?:除外|以外|之外|不算|不含|不要|不看)", clause[match.end():]):
                return []
            groups = {name: text for name, text in match.groupdict().items() if text}
            if "between" in groups:
                low, high = groups["low"], groups["high"]
                if unit := re.search(r"[千万亿]", high):  # 一到五万 may mean either.
                    if not re.search(r"[千万亿]", low) and (_value(low) or 0) < _UNIT[unit[0]]:
                        return []
                one = {"at_least": _value(low), "at_most": _value(high)}
            else:
                one = {name[:-2]: _value(text) for name, text in groups.items()}
            if None in one.values() or len(one) == 2 and one["at_least"] > one["at_most"]:
                return []
            found.append(one)
        if _LOOSE.search(_LIMIT.sub("，", clause)):
            return []  # Another limit stands there that cannot be read: 超过一万不到五万, 付给他的超过三万吗.
    return found


def periods(question, first, last):
    """[(words, first day, last day)] of the periods of a question that names its months or years, or [] where one cannot be
    read for certain. Without a year it is the one year of the books that has these days."""
    plain = canvas_dates._digits(re.sub(r"\s+", "", question))
    found = []
    for match in _PERIOD.finditer(plain):
        before, after = plain[:match.start()], plain[match.end():]
        if _OTHER_BEFORE.search(before) and not (found and re.search(r"(?:\d[日号]|月份?|年)[和、]$", before)) or _OTHER_AFTER.search(after) or (
                canvas_dates.not_these(before, after)):
            return []
        try:
            spans = canvas_dates.ranges(match[0], first, last)
        except canvas_dates.Unread:
            return []
        inside = [span for span in spans if span[0] <= last and span[1] >= first]
        if len(inside) > 1:
            return []
        found.append((match[0], *(inside or spans)[0]))
    return found


def _points(marks, given):
    """The amounts a search takes in, on a scale cut at every limit in play: just below, at and just above each."""
    low = [(Decimal(given[name]), edge) for name, edge in (("over", 1), ("at_least", 0)) if name in given]
    high = [(Decimal(given[name]), edge) for name, edge in (("under", -1), ("at_most", 0)) if name in given]
    return frozenset((mark, edge) for mark in marks for edge in (-1, 0, 1)
                     if all((mark, edge) >= one for one in low) and all((mark, edge) <= one for one in high))


def _said(limit):
    words = {"over": "超过", "at_least": "不低于", "under": "不到", "at_most": "不高于"}
    return "金额" + "且".join(f"{words[name]} {value:,f}" for name, value in limit.items())


def _asked(facts, searches):
    """The conditions of the question that searches are held to, and the scale of the amounts."""
    from .canvas_answer import of_documents
    if not facts.question or _ONE_PAYMENT.search(facts.question) or of_documents(facts):
        return [], ()  # The days and amounts of a paper, or of one payment that is pointed at, are no limits.
    plain, found = canvas_dates._digits(re.sub(r"\s+", "", facts.question)), []
    if facts.books and facts.books[0]:
        low, high = facts.books
        for words, start, stop in periods(facts.question, low, high):
            if start == stop and not re.search(rf"{re.escape(words)}(?:那天|当天|当日|这天|的?(?:流水|交易|转账|往来|收支)|有|发生)", plain):
                continue  # 4月7日借的钱还了吗 is not asked of that day.
            found.append(Asked("days", f"{start}" if start == stop else f"{start} 至 {stop}", f"when 填 {start} 到 {stop}",
                               frozenset(range(max(start, low).toordinal(), min(stop, high).toordinal() + 1))))
    named = limits(facts.question)
    marks = {value for one in named for value in one.values()} | {Decimal(one.given[name]) for one in searches for name in _LIMITS if name in one.given}
    found += [Asked("amount", _said(one), "，".join(f"{name} 填 {value:f}" for name, value in one.items()), _points(marks, one)) for one in named]
    # Hours cut short are the business of canvas_hours. Here is only whether there were any.
    found += [Asked("hours", "每天 " + canvas_hours.named([ways[0]]), canvas_hours.fill([ways[0]])) for ways in canvas_dates.hours(facts.question)]
    return found, marks


def _held(one, kind, marks, books):
    """What a search takes in of this kind, or None where it has no such condition."""
    if kind == "hours":
        return frozenset() if one.timed else None
    if kind == "amount":
        return _points(marks, one.given) if any(name in one.given for name in _LIMITS) else None
    return None if one.days is None else frozenset(day for day in one.days if books[0].toordinal() <= day <= books[1].toordinal())


def _look(facts, searches):
    """(the conditions no search keeps to, {position of a search: the kinds it has wrong})"""
    asked, marks = _asked(facts, searches)
    if not asked:
        return [], {}
    kinds, whole, wrong = list(dict.fromkeys(one.kind for one in asked)), one_ask(facts.question), {}
    held = [{kind: _held(one, kind, marks, facts.books) for kind in kinds} for one in searches]
    # A table by months has a line for the month that is asked for.
    monthly = lambda at, ask: ask.kind == "days" and held[at]["days"] is None and searches[at].given.get("by") == "月份" and "月" in facts.question  # noqa: E731
    area = {kind: frozenset().union(*(ask.held for ask in asked if ask.kind == kind)) for kind in kinds}
    inside = lambda at, ask: held[at][ask.kind] is not None and held[at][ask.kind] <= area[ask.kind] and (held[at][ask.kind] & ask.held or not ask.held) or monthly(at, ask)  # noqa: E731
    for at in range(len(searches)):
        for kind in kinds:
            if not any(inside(at, ask) for ask in asked if ask.kind == kind):
                # Asked one thing, every search has all of its conditions. Else another part may be without them.
                if whole or held[at][kind] is not None and (kind == "amount" or any(held[at][kind] & ask.held for ask in asked if ask.kind == kind)):
                    wrong.setdefault(at, set()).add(kind)
    right = [at for at in range(len(searches)) if at not in wrong]

    def kept(ask):
        for at in right:
            if inside(at, ask):
                rest = _rest(searches[at], ask.kind)
                if monthly(at, ask) or ask.held <= frozenset().union(*(
                        held[other][ask.kind] or () for other in right if inside(other, ask) and _rest(searches[other], ask.kind) <= rest)):
                    return True
        return False
    missing = [ask for ask in asked if not kept(ask)]
    for ask in missing:
        for at in right:
            if inside(at, ask) and ask.kind != "hours":
                wrong.setdefault(at, set()).add(ask.kind)  # Cut short.
    return missing, wrong


def _rest(one, *kinds):
    return {key: value for key, value in one.holds() if not ("amount" in kinds and key in _LIMITS)}.items()


def short(facts):
    """(the conditions of the question no search keeps to, the searches to take back for it)"""
    if not facts.searches:
        # What a free query was limited to is not known here.
        return (_asked(facts, [])[0], []) if facts.flows or facts.nothing else ([], [])
    missing, wrong = _look(facts, facts.searches)
    return missing, [facts.searches[at] for at in sorted(wrong)] if missing else []


def righted(facts, cut):
    """The searches whose hours stopped short, with the days and amounts of the question where theirs were wrong."""
    asked, _ = _asked(facts, facts.searches)
    days = frozenset().union(*(one.held for one in asked if one.kind == "days"))
    wrong = {facts.searches[at].block: kinds for at, kinds in _look(facts, facts.searches)[1].items()}
    return [replace(one, given=dict(_rest(one, "amount")) if "amount" in wrong.get(one.block, ()) else one.given,
                    days=days if "days" in wrong.get(one.block, ()) else one.days) for one in cut]


def replaced(facts, cut):
    """Whether the model, sent back, kept to every condition, and what it had asked about before is still asked about."""
    if short(facts)[0] or not facts.searches:
        return False
    return all(any(_rest(one, "amount") >= _rest(old, "amount") for one in facts.searches) for old in cut)


def dropped(facts):
    """The searches that missed a condition and were followed by the same one with it."""
    missing, wrong = _look(facts, facts.searches)
    if missing:
        return []
    _, marks = _asked(facts, facts.searches)
    for at, one in enumerate(facts.searches if one_ask(facts.question) else ()):
        for kind in ("days", "amount"):
            # Asked one thing, 4月1日到4月10日 before 4月1日到4月15日 was a slip.
            mine = _held(one, kind, marks, facts.books)
            if at not in wrong and mine is not None and any((_held(other, kind, marks, facts.books) or frozenset()) > mine for other in facts.searches[at + 1:]):
                wrong[at] = {kind}
    return [facts.searches[at] for at, kinds in wrong.items() if any(
        later not in wrong and _rest(other, *kinds) == _rest(facts.searches[at], *kinds)
        and ("days" in kinds or other.days == facts.searches[at].days)
        and ("hours" in kinds or (other.start, other.stop) == (facts.searches[at].start, facts.searches[at].stop))
        for later, other in enumerate(facts.searches) if later > at)]


def told(facts, alone=None):
    """What to say of the conditions no search kept to. `alone`: a search that goes into a file. Another part may have the rest."""
    if alone:
        missing, wrong = _look(facts, [alone])
        missing = [one for one in missing if one.kind in wrong.get(0, ())]
    else:
        missing, _ = short(facts)
        _, wrong = _look(facts, facts.searches)
        if one_ask(facts.question) and len(wrong) == len(facts.searches) > 0:
            nearest = min(wrong.values(), key=len)
            missing = [one for one in missing if one.kind in nearest]
    return f"没有确认按问到的{'、'.join(one.words for one in missing)}查全，以上结果可能不全，或含有不符合的流水。" if missing else ""
