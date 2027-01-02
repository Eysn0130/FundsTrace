"""Units written beside a table and not in its headings (2026-12-29): 单位 | 万元 in two cells, 单位 above 万元, 万元 alone,
（万元）, 交易明细（万元）, 打印日期：… 单位：万元, and the same in the name of the sheet, the file, a folder or the archive.

Each was passed over unless one cell wrote 单位：万元, and the amounts counted ten thousand times too small without a word.
A caption with 单位 beside or above its word is the unit of the table below it; every other one makes the rows wait
with the question about the unit. 元 changes no figure and holds nothing.
"""
import functools
import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal

from . import native, statement_currency, table_import as source, unit_statement_reading

YUAN, PLAIN, ASK = "yuan", "plain", "ask"
# 本表单位万元, 表内所有金额单位均为万元: words of the table before the label, 均 behind it.
_TABLE = r"(?:(?:[本全该此整]?[表页頁]|以[下上]|[下上]列|上述|报表|明细|流水)(?:[中内內里裡])?(?:的|各项|各|所有|全部)?|所有|全部|各项)?"
_ALL = r"(?:均|都|皆|全部|统一|統一|一律)?"
_LEAD = _TABLE + r"(?:交易|记账)?(?:金额|货币|计量|数额)?(?:的)?[单單単]位" + _ALL
_LABEL = re.compile("(?:" + _LEAD + r")[:：]?|unit[:：]?", re.I)
_SMALL = re.compile(r"(?:人民[币幣]|rmb|cny)?([元圆圓分角厘])", re.I)
# 余额单位：万元 is the unit of one column and is read as such elsewhere.
_IN_TEXT = re.compile(r"(?:(?<![\u4e00-\u9fff])|(?<=明细)|(?<=流水)|(?<=清单)|(?<=账单)|(?<=报表)|(?<=记录))" + _LEAD + r"\s*(?:[:=]|[为為]|是)?\s*[(\[]?([^\s,;。()\[\]:=]{1,12})[)\]]?(?=$|[\s,;。)\]])")
_BRACKET = re.compile(r"[(\[【]\s*(?:in\s+)?([^()\[\]【】]{1,24}?)\s*[)\]】]", re.I)
_TAIL = re.compile(r"(?:(?<![\d\s:,\-_—、/|])[\s:,\-_—、/|]+|(?<=明细)|(?<=流水)|(?<=清单)|(?<=账单)|(?<=记录)|(?<=报表))([^\s:,\-_—、/|()\[\]]{1,12}|(?:[a-z]{3})\s*'?0{3}s?)$", re.I)
_TITLE = re.compile("明细|流水|[账帐]单|清单|记录|报表|交易|statement|transactions?", re.I)
_STATEMENT = re.compile("(?:[单單単]位|明细|流水|[账帐]单|清单|记录|报表|statement|transactions?)$", re.I)
# What stands right before a word that is somebody's name: 户名：万元, 客户经理 | 万元.
_WHOSE = re.compile(r"(?:(?:名|名称|经理|人|员|姓名|公司|商户|客户|机构|网点|地址|摘要|备注|用途|附言|商品|品名|机型)\s*[:：]|(?:户名|姓名|角色|经理|柜员|联系人|经办人?|操作员|制表人?)\s*)$")
_MAY = re.compile(r"[单單単]位|unit|省略|略去|舍去|(?:非|不是)(?:人民[币幣])?[元圆圓]|[十百千万亿萬億角分厘]|0{3}|thousand|million|billion|(?<![a-z])(?:k|mm|mn|bn)(?![a-z])|円", re.I)
# USD mm, CNY 10K, RMB 10,000, x1000: a scale beside a currency's letters. The figures alone are a sum where another cell stands beside.
_FACTOR = re.compile(r"(?:[a-z]{3}(?:in)?(?:mm|mn|bn|k|\d+k|1,?0{3}|10,?0{3}|1,?0{3},?0{3})|[x×*]1,?0{3}(?:,?0{3})?|[百千万]+円)", re.I)
_THOUSAND = re.compile(r"(?:in)?(?:(?:rmb|cny|yuan)(?:in)?thousands?|thousands?(?:of)?(?:rmb|cny|yuan|renminbi))", re.I)
_IN_ENGLISH = re.compile(r"(?:^|[\s,;(])unit\s*[:=]\s*([a-z0-9,' ]{1,24}?)\s*\)?$", re.I)
_FOR_UNIT = re.compile(r"(?:^|[\s,;:(])(?:(?:交易|记账)?金额)?以\s*([^\s,;:()]{1,8}?)\s*[为為][单單単]位(?![\u4e00-\u9fff])")
# A scale: 万元, 千, W, thousand, 10,000. 虚构万家公司 and K12 hold none.
_SCALE = (r"(?:[十百千万亿萬億]+\s*(?:[元圆圓]|人民[币幣]|美[元金]|[港欧日韩][币元])?(?!(?!计)[\u4e00-\u9fff])|(?<![a-z0-9])[kw](?![a-z0-9])|thousand|million|billion"
          r"|(?<![\d,.])10{0,2}(?:,?0{3}){1,3}(?![\d.])|(?<![a-z])(?:mm|mn|bn)(?![a-z]))")
