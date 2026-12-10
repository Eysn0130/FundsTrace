"""Whether a unit cue the former reading found in a record row is only a closed narrative phrase (R1).

Advisor's rulings of 2026-12-10 on 8b303ad and 0fea448: unit-statement-reading-v1
releases affirmatively. A cell's cue is released when the former reading's cues
(table_movement_units._statement and _note_unit_cue, called unchanged) find
nothing in either of two readings of the cell:

- every closed narrative phrase removed whole (以实际为准, 不足以, 可以 …);
- every phrase holding 以 other than 以X为准/主 cut back to that single 以
  (予以列示 → 以列示), so a 以 the former cue reads is never taken away.

以X为准 and 以X为主 count as phrases only when X is on a closed list (实际,
账户余额, 银行系统记录 … ; advisor's ruling on d8d2273). Both readings must also be
pure once the phrases and conditional words are gone: no digit or numeral, no
letter, no unit, scale, currency or operator character, no scale or measure word
(see _IMPURE). One plain parameter chain may stand (see _CHAIN). Anything else
reads exactly as the former reading.

Pure functions over text; no state, no configuration.
"""
import re
import unicodedata
from decimal import Decimal
from functools import lru_cache

from . import table_import as source

# The closed narrative phrases (advisor's list of 2026-12-10). Each is Chinese only.
NARRATIVE_OBJECTS = ("实际", "实际扣款", "实际到账", "实际入账", "实际金额", "账户余额", "银行记录", "银行系统记录",
                     "系统记录", "银行流水", "对账单", "次日对账单")
_OBJECT_PHRASE = re.compile("以(?:" + "|".join(sorted(NARRATIVE_OBJECTS, key=len, reverse=True)) + ")为[准主]")
_YI_PHRASES = ("不足以", "足以", "可以", "难以", "予以", "加以", "用以", "借以", "据以", "以便", "以免", "以及", "所以", "得以")
_YI = re.compile("|".join(_YI_PHRASES))
NARRATIVE_PHRASES = (_OBJECT_PHRASE.pattern, *_YI_PHRASES)

# Currency names a released cell must not hold: the reader's, and common ones it does not read.
_CURRENCY_NAMES = tuple(sorted({name for name in source._CURRENCY if not name.isascii()} | {
    "卢比", "里拉", "里亚尔", "迪拉姆", "克朗", "林吉特", "雷亚尔", "第纳尔", "兹罗提", "谢克尔", "比索", "兰特", "卢布", "法郎",
    "马克", "韩元", "台币", "泰铢", "越南盾", "美刀", "日圆", "円", "美金", "欧元", "英镑", "港币"}, key=len, reverse=True))


def _units():
    from . import table_movement_units
    return table_movement_units


def _remove_objects(text):
    return _OBJECT_PHRASE.sub("", text)


# Conditional narrative words (real-case review of 558d882): 人民币 (RMB, CNY) and 计量 are removed in both
# readings, but only from a cell that holds no number, no unit or scale character, no other currency, no
# letters but a standalone RMB or CNY, and where neither word touches 以, 按, 为, 是, 单位, 计价 or a
# measure label's colon (金额以人民币计, 单位：人民币元, 计量:10000 keep the former rule).
_CONDITIONAL = re.compile(r"人民币|(?<![a-zA-Z])(?:RMB|CNY|rmb|cny)(?![a-zA-Z])|计量")
_ASSIGNING_BEFORE = re.compile(r"(?:以|按|为|是|单位|计价|(?:单位|计价|计量|金额|币种|货币|币别|口径)\s*[:：])\s*$")
_ASSIGNING_AFTER = re.compile(r"^\s*(?:以|按|为|是|单位|计价|[:：])")
_NUMERAL = re.compile(r"[0-9０-９零〇一二两三四五六七八九十壹贰貳叁參肆伍陆陸柒捌玖拾]")
_UNIT_CHARS = re.compile(r"[元圆圓块角分厘毛毫仙十拾百佰千仟万萬亿億兆]")


def _conditional_cell(text):
    if _NUMERAL.search(text) or _UNIT_CHARS.search(text):
        return False
    rest = _CONDITIONAL.sub(" ", text)
    if re.search(r"[币幣]", rest) or any(name in rest for name in _CURRENCY_NAMES) or re.search(r"[a-zA-Z]", rest):
        return False
    return all(not _ASSIGNING_BEFORE.search(text[:m.start()]) and not _ASSIGNING_AFTER.search(text[m.end():])
               for m in _CONDITIONAL.finditer(text))


def readings(text):
    """The two readings the cues are run on: phrases removed whole, and 以 phrases cut back to 以;
    in a cell that allows it, 人民币 and 计量 removed from both."""
    removed = _remove_objects(text)
    if _CONDITIONAL.search(removed) and _conditional_cell(text):
        removed = _CONDITIONAL.sub("", removed)
    return _YI.sub("", removed), _YI.sub("以", removed)


# What is left of a reading must be pure (advisor's ruling on d8d2273).
_IMPURE = re.compile(
    r"[0-9０-９a-zA-Zａ-ｚＡ-Ｚ零〇一二两三四五六七八九十廿卅百千万亿半壹贰貳叁參肆伍陆陸柒捌玖拾佰仟萬億兆"
    r"元圆圓块角分厘毛毫仙币幣$€£¥₩₹＄￥￡×÷*＊/／%％+＋=＝‰‱㌫㌦卌兩镑铢盾欧刀钱塊釐翻番双]"
    r"|倍|折|成|缩|扩|放大|小数|位|减|乘|除|单位|口径|计价|列示|表头|附注|先令|便士|对开|筹码|外汇"
    r"|(?:金额|余额|发生额|人民币|计量)[美港日澳英韩]")
