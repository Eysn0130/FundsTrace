"""Bind documentary unit assignments to the monetary columns in their source region."""
import datetime
import re
import unicodedata
from bisect import bisect_right
from collections import defaultdict
from decimal import Decimal

from . import table_import as source, table_sign_declarations, unit_captions, unit_statement_reading, unit_suspicion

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
_FOOTNOTE = re.compile(r"^(?:特别|重要|温馨)?(?:说明|提示|备注|附注|注释|注):")
_WIDER_THAN_ROW = re.compile(r"出具|开具|签发|打印|全[表部]|整[表份]|各笔|每笔|所有|其余|其他|本表|本文件|后同")
_SPACES = re.compile(r"\s+")


# 单位：某某公司 names whose book it is. The whole value is one name that ends as organisations do; one that begins with
# a unit (万元科技有限公司) or says anything of money stays a caption nobody can read.
_WHOSE_BOOK = re.compile(
    r"(?:开户|開戶|编制|編製|编报|填报|核算|记账|记帐|会计|使用|存款|客户|本)?[单單]位(?:名称|名稱|全称)?\s*:\s*(?P<name>[\u4e00-\u9fffA-Za-z0-9()·&.\-]{4,60})"
    r"(?:\s+(?:日期|期间|年度|会计期间)?\s*:?\s*(?:19|20)[0-9]{2}[0-9年月日./\-至到~\s]*|\s+第\s*[0-9]+\s*[页頁])?")
_ORGANISATION = re.compile(
    r"(?:公司|集团|集團|工厂|工廠|[^\W\d]厂|商行|商店|商场|超市|酒店|宾馆|经营部|门市部|服务部|工作室|事务所|合作社|合作联社|信用社|银行|[支分]行|"
    r"学校|[中小大]学|学院|研究院|研究所|幼儿园|医院|卫生院|委员会|村委会|居委会|政府|[^\W\d]局|财政所|管理所|派出所|法院|检察院|协会|商会|基金会|中心|"
    r"办事处|街道办|管理处|项目部|个体工商户|limited|ltd\.?|inc\.?|co\.)$", re.I)
_SAYS_A_UNIT = re.compile(
    r"[十拾百佰千仟万萬亿億]+(?:[元圆圓]|[美港欧歐日韩韓英澳加新泰][元圆圓币幣镑鎊铢銖金])|^(?:泰[铢銖]|英[镑鎊]|澳[元币]|加[元币]|新加坡元)|"
    r"^(?:美[元金]|[港欧日韩][币元])|人民[币幣]|金额|金額|计量|计价|换算|单位|單位|除外|均[为以]|^(?:rmb|cny|usd|hkd)", re.I)


def names_the_company(text):
    """Whether a cell states whose book it is (单位：某某公司) and no unit of measure (v39)."""
    found = source.table_structure_reading.names_whose_book() and _WHOSE_BOOK.fullmatch(unicodedata.normalize("NFKC", text).strip())
    return bool(found and _ORGANISATION.search(found["name"]) and not _SAYS_A_UNIT.search(found["name"]) and not _scaled_currency(found["name"]))


def _scaled_currency(name):
    """Whether a scale stands right before a currency (万台币, 千瑞士法郎, 万USD); a name such as 福林 may be a company's."""
    names = sorted({*source._foreign_currency_names()} - {"福林", "兰特", "円"}, key=len, reverse=True)
    return bool(re.search(rf"[十拾百佰千仟万萬亿億](?:{'|'.join(map(re.escape, names))}|{source._foreign_currency_code()})", name))


def _statement(text):
    if not isinstance(text, str) or len(text) < 3 or names_the_company(text):
        return None
    value = _SPACES.sub("", unicodedata.normalize("NFKC", text)).casefold().rstrip("。.")
    if (unit_statement_reading.version() >= 6 and "单位" in value
            and (party := re.fullmatch(r"(?:账户|开户|工作|所属)单位(?:名称)?[:=]([一-鿿]{2,48}(?:银行|公司|分行|支行|中心))", value)
                 or unit_statement_reading.version() >= 8 and re.fullmatch(
                     r"(?:账户|开户|工作|所属)单位(?:名称)?[:=]([一-鿿]{2,48}(?:商店|商行|合作社|事务所|医院|学校|商场|酒店|经营部))", value))
            and not _CUE.search(party[1]) and not re.search(r"单位|金额|数额|万元|千元|余额|计量|币种", party[1])):
        return None  # The named organisation is not a magnitude, even if it starts with 元.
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
        # A footnote's own opening (注：单位万元) hides no unit; what it applies to is asked.
        opened = _FOOTNOTE.sub("", value, count=1) if unit_statement_reading.version() >= 3 else value
        return ("", "", "") if opened != value and not _BASE_UNIT_CAPTION.fullmatch(opened) and _CUE.search(opened) else None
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


def _remark_cells(rows, profile):
    """For a sheet read by its own headings: whether what a cell (row, column, from 1) says of units is a remark (v3)."""
    from .sheet_statements import payment_words

    header = source._locate_header(rows, profile)[0]
    if header is None:
        return lambda *_: False
    candidates = source._candidates(rows[header], profile)
    spoken, places = payment_words(rows, header, candidates, profile), unit_places(candidates, rows[header])
    return lambda number, column: column - 1 not in places and spoken(number, column)


def unbound_workbook_units(sheets, profile):
    """Keep cross-worksheet assignments before auxiliary sheets are consumed."""
    if len(sheets) < 2:
        return {}
    problems = {}
    for sheet in sheets:
        remark = _remark_cells(sheet["rows"], profile) if unit_statement_reading.version() >= 3 else None
        for pos, row in enumerate(sheet["rows"], 1):
            for col, cell in enumerate(row or (), 1):
                value = source._raw(cell)
                if not isinstance(value, str) or not (claim := _statement(value)):
                    continue
                scope, subject, _ = claim
                if subject in {"手续费", "手续费率", "票据费率"} or remark and remark(pos, col):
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


