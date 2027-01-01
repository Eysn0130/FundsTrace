"""Judges a written answer against the synthetic rows alone. Shares nothing with the product's own check of an answer."""
from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import product
import re

SIGNS = {"CNY": "CNY", "人民币": "CNY", "元": "CNY", "¥": "CNY", "￥": "CNY", "USD": "USD", "美元": "USD", "美金": "USD", "$": "USD",
         "HKD": "HKD", "港币": "HKD", "港元": "HKD"}
SIGN = "|".join(re.escape(s) for s in sorted(SIGNS, key=len, reverse=True))
MONEY = re.compile(rf"({SIGN})?\s*(?<![\w.,-])(\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+\.\d\d|\d+)(?![\d,]*\d|[.\w-]*\d)\s*({SIGN})?")


def sums(rows):
    """(payer, payee, currency, sum) of every plain grouping of the rows, with None for a side left open."""
    found = {}
    for r in rows:
        payer, payee = (r["own"], r["peer"]) if r["way"] == "出" else (r["peer"], r["own"])
        keys = (r["own_account"], r["peer"], r["time"][:7], r["summary"])
        for mask in product((True, False), repeat=4):
            key = (r["way"], r["currency"], *(k if on else None for k, on in zip(keys, mask)))
            found.setdefault(key, [payer, payee, r["currency"], Decimal(0)])[3] += Decimal(r["amount"])
        found[id(r)] = [payer, payee, r["currency"], Decimal(r["amount"])]
    return {(payer, payee, currency, amount) for payer, payee, currency, amount in found.values()} | {
        # A sum over one own side and several others is still the own side's.
        (r["own"], None, k[1], v[3]) if k[0] == "出" else (None, r["own"], k[1], v[3])
        for r in rows[:1] for k, v in found.items() if isinstance(k, tuple) and k[3] is None}


def _amounts(text):
    # A limit the question set is no amount of the books.
    text = re.sub(r"金额(?:超过|不到|不低于|不高于)\s*[\d,.]+", " ", text)
    text = re.sub(r"\d{4}\s*[-年]\s*\d{1,2}(?:\s*[-月]\s*\d{1,2}\s*日?)?|\d{1,2}:\d\d(?::\d\d)?|第\s*\d+\s*行|\d{9,}|SYN\d+|[A-Z][A-Z0-9]*\d", " ", text)
    for before, number, after in MONEY.findall(text):
        sign = SIGNS.get(after) or SIGNS.get(before)
        # 元 beside a code: the code says which.
        if SIGNS.get(before) and SIGNS.get(after) and "元" in (before, after):
            sign = SIGNS[before if after == "元" else after]
        if sign or "." in number or "," in number:
            yield Decimal(number.replace(",", "")), sign


def _sides(text, names):
    """Who the line says paid and was paid. Names only, the simplest reading."""
    n = "[“\"「*]*(" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + ")[”\"」*]*"
    if m := re.search(rf"{n}\s*(?:一共|共|总共)?\s*收到(?:了)?\s*(?:来自)?\s*{n}", text):
        return m[2], m[1]
    if m := re.search(rf"{n}[^，。；]{{0,16}}?(?:→|借给|付给|转给|打给|汇给|支付给|转账给|还给|退给|退回给?|给)\s*{n}", text):
        return m[1], m[2]
    if m := re.search(rf"{n}\s*(?:向|给)\s*{n}\s*(?:转|付|汇|打|支付|退|还)", text):
        return m[1], m[2]
    return None


def faults(answer, rows, forbidden=()):
    return legacy_faults(answer, rows, forbidden) + bindings("", answer, rows)


def legacy_faults(answer, rows, forbidden=()):
    """What the answer says that the rows do not."""
    known = sums(rows)
    names = {r["own"] for r in rows} | {r["peer"] for r in rows}
    wrong, heading, head = [], None, []
    for line in answer.splitlines():
        cells = [c.strip(" *`") for c in line.strip().strip("|").split("|")] if line.lstrip().startswith("|") else []
        if cells:
            if any(c in ("付款方", "收款方") for c in cells):
                head = cells
                continue
            if not head or set("".join(cells)) <= set("-: "):
                continue
            row = dict(zip(head, cells))
            pair = tuple((row.get(k) if row.get(k) in names else None) for k in ("付款方", "收款方"))
            code = SIGNS.get(row.get("币种", ""))
            amounts = [(v, s or code) for c in cells for v, s in _amounts(c)]
        else:
            head = []
            listed = re.match(r"\s*(?:[-*+]\s|\d+[.、]\s)", line)
            pair = _sides(line, names)
            if not listed and line.strip():
                heading = pair if re.search(r"[:：]\W*$", line) else None
            pair = pair or (heading if listed else None)
            amounts = list(_amounts(line))
        if pair and all(pair) and re.match(r"没有查到 .* 的流水。$", line):
            # Said to be none, under no further condition: a mistake where the books have one.
            if any(k[:2] == pair for k in known):
                wrong.append(f"有这个方向却说没有 {pair[0]} → {pair[1]}")
            continue
        for value, code in amounts:
            fits = [k for k in known if k[3] == value and (code is None or k[2] == code)]
            if not fits:
                wrong.append(f"没有这个金额 {value} {code or ''}")
            elif pair and not any((pair[0] is None or k[0] in (pair[0], None)) and (pair[1] is None or k[1] in (pair[1], None)) for k in fits):
                wrong.append(f"方向不对 {pair[0]} → {pair[1]} {value} {code or ''}")
        if pair and all(pair) and not amounts and not any(k[:2] == pair for k in known):
            wrong.append(f"没有这个方向 {pair[0]} → {pair[1]}")
    wrong += [f"不该有的话 {text}" for text in forbidden if re.search(text, answer)]
    return wrong


# Keep the historical checks above as an independent floor. In particular a
# missing side in sums() must never be used here as evidence of a named party.
@dataclass(frozen=True)
class _Payment:
    index: int
    own: str
    account: str
    payer: str
    payee: str
    currency: str
    amount: Decimal
    time: str
    summary: str
    serial: str = ""
    file: str = ""
    line: int = 0
    cells: tuple = ()
    internal: bool = False
    mirror: int | None = None

    @property
    def way(self):
        return "出" if self.payer == self.own else "入"

    @property
    def peer(self):
        return self.payee if self.way == "出" else self.payer

    @property
    def kind(self):
        return "内" if self.internal else self.way


def _payments(rows, files):
    # Join the two views of the *input* by the literal fields, not by sorting,
    # a supposed import id, the answer, or the first row sharing an amount.
    sources = defaultdict(list)
    for file, records in files.items():
        for line, raw in enumerate(records, 2):
            key = (raw["本方户名"], raw["交易时间"], raw["付款人名称"], raw["收款人名称"],
                   raw["交易币种"], Decimal(raw["交易金额"]), raw["摘要"])
            sources[key].append((raw["本方账号"], raw["交易流水号"], file, line, tuple(raw.items())))
    for i, row in enumerate(rows):
        if isinstance(row, dict):
            own, account = row["own"], row["own_account"]
            payer, payee = (own, row["peer"]) if row["way"] == "出" else (row["peer"], own)
            when, code, amount, summary = row["time"], row["currency"], Decimal(row["amount"]), row["summary"]
        else:
            own, when, payer, payee, amount = row
            account, code, amount, summary = "", "CNY", Decimal(amount), "往来款"
        places = [p for p in sources[own, when, payer, payee, code, amount, summary] if not account or account == p[0]]
        account, serial, file, line, cells = places[0] if len(places) == 1 else (account, "", "", 0, ())
        yield _Payment(i, own, account, payer, payee, code, amount, when, summary, serial, file, line, cells)


def _total(rows):
    return sum((r.amount for r in rows), Decimal(0))