_NAMED_AFTER = re.compile(r"(?:金额|余额|发生额|人民币|计量)[美港日澳英韩]")
# Any character Unicode reads as a number, a currency or maths symbol, or a letter other than a CJK
# ideograph (advisor's ruling on ad5a203), after NFKC.
_CJK = ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF), (0x20000, 0x2A6DF), (0x2A700, 0x2EBEF),
        (0x2EBF0, 0x2EE5F), (0x2F800, 0x2FA1F), (0x30000, 0x3134F), (0x31350, 0x323AF))


def _impure_char(char):
    category = unicodedata.category(char)
    if category[0] == "N" or category in {"Sc", "Sm"}:
        return True
    return category[0] == "L" and not any(low <= ord(char) <= high for low, high in _CJK)


# Exceptions (advisor's rulings on d8d2273, 13b3a95 and ad5a203), each removed at most once:
# - a whitespace-free parameter chain of two or more key=value links joined by @, keys of six or more
#   letters starting lowercase and naming no measure (any case), values of eight or more letters or
#   digits (no decimal point) whose digits hold three different ones, after a slash, a space or the cell start and before a space or the end;
# - a reference number: three or more uppercase-or-digit segments joined by -, twelve characters or
#   more, segments mixing uppercase and digits starting with a letter and holding two letters or more
#   (at least one such), one of six digits or more, none like 10K or W100, no currency code and none of
#   HK, US, EU, JP, GB, RM inside,
#   right after a Chinese character, a space or a slash and before a space or the end;
# - a slash between two Chinese characters (某某/某某) is a separator, not division; so is one that
#   starts what is left (it followed a removed phrase, which ends in 准 or 主, or the cell start).
_CHAIN = re.compile(r"(?:/|(?<=\s)|^)(?P<chain>[a-z][A-Za-z]{5,}=[0-9A-Za-z]{8,}(?:@[a-z][A-Za-z]{5,}=[0-9A-Za-z]{8,})+)"
                    r"(?=\s|$)")
_CHAIN_KEY_WORDS = ("amount", "unit", "scale", "factor", "rate", "ratio", "mult", "price", "fee", "balance",
                    "times", "denom", "base", "coef", "div", "per", "value", "sum", "yuan", "scalar", "zoom",
                    "thousand", "million", "billion", "danwei", "beilv", "dollar", "shrink", "expand")
# Two-letter currency prefixes a reference number must not hold (a closed list; real-case review of f1df3b0).
_CURRENCY_PREFIXES = ("HK", "US", "EU", "JP", "GB", "RM")
_SCALE_SEGMENT = re.compile(r"\d+[KWMXEkwmxe]\d*|[KWMXEkwmxe]\d+")
_REFERENCE = re.compile(r"(?:(?<=[一-鿿])|(?<=\s)|/)(?P<ref>[0-9A-Z]+(?:-[0-9A-Z]+){2,})(?=\s|$)")
_HAN_SLASH = re.compile(r"(?:(?<=[一-鿿])|^)[/／](?=[一-鿿])")


def _plain_chain(match):
    links = [link.split("=", 1) for link in match["chain"].split("@")]
    plain = (not any(word in key.lower() for key, _ in links for word in _CHAIN_KEY_WORDS)
             and all(len(set(re.sub(r"\D", "", value))) >= 3 for _, value in links))
    return " " if plain else match.group()


def _plain_reference(match):
    ref = match["ref"]
    parts = ref.split("-")
    mixed = [part for part in parts if re.search("[A-Z]", part) and re.search("[0-9]", part)]
    plain = (len(ref) >= 12 and mixed
             and all(part[0].isalpha() and len(re.findall("[A-Z]", part)) >= 2 for part in mixed)
             and any(part.isdigit() and len(part) >= 6 for part in parts)
             and not any(_SCALE_SEGMENT.fullmatch(part) for part in parts)
             and not any(code in ref for code in (*source._ISO_CURRENCIES, *_CURRENCY_PREFIXES, "RMB", "CNY")))
    return " " if plain else match.group()


def pure(rest):
    """Whether what is left of a reading holds nothing that could state or change an amount."""
    rest = _CHAIN.sub(_plain_chain, rest, count=1)
    rest = _REFERENCE.sub(_plain_reference, rest, count=1)
    rest = _HAN_SLASH.sub(" ", rest)
    if _IMPURE.search(rest):
        return False
    rest = unicodedata.normalize("NFKC", rest)
    return not (_IMPURE.search(rest) or any(map(_impure_char, rest)) or any(name in rest for name in _CURRENCY_NAMES))


@lru_cache(maxsize=65536)
def release(text):
    """Whether, in both readings of the cell, what is left is pure and the former cues find nothing."""
    if not isinstance(text, str):
        return False
    whole, kept = readings(text)
    if whole == text:
        return False  # no closed phrase or conditional word at all
    if _NAMED_AFTER.search(text):
        return False  # 人民币美… : the conditional word is gone from the readings, so look at the cell
    units = _units()
    return all(pure(rest) and not (units._statement(rest) or units._note_unit_cue(rest)) for rest in (whole, kept))
