"""Bind documentary unit assignments to the monetary columns in their source region."""
import datetime
import re
import unicodedata
from bisect import bisect_right
from collections import Counter, defaultdict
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


# These expressions identify a declaration, never a conversion factor.
# Treat the scope as unknown unless the original assignment grammar can
# attach a stated unit to its own field. A business name such as 万达广场
# or 百度 inside parentheses is not a scale.
_SCALE_CAPTION = re.compile(
    r"(?:金额|金額|餘額|余额|发生额|發生額|单位|單位)[:=]?[(\[]"
    r"(?:人民币|人民幣|cny|rmb|美元|usd)?(?:[十拾百佰千仟万萬亿億兆]+[元圆圓园]?|[角分厘])"
    r"(?=[)\],;、]|人民币|人民幣|cny|rmb|美元|usd)"
    r"|(?:金額|餘額|發生額)?單位[:=為是]?(?:人民幣)?[百佰千仟萬億]+[元圓]")
_SCALE_EQUATION = re.compile(
    r"(?:金额|金額|余额|餘額|发生额|發生額|数值|原值)=(?:原始?|实际|表列|展示|导出|显示)?"
    r"(?:金额|金額|余额|餘額|发生额|發生額|数值|值)的?(?:[×*x÷/]\d|\d+(?:\.\d+)?[%‰])"
    r"|(?:金额|金額|余额|餘額|发生额|發生額)(?:[×*x÷/]\d+(?:\.\d+)?(?:元|倍)?(?:[,;。]|$)|减半后(?:予以)?列示)")
_ENGLISH_SCALE = re.compile(
    r"amounts?in(?:cny|rmb|usd)?(?:thou(?:sands?)?|millions?|billions?|\d[\d,]*(?:k|s|yuan)|"
    r"(?:k|mn|bn)(?:cny|rmb|usd|$)|[^()]{1,40}\(\d+(?:cny|rmb|usd)percount\))"
    r"|amounts?\((?:cny|rmb|usd)['’]0{3,}\)"
    r"|(?:amounts?shownare|amounts?are)\d+(?:\.\d+)?[%‰]of")
_WIDER_THAN_ROW = re.compile(r"出具|开具|签发|打印|全[表部]|整[表份]|各笔|每笔|所有|其余|其他|本表|本文件|后同")


def _statement(text):
    if not isinstance(text, str) or len(text) < 3:
        return None
    value = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold().rstrip("。.")
    if _BASE_UNIT_CAPTION.fullmatch(value):
        return None
    if value in MINOR_UNITS or value in {"cents", "cent"}:
        return "", "", ""
    if unit_statement_reading.active():
        if "额" in value or "額" in value or "单位" in value or "單位" in value or "原值" in value:
            if _SCALE_CAPTION.search(value) or _SCALE_EQUATION.search(value):
                return "", "", ""
        if "amount" in value and _ENGLISH_SCALE.search(value.replace("\u200b", "")):
            return "", "", ""
    if not _CUE.search(value):
        return None
    match = _ASSIGN.fullmatch(value)
    if not match:
        return "", "", ""
    scope, subject, unit = match.group("scope", "subject", "unit")
    if unit_statement_reading.active() and scope in {"本行", "本笔"} and _WIDER_THAN_ROW.search(value):
        return "", "", ""  # 本行 may name the issuing bank, not a single physical row.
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


_AMOUNT_LIKE = re.compile(r"[+\-(]?\s*[¥$]?\s*[0-9][0-9, ]*(?:\.[0-9]+)?\s*\)?(?:元)?")
_TIME_WHOLE = re.compile(r"(?:19|20)[0-9]{2}(?:[-/.年]?[01]?[0-9][-/.月]?[0-3]?[0-9]日?)"
                         r"(?:[ t]*[0-2]?[0-9][:时][0-5][0-9](?:[:分][0-5][0-9](?:\.[0-9]+)?秒?)?)?"
                         r"(?:\s*(?:z|[+-][0-9]{2}:?[0-9]{2}))?"
                         r"|(?:19|20)[0-9]{12}")


def _record_row(row, columns):
    """Whether a physical row is itself a transaction record: a whole amount or a whole time in its region's columns."""
    for index in columns:
        cell = row[index] if index < len(row) else None
        if isinstance(cell, source._WorkbookValue) and cell.formula:
            return True  # a formula cell is read by its stored result (cell reading): a value
        value = source._raw(cell)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float, Decimal, datetime.date)):
            return True
        text = unicodedata.normalize("NFKC", str(value)).strip().casefold()
        if _AMOUNT_LIKE.fullmatch(text) or _TIME_WHOLE.fullmatch(text):
            return True
    return False


_INSPECTION = re.compile(r"(?:19|20)[0-9]{2}年计量器具([一-鿿]{0,4})检(?:费)?")
_CASH_FEE = re.compile(r"(?:个人|企业)本币本行(?:同城|异地|跨省|省内|省外|本地)取现(?:手续)?费"
                       r"|本行(?:取款|取现),手续费[0-9]+[.][0-9]{2}元")
_DISCLAIMER = re.compile(r"([一-鿿]{0,24}账户[一-鿿]{0,24}),余额请以账户余额为主/(.+)")
_SCALE_TAIL = re.compile(r"缩[小减]|扩大|放大|倍|乘以|除以|[全整]表|全[部体]|所有|各笔|每笔|"
                         r"(?:金[额額]|[余餘][额額]|发生额|数额|原值|数字|数值).{0,8}(?:均|为|是|按|以|采用|[万萬千百亿角分厘]|减半|[美欧港日英]元)|"
                         r"单位|单价|單位|币种|幣種|计量|计价|口径|换算|折算|乘以|除以|列示|按[分角厘]|"
                         r"倍率|[％%‰÷×]|(?:金额|余额|发生额|数额|原值|amount|balance|scale|factor)\s*[:=*+/\-]|"
                         r"(?:^|[,;。])(?:以|按)?(?:人民币|美元|cny|rmb|usd)?(?:[十百千万亿]*[分角厘元]|[0-9.]+倍)(?:$|[,;。])", re.I)


