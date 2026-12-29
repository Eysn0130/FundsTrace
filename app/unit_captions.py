"""Units written beside a table and not in its headings (2026-12-29): 单位 | 万元 in two cells, 单位 above 万元, 万元 alone,
（万元）, 交易明细（万元）, 打印日期：… 单位：万元, and the same in the name of the sheet, the file, a folder or the archive.

Each was passed over unless one cell wrote 单位：万元, and the amounts counted ten thousand times too small without a word.
A caption with 单位 beside or above its word is the unit of the table below it; every other one makes the rows wait
with the question about the unit. 元 changes no figure and holds nothing.
"""
import re
import unicodedata
from bisect import bisect_right

from . import table_import as source

YUAN, PLAIN, ASK = "yuan", "plain", "ask"
_LABEL = re.compile(r"(?:交易|记账)?(?:金额|货币|计量|数额)?[单單]位[:：]?|unit[:：]?", re.I)
_SMALL = re.compile(r"(?:人民[币幣]|rmb|cny)?([元圆圓分角厘])", re.I)
_LEAD = r"(?:交易|记账)?(?:金额|货币|计量|数额)?[单單]位"
# 余额单位：万元 is the unit of one column and is read as such elsewhere.
_IN_TEXT = re.compile(r"(?:(?<![\u4e00-\u9fff])|(?<=明细)|(?<=流水)|(?<=清单)|(?<=账单)|(?<=报表)|(?<=记录))" + _LEAD + r"\s*(?:[:=]|为|是)?\s*[(\[]?([^\s,;。()\[\]:=]{1,12})[)\]]?(?=$|[\s,;。)\]])")
_BRACKET = re.compile(r"[(\[【]\s*(?:in\s+)?([^()\[\]【】]{1,24}?)\s*[)\]】]", re.I)
_TAIL = re.compile(r"(?:(?<![\d\s:,\-_—、/|])[\s:,\-_—、/|]+|(?<=明细)|(?<=流水)|(?<=清单)|(?<=账单)|(?<=记录)|(?<=报表))([^\s:,\-_—、/|()\[\]]{1,12}|(?:usd|rmb|cny|hkd|eur)\s*'?0{3}s?)$", re.I)
_TITLE = re.compile("明细|流水|[账帐]单|清单|记录|报表|交易|statement|transactions?", re.I)
# What stands right before a word that is somebody's name: 户名：万元, 客户经理 | 万元.
_WHOSE = re.compile(r"(?:名|名称|经理|人|员|姓名|公司|商户|客户|机构|网点|地址|摘要|备注|用途|附言|商品|品名|机型)\s*[:：]?\s*$")
_MAY = re.compile(r"[单單]位|unit|[十百千万亿萬億角分厘]|0{3}|thousand|million|billion|(?<![a-z])k(?![a-z])", re.I)


def _flat(cell):
    text = source._raw(cell)
    return re.sub(r"[‘’`]", "'", unicodedata.normalize("NFKC", text)).strip() if isinstance(text, str) else ""


def word(text):
    """The unit a text names and nothing else, as the reader of unit columns writes it; "" for any other."""
    text = re.sub(r"\s", "", text).rstrip("。.")
    text = text[1:-1] if re.fullmatch(r"[(\[【].+[)\]】]", text) else text
    text = re.sub("^(?:" + _LEAD + ")[:=]?", "", text)
    if match := _SMALL.fullmatch(text):
        return source._unit_word(match[1])
    if re.fullmatch(r"(?:[a-z]{3}|[$¥￥€£])?'?0{3}'?s?", text, re.I):
        return "000" + text.lower().split("0")[0].strip("'")  # USD 000s, '000: so many thousands
    found = "" if text.lower() in {"k", "w"} else source._scaled_unit(text)
    return source._unit_word(found) if found else ""


def _kind(unit, beside):
    return YUAN if source._UNIT.get(unit) == 1 else PLAIN if beside and unit in source._UNIT else ASK


def _spoken_in(text, named=False):
    """(kind, unit) of a title or a line that names a unit among other words, or None."""
    for match in _IN_TEXT.finditer(text):
        if unit := word(match[1]):
            return _kind(unit, True), unit
    for match in _BRACKET.finditer(text):
        before = text[:match.start()].rstrip()
        if (unit := word(match[1])) and not before[-1:].isdigit() and not _WHOSE.search(before):
            return _kind(unit, False), unit
    if (match := _TAIL.search(text)) and (unit := word(match[1])) and unit not in {"分", "角", "厘"} and not _WHOSE.search(text[:match.start(1)].rstrip(" :,-_—、/|")):
        return _kind(unit, False), unit
    return None


def of_name(name):
    """(kind, unit) that the name of a sheet, file, folder or archive writes, or None. A name alone settles nothing."""
    text = re.sub(r"(?:\.(?:csv|tsv|txt|xlsx?|xlsm|zip|rar|7z|pdf|html?))+$", "", unicodedata.normalize("NFKC", name or ""), flags=re.I).strip()
    if len(text) < 2 or not _MAY.search(text):
        return None
    unit = word(text)
    found = (_kind(unit, False), unit) if unit and unit not in {"分", "角", "厘"} else _spoken_in(text)
    return found and ((YUAN if found[0] == YUAN else ASK), found[1])


