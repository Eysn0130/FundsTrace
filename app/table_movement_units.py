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

# Ruling R1 (2026-12-10; unit_statement_reading; structure of the review of
# 8113721): a cue in a valid record row governs its whole region unless it is
# shown to be less. It states no unit only when every unit or scale word in it
# counts a quantity (2万元, 500元, 三千元: an amount the remark mentions) and
# it holds no word that assigns or converts a measure; a remark with neither
# is no statement either. It withholds only its row when it names only its
# own record and nothing reaching further. Everything else keeps the region.
_ISO_WORDS = "|".join(sorted((code.casefold() for code in source._ISO_CURRENCIES), key=len, reverse=True))
_CURRENCY_WORDS = "|".join(sorted((re.escape(name.casefold()) for name in source._CURRENCY if not name.isascii()),
                                  key=len, reverse=True))
_SCALE_CHARS = "十拾百佰千仟万萬亿億"
_LATIN_SCALE = r"(?<![a-z])(?:cents?|k|w|m|mn|bn)(?![a-z])"
_LATIN_UNIT = rf"(?<![a-z])(?:{_ISO_WORDS}|cents?|yuan|k|w|m|mn|bn)(?![a-z])"
# One-character units and scales. Each is a unit or scale word wherever it
# stands (integration review of 1c7895b: 金额以元表示, 金额以分填列), except
# inside a word of this closed list, which names no unit. Kept short: a word
# missing from it only withholds a region, never reads an amount wrongly.
_UNIT_CHARS = "元圆块角分厘" + _SCALE_CHARS
NON_UNIT_WORDS = ("元旦", "元宵", "元月", "元素", "元件", "单元", "公元", "分期", "分行", "分公司", "分店", "分部",
                  "分支", "分钟", "分别", "分配", "分析", "分类", "部分", "充分", "百货", "百姓", "万科", "万达", "千万")
_NON_UNIT = re.compile("|".join(sorted(NON_UNIT_WORDS, key=len, reverse=True)))
# A currency (人民币, USD; 原币, 外币, 本位币, 本币, 折算币 without naming
# which) does not change a magnitude: it is a unit word only where something
# is counted in it.
_CURRENCY_TERM = rf"(?:{_CURRENCY_WORDS}|折算币|本位币|原币|外币|本币|(?<![a-z])(?:{_ISO_WORDS}|yuan)(?![a-z]))"
_UNIT_WORD = re.compile(
    rf"[{_UNIT_CHARS}]|美分|欧分|{_LATIN_SCALE}|"
    rf"(?:以|按|为|為|是|用|依|照|单位|單位)[\s:=]*(?:人民币)?{_CURRENCY_TERM}|{_CURRENCY_TERM}\s*(?:计|計|为单位|列示)")
# 以, 按, 用, 依 or 照 right before a unit, scale or currency counts the
# amounts in it, whatever follows (以分期 included): the region's rule.
_COUNTED_IN = re.compile(rf"(?:以|按|用|依|照)\s*(?:人民币\s*)?(?:[{_UNIT_CHARS}]|{_CURRENCY_TERM})")
# A quantity with its unit or scale: 2万元, 500元, 1.5万, 三千元, 人民币2万元.
# A Chinese quantity begins with a digit numeral (一 to 九), never a bare scale.
_QUANTITY = re.compile(
    rf"(?:{_CURRENCY_WORDS}|rmb|cny|[¥$])?\s?"
    r"(?:[0-9][0-9,]*(?:\.[0-9]+)?|[零〇一二两三四五六七八九壹贰貳叁參肆伍陆陸柒捌玖][零〇一二两三四五六七八九十百千万亿壹贰貳叁參肆伍陆陸柒捌玖拾佰仟萬億]*)\s?"
    rf"(?:[{_SCALE_CHARS}]{{1,2}}(?:元|圆|块|{_CURRENCY_WORDS})?|(?:元|圆|块|角|分|厘|美分|欧分|{_CURRENCY_WORDS}|{_LATIN_UNIT}))"
    rf"(?:{_CURRENCY_WORDS})?")