# A parallel reference elsewhere in the column says nothing about the
# scale of this row. Exclude instructions, ratios and currency assignments
# before even considering organisation names or transaction references.
_CURRENCY_CODE = "(?:" + "|".join(sorted(source._ISO_CURRENCIES | {"RMB"})) + ")"
_REFERENCE_INSTRUCTION = re.compile(
    # A rate can be expressed as a value per cell, without an operator
    # or an explicit word for scale. A fee amount alone is not a rate.
    r"(?:按|以|为|是|当作|采用|代表|表示|相当于|等于|视作|折合|对应|取作|作价)"
    r"(?:人民币)?(?:[0-9]+(?:[.][0-9]+)?|[零一二两三四五六七八九十百千万亿半]+)[元圆角分厘]|"
    r"每|计算|折|比率|比例|换算|一(?:单元格|格|栏|列|数|位|点|单位)|"
    r"(?:数值|记数|账面|计量|原数|交易值|原表|原单|本期).*[0-9]|"
    r"(?:计|算|折|抵|合|值|兑)[作份为]?(?:人民币)?[0-9零一二两三四五六七八九十百千万亿半.]+[元圆角分厘]|"
    r"记[账帐]|列[账帐]|记为|记作|实[际際]|显示|导出|填报|收支|交易[额額]|收付[额額]|"
    r"计入|记入|入[账帐]|计[为作]|均[以按]|(?:按|以|为|是|用|采用)[十百千万亿圆角分厘]|"
    r"分之|百分|千分|万分|成数|(?:零|一|二|三|四|五|六|七|八|九|[0-9])成|"
    r"原数|实数|系数|记载|一律|采[用纳]|按[照原]|全额|缩|"
    rf"(?:^|[按以为是用计记取列额值付收支或:,]){_CURRENCY_CODE}(?![0-9A-Za-z])|"
    rf"(?<![0-9A-Za-z]){_CURRENCY_CODE}$", re.I)


_ORDER_TEXT = re.compile(r"[A-Za-z0-9一-鿿() ,、·—.:;_/#@+*\-]{1,128}")
_MEASURE = re.compile(
    r"金额|金額|余额|餘額|发生额|發生額|数额|数值|数字|数目|原值|小数|[数总]额|币别|币值|本位币|本币|币制|"
    r"乘|除(?![去掉开]工资)|增减|缩放|减半|加倍|上调|下调|移位|进位|折合|系数|折成|取整|取值|汇总|统一|"
    r"本笔|全单|每行|表内|各行|整份|本表|本文件|本列|此列|此表|表中|计数|表格|"
    r"(?:按|以|为|是)(?:人民币|美元|[美欧]分|[十百千万亿]*元|[角分厘])|"
    r"(?i:amount|balance|unit|factor|scale|ratio|percent|currency)")


def _reference_description(tail):
    """A receipt label or bank reference cannot assign a value to a financial field."""
    words = re.sub(r"\s+", "", tail)
    if _MEASURE.search(words) or not _ORDER_TEXT.fullmatch(tail):
        return False
    # Structured identifiers, organisation names and dated descriptions.
    # A unit word alone or an unqualified numeric conversion is not a label.
    if re.fullmatch(r"(?:美元|人民币|[万千百亿]元|[角分厘])", words):
        return False
    if re.fullmatch(r"(?:还款|本金)[+](?:利息|手续费)|[0-9]+(?:[.]\d+)?[万千百]元?[一-鿿]{0,6}(?:利息|货款|钱)"
                    r"|[0-9]+[万千百]元?[一-鿿]{0,3}[0-9]+元[一-鿿]{1,4}[0-9]+元", words):
        return True
    if re.fullmatch(r"[一-鿿()、·—-]{2,64}", words):
        # Branches, organisations, store names and short labels often
        # contain numerals. Neither a bare unit nor a scale is a name.
        if re.fullmatch(r"[零一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟萬億]+[元圆角分厘]?", words):
            return False
        return (not re.search(r"[角厘]|[十百千万亿]元|[美欧日港]元|人民币|(?:按|以|为|是)[十百千万亿分]", words)
                or words.endswith(("公司", "银行", "支行", "分行", "利息")))
    return bool(re.search(r"[0-9A-Za-z]", words) and re.search(r"[一-鿿]", words)
                and not re.match(r"[0-9]+(?:[.][0-9]+)?[分角厘元万亿]", words))