_COUNTED = re.compile(r"[0-9]{1,4}|(?:共|共计|总计|合计|第)?[0-9]{1,6}[笔条页张次户个份](?:/?共[0-9]{1,6}[笔条页张次户个份])?")
_NO_NUMBER = re.compile(r"null|none|nan|nil|n/?a|#n/a|[*]+", re.I)
_DAY = re.compile(r"[0-9]{1,4}([-/.])[0-9]{1,2}\1[0-9]{1,4}(?:[ t].*)?")
_ENDS = tuple(f"{side}_{what}" for side in ("counter", "payer", "payee") for what in ("account", "card"))


_CLOCK = re.compile(r"[0-9]{1,2}[:时][0-5][0-9]|[0-9]{14}")
_LABEL = re.compile("^[一-鿿]{0,6}(?:时间|日期|期间|人|员|单位|机构|网点|柜员号?|账号|户名|编号|验证码|余额|总额|合计|发生额)[:：]?$")
_SUMMED = re.compile("(?:总额|總額|总计|总数|合计|小计|累计|发生额|余额|过次页|承前页)$")
_DATE_WORDS = re.compile("[年月日号时点分秒上下午早晚星期周一二三四五六]")
# A cell that says nothing but what the source itself adds below its rows, without its spaces (本月合计, 过次页, 期末余额,
# 第1页, 制表人：合成甲).
_FOOT = re.compile(
    "(?:(?:[0-9]{4}年)?(?:[0-9]{1,2}月)?份?)(?:借方|贷方|收入|支出|转入|转出|[本当上][页月日年期季周]|全[部月年]|本表|账户|人民币|交易|余额)*"
    "(?:合计|总计|小计|累计|共计|发生额|总额|总金额|总数|总?笔数|总收入|总支出|总借方|总贷方)(?:金额|笔数|借方|贷方|收入|支出|人民币|元)*:?|"
    "(?:承前|承上|接上|过次|转次|转下|接下)[页頁]:?|"
    "(?:[期日月年季][初末终]|[上本当][期日月年季页]|昨日|当前|账面|账户|可用)*(?:余额|结余|结存|结转)(?:[上下][期日月年季页])?:?|"
    "(?:本[页期月年])?共(?:计)?[0-9]+(?:笔|条|行|项)(?:交易|流水|记录|明细|数据)?|以下(?:空白|无|为空)|"
    "(?:第[0-9]+页)?[,/;]?(?:共[0-9]+页)?(?<=页)|[0-9]+/[0-9]+页?|page[0-9]+(?:(?:of|/)[0-9]+)?", re.I)
# These can also be what a posting says of itself (经办:甲).
_PRINTED = re.compile(
    "(?:制表|复核|审核|经办|打印|制单|填表|导出|操作)(?:(?:人员?|员|日期|时间|机构|网点|单位):?|(?:人员?|员|日期|时间|机构|网点|单位)?:.*)")
_NAMES = ("counter_name", "payer_name", "payee_name")
_NO_TIME = re.compile("[\\W_]*(?:同前?|见前?|无|不详|未知|未提供|未填|暂缺|缺失|空白?|待[补查])[\\W_]*")  # after _DATE_WORDS: 同上 is 同


def line_kind(row, candidates, column=None):
    """What a row below a heading is, read without the cell at ``column`` (from 0): a "posting", a "broken" one,
    a "note" that writes nothing else, a "footer" (a total, a label where a posting has its time or number), or
    "unclear", which shows too little to be any of these (v3).

    What a posting says of units outside its own amount, currency and unit columns is a remark: it sets nothing
    and holds no other row, and so do the parties' words in a row that may be one (sheet_statements; the user's
    rulings of 2026-12-24). No party writes a footer: whatever cell of it names a unit, it scales nothing and holds
    the table for a question, as the other cells of a broken or unclear row do. A line of its own speaks for the table.

    A posting shows itself by its time and its amount with one thing more (a side, a number, a balance, decimals,
    a sign, a clock); broken, by a side beside an account or a number of its own, or by its time or its amount
    beside the other party's account or both its account and its number. A total, or words where the time belongs,
    is none."""
    reading = source.table_structure_reading

    def cells(*fields):
        # A formula is read by the result the workbook stored, as the row's fields are.
        found = [row[item["index"]] for field in fields for item in candidates.get(field, ())
                 if "index" in item and item["index"] < len(row) and item["index"] != column]
        return [cell.stored if isinstance(cell, source._WorkbookValue) and cell.formula and cell.stored is not None else cell
                for cell in found]

    def text(cell):
        return unicodedata.normalize("NFKC", source._text(cell)).strip()

    def number(cell):
        value = text(cell).replace(" ", "")
        return bool(re.search("[0-9A-Za-z]", value)) and not (
            re.search("[一-鿿]", value) or _NO_NUMBER.fullmatch(value) or isinstance(source._raw(cell), datetime.date)
            or _TIME_WHOLE.fullmatch(text(cell).casefold()) or _COUNTED.fullmatch(value))

    def flag(cell):
        value = source._enum(source._raw(cell))
        return bool(value) and (value in source._IN or value in source._OUT or bool(source.table_amount_sign.flag_word(value)))

    def money(cell):
        return bool(text(cell)) and source._money_cell(cell)

    others = [cell for index, cell in enumerate(row) if index != column and text(cell)]
    if not others:
        return "note"
    times = cells("trade_time", "time_part")
    linked = any(map(number, cells("trade_no", *_ENDS)))
    side = any(map(flag, cells("direction"))) or any(map(money, cells("income_amt", "expense_amt")))
    paid = any(source._time(cell) is not None for cell in times) and any(map(money, cells(*_MOVEMENT)))
    # Dated and with its amount, a row can also be a payment to someone called 合计; to an account called so (期末余额)
    # where it also writes a balance and which way the money went.
    directed = side or any(re.search("^[-+(]|-$", text(cell)) for cell in cells(*_MOVEMENT))
    known = paid and directed and any(map(money, cells("balance")))
    parties = {item["index"] for field in (*_NAMES, *(_ENDS if known else ())) for item in candidates.get(field, ())
               if "index" in item} if paid else ()
    shaped = directed and (linked or any(map(number, cells("self_account", "self_card")))) and (
        any(source._time(cell) is not None for cell in times) or any(map(money, cells(*_MOVEMENT))))
    if not (paid and directed and linked) and any(
            reading.total_cell(said) or reading.running_total_cell(said) or _FOOT.fullmatch(re.sub(r"\s", "", said))
            or not shaped and _PRINTED.fullmatch(re.sub(r"\s", "", said))
            for index, cell in enumerate(row) if index != column and index not in parties and (said := text(cell))):
        return "footer"
    if not (linked and side) and (words := {word for cell in times if re.search("[一-鿿]", word := _DATE_WORDS.sub("", text(cell)))}):
        # 过次页, 期末余额, 打印日期: a label stands where the time belongs; 同上 and 未知 are no label.
        return "unclear" if all(map(_NO_TIME.fullmatch, words)) else "footer"
    timed = any(source._time(cell) is not None or _DAY.fullmatch(text(cell).casefold()) for cell in times)
    if not timed and any(_SUMMED.search(text(cell)) for cell in others):
        return "footer"  # 贷方总额 beside an amount and no time: a total's line
    clocked = timed and any(isinstance(value := source._raw(cell), datetime.datetime) and value.time() != datetime.time()
                            or isinstance(value, datetime.time) or _CLOCK.search(text(cell)) for cell in times)
    amounts = cells(*_MOVEMENT)
    valued = any(map(money, amounts))
    placed = {item["index"] for items in candidates.values() for item in items if "index" in item}
    if not (timed and valued) and column != 0 and 0 not in placed and _LABEL.search(text(row[0])):
        return "footer"  # 打印时间 or 期末余额 where the rows write their number: a footer's line
    if timed and valued:
        # A date beside a bare count (2026-08-01, 4) shows nothing more than a footer does.
        balanced = any(map(money, cells("balance")))
        whole = (clocked or linked or side or balanced or any(map(number, cells("self_account", "self_card")))
                 or any(re.search(r"[.][0-9]|^[-+(]|-$", text(cell)) for cell in amounts))
        return "posting" if whole else "unclear"
    # A footer can write a time, an amount, an account or a number, but no side and no other party.
    other, own, serial = (any(map(number, cells(*fields))) for fields in (_ENDS, ("self_account", "self_card"), ("trade_no",)))
    if (timed or valued) and side and (other or own or serial):
        return "posting"
    if side and (other or own or serial) or (timed or valued) and (other or own and serial):
        return "broken"
    # 第1页, 制表人：合成甲 where the rows write their number, beside a time and an account.
    return "footer" if column != 0 and 0 not in placed and re.search("[一-鿿]", text(row[0])) else "unclear"