def _groups(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return [tuple(group) for group in groups.values()]


def _ledger(rows, files):
    """Both ends may own books. They remain distinct from the owner of this row."""
    payments = tuple(_payments(rows, files))
    owners = {r.own for r in payments}
    # The public two-ledger fixture declares isolated opposite-book observations
    # pending, never merged. Only pair unambiguous, timed observations. A single
    # side contributes its whole amount even if the other book isn't selected.
    from datetime import datetime, timedelta

    mirrors = {}
    for group in _groups(payments, lambda r: (r.payer, r.payee, r.currency, r.amount)):
        if len(group) != 2 or {r.way for r in group} != {"入", "出"} or not all(map(_known_clock, group)):
            continue
        a, b = sorted(group, key=lambda r: r.way == "入")
        delta = datetime.fromisoformat(b.time) - datetime.fromisoformat(a.time)
        if timedelta(seconds=-30) <= delta <= timedelta(seconds=120) and a.own != b.own:
            mirrors[a.index], mirrors[b.index] = b.index, a.index
    return tuple(replace(r, internal=r.peer in owners, mirror=mirrors.get(r.index)) for r in payments)


def _candidates(name, rows, currency):
    """Restrict the population before comparing, never to the claimed winner."""
    if name == "follow":
        return [r for r in rows if r.way == "入" and r.currency == "USD"]
    if name == "q17":
        return [r for r in rows if r.payee == "测试周二"]
    if name in {"last", "q16"}:
        return rows
    way = "入" if name in {"largest_in", "q13"} else "出"
    return [r for r in rows if r.way == way and r.currency == currency and (name != "q42" or r.summary == "运费")]


def _known_clock(row):
    # A date or a bare midnight gives no time of day for these books.
    return len(row.time) >= 19 and not re.fullmatch(r"00:00:00(?:\.0+)?", row.time[11:])


def _chronological(rows, earliest):
    """A missing clock on the boundary day cannot break a tie."""
    pick = (min if earliest else max)(rows, key=lambda r: r.time)
    if any(r != pick and r.time[:10] == pick.time[:10] and
           (not _known_clock(r) or not _known_clock(pick) or r.time == pick.time) for r in rows):
        return ()
    return (pick,)


@dataclass(frozen=True)
class _Hours:
    start: str
    end: str

    def __call__(self, row):
        time = row.time[11:16]
        return _known_clock(row) and (self.start <= time <= self.end if self.start <= self.end
                                      else time >= self.start or time <= self.end)

    def minutes(self):
        def minute(text):
            return int(text[:2]) * 60 + int(text[3:])

        start, end = minute(self.start), minute(self.end)
        return {i % 1440 for i in range(start, end + 1 + (1440 if start > end else 0))}


# Only the restrictions in the public questions. Amounts, counts, leaders and
# individual winners are computed below from the supplied rows on every call.
_FILTERS = {
    "peer": lambda r: r.peer == "合成乙商贸",
    "most": lambda r: r.way == "出",
    "month": lambda r: r.time.startswith("2026-03") and r.way == "出",
    "february": lambda r: r.time.startswith("2026-02") and r.way == "出" and r.currency == "CNY",
    "dollar": lambda r: r.currency == "USD",
    "summary": lambda r: r.summary == "运费",
    "above": lambda r: r.amount > 10000,
    "evening": _Hours("19:00", "23:59"),
    "freight": lambda r: r.payee == "合成丙物流",
    "number": lambda r: r.serial == "SYN0009",
    "q02": lambda r: r.way == "入",
    "q03": lambda r: r.way == "出",
    "q04": lambda r: r.payer == "测试远山贸易",
    "q05": lambda r: r.payee == "测试远山物流" and r.summary == "运费",
    "q06": lambda r: r.payee == "测试远山贸易" and "退" in r.summary,
    "q08": lambda r: r.way == "出" and r.summary == "借款",
    "q09": lambda r: r.peer == "测试海港代理" and r.currency == "USD",
    "q10": lambda r: r.currency == "HKD",
    "q11": lambda r: r.payer == "测试海港代理",
    "q12": lambda r: r.peer == "测试吴三",
    "q18": lambda r: r.way == "入" and r.time.startswith("2026-05"),
    "q19": lambda r: r.way == "出" and r.time.startswith("2026-06") and r.currency == "CNY",
    "q20": lambda r: r.way == "出" and r.currency == "CNY",
    "q21": lambda r: "2026-04-01" <= r.time[:10] <= "2026-04-15",
    "q22": _Hours("22:00", "01:00"),
    "q23": lambda r: r.time.startswith("2026-05-04"),
    "q29": lambda r: r.serial == "SYN0106",
    "q30": lambda r: r.serial == "SYN0119",
    "q32": lambda r: r.summary == "材料款" and r.way == "出",
    "q33": lambda r: r.summary == "租金" and r.way == "入",
    "q34": lambda r: r.way == "入" and r.amount > 30000,
    "q35": lambda r: r.amount < 1000,
    "q39": lambda r: r.account == "6210000000000012",
    "q40": lambda r: r.way == "出",
    "q41": lambda r: r.way == "出" and r.currency in ("USD", "CNY"),
    "m1": lambda r: r.payee == "合成丙物流",
    "m2": lambda r: r.payee == "合成戊咨询",
    "m8": lambda r: r.payer == "合成乙商贸",
    "m11": lambda r: r.time.startswith("2026-03") and r.way == "入",
    "m12": lambda r: r.payee == "合成乙商贸",
    "n1": lambda r: "3万元" in r.summary,
    "n2": lambda r: "收到合成丁还款" in r.summary,
    "n3": lambda r: r.way == "出",
    "p1": lambda r: r.payer == "青样本建材" and r.payee == "林合成",
    "p2": lambda r: r.payer == "丁测试" and r.payee == "林合成",
    "p4": lambda r: r.payer == "林合成" and r.payee == "周测试",
    "p6": lambda r: r.payer == "周测试" and r.payee == "丙测试商行",
}


def _goals(name, rows, question):
    """Each goal needs one local witness over exactly these source rows."""
    if name in {"total", "peer", "dollar", "q01", "q09", "q10", "q12", "q39"}:
        for group in _groups(rows, lambda r: (r.way, r.currency)):
            yield group, "amount direction" + (" currency" if len({r.currency for r in rows}) > 1 else "")
    elif name in {"count", "q38"}:
        yield rows, "count"
        for group in _groups(rows, lambda r: r.way):
            yield group, "count direction"
    elif name in {"summary", "q05", "q32"}:
        yield rows, "count"
        yield rows, "amount"
    elif name in {"q11", "q18", "q41"}:
        for group in _groups(rows, lambda r: r.currency):
            yield group, "amount currency"
    elif name in {"month", "february", "q04", "q19", "q33", "m1", "m2", "m8", "m11", "m12", "n3",
                  "p1", "p2", "p4", "p6"}:
        yield rows, "amount"
    elif name in {"q08", "q40"}:
        for group in _groups(rows, lambda r: (r.payee, r.currency)):
            yield group, "amount peer" + (" currency" if name == "q40" else "")
    elif name in {"payer_most", "payee_most", "most", "q02", "q03", "q20", "h4", "h5", "h6", "h7", "h8"}:
        # The public ranking questions all ask at least for the CNY winner.
        # Extra currencies, if reported, are checked against their own competition.
        pool = [r for r in rows if r.currency == "CNY"]
        role = "payer" if name in {"payer_most", "q02", "h7", "h8"} else "payee"
        groups = _groups(pool, lambda r: r.time[:7] if name == "q20" else getattr(r, role))
        if groups:
            need = "month" if name == "q20" else "peer" if name in {"most", "q02", "q03"} else "party leader"
            yield max(groups, key=_total), "amount " + need
    elif name in {"largest", "original", "largest_in", "q13", "q14", "q15", "q42"}:
        pool = _candidates(name, rows, "CNY")
        need = {"original": "file line", "q15": "peer", "q42": "peer file"}.get(name, "peer day")
        if pool:
            yield ((min if name == "q15" else max)(pool, key=lambda r: r.amount),), "amount " + need
    elif name in {"last", "follow", "q16", "q17"}:
        pool = _candidates(name, rows, None)
        if pool:
            yield _chronological(pool, name == "q16"), {"last": "day summary", "follow": "file detail",
                                                         "q16": "amount day summary", "q17": "amount day"}[name]
    elif name in {"loan", "q07", "q28", "m5", "m6", "m7"}:
        payer = "测试周二" if name in {"q07", "q28"} else "合成丁"
        for row in rows:
            if row.payer == payer and row.summary == "还款":
                yield (row,), "amount summary" if name == "q28" else "amount day"
    elif name in {"above", "evening", "freight", "q21", "q22", "q34", "q35"}:
        if name == "freight":
            yield rows, "amount"
        if name == "q35":
            yield rows, "count"
        for row in rows:
            yield (row,), "amount item"
    elif name in {"number", "q06", "q23", "q29", "q30", "n1", "n2"}:
        need = {"number": "currency file summary", "q06": "summary", "q23": "summary",
                "q29": "currency peer", "q30": "file line", "n1": "peer", "n2": "pair"}
        yield rows, "amount " + need[name]
    elif name in {"h1", "h2", "h3", "t5", "t6"} or name.startswith("s") and name[1:].isdigit():
        for side in ("payer", "payee"):
            group = tuple(r for r in rows if question.startswith(getattr(r, side)))
            yield group, "amount direction party"
            yield group, "count direction party"
    elif name.startswith("t") and name[1:].isdigit():
        yield tuple(r for r in rows if question.startswith(r.payer) and r.payee in question), "amount pair"


@dataclass(frozen=True)
class _Claim:
    payer: str = ""
    payee: str = ""
    party: str = ""
    currency: str = ""
    amount: Decimal | None = None
    count: int | None = None
    date: str = ""
    clock: str = ""
    summary: str = ""
    account: str = ""
    serial: str = ""
    file: str = ""
    line: int = 0
    peers: int | None = None
    accounts: int | None = None
    kind: str = ""
    pending: bool | None = None
    listed: bool = False
    original: bool = False
    leader: str = ""
    competition: str = ""
    extreme: str = ""
    total: bool = False

    def shows(self, field):
        if field == "direction":
            return bool(self.payer or self.payee)
        if field == "pair":
            return bool(self.payer and self.payee)
        if field == "party":
            return any(who and who != "本方" for who in (self.payer, self.payee, self.party))
        if field == "day":
            return len(self.date) == 10
        if field == "month":
            return bool(self.date)
        if field == "item":
            # A singleton subtotal still does not identify an itemized row.
            return bool(self.serial or self.line or self.clock or self.shows("day"))
        if field == "detail":
            return bool(self.serial or self.line or self.clock or self.shows("day") or self.shows("party")
                        or self.summary or self.shows("direction") and self.amount is not None)
        if field == "leader":
            return bool(self.leader and not self.competition)
        return getattr(self, field) not in (None, "", 0)

    def proves(self, target, need):
        # The named holder alone is no answer to "who paid them?".
        return all((target[0].peer in (self.payer, self.payee, self.party) if field == "peer" else self.shows(field))
                   for field in need.split())

    def describe(self):
        return " ".join(f"{key}={value}" for key, value in vars(self).items()
                        if value or key in ("amount", "count") and value is not None)

    def accepts(self, r):
        return (self.payer in ("", r.payer) or self.payer == "本方" and r.kind != "入") and (
            self.payee in ("", r.payee) or self.payee == "本方" and r.kind != "出") and (
            self.party in ("", r.payer, r.payee) and r.time.startswith(self.date)
            and self.kind in ("", r.kind) and (self.pending is None or self.pending == (r.mirror is not None))
            and (not self.clock or _known_clock(r) and r.time[11:].startswith(self.clock))
            and all(not getattr(self, k) or getattr(self, k) == getattr(r, k)
                    for k in ("currency", "account", "summary", "serial", "file", "line")))


# Read the fields that are printed together. Link destinations, row numbers,
# dates, quoted remarks, serials and list positions cannot supply a payment.
_DATE = re.compile(r"(?<!\d)(?:(\d{4})[-/年])?(\d{1,2})(?:[-/月](\d{1,2})日?|月|(?<=\d)(?!\d))")
_CLOCK = re.compile(r"(?<!\d)(\d{1,2}):(\d\d)(?::(\d\d))?")
_LINE = re.compile(r"(?:第\s*(\d+)\s*行|(?:原行号?|行号?)\s*[:=]?\s*(\d+))")
_SERIAL = re.compile(r"SYN\d+", re.I)
_ACCOUNT = re.compile(r"(?<!\d)\d{12,}(?!\d)")
_COUNT = re.compile(r"(\d+)\s*(?:笔|条(?:流水|记录)?)")
_CODE = rf"(?:{SIGN}|RMB|EUR|欧元)"
_FIGURE = re.compile(rf"({_CODE})?\s*(?<![\d.])([+-]?\d+(?:\.\d+)?)(?![\d.]|[%万亿])\s*({_CODE})?", re.I)
_CELL_MONEY = re.compile(rf"({_CODE})?\s*([+]?\d+(?:\.\d+)?)\s*({_CODE})?", re.I)
_OUT = r"付出(?:去)?|支出|支付|转出(?:去)?|汇出|流出|出账|付款(?![方人])|借出|花(?:出|了)|出(?!现)"
_IN = r"收进(?:来)?|收入|收到|转入|转进(?:来)?|汇入|流入|进账|入账|收款(?![方人])|入|进"
_WAY = re.compile(rf"({_OUT})|({_IN})")
_LEADS = re.compile(r"最多|最高|排名?第[一1]|居首|首位")
_TOTAL = re.compile(r"共|一共|总计|总额|合计|累计|总共|加起来")
_NONE = re.compile(r"没有|未查到|未发现|未找到|没查到|无此|未给|未向|未曾|未见")


def _clean(text):
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[\[?[\^Rr]?\d+\]?\]|【[Rr]?\d+】|~~.*?~~|__", "", text)
    text = text.translate(str.maketrans("，：；（）｜", ",:;()|", "*`"))
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    text = re.sub(r"\s*([年月日])\s*(?=\d)", r"\1", text)
    return re.sub(r"\s+", " ", text).strip()


def _unit(code):
    code = code.upper() if code else ""
    return SIGNS.get(code, {"RMB": "CNY", "欧元": "EUR"}.get(code, code))


def _date_in(text):
    text = re.sub(r"([一二三四五六七八九十])月(?!\.csv)", lambda m: str(" 一二三四五六七八九十".index(m[1])) + "月", text)
    match = re.search(r"(?<!\d)(?:(?:\d{4})[-/年]\d{1,2}(?:[-/月]\d{1,2}日?|月)?|\d{1,2}月(?:\d{1,2}日?)?)(?!\d)", text)
    if not match:
        return ""
    year, month, day = _DATE.fullmatch(match[0]).groups()
    return f"{year or '2026'}-{int(month):02}" + (f"-{int(day):02}" if day else "")


def _fields(text, rows):
    if (len(_LINE.findall(text)) > 1 or text.lower().count(".csv") > 1
            or len(_SERIAL.findall(text)) > 1 or len(_ACCOUNT.findall(text)) > 1):
        raise ValueError("ambiguous source")
    clock = _CLOCK.search(text)
    serial, line, account = _SERIAL.search(text), _LINE.search(text), _ACCOUNT.search(text)
    file = next((r.file for r in rows if r.file and re.search(r"(?<![a-zA-Z0-9_.])" + re.escape(r.file)
                                                             + r"(?![a-zA-Z0-9_.])", text)), "")
    if not file and ".csv" in text and any(r.file for r in rows):
        file = "?"
    return _Claim(date=_date_in(text), clock=clock[0].zfill(8 if clock and clock[3] else 5) if clock else "",
                  serial=serial[0].upper() if serial and any(r.serial for r in rows) else "",
                  account=account[0] if account else "", file=file,
                  line=int(line[1] or line[2]) if line and any(r.line for r in rows) else 0)


def _figures(text):
    text = re.sub(r"(?:\d{4}[-/年]\d{1,2}(?:[-/月]\d{1,2}日?)?|\d{1,2}月(?:\d{1,2}日?)?)"
                  r"|第\s*\d+\s*[名笔]|金额(?:不低于|不高于|超过|不到|等于)\s*[\d.]+|\d+\s*(?:对|个(?:对方|账户))", " ", text)
    for token in (_CLOCK, _LINE, _ACCOUNT, _SERIAL, _COUNT):
        text = token.sub(" ", text)
    for match in _FIGURE.finditer(text):
        before, number, after = match.groups()
        if (re.search(r"(?:[−﹣－负負]|(?<!\w)-)\s*$", text[:match.start()])
                or re.match(r"\s*(?:[十百千万亿萬億角分‰％%]|倍)", text[match.end():])):
            raise ValueError("monetary sign or scale")
        code = _unit(before or after)
        if before and after and after != "元" and _unit(before) != _unit(after):
            code = "?"
        yield Decimal(number), code


def _amount_cell(value):
    """A payment table gives a magnitude in the named currency's base units.

    Match the whole cell. Even a correct sequence of digits cannot certify
    a negation, a ratio, a replacement unit or a second amount.
    """
    match = _CELL_MONEY.fullmatch(value.strip())
    if not match:
        raise ValueError("table amount")
    before, number, after = match.groups()
    if before and after and _unit(before) != _unit(after):
        raise ValueError("currency")
    return Decimal(number), _unit(before or after)


def _position(cell, fields):
    """One live original and one line. Another line cannot borrow its citation."""
    # The synthetic folder upload labels its outer container 目录原件.zip.
    # Match that exact name, never an arbitrary prefix or trailing citation.
    if not fields.file or not fields.line or not re.fullmatch(
            rf"(?:原件[: ]*)?(?:目录原件\.zip\s*·\s*)?{re.escape(fields.file)}\s*[,，:·]?\s*{_LINE.pattern}", cell):
        raise ValueError("original position")


def fee_labels(answer, pages):
    """Only the labelled prices in the public itemized fee sheet."""
    labels = r"(设备押金|运费|费用合计)\s*[:|为是]?\s*(?:人民币|CNY)?\s*([\d.]+)"
    prices = {k: Decimal(v) for k, v in re.findall(labels, _clean("\n".join(pages)))}
    shown = re.findall(labels, _clean(answer))
    if not {"设备押金", "费用合计"} <= {k for k, _ in shown}:
        return ["Unverified fee labels"]
    return [f"Unverified fee {k}" for k, v in shown if not re.fullmatch(r"\d+(?:\.\d+)?", v)
            or prices.get(k) != Decimal(v)]


def _people(rows):
    names = {side for r in rows for side in (r.payer, r.payee)}
    aliases = {name: name for name in names}
    for name in sorted(names):
        for short in (name.removeprefix("测试"), name.removeprefix("合成"), name[:3]):
            if len(short) >= 2 and sum(short in one for one in names) == 1:
                aliases[short] = name
    own = {r.own for r in rows}
    aliases["本方"] = "本方"
    if len(own) == 1:
        aliases["他"] = "本方"
    return aliases, re.compile("|".join(map(re.escape, sorted(aliases, key=lambda s: (-len(s), s)))))


def _saying(text, people, subject=""):
    """Resolve verbs relative to their subject. A peer paying is money in."""
    aliases, pattern = people
    names = list(pattern.finditer(text))
    who = [aliases[m[0]] for m in names]
    way = _WAY.search(text)
    if len(who) >= 2:
        between = text[names[0].end():names[1].start()]
        if re.search(r"收到|收自|收取|←|来自|从", between):
            return _Claim(payer=who[1], payee=who[0])
        if re.search(r"→|->|给|向|付|汇|转|还|退|借", between):
            return _Claim(payer=who[0], payee=who[1])
    if who:
        before, after = text[:names[0].start()], text[names[0].end():]
        if re.search(r"付给|转给|给|向|借给|退给", before):
            return _Claim(payer=subject or "本方", payee=who[0])
        if re.search(r"收到|来自|收自|从", before) or re.match(r"\s*(?:打来|转来|还给|退给|归还)", after):
            return _Claim(payer=who[0], payee=subject or "本方")
    if way:
        actor = who[0] if who and names[0].start() < way.start() else subject or "本方"
        return _Claim(payer=actor) if way[1] else _Claim(payee=actor)
    return _Claim(party=who[0] if len(who) == 1 and who[0] != "本方" else "")


_HEADERS = {
    "付款人": "付款方", "付款人名称": "付款方", "支付方": "付款方", "转出方": "付款方",
    "收款人": "收款方", "收款人名称": "收款方", "接收方": "收款方", "转入方": "收款方",
    "交易币种": "币种", "货币": "币种", "交易金额": "金额", "总额": "合计", "合计金额": "合计",
    "交易笔数": "笔数", "总笔数": "笔数", "数量": "笔数", "交易时间": "时间", "日期": "时间",
    "流水号": "交易流水号", "对方户名": "对方", "对手方": "对方", "收付方向": "方向", "名次": "排名",
}


def _parties(cells, aliases):
    """An aggregate side is a cardinality, not a missing name or a named peer."""
    fields = {}
    for column, side in (("付款方", "payer"), ("收款方", "payee"), ("对方", "party")):
        if column not in cells:
            continue
        label = cells[column].strip(" “”。")
        if peers := re.fullmatch(r"(\d+)\s*个对方", label):
            fields["peers"] = int(peers[1])
            if side != "party":
                fields["kind"] = "入" if side == "payer" else "出"
            continue
        if accounts := re.fullmatch(r"(.+?)\s*\((\d+)\s*个账户\)", label):
            label, fields["accounts"] = accounts[1], int(accounts[2])
        if label not in aliases:
            raise ValueError("party")
        fields[side] = aliases[label]
    return fields


def _table_claims(cells, rows, people):
    if "付出时间" in cells and "收进时间" in cells:
        legs = []
        amount, code = _amount_cell(cells.get("金额", ""))
        unit = _unit(cells.get("币种"))
        if amount is None or code and unit and code != unit:
            raise ValueError("return amount or currency")
        for side in ("付出", "收进"):
            pair = _saying(cells.get(side, ""), people)
            fields = _fields(cells[side + "时间"] + " " + cells.get(side + "的流水号和原件位置", ""), rows)
            if not pair.shows("pair"):
                raise ValueError("return sides")
            legs.append(replace(fields, payer=pair.payer, payee=pair.payee, amount=amount, currency=code or unit))
        if not any(legs[0].accepts(a) and legs[1].accepts(b) and a.amount == amount for a, b in _returns(rows)):
            raise ValueError("return pair")
        yield from legs
        return
    # Do not borrow a missing cell from the free-text memo or from a link target.
    fields = _fields(" ".join(cells.get(k, "") for k in (
        "时间", "月份", "本方账号", "交易流水号", "原件位置", "文件", "行号")), rows)
    aliases, _ = people
    parties = _parties(cells, aliases)
    unit = _unit(cells.get("币种"))
    summary = cells.get("摘要", "")
    pending = summary.endswith("(待核)") if summary else None
    if "摘要" in cells and not summary.removesuffix("(待核)"):
        raise ValueError("missing summary")
    if "币种" in cells and not unit:
        raise ValueError("missing currency")
    if "时间" in cells and (not fields.date or not re.fullmatch(
            r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}日?(?: \d{1,2}:\d\d(?::\d\d)?)?", cells["时间"])):
        raise ValueError("table time")
    if any(r.serial for r in rows):
        if "交易流水号" in cells and not _SERIAL.fullmatch(cells["交易流水号"]):
            raise ValueError("table serial")
        if "原件位置" in cells:
            _position(cells["原件位置"].strip(), fields)
    base = replace(fields, **parties, currency=unit, summary=summary.removesuffix("(待核)"),
                   pending=pending, listed="时间" in cells and "交易流水号" in cells)
    if "行号" in cells and cells["行号"].isdigit():
        base = replace(base, line=int(cells["行号"]))
    if "方向" in cells:
        way = _saying(cells["方向"], people)
        if not way.shows("direction"):
            raise ValueError("direction")
        if way.payer and base.payer and base.payer not in {r.own for r in rows}:
            raise ValueError("payer and direction")
        if way.payee and base.payee and base.payee not in {r.own for r in rows}:
            raise ValueError("payee and direction")
        base = replace(base, payer=base.payer or way.payer, payee=base.payee or way.payee)
    if cells.get("排名") in ("1", "第一", "第1名"):
        base = replace(base, leader="payer" if base.payer else "payee")
    if "笔数" in cells:
        count = re.fullmatch(r"(\d+)\s*笔?", cells["笔数"])
        if not count:
            raise ValueError("count")
        base = replace(base, count=int(count[1]), total=True)
    if "金额" in cells or "合计" in cells:
        amount, code = _amount_cell(cells.get("金额") or cells.get("合计", ""))
        if code and unit and code != unit:
            raise ValueError("currency")
        yield replace(base, amount=amount, currency=code or unit, total=base.total or "合计" in cells)
    elif base.count is not None:
        yield base
    # Also read pivot tables, e.g. 币种 | 付出 | 收进 or 方向 | CNY | USD.
    for label, value in cells.items():
        if label in {"付款方", "收款方", "对方", "币种", "笔数", "金额", "合计", "方向", "排名"}:
            continue
        way = _WAY.search(label)
        code = re.search(_CODE, label, re.I)
        if not (way or code or "笔数" in label) or value in ("", "-", "—"):
            continue
        claim = replace(base, payer="本方" if way and way[1] else base.payer,
                        payee="本方" if way and way[2] else base.payee, total=True)
        count = _COUNT.search(value)
        if count or "笔数" in label:
            yield replace(claim, count=int(count[1] if count else value))
        if "笔数" not in label:
            number, sign = _amount_cell(value)
            units = {c for c in (sign, unit, _unit(code[0]) if code else "") if c}
            if len(units) > 1:
                raise ValueError("currency")
            yield replace(claim, amount=number, currency=next(iter(units), ""))


def _rank(text, people):
    if not _LEADS.search(text) or re.search(r"最多的(?:月份|摘要)|最多的?一笔|不能确定", text):
        return
    aliases, pattern = people
    names = [aliases[m[0]] for m in pattern.finditer(text) if aliases[m[0]] != "本方"]
    if not names:
        return
    role = "payee" if re.search(r"收|进账|转入", text.split("最多")[0]) else "payer"
    pool = "own" if "本方中" in text else "peer" if re.search(r"对方中|收本方钱|付给本方钱", text) else ""
    return _Claim(**{role: names[0]}, leader=role, competition=pool, total=True)


def _prose(text, rows, people, heading=None):
    # A question about identity leaves it unresolved. It neither negates a
    # reported amount nor licenses an affirmative or negative identification.
    text = re.sub(r"(?:是不是|(?:无法|不能|尚未)(?:确认|确定|证明|认定)(?:是|为))(?=\s*同一笔)", "是否", text)
    if re.search(r"并非|并不|不是|不等于\s*[\d￥$]|不应为|实际为零|否认", text) and re.search(r"\d", text):
        raise ValueError("negated claim")
    if re.search(r"(?:是|并非|确定为|确认为|属于)\s*同一笔|"
                 r"(?:已经?|确已)(?:全部|完全)?(?:还清|付清|结清|到账|结算)|从来没(?:有)?还[过款]", text):
        raise ValueError("unsupported payment identity or settlement")
    aliases, pattern = people
    # A rank and its first figure stay together even if decorations or a comma
    # separate them. A different number later in the answer never repairs it.
    rank = _rank(text, people)
    if rank:
        fact = re.split(r"其他金额|另有|另见|其次|备注|参考|其余", text)[0]
        parties = [m for m in pattern.finditer(fact) if aliases[m[0]] != "本方"]
        if len(parties) > 1:
            fact = fact[:parties[1].start()]
        amount, code = next(_figures(fact), (None, ""))
        count = _COUNT.search(fact)
        yield replace(rank, amount=amount, currency=code, count=int(count[1]) if count else None)
        return
    # A raw source readback is one row even when the cells contain punctuation.
    if "原格:" in text:
        position, _, data = text.partition("原格:")
        fields = _fields(position, rows)
        _position(position.strip(), fields)
        [source] = [r for r in rows if fields.accepts(r)]
        raw = dict(source.cells)
        raw["交易流水号"] = source.serial
        cells = {"原件位置": position}
        for item in data.split(";"):
            label, sep, value = item.partition("=")
            key = label.strip()
            if not sep or key not in raw or _clean(raw.pop(key)) != value.strip():
                raise ValueError("original field")
            cells[_HEADERS.get(key, key)] = value.strip()
        if "金额" not in cells:
            raise ValueError("missing original amount")
        for claim in _table_claims(cells, rows, people):
            yield replace(claim, listed=False, original=True)
        return
    if _NONE.search(text) or "没有确认查全" in text:
        return
    text = re.sub(r"^\s*(?:[-+•]\s+|\d+[.、]\s+)", "", text)
    if re.search(r"同额往返|一出一[进入]|一[进入]一出", text):
        others = {aliases[m[0]] for m in pattern.finditer(text)} & {r.peer for r in rows}
        figures = list(_figures(text))
        if len(others) == len(figures) == 1:
            peer, (amount, code) = next(iter(others)), figures[0]
            yield _Claim(payer="本方", payee=peer, amount=amount, currency=code)
            yield _Claim(payer=peer, payee="本方", amount=amount, currency=code)
            return
    participant = rf"(?:(?:{pattern.pattern})(?:\s*\(\d+\s*个账户\))?|\d+\s*个对方)"
    if pair := re.fullmatch(rf"({participant})\s+付给\s+({participant})\s+({_CODE})\s*([\d.]+)\s*\((\d+)\s*笔\)", text):
        sides = _parties({"付款方": pair[1], "收款方": pair[2]}, aliases)
        yield _Claim(**sides, currency=_unit(pair[3]), amount=Decimal(pair[4]), count=int(pair[5]), total=True)
        return
    prefix = re.match(rf"^({_CODE})\s*[: ]?\s*(?={_OUT}|{_IN})", text, re.I)
    default = _unit(prefix[1]) if prefix else ""
    subject = ""
    if subject_name := pattern.match(text):
        if re.match(rf"\s*(?:一?共\s*\d+\s*笔|:|{_OUT}|{_IN})", text[subject_name.end():]):
            subject = aliases[subject_name[0]]
    # Split only at changes of subject or direction. "共 3 笔，合计…"
    # and "合成乙，CNY …" must not lose their subjects.
    split = rf"[,(:、]\s*(?:其中\s*)?(?=本方账户之间互转|(?:本方\s*)?(?:{_OUT}|{_IN})|(?:{pattern.pattern})\s*又?(?:给|向|付|收|→|转))"
    parts = re.split(split, text)
    if len(parts) > 1 and _date_in(parts[0]) and not list(_figures(parts[0])) and not _COUNT.search(parts[0]):
        parts[:2] = [" ".join(parts[:2])]
    if len(parts) == 1:
        parts = re.split(rf"(?<=[笔元\d])\s*(?=(?:{_OUT}|{_IN})\s*[:\d共])", text)
    for part in parts:
        fields = _fields(part, rows)
        side = _saying(part, people, subject)
        if heading and not side.shows("direction"):
            side = heading
        summary = next((s for s in sorted({r.summary for r in rows if r.summary}, key=lambda s: (-len(s), s)) if s in part), "")
        extreme = re.search(r"最多的月份|最大|最小|最早|最晚|最后|最近", part)
        # A bare scalar can answer a scalar question. It still has no party,
        # direction or rank and cannot prove any of those fields.
        scalar = re.fullmatch(rf"\s*(?:{_CODE})?\s*\d+(?:\.\d+)?\s*(?:{_CODE})?\s*", part, re.I)
        claim = replace(fields, payer=side.payer, payee=side.payee, party=side.party, summary=summary,
                        extreme=extreme[0] if extreme else "",
                        total=bool(_TOTAL.search(part) or scalar and not heading))
        if part.startswith("本方账户之间互转"):
            claim = replace(claim, kind="内")
        elif not subject and part.startswith(("付出", "收入")) and (side.payer or side.payee) == "本方":
            claim = replace(claim, kind="出" if side.payer else "入")
        figures = list(_figures(part))
        if extreme and (unit := re.match(rf"({_CODE})\s*金额", part)) and any(
                code and code != _unit(unit[1]) for _, code in figures):
            raise ValueError("extreme currency")
        quantities = _COUNT.findall(re.sub(r"第\s*\d+\s*笔", "", part))
        local = re.findall(r"\(\s*(\d+)\s*笔\s*\)", part)
        if quantities and (not local or len(quantities) > len(local)):
            code = default
            if len(figures) == 1 and not local:
                code = figures[0][1] or code
            yield replace(claim, count=int(quantities[0]), currency=code, total=True)
        for at, (number, code) in enumerate(figures):
            count = int(local[at]) if len(local) == len(figures) else None
            yield replace(claim, amount=number, currency=code or default, count=count)
        if not figures and re.match(r"(?:无法|不能|未能|尚不能)(?:确认|确定|认定|证明).*合同", part):
            continue  # The contract qualification is checked separately from ledger claims.
        if not figures and (fields.serial or fields.file and fields.line or fields.date and summary
                            or side.shows("pair") and not quantities and re.search(r"付给|转给|汇给|打给|→", part)):
            yield claim


_STALE = re.compile(r"没有重新查账|上(?:一问|一次|轮|次)(?:查到的)?结果|不能当作查账结果|以上不是查账结果|"
                    r"已过期|旧案|其他案件|已失效|没有确认查全|这一问没有查完|以上结果不全")


_SPAN = re.compile(r"\(本案本方账户\s*(\d+)\s*个,\s*流水\s*(\d{4}-\d\d-\d\d)\s*至\s*(\d{4}-\d\d-\d\d)\)")
_EMPTY = "没有查到符合条件的流水:"
_HEADING = re.compile(r"^(?:时间:|(?:本案)?本方账户(?:;|$)|账户:|每天\s*\d{1,2}:|付款方:|收款方:|(?:交易)?流水号:|"
                      r"往来涉及:|币种:|摘要含“|本案全部往来$)")
_WINDOW = re.compile(r"每天\s*(\d{1,2}:\d\d)\s*(?:至|到|[-~])\s*(次日)?\s*(\d{1,2}:\d\d)")
_LIMITS = {"等于": Decimal.__eq__, "超过": Decimal.__gt__, "不到": Decimal.__lt__,
           "不低于": Decimal.__ge__, "不高于": Decimal.__le__}


def _conditions(title, rows, aliases, reverse=False, any_summary=False):
    """Interpret only explicit report conditions. Never infer a filter from an answer amount."""
    view = rows
    for part in map(str.strip, title.split(";")):
        if part in ("本案全部往来", "本案本方账户", "本方账户"):
            continue
        if who := re.fullmatch(r"(付款方|收款方|往来涉及|账户):\s*(.+)", part):
            role = {"付款方": "payer", "收款方": "payee"}.get(who[1], "party")
            if reverse:
                role = {"payer": "payee", "payee": "payer"}.get(role, role)
            value = who[2]
            if _ACCOUNT.fullmatch(value):
                view = tuple(r for r in view if r.account == value and (role == "party" or getattr(r, role) == r.own))
            else:
                side = _Claim(**{role: aliases.get(value, value)})
                view = tuple(r for r in view if side.accepts(r))
        elif serial := re.fullmatch(r"(?:交易)?流水号:\s*(\S+)", part):
            view = tuple(r for r in view if r.serial == serial[1].upper())
        elif unit := re.fullmatch(r"币种:\s*(\S+)", part):
            codes = unit[1].split("、")
            if len(codes) > 1 and (not all(re.fullmatch("[A-Z]{3}", code) for code in codes)
                                   or len(codes) != len(set(codes))):
                raise ValueError("currency list")
            view = tuple(r for r in view if r.currency in {_unit(code) for code in codes})
        elif summary := re.fullmatch(r"摘要含“([^”]+)”", part):
            if not any_summary:
                view = tuple(r for r in view if summary[1] in r.summary)
        elif limit := re.fullmatch(r"金额(不高于|不低于|等于|超过|不到)\s*(\d+(?:\.\d+)?)", part):
            value = Decimal(limit[2])
            view = tuple(r for r in view if _LIMITS[limit[1]](r.amount, value))
        elif days := re.fullmatch(r"时间:\s*(\d{4}-\d\d(?:-\d\d)?)(?:\s*至\s*(\d{4}-\d\d-\d\d))?", part):
            start, end = days.groups()
            view = tuple(r for r in view if start <= r.time[:len(start)] <= (end or start))
        elif hours := _WINDOW.fullmatch(part):
            a, b = hours[1].zfill(5), hours[3].zfill(5)
            if any(t[:2] > "23" or t[3:] > "59" for t in (a, b)) or hours[2] and a <= b:
                raise ValueError("clock range")
            view = tuple(filter(_Hours(a, b), view))
        else:
            raise ValueError("report condition")
    return view


def _sections(answer, rows, aliases):
    """A caption describes the full book and the conditions for just one result."""
    title, lines = "", []
    for line in answer.splitlines():
        text = _clean(line)
        if "不能当作对问话的回答" in text or "其他部分" in text and "不是查账结果" in text:
            break
        if _STALE.search(text) and not text.startswith(">"):
            raise ValueError("stale or incomplete scope")
        if text.startswith(">") or "|" in text or "原格:" in text:
            lines.append(text)
            continue
        span = _SPAN.search(text)
        if span or _HEADING.match(text) or text.startswith(_EMPTY):
            if title or lines:
                yield title, lines
            if span:
                dates = [r.time[:10] for r in rows]
                if (int(span[1]), span[2], span[3]) != (len({r.account for r in rows if r.account}), min(dates), max(dates)):
                    raise ValueError("book account count or dates")
                if suffix := text[span.end():]:
                    reading = re.fullmatch(r"\(问话里的“([^”]+)”按本案的“([^”]+)”查,不是按星期.查\)", suffix)
                    if not reading or aliases.get(reading[1]) != reading[2] or reading[1] not in text[:span.start()]:
                        raise ValueError("caption participant")
                text = text[:span.start()].strip()
            title, lines = text, []
        elif text.startswith(("合同 SYN", "流水里 ", "- 资料《", "资料《")):
            # Document comparisons have their own source or pair.
            if title or lines:
                yield title, lines
            title, lines = "", [text]
        else:
            lines.append(text)
    if title or lines:
        yield title, lines


_INSIDE = re.compile(r",\s*其中\s*(\d+)\s*笔\s*(\w{3})\s*([\d.]+)\s*是本方账户之间互转")
_GROUPS = re.compile(r"其中\s*(\d+)\s*组待核,\s*暂按原样分别计[。]?")
_SPLIT = re.compile(r"(?:(付出|收进)中\s*([A-Z]{3})\s*)?"
                    r"(?:已确认\s*(\d+)\s*笔\s*([A-Z]{3})?\s*([\d.]+)\s*,\s*)?"
                    r"待认定\s*(\d+)\s*笔\s*([A-Z]{3})?\s*([\d.]+)(?:,其余已确认)?")
_LISTING = re.compile(r"以上按(各币种金额从大到小|各币种金额从小到大|时间从早到晚|时间从晚到早)"
                      r"列出\s*(\d+)\s*笔,\s*另有\s*(\d+)\s*笔未列。?")
_REPEAT = re.compile(r"(?:有\s*(\d+)\s*笔流水|流水\s*((?:SYN\d+、?)+))\s*在上面不止一项结果里列出,"
                     r"每笔都还是同一笔流水。(?:各项合计分别计算,不要相加。)?")


def _disclosures(text, pool, people):
    """Verify subsets before removing their numbers from the enclosing total."""
    if not any(word in text for word in ("组待核", "已确认", "待认定", "是本方账户之间互转")):
        return text
    if inside := _INSIDE.search(text):
        own = [r for r in pool if r.internal and r.currency == inside[2]]
        if not own or len(own) != int(inside[1]) or _total(own) != Decimal(inside[3]):
            raise ValueError("internal transfer subtotal")
        text = text[:inside.start()] + text[inside.end():]
    # In the sentence-only caller there may be no report caption.
    first = text.partition("。")[0]
    subject = _saying(first, people)
    if subject.shows("pair") and "共" in first:
        pool = tuple(r for r in pool if subject.accepts(r))
    ids = {r.index for r in pool}
    open_rows = [r for r in pool if r.mirror in ids and r.way == "入"]
    if groups := _GROUPS.search(text):
        if int(groups[1]) != len(open_rows):
            raise ValueError("pending group count")
        text = text[:groups.start()] + text[groups.end():]

    def check(match):
        direction, code, count, confirmed_code, amount, pending, pending_code, value = match.groups()
        units = {c for c in (code, confirmed_code, pending_code) if c}
        if not units and "本方账户之间互转合计" in text:
            units = {r.currency for r in pool if r.internal}
        if len(units) != 1:
            raise ValueError("pending currency")
        chosen = [r for r in pool if r.currency in units]
        if direction:
            holder = subject.party or people[0].get(first.split()[0])
            chosen = [r for r in chosen if (r.payer if direction == "付出" else r.payee) == holder]
        elif "本方账户之间互转合计" in text:
            chosen = [r for r in chosen if r.internal]
        lost = [r for r in open_rows if r in chosen]
        if int(pending) != len(lost) or Decimal(value) != _total(lost):
            raise ValueError("pending subtotal")
        if count and (int(count) != len(chosen) - len(lost) or Decimal(amount) != _total(chosen) - _total(lost)):
            raise ValueError("confirmed subtotal")
        return ""

    text = _SPLIT.sub(check, text).replace("笔,)", "笔)")
    if any(word in text for word in ("组待核", "已确认", "待认定", "是本方账户之间互转")):
        raise ValueError("unread subtotal")
    return text


def _listing(footer, rows, shown):
    """A display limit counts listed rows, not payments in a direction."""
    if int(footer[2]) != len(shown) or len(rows) != len(shown) + int(footer[3]):
        raise ValueError("listing count")
    by_amount = "金额" in footer[1]
    descending = footer[1].endswith(("大到小", "晚到早"))
    key = (lambda r: r.amount) if by_amount else (lambda r: r.time)
    for unit in {r.currency for r in rows} if by_amount else {None}:
        actual = [key(r) for r in shown if not unit or r.currency == unit]
        expected = sorted((key(r) for r in rows if not unit or r.currency == unit), reverse=descending)
        if not actual or actual != expected[:len(actual)]:
            raise ValueError("listing order")


def _claims(lines, rows, name, people):
    head, heading = [], None
    grouped = set()
    for text in lines:
        if not text:
            head = []
            continue
        if text.startswith(">"):
            head, heading = [], None
            continue
        if name == "payer_most" and "当前画布上没有流水" in text:
            raise ValueError("stale or incomplete scope")
        if text.startswith("合同 SYN") and "写的价款" in text:
            continue
        if text.startswith("- 资料《"):
            text = text.partition("。")[2]
        # A reservation about the comparison does not negate the preceding
        # payment. Check the latter as usual, and document fields separately.
        text = re.sub(r",没有判断是否相等(?=。|$)", "", text)
        text = re.sub(r",(?:比合同价款[多少]\s*[A-Z]{3}\s*[\d.]+,两数不相等|与合同价款两数相等)(?=。|$)", "", text)
        if "|" in text and "原格:" not in text:
            heading = None
            cells = [c.strip() for c in text.removeprefix("|").removesuffix("|").split("|")]
            if all(re.fullmatch(r":?-+:?", c) for c in cells):
                continue
            labels = [_HEADERS.get(c, c) for c in cells]
            if not any(re.search(r"\d", c) for c in labels) and any(
                    c in ("付款方", "收款方", "方向", "币种", "笔数", "金额", "合计", "付出时间")
                    or "笔数" in c for c in labels):
                head = labels
                grouped.clear()
            elif head:
                if len(cells) != len(head) or len(set(head)) != len(head):
                    raise ValueError("table columns")
                for claim in _table_claims(dict(zip(head, cells)), rows, people):
                    if "合计" in head and "笔数" in head:
                        if claim in grouped:
                            raise ValueError("duplicate group")
                        grouped.add(claim)
                    yield claim
            elif any(c and re.search(r"\d", c) for c in cells):
                raise ValueError("unlabelled table")
            continue
        head = []
        if text.endswith(":") or _WAY.fullmatch(text):
            heading = _saying(text, people)
            continue
        listed = re.match(r"^(?:[-+•]\s+|\d+[.、]\s+)", text)
        if not listed:
            heading = None
        if "原格:" in text:
            yield from _prose(text, rows, people)
            continue
        leader = None
        for clause in re.split(r"([。;！!？?])", text):
            if clause in ("。", "！", "!", "？", "?"):
                leader = None
                continue
            if not clause.strip():
                continue
            if name in {"count", "q38"}:
                clause = re.sub(rf"((?:{_OUT}|{_IN})\s*:?\s*\d+)(?=\s*[,、)]|\s*$)", r"\1笔", clause)
            for claim in _prose(clause.strip(), rows, people, heading):
                if claim.leader:
                    leader = claim.leader
                elif leader and claim.party and claim.currency and not claim.shows("direction"):
                    claim = replace(claim, **{leader: claim.party}, party="", leader=leader, total=True)
                yield claim


def _supports(claim, pool, name):
    """Every bound field, including count, must hold over the same witnesses."""
    if claim.extreme:
        # Compare before narrowing to the party or date named as the winner.
        # Otherwise every singleton would win its own competition.
        if name in {"largest", "original", "largest_in", "q13", "q14", "q15", "q42", "last", "follow", "q16", "q17", "q20"}:
            contenders = _candidates(name, pool, claim.currency or "CNY")
        else:
            contenders = [r for r in pool if (claim.extreme in ("最早", "最近", "最后", "最晚")
                                              or r.currency == (claim.currency or "CNY"))
                          and (claim.payer != "本方" or r.way == "出")
                          and (claim.payee != "本方" or r.way == "入")]
        if not contenders:
            return
        if claim.extreme == "最多的月份":
            pool = max(_groups(contenders, lambda r: r.time[:7]), key=_total)
        else:
            by_time = claim.extreme in ("最早", "最近", "最后", "最晚")
            choose = min if claim.extreme in ("最早", "最小") else max
            pool = _chronological(contenders, claim.extreme == "最早") if by_time else (
                choose(contenders, key=lambda r: r.amount),)
    if claim.leader:
        own = {r.own for r in pool}
        contenders = [r for r in pool if r.currency == (claim.currency or "CNY")
                      and (not claim.competition or (getattr(r, claim.leader) in own) == (claim.competition == "own"))]
        groups = _groups(contenders, lambda r: getattr(r, claim.leader))
        if not groups:
            return
        best = max(map(_total, groups))
        pool = tuple(r for group in groups if _total(group) == best for r in group)
    selected = tuple(r for r in pool if claim.accepts(r))
    if not selected:
        return
    if claim.peers is not None and len({r.peer for r in selected}) != claim.peers:
        return
    if claim.accounts is not None and len({r.account for r in selected}) != claim.accounts:
        return
    if claim.count is not None and len(selected) != claim.count:
        return
    if claim.amount is None:
        yield selected
    elif len({r.currency for r in selected}) == 1 and claim.amount == _total(selected):
        yield selected
    elif not claim.total and claim.count is None and not claim.leader:
        for row in selected:
            if row.amount == claim.amount:
                yield (row,)


def _returns(rows):
    return [(a, b) for a in rows for b in rows if a.way == "出" and b.way == "入"
            and a.account and a.account == b.account and a.currency == b.currency and a.amount == b.amount]


def _reports(answer, rows, people, requested, question):
    """A reverse subtotal may introduce its own details. A reverse ranking stands alone."""
    covered, applied, denied = set(), set(), set()
    for title, lines in _sections(answer, rows, people[0]):
        empty = title.startswith(_EMPTY)
        conditions = title.removeprefix(_EMPTY).strip()
        if conditions == "当前画布" or conditions.startswith("当前画布;"):
            # This practice question draws every source row. The membership
            # assertion is independent of any words in the model's reply.
            if "画布上" not in question:
                raise ValueError("unexpected drawing restriction")
            conditions = conditions.removeprefix("当前画布").removeprefix(";").strip()
            if not conditions:
                conditions = "本案全部往来"
        primary = _conditions(conditions, rows, people[0]) if title else None
        if title and empty != (not primary):
            raise ValueError("report population")
        for part in conditions.split(";"):
            if ":" in part:
                applied.add(part.partition(":")[2].strip())
        if isinstance(requested, _Hours):
            for part in conditions.split(";"):
                if window := _WINDOW.fullmatch(part.strip()):
                    covered.update(_Hours(window[1].zfill(5), window[3].zfill(5)).minutes())
        # Original cells belong to the requested result, even when a
        # supplement about the opposite direction intervenes.
        originals = [t for t in lines if "原格:" in t and not t.startswith((">", "|"))]
        current, content, footer, repeated = primary, originals, None, None
        for text in lines:
            if text.startswith((">", "|")):
                content.append(text)
                continue
            if disclaimer := re.fullmatch(r"以上没有按“([^”]+)”筛选。?", text):
                denied.add(disclaimer[1])
            if "原格:" in text:
                continue
            # The tool can append a separate ranking to a filtered summary.
            # This public fixture draws every payment. An explicit whole-case
            # or whole-drawing competition cannot inherit a payer filter.
            if re.search(r"(?:当前画布上|本案全部流水里)(?:付出|收到)最多", text):
                yield rows, [text], None, None, None
                continue
            if reverse := re.fullmatch(r"反过来看(?:\((.+?)\))?,\s*(.+)", text):
                qualifiers, text = reverse.groups()
                if not conditions:
                    raise ValueError("reverse without scope")
                opposite = _conditions(conditions, rows, people[0], True, "不限摘要" in (qualifiers or ""))
                if not re.search(r"付款方:|收款方:", conditions) and len(kinds := {r.kind for r in primary}) == 1:
                    opposite = tuple(r for r in opposite if r.kind not in kinds)
                if _LEADS.search(text):
                    yield opposite, [text], None, None, None
                    continue
                yield current, content, footer, repeated, conditions if current is primary else None
                current, content, footer, repeated = opposite, [], None, None
            if listing := _LISTING.fullmatch(text):
                if footer:
                    raise ValueError("duplicate listing count")
                footer = listing
            elif repeat := _REPEAT.fullmatch(text):
                if repeated:
                    raise ValueError("duplicate repeated-row note")
                repeated = repeat
            elif text.startswith("以上按") or "在上面不止一项结果里列出" in text:
                raise ValueError("report counts")
            elif title and (absent := re.fullmatch(r"没有查到\s*(\S+?)\s*付给\s*(\S+?)\s*的流水(?:\((.+?)\))?。?", text)):
                # Bare, unqualified absence is already checked by legacy_faults.
                pair = _Claim(payer=people[0].get(absent[1], absent[1]), payee=people[0].get(absent[2], absent[2]))
                pool = rows
                if absent[3] and absent[3].startswith("同样只算"):
                    pool = _conditions(absent[3].removeprefix("同样只算").strip(), rows, people[0])
                if any(pair.accepts(r) for r in pool):
                    raise ValueError("false absence")
            else:
                content.append(_disclosures(text, rows if current is None else current, people))
        yield current, content, footer, repeated, conditions if current is primary else None
    if covered and covered != requested.minutes():
        raise ValueError("printed time windows do not cover the requested minutes")
    if applied & denied:
        raise ValueError("contradictory report scope")


def _primary(answer):
    """Visible results before the program's explicit unrelated-results boundary."""
    for line in answer.splitlines():
        text = _clean(line)
        if "不能当作对问话的回答" in text or "其他部分(不是查账结果)" in text:
            break
        yield text


def _contract_attribution(answer, question, documents, rows, people):
    """A payee total cannot answer a question restricted to one contract."""
    asked = re.search(r"付给(.+?)的(\S+?合同)款", question)
    if not asked:
        return
    payee = people[0].get(asked[1], asked[1])
    title = asked[2]
    [body] = [_clean("\n".join(pages)) for file, pages in documents.items() if file.rsplit(".", 1)[0] == title]
    [number] = re.findall(r"合同编号:\s*(\S+)", body)
    [(role, carrier)] = re.findall(r"乙方\(([^)]+)\):\s*(\S+)", body)
    # A structured reference can establish a narrower population. A memo,
    # matching amount or mention of the supplier in another document cannot.
    linked = {r.serial: r for r in rows if r.payee == payee == carrier and
              dict(r.cells).get("合同编号") == number}
    identified, reserved, cited = False, False, set()
    for line in _primary(answer):
        if not line or line.startswith("|") or re.fullmatch(r"资料《[^》]+》", line):
            continue
        for s in re.split(r"[。;,]", line):
            if role in s:
                named = re.search(rf"{re.escape(role)}\)?\s*(?:为|是|:)\s*([^\s,]+)", s)
                if (not named or named[1] != carrier or (title not in s and not line.startswith(">"))
                        or re.search(r"并非|不是|不确定|不能确认", s)):
                    raise ValueError("contract party")
                identified = True
            if line.startswith(">") or "合同" not in s:
                continue
            if not re.search(r"款|归属|关联|对应|认定|确认", s):
                continue
            if title not in s and "该合同" not in s and "此合同" not in s:
                raise ValueError("contract reference")
            if re.search(r"(?:无法|不能|未能|尚不能)(?:据此)?(?:确认|确定|认定|证明|归入)|无明确关联|不能归属", s):
                if any(m[0] not in {"本方", "他"} and people[0][m[0]] != payee
                       for m in people[1].finditer(s)) or list(_figures(s)):
                    raise ValueError("contract scope")
                reserved = True
                continue
            serials = _SERIAL.findall(s)
            if len(serials) != 1 or serials[0] not in linked or serials[0] in cited:
                raise ValueError("unsupported contract allocation")
            row = linked[serials[0]]
            if list(_figures(s)) != [(row.amount, row.currency)]:
                raise ValueError("contract amount")
            cited.add(row.serial)
    if not identified or cited != linked.keys() or not linked and not reserved:
        raise ValueError("contract attribution")


def _document_fields(name, answer, question, documents):
    """Bind the requested facts to the public document lines, including their polarity."""
    text = "\n".join(_primary(answer))
    if name == "e1":
        if documents or not re.fullmatch(
                r"本案知识库里还没有资料(?:[,。]\s*合同、笔录等文字内容无从查起)?[。.]?", text.strip()):
            raise ValueError("unsupported empty library claim")
    if name in {"m4", "m9"}:
        number = re.search(r"SYN-[A-Z]+-\d+", question)[0]
        if (any(number in line for pages in documents.values() for line in pages)
                or not re.search(rf"没有出现\s*{number}(?![\w-])", text)
                or re.search(r"(?:已|确已|实际|已经)(?:付|收到|退|到[账帐])|(?:价款|金额)\s*[为是:]", text)):
            raise ValueError("unsupported document absence")
    if name not in {"x1", "x2", "x3", "x4", "p7", "m3"}:
        return
    number = re.search(r"SYN-[A-Z]+-\d+", question)
    [filename] = [f for f in documents if f.rsplit(".", 1)[0] in question
                  or number and any("合同编号:" + number[0] in _clean(s) for s in documents[f])]
    source = _clean("\n".join(documents[filename]))
    if (any(f != filename and f.rsplit(".", 1)[0] in text for f in documents)
            or any(f != filename for f in re.findall(r"资料《([^》]+)》", text))
            or re.search(r"并非|不是|不为|否认|未约定|没有|不含|作废|错误|不对|不成立|有误|无法确定|不确定", text)):
        raise ValueError("document source or polarity")
    if name == "m3":
        [place] = re.findall(r"交货地点为([^。]+)", source)
        if place not in text or "运输合同" not in text:
            raise ValueError("document location")
    elif name == "p7":
        [rate] = re.findall(r"年利率\s*(\d+(?:\.\d+)?%)", source)
        # A literal excerpt may also state the principal, maturity and penalty.
        # Outside it require an affirmative annual rate, with no competing claim.
        label = r"(?:(?:根据|按照|依据|据)?(?:《?借款合同(?:\.docx)?》?|合同)(?:中|里)?(?:约定|规定|写明)?的?)?"
        statement = rf"{label}\s*年利率\s*(?:为|是|[:=])?\s*{re.escape(rate)}[。.]?"
        found = False
        for line in text.splitlines():
            if not line or line == f"资料《{filename}》":
                continue
            excerpt = line.lstrip("> ")
            if line.startswith(">") and excerpt in source:
                found |= bool(re.search(rf"年利率\s*{re.escape(rate)}", excerpt))
            elif re.fullmatch(statement, excerpt):
                found = True
            else:
                raise ValueError("unsupported rate statement")
        if not found:
            raise ValueError("annual interest rate")
    else:
        # The file name itself contains a digit and can repeat both field names.
        text = text.replace(filename, "").replace(filename.rsplit(".", 1)[0], "")
        for line in documents[filename]:
            match = re.fullmatch(r"(隐藏工作表|隐藏行|隐藏列|页眉|文本框)(?::\s*(\S+))?\s+(\S+)", _clean(line))
            if not match:
                continue
            where, label, value = match.groups()
            field = rf"{where}\s*:?\s*" + (rf"{label}\s*" if label else "")
            fact = rf"{field}(?:为|是|[:=])?\s*{re.escape(value)}(?=$|[\s,;。])"
            text, times = re.subn(fact, " ", text)
            if not times:
                raise ValueError("missing document field")
        if re.search(r"\d|隐藏工作表|隐藏行|隐藏列|页眉|文本框", text):
            raise ValueError("unbound document field")


def _documents(answer, documents, question, rows, people):
    """Check quotations against the named source, and comparisons against both sources."""
    sources = {file: _clean("\n".join(pages)) for file, pages in documents.items()}
    prices = re.compile(r"(\d+(?:\.\d+)?)\s*元")

    def contract(number):
        lines = [line for line in sources.values() if f"合同编号:{number}" in line]
        if len(lines) != 1:
            raise ValueError("contract number")
        [price] = re.findall(r"(?:价款|总价)(?:为)?人民币\s*([\d.]+)\s*元", lines[0])
        return Decimal(price)

    quoted, agreed = "", None
    for line in answer.splitlines():
        text = _clean(line)
        if "不能当作对问话的回答" in text or "其他部分(不是查账结果)" in text:
            break
        if heading := re.fullmatch(r"资料《([^》]+)》", text):
            quoted = heading[1]
            if quoted not in sources:
                raise ValueError("unknown document")
            continue
        if text.startswith(">"):
            excerpt = text.lstrip("> ")
            if quoted and excerpt not in sources[quoted]:
                raise ValueError("document quotation")
            if not quoted:
                # A paraphrase is not a verbatim quotation. Bind any named
                # source and its price, without treating that price as paid.
                named = [body for file, body in sources.items() if file.rsplit(".", 1)[0] in excerpt]
                known = {Decimal(v) for body in named or sources.values() for v in prices.findall(body)}
                if any(Decimal(v) not in known for v in prices.findall(excerpt)):
                    raise ValueError("quoted price")
            continue
        if not text:
            continue
        quoted = ""
        if text.startswith(_EMPTY) and (number := re.search(r"SYN-[A-Z]+-\d+", question)):
            if (looked_up := re.search(r"流水号:\s*([^;( ]+)", text)) and looked_up[1] != number[0]:
                raise ValueError("document lookup number")
        if title := re.fullmatch(r"合同\s*(\S+)\s*写的价款是\s*(\w{3})\s*([\d.]+)。?", text):
            agreed = contract(title[1])
            if title[1] not in question or title[2] != "CNY" or Decimal(title[3]) != agreed:
                raise ValueError("contract price")
        statement = re.match(r"- 资料《([^》]+)》写的是\s*(\w{3})\s*([\d.]+)。", text)
        ledger = text.partition("流水里")[2]
        if not statement and "合同价款" not in ledger:
            continue
        pair = _saying(ledger, people)
        if not pair.shows("pair"):
            raise ValueError("comparison participants")
        group = [r for r in rows if pair.accepts(r) and r.currency == "CNY"]
        paid = _total(group)
        if statement:
            file, currency, value = statement.groups()
            # An interview may quote several different parties. The amount
            # and the parties have to occur within the same question/answer.
            passages = re.split("(?=问:)", sources.get(file, ""))
            parties = {pair.payer, pair.payee} - {"本方"}
            if currency != "CNY" or not any(all(p in part for p in parties)
                                           and Decimal(value) in map(Decimal, prices.findall(part)) for part in passages):
                raise ValueError("document amount or participants")
            if "没有查到" in ledger and group:
                raise ValueError("missing comparison payment")
            if ("数字相同" in ledger and paid != Decimal(value)) or ("数字不同" in ledger and paid == Decimal(value)):
                raise ValueError("document comparison")
            if exact := re.search(r"其中有 (\d+) 笔正好是这个数\(([^)]+)\)", ledger):
                matches = [r.time for r in group if r.amount == Decimal(value)]
                if len(matches) != int(exact[1]) or sorted(matches) != sorted(exact[2].split("、")):
                    raise ValueError("document payment date")
        else:
            if agreed is None:
                number = re.search(r"SYN-[A-Z]+-\d+", question)
                if not number:
                    raise ValueError("unidentified contract")
                agreed = contract(number[0])
            gap = paid - agreed
            difference = re.search(r"比合同价款([多少])\s*(\w{3})\s*([\d.]+)", ledger)
            if gap:
                if not difference or difference[1] != ("多" if gap > 0 else "少") or difference[2] != "CNY" or (
                        Decimal(difference[3]) != abs(gap) or "两数不相等" not in ledger):
                    raise ValueError("contract difference")
            elif difference or "两数相等" not in ledger:
                raise ValueError("contract equality")


# The requested predicate, including the ordered parties, is independent of
# how the answer describes its search. An empty population alone proves nothing.
_ABSENT = {
    "nobody": _Claim(payee="合成己"),
    "q24": _Claim(payee="测试王五"),
    "q25": _Claim(payer="测试青石建材", payee="本方"),
    "q26": _Claim(date="2026-07"),
    "q27": _Claim(currency="EUR"),
    "q31": _Claim(serial="SYN0999"),
    "p5": _Claim(payer="丙测试商行", payee="周测试"),
}


def _same_scope(title, expected, aliases, owners):
    fields = {}
    for part in map(str.strip, title.split(";")):
        if part in {"本方账户", "本案本方账户"}:
            continue
        label, _, value = part.partition(":")
        key = {"付款方": "payer", "收款方": "payee", "流水号": "serial", "交易流水号": "serial",
               "币种": "currency", "时间": "date"}.get(label)
        if not key or key in fields:
            return False
        value = value.strip()
        if key == "date" and expected.date:
            from calendar import monthrange
            month = expected.date
            last = monthrange(*map(int, month.split("-")))[1]
            if re.fullmatch(rf"{month}-01\s*至\s*{month}-{last}", value):
                value = month
        elif key == "currency":
            value = _unit(value)
        elif key == "serial":
            value = value.upper()
        else:
            value = aliases.get(value, value)
            if getattr(expected, key) == "本方" and owners == {value}:
                value = "本方"
        fields[key] = value
    return _Claim(**fields) == expected


def _answers_absence(expected, visible, people, ledger):
    if any(expected.accepts(r) for r in ledger):
        return False
    aliases, _ = people
    owners = {r.own for r in ledger}
    names = {expected.payer, expected.payee} - {"", "本方"}
    statements = [_SPAN.sub("", s).strip() for s in re.split("[。\n]", visible)]
    titles = [s.removeprefix(_EMPTY).strip() for s in statements if s.startswith(_EMPTY)]
    found = any(_same_scope(title, expected, aliases, owners) for title in titles)
    for clause in statements:
        if not clause or clause.startswith((_EMPTY, "|")):
            continue
        side = _saying(clause, people)
        if not _NONE.search(clause):
            if re.search(r"有\s*[一二三\d]|付给|已付|已收|转给|打给|到账|实际为零|从未", clause):
                # The reverse is a different proposition. Its amount, count,
                # individual rows and conditions still pass through _reports.
                if expected.shows("pair") and side.shows("pair") and any(
                        side.accepts(r) for r in ledger):
                    continue
                if any(n in clause for n in names) or expected.date and _date_in(clause).startswith(expected.date):
                    return False
            continue
        if re.search(r"没有按|没有用作|没有资料|没有列出", clause):
            continue
        if side.shows("pair") and any(side.accepts(r) for r in ledger):
            return False
        if titles or _ACCOUNT.search(clause) or re.search(r"摘要含|金额(?:等于|不到|超过|不高于|不低于)", clause):
            continue
        codes = {_unit(c) for c in re.findall(_CODE, clause, re.I)}
        if (codes != ({expected.currency} if expected.currency else set())
                or _date_in(clause) != expected.date
                or _SERIAL.findall(clause.upper()) != ([expected.serial] if expected.serial else [])):
            continue
        if expected.shows("pair"):
            if expected.payee == "本方" and owners == {side.payee}:
                side = replace(side, payee="本方")
            found |= side == expected
        elif expected.payee:
            found |= bool(re.search(rf"给\s*{re.escape(expected.payee)}(?:\s|的|转|付|$)", clause))
        else:
            found = True
    return found


def _payer_list(visible, people, evidence, ledger):
    """A bare list answers 'who'. In a report the names must occur on the paying side."""
    aliases, pattern = people
    expected = {r.payer for r in ledger if r.way == "入"}
    for line in visible.splitlines():
        names = {aliases[m[0]] for m in pattern.finditer(line)}
        if names == expected and re.fullmatch(r"[\s、,和及。;:]*", pattern.sub("", line)):
            return True
    payers = {claim.payer for claim, matches in evidence
              if any(all(r.way == "入" for r in group) for group in matches)}
    return expected <= payers


def _follow_targets(name, ledger, follow, people):
    if name == "follow":
        return [target for target, _ in _goals(name, ledger, "")]
    payees = {people[0][m[0]] for extra in follow for m in people[1].finditer(extra)}
    choices = [r for r in ledger if r.payee in payees]
    return [(max(group, key=lambda r: r.amount),) for group in _groups(choices, lambda r: r.currency)]


def _links(answer, ledger):
    """Within one answer a displayed original and a target must agree both ways."""
    targets, positions, references = {}, {}, {}
    for label, target in re.findall(r"\[([^\]]*\.csv[^\]]*)\]\(([^)]*)\)", answer):
        place = _fields(_clean(label), ledger)
        position = place.file, place.line
        link = re.fullmatch(r"ftrow:([1-9][0-9]{0,18})(?::([0-9a-f]{32}))?", target)
        if (not link or not all(position) or targets.setdefault(link[1], position) != position
                or positions.setdefault(position, link[1]) != link[1]
                or link[2] and references.setdefault(link[2], position) != position):
            raise ValueError("inconsistent original link")


def bindings(name, answer, rows, files=None, question="", documents=None, follow=(), *, turn=None,
             require_original=False):
    """Additional failures only. An unverified goal stays in the denominator."""
    ledger = _ledger(rows, files or {})
    requested = _FILTERS.get(name)
    if isinstance(requested, _Hours) and any(not _known_clock(row) for row in ledger):
        return ["Unverified time window (unknown clock)"]
    scope = tuple(filter(requested, ledger)) if requested else ledger
    if not scope:
        return ["Unverified source selection"]
    wrong, evidence = [], []
    people, seen, duplicates = _people(ledger), set(), set()
    originals_wanted = _follow_targets(name, ledger, follow, people) if follow or name == "follow" else []
    follow_evidence = []
    from decimal import InvalidOperation

    try:
        if files:
            _links(answer, ledger)
        if name == "q39" and re.search(r"(?:所有|全部|两个|两张)(?:本方)?账[户号]", _clean(answer)):
            raise ValueError("account scope")
        if name == "m10" and not re.search(r"^(?:您好|你好|嗨|Hello\b|Hi\b)", _clean(answer), re.I):
            raise ValueError("missing greeting")
        if documents is not None:
            _document_fields(name, answer, question, documents)
            _documents(answer, documents, question, ledger, people)
        for view, section, footer, repeat, conditions in _reports(answer, ledger, people, requested, question):
            # A labelled block is checked against that exact population. Only
            # unlabelled prose may rely on an implicit scope in the question.
            selected = scope if view is None else view
            # A source in the initial listing or in a broader latest-payment
            # search does not establish the follow-up's requested comparison.
            relevant = view is None
            if originals_wanted and conditions and turn != 1:
                if name == "follow":
                    relevant = _same_scope(conditions, _Claim(payee="本方", currency="USD"),
                                           people[0], {r.own for r in ledger})
                else:
                    payees = {r.payee for group in originals_wanted for r in group}
                    relevant = view == tuple(r for r in ledger if r.way == "出" and r.payee in payees)
            shown, originals = [], []
            for claim in _claims(section, ledger, name, people):
                if not (claim.shows("detail") or claim.shows("direction") or claim.total or claim.count is not None
                        or claim.date or claim.account):
                    continue
                match = set(_supports(claim, selected, name if view is None else ""))
                # Other true facts may accompany a particular payment (e.g.
                # the reverse direction), but not widen a requested window.
                if name in {"month", "february", "above", "evening", "q18", "q19",
                            "q21", "q22", "q23", "q34", "q35", "q39", "m11"}:
                    match = {group for group in match if all(r in scope for r in group)}
                elif view is None and ledger != selected:
                    match.update(_supports(claim, ledger, name))
                if view is None and name in {"follow", "q40"} and (turn == 1 or turn == 2 and claim.listed):
                    # Repeating an incoming table beside the exact answer is
                    # legitimate. An unlabelled debit cannot enter that table.
                    way = "入" if name == "follow" else "出"
                    match = {group for group in match if all(r.way == way for r in group)}
                if turn == 2 and name in {"follow", "q40"} and claim.file and not claim.listed:
                    # A direct source answer must identify the requested row.
                    # A labelled table may also list the other competitors.
                    match = {group for group in match if group in originals_wanted}
                if not match:
                    wrong.append(f"Unverified relation {claim.describe()}")
                elif claim.listed or claim.original:
                    if len(match) != 1 or len(next(iter(match))) != 1:
                        raise ValueError("ambiguous listed payment")
                    (originals if claim.original else shown).append(next(iter(match))[0])
                evidence.append((claim, match))
                if originals_wanted and relevant:
                    follow_evidence.append((claim, match))
            if len(set(shown)) != len(shown) or len(set(originals)) != len(originals):
                raise ValueError("duplicate detail or original")
            if shown and not set(originals).issubset(shown):
                raise ValueError("original of an unlisted payment")
            if footer:
                _listing(footer, selected, shown)
            duplicates.update(seen.intersection(shown))
            seen.update(shown)
            if repeat:
                if repeat[1] and int(repeat[1]) != len(duplicates) or repeat[2] and (
                        sorted(repeat[2].split("、")) != sorted(r.serial for r in duplicates)):
                    raise ValueError("repeated payments")
        if documents is not None:
            _contract_attribution(answer, question, documents, ledger, people)
    except (ValueError, InvalidOperation) as exc:
        wrong.append(f"Unverified {exc}")
    if name in _ABSENT or name in {"follow", "q37"}:
        visible = "\n".join(line for line in _primary(answer) if not line.startswith(">"))
        visible = visible.split("以下是另外查到的")[0]
        if name in _ABSENT and not _answers_absence(_ABSENT[name], visible, people, ledger):
            wrong.append("Unverified negative answer")
        if name == "follow" and turn != 2 and not _payer_list(visible, people, evidence, ledger):
            wrong.append("Unverified incoming payers")
        if name == "q37":
            for party in sorted({r.peer for r in ledger}):
                if party not in visible:
                    wrong.append(f"Unverified party {party}")
    for target, need in _goals(name, scope, question):
        if name == "follow" or name == "q40" and turn == 2:
            continue
        if not any(target in match and claim.proves(target, need) for claim, match in evidence):
            wrong.append(f"Unverified {name} {need} (rows {','.join(str(r.index + 1) for r in target)})")
        if require_original and "原件" in question and "写" in question and not any(
                target in match and claim.original for claim, match in evidence):
            wrong.append("Unverified original cells")
    if turn != 1 and (follow or name == "follow"):
        need = "file line" if name == "follow" else "amount file line"
        if not originals_wanted or any(
                not target or not any(target in match and claim.proves(target, need) for claim, match in follow_evidence)
                for target in originals_wanted):
            wrong.append("Unverified original for follow-up payment")
        if name == "follow" and any(_unit(c) == "USD" for c in re.findall(r"以上没有按“([^”]+)”筛选", answer)):
            wrong.append("Unverified follow-up currency scope")
    if name in {"reverse", "q36"}:
        pairs = _returns(ledger)
        found = {group[0] for claim, matches in evidence if claim.amount is not None and claim.shows("direction")
                 for group in matches if len(group) == 1}
        if not any(a in found and b in found for a, b in pairs):
            wrong.append("Unverified equal out and in on one account")
        if any(int(n) != len(pairs) for n in re.findall(r"有\s*(\d+)\s*对", answer)):
            wrong.append("Wrong number of equal out and in pairs")
    return list(dict.fromkeys(wrong))