def _business_note(value, *, reference_slot=False):
    """Recognize complete activity labels or an account notice followed by a separate reference."""
    text = unicodedata.normalize("NFKC", value).strip()
    inspection = _INSPECTION.fullmatch(text)
    if inspection:
        return unit_suspicion.pure(inspection[1])
    if (_CASH_FEE.fullmatch(text)
            or re.fullmatch(r"(?:理事|会员)?单位会费[0-9]+(?:[.][0-9]{2})?元", text)
            or re.fullmatch(r"收费项目:对公人民币转账[和与及、]汇款[(][一-鿿]{1,3}汇[)]"
                            r"-对公资金划转本行(?:同城|异地)\s+客户编号[0-9]+", text)):
        return True
    # 单位 denotes a corporate client in this tariff. 面额 describes
    # the card, not a scale on either money column of the statement.
    tariff = re.fullmatch(r"((?:结算|存款)[一-鿿]{1,6})业务手续费[(]单位[)]", text)
    if tariff:
        return unit_suspicion.pure(tariff[1]) and not _MEASURE.search(tariff[1])
    if re.fullmatch(r"[一-鿿]{2}:[一-鿿]{1,5}面额[一-鿿]{1,4}卡费用备注:[一-鿿]{1,8}", text):
        return (unit_suspicion.pure(text.replace("零钱包", "").replace("钱", ""))
                and not _MEASURE.search(text) and not _REFERENCE_INSTRUCTION.search(text))
    notice = _DISCLAIMER.fullmatch(text)
    if not notice or not unit_suspicion.pure(notice[1]):
        return False
    # The notice concerns the account balance. The following business
    # description can still contain its own independent scale assignment.
    tail = notice[2].strip()
    if not tail or _statement(tail) or _note_unit_cue(tail) or _SCALE_TAIL.search(re.sub(r"\s+", "", tail)):
        return False
    if re.match(r"[0-9]+(?:[.][0-9]+)?(?:元|倍|分|角|厘)", tail):
        return False
    compact = re.sub(r"\s+", "", tail)
    if reference_slot and re.fullmatch(r"(?:除去|扣除)工资[0-9]+元[一-鿿]?[是为][0-9]+元", compact):
        return True
    # A passbook or merchant discount is a transaction label. Only
    # the complete label qualifies, without an appended instruction.
    if reference_slot and re.fullmatch(r"存折(?:转账|存款|取款)|商户折扣", compact):
        return True
    if _REFERENCE_INSTRUCTION.search(compact):
        return False
    # Only an entire list of alphanumeric references can explain a
    # slash. In particular the numerator need not be a number.
    if "/" in compact:
        parts = compact.partition(",")
        references = parts[2].split("/")
        if (not parts[1] or "/" in parts[0] or not re.fullmatch(r"[一-鿿]+|[0-9]{6,16}", parts[0])
                or not all(re.fullmatch(r"[a-zA-Z0-9]+(?:[+][0-9]+)?[一-鿿]*", part)
                           and re.search("[a-zA-Z]", part) for part in references)):
            return False
    if re.search(r"[0-9]:[0-9]", compact):
        return False
    if "*" in compact and not re.fullmatch(
            r"[一-鿿]+[0-9]+(?:[.][0-9]+|[万千百]|[一-鿿]+[0-9]+)[*][0-9]+[.][0-9]+", compact):
        return False
    if re.search(r"[一-鿿]", tail):
        # A rate on one exchange and the name of a purchased currency
        # describe the transaction. Neither can assign a ledger-wide unit.
        if any(currency in compact for currency in unit_suspicion._CURRENCY_NAMES):
            if (re.search(r"按|以|用|为|是|[:/]|[额額]|计|账|帐", compact)
                    or not (re.search(r"[0-9]+[*][0-9]+[.][0-9]+$", compact)
                            or "买" in compact and re.search(r"[0-9]", compact))):
                return False
        if re.fullmatch(r"(?:[A-Za-z][A-Za-z0-9-]*[0-9])?(?:服务单|订单|商户参考|转账|货款)", tail):
            return True
        # These are document references, not statements about an amount.
        # An amount label is only recognized as a dated transaction title
        # ending at the label itself. No trailing operation can be attached.
        if reference_slot and re.fullmatch(r"付?(?:[0-9]{4}年)?[0-9]{1,2}月[0-9]{1,2}日[一-鿿]{1,4}金额", tail):
            return True
        if reference_slot and re.fullmatch(r"[一-鿿]余额[0-9]+", tail):
            return True
        if re.fullmatch(r"[0-9]{6,16},[一-鿿()]{2,48}(?:银行|公司|分行|支行|中心)", tail):
            return not _MEASURE.search(tail)
        return bool(reference_slot and _reference_description(tail))
    # A slash and a number on their own are ambiguous. Only accept a
    # reference slot corroborated by a parallel bank notice in this column.
    if not reference_slot or re.fullmatch(r"10*|[0-9]+[.][0-9]+", tail):
        return False
    if re.search(r"(?i)amount|balance|unit|factor|scale|rate|ratio|price|fee|percent|currency|cents?", tail):
        return False
    if unit_suspicion._CHAIN.fullmatch(tail):
        # A repeated gateway reference may contain an all-zero padded ID.
        # Every parameter still needs a distinct, non-monetary name.
        keys = [part.partition("=")[0].casefold() for part in tail.split("@")]
        return (len(set(keys)) == len(keys) >= 3
                and not any(word in key for key in keys for word in unit_suspicion._CHAIN_KEY_WORDS))
    if tail.upper() in source._ISO_CURRENCIES or tail.upper() == "RMB":
        return False
    return bool(re.fullmatch(r"[a-zA-Z0-9_-]+|[a-zA-Z0-9]+,[a-zA-Z0-9/ ]+|。", tail))


# What follows a printed notice is read by what it is, never by the absence of a unit word: the ways to
# write a scale have no end. A complete description is a reference with a known label, a reference alone,
# or a number and an organisation. (unit-statement-reading-v3)
_REFERENCE = re.compile(r"[A-Za-z0-9]{6,32}")
_LABEL = re.compile(
    r"(?:理财|赎回|申购|认购|购买|买入|卖出|到期|兑付|返还|分红|基金|本息|本金|利息|转账|汇款|货款|消费|退款|退货|提现|充值|"
    r"支付|代付|代发|付款|收款|还款|缴费|话费|手续费|服务单|订单|工资|报销|存款|取款|贷款|放款|保费|付息|结息|派息|起息)+")
_LABEL_PINYIN = re.compile(r"(?:huankuan|zhuanzhang|fukuan|shoukuan|huokuan|tikuan|cunkuan|jiekuan|gongzi|baoxiao)+", re.I)
_ORGANISATION = re.compile(r"[0-9]{6,16},([一-鿿()]{2,48}(?:银行|公司|分行|支行|中心))")
# 分行 and 分公司 are places; 费用, 信用 and 结算 are no assignment.
_METER = re.compile(
    r"[万萬千仟亿億兆百佰拾十半番磅扩擴增角毫厘釐倍折元圆圓円圜币幣镑鎊钞鈔盾铢%‰÷×*=:]|[$¢£¤¥€₩₽￥]|分(?!行|公司|局|店|部|校|院|期|中心)|"
    r"单位|單位|口径|比例|比率|列示|先令|便士|[港美日英欧澳加韩坡]纸|欧罗|美刀|精确|[以按为為作乘除]|(?<![费信通])用|(?<![结清])算|[计計记記]|"
    r"[全整][表部单份体]|所有|[各每]|以下|以上|本[表页列单]|[此该]|省略|[去抹补補缺少移]|后面|前面|尾数|[位零]|"
    r"(?i:thousand|hundred|million|billion|yuan|jiao|dollar|pound|cents?|penny|pence|grand|lakh|crore|scale|unit|factor|amount|balance)")
_SMALL_SCALE = re.compile(r"(?:x?1?0+)?(?:k|w|m|b|t|mn|bn|mm|rm|fen|wan|qian|bai|yi|mil|mln|bln|thou|ten|won|yen|euro|baht)|x?1?0+", re.I)
# 以K计, thousand, 按佰计: the whole text behind a notice is a scale (a hole in the readings before v3).
_BARE_SCALE = re.compile(
    r"(?:数|数字|金额)?(?:以|按|用)?(?:(?:x?1?0+)?(?:k|w|m|b|mn|bn|rm|fen|yuan|wanyuan)|x1?0+|(?:in[- ]?)?(?:thousands?|hundreds?|millions?)"
    r"|[百佰拾兆镑]|便士|港纸|日钞|美钞|欧罗)(?:计|记|位|为准)?", re.I)