# 单位 or unit beside a scale in words nobody here understands: never passed over.
_VAGUE = re.compile(r"(?:(?:(?<![\u4e00-\u9fff])|(?<=[:：]))" + _LEAD + r"\s*(?:[:=]|[为為是系暂按以用]|\s|$)|(?<![a-z])units?\s*(?:[:=]|$))[^,;。]{0,16}?" + _SCALE
                    + "|" + _SCALE[:-1] + r"|[十百千万亿萬億]+[元圆圓])\s*[为為][单單単]位|(?:expressed|stated|shown|amounts?)\s+in\s+(?:[a-z]{3}\s+)?(?:thousands|millions|billions)", re.I)
# 数据单位均为万元, 单位“万元”, 单位（人民币）：万元, 金额均为万元: whatever stands between, the line ends in the unit.
_AT_THE_END = re.compile(r"(?:[单單単]位|金[额額])(?:[^\d,;元圆圓]{0,10}[^\d,;元圆圓十百千万亿萬億一二三四五六七八九两兩几幾数壹贰叁肆伍陆柒捌玖拾])?([十百千万亿萬億]+[元圆圓])[整计計]?(?:\W*(?:人民[币幣]|rmb|cny))?\W*$", re.I)
# Words that change what a figure is worth, or name a unit.
_LEFT_OUT = r"(?:省略|略去|舍去|隐去|去掉|不列|未列|不显示|未显示)"
_CUT = (r"(?:尾数|末尾|[后末][一二两三四五六\d]+位|[十百千万]位以下|小数点|0{3}).{0,6}?" + _LEFT_OUT + r"|" + _LEFT_OUT + r".{0,3}?(?:尾数|末尾|[后末]?[一二两三四五六\d]+位|[十百千万]位|小数点|0{3})"
        r"|[后末][两二2]位(?:为|是|系)(?:小数|角|分)|(?:不含|不带|无|没有)小数点|(?:非|不是|并非)(?:人民[币幣])?[元圆圓]")
# 倍数：1000 and 量级：千 multiply every figure; 开户行：, 流水号： and 编制单位： say nothing of any.
_SCALING = re.compile("倍|系数|比例|量级|位数")
_FIGURES = re.compile("[单單単]位|[额額]|[币幣]|数字|数据|[本下上全]表|表[中内]|借方|贷方|收入|支出|" + _SCALING.pattern)
_BODY = re.compile("(?:编制|编报|填报|填制|报送|制表|开户|往来|对方|收款|付款|委托|使用|所属|主管|经办|核算|会计|记账)[单單単]位$")
_OF_A_UNIT = re.compile(r"[元圆圓角分厘十百千万亿萬億]|\d|(?<![a-z])(?:k|w|mm|mn|bn)(?![a-z])|thousand|million", re.I)
_SCALE_ALONE = re.compile(r"[十百千万亿萬億]+|'?0{3}|k|w|mm|mn|bn", re.I)
_OF_FIGURES = re.compile(_CUT + r"|[单單単]位(?!名|代码|编号)|[乘除]以?|倍|[百千万亿萬億]+[元圆圓]|0{3}$|^'0{3}|以[^:]{0,3}[元圆圓角分厘十百千万亿萬億][^:]{0,2}计|[为以按是][分角厘](?![行部])|(?<![a-z])(?:thousand|million)", re.I)
_ONE_VALUE = re.compile(r"(?:[^:]*:)?[¥￥]?[-+]?\d[\d,]*(?:\.\d+)?(?:[-~至]\d[\d,]*(?:\.\d+)?)?[百千万亿萬億]*[元圆圓]?")
_YUAN_BESIDE = re.compile(r"(?<=[元圆圓分角厘])[(\[]?(?:人民[币幣]|rmb|cny)[)\]]?$", re.I)


_APOSTROPHES = re.compile(r"[‘’`]")
_PRECISION_NOTE = re.compile(r"[(（\[【]\s*精确到分\s*[)）\]】]")
_UNIT_SEMICOLON = re.compile(r"([单單単]位|(?<![a-z])unit)\s*;", re.I)
_ROW_COUNT = re.compile(r"(合计|总计|共计)\s*[:：]?\s*(\d{1,7})\s*([笔条])")


def _flat(cell):
    text = source._raw(cell)
    if not isinstance(text, str):
        return ""
    # (精确到分) says how the sums are written, 合计 23 笔 how many rows there are.
    text = _APOSTROPHES.sub("'", unicodedata.normalize("NFKC", text)).strip()
    text = _PRECISION_NOTE.sub("", text)
    text = _UNIT_SEMICOLON.sub(r"\1:", text)  # 单位；万元 is written for 单位：万元.
    return _ROW_COUNT.sub(r"\1\2\3", text)


def word(text, stated=False):
    """The unit a text names and nothing else, as the reader of unit columns writes it; "" for any other. ``stated``:
    单位 stands beside or above it, and 人民币 is then the yuan."""
    return (_word if len(text) <= 64 else _word.__wrapped__)(
        text, stated, unit_statement_reading.version(), source._read_spelling(1))


