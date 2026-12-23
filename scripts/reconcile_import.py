"""独立对账：重读原件，逐格核对产品导入后登记的每一笔。

核对部分（本文件除 ``_Product`` 外的全部代码）不引用 ``app``：原件由 csv、openpyxl、
xlrd 直接读取，列的用途、单位、币种、方向和时间按 docs/money-contract.md、
docs/automatic-import.md 写明的口径另行判断，金额用 Decimal 重算。产品只提供两样东西：
每条记录登记的成员、工作表和物理行号，以及它写入的值。

用法（只在隔离数据目录中导入，不连接业务库）::

    TMPDIR=<目录> python scripts/reconcile_import.py <文件或目录>... [--output 结果.json]

输出只有计数和原因码，不含文件名、户名、账号、金额或任何原值。``--detail`` 另写一份
本机定位清单（文件序号、成员序号、行号、字段、原因码），同样不含原值。

三种结论分开计数，未核不算通过：

- 不符（wrong）：原件写得明确，产品写入的值与之不同；或原件自相矛盾、无法认定，产品却计入。
- 待看（review）：原件自身对不上（如表尾合计），或线索不足以断定是产品读错。
- 未核（unverified）：本工具认不出这一格、这一列或这种文件。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
import zipfile
from bisect import bisect
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

CENT = Decimal("0.01")
MAX_PAGES = 400  # 每份原件经回查接口核对的页数上限，每页 50 行
SUFFIXES = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm", ".xls", ".zip", ".rar", ".7z"}


# ---------------------------------------------------------------- 原件读取

@dataclass(frozen=True, slots=True)
class Cell:
    text: str          # 原格文字；数值按最短十进制写法
    value: object      # csv 为 str；工作簿为其原始类型
    fmt: str = ""      # 工作簿的显示格式


EMPTY = Cell("", None)


@dataclass
class Table:
    member: str
    sheet: str
    rows: dict         # 物理行号（1 起）-> [Cell]
    context: str = ""  # 文件名、工作表名：只用于核对表外写明的本方账号


class Unreadable(Exception):
    """本工具不读这种原件。"""


def _plain(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 2**63 else format(Decimal(repr(value)), "f")
    if isinstance(value, dt.datetime):
        return value.isoformat(" ")
    return str(value)


def _decode(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise Unreadable("encoding")


def _read_text(data):
    text = _decode(data)
    if text.lstrip()[:1] == "<":
        raise Unreadable("markup")
    best = None
    for delimiter in ",\t;|":
        try:
            rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
        except csv.Error:
            continue
        widths = Counter(len(row) for row in rows if len(row) > 1)
        score = max((width * count for width, count in widths.items()), default=0)
        if best is None or score > best[0]:
            best = (score, rows)
    if best is None:
        raise Unreadable("csv")
    return {number: [Cell(value, value) for value in row] for number, row in enumerate(best[1], 1)}


def _read_xlsx(data):
    import openpyxl

    try:
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as error:  # 损坏或非标准的包：如实报未核
        raise Unreadable("xlsx") from error
    try:
        for index, sheet in enumerate(book.worksheets, 1):
            sheet.reset_dimensions()
            rows = {}
            for number, row in enumerate(sheet.iter_rows(), 1):
                rows[number] = [EMPTY if cell.value is None else
                                Cell(_plain(cell.value), cell.value, cell.number_format or "") for cell in row]
            yield index, sheet.title, rows
    finally:
        book.close()


def _read_xls(data):
    import xlrd

    try:
        book = xlrd.open_workbook(file_contents=data, formatting_info=True)
    except Exception as error:
        raise Unreadable("xls") from error
    for index, sheet in enumerate(book.sheets(), 1):
        rows = {}
        for number in range(sheet.nrows):
            cells = []
            for item in sheet.row(number):
                value = item.value
                fmt = book.format_map[book.xf_list[item.xf_index].format_key].format_str
                if item.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                    cells.append(EMPTY)
                    continue
                if item.ctype == xlrd.XL_CELL_DATE:
                    try:
                        value = xlrd.xldate_as_datetime(value, book.datemode)
                    except (ValueError, OverflowError):
                        value = float(value)
                elif item.ctype == xlrd.XL_CELL_NUMBER and value.is_integer():
                    value = int(value)
                cells.append(Cell(_plain(value), value, fmt))
            rows[number + 1] = cells
        yield index, sheet.name, rows


def _zip_name(info):
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for encoding in ("utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    return info.filename


def read_original(name, data, unread, member="", depth=0):
    """逐张给出 Table，不同时留在内存；读不了的成员记入 unread。成员路径按产品登记的写法组成。"""
    try:
        if data[:4] == b"PK\x03\x04":
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                infos = [info for info in archive.infolist() if not info.is_dir()]
                if any(info.filename == "xl/workbook.xml" for info in infos):
                    for index, title, rows in _read_xlsx(data):
                        yield Table(f"{member}/worksheets/{index:04d}".lstrip("/"), title, rows, f"{title}\n{name}")
                elif depth > 3:
                    raise Unreadable("depth")
                else:
                    for info in infos:
                        path = _zip_name(info).replace("\\", "/")
                        if path.startswith("__MACOSX/") or path.rsplit("/", 1)[-1].startswith("."):
                            continue
                        inner = f"{member}/{path}".lstrip("/")
                        if info.flag_bits & 1:
                            unread[inner] = "encrypted"
                            continue
                        payload = archive.read(info)
                        known = Path(path).suffix.lower() in SUFFIXES
                        if not known:
                            unread[inner] = "not_table"
                            continue
                        yield from read_original(path.rsplit("/", 1)[-1], payload, unread, inner, depth + 1)
        elif data[:4] == b"\xd0\xcf\x11\xe0":
            for index, title, rows in _read_xls(data):
                yield Table(f"{member}/worksheets/{index:04d}".lstrip("/"), title, rows, f"{title}\n{name}")
        elif data[:4] == b"Rar!" or data[:2] == b"7z":
            raise Unreadable("container")
        else:
            yield Table(member or "table.csv", "", _read_text(data), name)
    except Unreadable as error:
        unread[member] = str(error)
    except (zipfile.BadZipFile, NotImplementedError, OSError):
        unread[member] = "zip"


# ---------------------------------------------------------------- 表头用途

_TRADITIONAL = str.maketrans("幣貨餘額賬帳帐戶號時間對單摘貸記標誌付發轉櫃", "币货余额账账账户号时间对单摘贷记标志付发转柜")
UNITS = {"分": "0.01", "角": "0.1", "元": "1", "圆": "1", "百元": "100", "千元": "1000", "万元": "10000", "万": "10000",
         "百万元": "1000000", "亿元": "100000000"}
CURRENCIES = {
    "CNY": "人民币 人民币元 RMB CNY 156 01 本币 ¥ ￥ CNH 元",
    "USD": "美元 美金 USD US$ 840 14", "EUR": "欧元 EUR € 978 38", "HKD": "港币 港元 HKD HK$ 344 13",
    "GBP": "英镑 GBP £ 826 12", "JPY": "日元 日圆 JPY JP¥ 392 27", "AUD": "澳元 澳大利亚元 AUD A$ 036 29",
    "CAD": "加元 加拿大元 CAD C$ 124 28", "SGD": "新加坡元 SGD S$ 702 18", "CHF": "瑞士法郎 CHF 756 15",
    "KRW": "韩元 韩国元 KRW ₩", "THB": "泰铢 THB", "TWD": "新台币 TWD NT$", "MOP": "澳门元 MOP MOP$",
    "NZD": "新西兰元 NZD", "RUB": "卢布 俄罗斯卢布 RUB", "MYR": "马来西亚林吉特 MYR",
}
_CURRENCY = {word: code for code, words in CURRENCIES.items() for word in words.split()}
for _word, _code in {"美": "USD", "欧": "EUR", "港": "HKD", "日": "JPY", "澳": "AUD", "加": "CAD"}.items():
    _CURRENCY.setdefault(_word + "分", _code)
_UNIT_WORD = re.compile(r"(人民币|RMB|CNY|美|欧|港|日|澳|加|USD|EUR|HKD)?(百万元|亿元|万元|千元|百元|万|元|圆|角|分)")
_IN = {"贷", "进", "收", "入", "收入", "转入", "存入", "贷方", "C", "CR", "CREDIT", "IN", "+", "进账", "来账", "收款", "贷记"}
_OUT = {"借", "出", "付", "支", "支出", "转出", "支取", "借方", "D", "DR", "DEBIT", "OUT", "-", "出账", "往账", "付款", "借记"}


def squash(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text)).replace("￥", "¥")).translate(_TRADITIONAL)


def unit_of(text):
    """一个单位词 -> (倍数, 该词写明的币种或 None)；不是单位词返回 None。"""
    text = squash(text).upper()
    if match := _UNIT_WORD.fullmatch(text):
        prefix, word = match.groups()
        code = None
        if prefix:
            code = _CURRENCY.get(prefix) or _CURRENCY.get(prefix + "元")
        return Decimal(UNITS[word]), code
    if text in _CURRENCY and text not in {"01", "14", "12", "13", "15", "18", "27", "28", "29", "38"}:
        return Decimal(1), _CURRENCY[text]
    return None


def currency_of(text):
    """币种格 -> 代码；空为 ""；认不出为 None。"""
    text = squash(text).upper()
    if not text:
        return ""
    if text in _CURRENCY:
        return _CURRENCY[text]
    codes = {code for word, code in _CURRENCY.items() if len(word) > 1 and not word.isdigit() and word != "本币" and word in text}
    return codes.pop() if len(codes) == 1 else None


@dataclass(frozen=True)
class Heading:
    role: str                    # amount in out balance unit currency direction date time own peer payer payee status other
    scope: str = ""              # amount/unit/currency: post txn either peer balance all；date/time: txn book
    units: tuple = ()            # 标题括号中写明的单位；多个表示可选，不是取值


def classify(raw):
    """只看标题文字判断用途；判断不了归 other。"""
    text = squash(raw)
    inner = re.findall(r"[(\[【]([^()\[\]【】]*)[)\]】]", text)
    base = re.sub(r"[(\[【][^()\[\]【】]*[)\]】]", "", text)
    units = tuple(value for part in inner for word in re.split(r"[/、,或]", part) if (value := unit_of(word)))
    if not base or re.search(r"\d{4}", base):
        return Heading("other")
    qualifier = base + "".join(part for part in inner if not unit_of(part))
    peer = bool(re.search(r"对方|对手", qualifier))
    either = bool(re.search(r"本方或对方|对方或本方|本方/对方", qualifier))
    posted = bool(re.search(r"入账|记账|过账", qualifier))
    if re.search(r"(币种|币别|货币|货币代码|货币名称|币种代码|币种名称|currency|ccy)$", base, re.I) and not re.search(r"金额|余额$", base[-2:]):
        if "余额" in qualifier:
            return Heading("currency", "balance")
        if peer and not either:
            return Heading("currency", "peer")
        if re.search(r"原币|手续费|费用|结算|清算", qualifier):
            return Heading("other")
        return Heading("currency", "post" if posted else "account" if "账户" in qualifier else "txn")
    if re.search(r"单位$", base) and not re.search(r"往来|工作|开户|开票|归属|所属|收款|付款", base):
        if "余额" in qualifier:
            return Heading("unit", "balance")
        if peer and not either:
            return Heading("unit", "peer")
        return Heading("unit", "post" if posted else "txn" if re.search(r"交易|发生", qualifier) else "all")
    if "余额" in qualifier:
        if re.search(r"交易前|前余额|上期|期初|上日", qualifier):
            return Heading("other")
        if peer or re.search(r"可用|授信|额度|冻结|透支|限额|理财|日均|积数", qualifier):
            return Heading("other")
        return Heading("balance", "balance", units)
    if re.search(r"手续费|费用|费率|利率|利息|税|汇率|牌价|折|额度|限额|冻结|应还|还款|积分|笔数|原币|原始|退款|优惠|订单|清算金额|结算金额", qualifier):
        return Heading("other")
    sided = re.sub(r"[·.\-_:]|人民币", "", base)
    if re.fullmatch(r"(发生额|金额|交易金额|记账金额|交易|本期)?(借方|借|支出|转出|付出|支取|取款|出账|支出额|借方发生)(金额|发生额|发生金额|额|交易金额|交易额)?", sided) \
            and (len(sided) > 2 or sided in {"借方", "支出", "转出", "付出", "支取"}) \
            or "记账金额" in base and "支出" in qualifier:
        return Heading("out", "txn", units)
    if re.fullmatch(r"(发生额|金额|交易金额|记账金额|交易|本期)?(贷方|贷|收入|转入|存入|存款|进账|收入额|贷方发生)(金额|发生额|发生金额|额|交易金额|交易额)?", sided) \
            and (len(sided) > 2 or sided in {"贷方", "收入", "转入", "存入"}) \
            or "记账金额" in base and "收入" in qualifier:
        return Heading("in", "txn", units)
    if re.search(r"金额$|发生额$|交易额$|^AMOUNT$|TRXAMT|TRX_AMT|TXN_AMT", base, re.I) or re.search(r"入账金额", base):
        scope = "either" if either else "peer" if peer else "post" if posted else "txn"
        if scope == "txn" and not re.fullmatch(r"(带符号)?(本次|本笔|实际)?(交易|发生|人民币|流水|收付|变动)?(金额|发生额|额)|(本方|账户)?(交易|发生)(金额|额)|AMOUNT|TRX_?AMT|TXN_AMT", base, re.I):
            return Heading("other")
        return Heading("amount", scope, units)
    if re.search(r"状态$|是否成功|交易结果|成功标志|处理结果", base):
        return Heading("status")
    if re.search(r"收付|借贷|收支|进出|资金流向|借方贷方", base) and re.search(r"标志|标识|标记|方向|类型|流向|标示|^借贷$|^收付$|^收支$|^借/贷$|^收/支$|^收/付$", base) or base in {"借贷", "收支", "收付", "收/付", "收/支", "借/贷"}:
        return Heading("direction")
    if re.fullmatch(r"(交易|发生|本方交易)(日期时间|时间日期|日期|时间|日|时刻)|日期|时间|TXN_?(DATE|TIME)|TRX_?(DATE|TIME)", base, re.I):
        return Heading("time" if re.search(r"时间$|时刻$|TIME$", base, re.I) and "日期" not in base else "date", "txn")
    if re.fullmatch(r"(入账|记账|会计|受理|处理|过账)(日期时间|时间|日期|日)", base):
        return Heading("time" if base.endswith("时间") and "日期" not in base else "date", "book")
    if re.search(r"(账号|卡号|账户|账卡号|账号卡号|卡号账号)$", base) and not re.search(r"证件|名称|类型|客户号|序号|子账|内部|外部|原|关联|绑定|虚拟|商户", base):
        if re.search(r"收/付方|收付方", base) or peer:
            return Heading("peer")
        if re.match(r"付款|付方|汇款人|转出方?|出账|支付方", base):
            return Heading("payer")
        if re.match(r"收款|收方|转入方?|入账", base):
            return Heading("payee")
        if re.fullmatch(r"(本方|本端|交易|查询|客户|主|我方|己方|账户|支付|银行)*(账号|卡号|账户|账卡号|账号卡号|卡号账号)", base):
            return Heading("own")
    return Heading("other")


# ---------------------------------------------------------------- 单格读法

_NUMBER = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|[+-]?\.\d+")


def read_money(cell):
    """-> (带符号数值, 格内写明的倍数或 None, 格内写明的币种或 None)；空格为 None；认不出抛 ValueError。"""
    if cell.value is None or not cell.text.strip():
        return None
    if isinstance(cell.value, (dt.datetime, dt.date, dt.time, dt.timedelta, bool)):
        raise ValueError("kind")
    if isinstance(cell.value, float):
        exact = Decimal(repr(cell.value))
        cents = exact.quantize(CENT)
        return (cents if abs(exact - cents) < Decimal("0.0000005") else exact), None, None
    text = squash(cell.text).upper().replace("−", "-").replace("–", "-")
    if text in {"-", "--", "—", "/", "NULL", "无"}:
        return None
    negative = False
    if text[0] == "(" and text[-1] == ")":
        negative, text = True, text[1:-1]
    match = _NUMBER.search(text)
    if not match:
        raise ValueError("number")
    before, number, after = text[:match.start()], match.group(), text[match.end():]
    if before[-1:] == "-" and number[0] not in "+-":
        before, number = before[:-1], "-" + number
    elif before[:1] in {"-", "+"}:
        before, number = before[1:], before[0] + number.lstrip("+")
    factor = code = None
    if before:
        code = _CURRENCY.get(before)
        if code is None:
            raise ValueError("prefix")
    if after:
        unit = unit_of(after)
        if unit is None:
            raise ValueError("suffix")
        factor, named = unit
        if named and code and named != code:
            raise ValueError("currency")
        code = code or named
        if after in {"¥"}:
            factor = None
    try:
        value = Decimal(number.replace(",", ""))
    except InvalidOperation as error:
        raise ValueError("number") from error
    return (-value if negative else value), factor, code


_DATE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?")
_CLOCK = re.compile(r"(\d{1,2})[:时.](\d{1,2})(?:[:分.](\d{1,2})(?:[.,](\d{1,9}))?秒?|分)?")


def read_clock(text):
    """时刻 -> (时, 分, 秒或 None, 微秒)；认不出返回 None。"""
    text = text.strip()
    if match := _CLOCK.fullmatch(text):
        hour, minute, second, fraction = match.groups()
        value = int(hour), int(minute), None if second is None else int(second), int((fraction or "")[:6].ljust(6, "0"))
    elif re.fullmatch(r"\d{5,6}", text):
        text = text.zfill(6)
        value = int(text[:2]), int(text[2:4]), int(text[4:]), 0
    elif re.fullmatch(r"\d{9}", text):
        value = int(text[:2]), int(text[2:4]), int(text[4:6]), int(text[6:].ljust(6, "0"))
    else:
        return None
    return value if value[0] < 24 and value[1] < 60 and (value[2] or 0) < 60 else None


@dataclass(frozen=True)
class Moment:
    day: dt.date
    clock: tuple | None        # 只写日期时为 None
    offset: str = ""

    def agrees(self, stored):
        """与写入的时间在原件写明的精度内一致。"""
        if stored.date() != self.day:
            return False
        if self.clock is None:
            return stored.time() == dt.time()
        hour, minute, second, fraction = self.clock
        return (stored.hour, stored.minute, stored.second, stored.microsecond) == (hour, minute, second or 0, fraction)


def read_moment(cell, order=None):
    """-> Moment；空为 None；认不出 ValueError；日月次序不明 LookupError。order 为 dmy 或 mdy。"""
    value = cell.value
    if isinstance(value, dt.datetime):
        value += dt.timedelta(microseconds=500)  # 工作簿的浮点时间只精确到毫秒
        value = value.replace(microsecond=value.microsecond // 1000 * 1000)
        midnight = value.time() == dt.time()
        shown = bool(re.search(r"h", re.sub(r'"[^"]*"|\[[^\]]*\]', "", cell.fmt), re.I))
        return Moment(value.date(), None if midnight and not shown else
                      (value.hour, value.minute, value.second, value.microsecond))
    if isinstance(value, dt.date):
        return Moment(value, None)
    text = unicodedata.normalize("NFKC", cell.text).strip()
    if not text:
        return None
    offset = ""
    if match := re.search(r"(?<=\d)\s*(Z|[+-]\d{2}:?\d{2})$", text):
        if re.search(r"[T ]\d{1,2}:", text):
            offset = "+00:00" if match.group(1) == "Z" else match.group(1)[:3] + ":" + match.group(1)[-2:]
            text = text[:match.start()]
    if match := _DATE.match(text):
        parts, rest = [int(item) for item in match.groups()], text[match.end():]
    elif match := re.match(r"(\d{4})(\d{2})(\d{2})(?=$|[ T]|\d{4}$|\d{6}(?:\.\d+)?$)", text):
        parts, rest = [int(item) for item in match.groups()], text[match.end():]
        if re.fullmatch(r"\d{4}", rest):
            rest += "00"
    elif match := re.match(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})(?!\d)", text):
        first, second, year = (int(item) for item in match.groups())
        rest = text[match.end():]
        if first > 12:
            order = "dmy"
        elif second > 12:
            order = "mdy"
        elif first == second:
            order = "dmy"
        if order is None:
            raise LookupError("day_month")
        parts = [year, second, first] if order == "dmy" else [year, first, second]
    else:
        raise ValueError("date")
    day = dt.date(*parts)
    rest = rest.strip().removeprefix("T").strip()
    if not rest:
        return Moment(day, None)
    if match := re.fullmatch(r"(\d{6})\.(\d+)", rest):
        rest = match.group(1) + match.group(2)[:3].ljust(3, "0")
    clock = read_clock(rest)
    if clock is None:
        raise ValueError("clock")
    return Moment(day, clock, offset)


def day_order(cells):
    """一列里只要有一格能分清日月，全列按它读；两种都出现则不定。"""
    orders = set()
    for cell in cells:
        if match := re.match(r"\s*(\d{1,2})[-/.](\d{1,2})[-/.]\d{4}(?!\d)", cell.text):
            first, second = int(match.group(1)), int(match.group(2))
            if first > 12 >= second:
                orders.add("dmy")
            elif second > 12 >= first:
                orders.add("mdy")
    return orders.pop() if len(orders) == 1 else None


def account_text(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text))).lstrip("'").upper()


# ---------------------------------------------------------------- 一个表区的独立读法

@dataclass
class Reading:
    """一行的独立读法。hold 非空表示原件不足以认定，任何计入都不符。"""
    hold: str = ""
    amount: Decimal | None = None
    currency: str | None = None
    direction: str | None = None
    moment: Moment | None = None
    balance: Decimal | None = None
    own: tuple = ()
    peer: tuple = ()
    payer: tuple = ()
    payee: tuple = ()
    signed: Decimal | None = None
    unknown: dict = field(default_factory=dict)  # 字段 -> 认不出的原因


@dataclass
class Region:
    table: Table
    header: int
    names: list
    first: int
    last: int
    heads: list = field(default_factory=list)
    order: str | None = None
    registered: dict = field(default_factory=dict)  # 产品登记的列（字段 -> 列序号），仅在标题认不出时使用
    borrowed: set = field(default_factory=set)
    contradiction: str = ""
    signed_out: bool = False

    def __post_init__(self):
        self.heads = [classify(name) for name in self.names]
        rows = [self.table.rows[number] for number in self.numbers()]
        self._name_by_values(rows)
        self._borrow()
        dates = [index for index, head in enumerate(self.heads) if head.role in {"date", "time"}]
        self.order = {index: day_order([row[index] for row in rows if index < len(row)]) for index in dates}
        self.signed_out = self._sign_of_payments(rows)
        self._check_unit(rows)

    def numbers(self):
        return [number for number in range(self.first, self.last + 1) if number in self.table.rows]

    def columns(self, role, *scopes):
        return [index for index, head in enumerate(self.heads) if head.role == role and (not scopes or head.scope in scopes)]

    def _name_by_values(self, rows):
        """标题没有写明用途的收付标志，按整列取值认定；「单位」列须整列都是单位词。"""
        for index, head in enumerate(self.heads):
            values = [squash(row[index].text).upper() for row in rows if index < len(row) and row[index].text.strip()]
            if head.role == "unit" and (not values or not all(unit_of(value) for value in values)):
                self.heads[index] = Heading("other")
            elif head.role == "other" and values and set(values) <= _IN | _OUT and not self.columns("direction") \
                    and re.search(r"标[志记识]|方向|类型", squash(self.names[index])):
                self.heads[index] = Heading("direction")

    def _borrow(self):
        """认不出必需的列时借用产品登记的位置。借用的列只核取值和换算，不核用途。"""
        roles = {"amount": ("amount", "txn"), "income": ("in", "txn"), "expense": ("out", "txn"), "trade_time": ("date", "txn"),
                 "direction": ("direction", ""), "currency": ("currency", "txn"), "balance": ("balance", "balance"),
                 "self_account": ("own", ""), "counter_account": ("peer", ""),
                 "payer_account": ("payer", ""), "payee_account": ("payee", "")}
        money = self.columns("amount") or self.columns("in") or self.columns("out")
        for name, (role, scope) in roles.items():
            index = self.registered.get(name)
            if index is None or index >= len(self.heads) or self.heads[index].role != "other":
                continue
            present = money if role in {"amount", "in", "out"} else \
                self.columns("date") or self.columns("time") if role == "date" else self.columns(role)
            if not present:
                self.heads[index] = Heading(role, scope, self.heads[index].units)
                self.borrowed.add(name)

    # 金额 ------------------------------------------------------------

    def _unit(self, row, index, scope):
        """-> (倍数, 写明的币种集合)；单位未写清时抛 ValueError。"""
        named = list(self.heads[index].units) if len(self.heads[index].units) == 1 else []
        companions = [column for column in self.columns("unit", scope, "all") if column < len(row)]
        if scope in {"either", "peer"}:
            companions = []
        for column in companions:
            unit = unit_of(row[column].text) if row[column].text.strip() else None
            if unit is None:
                raise ValueError("unit_missing")
            named.append(unit)
        if not named and len(self.heads[index].units) > 1:
            raise ValueError("unit_choice")
        if len({factor for factor, _code in named}) > 1:
            raise ValueError("unit_conflict")
        return (named[0][0] if named else None), {code for _factor, code in named if code}

    def _money(self, row, index, scope):
        """-> (带符号金额, 写明的币种集合)；空格为 None。"""
        cell = row[index] if index < len(row) else EMPTY
        read = read_money(cell)
        if read is None:
            return None
        value, inline, code = read
        factor, codes = self._unit(row, index, scope)
        if inline is not None and factor is not None and inline != factor:
            raise ValueError("unit_conflict")
        value *= inline if inline is not None else factor if factor is not None else 1
        return value, codes | ({code} if code else set())

    def _currency(self, row, scope):
        """该口径的币种格 -> (代码集合, 是否有认不出的格)。"""
        codes, odd = set(), False
        scopes = ("post", "account") if scope == "post" else ("txn",)
        columns = self.columns("currency", *scopes)
        if scope == "txn" and not columns:
            columns = self.columns("currency", "post", "account")
        for column in columns:
            code = currency_of(row[column].text) if column < len(row) else ""
            if code is None:
                odd = True
            elif code:
                codes.add(code)
        return codes, odd

    def read(self, number):
        row = self.table.rows[number]
        out = Reading()
        self._read_amount(row, out)
        self._read_moment(row, out)
        for role in ("own", "peer", "payer", "payee"):
            setattr(out, role, tuple(row[index] for index in self.columns(role) if index < len(row) and row[index].text.strip()))
        for index in self.columns("status"):
            text = squash(row[index].text) if index < len(row) else ""
            if re.search(r"失败|不成功|未成功|作废|已撤销|已取消", text) or text in {"否", "N"} and "是否成功" in squash(self.names[index]):
                out.hold = out.hold or "status_failed"
        out.hold = out.hold or self.contradiction
        return out

    def _read_amount(self, row, out):
        post, either, peer, txn = (self.columns("amount", scope) for scope in ("post", "either", "peer", "txn"))
        split = self.columns("in") + self.columns("out")
        scope, values, codes = "", [], set()
        try:
            if post:
                scope = "post"
                values = [read for index in post if (read := self._money(row, index, "post"))]
                extra = [read for index in either if (read := self._money(row, index, "either"))]
                if values and any(abs(read[0]) != abs(values[0][0]) for read in extra):
                    out.hold = "amount_conflict"
                    return
            elif peer and self.columns("currency", "post", "account"):
                out.hold = "peer_amount_only"      # 只写了对方的入账金额，本方入账多少没有写
                return
            elif txn:
                scope = "txn"
                values = [read for index in txn if (read := self._money(row, index, "txn"))]
            elif split:
                scope = "txn"
                sides = {side: [read for index in self.columns(side) if (read := self._money(row, index, "txn")) and read[0]]
                         for side in ("in", "out")}
                if all(sides.values()):
                    out.unknown["amount"] = "both_sides"
                    return
                side = "in" if sides["in"] else "out"
                values = sides[side]
                if values:
                    out.direction = side if values[0][0] > 0 else None
        except ValueError as error:
            reason = str(error)
            if reason in {"unit_missing", "unit_choice", "unit_conflict", "currency"}:
                out.hold = reason
            else:
                out.unknown["amount"] = reason
            return
        if not values:
            out.unknown["amount"] = "blank" if scope else "no_column"
            return
        if len({abs(value) for value, _codes in values}) > 1:
            out.hold = "amount_conflict"
            return
        signed = values[0][0]
        if signed != signed.quantize(CENT):
            out.hold = "precision"
            return
        out.signed, out.amount = signed, abs(signed).quantize(CENT)
        named = set().union(*(item for _value, item in values))
        codes, odd = self._currency(row, scope)
        if odd:
            out.unknown["currency"] = "word"
        elif len(codes | named) > 1:
            out.hold = "currency_conflict"
            return
        elif codes | named:
            out.currency = next(iter(codes | named))
        elif scope == "post" and self.columns("currency", "txn"):
            out.unknown["currency"] = "post_unnamed"
        else:
            out.currency = "CNY"
        self._read_direction(row, out)
        self._read_balance(row, out)

    def _flags(self, row):
        """收付标志各栏 -> {"in"/"out"/None}；都为空时为空集。"""
        words = {squash(row[index].text).upper() for index in self.columns("direction") if index < len(row)} - {""}
        words = {re.split(r"[(\-:]", word)[0] or word if len(word) > 1 else word for word in words}
        return {"in" if word in _IN else "out" if word in _OUT else None for word in words}

    def _sign_of_payments(self, rows):
        """付出行的金额是否一律写负号。是则负号只重复了收付标志；否则个别负数可能是冲正，本工具不认定，留给余额链。"""
        signs = Counter()
        for row in rows:
            if self._flags(row) == {"out"}:
                for index in self.columns("amount", "txn"):
                    try:
                        if index < len(row) and (read := read_money(row[index])):
                            signs[read[0] < 0] += 1
                    except ValueError:
                        pass
        return signs[True] > 0 and not signs[False]

    def _read_direction(self, row, out):
        if self.columns("payer") and self.columns("payee") and not self.columns("direction"):
            return  # 两端各列一栏，收付方向由付款、收款账号逐格核对
        if self.columns("in") or self.columns("out"):
            if out.direction is None and not self.columns("direction"):
                out.unknown["direction"] = "negative_side"
            if out.direction:
                return
        sides = self._flags(row)
        signs = [index for index in self.columns("amount", "txn") if index < len(row)]
        sign = out.signed
        if self.columns("amount", "post") and signs:  # 入账金额不带符号时，符号写在原交易金额上
            try:
                sign = (read_money(row[signs[0]]) or (out.signed,))[0]
            except ValueError:
                pass
        if len(sides) == 1 and None not in sides:
            out.direction = sides.pop()
            if sign < 0 and (out.direction == "in" or not self.signed_out):
                out.direction = None
                out.unknown["direction"] = "sign_against_flag"
        elif sides:
            out.unknown["direction"] = "word"
        elif sign < 0:
            out.direction = "out"
        else:
            out.unknown["direction"] = "blank"

    def _read_balance(self, row, out):
        columns = self.columns("balance")
        if len(columns) != 1:
            out.unknown["balance"] = "columns" if columns else "no_column"
            return
        try:
            read = self._money(row, columns[0], "balance")
        except ValueError as error:
            out.unknown["balance"] = str(error)
            return
        if read is None:
            out.unknown["balance"] = "blank"
        elif read[1] - {out.currency}:
            out.unknown["balance"] = "currency"
        else:
            out.balance = read[0]

    def _check_unit(self, rows):
        """金额写明的单位若使余额链一处都不闭合，按另一单位却基本闭合，单位与余额矛盾。"""
        if len(self.columns("balance")) != 1:
            return
        money = [(index, scope) for scope in ("post", "txn") for index in self.columns("amount", scope)][:1] or \
            [(index, "txn") for index in self.columns("in") + self.columns("out")]
        points = []
        for row in rows:
            try:
                amounts = [read[0] for index, scope in money if (read := self._money(row, index, scope)) and read[0]]
                balance = self._money(row, self.columns("balance")[0], "balance")
            except ValueError:
                continue
            if len(amounts) == 1 and balance:
                points.append((abs(amounts[0]), balance[0], tuple(account_text(row[i].text) for i in self.columns("own") if i < len(row))))
        links = [(a, b) for a, b in zip(points, points[1:]) if a[2] == b[2] and a[1] != b[1]]
        if len(links) < 3:
            return

        def closed(factor):
            return max(sum(abs(b[1] - a[1]) == row[0] * factor for a, b in links for row in ((a, b)[side],)) for side in (0, 1))

        if closed(Decimal(1)) == 0 and any(closed(Decimal(factor)) * 5 >= len(links) * 4
                                           for factor in ("0.01", "100", "10000", "0.0001")):
            self.contradiction = "unit_against_balance"

    # 时间 ------------------------------------------------------------

    def _read_moment(self, row, out):
        scope = "txn" if self.columns("date", "txn") or self.columns("time", "txn") else "book"
        found, clocks = [], []
        try:
            for index in self.columns("date", scope) + self.columns("time", scope):
                cell = row[index] if index < len(row) else EMPTY
                if isinstance(cell.value, dt.time):
                    clocks.append((cell.value.hour, cell.value.minute, cell.value.second, cell.value.microsecond))
                    continue
                if self.heads[index].role == "time" and (clock := read_clock(unicodedata.normalize("NFKC", cell.text))):
                    clocks.append(clock)
                    continue
                if moment := read_moment(cell, self.order.get(index)):
                    found.append(moment)
        except LookupError:
            out.hold = out.hold or "day_month"
            return
        except (ValueError, OverflowError) as error:
            out.unknown["time"] = str(error) if str(error) in {"date", "clock"} else "value"
            return
        if not found:
            out.unknown["time"] = "blank" if self.columns("date") or self.columns("time") else "no_column"
            return
        if len({moment.day for moment in found}) > 1:
            out.unknown["time"] = "several_dates"
            return
        clocks += [moment.clock for moment in found if moment.clock]
        full = max(clocks, key=lambda clock: (clock[2] is not None, clock[3]), default=None)
        if any(clock[:2] != full[:2] or clock[2] not in {None, full[2]} for clock in clocks):
            if set(clocks) - {(0, 0, 0, 0)} == {full}:   # 日期格附带的零点不是另一个时刻
                clocks = [full]
            else:
                out.unknown["time"] = "several_clocks"
                return
        offsets = {moment.offset for moment in found if moment.offset}
        out.moment = Moment(found[0].day, full, offsets.pop() if len(offsets) == 1 else "")
        if scope == "book":
            out.moment = Moment(out.moment.day, None, out.moment.offset)


_TOTAL = re.compile(r"(本页|本期|累计|当页)?(合计|小计|总计|累计)(金额)?:?")


def is_total(row):
    texts = [squash(cell.text) for cell in row if cell.text.strip()]
    return bool(texts) and (any(_TOTAL.fullmatch(text) for text in texts)
                            or bool(re.match(r"(合计|本页合计|小计|总计|累计)", texts[0])))


def regions(table, registered=()):
    """按标题行切分。标题行由本工具自认；认不出时用产品登记的物理行。registered: [(行号, 列名, {字段: 列})]"""
    fallback = {number: (names, columns) for number, names, columns in registered}
    found = {}
    for number, row in table.rows.items():
        texts = [cell.text for cell in row]
        if sum(bool(text.strip()) for text in texts) < 3 or any(re.fullmatch(r"[+-]?[\d,]*\.?\d+", text.strip()) for text in texts):
            continue
        roles = Counter(classify(text).role for text in texts)
        if roles["date"] + roles["time"] and roles["amount"] + roles["in"] + roles["out"] and len(roles) >= 3:
            found[number] = (texts, fallback.get(number, (None, {}))[1])
    for number, (names, columns) in fallback.items():
        found.setdefault(number, (list(names), columns))
    starts = sorted(found)
    last = max(table.rows, default=0)
    return [Region(table, number, found[number][0], number + 1, (starts[position + 1] - 1 if position + 1 < len(starts) else last),
                   registered=found[number][1]) for position, number in enumerate(starts)]


# ---------------------------------------------------------------- 核对

@dataclass
class Source:
    """产品对一次导入的登记。"""
    records: list          # dict: record_no member_path source_row disposition reason_code flow_id 及流水各列
    documents: list        # dict: member_path header_row columns mapping
    totals: dict           # 币种 -> 合计
    members: list


class Report:
    def __init__(self):
        self.wrong, self.review, self.unverified, self.info = Counter(), Counter(), Counter(), Counter()
        self.places = []

    def add(self, kind, code, member="", row=0):
        getattr(self, kind)[code] += 1
        if kind != "info" and kind != "unverified":
            self.places.append((kind, code, member, row))


def _direction(flow):
    own = flow["self_account"] or ""
    if not own or flow["payer_account"] == flow["payee_account"]:
        return None
    return "out" if flow["payer_account"] == own else "in" if flow["payee_account"] == own else None


def _same_account(stored, cells):
    stored = account_text(stored)
    for cell in cells:
        raw = account_text(cell.text)
        if stored == raw:
            return True
        if isinstance(cell.value, (int, float)) and "E+" in stored:  # 工作簿只保存 15 位有效数字的长号
            try:
                if Decimal(stored) == Decimal(f"{Decimal(raw):.14E}"):
                    return True
            except InvalidOperation:
                pass
    return False


def _numbers(cells):
    """写着账号卡号的格；占位符和零不算。"""
    return {text for cell in cells if re.search(r"[0-9A-Z]{4}|[0-9A-Z]+-[0-9A-Z]+", text := account_text(cell.text))
            and not re.fullmatch(r"0+|NULL|NONE", text)}


def _dropped(report, record, wrong, code):
    """原格写着对方号码而登记留空：依据称原表没有提供的是错；写明未能核准的属如实留空，列为待看。"""
    if "未提供" in (record.get("counterparty_basis") or "未提供"):
        wrong(code + "_dropped")
    else:
        report.add("review", code + "_not_adopted", record["member_path"], record["source_row"])


def _compare(report, region, record, out, where):
    """一条计入（或判为重复）的记录与原行逐项核对。返回该行是否全部核对相符。"""
    def wrong(code):
        report.add("wrong", code, *where)

    before = sum(report.wrong.values())
    if out.hold:
        wrong(f"hold:{out.hold}")
        return False
    skipped = set(out.unknown)
    duplicate = record["disposition"] == "duplicate"
    if "amount" not in skipped:
        if record["amount"] != out.amount:
            wrong("amount")
        if "currency" not in skipped and (record["currency"] or "") != out.currency:
            wrong("currency")
    if "direction" not in skipped and out.direction and (stored := _direction(record)) and stored != out.direction:
        wrong("direction")
    if out.moment:
        stored = record["trade_time"]
        if stored is None:
            wrong("time")
        elif not out.moment.agrees(stored):
            # 判重时保留的是先到来源的时间，精度可以更细
            same = duplicate and stored.date() == out.moment.day and (
                out.moment.clock is None or stored.time() == dt.time()
                or (stored.hour, stored.minute) == out.moment.clock[:2] and out.moment.clock[2] in {None, 0, stored.second})
            if not same:
                wrong("time")
        if not duplicate and out.moment.offset and (record.get("trade_time_offset") or "").replace("Z", "+00:00") != out.moment.offset:
            wrong("time_offset")
    if out.balance is not None and record["balance"] is not None and "amount" not in skipped:
        if record["balance"] != out.balance:
            wrong("balance")
    elif record["balance"] is not None and out.unknown.get("balance") == "blank":
        wrong("balance_invented")
    elif out.balance is not None:
        report.add("info", "balance_not_stored")
    _compare_accounts(report, region, record, out, wrong)
    for name in out.unknown:
        if name != "balance" or out.unknown[name] not in {"no_column", "blank"}:
            report.add("unverified", f"{name}:{out.unknown[name]}")
    report.add("info", "rows_by_registered_column" if region.borrowed else "rows_by_own_reading")
    return before == sum(report.wrong.values()) and not skipped - {"balance"}


def _compare_accounts(report, region, record, out, wrong):
    own = record["self_account"] or ""
    if out.payer or out.payee:
        for role, cells in (("payer", out.payer), ("payee", out.payee)):
            stored = record[f"{role}_account"] or ""
            if cells and stored and not _same_account(stored, cells + (out.own if stored == own else ())):
                wrong(f"{role}_account")
            elif not stored and _numbers(cells):
                _dropped(report, record, wrong, f"{role}_account")
        return
    if own:
        if out.own:
            if not _same_account(own, out.own):
                wrong("own_account_is_peer" if _same_account(own, out.peer) else "own_account")
        elif own not in region.table.context and not any(
                account_text(own) in account_text(cell.text) for number in range(1, region.first)
                for cell in region.table.rows.get(number, ())):
            wrong("own_account_unsourced")
        else:
            report.add("info", "own_account_outside_row")
    side = _direction(record)
    if side is None:
        report.add("unverified", "peer_account:side")
        return
    stored = record["payee_account" if side == "out" else "payer_account"] or ""
    if stored:
        if out.peer:
            if not _same_account(stored, out.peer):
                wrong("peer_account")
        elif region.columns("peer"):
            wrong("peer_account_invented")
        else:
            report.add("unverified", "peer_account:no_column")
        return
    named = _numbers(out.peer)
    if named & {account_text(cell.text) for cell in out.own}:
        report.add("info", "peer_is_own_number")   # 原表把本方号码写在对方栏，对方留空
    elif named:
        _dropped(report, record, wrong, "peer_account")


def _chain(report, region, rows, others):
    """逐行闭合。rows: [(行号, 本方, 币种, 带方向金额, 余额)]，按物理行。只断开不算错；
    前后都闭合、中间一行换个方向或倍数才闭合，说明这一行读错。others 是未计入的行号，
    两笔之间夹着这种行（如冲正对）时余额另有变动，不作比较。"""
    books = defaultdict(list)
    for item in rows:
        books[item[1:3]].append(item)
    others = sorted(others)
    for book in books.values():
        joined = [bisect(others, a[0]) == bisect(others, b[0]) for a, b in zip(book, book[1:])]
        forward = [b[4] - a[4] == b[3] if near else None for a, b, near in zip(book, book[1:], joined)]
        backward = [a[4] - b[4] == a[3] if near else None for a, b, near in zip(book, book[1:], joined)]
        if backward.count(True) > forward.count(True):
            book, links = book[::-1], backward[::-1]
        else:
            links = forward
        report.info["balance_links"] += len(links) - links.count(None)
        report.info["balance_links_closed"] += links.count(True)
        for index, good in enumerate(links):
            near = [links[other] for other in (index - 1, index + 1) if 0 <= other < len(links)]
            if good is not False or not near or not all(near):
                continue
            moved, amount = book[index + 1][4] - book[index][4], book[index + 1][3]
            if moved == -amount or any(moved in (amount * factor, -amount * factor) for factor in (100, CENT, 10000, Decimal("0.0001"))):
                report.add("wrong", "balance_contradicts", region.table.member, book[index + 1][0])
            else:
                report.info["balance_links_single_break"] += 1


def _totals(report, region, readings, dispositions):
    """表尾合计与明细之和。任一口径（收、付、合计、净额）相等即可。"""
    page, whole = [], []
    for number in region.numbers():
        row = region.table.rows[number]
        if not is_total(row):
            if (out := readings.get(number)) and out.amount is not None:
                page.append((out, dispositions.get(number)))
                whole.append(page[-1])
            continue
        if dispositions.get(number) in {"imported", "duplicate"}:
            report.add("wrong", "total_imported", region.table.member, number)
            continue
        post = region.columns("amount", "post")
        columns = [(index, "post") for index in post] or \
            [(index, "txn") for index in region.columns("amount", "txn") + region.columns("in") + region.columns("out")]
        stated = []
        for index, scope in columns:
            try:
                if read := region._money(row, index, scope):
                    stated.append(abs(read[0]))
            except ValueError:
                report.add("unverified", "total:cell")
        for value in stated:
            sums, partial = set(), set()
            for scope in (page, whole):
                for accepted, bucket in ((True, sums), (False, partial)):
                    chosen = [out for out, state in scope if state in {"imported", "duplicate"} or not accepted]
                    money = {side: sum((out.amount for out in chosen if out.direction == side), Decimal(0)) for side in ("in", "out")}
                    bucket |= {money["in"], money["out"], abs(money["in"] - money["out"]),
                               sum((out.amount for out in chosen), Decimal(0))}
            if value in sums:
                report.info["totals_equal"] += 1
            elif value in partial:
                report.info["totals_equal_with_held_rows"] += 1
            else:
                report.add("review", "total_differs", region.table.member, number)
        page = []


def reconcile(tables, unread, source, kept=None):
    """tables、unread 来自 read_original；source 为产品登记；kept(report, table) 另核原行回查。返回 Report。"""
    report = Report()
    by_member = defaultdict(list)
    for record in source.records:
        by_member[record["member_path"]].append(record)
        report.info[f"rows_{record['disposition']}"] += 1
    documents = defaultdict(list)
    for document in source.documents:
        documents[document["member_path"]].append(document)
    expected, booked, repeated, complete = Counter(), Counter(), Counter(), True
    for record in source.records:
        if record["disposition"] == "duplicate" and record["amount"]:
            repeated[record["currency"]] += record["amount"]
    shared = defaultdict(list)
    for table in tables:
        member = table.member
        records = by_member.pop(member, None)
        if records is None:
            if any(cell.text.strip() for row in table.rows.values() for cell in row):
                report.add("wrong", "table_not_registered", member)
            continue
        report.info["tables"] += 1
        registered = [(int(document["header_row"]), document["columns"], document["fields"])
                      for document in documents[member] if document.get("header_row") and document.get("columns")]
        areas = regions(table, registered)
        _rows_kept(report, table, records, {area.header for area in areas} | {
            int(row) for document in documents[member] for row in (document.get("header_rows") or [document.get("header_row") or 0])})
        area_of = {number: area for area in areas for number in area.numbers()}
        readings, dispositions, chains = {}, {}, defaultdict(list)
        for record in records:
            number = int(record["source_row"])
            dispositions[number] = record["disposition"]
            area = area_of.get(number)
            if area is None or number not in table.rows:
                if record["disposition"] in {"imported", "duplicate"}:
                    report.add("unverified", "row:no_header")
                    complete = False
                continue
            out = readings[number] = area.read(number)
            if record["disposition"] not in {"imported", "duplicate"}:
                if record["disposition"] == "unresolved" and not out.hold and not set(out.unknown) - {"balance"} and not is_total(table.rows[number]):
                    report.info["held_but_readable"] += 1
                continue
            if record["flow_id"] is None:
                report.add("wrong", "flow_missing", member, number)
                continue
            whole = _compare(report, area, record, out, (member, number))
            shared[record["flow_id"]].append((member, number, out))
            if record["disposition"] == "imported":
                booked[record["currency"]] += record["amount"]
                if out.amount is not None and out.currency and not out.hold:
                    expected[out.currency] += out.amount
                complete = complete and (whole or out.amount is not None and out.currency is not None or bool(out.hold))
            if record["balance"] is not None and (side := _direction(record)):
                chains[area.header].append((number, record["self_account"], record["currency"],
                                            record["amount"] if side == "in" else -record["amount"], record["balance"]))
        for area in areas:
            _totals(report, area, readings, dispositions)
            _chain(report, area, sorted(chains[area.header]),
                   [number for number in readings if dispositions[number] not in {"imported", "duplicate"}])
        if kept:
            kept(report, table)
    for records in by_member.values():
        report.unverified["rows_original_unread"] += len(records)
        for record in records:
            if record["disposition"] == "imported" and record["amount"] is not None:
                booked[record["currency"]] += record["amount"]
                complete = False
    for reason in unread.values():
        report.add("unverified", f"file:{reason}")
    for uses in shared.values():
        # 同一张表里余额不同的两行是两笔，不能并成一笔
        balances = {(member, out.balance) for member, _number, out in uses if out.balance is not None}
        if len(balances) > len({member for member, _balance in balances}):
            report.add("wrong", "merged_distinct", uses[0][0], uses[0][1])
    stated = {code: Decimal(value) for code, value in source.totals.items() if Decimal(value)}
    if stated == {code: value for code, value in (booked + repeated).items() if value} and repeated:
        report.add("info", "reported_total_includes_duplicates")
    elif stated != {code: value for code, value in booked.items() if value}:
        report.add("wrong", "reported_total")
    if not complete:
        report.add("unverified", "currency_total")
    elif {code: value for code, value in expected.items() if value} != {code: value for code, value in booked.items() if value}:
        report.add("wrong", "currency_total")
    else:
        report.info["currency_totals_equal"] += 1
    return report


def _rows_kept(report, table, records, headers):
    """原件每个有字的行恰好登记一次，且没有登记原件不存在的行。"""
    seen = Counter(int(record["source_row"]) for record in records)
    filled = {number for number, row in table.rows.items() if any(cell.text.strip() for cell in row)}
    first = min(filled, default=0)
    if first not in seen and not any(re.search(r"\d{4}", cell.text) for cell in table.rows.get(first, ())):
        headers = headers | {first}  # 附表的标题行
    for number in sorted(filled - set(seen) - headers):
        report.add("wrong", "row_not_registered", table.member, number)
    for number, count in seen.items():
        if count > 1:
            report.add("wrong", "row_registered_twice", table.member, number)
        if number not in table.rows and not (table.rows and number > max(table.rows)):
            report.add("wrong", "row_not_in_original", table.member, number)
    report.info["rows_original"] += len(filled)
    report.info["rows_registered"] += len(filled & set(seen))


def compare_kept_cells(report, table, items):
    """回查接口给出的原行与原件逐格相同，含 IP、MAC、设备号等没有入库为字段的列。"""
    for item in items:
        number = int(item["source_row"])
        row = table.rows.get(number, [])
        if item.get("original") is None:
            report.add("unverified", "kept:not_shown")
            continue
        shown = {int(cell["column"]): cell for cell in item["original"]}
        if len(shown) != len(row) and _joined(cell.text for cell in row) == _joined(shown[column]["value"] for column in sorted(shown)):
            report.info["rows_kept_split_differently"] += 1  # 不是表格的文字，两边分列不同而字符相同
            continue
        good = True
        for column, cell in enumerate(row, 1):
            if not cell.text.strip():
                continue
            kept = shown.get(column)
            if kept is None or not _same_text(cell, kept["value"]):
                good = False
                report.add("wrong", "kept:cell_missing" if kept is None or not str(kept["value"]).strip() else "kept:cell_differs", table.member, number)
        report.info["rows_kept_whole"] += good


def _joined(texts):
    return re.sub(r"[,;|\s]", "", "".join(str(text) for text in texts))


def _serial(value):
    """日期、时刻、时长 -> 工作簿保存的序号（1900 日期系统）。"""
    if isinstance(value, dt.timedelta):
        return value / dt.timedelta(days=1)
    if isinstance(value, dt.time):
        value = dt.datetime.combine(dt.date(1899, 12, 30), value)
    elif not isinstance(value, dt.datetime):
        value = dt.datetime.combine(value, dt.time())
    return (value - dt.datetime(1899, 12, 30)) / dt.timedelta(days=1)


def _same_text(cell, shown):
    shown, value = str(shown).strip(), cell.value
    if shown == cell.text.strip():
        return True
    if isinstance(value, bool):
        return shown.upper() in {cell.text, str(int(value))}
    if isinstance(value, (int, float)):
        try:
            return abs(Decimal(shown) - Decimal(repr(value))) <= abs(Decimal(repr(value))) * Decimal("1e-14")
        except InvalidOperation:
            return False
    if isinstance(value, (dt.datetime, dt.date, dt.time, dt.timedelta)):
        try:  # 回查给出工作簿保存的序号；1904 日期系统相差 1462 天
            return min(abs(float(shown) - _serial(value)), abs(float(shown) + 1462 - _serial(value))) < 1e-7
        except ValueError:
            return re.sub(r"[T ]00:00:00$", "", shown.replace("T", " ")) == re.sub(r" 00:00:00$", "", cell.text)
    return re.sub(r"\r\n?", "\n", shown) == re.sub(r"\r\n?|_x000D_\n?", "\n", cell.text).strip()


# ---------------------------------------------------------------- 产品一侧：经公开接口导入，读回登记

def load_source(query, case_id, source_id, receipt):
    """query(sql, params) -> [dict]。只读登记，不作解释。"""
    records = query(
        "select r.record_no, r.member_path, r.source_row, r.disposition, r.reason_code, f.id flow_id, f.trade_time, "
        "f.trade_time_offset, f.payer_account, f.payee_account, f.self_account, f.amount, f.balance, f.currency, "
        "json_extract_string(r.details_json, '$.counterparty_basis') counterparty_basis "
        "from import_records r left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no "
        "left join flows f on f.id=s.flow_id and f.case_id=r.case_id where r.case_id=? and r.source_id=? order by r.record_no",
        [int(case_id), source_id])
    records = [dict(row) for row in records]
    for row in records:
        for name in ("amount", "balance"):
            row[name] = None if row[name] is None else Decimal(str(row[name]))
        if isinstance(row["trade_time"], str):
            row["trade_time"] = dt.datetime.fromisoformat(row["trade_time"])
        row["source_row"] = int(row["source_row"])
    summary = receipt.get("table_summary") or {}
    documents = []
    for document in summary.get("documents") or ():
        fields = {}
        for entry in summary.get("mapping_evidence") or ():
            if entry.get("member_path") == document["member_path"] and str(entry.get("header_row")) == str(document.get("header_row")):
                fields.setdefault(entry["field"], int(entry["column_index"]) - 1)
        documents.append(dict(document, fields=fields))
    return Source(records, documents, summary.get("currency_totals") or {}, summary.get("members") or [])


def _code(answer):
    return (answer.get("error") or {}).get("code") or "invalid_request"


class _Product:
    """在一次性数据目录里运行产品。导入走公开接口，核对不使用这里的任何判断。"""

    def __init__(self, client, query):
        self.client, self.query = client, query

    def import_file(self, name, data, limit=1800):
        """-> (案件, 来源, 回执) 或 (None, None, 原因码)。"""
        case_id = self.client.post("/api/v1/cases", json={"name": f"RECONCILE-{time.time_ns()}"}).json()["id"]
        answer = self.client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": (name, data)})
        view = answer.json()
        if answer.status_code != 200:
            return None, None, f"preview:{_code(view)}"
        base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
        body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
        if revision := (view.get("ready_evidence") or {}).get("revision"):
            body["ready_revision"] = revision
        answer = self.client.post(base + "/commit", json=body)
        if answer.status_code != 200:
            return None, None, "no_accepted_rows" if not view["stats"]["ok"] else f"commit:{_code(answer.json())}"
        end = time.monotonic() + limit
        while time.monotonic() < end:
            job = self.client.get(base).json()
            if job["stage"] == "done":
                return case_id, job["result"]["source_id"], job["result"]
            if job["stage"] == "error":
                return None, None, "import_error"
            time.sleep(0.02)
        return None, None, "import_timeout"

    def kept_pages(self, case_id, source_id, member, budget):
        """原行回查。小表逐页看全，大表首尾及等距抽页；整份原件共用 budget 页，用完只核各表首页。"""
        url = f"/api/v1/cases/{case_id}/imports/{source_id}/review"

        def page(number):
            budget[0] -= 1
            answer = self.client.get(url, params={"member_path": member, "view": "all", "page": number, "page_size": 50})
            return answer.json() if answer.status_code == 200 else None

        first = page(1)
        if first is None:
            yield None
            return
        yield first["items"]
        last = (first["total"] + 49) // 50
        steps = min(last - 1, 20, max(budget[0], 0))
        for number in sorted({last - (last - 2) * step // max(steps - 1, 1) for step in range(steps)}):
            shown = page(number)
            yield None if shown is None else shown["items"]


def check_file(product, name, data):
    """导入一份原件并核对。返回 Report。"""
    case_id, source_id, receipt = product.import_file(name, data)
    if case_id is None:
        report = Report()
        report.add("unverified", f"refused:{receipt}")
        return report
    pages = [MAX_PAGES]

    def kept(report, table):
        for items in product.kept_pages(case_id, source_id, table.member, pages):
            if items is None:
                report.add("unverified", "kept:page")
            else:
                compare_kept_cells(report, table, items)

    unread = {}
    report = reconcile(read_original(name, data, unread), unread, load_source(product.query, case_id, source_id, receipt), kept)
    answer = product.client.get(f"/api/v1/cases/{case_id}/sources/{source_id}/file")
    if answer.status_code != 200 or hashlib.sha256(answer.content).digest() != hashlib.sha256(data).digest():
        report.add("wrong", "original_changed")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, help="计数结果 JSON，不得已存在")
    parser.add_argument("--detail", type=Path, help="本机定位清单，不含原值，不得已存在，不得放在仓库内")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    for target in (args.output, args.detail):
        if target and target.exists():
            parser.error("输出文件已存在")
    if args.detail and args.detail.resolve().is_relative_to(root):
        parser.error("定位清单不得放在仓库内")
    files, seen = [], set()
    for path in args.paths:
        for item in sorted(path.rglob("*")) if path.is_dir() else [path]:
            if item.is_file() and item.suffix.lower() in SUFFIXES and not item.name.startswith("."):
                digest = hashlib.sha256(item.read_bytes()).digest()
                if digest not in seen:
                    seen.add(digest)
                    files.append(item)
    files.sort(key=lambda item: item.stat().st_size)
    with tempfile.TemporaryDirectory(prefix="funds-trace-reconcile-") as scratch:
        os.environ.update(FUND_DATA_DIR=str(Path(scratch) / "data"), MPLCONFIGDIR=scratch,
                          FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
        sys.path.insert(0, str(root))
        from fastapi.testclient import TestClient

        from app import db
        from app.main import app

        total = {name: Counter() for name in ("wrong", "review", "unverified", "info")}
        clean = 0
        with TestClient(app, raise_server_exceptions=False) as client:
            product = _Product(client, db.q_raw)
            for number, path in enumerate(files, 1):
                try:
                    report = check_file(product, path.name, path.read_bytes())
                except Exception as error:  # 单份失败不丢其余；只记类型，不记可能含原值的消息
                    report = Report()
                    report.add("unverified", f"tool_error:{type(error).__name__}")
                for name, counter in total.items():
                    counter.update(getattr(report, name))
                clean += not report.wrong
                members = {}
                if args.detail:
                    with args.detail.open("a", encoding="utf-8") as stream:
                        stream.writelines(json.dumps({
                            "file": number, "kind": kind, "code": code,
                            "member": members.setdefault(member, len(members) + 1), "row": row}) + "\n"
                            for kind, code, member, row in report.places)
                print(f"{number}/{len(files)} 不符 {dict(report.wrong)} 待看 {dict(report.review)} 未核 {dict(report.unverified)}", flush=True)
    result = {"files": len(files), "files_without_wrong": clean, **{name: dict(sorted(counter.items())) for name, counter in total.items()}}
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 1 if total["wrong"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