_FOREIGN_CASH = re.compile(r"[美日港欧英澳加韩坡][钞鈔纸紙]|英磅|韩圜|^港$")  # a currency by its everyday name
_NOTICE_DESCRIPTIONS = 3


def _notice(value):
    """(the notice exactly as printed, what follows its slash), or None."""
    match = _DISCLAIMER.fullmatch(unicodedata.normalize("NFKC", value).strip())
    return (re.split("[/／]", value.strip(), maxsplit=1)[0], match[2].strip()) if match else None


_MEASURE_WORD = re.compile(
    r"thousand|hundred|million|billion|yuan|jiao|qian|wan|dollar|pound|scale|unit|factor|amount|balance|rate|ratio|percent|"
    r"times|multipl|divid|conver|curren|exchange|cents|penny|pence|mille|grand|lakh|crore|kilo|decimal|danwei|beilv|express|minor|shift|point|[0-9]pow", re.I)


def _is_reference(token):
    """An identifier: six characters with four digits, that is no figure, no scale and names no measure or currency."""
    return bool(_REFERENCE.fullmatch(token) and sum(char.isdigit() for char in token) >= 4
                and not re.fullmatch(r"[0-9]{1,7}|[0-9]*0{3}|[0-9]+(?:[kwmbt]|mn|bn|mm)|[a-z]*[0-9]0{3,}[a-z]*", token, re.I)
                and not _MEASURE_WORD.search(token) and not _names_code(token))


def _names_code(token):
    letters = {run.upper() for run in re.findall(r"[A-Za-z]+", token)}
    return any(code in run for run in letters for code in source._ISO_CURRENCIES | {"RMB"})


def _described(tail):
    """Whether what follows the notice is, as a whole, one of the closed business descriptions."""
    organisation = _ORGANISATION.fullmatch(tail)
    if organisation:
        return not _metered(organisation[1])
    if _LABEL_PINYIN.fullmatch(tail):
        return True
    token = re.match(r"[A-Za-z0-9]+", tail)
    return bool(token and _is_reference(token[0]) and (token.end() == len(tail) or _LABEL.fullmatch(tail[token.end():])))


def _metered(tail):
    """Whether anything here could size, count or convert an amount. Deliberately wide."""
    if _METER.search(tail) or any(name in tail for name in unit_suspicion._CURRENCY_NAMES):
        return True
    wordy = len(re.findall("[一-鿿]", tail)) >= 4  # 10-转账汇款 : a code beside words; 10 or 100 alone may be a factor
    return any(_MEASURE_WORD.search(token) or re.fullmatch(r"[0-9]+(?:[kwmbt]|mn|bn|mm)", token, re.I) or not _is_reference(token) and (
        _SMALL_SCALE.fullmatch(token) and not (wordy and token.isdigit()) or _names_code(token)
                                             or re.search(r"[0-9]", token) and re.search(r"[A-Za-z]", token) and len(token) < 6)
               for token in re.findall(r"[A-Za-z0-9]+", tail))


def _unmeasured(tail):
    """Chinese words this reader does not know, with nothing in them, nor in a figure beside them, about a scale."""
    words = re.sub(r"\s+", "", tail)
    return bool(re.search(r"[一-鿿]{2}", words)
                and not any(len(token) >= 4 and token.isdigit() and not _is_reference(token)
                            for token in re.findall(r"[A-Za-z0-9]+", words))
                and not (_metered(words) or _statement(tail) or _note_unit_cue(tail) or _SCALE_TAIL.search(words)
                         or _MEASURE.search(words) or _REFERENCE_INSTRUCTION.search(words)))


def _repeated_notices(claims, regions, in_record):
    """The (region, column, notice) printed word for word before three different descriptions.

    A form the bank prints in front of whatever the transaction was is no
    ruling on the figures, and its slash ends it.
    """
    found = defaultdict(set)
    for pos, col, _, value in claims:
        region, notice = regions(pos), _notice(value)
        if notice and in_record(region, pos) and _described(notice[1]):
            found[region, col, notice[0]].add(notice[1].casefold())
    return {place for place, tails in found.items() if len(tails) >= _NOTICE_DESCRIPTIONS}


def _figures(row, items):
    """The one figure the row writes in these columns, or None."""
    texts = [text for item in items if (text := source._text(source._value(row, item)).replace(",", ""))]
    return Decimal(texts[0]) if len(texts) == 1 and re.fullmatch(r"[-+]?[0-9]+(?:[.][0-9]+)?", texts[0]) else None


# 购汇(美元折港币): the name of an exchange, two currency names and nothing else. It names no figure.
_EXCHANGE = re.compile(r"(?:个人|对公|跨境|即期|远期|自动)?(?:购汇|结汇|售汇|结售汇|换汇|外汇买卖|外币兑换|" + _LABEL.pattern + r")[(](?P<one>[一-鿿]{2,5})折(?P<other>[一-鿿]{2,5})[)]")
_OWN_STEPS = 20


def _exchange_label(tail):
    """The currency such a label converts into, or None."""
    match = _EXCHANGE.fullmatch(tail)
    if not match:
        return None
    codes = [source._source_currency(match[name]) for name in ("one", "other")]
    return codes[1] if codes[0] != codes[1] and source._ISO_CURRENCIES.issuperset(codes) else None


# Two typed letters, none of which starts a scale, a unit or a sub-unit (K W M B T Y Q F J H D S), and no country's code.
_INITIALS = re.compile(r"(?!CC|CG|CL|CN|CR|CV|CX|CZ|GG|GL|GN|GP|GR|LC|LR|LV|NC|NG|NL|NP|NR|NZ|PG|PL|PN|PR|PC|PP|RP|ZL|VC|VG|VN)[CGLNPRVXZ]{2}", re.I)
_NO_PARTY = re.compile(r"\b(?:in|per|all|as|by|each|every|sen|hao|fen|li|total|figures?|sums?|shown|cash|money|values?|local)\b", re.I)