@functools.lru_cache(4096)
def _word(text, stated, _version, _spelling):
    text = re.sub(r"\s", "", text).rstrip("。.")
    text = text[1:-1] if re.fullmatch(r"[(\[【].+[)\]】]", text) else text
    text, labels = re.subn("^(?:" + _LEAD + ")[:=]?", "", text)
    if (stated or labels) and re.fullmatch("人民[币幣]|rmb|cny", text, re.I):
        return source._unit_word("元")
    text = _YUAN_BESIDE.sub("", text)
    if _THOUSAND.fullmatch(text):
        return source._unit_word("千元")
    if _FACTOR.fullmatch(text) and (not re.match("[A-Za-z]{3}", text) or text[:3].upper() in source._ISO_CURRENCIES | {"RMB"}):
        return text.lower()
    if match := _SMALL.fullmatch(text):
        return source._unit_word(match[1])
    match = re.fullmatch(r"([a-z]{3}|[$¥￥€£])?('?)0{3}'?(s?)", text, re.I)
    if match and (match[2] or match[3]) and (not match[1] or not match[1].isalpha() or match[1].upper() in source._ISO_CURRENCIES | {"RMB"}):
        return "000" + (match[1] or "").lower()  # USD 000s, '000: so many thousands; BOB000 and 000 are codes
    found = "" if text.lower() in {"k", "w"} else source._scaled_unit(text)
    return source._unit_word(found) if found else ""


def _kind(unit, beside):
    return YUAN if source._UNIT.get(unit) == 1 else PLAIN if beside and unit in source._UNIT else ASK


def _qualified(rest, unit):
    """Whether what a cell writes beside its caption says more of the figures than the caption does: 单位：元，尾数三位省略,
    金额单位：分，余额单位：元, 单位：人民币元，本表金额非元. The same unit once more says nothing new, nor does a sum or a name."""
    for part in re.split(r"[\s;。()\[\]【】|、/]+|(?<!\d),|,(?!\d)", rest):
        label, colon, value = part.partition(":")
        if _ONE_VALUE.fullmatch(part) and not _SCALING.search(label) and not _SCALE_ALONE.fullmatch(part):
            continue
        if re.search(_CUT, part):
            return True
        if colon and (not _FIGURES.search(label) or _BODY.search(label) or _WHOSE.search(label + ":") or not _OF_A_UNIT.search(value)):
            continue
        if _OF_FIGURES.search(part) or _SCALE_ALONE.fullmatch(part) or _SCALING.search(label):
            said = re.fullmatch(r".*[单單単]位" + _ALL + r"[:=为為是]*(.+)", part)
            if word(said[1] if said else part, True) != unit:
                return True
    return False


def _twice(before, unit):
    """Whether 单位 names another unit before this one: 单位：分（元）, 单位：万元/元."""
    return bool(re.search("[单單単]位", before)) and _qualified(before, unit)


def _words_spoken(text, named=False):
    """What _spoken_in reads in the words this program knows."""
    for match in (*_IN_TEXT.finditer(text), *_IN_ENGLISH.finditer(text), *_FOR_UNIT.finditer(text)):
        if unit := word(match[1], True):
            return (ASK, text) if _qualified(text[:match.start()] + " " + text[match.end():], unit) else (_kind(unit, True), unit)
    for match in _BRACKET.finditer(text):
        before = text[:match.start()].rstrip()
        if (unit := word(match[1])) and not before[-1:].isdigit() and not _WHOSE.search(before):
            return (ASK, text) if _twice(before, unit) else (_kind(unit, False), unit)
    if (match := _TAIL.search(text)) and (unit := word(match[1])) and unit not in {"分", "角", "厘"} and not _WHOSE.search(text[:match.start(1)].rstrip(" :,-_—、/|")):
        return (ASK, text) if _twice(text[:match.start(1)], unit) else (_kind(unit, False), unit)
    return (ASK, match[0].strip()) if (match := _VAGUE.search(text) or re.search(_CUT, text)) else None


def _spoken_in(text, named=False):
    """(kind, unit) of a title or a line that names a unit among other words, or None."""
    if unit_statement_reading.version() >= 8:
        text = statement_currency.without_desk(text)
    said = _words_spoken(text, named)
    if (said is None or said[0] == YUAN) and (end := _AT_THE_END.search(text)) and not _WHOSE.search(text[:end.start(1)].rstrip()):
        return ASK, end[1]
    return said


def of_name(name):
    """(kind, unit) that the name of a sheet, file, folder or archive writes, or None. A name alone settles nothing."""
    text = re.sub(r"(?:\.(?:csv|tsv|txt|xlsx?|xlsm|zip|rar|7z|pdf|html?))+$", "", unicodedata.normalize("NFKC", name or ""), flags=re.I).strip()
    if len(text) < 2 or not _MAY.search(text):
        return None
    unit = word(text)
    found = (_kind(unit, False), unit) if unit and unit not in {"分", "角", "厘"} else _spoken_in(text)
    return found and ((YUAN if found[0] == YUAN else ASK), found[1])


_VALUE_LABEL = re.compile(r"(?:账户|帐户|交易|记账|结算)?(?:币种|币别|货币)(?:名称)?[:：]?|currency[:：]?", re.I)