def stated_amounts(candidates):
    """Whether every income, expense or amount column has its unit written, by its heading or its own unit column."""
    columns = [(field, item) for field in _MOVEMENT for item in candidates.get(field, ())]
    return bool(columns) and all(item.get("unit") != "元/默认基础单位" or candidates.get(field + "_unit") for field, item in columns)


def unit_places(candidates, headings):
    """The columns (from 0) in which a transaction row states a unit: its amounts, currency and units, and
    those whose heading says they explain one."""
    return {item["index"] for field, items in candidates.items() if field in _MONEY or field == "currency" or field.endswith("_unit")
            for item in items if "index" in item} | {
        index for index, heading in enumerate(headings) if source._text(heading) in _UNIT_NOTE_HEADERS}


def remarked(row, column, candidates, headings):
    """Whether what a cell (its column from 0) says of units is a transaction's remark, which sets nothing (v3)."""
    return (unit_statement_reading.version() >= 3 and column not in unit_places(candidates, headings)
            and line_kind(row, candidates, column) in {"posting", "broken"})


def outweighed(row, column, candidates, headings):
    """Whether an answered unit stands whatever this cell says: a transaction's remark, its parties' words
    in a line that may be one, or the words of a line that speaks of itself alone (本笔, 本行), which hold that line in ``collect`` (v3)."""
    if unit_statement_reading.version() < 3 or column in unit_places(candidates, headings):
        return False
    value, kind = source._raw(row[column]), line_kind(row, candidates, column)
    if kind == "posting" or isinstance(value, str) and (_statement(value) or ("",))[0] in {"本行", "本笔"}:
        return True
    from .sheet_statements import parties_words
    return kind in {"broken", "unclear"} and parties_words(headings, column, source._text(row[column]))


def currency_headings(candidates):
    """``candidates`` with a heading that writes a currency and no unit (交易金额(人民币), 交易金额(CNY)) read as one
    that writes no unit: yuan unless a unit column or a note states another, which then is no contradiction (v3)."""
    if unit_statement_reading.version() < 3:
        return candidates
    def read(item):
        if (item.get("unit") not in {"人民币元", "cny"} or item.get("currency_only") or item.get("unit_stated")
                or not re.search(r"(?:人民[币幣]|rmb|cny)\s*[)）\]】]?\s*$", source._text(item.get("source_name")), re.I)):
            return item
        return {**item, "unit": "元/默认基础单位", "unit_currency": "CNY", "currency_only": True}
    return {field: [read(item) for item in items] if field in _MONEY else items for field, items in candidates.items()}


# Headings that name a unit and not whose. 单位 may also be an employer: what the column holds decides.
_UNIT_HEADINGS = frozenset(("单位", "單位", "计量单位", "計量單位", "数额单位", "计价单位",
                            "交易单位", "记账单位", "金额计量单位"))


# 金额单位：万元, 金额单位(人民币), 单位/元: a unit's heading with the unit or the currency written after it.
_UNIT_HEADING = re.compile(r"(.*?[单單]位)\s*(?:[(\[【:/\-_]\s*(.*?)\s*[)\]】]?|(.*[元圆圓角分币幣]))?")


