"""Bind documentary unit assignments to the monetary columns in their source region."""
import datetime
import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from decimal import Decimal

from . import table_import as source, table_sign_declarations, unit_statement_reading, unit_suspicion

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

# Ruling R1 (2026-12-10; unit_statement_reading; external review of c00dfb3):
# a unit cue in a valid record row has two outcomes only. It states no unit
# when the cell passes every test of record_scope, which only a narrative
# with no unit, scale, numeral, currency, scaling or scope word does;
# otherwise it keeps the former reading's rule for the region. A remark
# mentioning an amount (本行ATM存款2万元) keeps the region too: rather held
# than read at a wrong magnitude.
_ISO_WORDS = "|".join(sorted((code.casefold() for code in source._ISO_CURRENCIES), key=len, reverse=True))
_CURRENCY_WORDS = "|".join(sorted((re.escape(name.casefold()) for name in source._CURRENCY if not name.isascii()),
                                  key=len, reverse=True))
_SCALE_CHARS = "十拾百佰千仟万萬亿億"
_UNIT_CHARS = "元圆圓块角分厘" + _SCALE_CHARS
# 1. A word of this closed list names no unit although it holds a unit
# character, unless 以, 按, 用, 依, 照 or a colon comes right before it.
NON_UNIT_WORDS = ("元旦", "元宵", "元月", "元素", "元件", "单元", "公元", "分期", "分行", "分公司", "分店", "分部",
                  "分钟", "分别", "分配", "分析", "分类", "部分", "充分", "百货", "分摊", "分支机构")
_NON_UNIT = re.compile("|".join(sorted(NON_UNIT_WORDS, key=len, reverse=True)))
_NON_UNIT_BLOCKED = re.compile(r"[以按用依照:]\s*$")
# 2. Chinese numerals.
_NUMERAL = re.compile(r"[零〇一二两三四五六七八九十壹贰貳叁參肆伍陆陸柒捌玖拾佰仟]")
# 3. Currencies: names, generic names, ISO codes, 美刀 and the characters of
# currency words. 人民币 (the default) counts only where something is counted in it.
_DEFAULT_CURRENCY = re.compile(r"人民币|人民幣|(?<![a-z])(?:rmb|cny)(?![a-z])")
_CURRENCY = re.compile(rf"{_CURRENCY_WORDS}|折算币|本位币|原币|外币|本币|美刀|美分|欧分|"
                       rf"[币幣圓圆円镑磅铢布盾郎索]|(?<![a-z])(?:{_ISO_WORDS})(?![a-z])")
# Any run of marks between words: spaces, quotes, brackets, dots, dashes.
_FILL = r"[^0-9a-z\u4e00-\u9fff]*"
_ASSIGNING_MARK = re.compile(r"[:=(\[]\s*$")
_ASSIGNING_WORD = re.compile(rf"(?:以|按|用|依|照|为|為|是){_FILL}$")
# 4. Words that change a magnitude in themselves. 扣除 and 除外 divide nothing.
_SCALING = re.compile(
    r"单位|單位|乘|(?<![去扣剔删排免解清])除(?!外|另有|非|了|去)|×|\*|÷|[0-9]\s*/\s*[0-9]|小数点|移位|右移|左移|位|倍|面额|缩小|放大|扩大|比例|"
    r"代表|等于|(?<![0-9:])1\s*:\s*[0-9]+(?![0-9]*:)|"
    r"(?<![a-z])(?:cents?|units?|scaled?|denominat[a-z]*|in|thousands?|millions?|[0-9]*k|w)(?![a-z])|"
    # The ASCII unit words of the table reader (yuan, cny, cent, jiao, ...) and the letter scales.
    "(?<![a-z])(?:" + "|".join(sorted({key for key in source._UNIT if key.isascii()} | {"m", "mn", "bn"},
                                      key=len, reverse=True)) + ")(?![a-z])")