def labelled(rows, number, column):
    """Whether this cell, the one before it or the one above it in the line right above, is a label of units or currencies."""
    row, above = [_flat(cell) for cell in rows[number - 1]], next((rows[at] for at in range(number - 2, max(number - 4, -1), -1)
                                                                   if any(source._text(cell) for cell in rows[at] or ())), ())
    before = next((text for text in reversed(row[:column - 1]) if text), "")
    return any(_LABEL.fullmatch(text) or _VALUE_LABEL.fullmatch(text) for text in (row[column - 1], before, _flat(above[column - 1]) if column <= len(above) else ""))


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
            if unit := word(beside, True):
                found[at + 1] = found[filled[place + 1] + 1] = _kind(unit, True), unit
            elif re.fullmatch(_SCALE + r"(?:\s*[a-z]{3,8})?|(?:rmb|cny)\s*" + _SCALE, beside, re.I):
                found[at + 1] = found[filled[place + 1] + 1] = ASK, beside
            elif not beside or len(filled) > 1:
                under = [_flat(cell) for cell in below]
                own = under[at] if at < len(under) else ""
                alone = [value for value in under if value]
                if unit := word(own or (alone[0] if len(alone) == 1 else ""), True):
                    found[at + 1] = _kind(unit, True), unit
            continue
        if at + 1 in found:
            continue
        before = texts[filled[place - 1]] if place else ""
        if len(filled) > 1 and re.search(r"\d,?0{3}$", text) and not re.match("[x×*]", text):
            continue  # 合计 | RMB 10,000.
        if unit := word(text):
            stated = bool(re.match(r"[(\[]?\s*" + _LEAD, text))
            if stated or not (_WHOSE.search(before) or re.fullmatch(r"[-+]?\d[\d,]{0,11}(?:\.\d+)?", before)):
                found[at + 1] = _kind(unit, stated), unit
        elif spoken := _spoken_in(text):
            # 额度(万元) among other headings names the unit of its own column.
            # So does 授信额度（万元） | 500 for its one figure.
            behind = texts[filled[place + 1]] if place + 1 < len(filled) else ""
            if (own := re.search(r"([^()\[\]【】:：]+)[(\[【][^()\[\]【】]*[)\]】]\s*[:：]?$", text)) and re.fullmatch(
                    r"[-+]?[¥￥]?\s*\d[\d,]*(?:\.\d+)?", behind) and not _STATEMENT.search(own[1].strip()):
                continue
            if len(filled) < 3 or _TITLE.search(text) or re.search("[单單単]位", text):
                found[at + 1] = spoken
    return found


# What may stand beside a unit without a question. A closed list (2026-12-29): it takes questions away and never waits or
# scales. Whatever it does not know counts in the stated unit and asks once.
_NAMED = (r"(?:会计|账户|帐户|账号|帐号|账|帐|卡|户|号码?|客户|商户|公司|企业|单位(?=名|编|代)|[开開]户|银行|支行|分行|行|网点|机构|部门|柜员|操作员?|经办|制表|打印|"
          r"导出|编制|查询|申请|证件|身份证|联系|电话|地址|姓名|户名|名称?|全称|简称|人|员|日期?|时间|期间|起止|起始|开始|截止|终止|结束|始|止|年|月|编号|代码|序号|流水号|凭证号|"
          r"本方|我方|对方|类型|种类|产品|页码?|页数|第|共|笔数?|条数?|总|交易|明细|对[账帐]单|[账帐]单)+")
_TEXT_LABEL = re.compile(_NAMED + r"|name|account(?:name|no\.?|number)?|date|period|page|branch|bank|customer", re.I)
_SUM_LABEL = re.compile(r"(?:本页|本期|上期|上页|期初|期末|当前|可用|账户|借方|贷方|收入|支出|转入|转出|存入|支取|累计|合计|小计|总计?|发生|交易|余额|金?额|笔数|[，、\s])+"
                        r"|[^:折换算乘除倍率]{0,8}(?:金额|余额|发生额|限额|额度|合计|总计|小计|总额)", re.I)
_BODY_LABEL = re.compile(_BODY.pattern[:-1] + "|[单單単]位", re.I)
_DATED = re.compile(r"(?:第?\d{1,5}[页笔条]|共\d+[页笔条]|自|从|至|到|起|止|[-~/]|(?:19|20)\d\d(?:[-/.年]\d{1,2}(?:[-/.月]\d{1,2}日?|月)?|年度?|\d{4}(?:\d{6})?)|\d{1,2}月份?|\d{1,2}:\d\d(?::\d\d)?|第?[一二三四1-4]季度)+|\d{12,22}")
_IDENTITY = re.compile(r"(?:账户|帐户|客户|单位|公司)?(?:姓名|户名|名称|账号|帐号|卡号)|[开開]户(?:银行|行|网点|机构)|(?:制表|经办|操作|打印|导出|复核|查询)(?:人|员)|柜员|网点|机构|客户号|证件号码?|name|account(?: no\.?| name)?", re.I)
_TITLED = r"(?:个人|对公|单位|企业|客户|账户|帐户|活期|定期|存款|借记卡|储蓄|人民[币幣]|交易|历史|资金|收支|往来|银行|流水|明细|清单|对?[账帐]单|记录|查询|结果|报表|分户|[账帐]|表|打印|电子|回单)"
_SOMEBODY = re.compile(r"[^:]{0,40}?(?:公司|银行|支行|分行|营业部|营业厅|分理处|储蓄所|信用社|联社|网点|合作社|事务所|商行|中心)(?:股份有限公司)?" + _TITLED + "*")
_A_TITLE = re.compile(_TITLED + "+")
_OF_THE_FORM = re.compile(r"保留[两2]位小数|精确到分|(?:合计|总计|共计)\d{1,7}[笔条]")  # How the sums are written, and how many rows there are.
_MONEY_WORDS = re.compile(r"(?:(?:币种|币别|货币)(?:名称)?:?)?(?:人民[币幣]|rmb|cny|本位币)?(?:[元圆圓])?", re.I)


