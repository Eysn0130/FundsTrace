"""Bind documentary unit assignments to the monetary columns in their source region."""
import datetime
import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from decimal import Decimal

from . import table_import as source, table_sign_declarations, unit_statement_reading

_MOVEMENT = ("amount", "income_amt", "expense_amt")
_MONEY = (*_MOVEMENT, "balance", "balance_before")
_ASSIGN = re.compile(
    r"(?P<scope>本表区|本表|本行|本笔|本文件|另表)?(?P<subject>[^:;=]+?)"
    r"(?:的?单位(?:为|是)?|均以|以|按)[:=]?(?P<unit>[^:;,=]+?)(?:列示|记载|表示|计量|计价)?")
_CUE = re.compile(r"(?:金额|数额|发生额|支出|存入|收入|余额|手续费|费率|币种|amount|balance|fee).*(?:单位|按|以|计价|计量|美分|欧分|cents?)|"
                  r"(?:单位|计量|计价)[:=为是]|(?:美分|欧分|cents?|万元|千元).*(?:计|列示|表示|金额|发生额)|"
                  # 本表以分计: a table-wide scale with no named measure.
                  r"(?:本表区|本表|本文件|全表|整表)(?:均|统一|全部|一律)?(?:以|按)(?:人民币|美元)?"
                  r"(?:分|角|厘|元|十元|百元|千元|万元|亿元)(?:计|为单位|列示|表示|记载|计量|计价)|"
                  # 单位万元, 金额单位(元): a bare unit caption.
                  r"^(?:金额|交易金额)?单位[(（]?(?:人民币|美元)?(?:分|角|厘|元|十元|百元|千元|万元|百万元|亿元)[)）]?$|"
                  # 本表金额为分, 本表数字均为分: a scale named after the measure.
                  r"(?:金额|数字|数额|数值|发生额|余额)(?:均|全部|统一|一律)?(?:为|是|以|按)"
                  r"(?:分|角|厘|十元|百元|千元|万元|百万元|亿元)(?:计|为单位|列示|表示|记载)?[。.]?$|"
                  # 本表金额已乘100: a multiplier applied to the figures.
                  r"(?:乘以?|乘上|×|\*)(?:10|100|1000|10000)(?![0-9])|(?:扩大|放大)(?:10|100|1000|10000)倍")
# 单位:元, 金额单位(人民币元): the base unit changes no figure. Not a scale ruling.
_BASE_UNIT_CAPTION = re.compile(r"[(（]?(?:金额|交易金额)?单位[:：]?[(（]?(?:人民币)?元[)）]?[)）]?[。.]?")
_UNBOUND_CUE = re.compile(r"本表|本行|本笔|本文件|单位|面额|计量|计价|currency|denominat|scaled?|计数", re.I)
# Inside a note column a word that only names this table, row, record or file,
# or the words 单位 and 计数, describes the business (单位往来款, 本笔货款,
# 本行转入). It reaches the unit gate together with a scale or currency word
# (单位万元, 本表金额为美元); the other cues reach it on their own.
_WEAK_NOTE_CUE = re.compile(r"本表|本行|本笔|本文件|单位|计数")
_STRONG_NOTE_CUE = re.compile(r"面额|计量|计价|currency|denominat|scaled?", re.I)
_NOTE_SCALE = re.compile(r"元|角|厘|万|千|百|亿|倍|美分|欧分|cents?|币|USD|CNY|RMB|EUR|HKD|JPY|GBP|"
                         # 分 as a unit only (以分计, 单位分, 单位(分)), never 分行, 分期, 分红, 积分.
                         r"(?:以|按)分(?:计|为单位|列示|表示|记载|$|[^\u4e00-\u9fff])|"
                         r"单位[:：]?(?:[(（]分[)）]|分(?![\u4e00-\u9fff]))|分(?:计|为单位)", re.I)
_TERMINAL_ACTIVITY = re.compile(
    r"本行(?:ATM|CRS)(?P<modifier>[\u4e00-\u9fff]{0,8})(?:存款|取款)[ \t]*[0-9]+[A-Z][0-9]+[ \t]+[0-9]+",
    re.I)