# 5. Words that reach beyond one record. 其他, 其余 only before 行, 笔, 各,
# 均, 同, 亦, 也, 相同, 类推, 适用 (转账给其他账户 names nothing).
_REGION_WORDS = re.compile(r"本表|全表|整表|表内|本页|以下|以上|各行|各笔|每笔|每行|全部|所有|整个|全体|一切|"
                           r"(?:其他|其余)(?:行|笔|各|均|同|亦|也|相同|类推|适用)|均|统一|一律|"
                           r"(?:下|余|后|上表|全表|以下)同|同(?:上|下|前)|适用|类推|自.{0,12}起|[本此该这]笔起|开始|之后|以后|后续")
# Letters spaced apart are read together (U S D is USD).
_SPACED_LETTERS = re.compile(r"(?<![a-z])[a-z](?:\s[a-z])+(?![a-z])")
# A number may stand in the cell, never right after a word that counts in it,
# and never beside a counting verb.
_NUMBER_COUNTED = re.compile(rf"(?:以|按|(?<![费使应作借调启日零动引信专适占挪备通利采])用|依|照|为|為|是|每|代表|等于|折合)"
                             rf"{_FILL}[0-9]")
# After a colon or equals sign a number is counted only when what precedes it
# names a measure (金额=10000, 倍率:100); a key and its value (ref=1234) are not.
_KEYED_NUMBER = re.compile(rf"[:=]{_FILL}[0-9]")
_MEASURE_KEY = re.compile(rf"(?:金额|数额|发生额|单位|倍率|比例|尺度|面额|[{_UNIT_CHARS}]|{_CURRENCY_WORDS}|"
                          rf"(?<![a-z])(?:{_ISO_WORDS})){_FILL}$")


def _keyed_number(value):
    return any(_MEASURE_KEY.search(value[:match.start()]) for match in _KEYED_NUMBER.finditer(value))
_COUNTING = re.compile(r"(?<![共合总累小统會会设])计(?!息|费|提|收|划|算机)|計|列示|表示|记载|記載|填列|结算|核算|"
                       r"入账|入帐|记账|记帐|登记|列报|显示|顯示|标示|为准|为基数|汇总|录入|展示|结存|换算|換算|"
                       r"折算|折(?!扣)|为单位|反映|披露|填报|报送|结转")
_DIGIT = re.compile(r"[0-9]")
# 6. Letters name a currency or unit only where something is counted in them:
# after 以, 按, 折合, a colon, an amount or currency word (交易金额以USDT结算,
# 币种:HKD, 本笔金额USDT), or before a counting verb (金额折合USDT入账, 金额以ETH计);
# a merchant name, number or abbreviation (支付宝ABCDEFGH订单) names none.
_LATIN_COUNTED = re.compile(
    rf"(?:以|按|用|依|照|为|為|是|折合|折算|折|:|=|计价|计量|币种|货币|币别|单位|金额|数额|发生额|余额){_FILL}"
    rf"[a-z]+(?![a-z])|(?<![a-z])[a-z]+{_FILL}(?:{_COUNTING.pattern})")
# f. What 以, 按, 用, 依 or 照 introduces (reviews of c00dfb3 and c718124). The
# 以 of 不足以, 足以, 难以, 可以, 所以, 予以, 加以, 得以, 借以, 用以, 据以 is no
# such word, nor the 用 of 可用, 使用, 费用 and the like, nor the 照 of 护照,
# 执照 (按照, 依照, 依据, 参照 lead as one word). A number right after it (金额以10000核算, 金额按1/100记账) is a
# scale unless a count follows (按3笔, 以2026年). One to ten characters and then
# a counting verb (金额以卢比结算, 余额以林吉特顯示) name a measure unless the
# object is made only of narrative words (_narrative). With an amount subject
# (金额, 数额, 发生额, 余额, 收入, 支出, 手续费) any other object does, whatever
# follows (金额按美刀, 余额以卢比导出).
_LEAD = re.compile(r"(?:按照|依照|依据|参照|(?<![足难可所予加得借用据])以|按|(?<![可使费作应采启信通适利引日占调挪运借享专公])用|"
                   rf"(?<![按依参对关执护拍牌观])照|(?<![皈相])依){_FILL}")
