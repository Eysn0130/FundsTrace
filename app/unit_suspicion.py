"""Whether a unit cue the former reading found in a record row is only a closed narrative phrase (R1).

Advisor's rulings of 2026-12-10 on 8b303ad and 0fea448: unit-statement-reading-v1
releases affirmatively. A cell's cue is released when the former reading's cues
(table_movement_units._statement and _note_unit_cue, called unchanged) find
nothing in either of two readings of the cell:

- every closed narrative phrase removed whole (以实际为准, 不足以, 可以 …);
- every phrase holding 以 other than 以X为准/主 cut back to that single 以
  (予以列示 → 以列示), so a 以 the former cue reads is never taken away.

以X为准 and 以X为主 count as phrases only when X passes an object probe: X holds
no digit, letter, unit, scale or currency character or name, and the former
reading recognises no unit in 金额以X计, 金额单位为X or 金额按X列示. Anything
else reads exactly as the former reading; no string is set aside and no
further check is added.

Pure functions over text; no state, no configuration.
"""
import re
from decimal import Decimal
from functools import lru_cache

from . import table_import as source

# The closed narrative phrases (advisor's list of 2026-12-10). Each is Chinese only.
_OBJECT_PHRASE = re.compile(r"以(?P<object>[一-鿿]{1,8}?)为(?:准|主)")
_YI_PHRASES = ("不足以", "足以", "可以", "难以", "予以", "加以", "用以", "借以", "据以", "以便", "以免", "以及", "所以", "得以")
_YI = re.compile("|".join(_YI_PHRASES))
NARRATIVE_PHRASES = (_OBJECT_PHRASE.pattern, *_YI_PHRASES)

_OBJECT_FORBIDDEN = re.compile(r"[0-9a-zA-Z０-９Ａ-Ｚａ-ｚ元圆圓块角分厘毛毫仙十拾百佰千仟万萬亿億兆币幣]")
# Currency names an object must not hold: the reader's, and common ones it does not read.
_CURRENCY_NAMES = tuple(sorted({name for name in source._CURRENCY if not name.isascii()} | {
    "卢比", "里拉", "里亚尔", "迪拉姆", "克朗", "林吉特", "雷亚尔", "第纳尔", "兹罗提", "谢克尔", "比索", "兰特", "卢布", "法郎",
    "马克", "韩元", "台币", "泰铢", "越南盾", "美刀", "日圆", "円", "美金", "欧元", "英镑", "港币"}, key=len, reverse=True))


def _units():
    from . import table_movement_units
    return table_movement_units


def _recognised(claim):
    """Whether a parsed statement names a unit the former reading knows (a scale, a minor unit, a currency)."""
    if not claim or not claim[2]:
        return False
    unit = re.sub(r"(?:计|列示)$", "", claim[2])
    return (unit in source._UNIT or unit in _units().MINOR_UNITS or unit in source._CURRENCY
            or unit.upper() in source._ISO_CURRENCIES)


@lru_cache(maxsize=4096)
def narrative_object(object_text):
    """The object probe: X of 以X为准/主 is a narrative object, never a unit or currency."""
    if _OBJECT_FORBIDDEN.search(object_text) or any(name in object_text for name in _CURRENCY_NAMES):
        return False
    units = _units()
    for probe in (f"金额以{object_text}计", f"金额单位为{object_text}", f"金额按{object_text}列示"):
        if units._note_unit_cue(probe) or _recognised(units._statement(probe)):
            return False
    return True


def _remove_objects(text):
    return _OBJECT_PHRASE.sub(lambda m: "" if narrative_object(m["object"]) else m.group(), text)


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


@lru_cache(maxsize=65536)
def release(text):
    """Whether the former cues find nothing in either reading of the cell (see the module)."""
    if not isinstance(text, str):
        return False
    whole, kept = readings(text)
    if whole == text:
        return False  # no closed phrase at all
    units = _units()
    return not any(units._statement(rest) or units._note_unit_cue(rest) for rest in (whole, kept))