# What a unit word may write besides the name of a currency: 1万元整, 人民币/万元, 美元(万).
_SCALE = re.compile(r"[/每]笔|[\d十百千万萬亿億仟佰拾整约約.,。、()\[\]【】:：/\- ]|人民[币幣]|rmb|cny|[一壹]|不?含[税稅]")
# 千, 块, 分: said of goods and of money alike.
_BARE = ("", "块", "塊", "角", "分", "厘")
# Coins are bought by the piece: 100 USDT for 720 元.
_COINS = ("usdt", "usdc", "btc", "eth", "泰达币", "比特币", "以太坊", "以太币")
# w and k are a scale of nothing but money here.
_SHORT = ("w", "k", "wan")
_FOREIGN_WORD = re.compile("[美欧歐日韩韓港澳台加英泰][元圆圓圜幣币金镑鎊铢銖纸紙]|新(?:加坡|西[兰蘭])?[元币幣]|(?:加拿大|澳大利[亚亞]|台[湾灣]|澳[门門])[元币幣]"
                           "|新?[台臺][币幣]|(?:瑞士)?法郎|[卢盧]布|[卢盧]比|越南盾|印尼盾|林吉特|外[币幣]|原[币幣]|离岸|(?:us|hk|a|c|s|nt|mop)?[$]|[€£₩฿₽₫円]|rm|dollars?|euros?|pounds?|yen|won|baht")
# 数量, 单价: the 单位 beside them measures goods. Beside 商品名称 it may, and 块 then counts pieces.
_COUNT_HEADING = re.compile("(?:.{0,6}(?:数量|數量|单价|單價|件数|件數|个数|個數|销量|銷量|重量))(?:[(（].*)?")
_GOODS_HEADING = re.compile(".{0,4}(?:商品|品名|货物|貨物|货品|貨品|规格|規格|型号|型號|价格|價格).{0,4}")
_PIECES = re.compile("[件個个台臺套箱包只隻张張条條份瓶袋盒本支辆輛批次斤克吨噸升米双雙桶组組片根把卷捆株头頭匹项項股枚对對幅年月天人户戶单單笔筆度]+|小时|公里|平方米?|立方米?|公斤|千克|毫升|kg|g|t|l|ml|m|pcs")


def _counted_in(word):
    """What a word of a unit column leaves once its scale is taken off (美元 of 万美元, "" of 百万), or None where
    it says no scale and names no money: a name, a dash, a number."""
    rest = _SCALE.sub("", word)
    if rest in _COINS:
        return rest
    if rest in {"元", "圆", "圓"} and not re.search("[十百千万萬亿億仟佰拾0]", word):
        return None  # 元整, 1元, 元（含税）: yuan
    if rest in _BARE or rest in _SHORT:
        return rest if rest or re.search("[十百千万萬亿億仟佰拾]", word) else None
    rest = re.sub("^(?:wan|[wk])?[元圆圓](?=.)|^(?:wan|[wk])(?=[元圆圓]$)", "", rest)
    return rest if rest in {"元", "圆", "圓", "圜"} or source._names_currency(rest) or rest in MINOR_UNITS or _FOREIGN_WORD.fullmatch(rest) else None


def _unit_heading(cell, profile):
    """(the money fields a heading gives a unit to, or () for one that names no field; the word after it, or "")
    of a unit's heading, or None."""
    # 单 位, 单位(币): a gap in the heading and a bracket that only says money name no other thing.
    match = _UNIT_HEADING.fullmatch(re.sub(r"(?<=[一-鿿])\s+(?=[一-鿿])", "", unicodedata.normalize("NFKC", source._text(cell)).strip()))
    if match is None:
        return None
    stem, word = source._norm(match[1]), match[2] or match[3] or ""
    word = "" if word in {"币", "幣"} else word
    fields = tuple(field for field in _MONEY if stem in source._FINANCIAL_ALIASES.get(field + "_unit", ()))
    if not fields and stem not in _UNIT_HEADINGS:
        return None
    if word and not (source._unit_word(word) in source._UNIT or source._names_currency(word)
                     or re.fullmatch("[十百千万萬亿億]+元?|.{0,4}元", word)):
        return None  # 单位(收款): whose it is, not which
    return fields, "" if source._source_currency(word) == "CNY" else source._unit_word(word)


def _own_unit(item):
    """Whether the heading of this money column writes a unit other than yuan."""
    return item.get("unit") in source._UNIT and item.get("factor") not in (None, 1)


# ¥30000, CNY 30000, 30000RMB: the mark names the currency; whether the figure is in yuan its row's unit cell says.
MARKED = re.compile(r"(?:[¥￥]|cny|rmb)\s*[-+]?[0-9.,]+|[-+]?[0-9.,]+\s*(?:[¥￥]|cny|rmb)", re.I)


def _exact(row, item):
    """The cell's number: beside amounts in 万元 it may have more than two decimals."""
    value = source._money(source._value(row, item), {**item, "factor": item["factor"] * 10000} if item["factor"] else item)[0]
    return None if value is None else value / 10000


def _movements(candidates, rows, units):
    """Each row that moves its one balance: the balance, its unit's factor, the movement in yuan (None where its unit
    cell says none), the figure as written, whether that is marked ¥; then the row before it of the same account and
    currency, whether a column that names no unit writes the same yuan, and that account."""
    [balance] = candidates["balance"]
    own = [item for name in ("self_account", "self_card", "currency") for item in candidates.get(name, ())]

    def factor_of(row, field):
        place = units.get(field)
        if place is None:
            return next((item["factor"] for item in candidates.get(field, ()) if _own_unit(item)), None)
        word = source._unit_word(source._raw(row[place]) or "") if place < len(row) else ""
        return source._UNIT.get(word if word in source._UNIT else source._short_unit(word))
    before = {}
    for row in rows:
        moved = []
        for field in _MOVEMENT:
            for item in candidates.get(field, ()):
                if not (value := _exact(row, item)):
                    continue
                plain, factor = item.get("unit") == "元/默认基础单位", factor_of(row, field)
                measured = field in units or _own_unit(item)
                yuan = abs(value) * (factor if plain and measured else 1) if factor is not None or not measured else None
                marked = measured and factor not in (None, 1) and MARKED.fullmatch(source._text(source._value(row, item)).strip())
                moved.append((yuan, factor, abs(value), bool(marked), measured, plain))
        if not moved:
            continue
        account = tuple(source._text(source._value(row, item)) for item in own)
        written = _exact(row, balance)
        if written is None or len({yuan for yuan, *_ in moved}) != 1:
            before.pop(account, None)
            continue
        yuan, factor, figure, marked, *_ = max(moved, key=lambda entry: entry[4])
        beside = factor not in (None, 1) and any(plain and not measured for *_, measured, plain in moved)
        now = written, factor, yuan, figure, marked
        yield now, before.get(account), beside, account
        before[account] = now