_LEAD_NUMBER = re.compile(r"[0-9][0-9.,/]*\s*(?P<next>.?)")
_COUNT_WORDS = "笔期次天日月年个号%"
_COUNT_VERB = (r"计价|计量|计|計|列示|表示|记载|記載|填列|结算|核算|入账|入帐|记账|记帐|登记|列报|显示|顯示|标示|"
               r"为准|为基数|汇总|录入|展示|结存|折算|换算|反映|披露|填报|报送|结转")
_LEAD_OBJECT = re.compile(rf"(?P<obj>[0-9a-z\u4e00-\u9fff]{{1,10}}?){_FILL}(?:{_COUNT_VERB})")
_LEAD_WORD = re.compile(r"[0-9a-z\u4e00-\u9fff]{1,12}")
_AMOUNT_SUBJECT = re.compile(r"金额|数额|发生额")
_ENDING_SUBJECT = re.compile(r"余额|收入|支出|手续费")
# The words a narrative object may be made of (宁少勿多): 以实际扣款为准,
# 以次日对账单为准 and 以银行系统记录为准 count nothing; 以实际卢比入帐 does.
NARRATIVE_OBJECTS = ("日", "月", "年", "季度", "实际", "规定", "合同", "约定", "现金", "银行系统记录", "对账单",
                     "次日", "当日", "当天", "扣款", "支付", "到账")
_NARRATIVE = re.compile("(?:" + "|".join(sorted(NARRATIVE_OBJECTS, key=len, reverse=True)) + ")+")


# Business nouns and the words that end a narrative object (以账户余额为主,
# 按交易记录核对). An object is narrative only when made entirely of these and
# the narrative words: 以卢比记录 and 以里拉余额显示 hold a word outside them.
BUSINESS_NOUNS = ("账户", "余额", "金额", "交易", "资金", "款项", "存款", "收入", "支出", "记录",
                  "为主", "为宜", "为限", "为准", "核对")
_NARRATIVE_OR_BUSINESS = re.compile(
    "(?:" + "|".join(sorted((*NARRATIVE_OBJECTS, *BUSINESS_NOUNS), key=len, reverse=True)) + ")+")


def _narrative(word):
    """Whether an object is made only of narrative words and business nouns."""
    return bool(_NARRATIVE_OR_BUSINESS.fullmatch(word))


# g. 计价 and 计量 with what they name (计价:卢比, 金额计价为里拉, 金额折合卢比计价).
_SUBJECT = r"(?:交易金额|金额|余额|收入|支出|手续费|数额|发生额)"
# 计量 or 计价 in a name of a body or a thing (某某计量检测公司, 天成计量检定中心,
# 计价器具) names no measure.
_PRICED_THING = ("检测", "检定", "校准", "测试", "技术", "服务", "器具", "仪器", "仪表", "设备", "公司", "中心",
                 "研究", "院", "所", "站", "局", "协会", "有限")
_PRICED_BODY = re.compile(r"(?:计价|计量).{0,6}?(?:公司|中心|研究院|研究所|有限|集团|检测站)")
# With 为, 是, a colon or an equals sign the object is named whatever follows
# (计价:卢比（某某公司）); right after 计价 or 计量, a name skips it.
_PRICED_AFTER = re.compile(rf"(?:计价|计量)\s*(?:为|是|[:=])\s*{_FILL}(?P<obj>[\u4e00-\u9fff]{{1,6}})|"
                           rf"(?:计价|计量)(?!的|方式|方法|标准|规则|依据|原则|{'|'.join(_PRICED_THING)})"
                           rf"{_FILL}(?P<direct>[\u4e00-\u9fff]{{1,6}})|"
                           rf"{_SUBJECT}的?(?:计价|计量)(?:为|是)?{_FILL}(?P<obj2>[\u4e00-\u9fff]{{1,6}})")
_PRICED_BEFORE = re.compile(rf"{_SUBJECT}{_FILL}(?:折合|以|按|为|是|用)?{_FILL}(?P<obj>[\u4e00-\u9fff]{{1,6}}?){_FILL}(?:计价|计量)")


