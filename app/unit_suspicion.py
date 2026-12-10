"""One test of whether a cell may state the unit of a table's amounts (R1 conservative ruling).

Advisor's ruling of 2026-12-10 on ebf339e: collecting unit statements and
releasing record-row cues share one feature function. ``features(text)``
returns the scale hits (T1 to T5) and the hits pointing to amounts (M, S, V);
``suspect`` says whether a cell may be a unit statement (any of five rules);
``wa``, ``wb`` and ``wc`` are the only releases (a pure narrative, a remark
whose amounts are this row's own, or one only mentioning a quantity). Everything else keeps the region's rule:
converted where the existing check verifies the scale, otherwise held.

Pure functions over text; no state, no configuration.
"""
import re
import unicodedata
from functools import lru_cache
from decimal import Decimal, InvalidOperation

from . import table_import as source

# Normalisation: NFKC, format characters (Cf: zero-width spaces, joiners)
# removed, casefolded, traditional characters read as simplified.
_TRADITIONAL = str.maketrans("額單萬億計為數幣圓帳總結顯記載換實際錶貨幣種", "额单万亿计为数币圆帐总结显记载换实际表货币种")


def normalize(text):
    """(spaced, compact): the normalised cell with single spaces, and without any whitespace."""
    value = unicodedata.normalize("NFKC", text if isinstance(text, str) else "")
    value = "".join(ch for ch in value if unicodedata.category(ch) != "Cf").casefold().translate(_TRADITIONAL)
    spaced = re.sub(r"\s+", " ", value).strip()
    return spaced, re.sub(r"\s+", "", value)


_ISO = "|".join(sorted((code.casefold() for code in source._ISO_CURRENCIES), key=len, reverse=True))
_CURRENCY_NAMES = "|".join(sorted((re.escape(n.casefold()) for n in source._CURRENCY if not n.isascii()),
                                  key=len, reverse=True))
_CJK = "一-鿿"
_FILL = rf"[^0-9a-z{_CJK}]*"

# Numbers the scan never reads as scales: a date, a clock time, and a key with
# a plain number (ref=1234, abc=20261210) whose key names no measure.
_DATE = re.compile(r"(?:19|20)[0-9]{2}[-/.年][01]?[0-9][-/.月][0-3]?[0-9]日?|[0-2]?[0-9]:[0-5][0-9](?::[0-5][0-9])?")
_MEASURE_KEYS = frozenset({"amount", "amt", "amounts", "unit", "units", "scale", "rate", "factor", "ratio", "mm", "mil",
                           "mio", "thou", "tsd", "bil", "x", "k", "m", "mn", "bn", "w", "cent", "cents",
                           "金额", "数额", "发生额", "余额", "单位", "倍率", "比例", "尺度", "面额", "口径", "币种", "货币"})
_PARAMETER = re.compile(rf"(?<![0-9a-z{_CJK}])(?P<key>[a-z{_CJK}][a-z0-9_{_CJK}]*)\s*[=:]\s*[0-9]+"
                        rf"(?![0-9.,%‰]|\s*(?:元|圆|块|[十百千万亿分角厘]))")


def _plain_numbers(spaced):
    """The cell without dates, clock times and key=number parameters whose key names no measure."""
    spaced = _DATE.sub(" ", spaced)
    return _PARAMETER.sub(lambda m: m.group() if m["key"] in _MEASURE_KEYS or m["key"] in _ISO.split("|")
                          or any(k in m["key"] for k in ("金额", "数额", "单位", "倍率", "比例", "尺度", "面额"))
                          else " ", spaced)


# Words of this closed list hold a scale or minor character and name none,
# unless 以, 按, 用, 依, 照 or a colon comes right before them.
NON_UNIT_WORDS = ("元旦", "元宵", "元月", "元素", "元件", "单元", "公元", "分期", "分行", "分公司", "分店", "分部",
                  "分钟", "分别", "分配", "分析", "分类", "部分", "充分", "百货", "分摊", "分支机构")
