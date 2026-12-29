"""Read-only evidence tools for two questions about a payment's own words: what does the other party's name stand for,
and which earlier payment does this text speak of.

Both questions are bound to one record of the case; the program rereads the name or the remark there, and the model
never writes one. The tools read what each statement prints itself (`source_ledger_flows`), never what was filled in
from another row, and decide nothing: a name is not an account, and a list says when it isn't whole.

The name's tools show no amount, not in a remark either, and no count of matching payments: what a name stands for
must not be read off sums that happen to agree. Names, numbers and remarks go to the local review model as quoted data
(`shown_text`); `Finding.numbers` and `cited` carry counts and places only.

Nothing in the product calls them yet.
"""
from datetime import date
from decimal import Decimal
import re
import unicodedata
from typing import Mapping, NamedTuple

from . import evidence, shown_text
from .evidence import Finding, Tool, Unavailable
from .evidence_pair import ArgumentError, _fit, _number, _records, _revision

VERSION = "evidence-names-v1"
LIST, PAGE, PAGES = 1_500, 10, 99
NAME_CHARS, REMARK_CHARS = 32, 48
NAME_PROCEDURE, TEXT_PROCEDURE = "name-meaning", "earlier-payment"
_WAY = {"out": "出", "in": "入", None: "方向不明"}
_AMOUNT = re.compile(r"[¥￥$]\s*\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?\s*(?:万元|万|元|块)|(?<![\d.])\d[\d,]*\.\d{1,2}(?![\d.])")
_SERIAL = re.compile(r"[0-9A-Za-z][0-9A-Za-z\-_]{5,}")
_DAY = re.compile(r"(?<!\d)((?:19|20)\d\d)(?:[-/.年](\d{1,2})[-/.月](\d{1,2})日?|(\d\d)(\d\d))(?!\d)|(?<!\d)(\d{1,2})月(\d{1,2})[日号]")
_PART = re.compile(r"第\s*[0-9一二三四五六七八九十]+\s*[期笔次]|(?<![\d./-])\d{1,2}\s*/\s*\d{1,2}(?![\d./-])|尾款|首付|定金|余款")
_BACK = re.compile(r"退(?!休|役|伍)|返还|归还|还款|还借|冲正|撤销|冲回|refund|return|repay|reversal", re.I)


class Entry(NamedTuple):
    """One posting as its own statement prints it."""
    id: str
    book: str      # the statement's own account
    way: str | None
    name: str      # the other party's
    number: str
    amount: Decimal
    currency: str
    time: object   # wall clock
    day_only: bool
    remark: str
    serial: str
    source: tuple | None
    handle: str


def fold(name):
    """A name as it is compared: width and blanks don't matter, nothing else is taken away."""
    return "".join(unicodedata.normalize("NFKC", str(name or "")).split()).casefold()


def _key(number):
    from ... import account_keys

    return account_keys.spelling_key(number) or fold(number)


def _name(text):
    return shown_text.as_data(text, options=shown_text.options(), limit=NAME_CHARS).text if fold(text) else "空"


def _remark(text, *, amounts):
    text = " ".join(str(text or "").split())
    if not text:
        return "无摘要"
    return "摘要" + shown_text.as_data(text if amounts else _AMOUNT.sub("〔金额〕", text), options=shown_text.options(), limit=REMARK_CHARS).text


def _when(entry):
    return entry.time.strftime("%Y-%m-%d") + ("（仅日期）" if entry.day_only else entry.time.strftime(" %H:%M:%S"))


