"""One test of whether a cell may state the unit of a table's amounts (R1 conservative ruling).

Advisor's rulings of 2026-12-10 (on ebf339e and eca0e51): collecting unit
statements and releasing record-row cues share one feature function.
``features(text)`` returns the scale hits (T1 to T5) and the hits pointing to
amounts (M, S, V); ``suspect`` says whether a cell may be a unit statement;
``wa`` is the only release: a pure narrative of a valid record row with no
number, numeral, unit, scale or currency at all. A narrative mentioning a
quantity (本行ATM存款2万元, 费用9万) cannot be told reliably from a scale
statement and is left to the 2+1 review or the user: the region keeps its
former rule, converted where the existing check verifies the scale,
otherwise held.

Pure functions over text; no state, no configuration.
"""
import re
import unicodedata
from functools import lru_cache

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
# A clock time has a two-digit hour and stands alone (10:00, 23:59:59); 1:100 is a ratio.
_DATE = re.compile(r"(?:19|20)[0-9]{2}[-/.年][01]?[0-9][-/.月][0-3]?[0-9]日?|"
                   r"(?<![0-9:])[0-2][0-9]:[0-5][0-9](?::[0-5][0-9](?:\.[0-9]+)?)?(?![0-9:])")
_MEASURE_KEYS = frozenset({"amount", "amt", "amounts", "unit", "units", "uom", "scale", "rate", "factor", "ratio",
                           "multiplier", "mm", "mil",
                           "mio", "thou", "tsd", "bil", "x", "k", "m", "mn", "bn", "w", "cent", "cents",
                           "金额", "数额", "发生额", "余额", "单位", "倍率", "比例", "尺度", "面额", "口径", "币种", "货币"})
_PARAMETER = re.compile(rf"(?<![0-9a-z{_CJK}])(?P<key>[a-z{_CJK}][a-z0-9_{_CJK}]*)\s*[=:]\s*[0-9]+"
                        rf"(?![0-9.,%‰]|\s*(?:元|圆|块|[十百千万亿分角厘]))")


# Addresses inside a cell (IP: 10.1.2.3 MAC: a1-b2-…, an IPv6 or a UUID) and the
# device keys before them: no figure of an amount.
_ADDRESSES = re.compile(
    r"(?<![0-9a-z])(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}"
    r"|(?:[0-9]{1,3}\.){3}[0-9]{1,3}"
    r"|(?=[0-9a-f:]*:[0-9a-f:]*:)(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4})(?![0-9a-z])")
_DEVICE_KEY = re.compile(r"(?<![a-z])(?:ipv?[46]?|mac|imei|ua)\s*[:=]|(?:设备|终端|地址)[^:：=]{0,6}\s*[:=]")


# A key naming a measure keeps its number (factor=100, 倍率:100, 金额=10000).
_MEASURE_KEY_PARTS = ("金额", "数额", "发生额", "余额", "单位", "倍", "乘", "除", "放大", "缩小", "系数", "换算", "折算",
                      "比例", "尺度", "面额", "factor", "multipl", "unit", "ratio", "scale")
# Phrases naming no amount although they hold an amount word or a currency.
_PHRASES = re.compile(r"数字货币|虚拟货币|货币基金|货币资金|汇率\s*1\s*:\s*[0-9.]+")