def _aside(tail, amount):
    """A remark that is the row's own amount, a foreign party, or two letters that can state no scale."""
    if re.fullmatch(r"[0-9]{4,12}", tail):
        return amount == Decimal(tail) and not _SMALL_SCALE.fullmatch(tail)
    party = re.fullmatch(r"[0-9]{6,16},([a-z][a-z .,&()'-]{7,60})", tail, re.I)  # an account number and a foreign name
    if party:
        return not (_metered(party[1]) or _NO_PARTY.search(party[1]) or _statement(tail) or _note_unit_cue(tail))
    return bool(_INITIALS.fullmatch(tail))


def _printed_currencies(rows, candidates):
    """The currencies these rows print, or None where one row prints none that is read."""
    items = candidates.get("currency", ())
    found = {source._source_currency(text) for row in rows for item in items if (text := source._text(source._value(row, item)))}
    return found if found and found <= source._ISO_CURRENCIES else None


def _scale_proved(steps):
    """Whether the figures as written close the chain: twenty steps, half of all, and 99 in 100 of those any factor closes."""
    return bool(steps and steps[0] >= _OWN_STEPS and steps[0] * 2 >= steps[1] and steps[0] * 100 >= steps[2] * 99)


def _steps(rows, candidates):
    """(steps the figures close as written, neighbouring pairs that differ, all that any power of ten closes).

    Neighbouring balances differ by a posting's amount. None where the rows
    give no such pair, or only one of the two columns ever writes decimals.
    """
    movement = [item for field in _MOVEMENT for item in candidates.get(field, ())]
    pairs = [(amount, balance) for row in rows
             if (amount := _figures(row, movement)) is not None
             and (balance := _figures(row, candidates.get("balance", ()))) is not None]
    if not pairs:
        return None
    whole = [all(figure == figure.to_integral_value() for figure in column) for column in zip(*pairs)]
    if whole[0] != whole[1]:
        return None
    closed = dict.fromkeys((Decimal(1), *(Decimal(10) ** n for n in (-4, -3, -2, -1, 1, 2, 3, 4))), 0)
    moved = 0
    for (before, held), (after, left) in zip(pairs, pairs[1:]):
        step = abs(left - held)
        moved += bool(step)
        for factor in closed:
            closed[factor] += bool(step) and step in {abs(before) * factor, abs(after) * factor}
    own = closed.pop(Decimal(1))
    return own, moved, own + sum(closed.values())


# Words by which a remark would speak of more than its own row.
_OF_THE_TABLE = re.compile(r"(?<!代)[本此该整全]表|[全整][部体份]|[本此该]列|本页|所有(?!限)|各[行笔]|每[行笔]|以下|以上|(?<![钟代])表[内中格]|列示|口径|统一|单位|單位")


# How a remark would speak of the way figures are written: digits left out or added, a scale named, a ratio.
_NUMERAL, _SCALE_WORD = "[0-9零〇一二两三四五六七八九十百千万亿几多]", "[万萬千仟亿億兆百佰拾十毫厘釐角分元圆圓块]"
_SCALING = re.compile(
    rf"(?:省略?|略去?|去掉?|除去|抹|缺|少|补|補|加|添|减|截|舍|进|退|移|多|扣).{{0,4}}?"
    rf"(?:{_NUMERAL}*个?零|{_NUMERAL}+个?位|{_NUMERAL}+个0|(?<![0-9])0+(?![0-9])|位|小数)"
    rf"|[扩擴缩縮]|[增放]大|[减变]小|翻.{{0,2}}[番倍]|倍|[对折减]半|半数|{_NUMERAL}+比{_NUMERAL}+|[0-9]+[:：/][0-9]+$"
    rf"|精确|精確|保留|四舍|取整|取值|近似|约为|小数|后面|前面|尾数|[末后前]{_NUMERAL}位"
    rf"|{_SCALE_WORD}+(?:位|制|币|计|記|记|为单|账单|帐单)|[以按用]{_SCALE_WORD}(?!享|贝|果)|{_SCALE_WORD}为(?:主|准|单)"
    rf"|均{_SCALE_WORD}|代表{_SCALE_WORD}|(?:账单|帐单|报表|报告|明细|数据|数额|数值|数字|流水|金额|余额){_SCALE_WORD}"
    rf"|[十百千万]进|以.{{1,3}}[计計]|数以|到{_SCALE_WORD}(?:$|为?止|位)|位[省去舍]?略|{_SCALE_WORD}(?:列|显|展|记|入)"
    rf"|单位|換算|换算|折[合算]|比例|比率|口径|统一")
_SCALE_ALONE = re.compile(rf"(?:[数共均全各皆])?{_SCALE_WORD}+|[美港英日欧加澳坡韩][元纸鈔钞磅镑币圆圜刀]|[英美]?[磅镑]|便士|先令|欧罗|.?圜")
_NAMED_CODES = re.compile(r"[A-Za-z_]+=[A-Za-z0-9]*[0-9]{4,}[A-Za-z0-9]*(?:@[A-Za-z_]+=[A-Za-z0-9]{4,})+")
_COINED = re.compile(r"([A-Z]{3})([0-9]{4,6})[一-鿿0-9]{0,6}")  # USD20481, no round figure
_OWN_REMARKS = 200  # counted by their Chinese words alone


def _scaling(tail):
    """Whether a remark could tell how figures are written. Without two Chinese characters only closed forms are told not to."""
    text = re.sub(r"\s+", "", tail)
    if _OF_THE_TABLE.search(text) or _SCALING.search(text) or _SCALE_ALONE.fullmatch(text):
        return True
    if any(_MEASURE_WORD.search(token) or re.fullmatch(r"[0-9]+(?:[kwmbt]|mn|bn|mm)|x?1?0+[kwmbt]|x10+", token, re.I)
           for token in re.findall("[A-Za-z0-9]+", text) if not _NAMED_CODES.fullmatch(text)):
        return True
    coined = _COINED.fullmatch(text)
    return not (re.search("[一-鿿]{2}", text) or _NAMED_CODES.fullmatch(text)
                or coined and coined[1] in source._ISO_CURRENCIES and not coined[2].endswith("00"))