def _balance_scale(candidates, rows, units):
    """"yuan" or "unit" where the balances run in yuan, or in the unit of their row, beside amounts measured by the
    unit columns ``units`` ({money field: column}) or by their own headings; None where no step tells, or steps tell both.

    A step is two rows of one account next to each other. A row whose unit is blank or not read still lets the
    other's amount close the balances in yuan. So does a second amount without a unit that writes the first one's
    yuan: beside 123 分 and an income of 1.23, the columns without a unit are in yuan. Where rows are missing, a
    difference may equal a figure by chance: one such step does not weigh against ten of the same account."""
    accounts, told = {}, set()
    for (written, factor, yuan, *_), last, beside, account in _movements(candidates, rows, units):
        if beside:
            told.add("yuan")
        if last is None:
            continue
        last_written, last_factor, last_yuan, *_ = last
        # Oldest first a row's own amount moves its balance, newest first the row's above.
        steps = [step for step in (yuan, last_yuan) if step is not None]
        plain = abs(written - last_written) in steps
        scaled = None not in (factor, last_factor) and abs(written * factor - last_written * last_factor) in steps
        # Beside a row in yuan, one of no known unit may be in yuan too: that step closes either way.
        if plain != scaled and {factor, last_factor} != {1, None}:
            closing = accounts.setdefault(account, {"yuan": 0, "unit": 0})
            closing["yuan" if plain else "unit"] += 1
    for closing in accounts.values():
        less, more = sorted(closing, key=closing.get)
        told.add(more if closing[more] >= 10 * closing[less] else None)
    return told.pop() if len(told) == 1 else None


def _marked_in_yuan(candidates, rows, units):
    """Whether amounts written ¥30000 beside 万元 are yuan: balances whose own heading writes 元 move by the figure
    itself in a step the row beside it does not account for, and by the figure in its unit in none."""
    if [item.get("unit") for item in candidates.get("balance", ())] != ["元"]:
        return False
    told = 0
    for now, last, *_ in _movements(candidates, rows, units):
        if last is None:
            continue
        step = abs(now[0] - last[0])
        for (_written, _factor, yuan, figure, marked), other in ((now, last), (last, now)):
            if marked and yuan == step:
                return False
            # Its unit cell blank or not read, the row beside it accounts for the step under any unit.
            around = {other[2]} if other[2] is not None else {other[3] * factor for factor in source._UNIT.values()}
            told += marked and figure == step and step not in around
    return told > 0


def _measures_money(posted, spoken, headers, candidates):
    """Whether a column headed 单位 or 计量单位 is the unit of the amounts: a posting writes a unit other than yuan.

    万, 块, 分 and USDT are also said of goods. They count only where nothing else shows goods: no 数量 or 单价 beside
    them, no 件 or 个 in the column, and an amount whose heading leaves its unit open."""
    words = posted or spoken
    if not any(source._UNIT.get(word, 0) != 1 and _counted_in(raw) is not None for word, raw in words):
        return False
    if any(source._UNIT.get(word, 0) != 1 and _counted_in(raw) not in (None, *_BARE, *_COINS) for word, raw in words):
        return True
    names = [source._text(cell).strip() for cell in headers]
    pieces = all(raw in ("块", "塊") or _counted_in(raw) is None for word, raw in words if source._UNIT.get(word, 0) != 1)
    return not (any(_PIECES.fullmatch(raw) for _word, raw in words)
                or any(_COUNT_HEADING.fullmatch(name) or pieces and _GOODS_HEADING.fullmatch(name) for name in names)
                or all(item.get("unit") != "元/默认基础单位" for field in _MOVEMENT for item in candidates.get(field, ())))