_NON_UNIT = re.compile("|".join(sorted(NON_UNIT_WORDS, key=len, reverse=True)))
_NUMERALS = "零〇一二两三四五六七八九十壹贰貳叁參肆伍陆陸柒捌玖拾"
_VERBS = r"计|列示|表示|记载|填列|结算|核算|入账|入帐|记账|记帐|登记|列报|显示|标示|汇总|录入|展示|换算|折算"

# T1: a formed scale or minor-unit character.
_T1 = re.compile(
    rf"(?:(?<=[0-9{_NUMERALS}以按为是:=(\[【（])|(?<=单位)|^)[十拾百佰千仟万萬亿億兆角分厘毛]|"
    rf"[十拾百佰千仟万萬亿億兆角分厘毛](?=元|圆|块|{_VERBS}|为单位|[)\]】）]|$|分之)")
# T2: English scales.
_T2_FREE = re.compile(r"thousand|million|billion|trillion|hundred|lakh|crore")
_T2_WORD = re.compile(r"(?<![a-z0-9])(?:[0-9]+k|k|m|mm|mn|mio|mil|bn|bil|w|thou|tsd|cents?)(?![a-z])|'000|000s|\(000\)")
# T3: a multiplier, divisor, ratio or percentage.
# An x is a multiplier only as a token of its own (金额x100, amt x 1000, 100x, 2 x 3);
# inside a run of letters and digits (AB12X34CD, 2x3) it is part of a code.
_T3 = re.compile(r"[×*÷/^]\s*[0-9]|[0-9]\s*[×*÷/^]|(?<![a-z0-9])x\s*[0-9]|[0-9]\s+x\s+[0-9]|[0-9]\s*x(?![a-z0-9])|"
                 r"[0-9]\s*[%‰‱]|(?<![a-z0-9])[0-9]+(?:\.[0-9]+)?e[0-9]+(?![a-z0-9])|(?<![0-9:])1\s*:\s*[0-9]+(?![0-9]*:)|"
                 r"[百千万]分之|倍|减半|折半|对半|翻番|乘|(?<![去扣剔删排免解清])除(?!外|另有|非|了|去)|缩小|放大|扩大|小数点|移位|"
                 r"(?<![a-z])(?:half|double|twice|times|per)(?![a-z])|multipl|divid")
# T4: a currency other than the default. 人民币 counts only where something is counted in it.
_DEFAULT = re.compile(r"人民币|(?<![a-z])(?:rmb|cny)(?![a-z])")
_DEFAULT_COUNTED = re.compile(r"(?:以|按|用|依|照|为|是|[:=(\[（])\s*$")
_T4 = re.compile(rf"{_CURRENCY_NAMES}|折算币|本位币|原币|外币|本币|美刀|美分|欧分|[币圆円镑磅铢布盾郎索]|"
                 rf"(?<![a-z])(?:{_ISO})(?![a-z])")
# R: M, an amount word; S, a word reaching beyond one record; V, a word assigning or showing.
_M = re.compile(r"金额|数额|发生额|余额|款额|数字|数值|数目|原值|原始|表列|导出|流水|"
                r"(?<![a-z])(?:amount|balance|figure|value|number|sum|shown|original)")
_S_EXTRA = re.compile(r"整份|本账单|本对账单|本流水|本明细|每|各|(?<![a-z])(?:all|each|every|entire)(?![a-z])")
# 用 assigns only as a connective: never in 费用, 使用, 用途, 用于, 信用 and the like;
# 采用 only with 计 or 列示 after it.
_YONG = r"(?<![费使应作借调启日零动引信专适占挪备通利采])用(?!途|于)|采用(?=.{0,6}(?:计|列示))"
# 计 of 共计, 合计, 总计, 累计, 小计, 计息, 计费 and the like counts nothing.
_V_VERBS = _VERBS.replace("计|", r"(?<![共合总累小统會会设])计(?!息|费|提|收|划|算机)|", 1)
_V = re.compile(rf"{_V_VERBS}|单位|口径|以|按|{_YONG}|依|照|(?<![a-z])(?:in|stated|expressed|denominated|presented|reported)"
                rf"(?![a-z])|[:=(（]\s*(?=[0-9{_NUMERALS}十百千万亿分角厘])|[为是](?=[0-9{_NUMERALS}十百千万亿分角厘])")