def unread_beside(row, below=()):
    """(unit, text) of a line that names a unit which counts, and beside it writes what this program does not know as
    harmless; None for any other line."""
    captions = {column: said for column, said in of_row(row, below).items() if said[0] != ASK}
    if not captions:
        return None
    unit = next(iter(captions.values()))[1]
    whose = False
    for column, cell in enumerate(row, 1):
        text = _flat(cell)
        if not text or source._time(cell) is not None or not isinstance(source._raw(cell), str):
            whose = False
            continue
        for part in re.split(r"[\s;。()\[\]【】|、]+|(?<!\d),|,(?!\d)", text):
            part = part.strip("-—_*=\"'“”.")
            if not part:
                continue
            label, colon, value = part.partition(":")
            named, whose = whose, False
            if word(part, True) == unit or _LABEL.fullmatch(part) or _VALUE_LABEL.fullmatch(part) or _MONEY_WORDS.fullmatch(part):
                continue
            if _OF_THE_TABLE.fullmatch(part.replace(unit, "元")) or re.search("[单單単]位$", label) and _ANOTHER_SUM.search(label[:-2]) and word(value, True) == unit:
                continue  # 交易金额单位为元; 手续费单位：元
            if _DATED.fullmatch(part) or _ONE_VALUE.fullmatch(part) and (_SUM_LABEL.fullmatch(label) if colon else named):
                continue
            if colon and _TEXT_LABEL.fullmatch(label) or not colon and (named or _TEXT_LABEL.fullmatch(part) or _SUM_LABEL.fullmatch(part)):
                # Only a label takes what follows it: 户名 | 张三, 合计金额： 100.00.
                whose = colon and not value or not named and bool(_IDENTITY.fullmatch(part))
                continue
            if colon and _BODY_LABEL.fullmatch(label) and (not value or not _OF_A_UNIT.fullmatch(value) and _SOMEBODY.fullmatch(value)):
                whose = not value
                continue
            if colon and not value and _SUM_LABEL.fullmatch(label):
                whose = True
                continue
            if not _OF_FIGURES.search(part) and (_SOMEBODY.fullmatch(part) or _A_TITLE.fullmatch(part) or _OF_THE_FORM.fullmatch(part)):
                continue
            return unit, part
    return None


def _by_text(known, read):
    """``read`` of a cell, from ``known`` for a plain text alone: 1, True and 1.0 are one key, and a typed cell is no text."""
    return lambda cell: known(cell) if type(cell) is str else read(cell)


def unread_lines(rows, header_rows=()):
    """(line, unit, text) of the first line of a sheet, no payment and no heading, that ``unread_beside`` finds, or None."""
    # Names, accounts and remarks return on row after row: each text is read once, and forgotten with this search.
    once = lambda read: _by_text(functools.lru_cache(maxsize=16384)(read), read)
    may = once(lambda cell: isinstance(text := source._raw(cell), str) and bool(_MAY.search(unicodedata.normalize("NFKC", text))))
    timed, money = once(lambda cell: source._time(cell) is not None), once(source._money_cell)
    for number, row, check in scan_rows(rows, _may_caption, lookahead=3):
        if not row or number in header_rows or not check or not any(map(may, row)):
            continue
        if any(map(timed, row)) and any(money(cell) for cell in row if not timed(cell)):
            continue
        below = next((rows[at] for at in range(number, min(number + 3, len(rows))) if any(source._text(cell) for cell in rows[at] or ())), ())
        if found := unread_beside(row, below):
            return number, *found
    return None


# A sum in words of a larger unit: 合计：4,290.22 万元, 收入合计 3000千元.
_TOTAL = re.compile(r"(?:合计|总计|共计|小计|总额|余额|结余)[^\d]{0,12}(?:\d{1,7}[笔条][^\d]{0,6})?([\d,]+(?:\.\d+)?)\s*((?:[十百千]?万|[万萬]?[亿億]|[百千])[元圆圓])")