def blank_units(candidates, headers, rows, profile, seen):
    """``candidates`` whose unit columns say, as ``blank_yuan``, whether a blank unit cell leaves its row in yuan (v3).

    A blank cell only says nothing was entered there (the user's ruling of 2026-12-24): it takes no unit from the
    rows beside it. Many sources fill the unit in only where it is not yuan, others once for all rows, and the two
    are ten thousand times apart. So where the column, its heading or a line of the table writes any other unit, the
    blank ones wait. Where it writes yuan alone they are yuan, and a column blank throughout, under a heading that
    names no unit, is no unit column at all. A column headed 单位 or 计量单位 is the unit column of every amount
    without one of its own where it measures money (``_measures_money``). No unit column of an amount, 金额单位
    included, says whether the balance is in it too: one whose heading writes no unit is read in the scale its own steps show; where they show none it is left empty (``scale_open``:
    the unit column) in every row that does not write yuan. The pages of ``rows`` that print these ``headers`` again are read as one table, once for all in ``seen``."""
    if unit_statement_reading.version() < 3:
        return candidates
    columns = {field: [item["index"] for item in items if "index" in item]
               for field, items in candidates.items() if field.endswith("_unit") and field[:-5] in _MONEY}
    given = {item.get("index") for items in candidates.values() for item in items}
    general = {index: named for index, cell in enumerate(headers) if index not in given and (named := _unit_heading(cell, profile))}
    own_unit = [item for field in _MOVEMENT for item in candidates.get(field, ()) if _own_unit(item) and not columns.get(field + "_unit")]
    if not any(columns.values()) and not general and not (own_unit and candidates.get("balance")):
        return candidates
    heading = tuple(source._text(cell) for cell in headers)

    def dated_amount(row):
        """Whether a line that is no posting may still be booked: words in its unit cell then count."""
        return (not any(source.table_structure_reading.total_cell(source._text(cell)) for cell in row)
                and any(source._time(row[item["index"]]) is not None for item in candidates.get("trade_time", ())
                        if "index" in item and item["index"] < len(row))
                and any(source._money_cell(row[item["index"]]) for field in _MOVEMENT for item in candidates.get(field, ())
                        if "index" in item and item["index"] < len(row) and source._text(row[item["index"]])))

    def below():
        """The rows of the tables under this heading."""
        inside = False
        for row in rows:
            if not row:
                continue
            if tuple(source._text(cell) for cell in row) == heading:
                inside = True
                continue
            if inside and source._later_header(row, candidates, profile):
                inside = False
            if inside:
                yield row
    if heading not in seen:
        spoken, posted = {}, {}
        for row in below():
            for index in {index for found in (*columns.values(), general) for index in found if index < len(row)}:
                raw = source._unit_token(source._raw(row[index]) or "")
                word = source._unit_word(source._raw(row[index]) or "")
                if not word or (word, raw) in posted.get(index, ()):
                    continue
                if dated_amount(row) or line_kind(row, candidates, index) in {"posting", "broken"}:
                    posted.setdefault(index, set()).add((word, raw))
                elif word not in source._UNIT and word not in MINOR_UNITS and _counted_in(raw) is None:
                    continue
                spoken.setdefault(index, set()).add((word, raw))
        seen[heading] = {"spoken": spoken, "posted": posted}
    read, found = seen[heading], dict(candidates)
    spoken = {index: {word for word, _raw in words} for index, words in read["spoken"].items()}
    for index, (fields, unit) in general.items():
        words = spoken.get(index, set()) | ({unit} if unit else set())
        # Under a heading that is a unit's by name, or that writes one, a word not read is an unread unit.
        if (any(source._UNIT.get(word, 0) != 1 for word in words) if fields or unit
                else _measures_money(read["posted"].get(index), read["spoken"].get(index, ()), headers, candidates)):
            for field in fields or _MOVEMENT:
                # 金额单位 beside split amounts does not say which of them it measures: they wait (_financial_candidates).
                if (candidates.get(field) or field == "amount" and fields) and not columns.get(field + "_unit"):
                    found[field + "_unit"] = [*found.get(field + "_unit", ()), {
                        "index": index, "factor": Decimal(1), "unit": unit or "元/默认基础单位", "basis": "unit_column_content",
                        # 金额单位(美元), 金额单位(百万元): no word in a cell makes that yuan.
                        **({"unit_unread": True} if unit and unit not in source._UNIT else {})}]
                    columns.setdefault(field + "_unit", [])
    columns = {field: [item["index"] for item in found.get(field, ()) if "index" in item] for field in columns}
    for field, places in columns.items():
        words = set().union(*(spoken.get(index, ()) for index in places))
        # 金额单位(万元): the unit stands in the heading.
        words |= {item["unit"] for item in found[field] if item.get("unit", "元/默认基础单位") != "元/默认基础单位"}
        if words:
            yuan = all(source._UNIT.get(word) == 1 for word in words)
            found[field] = [{**item, "blank_yuan": yuan, "words": tuple(sorted(words))} for item in found[field]]
        else:
            del found[field]
    single = {field: found[field + "_unit"][0]["index"] for field in _MOVEMENT if len(found.get(field + "_unit", ())) == 1}
    if single:
        if "marked" not in read:
            read["marked"] = _marked_in_yuan(candidates, below(), single)
        if read["marked"]:
            for field in single:
                found[field + "_unit"] = [{**item, "marked_yuan": True} for item in found[field + "_unit"]]
    measured = {field: found[field + "_unit"] for field in _MOVEMENT
                if any(item.get("blank_yuan") is False for item in found.get(field + "_unit", ()))}
    open_scale = [item for name in ("balance", "balance_before") if not found.get(name + "_unit")
                  for item in found.get(name, ()) if item.get("unit") == "元/默认基础单位"]
    if (measured or own_unit) and open_scale:
        stated = [item for item in found.get("balance", ()) if item.get("unit") != "元/默认基础单位"]
        if "balance" not in read and stated:
            # 交易前余额 beside 账户余额(元): in yuan as well, but beside 账户余额(万元) it is not known.
            read["balance"] = "yuan" if all(item.get("factor") == 1 for item in stated) else None
        if "balance" not in read:
            read["balance"] = (_balance_scale(candidates, below(), {field: items[0]["index"] for field, items in measured.items()})
                               if len(found.get("balance", ())) == 1 and all(len(items) == 1 for items in measured.values())
                               and not (measured and own_unit) and len({item["factor"] for item in own_unit}) < 2 else None)
        if read["balance"] != "yuan":
            for name in ("balance", "balance_before"):
                if found.get(name + "_unit") or not any(item.get("unit") == "元/默认基础单位" for item in found.get(name, ())):
                    continue
                if read["balance"] == "unit" and own_unit:
                    # 交易金额(万元) beside 账户余额, and the balances run in 万元.
                    found[name] = [{**item, "unit": own_unit[0]["unit"], "factor": own_unit[0]["factor"]}
                                   if item.get("unit") == "元/默认基础单位" else item for item in found[name]]
                elif read["balance"] == "unit" and len({items[0]["index"] for items in measured.values()}) == 1:
                    found[name + "_unit"] = next(iter(measured.values()))
                else:
                    places = tuple(sorted({item["index"] for items in measured.values() for item in items}))
                    found[name] = [{**item, "scale_open": places} if item.get("unit") == "元/默认基础单位" else item for item in found[name]]
    return found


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


# The columns of a transaction row that may state its unit: those named for it. The others (备注, 摘要, 附言, names)
# hold what people wrote about the payment, and no wording there changes, or puts in doubt, the unit of an amount.
_UNIT_NOTE_HEADERS = frozenset(("单位说明", "计量说明", "币额说明", "币种说明", "金额说明", "金额符号约定"))
_SPLIT_MEASURES = ("金额", "金額", "余额", "餘額", "发生额", "發生額")


def declaration_cue(value):
    """A possible first half, a whole declaration or a cue in any potential note column."""
    return value.rstrip().endswith(_SPLIT_MEASURES) or _statement(value) is not None or _note_unit_cue(value)