# The characters a statement on scale is made of: figures and units, what is done to them (省漏写换当), where (前后末位),
# and the small words between. What a remark names besides is what it is about.
_SCALE_VOCABULARY = frozenset(
    "万萬千仟亿億兆百佰拾十毫厘釐角分元圆圓块零〇一二两三四五六七八九几多半双俩单省略去掉漏丢砍削抹缺少差短欠补補加添减截舍进退移扣除"
    "写寫记記计計录登填报印打换換转轉变變成当當作做算核结为為是以按用取整约近似精确保留入列显示展标代表折合兑乘比等于均共全各每都皆"
    "已未没沒无無有不只仅须需应另实實际原本此该其之的了过后後前上下左右中内外里末尾首头头低高大小长倍番扩擴缩縮增放翻对抵级級量基起始终止"
    "到至从自由把被将使将让给再又也则即而且和与及或位数數字符号值额額金余制式币幣口径例率统一账帐表册栏欄行格页项笔条")
_SCALE_TERMS = re.compile("数据|明细|流水|报表|报告|账单|帐单|交易|发生|结果|大约|简写|单元|单位|外币|原币|核算|登记|尾零")
_DATE = re.compile(r"(?<![0-9])(?:19|20)[0-9]{2}([./-])[0-9]{1,2}(?:\1[0-9]{1,2})?(?![0-9])|(?<![0-9])(?:19|20)[0-9]{2}年[0-9]{1,2}月")
_SCALE_NAMED = re.compile(r"百货|[万百千](?P<rest>[一-鿿])")


def _names_a_matter(tail):
    """Whether a remark names something besides figures and what is done to them (摊位费, 合成百货), at least two characters of it.

    One character beside a calendar date (2026.7.10-2026.8.9租金) will do.
    """
    text = _SCALE_TERMS.sub("", re.sub(r"\s+", "", tail))
    named = _SCALE_NAMED.fullmatch(text)
    return (sum(char not in _SCALE_VOCABULARY for char in re.findall("[一-鿿]", text)) + bool(_DATE.search(text)) >= 2
            or bool(named and (not named["rest"] or named["rest"] not in _SCALE_VOCABULARY)))


_TIMES = {"百": 100, "佰": 100, "千": 1000, "仟": 1000, "万": 10 ** 4, "萬": 10 ** 4, "百万": 10 ** 6, "千万": 10 ** 7,
          "亿": 10 ** 8, "億": 10 ** 8}
_STATED = re.compile(r"(?<![0-9.])([0-9]+(?:[.][0-9]+)?)\s*(百万|千万|[亿億万萬千仟百佰])?"
                     r"(?:([0-9]+)\s*([千仟百佰]))?\s*(元|圆|圓|块|塊)?(?![0-9A-Za-z.])")
_WORDED = re.compile("([一二两三四五六七八九])([十百千万亿]+)")
_NOT_THE_AMOUNT = re.compile(r"(?:单价|均价|每.{0,2}|手续费|费率|满)$")


def _stated(text):
    """(amount, whether with a unit, whether it can only be the whole amount) for each figure a remark writes."""
    text = re.sub(r"(?<=[0-9]),(?=[0-9]{3}(?![0-9]))", "", unicodedata.normalize("NFKC", text))
    for match in _STATED.finditer(text):
        before = text[:match.start()]
        if re.search("[A-Za-z]$", before) and not re.search(r"(?:^|[^A-Za-z])(?:RMB|CNY)$", before, re.I):
            continue
        value = Decimal(match[1]) * _TIMES.get(match[2], 1) + (Decimal(match[3]) * _TIMES[match[4]] if match[3] else 0)
        yield value, bool(match[2] or match[5]), not _NOT_THE_AMOUNT.search(before) and not re.match(r"\s*[/×x*每一]", text[match.end():])
    for match in _WORDED.finditer(text):
        value = Decimal("一二三四五六七八九".index(match[1].replace("两", "二")) + 1)
        for unit in match[2]:
            value *= {"十": 10}.get(unit) or _TIMES[unit]
        yield value, True, False


def _against(texts, figure):
    """(the powers of ten between the row's figure and what its remarks write with a unit, whether they write that very
    figure in yuan, whether a number without a unit is that figure in another scale)."""
    figure = abs(figure or 0)
    if not figure:
        return set(), False, False
    ratios, bare, same, equal = set(), False, False, False
    for value, unit, whole in (found for text in texts for found in _stated(text)):
        if value == figure:
            same, equal = same or unit and whole, True
        elif value and value.normalize().as_tuple().digits == figure.normalize().as_tuple().digits:
            ratios |= {(value / figure).normalize()} if unit else set()
            bare = bare or not unit
    return ratios, same, bare and not equal


def _own_ledger(row, candidates):
    return tuple(source._text(source._value(row, own)) for field in ("self_account", "self_card", "currency")
                 for own in candidates.get(field, ()))


class _Remarks:
    """What the remarks of one region show of its figures. Read once."""

    def __init__(self, body, candidates, columns):
        self.different, self.same, self.off, self.switched, last = defaultdict(set), defaultdict(set), defaultdict(set), set(), {}
        movement = [item for field in _MOVEMENT for item in candidates.get(field, ())]
        balance = candidates.get("balance", ())
        for _, row in body:
            texts = {col: source._text(row[col - 1]) for col in columns if col <= len(row)}
            for col, text in texts.items():
                if notice := _notice(text):
                    self.different[col, notice[0]].add(re.sub("[^一-鿿]", "", notice[1]))
            place, figure = _own_ledger(row, candidates), _figures(row, movement)
            ratios, same, _ = _against(texts.values(), figure)
            for ratio in ratios:
                self.off[ratio].add(abs(figure))
            if same:
                self.same[place].add(abs(figure))
            # From one row to the next the same balance in another scale: the ledger is not written in one.
            after = _figures(row, balance)
            moved = source._movement(row, candidates)[0]
            if after is not None:
                before = last.get(place)
                if before and moved and abs(before) >= 1000 and after - moved != before and any(
                        abs((after - moved) * 10 ** power - before) <= Decimal("0.01") * 10 ** power
                        or abs(before * 10 ** power - (after - moved)) <= Decimal("0.01") * 10 ** power for power in range(1, 5)):
                    self.switched.add(place)
                last[place] = after

    def contradict(self):
        """Whether two different amounts are written with a unit in the same other scale, not outweighed three to one."""
        agreed = len(set().union(*self.same.values()))
        return any(len(amounts) >= 2 and len(amounts) * 3 > agreed for amounts in self.off.values())

    def in_yuan(self, place):
        """Whether this very account's remarks write three of its amounts out in yuan, and its figures keep one scale."""
        return len(self.same[place]) >= 3 and place not in self.switched