def total_in_another_unit(rows):
    """(line, unit, text) of a total written in 万元 whose figure is the plain sum of a column, of one side of it, or its
    last balance: the column is then counted in 万元 as well, though no line says so. 合计：0.43 万元 of 4,290.22 is not."""
    # The total is looked for first: hardly a file has one, and reading every cell of a long table for its time costs much.
    totals = [(number, found[2], found[0], figure) for number, row in enumerate(rows, 1)
              if any(isinstance(cell, str) and re.search("[元圆圓]", cell) for cell in row or ())
              and not any(source._time(cell) is not None for cell in row)
              for cell in row for found in _TOTAL.finditer(_flat(cell)) if (figure := Decimal(found[1].replace(",", "") or 0))]
    if not totals:
        return None
    lines = [[source._text(cell) for cell in row] for row in rows if any(source._time(cell) is not None for cell in row or ())]
    sums = set()
    for column in range(max(map(len, lines), default=0)):
        cells = [(line, Decimal(text)) for line in lines if column < len(line)
                 and re.fullmatch(r"[-+]?\d{1,15}(?:\.\d+)?", text := line[column].replace(",", "").lstrip("¥￥"))]
        if not cells:
            continue
        sums |= {abs(sum(figure for _, figure in cells)), sum(abs(figure) for _, figure in cells), abs(cells[0][1]), abs(cells[-1][1]),
                 sum(figure for _, figure in cells if figure > 0), -sum(figure for _, figure in cells if figure < 0)}
        for other in range(max(map(len, lines))):  # 收入合计 beside one column of amounts and another that writes 收 or 付.
            sides = defaultdict(Decimal)
            for line, figure in cells:
                sides[line[other] if other < len(line) else ""] += abs(figure)
            if len(sides) == 2:
                sums |= set(sides.values())
    return next(((number, unit, text) for number, unit, text, figure in totals if figure in sums), None)


def of_notes(rows):
    """(line, unit) that a sheet or a file without payments writes about the others (说明: 单位：万元), or None."""
    lines = [(number, row) for number, row in enumerate(rows, 1) if row and any(source._text(cell) for cell in row)]
    if len(lines) > 200 or any(any(source._time(cell) is not None for cell in row) and any(source._money_cell(cell) for cell in row
                                                                                         if source._time(cell) is None) for _, row in lines):
        return None
    from . import table_movement_units
    for at, (number, row) in enumerate(lines):
        for kind, unit in of_row(row, lines[at + 1][1] if at + 1 < len(lines) else ()).values():
            if kind != YUAN:
                return number, unit
        for cell in row:
            claim = table_movement_units._statement(source._raw(cell)) if isinstance(source._raw(cell), str) else None
            if claim and claim[1] not in {"手续费", "手续费率", "票据费率"} and claim[2] and source._UNIT.get(source._unit_word(claim[2])) != 1:
                return number, claim[2]
    return None


def above_payments(rows):
    """What the lines above the first payment of a sheet say of its unit: ``(line, unit, heading line)`` of a unit that
    is not the yuan, None where they name none, or no payment follows.
    The last line written before the payment is its heading and is read with its columns."""
    lines = [(number, row) for number, row in enumerate(rows, 1) if row and any(source._text(cell) for cell in row)]
    first = next((at for at, (_, row) in enumerate(lines) if any(source._time(cell) is not None for cell in row) and any(
        source._money_cell(cell) for cell in row if source._time(cell) is None)), None)
    if first is None:
        return None
    said = [(number, *found) for at, (number, row) in enumerate(lines[:max(first - 1, 0)])
            for found in of_row(row, lines[at + 1][1]).values()]
    return next(((number, unit) for number, kind, unit in said if kind != YUAN), None)


# The words of a statement about the sums of a whole table: 单位：元, 本表金额单位均为人民币元, 币种：人民币.
_OF_THE_TABLE = re.compile(r"(?:注|备注|说明|本表|本页|表[中内]|以[上下]|所有|全部|各笔|统一|交易|发生|记账|流水|明细|清单|账单|金额|额|货币|计量|币[种别]"
                           r"|[单單単]位|unit|amounts?|in|均|都|为|為|是|以|计|的|人民[币幣]|rmb|cny|yuan|元|圆|圓|[\s:=。.,、/])+", re.I)
_YUAN_WORD = re.compile("元|圆|圓|yuan|(?:[单單単]位|unit).*(?:人民[币幣]|rmb|cny)", re.I)
# What stands before a bracket and is no sum of a payment: 注册资本（元）, 手续费(单位：元), 余额（元）.
_ANOTHER_SUM = re.compile(r"(?:费用?|余额|结余|资本|资金|资产|额度|限额|积分|本金|利息|税额?|单价|价格?|份额)\s*$")


def _table_in_yuan(text):
    """Whether a text says that the sums of the whole table, or its payments, are in yuan."""
    text = unicodedata.normalize("NFKC", text)
    said = [(text, "")] + [(match[1], text[:match.start()]) for match in re.finditer(r"[(\[【]([^()\[\]【】]*)[)\]】]", text)]
    said += [(part, "") for part in re.split(r"[\s,;，；]{1,}", text)]
    return any(_YUAN_WORD.search(part) and _OF_THE_TABLE.fullmatch(part) and not _ANOTHER_SUM.search(before) for part, before in said)