def collect(rows, first, initial, profile, sections, included, *, single_sheet, signed_contract, endpoint_notes, tiers=None, names=()):
    from .sheet_statements import parties_words, payment_words

    if first is None:
        return {}
    # A verified merged heading such as 收支发生额(分) already binds
    # its scale to the children inside that physical merge. Never apply it
    # to the whole worksheet, nor suppress neighbouring unit declarations.
    bound = {(proof["parent_row"], column) for proof in (tiers or {}).values()
             if proof["version"] == 2 and proof["status"] == "verified"
             for column, _, _, role, unit in proof["columns"] if role in _MONEY and unit}
    initial = currency_headings(initial)
    claims, texts = [], {}
    captioned = source.table_structure_reading.units_beside()
    separate_effects = profile in source.CSV_DIRECT_ORIGINAL_PROFILES
    if separate_effects:
        from .source_posting_scope import complete_event_statement
    note_headers = table_sign_declarations.NOTE_HEADERS | {"摘要说明", "补充说明", "单位说明", "计量说明",
                                                          "币额说明", "币种说明", "原表说明"}
    note_columns = {i for i, v in enumerate(rows[first], 1) if source._text(v) in note_headers}
    bank_summary = (next(i for i, heading in enumerate(rows[first], 1) if source._text(heading) == "摘要说明")
                    if profile in source.BANK_FEEDBACK39_WORKBOOK_PROFILES else None)
    restricted = included is not None or bool(bound) or type(endpoint_notes) is not dict or bool(endpoint_notes)
    for pos, row, check in unit_captions.scan_rows(rows, declaration_cue, restricted=restricted):
        if not check or pos == first + 1 or not row or included is not None and pos not in included:
            continue
        for col, cell in enumerate(row, 1):
            if col in endpoint_notes.get(pos, ()) or (pos, col) in bound:
                continue
            value = source._raw(cell)
            # The closed transaction-time statement has its own row consumer.
            if not isinstance(value, str) or source._text(cell) == source._RECEIPT_TIME_STATEMENT:
                continue
            claim = _statement(value)
            if not claim and value.rstrip().endswith(_SPLIT_MEASURES) and unit_statement_reading.active():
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
    if not claims and not (captioned and (names or any(
            isinstance(value := source._raw(cell), str) and unit_captions._MAY.search(value) for row in rows for cell in row or ()))):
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
    maps, seen = {first + 1: initial}, {}
    for pos in range(first + 2, len(rows) + 1):
        row = rows[pos - 1]
        if not row or included is not None and pos not in included:
            continue
        if pos in sections or source._later_header(row, candidates, profile):
            boundaries.append(pos)
            candidates = blank_units(currency_headings(source._candidates(row, profile)), row, rows, profile, seen)
            scalar_columns[pos] = unit_columns(candidates)
            record_scopes[pos] = record_columns(candidates)
            mapped[pos] = mapped_columns(candidates)
            # The same heading printed again keeps the columns named for the first.
            maps[pos] = initial if [*map(source._text, row)] == [*map(source._text, rows[first])] else candidates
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
    spoken = payment_words(rows, first, initial, profile)
    captions = {}
    if captioned:
        def speaks(number, column, region):
            row = rows[number - 1]
            kind = line_kind(row, maps[region], column - 1)
            if kind != "posting" and unit_captions.labelled(rows, number, column):
                return True  # 账号 | 户名 | 币种 above, or 单位 before it: a block's own value, whatever column it stands in.
            if kind != "posting" and unit_captions.word(source._text(row[column - 1])) and next((at for at in range(number + 1, len(rows) + 1) if any(
                    source._text(cell) for cell in rows[at - 1] or ())), None) in boundaries:
                return True  # 第2页 | 万元 right above the heading printed again.
            party = parties_words(rows[region - 1], column - 1, source._text(row[column - 1]))
            if kind in {"broken", "unclear", "footer"} and stated_amounts(maps[region]):
                return False
            if kind == "note" and not _REMARK_HEADING.search(source._text((*rows[region - 1], *[""] * column)[column - 1])):
                return True  # Alone in its line and under no remark: no payment stands there whose words it could be.
            return kind != "posting" and not spoken(number, column) and not (kind in {"broken", "unclear"} and party)
        captions, read = unit_captions.collect(rows, first, boundaries, maps, names, included, speaks,
                                               lambda number, region: _record_row(rows[number - 1] or (), record_scopes[region]), _MONEY)
        # A caption can withhold an amount even if it provides no scale
        # we may apply. Preserve that observation in the replay contract.
        if captions or read or names:
            source.statement_evidence.observed()
        declarations = sorted({number for number, _ in read})
        claims = [claim for claim in claims if claim[:2] not in read]
    for pos, col, (scope, subject, unit), value in claims:
        region = boundaries[max(bisect_right(boundaries, pos) - 1, 0)]
        if pos in boundaries:
            continue
        # The user's ruling of 2026-12-24: the amount is the unit. In a transaction row, whole or broken, only an
        # amount, currency or unit column, or a column named for the unit, states one, and a remark never does.
        # A standalone amount caption bounded by postings in the same table
        # is checked forward by the row reader. A title, final note, or claim
        # between separate tables still needs all the existing scope checks.
        if (unit_statement_reading.version() >= 6 and region + 1 < pos < len(rows)
                and source._unit_boundaries(rows[pos - 1])
                and _record_row(rows[pos - 2] or (), record_scopes[region])
                and _record_row(rows[pos] or (), record_scopes[region])):
            continue
        kind = (line_kind(rows[pos - 1], maps[region], col - 1) if unit_statement_reading.version() >= 3 and pos > region
                and col - 1 not in unit_places(maps[region], rows[region - 1]) else None)
        if kind == "posting" or kind == "note" and spoken(pos, col) or kind in {"broken", "unclear"} and spoken(pos, col) and (
                parties_words(rows[region - 1], col - 1, source._text(rows[pos - 1][col - 1]))):
            continue
        if kind in {"broken", "unclear", "footer"}:
            # Neither a posting nor a line of its own: its words scale nothing, and hold the table for
            # a question unless every amount column has its unit written; 本笔 and 本行 hold their own row.
            if stated_amounts(maps[region]):
                continue
            scope, subject = scope if scope in {"本行", "本笔"} else "", ""
        # R1 (unit_statement_reading; advisor's ruling on 8b303ad): in a valid
        # record row, an unmapped or summary cell whose cue the former reading
        # no longer finds once its closed narrative phrases are removed states
        # no unit. Everything else reads exactly as the former reading.
        if (release and pos > region and scope not in {"另表", "本文件"} and col not in mapped[region]
                and _record_row(rows[pos - 1], record_scopes[region]) and unit_suspicion.release(value)):
            continue
        if (unit_statement_reading.version() >= 2 and pos > region and col <= len(rows[region - 1])
                and source._text(rows[region - 1][col - 1]) in {"备注", "摘要", "摘要说明"}
                and _record_row(rows[pos - 1], record_scopes[region])):
            notice = _DISCLAIMER.fullmatch(unicodedata.normalize("NFKC", value).strip())
            if _business_note(value, reference_slot=bool(notice and (region, col, notice[1]) in reference_slots)):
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
    if captioned:
        # A new declaration supersedes earlier scope, even if it says
        # yuan and therefore needs no scale claim in captions.
        before = [claim for claim in by_region.get((first + 1, 0), ()) if claim[0] <= first]
        previous = first + 1
        for region in boundaries[1:]:
            local = [c for c in by_region.get((region, 0), ()) if previous < c[0] < region]
            index = bisect_right(declarations, previous)
            if local or index < len(declarations) and declarations[index] < region:
                before = local
            elif before:
                same = list(map(source._text, rows[region - 1])) == list(map(source._text, rows[previous - 1]))
                if not same:
                    before = [_Claim((c[0], c[1], "", "", "", c[5])) for c in before]
                    for claim in before:
                        claim.text = texts[claim[0], claim[1]]
                by_region[region, 0].extend(before)
            previous = region
        for region, told in captions.items():
            for number, column, unit, plain in told:
                amount = (not plain and source.table_structure_reading.explicit_field_evidence()
                          and len(told) == 1 and number and number == region - 1
                          and unit_captions.amount_only(rows[number - 1], unit))
                subject = ALL if plain else "金额" if amount else ""
                claim = _Claim((number, column, "本表" if subject else "", subject, unit if subject else "", bool(signed_contract)))
                claim.text = unit
                by_region[region, 0].append(claim)
    return by_region