# Rule 4: an amount word, an assigning structure and an object not of the closed narrative words.
# 为 in 为主, 为准, 为限, 为宜, 为止, 为由, 为例 assigns nothing (以账户余额为主).
_ASSIGNED = re.compile(rf"(?:金额|数额|发生额|余额|款额)的?{_FILL}(?:以|按|用|依|照|为(?!主|准|限|宜|止|由|例)|是|口径|单位|[:=]){_FILL}"
                       rf"(?P<obj>[0-9a-z{_CJK}]{{1,10}})")


def _units():
    from . import table_movement_units
    return table_movement_units


def _t_hits(spaced, compact):
    hits = set()
    plain = _plain_numbers(spaced)
    left = _NON_UNIT.sub(lambda m: m.group() if re.search(r"[以按用依照:]\s*$", plain[:m.start()]) else " ", plain)
    if _T1.search(left):
        hits.add("T1")
    if _T2_FREE.search(compact) or _T2_WORD.search(plain):
        hits.add("T2")
    if _T3.search(plain):
        hits.add("T3")
    if _T4.search(_DEFAULT.sub(" ", plain)):
        hits.add("T4")
    units = _units()
    if (units._NUMBER_COUNTED.search(plain) or units._keyed_number(plain) or units._LATIN_COUNTED.search(plain)
            or units._counted_object(plain)):
        hits.add("T5")
    return hits


# A cell with none of these characters cannot meet rules 2 to 5 (a quick
# test before the full features; a statement rule 1 finds is read anyway).
_PREFILTER = re.compile(r"[0-9十拾百佰千仟万萬亿億兆角分厘毛×*÷/^%‰‱倍半番乘除缩放扩移币幣圆圓円镑磅铢布盾郎索刀a-zA-Z"
                        r"０-９Ａ-Ｚａ-ｚ:：=＝(（【\[]|金额|金額|数额|余额|款额")


def prefilter(text):
    return isinstance(text, str) and bool(_PREFILTER.search(text))


@lru_cache(maxsize=65536)
def features(text):
    """{"T": set of T1..T5 hits, "R": set of M, S, V hits} of a cell's text."""
    spaced, compact = normalize(text)
    if not prefilter(text):
        return {"T": frozenset(), "R": frozenset(_M.findall(spaced) and {"M"} or ())}
    r = set()
    if _M.search(spaced) or _M.search(compact):
        r.add("M")
    if _units()._REGION_WORDS.search(spaced) or _S_EXTRA.search(spaced) or _S_EXTRA.search(compact):
        r.add("S")
    if _V.search(_plain_numbers(spaced)):
        r.add("V")
    return {"T": frozenset(_t_hits(spaced, compact)), "R": frozenset(r)}


def bare_scale(text):
    """Rule 3: only a scale is left once brackets, marks, the default currency, 元 and 单位 are removed."""
    spaced, compact = normalize(text)
    # A plain number (9.99, -1,200.00, with spaces or tabs around) is a value, never a scale.
    if re.fullmatch(r"[+-]?[0-9][0-9,]*(?:\.[0-9]+)?|[+-]?\.[0-9]+", compact):
        return False
    rest = re.sub(r"人民币|rmb|cny|元|圆|单位|整|[^0-9a-z{0}]".format(_CJK), "", compact)
    if not rest:
        return False
    return bool(re.fullmatch(r"[十拾百佰千仟万萬亿億兆角分厘]+", rest)
                or re.fullmatch(r"(?:thousands?|millions?|billions?|k|m|mm|mn|bn|w|000s?|'000)+", rest))


_BASE = re.compile(r"(?:人民币|rmb|cny)?(?:元|圆|yuan)?(?:整)?|人民币|rmb|cny")


def unknown_object(text):
    """Rule 4: an amount word with an assigning structure whose object is not a narrative one."""
    spaced, _ = normalize(text)
    units = _units()
    # The base unit or the default currency changes no figure (金额单位：元).
    return any(not units._narrative(m["obj"]) and not _BASE.fullmatch(m["obj"])
               for m in _ASSIGNED.finditer(_plain_numbers(spaced)))