def _counted_object(value):
    amounts = bool(_AMOUNT_SUBJECT.search(value))
    ending = bool(_ENDING_SUBJECT.search(value))
    leads = list(_LEAD.finditer(value))
    if amounts:
        # 金额可以卢比结算: with an amount subject, the 以 of 可以 introduces too.
        leads += list(re.finditer(rf"(?<=可)以{_FILL}", value))
    for lead in leads:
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
        if word and not _narrative(word.group()) and (amounts or ending):
            return True
    for priced in _PRICED_AFTER.finditer(value):
        if priced["direct"] and _PRICED_BODY.match(value, priced.start()):
            continue
        if not _narrative(priced["obj"] or priced["direct"] or priced["obj2"]):
            return True
    return any(not _narrative(priced["obj"]) for priced in _PRICED_BEFORE.finditer(value))


_AMOUNT_LIKE = re.compile(r"[+\-(]?\s*[¥$]?\s*[0-9][0-9, ]*(?:\.[0-9]+)?\s*\)?(?:元)?")
_TIME_WHOLE = re.compile(r"(?:19|20)[0-9]{2}(?:[-/.年]?[01]?[0-9][-/.月]?[0-3]?[0-9]日?)"
                         r"(?:[ t]*[0-2]?[0-9][:时][0-5][0-9](?:[:分][0-5][0-9](?:\.[0-9]+)?秒?)?)?"
                         r"(?:\s*(?:z|[+-][0-9]{2}:?[0-9]{2}))?"
                         r"|(?:19|20)[0-9]{12}")


def _plain(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).strip().casefold()


def record_scope(text):
    """How far a cue in a valid record row reaches (R1): "none" or "region"."""
    value = _SPACED_LETTERS.sub(lambda m: m.group().replace(" ", ""), _plain(text))  # U S D is USD
    if (_REGION_WORDS.search(value) or _SCALING.search(value) or _NUMERAL.search(value)
            or _LATIN_COUNTED.search(value) or _NUMBER_COUNTED.search(value) or _keyed_number(value)
            or _counted_object(value)
            or _DIGIT.search(value) and _COUNTING.search(value)):
        return "region"
    left, last = [], 0
    for match in _DEFAULT_CURRENCY.finditer(value):
        before = value[:match.start()]
        if _ASSIGNING_MARK.search(before) or _ASSIGNING_WORD.search(before):
            return "region"  # 以人民币, 按「人民币」, 单位:人民币
        left.extend((value[last:match.start()], " "))
        last = match.end()
    left.append(value[last:])
    joined = "".join(left)
    left = _NON_UNIT.sub(lambda m: m.group() if _NON_UNIT_BLOCKED.search(joined[:m.start()]) else " ", joined)
    if re.search(f"[{_UNIT_CHARS}]", left) or _CURRENCY.search(left):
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
        # A formula cell is read by its stored result (cell reading): a value.
        if _AMOUNT_LIKE.fullmatch(text) or _TIME_WHOLE.fullmatch(text) or text.startswith("="):
            return True
    return False


# Unit statements the former reading did not collect (external review of
# c00dfb3, item 5): English (Amounts in thousands of CNY, Amounts in 10k CNY),
# traditional characters (金額單位：萬元) and a caption in brackets
# (所有交易金额（人民币万元）). Under unit_statement_reading they enter the
# existing scope and scale checks: converted when verified, else held.
_TRADITIONAL = str.maketrans("額單萬億仟佰計為數幣圓", "额单万亿千百计为数币圆")
# The bracket holds nothing but a currency, a scale or minor unit and 元 or 整:
# 金额（人民币万元）, never 订单金额（百度） or 金额（十月）.
_FURTHER_CUE = re.compile(r"amounts?in(?:thousand|million|[0-9]+k|k(?=of|$))|"
                          r"(?:金额|数额|发生额)[(\[【](?:人民币|rmb|cny|美元|港币|港元|欧元|日元|英镑)?"
                          r"(?:[十百千万亿]{1,2}[元圆块]?|[分角厘])整?[)\]】]")


def _statement(text):
    if not isinstance(text, str) or len(text) < 3:
        return None
    value = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold().rstrip("。.")
    further = unit_statement_reading.active()
    if further:
        value = value.translate(_TRADITIONAL)
    if _BASE_UNIT_CAPTION.fullmatch(value):
        return None
    if value in MINOR_UNITS or value in {"cents", "cent"}:
        return "", "", ""
    if not _CUE.search(value) and not (further and _FURTHER_CUE.search(value)):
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
                if not isinstance(value, str):
                    continue
                claim = _statement(value)
                if not claim and unit_statement_reading.active() and unit_suspicion.suspect(value):
                    claim = ("", "", "")  # the conservative ruling: the same test as collect
                if not claim:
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