def _paged(head, lines, page, entries, numbers):
    """One page of a list. Its head states how many there are, and the end what this page leaves out."""
    pages = max(1, -(-len(lines) // PAGE))
    shown = lines[(page - 1) * PAGE:page * PAGE]
    text, cut, listed = _fit(f"{head}第{page}页，共{pages}页：", [f"\n{line}" for line in shown] or ["本页没有。"],
                             lambda n: f"\n本页另有{n}条因篇幅未列。" if n else "", LIST)
    cited = tuple(entry.source for entry in entries[(page - 1) * PAGE:page * PAGE][:listed] if entry.source)
    return Finding(text, {**numbers, "listed": min(listed, len(shown)), "pages": pages}, cited, cut)


# ---- what does this name stand for ------------------------------------------------------------------------------

def labelled(holders):
    """{book: (its number for the model, its holder names)} in a fixed order, from (book, holder) pairs."""
    found = {}
    for book, holder in sorted(holders):
        found.setdefault(book, []).extend([holder] if holder else [])
    return {book: (f"账本{at}", names) for at, (book, names) in enumerate(found.items(), 1)}


def name_places(asked, entries, books, page):
    """The books whose holder has the asked name, and the rows that write it as the other party."""
    name = fold(asked.name)
    held = [book for book, (_label, holders) in books.items() if name in map(fold, holders)]
    rows = sorted((entry for entry in entries if fold(entry.name) == name), key=lambda entry: (entry.book != asked.book, entry.book, entry.time, int(entry.id)))
    own = "，".join(f"{books[book][0]}（本方号码{_number(book)}）" for book in held[:PAGE]) or "没有"
    head = (f"户名正好是这个名称的本案账本：{own}{f'，另{len(held) - PAGE}本未列' if len(held) > PAGE else ''}。"
            f"把它写成对方的流水在{len({entry.book for entry in rows})}本账里共{len(rows)}行，本题这本账在前。")
    lines = [f"{entry.handle} {'本题这本账' if entry.book == asked.book else books[entry.book][0]} {_WAY[entry.way]} "
             f"旁边的号码{_number(entry.number) if entry.number else '空'} {_remark(entry.remark, amounts=False)}" for entry in rows]
    return _paged(head, lines, page, rows, {"held": len(held), "rows": len(rows), "books": len({entry.book for entry in rows})})


def _alike(one, other):
    """How a different spelling relates to the asked name, or None. Stated, never judged: they may be two people."""
    if one == other or not one or not other:
        return None
    if "*" in other or "*" in one:
        masked, plain = (other, one) if "*" in other else (one, other)
        pattern = "".join(".+" if part.startswith("*") else re.escape(part) for part in re.findall(r"\*+|[^*]+", masked))
        return "带星号，露出的字相同" if masked.strip("*") and "*" not in plain and re.fullmatch(pattern, plain) else None
    if min(len(one), len(other)) < 2:
        return None
    return "包含所问名称，另有别的字" if one in other else "是所问名称的一部分" if other in one else None


def name_forms(asked, entries, books, page):
    """Other spellings in the case that contain the asked name, are part of it, or mask it."""
    name, seen = fold(asked.name), {}
    for entry in entries:
        if how := _alike(name, fold(entry.name)):
            seen.setdefault((fold(entry.name), how), (entry.name, []))[1].append(f"对方，例{entry.handle}")
    for label, holders in books.values():
        for holder in holders:
            if how := _alike(name, fold(holder)):
                seen.setdefault((fold(holder), how), (holder, []))[1].append(f"{label}的户名")
    lines = [f"{_name(text)} {how}；写作{'、'.join(dict.fromkeys([*places[:1], *(one for one in places if one.endswith('户名'))][:3]))}"
             for (_folded, how), (text, places) in sorted(seen.items())]
    return _paged(f"本案里写法相近的名称{len(lines)}种，只是写法，不说明是同一人。", lines, page, [], {"forms": len(lines)})


def name_numbers(asked, entries, books, page):
    """The numbers printed beside the asked name, and the other names printed beside each of them."""
    name, beside, names = fold(asked.name), {}, {}
    for entry in entries:
        if entry.number:
            names.setdefault(_key(entry.number), {}).setdefault(fold(entry.name), entry)
            if fold(entry.name) == name:
                beside.setdefault(_key(entry.number), entry)
    held = {_key(book): label for book, (label, _holders) in books.items()}
    blank = sum(fold(entry.name) == name and not entry.number for entry in entries)
    lines = []
    for key, entry in sorted(beside.items()):
        others = [_name(other.name) for folded, other in sorted(names[key].items()) if folded != name]
        lines.append(f"{_number(entry.number)} {'是本案' + held[key] + '的本方号码' if key in held else '本案没有它的账本'}；"
                     f"旁边还写过别的名称{len(others)}种{'：' + '、'.join(others[:4]) if others else ''}，例{entry.handle}")
    return _paged(f"这个名称旁边写过{len(beside)}个不同的号码，另有{blank}行没写号码。", lines, page, [entry for _, entry in sorted(beside.items())],
                  {"numbers": len(beside), "blank": blank, "shared": sum(len(names[key]) > 1 for key in beside)})


# ---- which earlier payment does this text speak of ---------------------------------------------------------------

def _between(asked, entries):
    """(earlier rows of the asked book with the same other party, latest first; rows whose order can't be told).

    The same party: the same number where both rows write one, else the same name. A row that writes neither isn't one."""
    def same(entry):
        if asked.number and entry.number:
            return _key(asked.number) == _key(entry.number)
        return bool(fold(asked.name)) and fold(asked.name) == fold(entry.name)

    rows = [entry for entry in entries if entry.id != asked.id and entry.book == asked.book and entry.currency == asked.currency and same(entry)]
    day = lambda entry: entry.time.date()
    untold = [entry for entry in rows if day(entry) == day(asked) and (entry.day_only or asked.day_only or entry.time == asked.time)]
    earlier = [entry for entry in rows if entry not in untold and entry.time < asked.time]
    return sorted(earlier, key=lambda entry: (entry.time, int(entry.id)), reverse=True), untold


def _codes(earlier):
    return {entry.id: f"P{at}" for at, entry in enumerate(earlier, 1)}


def _payment(entry, code):
    return (f"{code} {entry.handle} {_when(entry)} {_WAY[entry.way]}{entry.amount:.2f}{entry.currency} "
            f"流水号{_number(entry.serial) if entry.serial else '空'} {_remark(entry.remark, amounts=True)}")


def earlier_payments(asked, entries, page):
    earlier, untold = _between(asked, entries)
    codes = _codes(earlier)
    return _paged(f"本题这一笔：{_payment(asked, '本笔')}。\n同一本账里与同一对方、同币种、在它之前的收付共{len(earlier)}笔，近的在前"
                  f"{f'；另有{len(untold)}笔同日而先后不定，没有列入' if untold else ''}。", [_payment(entry, codes[entry.id]) for entry in earlier], page, earlier,
                  {"earlier": len(earlier), "untold": len(untold)})


def _days(text, year):
    """The days a remark writes; one without a year is of the asked row's year, or of the year before where it would lie after it."""
    found = []
    for y, m, d, m8, d8, month, day in _DAY.findall(text):
        try:
            found.append((date(int(y), int(m or m8), int(d or d8)), True) if y else (date(year, int(month), int(day)), False))
        except ValueError:
            continue
    return found


def text_marks(asked, entries):
    """What the remark itself states, and which earlier payments bear the same."""
    earlier, _untold = _between(asked, entries)
    codes, text = _codes(earlier), unicodedata.normalize("NFKC", str(asked.remark or ""))
    listed = lambda rows: ("、".join(codes[entry.id] for entry in rows[:PAGE]) + (f"等{len(rows)}笔" if len(rows) > PAGE else "")) if rows else "没有"
    lines, matched, left = [], set(), text
    for whole in dict.fromkeys(match.group() for match in _DAY.finditer(text)):
        [(day, stated)] = _days(whole, asked.time.year) or [(None, False)]
        if day is None:
            continue
        if not stated and day > asked.time.date():
            day = day.replace(year=day.year - 1) if (day.month, day.day) != (2, 29) else day
        left = left.replace(whole, " ")
        rows = [entry for entry in earlier if entry.time.date() == day]
        lines.append(("日期", f"{day.isoformat()}{'' if stated else '（原文没写年份）'}", rows))
    for whole in dict.fromkeys(match.group() for match in _AMOUNT.finditer(left)):
        figure = Decimal(re.sub(r"[^\d.]", "", whole)) * (10_000 if "万" in whole else 1)
        left = left.replace(whole, " ")
        lines.append(("金额", f"{figure:.2f}", [entry for entry in earlier if entry.amount == figure]))
    for whole in dict.fromkeys(match.group() for match in _SERIAL.finditer(left)):
        if any(map(str.isdigit, whole)):
            left = left.replace(whole, " ")
            mark = _key(whole)
            holds = lambda entry: mark in {_key(entry.serial), *map(_key, _SERIAL.findall(unicodedata.normalize("NFKC", entry.remark or "")))}
            own = " （就是对方号码）" if asked.number and mark == _key(asked.number) else ""
            lines.append(("号码", _number(whole) + own, [] if own else [entry for entry in earlier if holds(entry)]))
    said = [f"摘要写的{kind}{shown}：之前同一对方的收付里相符的：{listed(rows)}" for kind, shown, rows in lines]
    for _kind, _shown, rows in lines:
        matched |= {entry.id for entry in rows}
    part, back = _PART.search(text), _BACK.search(text)
    said.append(f"分期或部分付款的字样：{_name(part.group()) if part else '没有'}")
    said.append(f"退回或归还的字样：{_name(back.group()) if back else '没有'}")
    head = f"本题这一笔的{_remark(asked.remark, amounts=True)}。之前同一对方的收付共{len(earlier)}笔。相符只是写法相符。"
    shown_text_, cut, _ = _fit(head, [f"\n{line}。" for line in said], lambda n: f"\n另{n}条未列。" if n else "", LIST)
    cited = tuple(entry.source for entry in (asked, *(entry for entry in earlier if entry.id in matched)) if entry.source)[:PAGE]
    return Finding(shown_text_, {"marks": len(lines), "matched": len(matched), "back": int(bool(back)), "part": int(bool(part))}, cited, cut)


def returned_so_far(asked, entries, payment):
    """What went the other way after one earlier payment and before the asked row. The program adds up."""
    earlier, _untold = _between(asked, entries)
    if not 1 <= payment <= len(earlier):
        raise ArgumentError(f"payment 须是 1 到 {len(earlier)}，即 earlier_payments 里的 P 编号。" if earlier else "之前没有同一对方的收付。")
    chosen = earlier[payment - 1]
    back = [entry for entry in earlier[:payment - 1] if entry.time > chosen.time and {entry.way, chosen.way} == {"in", "out"}]
    mark = _key(chosen.serial) if chosen.serial else None
    named = [entry for entry in back if mark and mark in {_key(entry.serial), *map(_key, _SERIAL.findall(unicodedata.normalize("NFKC", entry.remark or "")))}]
    rest = [entry for entry in back if entry not in named]
    codes, total = _codes(earlier), lambda rows: sum((entry.amount for entry in rows), Decimal(0))
    spoken = lambda rows: f"{len(rows)}笔共{total(rows):.2f}" + (f"（{'、'.join(codes[entry.id] for entry in rows[:PAGE])}{'等' if len(rows) > PAGE else ''}）" if rows else "")
    left = chosen.amount - total(named)
    text = (f"P{payment}金额{chosen.amount:.2f}{chosen.currency}。在它之后、本笔之前反方向的收付：写着它的流水号的{spoken(named)}；没写明是哪一笔的{spoken(rest)}。"
            f"只扣写明的，P{payment}还剩{left:.2f}；本笔金额{asked.amount:.2f}，{'没有超过' if asked.amount <= left else '超过'}剩余。"
            + ("P%d没有流水号，无法认出写明它的退回。" % payment if not mark else "") + ("本笔与它方向相同，不是退回。" if asked.way == chosen.way else ""))
    return Finding(text, {"named": len(named), "unnamed": len(rest), "within": int(asked.amount <= left), "opposite": int({asked.way, chosen.way} == {"in", "out"})},
                   tuple(entry.source for entry in (chosen, *named) if entry.source)[:PAGE], len(back) > 2 * PAGE)


# ---- reading the case --------------------------------------------------------------------------------------------

_COLUMNS = """f.id,f.payer_account,f.payee_account,f.self_account,f.amount,f.currency,f.balance,f.trade_time,f.trade_time_utc,
    f.summary,f.trade_no,f.payer_name,f.payee_name"""
MOST_ROWS = 20_000


def _entries(case_id, where, values):
    from ... import db

    rows = db.q_raw(f"select {_COLUMNS} from source_ledger_flows f where f.case_id=? and {where} order by f.id limit {MOST_ROWS + 1}", [case_id, *values])
    if len(rows) > MOST_ROWS:
        raise Unavailable("outside_limits")
    found = []
    for row, record in zip(rows, _records(case_id, rows, ()), strict=True):
        if record.wall is None or row["amount"] is None:
            continue
        other = {"out": "payee_name", "in": "payer_name"}.get(record.way)
        found.append(Entry(record.id, record.account, record.way, (row[other] if other else "") or "", record.counterpart,
                           abs(Decimal(str(row["amount"]))), record.currency, record.wall, record.day_only, record.summary, record.trade_no or "",
                           record.source, record.handle))
    return found


def _asked(binding):
    """The bound record, read under the bound revision."""
    if not isinstance(binding, Mapping):
        raise Unavailable("binding_invalid")
    case_id, record, revision = binding.get("case_id"), binding.get("record_id"), binding.get("analysis_revision")
    if type(case_id) is not int or not 0 < case_id < 2 ** 63 or not isinstance(revision, str) or not isinstance(record, str) or not re.fullmatch(r"[1-9]\d{0,17}", record):
        raise Unavailable("binding_invalid")
    if _revision(case_id) != revision:
        raise Unavailable("stale")
    found = _entries(case_id, "f.id=?", [int(record)])
    if not found:
        raise Unavailable("stale")
    return found[0]


def _spelled(case_id, columns, fits, scope="", values=()):
    """The spellings a column writes in the case that `fits` accepts: compared in Python, as every tool compares them."""
    from ... import db

    each = " union ".join(f"select f.{column} text from source_ledger_flows f where f.case_id=?{scope}" for column in columns)
    return [row["text"] for row in db.q_raw(f"select distinct text from ({each}) where coalesce(text,'')<>'' order by text", [case_id, *values] * len(columns)) if fits(row["text"])]


def _where(columns, spellings):
    """A condition that one of the columns writes one of the spellings."""
    return (f"f.{column} in ({','.join('?' * len(spellings))})" for column in columns) if spellings else ()


_NAMES, _NUMBERS = ("payer_name", "payee_name"), ("payer_account", "payee_account")


def _of_name(asked, case_id):
    """(the rows that write a name like the asked one for the other party, or a number printed beside it; the case's books)."""
    from ... import db

    first = fold(asked.name)
    if not first:
        raise Unavailable("binding_invalid")
    books = labelled({(row["self_account"], row["self_name"] or "") for row in db.q_raw(
        "select distinct self_account,self_name from source_ledger_flows where case_id=? and coalesce(self_account,'')<>''", [case_id])})
    like = _spelled(case_id, _NAMES, lambda text: fold(text) == first or _alike(first, fold(text)))
    near = _entries(case_id, "(" + " or ".join(_where(_NAMES, like)) + ")", like * 2) if like else []
    keys = {_key(entry.number) for entry in near if fold(entry.name) == first and entry.number}
    numbers = _spelled(case_id, _NUMBERS, lambda text: _key(text) in keys) if keys else []
    more = _entries(case_id, "(" + " or ".join(f"({side} and f.self_account<>f.{column})" for side, column in zip(_where(_NUMBERS, numbers), _NUMBERS)) + ")", numbers * 2) if numbers else []
    return list({entry.id: entry for entry in (*near, *more)}.values()), books


def _of_party(asked, case_id):
    """The rows of the asked row's own book that may be with the same other party (`_between` decides)."""
    scope, values = " and f.self_account=?", (asked.book,)
    names = _spelled(case_id, _NAMES, lambda text: fold(text) == fold(asked.name), scope, values) if fold(asked.name) else []
    numbers = _spelled(case_id, _NUMBERS, lambda text: _key(text) == _key(asked.number), scope, values) if asked.number else []
    either = [*_where(_NAMES, names), *_where(_NUMBERS, numbers)]
    return (_entries(case_id, f"f.self_account=? and ({' or '.join(either)})", [asked.book, *names * 2, *numbers * 2]),) if either else ([],)


def _run(tool, load, *fields):
    def run(binding, target):
        if not isinstance(target, Mapping) or set(target) != set(fields) or any(type(target[name]) is not int or target[name] < 1 for name in fields):
            raise ArgumentError(f"参数须正好是：{'、'.join(fields) or '（不带参数）'}，写从 1 起的整数。")
        # The question's own options, which no shown cell may spell; its uses name no column here: every text is quoted.
        with shown_text.about((), tuple(binding.get("options", ())) if isinstance(binding, Mapping) else ()):
            asked = _asked(binding)
            result = tool(asked, *load(asked, binding["case_id"]), **target)
            if _revision(binding["case_id"]) != binding["analysis_revision"]:
                raise Unavailable("stale")
            return result
    return run


def _schema(*fields):
    return {"type": "object", "additionalProperties": False, "required": list(fields),
            "properties": {name: {"type": "integer", "minimum": 1, "maximum": PAGES if name == "page" else 9999} for name in fields}}


NAME_TOOLS = {
    "name_places": Tool(LIST, _run(name_places, _of_name, "page"), "查所问名称是不是本案某本账的户名，并按页列出把它写成对方的流水：旁边的号码和摘要。不给金额。", _schema("page")),
    "name_forms": Tool(LIST, _run(name_forms, _of_name, "page"), "按页列出本案里与所问名称相近的写法：包含它、是它的一部分、带星号。只列写法，不判断是不是同一人。", _schema("page")),
    "name_numbers": Tool(LIST, _run(name_numbers, _of_name, "page"), "按页列出写在所问名称旁边的号码，以及每个号码旁边还写过哪些别的名称。", _schema("page"))}
TEXT_TOOLS = {
    "earlier_payments": Tool(LIST, _run(earlier_payments, _of_party, "page"), "按页列出本笔之前同一本账与同一对方的收付，编号 P1 起，近的在前：日期、方向、金额、流水号、摘要。", _schema("page")),
    "text_marks": Tool(LIST, _run(text_marks, _of_party), "拆出本笔摘要里写的日期、金额、号码、分期和退还字样，并指出之前哪些收付与之相符。", _schema()),
    "returned_so_far": Tool(LIST, _run(returned_so_far, _of_party, "payment"), "选之前的一笔（P 编号的数字），由程序算它之后已经退回或归还多少、还剩多少。", _schema("payment"))}