def of_row(row, below=()):
    """{column from 1: (kind, unit)} for the captions one line writes; ``below``: the next line that writes anything."""
    texts = [_flat(cell) for cell in row]
    filled = [at for at, text in enumerate(texts) if text]
    found = {}
    if not any(_MAY.search(texts[at]) for at in filled):
        return found
    for place, at in enumerate(filled):
        text = texts[at]
        if len(text) > 80 or not _MAY.search(text) and not _LABEL.fullmatch(text):
            continue
        if _LABEL.fullmatch(re.sub(r"\s", "", text)):
            beside = texts[filled[place + 1]] if place + 1 < len(filled) else ""
            if unit := word(beside):
                found[at + 1] = found[filled[place + 1] + 1] = _kind(unit, True), unit
            elif not beside or len(filled) > 1:
                under = [_flat(cell) for cell in below]
                own = under[at] if at < len(under) else ""
                alone = [value for value in under if value]
                if unit := word(own or (alone[0] if len(alone) == 1 else "")):
                    found[at + 1] = _kind(unit, True), unit
            continue
        if at + 1 in found:
            continue
        before = texts[filled[place - 1]] if place else ""
        if unit := word(text):
            stated = bool(re.match(r"[(\[]?\s*" + _LEAD, text))
            if stated or not (_WHOSE.search(before) or re.fullmatch(r"[-+]?\d[\d,]{0,11}(?:\.\d+)?", before)):
                found[at + 1] = _kind(unit, stated), unit
        elif spoken := _spoken_in(text):
            # 额度(万元) among other headings names the unit of its own column.
            if len(filled) < 3 or _TITLE.search(text) or re.search("[单單]位", text):
                found[at + 1] = spoken
    return found


def collect(rows, first, boundaries, maps, names, included, speaks, records, sums):
    """``({region: [(place, column, unit, plain)]}, the cells read here)``.

    ``speaks(line, column, region)``: whether a cell below a heading may speak for the table; ``records(line, region)``:
    whether the line is a payment; ``sums``: the fields of sums."""
    read, captions = set(), {region: [] for region in boundaries}
    above = {region: [] for region in boundaries}
    for number, row in enumerate(rows, 1):
        if not row or number in captions or included is not None and number not in included:
            continue
        if not any(isinstance(source._raw(cell), str) and _MAY.search(unicodedata.normalize("NFKC", source._raw(cell))) for cell in row):
            continue
        below = next((rows[at] for at in range(number, min(number + 3, len(rows))) if at + 1 not in captions
                      and any(source._text(cell) for cell in rows[at] or ())), ())
        region = boundaries[max(bisect_right(boundaries, number) - 1, 0)]
        found = {column: said for column, said in of_row(row, below).items() if number < region or speaks(number, column, region)}
        read.update((number, column) for column in found)
        following = boundaries[at] if (at := bisect_right(boundaries, number)) < len(boundaries) else None
        heads = following is not None and not any(records(line, region) for line in range(number + 1, following)) if number > region else True
        for column, said in {said: (column, said) for column, said in found.items()}.values():
            if heads:
                above[region if number < region else following].append((number, column, said))
            if number > region:
                captions[region].append((number, column, said, heads))
    result, start = {}, [*map(source._text, rows[first])]
    for region in boundaries:
        told = above[region]
        if not told and region != boundaries[0]:
            # A heading printed again goes on under the first caption; another table may.
            same = [*map(source._text, rows[region - 1])] == start
            told = [(number, column, (kind if same or kind == YUAN else ASK, unit)) for number, column, (kind, unit) in above[boundaries[0]]]
        head = {unit for _, _, (_, unit) in told}
        items = [item for field in sums for item in maps[region].get(field, ())]
        own = {source._unit_word(item["unit"]) if item.get("unit") != "元/默认基础单位" else "" for item in items}
        inside = [(number, column, said) for number, column, said, heads in captions[region]
                  if said[1] not in head and not (heads and told) and not (said[0] == YUAN and not head)]
        # A name is asked about only where the table itself names no unit.
        stated = told or any(own) or any(maps[region].get(field + "_unit") for field in sums)
        every = [*told, *inside, *(() if stated else (("", label, said) for label, said in names))]
        scaled = [entry for entry in every if entry[2][0] != YUAN]
        if not scaled or own == {unit for _, _, (_, unit) in scaled} and len(own) == 1:
            continue
        units = {unit for _, _, (_, unit) in every if unit}
        plain = len(units) == 1 and any(kind == PLAIN for _, _, (kind, _) in told)
        result[region] = [(number, column, unit, plain) for number, column, (_, unit) in (scaled[:1] if plain else scaled)]
    return result, read