_MONETARY_MODIFIER = re.compile(r"额|币|元|分|角|厘|单位|计|按|以|倍|乘|除|万|千|表|段|笔|行|之前|之后")
MINOR_UNITS = {"美分": ("USD", Decimal("0.01")), "欧分": ("EUR", Decimal("0.01"))}

# Ruling R1 (2026-12-10; unit_statement_reading; final review of 5403cc9): a
# unit cue in a valid record row has two outcomes only. It states no unit
# when the cell passes every narrow test of record_scope; otherwise it keeps
# the former reading's rule for the region. Nothing is withheld for one row.
_ISO_WORDS = "|".join(sorted((code.casefold() for code in source._ISO_CURRENCIES), key=len, reverse=True))
_CURRENCY_WORDS = "|".join(sorted((re.escape(name.casefold()) for name in source._CURRENCY if not name.isascii()),
                                  key=len, reverse=True))
_SCALE_CHARS = "十拾百佰千仟万萬亿億"
_UNIT_CHARS = "元圆圓块角分厘" + _SCALE_CHARS
# The ASCII unit words of the table reader (yuan, cny, cent, jiao, ...) and the letter scales.
_LATIN_UNIT = ("(?<![a-z])(?:" + "|".join(sorted({key for key in source._UNIT if key.isascii()} | {
    "k", "w", "m", "mn", "bn", "cents"}, key=len, reverse=True)) + ")(?![a-z])")
# A word of this closed list names no unit although it holds a unit or scale
# character. Kept short: a missing word only withholds a region.
NON_UNIT_WORDS = ("元旦", "元宵", "元月", "元素", "元件", "单元", "公元", "分期", "分行", "分公司", "分店", "分部",
                  "分支", "分钟", "分别", "分配", "分析", "分类", "部分", "充分", "百货", "百姓", "万科", "万达", "千万")
_NON_UNIT = re.compile("|".join(sorted(NON_UNIT_WORDS, key=len, reverse=True)))
# Any run of marks between words: spaces, quotes, brackets, dots, dashes.
_FILL = r"[^0-9a-z一-鿿]*"
# a. Words that reach beyond one record.
# 其他, 其余 only before 行, 笔, 各, 均, 同, 亦, 也, 相同, 类推, 适用 (其他各笔, 其余同):
# 转账给其他账户 names nothing.
_REGION_WORDS = re.compile(r"本表|全表|整表|表内|本页|以下|以上|各行|各笔|每笔|每行|"
                           r"(?:其他|其余)(?:行|笔|各|均|同|亦|也|相同|类推|适用)|均|统一|一律|"
                           r"(?:下|余|后|上表|全表|以下)同|同(?:上|下|前)|适用|类推|自.{0,12}起|[本此该这]笔起|开始|之后|以后|后续")
# b. A quantity a remark mentions: a number with its unit right after it (2万元,
# 500元, 三千元), unless the number is what something is counted in.
_NUMBER = r"(?:[0-9][0-9,]*(?:\.[0-9]+)?|[零〇一二两三四五六七八九壹贰貳叁參肆伍陆陸柒捌玖][零〇一二两三四五六七八九十百千万亿壹贰貳叁參肆伍陆陸柒捌玖拾佰仟萬億]*)"
_QUANTITY = re.compile(rf"{_NUMBER}\s?(?:[{_SCALE_CHARS}]{{1,2}}[元圆圓块]?|[元圆圓块角分厘])")
_COUNTED_BEFORE = re.compile(rf"(?:以|按|用|依|照|为|為|是|每|代表|等于|折合|[:=(\[])\s*{_FILL}$")
_ASSIGNING_MARK = re.compile(r"[:=(\[]\s*$")
_ASSIGNING_WORD = re.compile(rf"(?:以|按|用|依|照|为|為|是){_FILL}$")
# c. Unit and currency words left after the quantities. 人民币 (the default
# currency) counts only where something is counted in it.
_DEFAULT_CURRENCY = re.compile(r"人民币|人民幣|(?<![a-z])(?:rmb|cny)(?![a-z])")
_CURRENCY_LEFT = re.compile(rf"[{_UNIT_CHARS}]|{_CURRENCY_WORDS}|折算币|本位币|原币|外币|本币|"
                            rf"[币幣圓圆円镑磅铢布盾郎索]|(?<![a-z])(?:{_ISO_WORDS})(?![a-z])|{_LATIN_UNIT}|美分|欧分")