def _moved(body, candidates):
    """The rows whose own amount, by its own direction, is what their account's balance moved by.

    Rows are compared within one own account and currency only. Either the
    neighbour printed there is the one it opens from, in the order the table
    is printed; or just one row, not later, holds the balance it opens from,
    no other row goes on from it, and its own balance is its alone.
    """
    if len(candidates.get("balance", ())) != 1:
        return frozenset()
    [item] = candidates["balance"]
    ledgers = defaultdict(list)
    for number, row in body:
        after = source._money(source._value(row, item), item)[0]
        moved, sides = source._movement(row, candidates)
        if after is None or not moved or not sides <= {"in", "out"}:
            moved = None
        place = _own_ledger(row, candidates)
        clock = [source._time(source._value(row, own)) for own in candidates.get("trade_time", ())]
        ledgers[place].append((number, moved, after, clock[0] if len(clock) == 1 else None))
    closed = {1: set(), -1: set()}
    for ledger in ledgers.values():
        for one, other in zip(ledger, ledger[1:]):
            if one[2] is None or other[2] is None:
                continue
            if other[1] is not None and other[2] - one[2] == other[1]:
                closed[1].add(other[0])
            if one[1] is not None and one[2] - other[2] == one[1]:
                closed[-1].add(one[0])
    more, less = sorted(closed.values(), key=len, reverse=True)
    if len(more) < 2 * len(less):
        return frozenset()
    for ledger in ledgers.values():
        holders, opened = defaultdict(list), Counter()
        for number, moved, after, clock in ledger:
            holders[after].append(clock)
            if moved is not None:
                opened[after - moved] += 1
        for number, moved, after, clock in ledger:
            if moved is not None and clock and len(holders[after]) == 1 and opened[after - moved] == 1:
                start = holders.get(after - moved, ())
                if len(start) == 1 and start[0] and start[0] <= clock:
                    more.add(number)
    return more


