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

    @property
    def way(self):
        return "出" if self.payer == self.own else "入"

    @property
    def peer(self):
        return self.payee if self.way == "出" else self.payer


def _payments(rows, files):
    # Join the two views of the *input* by the literal fields, not by sorting,
    # a supposed import id, the answer, or the first row sharing an amount.
    sources = defaultdict(list)
    for file, records in files.items():
        for line, raw in enumerate(records, 2):
            key = (raw["本方户名"], raw["交易时间"], raw["付款人名称"], raw["收款人名称"],
                   raw["交易币种"], Decimal(raw["交易金额"]), raw["摘要"])
            sources[key].append((raw["本方账号"], raw["交易流水号"], file, line))
    for i, row in enumerate(rows):
        if isinstance(row, dict):
            own, account = row["own"], row["own_account"]
            payer, payee = (own, row["peer"]) if row["way"] == "出" else (row["peer"], own)
            when, code, amount, summary = row["time"], row["currency"], Decimal(row["amount"]), row["summary"]
        else:
            own, when, payer, payee, amount = row
            account, code, amount, summary = "", "CNY", Decimal(amount), "往来款"
        places = [p for p in sources[own, when, payer, payee, code, amount, summary] if not account or account == p[0]]
        account, serial, file, line = places[0] if len(places) == 1 else (account, "", "", 0)
        yield _Payment(i, own, account, payer, payee, code, amount, when, summary, serial, file, line)


def _total(rows):
    return sum((r.amount for r in rows), Decimal(0))