# Letters name a currency or unit only where something is counted in them
# (交易金额以USDT结算, 金额以ETH计, 币种:HKD, 金额以atm计); a merchant name,
# number or abbreviation (支付宝ABCDEFGH订单) names none. ISO codes and unit
# words are caught by _CURRENCY_LEFT wherever they stand.
_LATIN_COUNTED = re.compile(
    rf"(?:以|按|用|依|照|为|為|是|:|=|计价|计量|币种|货币|币别|单位){_FILL}[a-z]+(?![a-z])|"
    rf"(?<![a-z])[a-z]+{_FILL}(?:计|計|列示|结算|计价|为单位)")
_SPACED_LETTERS = re.compile(r"(?<![a-z])[a-z](?:\s[a-z])+(?![a-z])")
# f. What 以, 按, 用, 依 or 照 introduces (review of c00dfb3). A number right
# after it (金额以10000核算, 金额按1/100记账) is a scale unless a count follows
# (按3笔, 以2026年). One to six characters and then a counting verb (金额以卢比
# 结算, 金额以日円列示) name a measure unless the object is a narrative one of
# this closed list; with an amount subject, any object does (金额按美刀).
_LEAD = re.compile(rf"(?:以|按|用|依|照){_FILL}")
_LEAD_NUMBER = re.compile(r"[0-9][0-9.,/]*\s*(?P<next>.?)")
_COUNT_WORDS = "笔期次天日月年个号%"
_COUNT_VERB = r"计价|计量|计|計|列示|表示|记载|填列|结算|核算|入账|记账|登记|列报|显示|标示|为准|为基数"
_LEAD_OBJECT = re.compile(rf"(?P<obj>[0-9a-z一-鿿]{{1,6}}?){_FILL}(?:{_COUNT_VERB})")
_LEAD_WORD = re.compile(r"[0-9a-z一-鿿]{1,12}")
_AMOUNT_SUBJECT = re.compile(r"金额|数额|发生额")
NARRATIVE_OBJECTS = ("日", "月", "年", "季度", "实际", "规定", "合同", "约定", "现金", "银行系统记录", "对账单")


def _narrative(word):
    """A closed narrative object: a one-character one alone, a longer one as the start or end of the word."""
    return any(word == item or len(item) > 1 and (word.startswith(item) or word.endswith(item))
               for item in NARRATIVE_OBJECTS)


def _counted_object(value):
    amounts = bool(_AMOUNT_SUBJECT.search(value))
    for lead in _LEAD.finditer(value):
        rest = value[lead.end():]
        number = _LEAD_NUMBER.match(rest)
        if number:
            if number["next"] not in _COUNT_WORDS or not number["next"]:
                return True
            continue
        counted = _LEAD_OBJECT.match(rest)
        if counted:
            if not _narrative(counted["obj"]):
                return True
            continue
        word = _LEAD_WORD.match(rest)
        if amounts and word and not _narrative(word.group()):
            return True
    return False
# d. Words that change a magnitude in themselves. 扣除 and 除外 divide nothing.
_SCALING = re.compile(
    r"单位|單位|乘|(?<!扣)除(?!外)|×|\*|倍|面额|缩小|放大|扩大|比例|代表|等于|(?<![0-9:])1\s*:\s*[0-9]+(?![0-9]*:)|"
    r"(?<![a-z])(?:cents?|units?|scaled?|denominat[a-z]*)(?![a-z])|(?<![a-z])in\s*(?:thousands?|millions?)(?![a-z])")
# e. Words that only count, record or show; with any number they withhold.
# The 计 of 共计, 合计, 总计, 累计, 小计, 计息, 计费, 计提, 计收, 统计, 会计,
# 设计, 计划 and 计算机 counts nothing.
_COUNTING = re.compile(r"(?<![共合总累小统會会设])计(?!息|费|提|收|划|算机)|計|列示|表示|记载|填列|换算|換算|折(?!扣)|为单位")
_DIGIT = re.compile(r"[0-9零〇一二两三四五六七八九壹贰貳叁參肆伍陆陸柒捌玖]")
_AMOUNT_LIKE = re.compile(r"[+\-(]?\s*[¥$]?\s*[0-9][0-9,]*(?:\.[0-9]+)?\s*\)?(?:元)?")
_TIME_WHOLE = re.compile(r"(?:19|20)[0-9]{2}(?:[-/.年]?[01]?[0-9][-/.月]?[0-3]?[0-9]日?)"
                         r"(?:[ t]*[0-2]?[0-9][:时][0-5][0-9](?:[:分][0-5][0-9](?:\.[0-9]+)?秒?)?)?"
                         r"|(?:19|20)[0-9]{12}")