def says_yuan(rows, name=""):
    """Whether the name of a sheet, or a line of it that is no payment, above or below them, writes that the unit of its
    sums is the yuan. What names 元 for another figure (手续费单位：元, 注册资本（元）：1000) says nothing of them."""
    if len(name) > 1 and _table_in_yuan(name):
        return True
    for row in rows:
        texts = [source._raw(cell) for cell in row or () if isinstance(source._raw(cell), str) and source._raw(cell).strip()]
        if not _YUAN_WORD.search(" ".join(texts)) or any(source._time(cell) is not None for cell in row) and any(
                source._money_cell(cell) for cell in row if source._time(cell) is None):
            continue
        # 单位 | 元 in two cells is one statement; a lone 元 elsewhere is a word of a list.
        joined = [f"{left}:{right}" for left, right in zip(texts, texts[1:]) if re.search("[单單単]位\\s*[:：]?$|unit\\s*:?$", left, re.I)]
        if any(_table_in_yuan(text) for text in (*joined, *(text for text in texts if re.search("[单單単]位|unit|[(（\\[【]|金额", text, re.I)))):
            return True
    return False


# What the other files of the same upload say: ((label, (kind, unit)), ...).
ELSEWHERE = ContextVar("units_of_other_files", default=())


@contextmanager
def elsewhere(notes):
    token = ELSEWHERE.set(tuple((f"同一上传的「{path}」", (ASK, unit)) for path, unit in notes))
    try:
        yield
    finally:
        ELSEWHERE.reset(token)


_AMOUNT_ALONE = re.compile(r"(?:交易金额|发生额|金额)\s*:\s*(千元|万元)")


def amount_only(row, unit):
    """A field declaration, never the scale of a balance, a filename or a remark."""
    values = [source._text(cell) for cell in row or () if source._cell_present(cell)]
    if len(values) != 1:
        return False
    token = unicodedata.normalize("NFKC", values[0]).translate(source._UNIT_VARIANTS)
    match = _AMOUNT_ALONE.fullmatch(token)
    return bool(match and match[1] == unit)


# In isolation these spellings contain neither a declaration nor a caption.
# The numeric alphabet excludes '*', quotes and letters (including the s
# of 000s). Up to three ASCII letters cannot spell "unit" or "cent".
# A hyphen breaks _FACTOR and the longest all-digit suffix of a factor
# (x1000000, USD1000000) has seven digits.
# Keep the sheet's raw _MAY check, including 000, and never remove a cell
# from a row: e.g. 1000 *beside* 单位 is a question about the table.
# A serial number in letters and digits that ends in eight digits or more (SYN-B-000000767): no test of this module or of
# table_movement_units finds a unit in it, however many noughts it writes.
_SERIAL = re.compile(r"(?!(?i:.*(?:unit|amount|currency|denominat|scale|thousand|million|billion|cent)))(?:[A-Za-z0-9]+-)*[A-Za-z0-9]*[0-9]{8}")
_PLAIN_FIGURES = re.compile(r"[0-9.,:/+ -]*|[0-9]*[A-Za-z]{1,3}(?:-[0-9]+|[0-9]{8,})|" + _SERIAL.pattern)


_TEXT_ONLY = frozenset((str,))


def scan_rows(rows, possible, *, restricted=False, lookahead=0):
    """Yield physical lines and whether they need the positional reading.

    Prove only negatives, separately for each pass. A possible spelling
    restores the entire row, including blank cells and adjacent words.
    Include any lines a skipped reader could touch below the window so a
    malformed neighbour still sends the original lines back to Python.
    """
    module = native.module
    spellings = getattr(module, "statement_spellings", None)
    if (restricted or type(rows) is not list or len(rows) < 64 or not source.cell_reading_on()
            or source.table_structure_reading.active() is not True or source.statement_evidence.active() is not True
            or source.unit_statement_reading.version() != source.unit_statement_reading.VERSION):
        spellings = None
    end, silent, told = 0, None, {}
    for number, row in enumerate(rows, 1):
        if spellings is not None and number > end:
            stop = number - 1 + source._TOKEN_LIMIT
            end = stop - lookahead
            try:
                words = spellings(rows[number - 1:stop])
                # Names and remarks come back in every window: each text is asked once.
                if len(told) > 65536:
                    told = {}
                for value in words.keys() - told.keys():
                    told[value] = bool(_PLAIN_FIGURES.fullmatch(value)) or not possible(value)
                silent = {value for value in words if told[value]}
            except (module.Declined, MemoryError):
                silent = None
        # Check the actual cells again. A replacement or a str subclass
        # cannot borrow a negative from the row that occupied this position.
        check = silent is None or type(row) is not list or not _TEXT_ONLY.issuperset(map(type, row)) or not silent.issuperset(row)
        yield number, row, check


def _may_caption(value):
    # unread_lines can dismiss a payment before parsing the caption.
    return _MAY.search(_flat(value))


_BOUNDARY_TEXT = str.maketrans({"單": "单", "単": "单", "額": "额", "頁": "页",
                               "餘": "余", "萬": "万", "圓": "元", "幣": "币", "為": "为"})