_TEXT_FIELDS = frozenset({"summary", "channel", "feedback_reason", "status"})
_ROW_SUBJECTS = frozenset({"金额", "交易金额", "发生额", "交易发生额"})


def collect(rows, first, initial, profile, sections, included, *, single_sheet, signed_contract, endpoint_notes):
    if first is None:
        return {}
    active = unit_statement_reading.active()
    claims = []
    cells = []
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
            if signed_contract and table_sign_declarations.parse(value):
                continue
            claim = _statement(value)
            if not claim and col in note_columns and _note_unit_cue(value):
                if not (separate_effects and complete_event_statement(value)
                        or col == bank_summary and len(row) == len(rows[first]) and bank_activity_label(value)):
                    claim = ("", "", "")
            if active:
                # The conservative ruling reads every text cell (below).
                cells.append((pos, col, claim, value))
            elif claim:
                claims.append((pos, col, claim, value))
    if not claims and not (active and any(claim or unit_suspicion.prefilter(value) for _, _, claim, value in cells)):
        return {}
    boundaries = [first + 1]
    candidates = initial
    def unit_columns(mapping):
        return {item["index"] + 1 for field, items in mapping.items()
                if field.endswith("_unit") for item in items}
    def core_columns(mapping):
        return {item["index"] + 1 for field, items in mapping.items() if field not in _TEXT_FIELDS for item in items}
    def record_columns(mapping):
        return {item["index"] for field in (*_MOVEMENT, "trade_time") for item in mapping.get(field, ())}
    scalar_columns = {first + 1: unit_columns(initial)}
    record_scopes = {first + 1: record_columns(initial)}
    cores = {first + 1: core_columns(initial)}
    mappings = {first + 1: initial}
    for pos in range(first + 2, len(rows) + 1):
        row = rows[pos - 1]
        if not row or included is not None and pos not in included:
            continue
        if pos in sections or source._later_header(row, candidates, profile):
            boundaries.append(pos)
            candidates = source._candidates(row, profile)
            scalar_columns[pos] = unit_columns(candidates)
            record_scopes[pos] = record_columns(candidates)
            cores[pos] = core_columns(candidates)
            mappings[pos] = candidates
    preamble_cells = sum(bool(source._text(cell)) for row in rows[:first] for cell in row or ())
    by_region = defaultdict(list)

    def region_of(pos):
        return boundaries[max(bisect_right(boundaries, pos) - 1, 0)]

    def unit_cell(pos, col, region):
        if pos > region and col in scalar_columns[region]:
            scalar = source._unit_token(rows[pos - 1][col - 1])
            # This is the original row's unit cell. Its monetary role, factor
            # and competing unit fields are checked together by
            # _financial_candidates; it declares nothing about other rows.
            return scalar in source._UNIT or scalar in MINOR_UNITS
        return False

    def place(pos, col, claim, value, region, every_region=False):
        scope, subject, unit = claim
        if every_region:
            # A statement before the header (other than one verified 本表 line)
            # or between tables reaches every region it may describe.
            for possible in boundaries:
                by_region[possible, 0].append((pos, col, "", "", unit, bool(signed_contract)))
            return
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
            return
        if subject in {"手续费", "手续费率", "票据费率"} and unit and re.fullmatch(r"[a-z0-9.‰%一-鿿]+", unit):
            if _CUE.search(unit):
                subject = ""  # a second assignment cannot be hidden in the RHS
            elif unit in MINOR_UNITS or unit in source._UNIT or unit in {"美元", "%", "‰"}:
                return
        if scope in {"本行", "本笔"}:
            if pos < region:
                return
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
                return
        by_region[region, location].append((pos, col, scope, subject, unit, bool(signed_contract)))

    if not active:
        for pos, col, claim, value in claims:
            region = region_of(pos)
            if pos in boundaries or unit_cell(pos, col, region):
                continue
            place(pos, col, claim, value, region)
        return by_region

    # The conservative ruling (unit_suspicion): rule 1 is the former cue, rules
    # 2 to 4 one cell's features, rule 5 two neighbouring cells. On a valid
    # record row only WA and WB release a suspect cell; anywhere else a suspect
    # cell keeps the region's rule (before the header: every region).
    by_row = defaultdict(list)
    for pos, col, claim, value in cells:
        by_row[pos].append((col, claim, value))
    kinds = {}
    for pos in by_row:
        region = region_of(pos)
        if pos in boundaries:
            kinds[pos] = "header"
        elif pos < region:
            kinds[pos] = "preamble"
        elif _record_row(rows[pos - 1], record_scopes[region]):
            kinds[pos] = "record"
        else:
            kinds[pos] = "note"
    joined = defaultdict(list)
    for pos, items in by_row.items():
        kind = kinds[pos]
        if kind == "header":
            continue
        region = region_of(pos)
        wide = [(col, value) for col, _, value in sorted(items, key=lambda item: item[0])
                if kind != "record" or col not in cores[region]]
        for (left_col, left), (right_col, right) in zip(wide, wide[1:]):
            if unit_suspicion.adjacent(left, right):
                joined[pos, left_col].append(left + right)
                joined[pos, right_col].append(left + right)
        if kind != "record":
            below = by_row.get(pos + 1, ())
            if below and kinds.get(pos + 1) == kind:
                under = dict((col, value) for col, _, value in below)
                for col, value in wide:
                    if col in under and unit_suspicion.adjacent(value, under[col]):
                        joined[pos, col].append(value + under[col])
                        joined[pos + 1, col].append(value + under[col])
    for pos, items in sorted(by_row.items()):
        kind = kinds[pos]
        if kind == "header":
            continue
        region = region_of(pos)
        for col, claim, value in items:
            if unit_cell(pos, col, region):
                continue
            # A formula is read by its stored result, never as a statement.
            wide = (kind != "record" or col not in cores[region]) and not value.lstrip().startswith("=")
            texts = joined.get((pos, col), [])
            suspected = bool(claim) or bool(texts) or wide and unit_suspicion.suspect(value)
            scaled = False
            if kind == "record" and wide and not suspected and unit_suspicion.prefilter(value):
                # A quantity ten powers away from this row's amount (金额 2, 本行ATM存款2万元)
                # suggests the column is shown at a scale: the region's rule.
                scaled = unit_suspicion.scaled_quantity(
                    value, unit_suspicion.row_amounts(rows[pos - 1], mappings[region]))
                suspected = scaled
            if not suspected:
                continue
            scope = claim[0] if claim else ""
            if kind == "record":
                # 本笔 keeps the former row-scoped reading only with no scope
                # word and a verifiable unit of the row's amount.
                if (scope == "本笔" and "S" not in unit_suspicion.features(value)["R"]
                        and claim[1] in _ROW_SUBJECTS and (claim[2] in source._UNIT or claim[2] in MINOR_UNITS)):
                    place(pos, col, claim, value, region)
                    continue
                amounts = unit_suspicion.row_amounts(rows[pos - 1], mappings[region])
                if not scaled and scope not in {"另表", "本文件"} and all(
                        unit_suspicion.wa(text) or unit_suspicion.wb(text, amounts) or unit_suspicion.wc(text, amounts)
                        for text in (value, *texts)):
                    continue
            claim = claim or ("", "", "")
            if claim[0] in {"本行", "本笔"}:
                claim = ("", "", claim[2])
            if kind == "preamble":
                if preamble_cells == 1 and claim[0] in {"本表", "本表区"}:
                    place(pos, col, claim, value, region)  # one verified 本表 line, converted as before
                else:
                    place(pos, col, claim, value, region, every_region=True)
                continue
            following = bisect_right(boundaries, pos)
            if kind == "note" and following < len(boundaries):
                # Between two tables: both may be meant.
                for possible in (region, boundaries[following]):
                    by_region[possible, 0].append((pos, col, "", "", claim[2], bool(signed_contract)))
                continue
            place(pos, col, claim, value, region)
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