def _plain(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip().casefold()


def record_scope(text):
    """How far a cue in a valid record row reaches (R1): "none" or "region"."""
    value = _plain(text)
    if _REGION_WORDS.search(value) or _SCALING.search(value) or _counted_object(value):
        return "region"
    if _COUNTING.search(value) and _DIGIT.search(value):
        return "region"
    remainder, last = [], 0
    for match in _QUANTITY.finditer(value):
        if _COUNTED_BEFORE.search(value[:match.start()]):
            return "region"
        remainder.append(value[last:match.start()])
        remainder.append(" ")
        last = match.end()
    remainder.append(value[last:])
    left = _NON_UNIT.sub(" ", "".join(remainder))
    pieces, last = [], 0
    for match in _DEFAULT_CURRENCY.finditer(left):
        before = left[:match.start()]
        if _ASSIGNING_MARK.search(before) or _ASSIGNING_WORD.search(before):
            return "region"  # 以人民币, 按「人民币」, 单位:人民币
        pieces.extend((left[last:match.start()], " "))
        last = match.end()
    pieces.append(left[last:])
    left = _SPACED_LETTERS.sub(lambda m: m.group().replace(" ", ""), "".join(pieces))  # U S D is USD
    if _CURRENCY_LEFT.search(left) or _LATIN_COUNTED.search(left):
        return "region"
    return "none"


def _record_row(row, columns):
    """Whether a physical row is itself a transaction record: a whole amount or a whole time in its region's columns."""
    for index in columns:
        value = source._raw(row[index]) if index < len(row) else None
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float, Decimal, datetime.date)):
            return True
        text = unicodedata.normalize("NFKC", str(value)).strip().casefold()
        if _AMOUNT_LIKE.fullmatch(text) or _TIME_WHOLE.fullmatch(text):
            return True
    return False


def _statement(text):
    if not isinstance(text, str) or len(text) < 3:
        return None
    value = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold().rstrip("。.")
    if _BASE_UNIT_CAPTION.fullmatch(value):
        return None
    if value in MINOR_UNITS or value in {"cents", "cent"}:
        return "", "", ""
    if not _CUE.search(value):
        return None
    match = _ASSIGN.fullmatch(value)
    if not match:
        return "", "", ""
    scope, subject, unit = match.group("scope", "subject", "unit")
    # Exemption requires the complete declaration to attach to a different
    # measure/table. A compound or qualified clause cannot clear another one.
    if any(mark in value for mark in ",;。"):
        return "", "", ""
    return scope or "", subject, unit


def _note_unit_cue(value):
    text = unicodedata.normalize("NFKC", value)
    return bool(_STRONG_NOTE_CUE.search(text) or _WEAK_NOTE_CUE.search(text) and _NOTE_SCALE.search(text))


def bank_activity_label(value):
    """Recognise a complete nominal operation label, never a scale or posting."""
    if not isinstance(value, str) or not _UNBOUND_CUE.search(value) or _statement(value) is not None:
        return False
    from .source_posting_scope import _method_label

    text = unicodedata.normalize("NFKC", value).strip().rstrip("。.")
    if _method_label(text):
        return True
    activity = _TERMINAL_ACTIVITY.fullmatch(text)
    return bool(activity and not _MONETARY_MODIFIER.search(activity["modifier"]))


def unbound_workbook_units(sheets):
    """Keep cross-worksheet assignments before auxiliary sheets are consumed."""
    if len(sheets) < 2:
        return {}
    problems = {}
    for sheet in sheets:
        for pos, row in enumerate(sheet["rows"], 1):
            for col, cell in enumerate(row or (), 1):
                value = source._raw(cell)
                if not isinstance(value, str) or not (claim := _statement(value)):
                    continue
                scope, subject, _ = claim
                if subject in {"手续费", "手续费率", "票据费率"}:
                    continue
                if scope == "本文件" or "本文件" in value or "工作簿" in value:
                    targets = sheets
                elif scope == "另表":
                    targets = [other for other in sheets if other is not sheet]
                elif not scope:
                    targets = [other for other in sheets if other is not sheet
                               and other["name"] and other["name"] in value]
                else:
                    continue
                for other in targets:
                    problems.setdefault(other["path"],
                        f"{sheet['path']} 原第 {pos} 行第 {col} 列涉及跨表计量，尚未绑定目标原列及适用表区")
    return problems


