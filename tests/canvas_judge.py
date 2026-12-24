"""Judges a written answer against the synthetic rows alone. Shares nothing with the product's own check of an answer."""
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