def collect(rows, first, initial, profile, sections, included, *, single_sheet, signed_contract, endpoint_notes, tiers=None):
    if first is None:
        return {}
    # A verified merged heading such as 收支发生额(分) already binds
    # its scale to the children inside that physical merge. Never apply it
    # to the whole worksheet, nor suppress neighbouring unit declarations.
    bound = {(proof["parent_row"], column) for proof in (tiers or {}).values()
             if proof["version"] == 2 and proof["status"] == "verified"
             for column, _, _, role, unit in proof["columns"] if role in _MONEY and unit}
    claims, texts = [], {}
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
            if col in endpoint_notes.get(pos, ()) or (pos, col) in bound:
                continue
            value = source._raw(cell)
            # The closed transaction-time statement has its own row consumer.
            if not isinstance(value, str) or source._text(cell) == source._RECEIPT_TIME_STATEMENT:
                continue
            claim = _statement(value)
            if (not claim and value.rstrip().endswith(("金额", "金額", "余额", "餘額", "发生额", "發生額"))
                    and unit_statement_reading.active()):
                # A printed caption can span cells, including blank parts of
                # a merged cell. Do not concatenate transaction values.
                adjacent = next((source._text(cell) for cell in row[col:] if source._text(cell)), "")
                if adjacent.startswith(("(", "（", "[", "［")) and _statement(value + adjacent):
                    claim = ("", "", "")
            if not claim and col in note_columns and _note_unit_cue(value):
                if (separate_effects and complete_event_statement(value)
                        or col == bank_summary and len(row) == len(rows[first]) and bank_activity_label(value)):
                    continue
                claim = ("", "", "")
            if claim and not (signed_contract and table_sign_declarations.parse(value)):
                claims.append((pos, col, claim, value))
                texts[pos, col] = value if _statement(value) or col in note_columns else (
                    value + next((source._text(cell) for cell in row[col:] if source._text(cell)), ""))
    if not claims:
        return {}
    boundaries = [first + 1]
    candidates = initial
    def unit_columns(mapping):
        return {item["index"] + 1 for field, items in mapping.items()
                if field.endswith("_unit") for item in items}
    scalar_columns = {first + 1: unit_columns(initial)}
    def record_columns(mapping):
        return {item["index"] for field in (*_MOVEMENT, "trade_time") for item in mapping.get(field, ()) if "index" in item}
    record_scopes = {first + 1: record_columns(initial)}
    # R1 releases only in unmapped columns and in summary or remark columns;
    # mapped identity, time, money and currency columns read as before.
    def mapped_columns(mapping):
        return {item["index"] + 1 for field, items in mapping.items() if field != "summary" for item in items
                if "index" in item}
    mapped = {first + 1: mapped_columns(initial)}
    layouts = {first + 1: initial}
    for pos in range(first + 2, len(rows) + 1):
        row = rows[pos - 1]
        if not row or included is not None and pos not in included:
            continue
        if pos in sections or source._later_header(row, candidates, profile):
            boundaries.append(pos)
            candidates = source._candidates(row, profile)
            scalar_columns[pos] = unit_columns(candidates)
            record_scopes[pos] = record_columns(candidates)
            mapped[pos] = mapped_columns(candidates)
            layouts[pos] = candidates
    preamble_cells = sum(bool(source._text(cell)) for row in rows[:first] for cell in row or ())
    by_region = defaultdict(list)
    release = unit_statement_reading.active()
    # A repeated bank notice with a separate, named order after the
    # slash establishes which part is a business reference. Never share
    # the inference across regions, headings or distinct notice texts.
    reference_slots = set()
    if unit_statement_reading.version() >= 2:
        required = {"交易时间", "交易金额", "交易余额", "交易币种", "收付标志", "交易流水号"}
        bank_headers = {n for n in boundaries if required <= {source._text(cell) for cell in rows[n - 1]}}
        for pos, col, _, value in claims:
            region = boundaries[max(bisect_right(boundaries, pos) - 1, 0)]
            if region not in bank_headers or pos <= region or not _record_row(rows[pos - 1], record_scopes[region]):
                continue
            notice = _DISCLAIMER.fullmatch(unicodedata.normalize("NFKC", value).strip())
            if notice and re.match(r"[0-9]{6,16},[一-鿿]", notice[2]) and _business_note(value):
                reference_slots.add((region, col, notice[1]))
    printed, chains = frozenset(), {}
    if unit_statement_reading.version() >= 3:
        printed = _repeated_notices(
            claims, lambda pos: boundaries[max(bisect_right(boundaries, pos) - 1, 0)],
            lambda region, pos: region in bank_headers and pos > region
            and _record_row(rows[pos - 1], record_scopes[region]))
    for pos, col, (scope, subject, unit), value in claims:
        region = boundaries[max(bisect_right(boundaries, pos) - 1, 0)]
        if pos in boundaries:
            continue
        # R1 (unit_statement_reading; advisor's ruling on 8b303ad): in a valid
        # record row, an unmapped or summary cell whose cue the former reading
        # no longer finds once its closed narrative phrases are removed states
        # no unit. Everything else reads exactly as the former reading.
        if (release and pos > region and scope not in {"另表", "本文件"} and col not in mapped[region]
                and _record_row(rows[pos - 1], record_scopes[region]) and unit_suspicion.release(value)
                and not (unit_statement_reading.version() >= 3 and (printed_note := _notice(value))
                         and _FOREIGN_CASH.search(printed_note[1]))):
            continue
        if (unit_statement_reading.version() >= 2 and pos > region and col <= len(rows[region - 1])
                and source._text(rows[region - 1][col - 1]) in {"备注", "摘要", "摘要说明"}
                and _record_row(rows[pos - 1], record_scopes[region])):
            notice = _DISCLAIMER.fullmatch(unicodedata.normalize("NFKC", value).strip())
            behind = notice[2].strip() if notice and unit_statement_reading.version() >= 3 else ""
            described = _business_note(value, reference_slot=bool(notice and (region, col, notice[1]) in reference_slots))
            bare = bool(behind and _BARE_SCALE.fullmatch(behind))
            measured = bool(behind and not _business_note(value) and not _ORGANISATION.fullmatch(behind) and _metered(behind))
            if described and not bare and not measured:
                continue
            if notice and (region, col, _notice(value)[0]) in printed:
                tail = _notice(value)[1]
                if _described(tail):
                    continue
                exchange = _exchange_label(tail)
                own = [item for field in _MOVEMENT for item in layouts[region].get(field, ())]
                aside = not exchange and _aside(tail, _figures(rows[pos - 1], own))
                # A description with a word or code in it that could size a figure: 摊位费, 百货, USD20481.
                in_passing = described and measured and not bare and not _scaling(tail)
                if exchange or aside or in_passing or _unmeasured(tail):
                    if region not in chains:
                        end = next((n for n in boundaries if n > region), len(rows) + 1)
                        body = [(n, row) for n, row in enumerate(rows[region:end - 1], region + 1)
                                if row and (included is None or n in included)]
                        money = [item for field in _MONEY for item in layouts[region].get(field, ())]
                        silent = not scalar_columns[region] and all(
                            item["unit"] == "元/默认基础单位" for item in money)
                        labels = sum(at in range(region, end) and bool((said := _notice(text)) and (
                            _exchange_label(said[1]) or _aside(said[1], _figures(rows[at - 1], own))))
                                     for at, _, _, text in claims)
                        notes_at = [n for n, cell in enumerate(rows[region - 1], 1) if source._text(cell) in {"备注", "摘要", "摘要说明"}]
                        said_so = Counter(said[1] for at, _, _, text in claims if at in range(region, end) and (said := _notice(text)))
                        chains[region] = (_steps([row for _, row in body], layouts[region]), silent, labels * 100 <= len(body),
                                          _printed_currencies([row for _, row in body], layouts[region]),
                                          _moved(body, layouts[region]), said_so, len(body),
                                          _Remarks(body, layouts[region], notes_at))
                    steps, silent, rare, currencies, moved, said_so, size, remarks = chains[region]
                    if in_passing and not exchange and not aside:
                        # Hundreds of different remarks behind one notice are what the payers wrote, not the bank on
                        # its table. One of figures alone could still tell a scale, unless its own account's are shown
                        # to be yuan. Amounts written in one other scale, or a remark printed over and over, settle it.
                        if (silent and _scale_proved(steps) and said_so[tail] <= max(3, size // 100)
                                and len(remarks.different[col, _notice(value)[0]]) >= _OWN_REMARKS and not remarks.contradict()
                                and (_names_a_matter(tail) or not re.search("[一-鿿]{2}", re.sub(r"\s+", "", tail))
                                     or remarks.in_yuan(_own_ledger(rows[pos - 1], layouts[region])))):
                            ratios, _, bare_off = _against([source._text(rows[pos - 1][n - 1]) for n in notes_at
                                                            if n <= len(rows[pos - 1])], _figures(rows[pos - 1], own))
                            if pos in moved and not ratios and not bare_off:
                                continue  # the balance moved by this very figure: same currency, same scale as the rest
                            claim = _Claim((pos, col, "", "", "", bool(signed_contract)))
                            claim.text = texts[pos, col]
                            by_region[region, pos].append(claim)
                            continue
                    elif silent and _scale_proved(steps) and (
                            rare or not exchange and not aside) and (
                            not exchange or currencies and exchange not in currencies):
                        # Nothing here speaks of the table (one converted into another currency would
                        # print that currency): this row alone waits.
                        claim = _Claim((pos, col, "", "", "", bool(signed_contract)))
                        claim.text = texts[pos, col]
                        by_region[region, pos].append(claim)
                        continue
        if pos > region and col in scalar_columns[region]:
            scalar = source._unit_token(rows[pos - 1][col - 1])
            if scalar in source._UNIT or scalar in MINOR_UNITS:
                # This is the original row's unit cell. Its monetary role,
                # factor and competing unit fields are checked together by
                # _financial_candidates; it declares nothing about other rows.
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
                    claim = _Claim((pos, col, "", subject, unit, bool(signed_contract)))
                    claim.text = texts[pos, col]
                    by_region[possible, 0].append(claim)
                continue
        claim = _Claim((pos, col, scope, subject, unit, bool(signed_contract)))
        claim.text = texts[pos, col]
        by_region[region, location].append(claim)
    return by_region


class _Claim(tuple):
    """One statement on units at its place, with the text it was read from."""
    text = ""


def notes(claims, header, number):
    """The texts of the statements ``apply`` weighs for a row; None for one that also fixes a sign."""
    return [None if claim[5] else claim.text
            for claim in (*claims.get((header, 0), ()), *claims.get((header, number), ()))]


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
        if not fields or (unit_statement_reading.active()
                          and sum(len(candidates[field]) for field in fields) != 1):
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