def classes(text):
    """The rules 2 to 4 a cell meets: "T+R", "bare", "object".

    A foreign currency with no scale (T4, perhaps counted in: T5) pairs only with
    an amount word (M): a currency statement without one (按美元汇率折算为人民币,
    Unit: USD) is the currency reading's, which holds or keeps the default by its
    own rules.
    """
    hit = features(text)
    found = []
    currency_only = "T4" in hit["T"] and hit["T"] <= {"T4", "T5"}
    if hit["T"] and hit["R"] and (not currency_only or "M" in hit["R"]):
        found.append("T+R")
    if bare_scale(text):
        found.append("bare")
    if unknown_object(text):
        found.append("object")
    return found


# An address or code of hex digits, colons and dots (IPv4, IPv6, MAC, UUID) states nothing.
_ADDRESS = re.compile(r"[0-9a-f:.\-\s]+")


def address(text):
    spaced, compact = normalize(text)
    return bool(compact and _ADDRESS.fullmatch(spaced) and re.search(r"[0-9a-f]+[:.\-][0-9a-f]+", compact)
                and not re.fullmatch(r"[+-]?[0-9][0-9,]*(?:\.[0-9]+)?", compact))


@lru_cache(maxsize=65536)
def suspect(text):
    """Whether a cell may state a unit by rules 2 to 4 (rule 1 is the former cue; rule 5 is two cells)."""
    if not (isinstance(text, str) and text.strip() and prefilter(text)) or address(text):
        return False
    # 单位：元, 金额单位（人民币元）: the base unit changes no figure (as the former reading).
    if _units()._BASE_UNIT_CAPTION.fullmatch(normalize(text)[1].rstrip("。.")):
        return False
    return bool(classes(text))


_LEFT_END = re.compile(rf"(?:金额|数额|发生额|余额|款额|数字|数值|amounts?|balance|figures?|values?|单位|口径|"
                       rf"{_VERBS}|以|按|为|是|in|[:=(\[（【])\s*$")
_RIGHT_START = re.compile(rf"^\s*(?:[(\[（【《]|{_CURRENCY_NAMES}|人民币|rmb|cny|[0-9{_NUMERALS}]|"
                          rf"[十拾百佰千仟万萬亿億兆角分厘毛×*x÷/^%]|thousand|million|billion|k\b|mn\b|bn\b|(?:{_ISO})\b)")


def adjacent(left, right):
    """Rule 5: two neighbouring cells joined at their boundary (所有交易金额 | （人民币万元））."""
    if address(left) or address(right):
        return False
    a, _ = normalize(left)
    b, _ = normalize(right)
    return bool(a and b and _LEFT_END.search(a) and _RIGHT_START.search(b))


@lru_cache(maxsize=65536)
def wa(text):
    """WA: a pure narrative of a valid record row, with no scale, numeral, scope or foreign currency."""
    spaced, compact = normalize(text)
    if _units().record_scope(text) != "none":
        return False
    hit = features(text)
    return not (hit["T"] or "S" in hit["R"])


_QUANTITY = re.compile(r"(?P<number>[0-9][0-9,]*(?:\.[0-9]+)?)\s*(?P<scale>[百千万亿])?\s*(?:元|圆|块)整?")
_SCALES = {"百": Decimal(100), "千": Decimal(1000), "万": Decimal(10000), "亿": Decimal(100000000)}
_OWN_WORDS = re.compile(r"本笔|本行")


def wb(text, amounts):
    """WB: every amount the remark states is one of this row's own amounts, and the rest is a narrative.

    ``amounts`` are the absolute values of this row's mapped movement amounts
    (amount, income, expense; never a balance), each read at its verified factor.
    """
    spaced, _ = normalize(text)
    quantities = list(_QUANTITY.finditer(spaced))
    if not quantities or not amounts:
        return False
    for match in quantities:
        try:
            value = Decimal(match["number"].replace(",", "")) * _SCALES.get(match["scale"], Decimal(1))
        except (InvalidOperation, ArithmeticError):  # an over-long number cannot be compared
            return False
        if value not in amounts:
            return False
    rest = _QUANTITY.sub(" ", spaced).strip(" ,，。.;；")
    if not rest.strip():
        return False
    rest_spaced, rest_compact = normalize(rest)
    without_own = _OWN_WORDS.sub(" ", rest_spaced)
    hit = features(without_own)
    units = _units()
    if (hit["T"] or "S" in hit["R"] or "单位" in rest_spaced or units._COUNTING.search(rest_spaced)
            or units.record_scope(without_own) != "none"):
        return False
    return True