_REMARK_HEADING = re.compile("备注|摘要|说明|附言|附注|用途|留言|remark|memo|summary|description|narrative|note", re.I)
# The subject of a caption (单位：万元): every sum of the table.
ALL = "*"


class _Claim(tuple):
    """One statement on units at its place, with the text it was read from. ``factor``: of a unit the user named, which
    no reading of a source converts."""
    text, factor = "", None


def stated(claims, header, replaced, word, factor):
    """``claims`` with the unit the user gave the table under ``header`` in place of what line ``replaced`` says of it, as
    if a line above the heading wrote it. 元 is what a table without any counts in."""
    kept = [claim for claim in claims.get((header, 0), ()) if not (claim[0] == replaced and claim[2] == "本表" and claim[3] == ALL)]
    if factor != 1:
        claim = _Claim((0, "本表按用户认定", "本表", ALL, word, False))
        claim.text, claim.factor = word, factor
        kept.append(claim)
    return {**claims, (header, 0): kept}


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
    for claim in applicable:
        pos, col, scope, subject, unit, signed = claim
        location = f"R{pos}C{col}" if pos else str(col)
        if scope not in {"本表", "本表区", "本文件", "本行", "本笔"} or signed:
            return candidates, "unknown_unit", f"{location} 的计量声明未能绑定到本行及其原金额列"
        fields = [f for f in _MONEY if any(source._norm(item.get("source_name", "")) == subject
                                            for item in candidates.get(f, ()))]
        if subject in {"金额", "交易金额", "发生额", "交易发生额"}:
            fields = [f for f in _MOVEMENT if candidates.get(f)]
        if subject == ALL:
            fields = [f for f in _MONEY if candidates.get(f)]
        elif not fields or (unit_statement_reading.active()
                          and sum(len(candidates[field]) for field in fields) != 1):
            return candidates, "unknown_unit", f"{location} 的说明所指金额列待核"
        named_currency = source._CURRENCY.get(unit, unit.upper())
        if getattr(claim, "factor", None) is not None:
            currency, factor = "", claim.factor
        elif unit in MINOR_UNITS:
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
                if subject == ALL and factor != 1 and re.search("[元圆圓]", source._text(original)):
                    # A CNY balance written in yuan has its own scale. The
                    # table's multiplier still applies to the payment alone.
                    if (field in {"balance", "balance_before"} and source.table_structure_reading.explicit_balance_units()
                            and scope in {"本表", "本表区"} and factor > 1 and unit in source._UNIT
                            and item["factor"] == 1 and item["unit"] == "元/默认基础单位"
                            and re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]{1,2})?元", source._text(original))
                            and {source._source_currency(source._text(source._value(row, cell)))
                                 for cell in candidates.get("currency", ())} == {"CNY"}
                            and source._balance_money(original, item)[0] is not None):
                        new.append(item)
                        continue
                    return candidates, "conflicting_unit", f"{location} 与本行金额原格自己写的单位冲突"
                if item["unit"] != "元/默认基础单位" and item["factor"] != factor:
                    return candidates, "conflicting_unit", f"{location} 与本行金额原列或另一声明尺度冲突"
                prior_currency = item.get("unit_currency")
                if currency and prior_currency and prior_currency != currency:
                    return candidates, "currency_unit_conflict", f"{location} 与金额原列所报币种冲突"
                new.append({**item, "unit": unit, "factor": factor, "unit_currency": currency or prior_currency or ""})
                witnesses.append(f"{location}→R{number}C{item['index'] + 1}")
            resolved[field] = new
    return resolved, None, "、".join(witnesses)