# Words that change a magnitude in themselves (real-case review of 0d16a3e):
# a multiplier, divisor, ratio, denomination or 单位. Words that only count,
# record or show (计, 列示, 表示, 记载, 填列, 计量, 计价, 换算, 折, 为单位)
# state a unit only with a unit word (_UNIT_WORD): 可追溯计量的业务,
# 按规定计价 and 已列示于对账单 state none. 扣除 and 除外 divide nothing.
_SCALING = re.compile(
    r"单位|單位|乘|(?<!扣)除(?!外)|×|\*|倍|面额|缩小|放大|扩大|比例|(?<![0-9:])1\s*:\s*[0-9]+(?![0-9]*:)|"
    r"(?<![a-z])(?:cents?|units?|scaled?|denominat[a-z]*)(?![a-z])|(?<![a-z])in\s*(?:thousands?|millions?)(?![a-z])")
# Words that reach beyond one record: a cell that assigns a unit and has any
# of them governs its region (同 only as 下同, 同上, 同下, 后同; 起 only as 自…起,
# 本笔起, 此笔起; 及 only before 以下, 之后, 以后, 后续).
_REGION_WORDS = re.compile(r"本表|以下|以上|全部|所有|各行|各笔|均|统一|一律|下同|同上|同下|后同|自.{0,12}起|[本此该这]笔起|"
                           r"开始|之后|以后|后续")
# A record named as such: 此笔, 该笔, 这笔, 本笔; 本行, 此行, 该行 (本行 is also
# "our bank") only right before an amount word or 以, 按.
_OWN_RECORD = re.compile(r"此笔|该笔|这笔|本笔|(?:本行|此行|该行)(?:(?:交易|发生|收入|支出)?金额|数额|余额|发生额|以|按)")
_AMOUNT_LIKE = re.compile(r"[+\-(]?\s*[¥$]?\s*[0-9][0-9,]*(?:\.[0-9]+)?\s*\)?(?:元)?")
_TIME_LIKE = re.compile(r"(?:19|20)[0-9]{2}\D{0,2}[01]?[0-9]\D{0,2}[0-3]?[0-9]")


def _plain(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip().casefold()


_AMOUNT_SUBJECT = re.compile(r"金额|数额|发生额")
_ASSIGNED_QUANTITY = re.compile(r"(?:以|按)\s?$")


def _counts_unit(value):
    """Whether the cell names a unit beyond the quantities it mentions. With an
    amount subject, a quantity right after 以 or 按 is what the amounts are
    counted in (金额以1万元, 金额按10000元): that is a unit."""
    keep = bool(_AMOUNT_SUBJECT.search(value))
    remainder, assigned = [], False
    last = 0
    for match in _QUANTITY.finditer(value):
        remainder.append(value[last:match.start()])
        if keep and _ASSIGNED_QUANTITY.search(value[:match.start()]):
            assigned = True
        remainder.append(" ")
        last = match.end()
    remainder.append(value[last:])
    return (assigned or bool(_COUNTED_IN.search(value))
            or bool(_UNIT_WORD.search(_NON_UNIT.sub(" ", "".join(remainder)))))


def record_scope(text):
    """How far a cue in a valid record row reaches (R1): "none", "row" or "region"."""
    value = _plain(text)
    if not _SCALING.search(value) and not _counts_unit(value):
        return "none"
    if _OWN_RECORD.search(value) and not _REGION_WORDS.search(value) and "单位" not in value:
        return "row"
    return "region"


def _record_row(row, columns):
    """Whether a physical row is itself a transaction record: an amount or a time in its region's columns."""
    for index in columns:
        value = source._raw(row[index]) if index < len(row) else None
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float, Decimal, datetime.date)):
            return True
        text = unicodedata.normalize("NFKC", str(value)).strip()
        if _AMOUNT_LIKE.fullmatch(text) or _TIME_LIKE.search(text):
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
        # assigns no unit states none; one that names only its own record
        # withholds that row. Every other cue keeps the region's rule.
        if unit_statement_reading.active() and scope in {"本行", "本笔"} and _REGION_WORDS.search(_plain(value)):
            # 本笔起按万元计: a row-scoped wording that reaches the rows after it.
            scope, subject = "", ""
        if (unit_statement_reading.active() and pos > region and scope not in {"本行", "本笔", "另表", "本文件"}
                and _record_row(rows[pos - 1], record_scopes[region])):
            reach = record_scope(value)
            if reach == "none":
                continue
            if reach == "row":
                by_region[region, pos].append((pos, col, "", "", "", bool(signed_contract)))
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