def row_amounts(row, candidates):
    """The absolute values of a row's mapped movement amounts, read exactly at each column's factor."""
    found = set()
    for field in ("amount", "income_amt", "expense_amt"):
        for item in candidates.get(field, ()):
            value = source._value(row, item)
            if not source._text(value):
                continue
            amount, issue = source._money(value, item)
            if issue or amount is None:
                continue
            found.add(abs(Decimal(amount)))
    return found


# WC: a record row's remark whose only scale is a quantity (费用9万, 三千), with no
# amount word, scope, assigning word, other scale, currency or 单位: nothing it
# says can make a magnitude statement.
_COUNTED_QUANTITY = re.compile(r"[0-9零〇一二两三四五六七八九十壹贰叁肆伍陆柒捌玖拾][0-9.,零〇一二两三四五六七八九十壹贰叁肆伍陆柒捌玖拾]*"
                               r"[十拾百佰千仟万萬亿億]+(?:元|圆|块)?")


@lru_cache(maxsize=65536)
def _wc_shape(text):
    spaced, compact = normalize(text)
    hit = features(text)
    if hit["R"] or hit["T"] != {"T1"} or "单位" in compact:
        return False
    rest = _COUNTED_QUANTITY.sub(" ", _plain_numbers(spaced))
    rest = _NON_UNIT.sub(" ", rest)
    return not (_T1.search(rest) or re.search(f"[{_NUMERALS}]", rest) or _T4.search(_DEFAULT.sub(" ", rest)))


_SCALE_VALUES = {"十": 10, "拾": 10, "百": 100, "佰": 100, "千": 1000, "仟": 1000, "万": 10000, "萬": 10000,
                 "亿": 100000000, "億": 100000000}
_ARABIC_QUANTITY = re.compile(r"(?P<number>[0-9][0-9,]*(?:\.[0-9]+)?)(?P<scale>[十拾百佰千仟万萬亿億]+)")
_POWERS = tuple(Decimal(10) ** k for k in range(-4, 9) if k)


def wc(text, amounts=frozenset()):
    """WC: the only scale is a quantity, and nothing names an amount, a scope or an assignment.

    A quantity that is one of this row's amounts times a power of ten (金额 2 with
    本行ATM存款2万元) suggests the column is shown at a scale: never released here.
    One equal to a row amount is WB's to decide. A Chinese numeral or an over-long
    number cannot be compared: never released here either.
    """
    if not _wc_shape(text):
        return False
    spaced, _ = normalize(text)
    plain = _plain_numbers(spaced)
    quantities = list(_COUNTED_QUANTITY.finditer(plain))
    arabic = list(_ARABIC_QUANTITY.finditer(plain))
    if len(arabic) != len(quantities):
        return False  # a Chinese numeral: not comparable
    for match in arabic:
        try:
            value = Decimal(match["number"].replace(",", ""))
            for scale in match["scale"]:
                value *= _SCALE_VALUES[scale]
            for amount in amounts:
                if not amount:
                    continue
                if value == amount:
                    return wb(text, amounts)
                if value / amount in _POWERS:
                    return False
        except (InvalidOperation, ArithmeticError):
            return False
    return True


def scaled_quantity(text, amounts):
    """A quantity (2万, 9万元) equal to one of the row's amounts times a power of ten other than one."""
    if not isinstance(text, str) or not amounts:
        return False
    spaced, _ = normalize(text)
    for match in _ARABIC_QUANTITY.finditer(_plain_numbers(spaced)):
        try:
            value = Decimal(match["number"].replace(",", ""))
            for scale in match["scale"]:
                value *= _SCALE_VALUES[scale]
            if any(amount and value / amount in _POWERS for amount in amounts):
                return True
        except (InvalidOperation, ArithmeticError):
            continue
    return False