def collect(rows, first, initial, profile, sections, included, *, single_sheet, signed_contract, endpoint_notes):
    if first is None:
        return {}
    claims = []
    separate_effects = profile in source.CSV_DIRECT_ORIGINAL_PROFILES
    if separate_effects:
        from .source_posting_scope import complete_event_statement
    note_headers = table_sign_declarations.NOTE_HEADERS | {"摘要说明", "补充说明", "单位说明", "计量说明",
                                                          "币额说明", "币种说明", "原表说明"}
    note_columns = {i for i, v in enumerate(rows[first], 1) if source._text(v) in note_headers}
    bank_summary = (next(i for i, heading in enumerate(rows[first], 1) if source._text(heading) == "摘要说明")
                    if profile in source.BANK_FEEDBACK39_WORKBOOK_PROFILES else None)
    for pos, row in enumerate(rows, 1):
        if pos == first + 1 or not row or included is not None and pos not in included:
            continue
        for col, cell in enumerate(row, 1):
            if col in endpoint_notes.get(pos, ()):
                continue
            value = source._raw(cell)
            # The closed transaction-time statement has its own row consumer.
            if not isinstance(value, str) or source._text(cell) == source._RECEIPT_TIME_STATEMENT:
                continue
            claim = _statement(value)
            if not claim and col in note_columns and _note_unit_cue(value):
                if (separate_effects and complete_event_statement(value)
                        or col == bank_summary and len(row) == len(rows[first]) and bank_activity_label(value)):
                    continue
                claim = ("", "", "")
            if claim and not (signed_contract and table_sign_declarations.parse(value)):
                claims.append((pos, col, claim, value))
    if not claims:
        return {}
    boundaries = [first + 1]
    candidates = initial
    def unit_columns(mapping):
        return {item["index"] + 1 for field, items in mapping.items()
                if field.endswith("_unit") for item in items}
    scalar_columns = {first + 1: unit_columns(initial)}
    def record_columns(mapping):
        return {item["index"] for field in (*_MOVEMENT, "trade_time") for item in mapping.get(field, ())}
    record_scopes = {first + 1: record_columns(initial)}
    for pos in range(first + 2, len(rows) + 1):
        row = rows[pos - 1]
        if not row or included is not None and pos not in included:
            continue
        if pos in sections or source._later_header(row, candidates, profile):
            boundaries.append(pos)
            candidates = source._candidates(row, profile)
            scalar_columns[pos] = unit_columns(candidates)
            record_scopes[pos] = record_columns(candidates)
    preamble_cells = sum(bool(source._text(cell)) for row in rows[:first] for cell in row or ())
    by_region = defaultdict(list)
    for pos, col, (scope, subject, unit), value in claims:
        region = boundaries[max(bisect_right(boundaries, pos) - 1, 0)]
        if pos in boundaries:
            continue
        if pos > region and col in scalar_columns[region]:
            scalar = source._unit_token(rows[pos - 1][col - 1])
            if scalar in source._UNIT or scalar in MINOR_UNITS:
                # This is the original row's unit cell. Its monetary role,
                # factor and competing unit fields are checked together by
                # _financial_candidates; it declares nothing about other rows.
                continue
        # R1 (unit_statement_reading): a cell of a valid record row that
        # passes record_scope states no unit. Every other cue keeps the
        # region's rule; a statement the former reading scopes to this row
        # (本行, 本笔) is not touched and reads as before (review of c00dfb3).
        if (unit_statement_reading.active() and pos > region and scope not in {"本行", "本笔", "另表", "本文件"}
                and _record_row(rows[pos - 1], record_scopes[region]) and record_scope(value) == "none"):
            continue
        # A business field can carry a competing statement, but its
        # position alone does not make it an applicable scale ruling.
        headings = rows[region - 1]
        # Heading coordinates apply only below the actual physical header.
        # A preceding note has its own scope. Admit a standalone declaration
        # only when it is the entire source preamble of this region.
        is_note = pos > region and col <= len(headings) and source._text(headings[col - 1]) in note_headers
        preamble = pos < region and preamble_cells == 1
        if not is_note and not preamble and scope not in {"另表"}:
            scope = "" if scope not in {"本行", "本笔"} else scope
            subject = ""
        if scope == "本文件" and (len(boundaries) != 1 or not single_sheet):
            raise source.TableImportError(f"原第 {pos} 行第 {col} 列声明跨表，适用范围待核")
        if scope == "另表" and not single_sheet:
            raise source.TableImportError(f"原第 {pos} 行第 {col} 列指向另一表，其适用表区待核")
        # An unbound remote reference must not change another table's units.
        if scope == "另表" and subject in {"金额", "交易金额", "发生额"} and unit in MINOR_UNITS:
            if len(boundaries) > 1:
                raise source.TableImportError(f"原第 {pos} 行第 {col} 列未指明所称另一表区")
            continue
        if subject in {"手续费", "手续费率", "票据费率"} and unit and re.fullmatch(r"[a-z0-9.‰%\u4e00-\u9fff]+", unit):
            if _CUE.search(unit):
                subject = ""  # a second assignment cannot be hidden in the RHS
            elif unit in MINOR_UNITS or unit in source._UNIT or unit in {"美元", "%", "‰"}:
                continue
        if scope in {"本行", "本笔"}:
            if pos < region:
                continue
            location = pos
        else:
            location = 0
            # A standalone instruction between distinct tables has no proven
            # attachment to the preceding data. Preserve both possible scopes.
            following = bisect_right(boundaries, pos)
            if pos > region and following < len(boundaries) and sum(
                    bool(source._text(cell)) for cell in rows[pos-1]) == 1:
                for possible in (region, boundaries[following]):
                    by_region[possible, 0].append((pos, col, "", subject, unit, bool(signed_contract)))
                continue
        by_region[region, location].append((pos, col, scope, subject, unit, bool(signed_contract)))
    return by_region