def _plain_numbers(spaced):
    """The cell without addresses, dates, clock times and key=number parameters whose key names no measure."""
    spaced = _ADDRESSES.sub(" ", spaced)
    spaced = _DEVICE_KEY.sub(" ", spaced)
    spaced = _DATE.sub(" ", spaced)
    spaced = _PHRASES.sub(" ", spaced)
    return _PARAMETER.sub(lambda m: m.group() if m["key"] in _MEASURE_KEYS or m["key"] in _ISO.split("|")
                          or any(k in m["key"] for k in _MEASURE_KEY_PARTS)
                          or re.search("[元圆块十百千万亿分角厘]", m["key"]) else " ", spaced)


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
_T2_WORDS = r"[0-9]+k|k|m|mm|mn|mio|mil|bn|bil|w|thou|tsd|cents?|fen|jiao|wan"
_T2_WORD = re.compile(rf"(?<![a-z0-9])(?:{_T2_WORDS})(?![a-z])|'000|000s|\(000\)")
# T3: a multiplier, divisor, ratio or percentage.
# An x is a multiplier only as a token of its own (金额x100, amt x 1000, 100x, 2 x 3);
# inside a run of letters and digits (AB12X34CD, 2x3) it is part of a code.
# A star multiplies only single and between two numbers or an amount word and a
# number (2*3, 金额*100); two or more stars are a mask (6222****1234, 尾号**1234).
# A slash divides only as 1/10, 1/100 … or beside an amount word (金额/100);
# a date (12/31) or a code (A/12) is no ratio.
_M_WORDS = r"(?:金额|数额|发生额|余额|款额|数字|数值|数目|原值|原始|表列|导出|流水|amounts?|balance|figures?|values?)"
_T3 = re.compile(r"[×÷^]\s*[0-9]|[0-9]\s*[×÷^]|"
                 rf"(?<![*0-9])[0-9]+\s*(?<!\*)\*(?!\*)\s*[0-9]+(?![0-9]*\*)|{_M_WORDS}\s*(?<!\*)\*(?!\*)\s*[0-9]|"
                 rf"[0-9]\s*(?<!\*)\*(?!\*)\s*{_M_WORDS}|"
                 rf"(?<![0-9])1\s*/\s*10{{1,8}}(?![0-9])|{_M_WORDS}\s*/\s*[0-9]|[0-9]\s*/\s*{_M_WORDS}|"
                 r"(?<![a-z0-9])x\s*[0-9]|[0-9]\s+x\s+[0-9]|[0-9]\s*x(?![a-z0-9])|"
                 r"[0-9]\s*[%‰‱]|(?<![a-z0-9])[0-9]+(?:\.[0-9]+)?e[0-9]+(?![a-z0-9])|(?<![0-9:])1\s*:\s*[0-9]+(?![0-9]*:)|"
                 r"[百千万]分之|倍|减半|折半|对半|翻番|乘|(?<![去扣剔删排免解清])除(?!外|另有|非|了|去)|缩小|放大|扩大|小数点|移位|"
                 r"(?<![a-z])(?:half|double|twice|times|per)(?![a-z])|multipl|divid")
# T4: a currency other than the default. 人民币 counts only where something is counted in it.
_DEFAULT = re.compile(r"人民币|(?<![a-z])(?:rmb|cny)(?![a-z])")
_DEFAULT_COUNTED = re.compile(r"(?:以|按|用|依|照|为|是|[:=(\[（])\s*$")
_T4 = re.compile(rf"{_CURRENCY_NAMES}|折算币|本位币|原币|外币|本币|美刀|美分|欧分|[币圆円镑磅铢布盾郎索$€£₩₹]|"
                 rf"(?<![a-z])(?:{_ISO})(?![a-z])")
# R: M, an amount word; S, a word reaching beyond one record; V, a word assigning or showing.
_M = re.compile(r"金额|数额|发生额|余额|款额|数字|数值|数目|原值|原始|表列|导出|流水|"
                r"(?<![a-z])(?:amount|amt|balance|figure|value|number|sum|shown|original)")
_M_COMPACT = re.compile(r"金额|数额|发生额|余额|款额|数字|数值|数目|原值|原始|表列|导出|流水|amount|balance|figure")
_S_EXTRA = re.compile(r"整份|本账单|本对账单|本流水|本明细|每|各|(?<![a-z])(?:all|each|every|entire)(?![a-z])")
# 用 assigns only as a connective: never in 费用, 使用, 用途, 用于, 信用 and the like;
# 采用 only with 计 or 列示 after it.
_YONG = r"(?<![费使应作借调启日零动引信专适占挪备通利采])用(?!途|于)|采用(?=.{0,6}(?:计|列示))"
# 计 of 共计, 合计, 总计, 累计, 小计, 计息, 计费 and the like counts nothing.
_V_VERBS = _VERBS.replace("计|", r"(?<![共合总累小统會会设])计(?!息|费|提|收|划|算机)|", 1)
_V = re.compile(rf"{_V_VERBS}|单位|口径|以|按|{_YONG}|依|照|(?<![a-z])(?:in|stated|expressed|denominated|presented|reported|"
                rf"units?|uom|scale|multiplier|factor|ratio)(?![a-z])|[:=]\s*(?:{_T2_WORDS}|thousand|million|billion)(?![a-z])|[:=(（]\s*(?=[0-9{_NUMERALS}十百千万亿分角厘])|[为是](?=[0-9{_NUMERALS}十百千万亿分角厘])")
# Rule 4: an amount word, an assigning structure and an object not of the closed narrative words.
# 为 in 为主, 为准, 为限, 为宜, 为止, 为由, 为例 assigns nothing (以账户余额为主).
_ASSIGNED = re.compile(rf"(?:金额|数额|发生额|余额|款额)的?{_FILL}(?:以|按|用|依|照|为(?!主|准|限|宜|止|由|例)|是|口径|单位|[:=]){_FILL}"
                       rf"(?P<obj>[0-9a-z{_CJK}]{{1,10}})")