def _groups(rows, key):
    groups = defaultdict(list)
    for row in rows:
        groups[key(row)].append(row)
    return [tuple(group) for group in groups.values()]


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
    "evening": lambda r: r.time[11:16] >= "19:00",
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
    "q22": lambda r: r.time[11:16] >= "22:00" or r.time[11:16] <= "01:00",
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
_ABSENT = {
    "nobody": lambda r: r.payee == "合成己",
    "q24": lambda r: r.payee == "测试王五",
    "q25": lambda r: r.payer == "测试青石建材",
    "q26": lambda r: r.time.startswith("2026-07"),
    "q27": lambda r: r.currency == "EUR",
    "q31": lambda r: r.serial == "SYN0999",
    "p5": lambda r: r.payer == "丙测试商行" and r.payee == "周测试",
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
            yield (row,), "amount detail"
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
    peers: int = 0
    accounts: int = 0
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
        return (self.payer in ("", r.payer) or self.payer == "本方" and r.payer == r.own) and (
            self.payee in ("", r.payee) or self.payee == "本方" and r.payee == r.own) and (
            self.party in ("", r.payer, r.payee) and r.time.startswith(self.date)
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
    clock = _CLOCK.search(text)
    serial, line, account = _SERIAL.search(text), _LINE.search(text), _ACCOUNT.search(text)
    file = next((r.file for r in rows if r.file and r.file in text), "")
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
        code = _unit(before or after)
        if before and after and after != "元" and _unit(before) != _unit(after):
            code = "?"
        yield Decimal(number), code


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


def _table_claims(cells, rows, people):
    text = " ".join(cells.values())
    if "付出时间" in cells and "收进时间" in cells:
        legs = []
        amount, code = next(_figures(cells.get("金额", "")), (None, ""))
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
    fields = _fields(text, rows)
    aliases, _ = people
    parties = {}
    for column, side in (("付款方", "payer"), ("收款方", "payee"), ("对方", "party")):
        label = cells.get(column, "")
        if not label:
            continue
        if peers := re.fullmatch(r"(\d+)\s*个对方", label):
            fields = replace(fields, peers=int(peers[1]))
            continue
        if accounts := re.search(r"\((\d+)\s*个账户\)", label):
            fields = replace(fields, accounts=int(accounts[1]))
        label = label.split("(")[0].strip(" “”。")
        parties[side] = aliases.get(label, label)
    unit = _unit(cells.get("币种"))
    base = replace(fields, **parties, currency=unit, summary=cells.get("摘要", ""))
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
        figures = list(_figures(cells.get("金额") or cells.get("合计", "")))
        if len(figures) != 1:
            raise ValueError("table amount")
        amount, code = figures[0]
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
        for number, sign in _figures(value) if "笔数" not in label else ():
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
    # A rank and its first figure stay together even if decorations or a comma
    # separate them. A different number later in the answer never repairs it.
    aliases, pattern = people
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
    # A raw source readback is one row even when the cells contain punctuation.
    if "原格:" in text:
        position, _, data = text.partition("原格:")
        cells = {"原件位置": position}
        for item in data.split(";"):
            label, _, value = item.partition("=")
            if label.strip() in ("交易时间", "付款人名称", "收款人名称", "本方账号", "交易金额", "交易币种", "摘要", "交易流水号"):
                cells[_HEADERS.get(label.strip(), label.strip())] = value.strip()
        yield from _table_claims(cells, rows, people)
        return
    prefix = re.match(rf"^({_CODE})\s*[: ]?\s*(?={_OUT}|{_IN})", text, re.I)
    default = _unit(prefix[1]) if prefix else ""
    subject = ""
    if subject_name := pattern.match(text):
        if re.match(rf"\s*(?:一?共\s*\d+\s*笔|:|{_OUT}|{_IN})", text[subject_name.end():]):
            subject = aliases[subject_name[0]]
    # Split only at changes of subject or direction. "共 3 笔，合计…"
    # and "合成乙，CNY …" must not lose their subjects.
    split = rf"[,(:、]\s*(?:其中\s*)?(?=(?:本方\s*)?(?:{_OUT}|{_IN})|(?:{pattern.pattern})\s*又?(?:给|向|付|收|→|转))"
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
        extreme = re.search(r"最多的月份|最大|最小|最早|最后|最近", part)
        # A bare scalar can answer a scalar question. It still has no party,
        # direction or rank and cannot prove any of those fields.
        scalar = re.fullmatch(rf"\s*(?:{_CODE})?\s*\d+(?:\.\d+)?\s*(?:{_CODE})?\s*", part, re.I)
        claim = replace(fields, payer=side.payer, payee=side.payee, party=side.party, summary=summary,
                        extreme=extreme[0] if extreme else "",
                        total=bool(_TOTAL.search(part) or scalar and not heading))
        figures = list(_figures(part))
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
        if not figures and (fields.serial or fields.file and fields.line or fields.date and summary):
            yield claim


_STALE = re.compile(r"没有重新查账|上(?:一问|一次|轮|次)(?:查到的)?结果|不能当作查账结果|以上不是查账结果|"
                    r"已过期|旧案|其他案件|已失效|没有确认查全|这一问没有查完|以上结果不全")


def _sections(answer, rows):
    """A labelled restriction applies to its own result, never the next one."""
    view, lines = rows, []
    for line in answer.splitlines():
        text = _clean(line)
        if "不能当作对问话的回答" in text or "其他部分" in text and "不是查账结果" in text:
            break
        if _STALE.search(text) and not text.startswith(">"):
            raise ValueError("stale or incomplete scope")
        if "|" not in text and re.match(r"^(?:时间:|(?:本案)?本方账户|账户:|每天\s*\d{1,2}:|付款方:|收款方:|交易流水号:)", text):
            if lines:
                yield view, "\n".join(lines)
            view, lines = rows, []
            if dates := re.search(r"时间:\s*(\d{4}-\d\d(?:-\d\d)?)(?:\s*至\s*(\d{4}-\d\d-\d\d))?", text):
                start, end = dates.groups()
                view = tuple(r for r in view if start <= r.time[:len(start)] <= (end or start))
            if hours := re.search(r"每天\s*(\d{1,2}:\d\d)\s*(?:至|到|[-~])\s*(?:次日\s*)?(\d{1,2}:\d\d)", text):
                a, b = (h.zfill(5) for h in hours.groups())
                view = tuple(r for r in view if _known_clock(r) and (
                    a <= r.time[11:16] <= b if a <= b else r.time[11:16] >= a or r.time[11:16] <= b))
            if account := _ACCOUNT.search(text):
                view = tuple(r for r in view if r.account == account[0])
            if serial := _SERIAL.search(text):
                view = tuple(r for r in view if r.serial == serial[0].upper())
        lines.append(line)
    if lines:
        yield view, "\n".join(lines)


def _claims(answer, rows, name):
    people = _people(rows)
    head, heading = [], None
    for line in answer.splitlines():
        text = _clean(line)
        if not text:
            head = []
            continue
        if text.startswith(">"):
            head, heading = [], None
            continue
        if name == "payer_most" and "当前画布上没有流水" in text:
            raise ValueError("stale or incomplete scope")
        if name in {"m1", "m2", "m5", "m6", "m7", "m8", "m11", "m12", "p1", "p2", "p4", "p5", "p6"}:
            if text.startswith("合同 SYN"):
                continue
            if text.startswith("- 资料《"):
                text = text.partition("。")[2]
            text = re.split(r"[,，](?:比合同价款|与合同)", text)[0]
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
            elif head:
                if len(cells) != len(head) or len(set(head)) != len(head):
                    raise ValueError("table columns")
                yield from _table_claims(dict(zip(head, cells)), rows, people)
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
            if not clause.strip() or "已确认" in clause or "待认定" in clause or "暂按原样" in clause:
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
            contenders = [r for r in pool if (claim.extreme in ("最早", "最近", "最后")
                                              or r.currency == (claim.currency or "CNY"))
                          and (claim.payer != "本方" or r.way == "出")
                          and (claim.payee != "本方" or r.way == "入")]
        if not contenders:
            return
        if claim.extreme == "最多的月份":
            pool = max(_groups(contenders, lambda r: r.time[:7]), key=_total)
        else:
            by_time = claim.extreme in ("最早", "最近", "最后")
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
    if claim.peers and len({r.peer for r in selected}) != claim.peers:
        return
    if claim.accounts and len({r.account for r in selected}) != claim.accounts:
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


def bindings(name, answer, rows, files=None, question=""):
    """Additional failures only. An unverified goal stays in the denominator."""
    if name in {"m3", "m4", "m9", "m10"}:
        return []
    ledger = tuple(_payments(rows, files or {}))
    # test_canvas_hours supplies the same rows, numbered from one. Match only
    # its complete, consistent set, never a mix of the two numbering schemes.
    if name == "q22" and files:
        serials = {s.upper() for s in _SERIAL.findall(answer)}
        short = {f"SYN{r.index + 1:04}" for r in ledger if _FILTERS[name](r)}
        if serials and serials == short:
            ledger = tuple(replace(r, serial=f"SYN{r.index + 1:04}") for r in ledger)
    if name in {"evening", "q22"} and any(not _known_clock(row) for row in ledger):
        return ["Unverified time window (unknown clock)"]
    scope = tuple(r for r in ledger if name not in _FILTERS or _FILTERS[name](r))
    if not scope:
        return ["Unverified source selection"]
    wrong, evidence = [], []
    try:
        for view, section in _sections(answer, ledger):
            selected = tuple(r for r in view if r in scope)
            for claim in _claims(section, ledger, name):
                if not (claim.shows("detail") or claim.shows("direction") or claim.total or claim.count is not None
                        or claim.date or claim.account):
                    continue
                match = set(_supports(claim, selected, name))
                # Other true facts may accompany a particular payment (e.g.
                # the reverse direction), but not widen a requested window.
                if view != selected and name not in {"month", "february", "above", "evening", "q18", "q19",
                                                     "q21", "q22", "q23", "q34", "q35", "q39", "m11"}:
                    match.update(_supports(claim, view, name))
                if not match:
                    wrong.append(f"Unverified relation {claim.describe()}")
                evidence.append((claim, match))
    except ValueError as exc:
        wrong.append(f"Unverified {exc}")
    if name in _ABSENT or name in {"follow", "q37"}:
        visible = "\n".join(_clean(line) for line in answer.splitlines() if not line.lstrip().startswith(">"))
        visible = re.split("以下是另外查到的|其他部分\\(不是查账结果\\)", visible)[0]
        if name in _ABSENT and (any(_ABSENT[name](r) for r in ledger) or not _NONE.search(visible)):
            wrong.append("Unverified negative answer")
        if name in {"follow", "q37"}:
            for party in sorted({r.peer for r in ledger if name == "q37" or r.way == "入"}):
                if party not in visible and (name != "follow" or party[:3] not in visible):
                    wrong.append(f"Unverified party {party}")
    for target, need in _goals(name, scope, question):
        if not any(target in match and claim.proves(target, need) for claim, match in evidence):
            wrong.append(f"Unverified {name} {need} (rows {','.join(str(r.index + 1) for r in target)})")
    if name in {"reverse", "q36"}:
        pairs = _returns(ledger)
        found = {group[0] for claim, matches in evidence if claim.amount is not None and claim.shows("direction")
                 for group in matches if len(group) == 1}
        if not any(a in found and b in found for a, b in pairs):
            wrong.append("Unverified equal out and in on one account")
        if any(int(n) != len(pairs) for n in re.findall(r"有\s*(\d+)\s*对", answer)):
            wrong.append("Wrong number of equal out and in pairs")
    return list(dict.fromkeys(wrong))