def apply(claims, header, number, row, candidates):
    if not claims:
        return candidates, None, ""
    applicable = (*claims.get((header, 0), ()), *claims.get((header, number), ()))
    if not applicable:
        return candidates, None, ""
    resolved = dict(candidates)
    witnesses = []
    for pos, col, scope, subject, unit, signed in applicable:
        location = f"R{pos}C{col}"
        if scope not in {"本表", "本表区", "本文件", "本行", "本笔"} or signed:
            return candidates, "unknown_unit", f"{location} 的计量声明未能绑定到本行及其原金额列"
        fields = [f for f in _MONEY if any(source._norm(item.get("source_name", "")) == subject
                                            for item in candidates.get(f, ()))]
        if subject in {"金额", "交易金额", "发生额", "交易发生额"}:
            fields = [f for f in _MOVEMENT if candidates.get(f)]
        if not fields:
            return candidates, "unknown_unit", f"{location} 的说明所指金额列待核"
        named_currency = source._CURRENCY.get(unit, unit.upper())
        if unit in MINOR_UNITS:
            currency, factor = MINOR_UNITS[unit]
        elif named_currency in source._ISO_CURRENCIES:
            currency, factor = named_currency, Decimal(1)
        elif unit in source._UNIT:
            currency, factor = "", source._UNIT[unit]
        else:
            return candidates, "unknown_unit", f"{location} 所报计量尺度未核"
        for field in fields:
            new = []
            for item in resolved[field]:
                original = source._value(row, item)
                if not source._text(original):
                    new.append(item)
                    continue
                if item["unit"] != "元/默认基础单位" and item["factor"] != factor:
                    return candidates, "conflicting_unit", f"{location} 与本行金额原列或另一声明尺度冲突"
                prior_currency = item.get("unit_currency")
                if currency and prior_currency and prior_currency != currency:
                    return candidates, "currency_unit_conflict", f"{location} 与金额原列所报币种冲突"
                new.append({**item, "unit": unit, "factor": factor, "unit_currency": currency or prior_currency or ""})
                witnesses.append(f"{location}→R{number}C{item['index'] + 1}")
            resolved[field] = new
    return resolved, None, "、".join(witnesses)