def _units():
    from . import table_movement_units
    return table_movement_units


def _t_hits(plain, compact):
    hits = set()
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
    # Letters counted in are a unit or currency, the default currency (Unit: CNY) aside.
    latin = re.sub(r"(?<![a-z])(?:rmb|cny|yuan)(?![a-z])", " ", plain)
    if (units._NUMBER_COUNTED.search(plain) or units._keyed_number(plain) or units._LATIN_COUNTED.search(latin)
            or units._counted_object(plain) or _T5_EXTRA.search(plain)):
        hits.add("T5")
    return hits


# in 1000, factor=100, unit: 10000: a counted number.
_T5_EXTRA = re.compile(r"(?<![a-z])in\s*[0-9]+(?![0-9a-z])|(?<![a-z])(?:factor|multiplier|units?|ratio|scale)\s*[=:]\s*[0-9]|"
                       r"(?:倍|乘|除|放大|缩小|系数|换算|折算)[^:=,，;；]{0,4}\s*[=:]\s*[0-9]")


@lru_cache(maxsize=65536)
def features(text):
    """{"T": set of T1..T5 hits, "R": set of M, S, V hits} of a cell's text (addresses, dates and
    plain parameters removed first)."""
    spaced, _ = normalize(text)
    plain = _plain_numbers(spaced)
    compact = re.sub(r"\s+", "", plain)
    r = set()
    # Run-together English (AllAmountsInMillions) is read without word boundaries.
    if _M.search(plain) or _M_COMPACT.search(compact):
        r.add("M")
    if _units()._REGION_WORDS.search(plain) or _S_EXTRA.search(plain) or _S_EXTRA.search(compact):
        r.add("S")
    if _V.search(plain):
        r.add("V")
    return {"T": frozenset(_t_hits(plain, compact)), "R": frozenset(r)}


def _vocabulary():
    """Every Chinese character any T or R pattern can match: a cell with none of them, no letter and no
    mark can meet no rule (the prefilter is derived from the patterns, never listed by hand)."""
    units = _units()
    patterns = (_T1, _T2_FREE, _T2_WORD, _T3, _T4, _M, _M_COMPACT, _S_EXTRA, _V, _ASSIGNED, _T5_EXTRA, _CURRENCY_ANY,
                units._REGION_WORDS, units._NUMBER_COUNTED, units._LATIN_COUNTED, units._COUNTING, units._LEAD)
    chars = {ch for pattern in patterns for ch in pattern.pattern if "\u4e00" <= ch <= "\u9fff"}
    chars |= set("".join(source._CURRENCY)) | set(_TRADITIONAL_SOURCE)
    return re.compile("[" + re.escape("".join(sorted(chars))) + r"a-zA-Z:=＝：(（\[【%‰‱$€£¥₩₹×÷*/^]")


_TRADITIONAL_SOURCE = "額單萬億計為數幣圓帳總結顯記載換實際錶貨幣種"
_QUICK = []


def prefilter(text):
    """Whether a cell can meet any rule at all: it holds a character, letter or mark of some pattern."""
    if not isinstance(text, str) or not text.strip():
        return False
    if not _QUICK:
        _QUICK.append(_vocabulary())
    return bool(_QUICK[0].search(text))


_CURRENCY_ANY = re.compile(rf"人民币|(?<![a-z])(?:rmb|cny|yuan)(?![a-z])|{_CURRENCY_NAMES}|折算币|本位币|原币|外币|本币|"
                           rf"美刀|[币圆円镑磅铢布盾郎索$€£¥₩₹]|(?<![a-z])(?:{_ISO})(?![a-z])")
_RATIO_ONLY = re.compile(r"(?:[x×÷/*]?[0-9]+(?:\.[0-9]+)?[%‰]?|[0-9]+[x×]|(?:缩小|放大|扩大)[0-9]+倍|[百千万]分之[0-9一二三四五六七八九十]+)")