_BOUNDARY_LABEL = re.compile(r"(?:本页|本表|本表内|本表区|以下)?(?:交易|记账)?(?:金额|数额|发生额|计量|货币|计价)?单位(?:均|都)?(?:为|是)?[:=]?")
_OTHER_FIELD = re.compile(r"(?:(?:账面|可用|账户)?余额|手续费|费用|利息)单位(?:为|是)?[:=]?")
_PAGE = re.compile(r"本页|(?:第)?\d{1,6}页(?:[/共]\d{1,6}页?)?|页码:\d{1,6}(?:/\d{1,6})?")
_IDENTIFICATION = re.compile(r"(?:(?:打印|出具|生成|对账|查询|导出)(?:日期|时间)[:=][\d年月日./:\-]{6,24}|"
                             r"(?:开户行|开户银行|开户机构|打印机构|打印网点|开户单位|账户单位|工作单位)[:=][\w()·-]{1,50})")


def _boundary_text(word):
    return word[1:-1] if word and source._UNIT_BRACKETS.get(word[0]) == word[-1] else word


def _stated_factor(word):
    word = _boundary_text(word).removesuffix("(下同)").removesuffix("/笔")
    # The parenthesis may qualify the currency. Neither a currency alone
    # nor a free-standing number declares a multiplier.
    word = re.sub(r"([万千元分角])\((?:人民币|RMB|CNY)\)$", r"\1", word, flags=re.I)
    return source._boundary_factor(word)


def intervening_units(row):
    """Explicit payment captions on a metadata line can only dispute later amounts.

    A second column can describe a balance, the page, bank or issue date.
    Never harvest part of a transaction or arbitrate conflicting scales.
    """
    parts = []
    for cell in row or ():
        if not source._cell_present(cell):
            continue
        raw = source._text(cell)
        if len(raw) > 256:
            return ()
        text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", raw)).translate(_BOUNDARY_TEXT)
        parts.extend(p for p in re.split("[,;、。]+", text) if p)
        if len(parts) > 16:
            return ()
    factors = set()
    parts = iter(parts)
    for part in parts:
        item = _boundary_text(part)
        if _PAGE.fullmatch(item) or _IDENTIFICATION.fullmatch(item):
            continue
        if re.fullmatch(r"(?:交易)?(?:金额|数额|发生额)\(单位[^()]*\)", item):
            item = item[item.index("(") + 1:-1]
        label = _BOUNDARY_LABEL.match(item) or _OTHER_FIELD.match(item)
        if label:
            value = item[label.end():] or next(parts, "")
            factor = _stated_factor(value)
            if factor is None:
                return ()
            if label.re is _BOUNDARY_LABEL:
                factors.add(factor)
            continue
        currency = source._CURRENCY_META.match(item)
        word = (item[currency.end():] or next(parts, "")) if currency else item
        if source._source_currency(word) not in source._ISO_CURRENCIES:
            return ()
    return factors


def _caption_cue(value):
    # A label may take its value from beside or below. For any other
    # spelling, neighbours can only suppress a reading of the cell alone.
    text = _flat(value)
    return _MAY.search(text) and (_LABEL.fullmatch(re.sub(r"\s", "", text)) or of_row((value,)))


def collect(rows, first, boundaries, maps, names, included, speaks, records, sums):
    """``({region: [(place, column, unit, plain)]}, the cells read here)``.

    ``speaks(line, column, region)``: whether a cell below a heading may speak for the table; ``records(line, region)``:
    whether the line is a payment; ``sums``: the fields of sums."""
    read, captions = set(), {region: [] for region in boundaries}
    above = {region: [] for region in boundaries}
    for number, row, check in scan_rows(rows, _caption_cue, restricted=included is not None):
        if not check or not row or number in captions or included is not None and number not in included:
            continue  # A silent row writes no caption: nothing below would be found or kept of it.
        if not any(isinstance(source._raw(cell), str) and _MAY.search(unicodedata.normalize("NFKC", source._raw(cell))) for cell in row):
            continue
        below = next((rows[at] for at in range(number, min(number + 3, len(rows))) if at + 1 not in captions
                      and any(source._text(cell) for cell in rows[at] or ())), ())
        region = boundaries[max(bisect_right(boundaries, number) - 1, 0)]
        # Only the caption reading is empty. Keep the original lookahead,
        # record checks and heading/filename scope even on those lines.
        words = of_row(row, below).items()
        found = {column: said for column, said in words if number < region or speaks(number, column, region)}
        read.update((number, column) for column in found)
        following = boundaries[at] if (at := bisect_right(boundaries, number)) < len(boundaries) else None
        heads = following is not None and not any(records(line, region) for line in range(number + 1, following)) if number > region else True
        for column, said in {said: (column, said) for column, said in found.items()}.values():
            if heads:
                above[region if number < region else following].append((number, column, said))
            if number > region:
                captions[region].append((number, column, said, heads))
    result, previous, carry = {}, None, ()
    for region in boundaries:
        heading = tuple(map(source._text, rows[region - 1]))
        told = above[region]
        if not told and carry:
            # A later caption replaces the earlier one, including an explicit
            # return to yuan. An intervening different heading breaks proof.
            told = [(number, column, (kind if heading == previous or kind == YUAN else ASK, unit))
                    for number, column, (kind, unit) in carry]
        previous, carry = heading, told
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