def bare_scale(text, record=False):
    """Rule 3: only a scale is left once brackets, marks, currencies, 元, 块 and 单位 are removed.

    On a line with no transaction a cell that is only a ratio (x100, ÷100, /100,
    1%, 缩小100倍, 百分之一) counts too. On a record row one character alone
    (万, K, 分) is too little unless 元 or a bracket comes with it.
    """
    spaced, compact = normalize(text)
    # A plain number (9.99, -1,200.00, with spaces or tabs around) is a value, never a scale.
    if re.fullmatch(r"[+-]?[0-9][0-9,]*(?:\.[0-9]+)?|[+-]?\.[0-9]+", compact) or address(text):
        return False
    stripped = re.sub(r"\s+", "", _CURRENCY_ANY.sub(" ", spaced))
    rest = re.sub(r"元|块|单位|整|表|[^0-9a-z{0}]".format(_CJK), "", stripped)
    if not record:
        ratio = re.sub(r"[^0-9a-z{0}x×÷/*%‰.]".format(_CJK), "", stripped.replace("元", "").replace("单位", ""))
        if ratio and _RATIO_ONLY.fullmatch(ratio) and not re.fullmatch(r"[0-9.]+", ratio):
            return True
    if not rest:
        return False
    scale = (re.fullmatch(r"[十拾百佰千仟万萬亿億兆角分厘]+", rest)
             or re.fullmatch(rf"(?:thousands?|millions?|billions?|lakhs?|crores?|{_T2_WORDS}|000s?|'000)+", rest))
    if not scale:
        return False
    if record and len(rest) == 1 and not re.search(r"元|块|[(\[（【]", compact):
        return False
    return True


_BASE = re.compile(r"(?:人民币|rmb|cny)?(?:元|圆|yuan)?(?:整)?|人民币|rmb|cny")


def unknown_object(text):
    """Rule 4: an amount word with an assigning structure whose object is not a narrative one."""
    spaced, _ = normalize(text)
    units = _units()
    # The base unit or the default currency changes no figure (金额单位：元).
    return any(not units._narrative(m["obj"]) and not _BASE.fullmatch(m["obj"])
               for m in _ASSIGNED.finditer(_plain_numbers(spaced)))


# 每 and 各 reach a table's structure only before a structure or measure noun (每格, 各栏, 每笔);
# 每个站, 每人, 每月 count something else.
_STRUCTURE_NOUNS = r"格|栏|行|列|项|单位|表列|个数|笔|份|张"


def _structural_scope(plain):
    rest = re.sub(rf"(?:每|各)(?!{_STRUCTURE_NOUNS})", " ", plain)
    return bool(_units()._REGION_WORDS.search(rest) or _S_EXTRA.search(rest))


_UNIT_QUANTITY = re.compile(r"[0-9](?:[0-9,.]*)\s*(?:元|圆|块)")
_EQUATION = re.compile(r"[0-9][0-9,.]*\s*(?:[十百千万亿]?(?:元|圆|块))?\s*=\s*[0-9]")
# 币种：… labels are the currency reading's; only a functional currency is assigned here.
_CURRENCY_ASSIGNED = re.compile(rf"(?:本位币|记账币)\s*(?:为|是|[:=])\s*(?!人民币|rmb|cny)(?:{_CURRENCY_NAMES}|(?<![a-z])(?:{_ISO})(?![a-z])|外币)")
_COUNTING_V = re.compile(r"列示|表示|折算|换算|记载|填列|计")


@lru_cache(maxsize=65536)
def classes(text, record=False):
    """The rules 2 to 4 a cell meets: "T+R", "bare", "object".

    On a record row (``record``) an English scale or a ratio (T2, T3) pairs only
    with an amount word (M) or 单位, 口径. A foreign currency with no scale (T4,
    perhaps counted in: T5) pairs with an amount word; on a line with no
    transaction also with a scope word or a showing or converting word.
    Currency statements otherwise are the currency reading's.
    """
    hit = features(text)
    found = []
    scales = hit["T"]
    compact = normalize(text)[1]
    if record and "M" not in hit["R"] and not re.search("单位|口径|比例|倍率|倍数|系数|unit|uom", compact):
        scales = scales - {"T2", "T3"}
    currency_only = "T4" in scales and scales <= {"T4", "T5"}
    paired = "M" in hit["R"] or not record and ("S" in hit["R"] or _COUNTING_V.search(compact))
    if scales and hit["R"] and (not currency_only or paired):
        found.append("T+R")
    plain = _plain_numbers(normalize(text)[0])
    # A quantity with a unit beside an amount or scope word (每栏100元, 表列1=100元), an equation of
    # quantities (本笔5元=5000), an English scale beside a currency (Thousands of RMB), and on a line
    # with no transaction a currency assigned (本位币为美元, 记账本位币：美元).
    if (_UNIT_QUANTITY.search(plain) and ("M" in hit["R"] or _structural_scope(plain)) or _EQUATION.search(plain)
            or "T2" in hit["T"] and _CURRENCY_ANY.search(plain)
            or not record and _CURRENCY_ASSIGNED.search(plain)):
        found.append("T+R")
    if bare_scale(text, record):
        found.append("bare")
    if unknown_object(text):
        found.append("object")
    return found


# An address or code of hex digits, colons and dots (IPv4, IPv6, MAC, UUID) states nothing.
_ADDRESS = re.compile(r"[0-9a-f:.\-\s]+")


def address(text):
    spaced, compact = normalize(text)
    if not (compact and _ADDRESS.fullmatch(spaced)) or re.fullmatch(r"[+-]?[0-9][0-9,]*(?:\.[0-9]+)?", compact):
        return False
    # A hex letter, or at least two separators: 1:100 is a ratio, not an address.
    return bool(re.search(r"[a-f]", compact) or len(re.findall(r"[:.\-]", compact)) >= 2)


@lru_cache(maxsize=65536)
def suspect(text, record=False):
    """Whether a cell may state a unit by rules 2 to 4 (rule 1 is the former cue; rule 5 is two cells)."""
    if not (isinstance(text, str) and text.strip()) or address(text) or not prefilter(text):
        return False
    # 单位：元, 金额单位（人民币元）: the base unit changes no figure (as the former reading).
    if _units()._BASE_UNIT_CAPTION.fullmatch(normalize(text)[1].rstrip("。.")):
        return False
    return bool(classes(text, record))


_LEFT_END = re.compile(rf"(?:金额|数额|发生额|余额|款额|数字|数值|原值|表列|倍率|格|栏|amounts?|balance|figures?|values?|单位|口径|"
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


_SYMBOLS = re.compile(r"[$€£¥₩₹]")


# Code strings WA sets aside (real-case review of e40169b): a run of at least eight characters with no
# Chinese and no space, holding a digit and a letter or one of - _ @ = . / #, or eight digits or more
# (ref=202612100000123456@bank, 20261210-01-ab12, a serial number). A run naming an English scale or an
# ISO code as a word stays, and so does one right after a measure key's = or : (金额=10000000, unit=1000).
_CODE = re.compile(rf"[^\s{_CJK},，;；。、()（）\[\]【】]{{8,}}")
_CODE_KEY = re.compile(rf"(?:金额|数额|发生额|余额|单位|倍|乘|除|放大|缩小|系数|换算|折算|比例|尺度|面额|口径|"
                       rf"factor|multipl|units?|uom|ratio|scale|amount|amt)[^:=\s]{{0,6}}\s*[:=]\s*$")


def _code_string(match, text):
    token = match.group()
    if re.fullmatch(r"[0-9]{8,}", token):
        return True
    if not (re.search(r"[0-9]", token) and re.search(r"[a-z\-_@=./#]", token)):
        return False
    if re.search(rf"(?<![a-z])(?:{_ISO}|{_T2_WORDS}|thousands?|millions?|billions?)(?![a-z])", token):
        return False
    key = re.match(r"([a-z_]+)\s*[=:]", token)
    if key and (key.group(1) in _MEASURE_KEYS or any(part in key.group(1) for part in _MEASURE_KEY_PARTS)):
        return False
    return not (token[0] in "=:" and _CODE_KEY.search(text[:match.start()] + token[0]))


def strip_codes(text):
    """The cell with its code strings removed (see _CODE)."""
    spaced, _ = normalize(text)
    return _CODE.sub(lambda m: " " if _code_string(m, spaced) else m.group(), spaced)


@lru_cache(maxsize=65536)
def wa(text):
    """WA, the only release: a valid record row's cell that, once code strings, addresses, plain
    parameters, dates, the unassigned default currency and the closed non-unit words are removed,
    holds no number, numeral, unit or scale character, currency, scope word or scale of any kind."""
    text = strip_codes(text)
    spaced, _ = normalize(text)
    plain = _plain_numbers(spaced)
    for match in _DEFAULT.finditer(plain):
        if _DEFAULT_COUNTED.search(plain[:match.start()]):
            return False
    plain = _NON_UNIT.sub(" ", _DEFAULT.sub(" ", plain))
    if (re.search(rf"[0-9{_NUMERALS}元圆圓块角分厘十拾百佰千仟万萬亿億兆]", plain) or _T4.search(plain)
            or _SYMBOLS.search(plain)):
        return False
    hit = features(text)
    # An amount word assigned an unknown object (金额为里拉, 金额为筹码) is no narrative either.
    return (not (hit["T"] or "S" in hit["R"]) and not unknown_object(text)
            and _units().record_scope(text) == "none")
