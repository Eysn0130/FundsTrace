"""独立对账：重读原件，逐格核对产品导入后登记的每一笔。

核对部分（本文件除 ``_Product`` 外的全部代码）不引用 ``app``：原件由 csv、openpyxl、
xlrd 直接读取，列的用途、单位、币种、方向和时间按 docs/money-contract.md、
docs/automatic-import.md 写明的口径另行判断，金额用 Decimal 重算。产品只提供两样东西：
每条记录登记的成员、工作表和物理行号，以及它写入的值。

用法（只在隔离数据目录中导入，不连接业务库）::

    TMPDIR=<目录> python scripts/reconcile_import.py <文件或目录>... [--output 结果.json]

输出只有计数和原因码，不含文件名、户名、账号、金额或任何原值。``--detail`` 另写一份
本机定位清单（文件序号、成员序号、行号、字段、原因码），同样不含原值。隔离数据目录建在
``TMPDIR`` 下，结束时自动删除；进程被强行终止时须自行删除其中的 ``funds-trace-reconcile-*``。

每次资金规则改动合入前都要跑，改前改后各一遍，在同一批原件的只读副本上比较两份计数：

1. ``TMPDIR=<构建盘目录> python scripts/reconcile_import.py <语料目录> --output 改后.json --detail <仓库外>/改后.jsonl``；
2. ``wrong`` 任何一项都不得增加，本次要修的一项应减少；改动方向规则时 ``minus_*``、``book_*`` 会整批移动，
   须逐项说明，不能只看总数；``review`` 中 ``held:`` 增加说明有行不再计入，须逐项说明；
3. ``refused:``、``tool_error:`` 和 ``unverified`` 增加说明核到的变少，不能当作通过；
4. 需要定位时按 ``--detail`` 的文件序号（按大小排列）和物理行号在本机打开原件，不外传。

标志写了收付、金额却是负数的行单列：``minus_by_balance`` 余额证明了方向，``minus_by_table`` 由同表同账户
能证明的同类行一致推出，``minus_undecided`` 都不能。前两种登记方向不同为 ``minus_direction``；第三种计入为
``hold:minus_undecided``，整表付出行一律写负号的只列未核。标志和金额正常、余额却相反的为 ``balance_opposes_flag``。

以上两条和可用余额不佐证「标记」栏（``flag_unclear``），依据是 2026-12-23 的口径裁定；裁定写进
docs/automatic-import.md 之前，与其中「方向与余额链不符时方向不变」一条不一致，以裁定为准。

按冲正对不计入的两行，至少一行要写明冲正、撤销、退汇一类字样，或负号与同类行的写法相反（冲销），否则为
``pair_without_evidence``：两行都是正常收付时，流水号相同也不是冲正；退款、退货是真实收付；整列付出一律写负号的，
负号只是方向。依据同为 2026-12-23 的口径裁定。

两行都没有字样时，先付出、后按同额退回，余额回到原数，且流水号相同（短号须同日）的，也是冲正；对方相同、两分钟以内不够；
先收入后付出是到账后转出，不是冲正。同一时刻分不出先后的列为待看 ``pair_order_unclear``。八位以内的流水号会循环重复，
隔日成对报 ``pair_by_short_serial``；写明冲正、只隔一天的列为待看。对方写了且不同的不算冲正，先比账号，没写全的比户名。
同一时刻的先后靠邻行的余额判断，同额很多又缺行的账里可能判反。

摘要、备注一类栏多由往来人员自填，里面的字样只作线索（用户 2026-12-24 的口径）：状态、类型或标志栏的字样、负数、
先付后退且余额退回、九位以上的相同流水号（后两样须一进一出、对方不冲突），一样都没有的，报 ``pair_by_remark_only``；余额对得上但先收后付的列为待看
``pair_income_then_payment``。

同一本账在一张表里导出两遍时，本方卡号可以写得不同；本方账号、余额和流水号都写了且相同的，并成一笔是对的，
列为待看 ``merged_under_two_cards``。只认名为「账号」的栏。

同一本账里标志相同、金额相同的两行，余额先变动、后退回原值，且下一行从退回后的余额接上，后一行是失败或撤销后的冲回
（正数、负数都算；须流水号相同、两分钟以内或有冲正一类字样；中间夹有别的行时还须同一对方、余额逐行接得上）：两行都不计入，计入的报 ``hold:rebound``；被冲那一笔自己的变动
没有余额可证的、相隔较久又没有流水号和字样的、两行写了不同对方的，或整本账没有收付两向都接得上的（例如只导出付款），冲回行进 2+1，计入的报 ``hold:rebound_unproven``。同一时刻的几笔换个先后就都
符合标志的，只是原件没有按先后排，不算冲回。两笔同额付出之间恰好漏了一笔两倍金额的收入时，余额与冲回完全一样，分不开。

同一张表、同一账户、同一币种为一本账。整本账按时间先后排列，余额变动绝大多数与标志相反的列为待看
``book_reversed``，并按类核对：``asset`` 是账单标题写明或取款、消费、低息结息能证明的存款账，与标志相同的不到五十分之一，整本以余额为准，
登记仍照标志的每行报 ``book_direction``；``liability`` 是余额为欠款的信用卡、贷款，照标志；``unclear`` 凭摘要
分不清，计入的每行报 ``hold:book_unclear``；``mixed`` 与标志相同的变动不止五十分之一，照标志。

余额只在次序说得通时作证。原件时间写错、同额多笔又含负数的小账，仍可能定错负数行的方向，遇到时先核原件时间；
原件缺行时 ``balance_opposes_flag`` 会偏多，整本相反的账也可能只剩 ``balance_break``。

退出码：0 没有不符且每份都导入并核对过；1 有不符；3 没有不符，但有文件读不了、被拒收或没有文件可核。
``files_fully_checked`` 只计既无不符也无未核的文件。

三种结论分开计数，未核不算通过：

- 不符（wrong）：原件写得明确，产品写入的值与之不同；金额、方向、本方账号都写明却没有计入（``dropped:处置:原因码``）；
  本方和对方登记成同一账号，收付各算一次（``both_ends_same_account``）；或原件自相矛盾、无法认定，产品却计入。
- 待看（review）：只读得清一部分、或整行与已计入的完全相同，产品没有计入的行（``held:处置:原因码``），原件自身对不上（余额断开、
  表尾合计），或线索不足以断定是产品读错。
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
import warnings
import zipfile
from bisect import bisect
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from itertools import zip_longest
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
BROKEN = object()  # 读取库读不出的格（如超出日期范围的序号），原值不可得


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
                rows[number] = [EMPTY if cell.value is None else Cell(_plain(cell.value), BROKEN) if cell.data_type == "e" else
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
    """成员名的本来写法，只用于核对文件名里的账号；登记的路径沿用压缩包里的原始写法。"""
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
                        path = info.orig_filename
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
                        yield from read_original(_zip_name(info).rsplit("/", 1)[-1], payload, unread, inner, depth + 1)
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
_IN = {"贷", "进", "收", "入", "收入", "转入", "存入", "存", "汇入", "贷方", "C", "CR", "CREDIT", "IN", "+", "进账", "来账", "收款", "贷记"}
_OUT = {"借", "出", "付", "支", "支出", "转出", "支取", "取", "汇出", "借方", "D", "DR", "DEBIT", "OUT", "-", "出账", "往账", "付款", "借记"}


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
    role: str                    # amount in out balance unit currency direction date time own peer payer payee status note
    #                              excluded 写明是别的用途；other 认不出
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
        if re.search(r"手续费|费用", qualifier):
            return Heading("excluded")
        if re.search(r"原币|结算|清算", qualifier):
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
            return Heading("excluded")
        if peer or re.search(r"可用|授信|额度|冻结|透支|限额|理财|日均|积数", qualifier):
            return Heading("excluded")
        return Heading("balance", "balance", units)
    if re.search(r"手续费|费用|费率|利率|利息|税|汇率|牌价|折算|折合|折扣|额度|限额|冻结|应还|还款|积分|笔数|原币|原始|退款|优惠|订单|清算金额|结算金额", qualifier) \
            and not re.search(r"(账号|卡号|账户|日期|时间|状态)$", base):
        return Heading("excluded")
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
    if re.search(r"状态$|是否成功|(交易|处理|受理)结果|成功标志", base):
        return Heading("excluded" if re.search(r"账户|账号|卡|客户|证件|核查|签约|冻结", base) else "status")
    if re.fullmatch(r"(交易)?(摘要|类型)(说明|描述)?|业务(类型|摘要)|(交易)?备注|附言|用途", base):
        return Heading("note")
    if re.search(r"收付|借贷|收支|进出|资金流向|借方贷方", base) and re.search(r"标志|标识|标记|方向|类型|流向|标示|^借贷$|^收付$|^收支$|^借/贷$|^收/支$|^收/付$", base) or base in {"借贷", "收支", "收付", "收/付", "收/支", "借/贷"}:
        return Heading("direction")
    if re.fullmatch(r"(交易|发生|本方交易)(日期时间|时间日期|日期|时间|日|时刻)|日期|时间|TXN_?(DATE|TIME)|TRX_?(DATE|TIME)", base, re.I):
        return Heading("time" if re.search(r"时间$|时刻$|TIME$", base, re.I) and "日期" not in base else "date", "txn")
    if re.fullmatch(r"(入账|记账|会计|受理|处理|过账)(日期时间|时间|日期|日)", base):
        return Heading("time" if base.endswith("时间") and "日期" not in base else "date", "book")
    if re.search(r"开户|开卡|销户|打印|查询|起始|截止|出生|反馈|到期", base) and re.search(r"(日期|时间|日)$", base):
        return Heading("excluded")
    if re.search(r"证件|绑定|关联", base) or re.search(r"(账号|卡号|账户)(名称|类型|状态)$", base):
        return Heading("excluded")
    if re.search(r"(账号|卡号|账户|账卡号|账号卡号|卡号账号)$", base) and not re.search(r"名称|类型|客户号|序号|子账|内部|外部|原|虚拟|商户", base):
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

_MARK = re.compile(r"流水号|凭证号|交易编号|参考号|订单号|日志号|传票号")
_LIMIT = re.compile(r"(司法|资金|账户|撤销|解除|预授权)*(冻结|解冻|止付|解除止付|圈存)|预授权撤销")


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
    minus: str = ""                              # 标志写了收付、金额却是负数：标志写的方向
    settled: str = ""                            # minus 行的方向依据：balance 余额证明，table 同表推出，"" 定不了
    limit: bool = False                          # 摘要或类型写的是冻结、止付一类额度变动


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
    misused: set = field(default_factory=set)    # 产品把写明是别的用途的列当作该字段
    contradiction: str = ""
    excused: set = field(default_factory=set)    # 整本账付出行一律写负号、余额又证明不了的付出行
    unclear_flag: str = ""                       # 收付只写在「标记」一类栏里，又没有账面余额佐证
    _settled: dict | None = None
    siblings: list = field(default_factory=list)         # 同一张表的全部表区
    reversed_books: list = field(default_factory=list)   # 整本账余额与标志相反：[(首行, 行数, asset/liability/unclear/mixed)]
    turned: dict = field(default_factory=dict)           # 其中除 mixed 外的各行：{行号: (类别, 余额证明的方向或 None)}
    signs: dict = field(default_factory=dict)            # _signs 的缓存
    beside: dict = field(default_factory=dict)           # 各行的上一行、下一行，用到时才建
    rebounds: dict = field(default_factory=dict)         # 冲回行：{行号: 被冲的行}，见 _given_back
    returned: dict = field(default_factory=dict)         # 冲回行与被冲行：{行号: rebound 或 rebound_unproven}
    opposed: set = field(default_factory=set)    # 标志和金额正常、余额却证明方向相反的行
    registered_only: bool = False                # 表头行只由产品登记，本工具没有认出
    previous: Region | None = None               # 上一表区；两表头之间不是交易的行是本表区的表前说明
    _notes: tuple | None = None
    _stated: str | None = None

    def __post_init__(self):
        self.heads = [classify(name) for name in self.names]
        self._pair_split()
        rows = [self.table.rows[number] for number in self.numbers()]
        self._name_by_values(rows)
        self._borrow()
        dates = [index for index, head in enumerate(self.heads) if head.role in {"date", "time"}]
        self.order = {index: day_order([row[index] for row in rows if index < len(row)]) for index in dates}
        self._check_unit(rows)

    def numbers(self):
        return [number for number in range(self.first, self.last + 1) if number in self.table.rows]

    def columns(self, role, *scopes):
        return [index for index, head in enumerate(self.heads) if head.role == role and (not scopes or head.scope in scopes)]

    def _pair_split(self):
        """「入账金额」只与「出账金额」成对、没有单独的交易金额或入账币种时，是收支分列的收入侧。"""
        bases = [re.sub(r"\(.*?\)", "", squash(name)) for name in self.names]
        if "出账金额" in bases and not self.columns("amount", "txn", "either") and not self.columns("currency", "post"):
            for index in self.columns("amount", "post"):
                if bases[index] == "入账金额":
                    self.heads[index] = Heading("in", "txn", self.heads[index].units)

    def notes(self):
        """表前说明：表头以上、上一表区以来，不是交易行的各行。"""
        if self._notes is None:
            found = []
            for number in range(self.previous.first if self.previous else 1, self.header):
                if row := self.table.rows.get(number):
                    out = self.previous.read(number) if self.previous else None
                    if not (out and out.moment and (out.hold or out.amount is not None)):
                        found.append([cell.text for cell in row])
            self._notes = tuple(found)
        return self._notes

    def named_account(self):
        """表前说明里写明的账号和户名：{"账号": …, "户名": …}，不含页码、日期等尾巴。"""
        found = {}
        for row in self.notes():
            texts = [squash(_apart(text)) for text in row]
            for index, text in enumerate(texts):
                labels = r"(?<!对方)(?<!对手)(账户名称|账号|卡号|账户|户名|客户姓名)(?::|$)"
                for match in re.finditer(labels + f"(.*?)(?={labels}|$)", text):
                    value = match.group(2) or next((later for later in texts[index + 1:] if later), "")
                    if match.group(1) in {"账号", "卡号", "账户"}:
                        if number := re.match(r"[0-9A-Z*-]{4,}", value.upper()):
                            found.setdefault("账号", number.group())
                    elif name := re.split(r"第?\d|共\d|打印|币种|账号|卡号|账户|开户|日期|[,;|]", value)[0]:
                        found.setdefault("户名", name)
        return found

    def titles(self):
        """说得出账户种类的文字：工作表名、表前的账单标题、账户类型一类标签的值，以及账单日一类标签本身。
        普通列名和整句说明不算。"""
        yield squash(self.table.sheet)
        for row in self.notes():
            texts = [squash(text) for text in row]
            alone = "|账户" if sum(map(bool, texts)) == 1 else ""     # 后面还有值的「某某账户」是标签，不是标题
            for index, text in enumerate(texts):
                if match := re.match(r"(?:账户类型|账户种类|账户性质|卡种|卡类型|产品|产品名称|产品类型|业务种类)(?::|$)(.*)", text):
                    yield match.group(1) or next((later for later in texts[index + 1:] if later), "")
                elif match := re.match(r"(?:账单日|(?:本期|最低)?应还(?:款额|金额|款)?|(?:到期)?还款日)(?=:|$)", text):
                    yield match.group()
                elif any(re.fullmatch(rf"[^:,。;!]{{0,40}}(?:账单|明细|流水|清单|记录|详单|分户账{alone})(?:查询)?(?:表|单)?(?:\(.*\))?", part)
                         for part in (text, re.sub(r"[(:]?(?:\d{4}[年/.-]|第\d+页|共\d+页|\d+/\d+|币种|打印).*$", "", text))):
                    yield text

    def states_account(self, account):
        """本方账号整号写在表前说明、文件名或工作表名里。"""
        whole = re.compile(r"(?<![0-9A-Z])" + re.escape(account_text(account)) + r"(?![0-9A-Z])")
        texts, region = self.table.context.split("\n"), self
        while region:   # 每页重印表头时，账号只写在首页
            texts += [text for row in region.notes() for text in row]
            region = region.previous
        return any(whole.search(account_text(_apart(text))) for text in texts)

    def cancels(self, number, remarks=True):
        """这一行自己写明是冲正、撤销、退汇一类，或金额的负号不是写法而是冲销。退款、退货是真实收付，不算；否定写法不算。"""
        row, out = self.table.rows[number], self.read(number)
        return bool(out.amount and self._reversed_sign(row, out)) or number in self.rebounds or self.says_cancelled(number, remarks)

    def says_cancelled(self, number, remarks=True):
        """这一行有冲正、撤销、退汇一类字样。``remarks`` 为假时只认状态、类型、标志一类栏，不认往来人员可以自己填写的。"""
        row = self.table.rows[number]
        for index, name in enumerate(map(_folded, self.names)):
            text = _folded(row[index].text) if index < len(row) else ""
            if not remarks and self.heads[index].role != "status" and (not re.search(r"状态|类型|种类|标[志记识]|冲正|冲销|冲账|撤销|抹账|退汇|^交易名称$", name)
                                or re.search(r"摘要|备注|附言|附注|用途", name)):
                continue
            named = re.search(r"冲正|冲销|冲账|撤销|抹账|退汇", name)
            if named and re.fullmatch(r"是|Y|YES|TRUE|1|已.*|成功", text, re.I):
                return True
            if (named or self.heads[index].role in {"note", "status"}
                    or re.search(r"摘要|说明|备注|附言|附注|用途|类型|种类|名称|方式|描述|状态|标[志记识]", name) and not re.search(r"对方|对手|户名|客户|公司|商户", name)) \
                    and _CANCELS.search(_NOT_CANCELS.sub(" ", text)):
                return True
        return False

    def _reversed_sign(self, row, out):
        """负号与同表同列的写法相反。整列付出都写负号的，负号只是方向。"""
        if not (out.minus or out.signed is not None and out.signed < 0):
            return False
        for index in self.columns("in") + self.columns("out") + self.columns("amount"):
            if index >= len(row) or not _negative(row[index]):
                continue
            side = out.minus or ("split" if index in self.columns("in") + self.columns("out") else "")
            if not side:
                return bool(self.columns("direction"))      # 没有标志栏的单列，正负号就是方向
            plus, minus = self._signs(index)[side]
            return minus <= plus      # 与多数行反号才是冲销；正负各半的也算
        return False

    def _signs(self, index):
        """金额列里正数、负数各几行：{"split" 或标志的方向: [正, 负]}。"""
        if index not in self.signs:
            counts = self.signs[index] = defaultdict(lambda: [0, 0])
            split = index in self.columns("in") + self.columns("out")
            for number in self.numbers():
                row = self.table.rows[number]
                if index >= len(row) or not row[index].text.strip() or is_total(row) or not _sign(row[index]):     # 另一栏填的 0.00 不算
                    continue
                out = None if split else self._read_row(number)
                counts["split" if split else out.minus or out.direction][_negative(row[index])] += 1
        return self.signs[index]

    def stated_currency(self):
        """表前写明的外币；没有写或写的是人民币为 ""。"""
        if self._stated is None:
            self._stated = self._find_stated_currency()
        return self._stated

    def _find_stated_currency(self):
        for row in self.notes():
            texts = [squash(text) for text in row]
            for index, text in enumerate(texts):
                if text.startswith("单位名称"):
                    continue
                if match := re.match(r"(?:本对账单|账户|交易|记账|结算)?(?:币种|币别|货币|金额单位|单位|currency)(?:\(currency\))?(?:名称|代码|类型)?(?:为|:|\(|(?=美元|欧元|港|英镑|日元)|$)(.*)", text, re.I):
                    value = match.group(1).strip(")") or next((later for later in texts[index + 1:] if later), "")
                elif not self.columns("currency") and (match := re.search(r"(美元|欧元|英镑|港币|港元|日元)(?=账户|活期|定期|现汇|现钞|对账|交易|明细|流水)", text)):
                    value = match.group(1)
                else:
                    continue
                if (code := currency_of(value)) and code != "CNY":
                    return code
        return ""

    def total(self, number):
        """合计行。时间、账号、金额俱全，又有对方或编号的行是一笔交易，不因摘要写「合计」而不算。"""
        row = self.table.rows[number]
        if not is_total(row):
            return False
        marks = self.columns("peer") + self.columns("payee") + [
            index for index, name in enumerate(self.names) if _MARK.search(squash(name))]
        out = self.read(number)
        own = out.own or out.payer or marks and not self.columns("own") + self.columns("payer")
        return not (out.moment and out.amount is not None and own and (
            not marks or any(index < len(row) and row[index].text.strip() for index in marks)))

    def _name_by_values(self, rows):
        """标题没有写明用途的收付标志，按整列取值认定；「单位」列须整列都是单位词。"""
        for index, head in enumerate(self.heads):
            values = [squash(row[index].text).upper() for row in rows if index < len(row) and row[index].text.strip()]
            if head.role == "unit" and (not values or not all(unit_of(value) for value in values)):
                self.heads[index] = Heading("other")
            elif head.role in {"other", "note"} and values and set(values) <= _IN | _OUT and not self.columns("direction") \
                    and re.search(r"标[志记识]|方向|类型", squash(self.names[index])):
                self.heads[index] = Heading("direction")
                # 标题只写「标记」的栏没有账面余额佐证时不认定是收付方向；只有可用余额的按裁定不得计入
                if re.fullmatch(r"标[志记识]", squash(self.names[index])) and not self.columns("balance"):
                    self.unclear_flag = "hold" if any(
                        "可用" in squash(name) and "余额" in squash(name) for name in self.names) else "unknown"

    def _borrow(self):
        """认不出必需的列时借用产品登记的位置。借用的列只核取值和换算，不核用途。"""
        roles = {"amount": ("amount", "txn"), "income": ("in", "txn"), "expense": ("out", "txn"), "trade_time": ("date", "txn"),
                 "direction": ("direction", ""), "currency": ("currency", "txn"), "balance": ("balance", "balance"),
                 "self_account": ("own", ""), "counter_account": ("peer", ""),
                 "payer_account": ("payer", ""), "payee_account": ("payee", "")}
        money = self.columns("amount") or self.columns("in") or self.columns("out")
        for name, (role, scope) in roles.items():
            index = self.registered.get(name)
            if index is None or index >= len(self.heads):
                continue
            head = self.heads[index]
            if head.role != "other":
                same = next(group for group in ({"amount", "in", "out"}, {"date", "time"}, {"own", "peer", "payer", "payee"}, {role}) if role in group)
                if head.role not in same or head.scope == "peer" or role == "currency" and head.scope == "balance":
                    self.misused.add(name)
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
        """该口径的币种格 -> (代码集合, 是否有认不出的格, 是否明确写了币种；只写 ¥ 不算明确)。"""
        codes, odd, clear = set(), False, False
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
                clear = clear or squash(row[column].text) != "¥"
        return codes, odd, clear

    def _read_status(self, row, out):
        for index in self.columns("status"):
            text = squash(row[index].text).upper() if index < len(row) else ""
            asked = "是否" in self.names[index]
            if not text:
                continue
            if _LIMIT.fullmatch(text):
                out.limit = True
                continue
            text = re.sub(r"未(撤销|取消|关闭|作废)|(撤销|取消|关闭)(失败|不成功|未成功)", "未变", text)
            if re.search(r"失败|不成功|未成功|未支付|未付款|作废|撤销|取消|关闭|拒绝", text) or asked and text in {"否", "N"}:
                out.hold = out.hold or "status_failed"
            elif re.search(r"受理|提交", text) or not (
                    re.search(r"成功|已入账|已记账|已过账|完成|正常|已到账|已存入零钱|已收钱|已退款|已全额退款", text)
                    or text in {"1", "01"} or asked and text in {"是", "Y"}):
                out.unknown["status"] = "word"
        for index in self.columns("note"):
            if index < len(row) and _LIMIT.fullmatch(squash(row[index].text)):
                out.limit = True

    def read(self, number):
        """读一行。标志写了收付而金额是负数的，方向先看本行余额，再看同表同账户能证明的同类行。"""
        out = self._read_row(number)
        settled = self._settle()
        if number in self.turned and not out.hold:
            kind, side = self.turned[number]
            if kind == "unclear":
                out.hold, out.direction = "book_unclear", None
            elif kind == "asset" and (side or out.direction):    # 整本以余额为准：能逐笔证明的照余额，其余照标志反读
                out.direction = side or {"in": "out", "out": "in"}[out.direction]
                out.settled = "book"
                out.unknown.pop("direction", None)
                return out
        if number in self.returned and not out.hold:
            out.hold = self.returned[number]
            return out
        if out.minus and not out.hold:
            direction, out.settled = settled.get(number, (None, ""))
            if direction:
                out.direction = direction
                del out.unknown["direction"]
            elif number not in self.excused:
                out.hold = "minus_undecided"
        return out

    def _settle(self):
        """只凭原件的余额，给整张表的 minus 行定方向：{行号: (方向, balance 或 table)}；另记余额与标志相反的行和账。
        范围是整张表，每页重印表头不另起一本账；没有本方账号栏的，表前写了另一个账号或户名才分开。"""
        if self._settled is not None:
            return self._settled
        settled, books, minus, owner, blocks, part = {}, defaultdict(list), {}, {}, [{}], 0
        for area in self.siblings:
            area._settled = settled
            named = area.named_account()
            fits = [index for index, block in enumerate(blocks) if all(_same_name(block.get(label, value), value) for label, value in named.items())]
            if named and part not in fits:      # 同一标签写了另一个账号或户名；页脚、小计、页码和少写的标签不算
                part = fits[-1] if fits else len(blocks)
                blocks += [] if fits else [{}]
            blocks[part].update({label: value for label, value in named.items() if "*" not in value or label not in blocks[part]})
            for number in area.numbers():
                if is_total(self.table.rows[number]):
                    continue
                out = area._read_row(number)
                own = tuple(account_text(cell.text) for cell in out.own) or (part,)
                usable = out.amount and out.balance is not None and not out.hold and "status" not in out.unknown and not out.limit
                books[own, out.currency].append(_Entry(number, out.amount, out.balance, out.direction, out.minus, usable, out.moment))
                owner[number] = area
                if out.minus:
                    minus[number] = own, out.currency, out.minus
        for book in books.values():
            for number, side in _read_book(book, owner).items():
                settled[number] = side, "balance"
        proved = defaultdict(set)
        for number, (side, _basis) in settled.items():
            proved[minus[number]].add(side)
        for number, kind in minus.items():
            if number not in settled and len(proved[kind]) == 1:
                settled[number] = next(iter(proved[kind])), "table"
        plain = {key for key, book in books.items() if any(row.direction == "out" for row in book)}
        for number, (own, currency, flag) in minus.items():
            if flag == "out" and (own, currency) not in plain:
                owner[number].excused.add(number)
        return settled

    def _read_row(self, number):
        row = self.table.rows[number]
        out = Reading()
        self._read_amount(row, out)
        self._read_moment(row, out)
        for role in ("own", "peer", "payer", "payee"):
            setattr(out, role, tuple(row[index] for index in self.columns(role) if index < len(row) and row[index].text.strip()))
        self._read_status(row, out)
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
            elif peer and (self.columns("currency", "post") or not txn and not split):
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
                    plus, minus = map(sum, zip(*(self._signs(index)["split"] for index in self.columns(side))))
                    out.direction = side if values[0][0] > 0 and plus >= minus else None    # 多数写负的列里夹一行正数，是冲销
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
        if len(signed.as_tuple().digits) > 26:
            out.unknown["amount"] = "digits"
            return
        if signed != signed.quantize(CENT):
            out.hold = "precision"
            return
        out.signed, out.amount = signed, abs(signed).quantize(CENT)
        named = set().union(*(item for _value, item in values))
        codes, odd, clear = self._currency(row, scope)
        columns = post if scope == "post" else txn or self.columns("in") + self.columns("out")
        stated = self.stated_currency()
        if odd:
            out.unknown["currency"] = "word"
        elif len(codes | named) > 1:
            out.hold = "currency_conflict"
            return
        elif scope == "post" and not codes | named and stated:
            out.currency = stated            # 入账金额没有自己的币种栏时按表前写明的账户币种，不沿用交易币种
        else:
            out.currency = next(iter(codes | named), "CNY")
            if stated and out.currency == "CNY" and not (scope == "post" and codes | named):
                out.hold = "currency_stated_above"
                return
            if not clear and not named and any(foreign_format(row[index].fmt) for index in columns if index < len(row) and row[index].text.strip()):
                out.hold = "currency_format"
                return
        self._read_direction(row, out)
        self._read_balance(row, out)

    def _flags(self, row):
        """收付标志各栏 -> {"in"/"out"/None}；都为空时为空集。"""
        words = {squash(row[index].text).upper() for index in self.columns("direction") if index < len(row)} - {""}
        sides = set()
        for word in words:
            parts = [part for part in re.split(r"[()\-:]", word) if part] or [word]
            read = ["in" if part in _IN else "out" if part in _OUT else None for part in parts]
            sides.add(None if set(read) >= {"in", "out"} else read[0])   # 括号注释与主词矛盾的不读
        return sides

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
            if self.unclear_flag:
                out.direction = None
                if self.unclear_flag == "hold":
                    out.hold = "flag_unclear"
                out.unknown["direction"] = "flag_unclear"
            elif sign < 0:
                out.minus, out.direction = out.direction, None
                out.unknown["direction"] = "minus_undecided"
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
        if scope == "book" and any(head.role == "other" and re.search(r"交易.*(日|时)", squash(name)) for head, name in zip(self.heads, self.names)):
            out.unknown["time"] = "other_column"   # 另有一栏像交易时间而认不出，不能拿记账日期代替
            return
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


_CANCELS = re.compile(r"冲正|冲销|冲账|抹账|退汇|撤销|反交易|红字|reversal|cancel", re.I)
_NOT_CANCELS = re.compile(r"(未|非|不|无|没有?|尚未|未经|未被|不可|无法|不能)(冲正|冲销|冲账|抹账|退汇|撤销)"
                          r"|撤销[-—:(]?(预约|委托|账户|挂失|授权|止付|圈存|冻结|签约|绑定|申请|登记)|预授权撤销")


def _folded(text):
    return squash(text).translate(str.maketrans("沖銷帳帐匯撤無", "冲销账账汇撤无"))


def _sign(cell):
    try:
        value = (read_money(cell) or [0])[0]
        return (value > 0) - (value < 0)
    except (ValueError, InvalidOperation, TypeError):
        return 1


def _negative(cell):
    return _sign(cell) < 0


def _apart(text):
    """账号后隔着空格写的日期、页码、币种不并进账号。"""
    return re.sub(r"(?i)(?<=[0-9a-z*])\s+(?=(?:19|20)\d{2}[-/.年]|\d{1,3}/\d|page|[a-z]{3}(?![0-9a-z]|\s+\d))", "|", text)


def _same_name(first, second):
    """两处写的账号或户名是否说得通是同一个；遮掩的位数不作比较。"""
    if first == second or "*" not in first + second:
        return first == second
    return any(re.fullmatch(re.sub(r"(?:\\\*)+", ".+", re.escape(mask)), whole) for mask, whole in ((first, second), (second, first)))


@dataclass(frozen=True)
class _Entry:
    number: int
    amount: Decimal | None
    balance: Decimal | None
    direction: str | None
    minus: str
    usable: bool
    moment: Moment | None

    def clock(self):
        hour, minute, second, fraction = self.moment.clock or (0, 0, 0, 0)
        return self.moment.day, hour, minute, second or 0, fraction


def _read_book(book, owner):
    """给一本账排次序，再用余额变动核标志。按时间先后，同一时刻正排倒排各试一遍；此外也试原件顺序和
    倒序，只在闭合更多时采用。返回余额证明了方向的 minus 行；标志正常而余额相反的个别行记入 opposed，
    整本相反的记入 reversed_books。"""
    known = {"in": 1, "out": -1}
    orders = [book, book[::-1]]
    orders += [sorted((row for row in order if row.moment), key=_Entry.clock) for order in orders]
    tried = []
    for index, order in enumerate(orders):
        moves = {b.number: (b, b.balance - a.balance) for a, b in zip(order, order[1:]) if a.usable and b.usable}
        same, against = (sum(row.direction in known and moved == sign * row.amount * known[row.direction] for row, moved in moves.values())
                         for sign in (1, -1))
        tried.append((max(same, against), same - against, index > 1, moves, same))
    moves_of = [item[3] for item in tried]
    plausible, clocks = [], [row.clock() for row in book if row.moment]
    dated = not any(row.usable and not row.moment for row in book)
    if dated and len(set(clocks)) > 1 and clocks in (sorted(clocks), sorted(clocks)[::-1]):
        tried = [tried[clocks != sorted(clocks)], *tried[2:]]     # 时间已写明顺排或倒排，不再试相反的次序
    if dated and len(set(clocks)) == len(clocks) and max(item[4] for item in tried[:-2]) <= max(item[4] for item in tried[-2:]):
        tried = tried[-2:]      # 时间互不相同，先后就是确定的；原件次序与时间对不上、又更说得通时才另看原件次序
    elif (same := max(item[4] for item in tried)) and same >= max(item[0] for item in tried) - 1:
        # 同额的几笔倒过来读，每行都正好与标志相反，还会多出一处符合；有一种排法说得通就是正常账
        plausible, tried = tried, [item for item in tried if item[1] > 0] or tried
    bare = not max(item[0] for item in tried)
    if bare:   # 没有标志正常的行可以对照：只看变动的大小与金额是否相符
        tried = [(sum(abs(moved) == row.amount for row, moved in moves.values()), 1, by_time, moves, 0) for _top, _lean, by_time, moves, _same in tried]
    top = max(item[0] for item in tried)
    best = [item for item in tried if item[0] == top]
    best = [item for item in best if item[2]] or best
    leans = {(item[1] > 0) - (item[1] < 0) for item in best}
    if not top or leans not in ({1}, {-1}):
        return {}   # 看不出账是顺排还是倒排，余额不作证
    found = {}
    for number, (row, moved) in best[0][3].items():
        sides = {item[3][number][1] if number in item[3] else None for item in best}
        # 另一种排法也说得通、却给出相反方向的，不作证
        other = any(number in item[3] and item[3][number][1] == -moved and item[4] >= top - 1 for item in plausible)
        if abs(moved) == row.amount and sides == {moved} and not other:
            found[number] = "in" if moved > 0 else "out", row
    if leans == {-1}:
        alone = max(item[4] for item in best) * 50 <= top      # 一千多处相反里夹一两处相同，是同额的巧合
        # 几乎没有相同时，十处相反且占一半即可：其余多是同一时刻的几笔排不出先后
        flagged = sum(row.direction in known for row, _moved in best[0][3].values())     # 负数行的标志不算数
        named = alone and _named_kinds(owner) == {"liability"}      # 标题写明是欠款账的，一处就够
        if top * 5 >= flagged * 4 and (top >= 2 or named) or alone and top >= 10 and top * 2 >= flagged:
            first = min(row.number for row in book)
            turned = {number: (side, row) for number, (side, row) in found.items() if row.direction != side}     # 与标志相同的几处是巧合或退回，摘要不作证
            kind = "mixed" if not alone else _kind_of_book(turned, owner)
            owner[first].reversed_books.append((first, len(book), kind))
            if kind != "mixed":
                for row in book:
                    owner[row.number].turned[row.number] = kind, found[row.number][0] if row.number in found else None
            if kind == "liability":     # 欠款减少是收入
                return {number: "out" if side == "in" else "in" for number, (side, row) in found.items() if row.minus}
        return {}
    if bare and "liability" in _named_kinds(owner):   # 标题写明是欠款账：摘要也佐证余额是欠款才作证
        votes = _votes(found, owner)
        if votes["liability"] <= 10 * votes["asset"]:
            return {}
        for row in book:
            owner[row.number].turned[row.number] = "liability", None
        return {number: "out" if side == "in" else "in" for number, (side, row) in found.items() if row.minus}
    given = [_given_back(order, found, owner) for index, order in enumerate(orders) if any(item[3] is moves_of[index] for item in best)]
    for number, (side, row) in found.items():
        if number in given[0] and all(other.get(number) == given[0][number] for other in given):
            first, why = given[0][number]
            owner[number].returned[number] = why
            if why == "rebound":
                owner[number].rebounds[number] = first
                owner[first].returned[first] = why
        elif row.direction in known and row.direction != side:
            owner[number].opposed.add(number)
    return {number: side for number, (side, row) in found.items() if row.minus}


def _only_shuffled(order, place, wrote):
    """同一时刻的几笔换个先后就都符合标志，只是原件没有按先后排，没有冲回。每笔是从变动前余额到变动后余额的一步，
    这几步能首尾相接走完，且接得上前一行和后一行。"""
    clock = lambda row: row.moment and row.clock()
    if not (moment := clock(order[place])):
        return False
    start = end = place
    while start and clock(order[start - 1]) == moment:
        start -= 1
    while end + 1 < len(order) and clock(order[end + 1]) == moment:
        end += 1
    group = order[start:end + 1]
    if len(group) < 2 or not all(row.usable and wrote(row) for row in group):
        return False
    came = lambda row: row.balance - (row.amount if wrote(row) == "in" else -row.amount)

    def beside(index, step, value):     # 前后也是同一时刻的几笔时，其中任一笔都可能相接；接不上可比的行为 None
        found, near = set(), index
        while 0 <= near < len(order) and (near == index or clock(order[near]) and clock(order[near]) == clock(order[index])):
            if not order[near].usable or not wrote(order[near]):
                return None
            found.add(value(order[near]))
            near += step
        return found or None
    first, last = beside(start - 1, -1, lambda row: row.balance), beside(end + 1, 1, came)
    lean, linked = Counter(), {came(group[0])}
    for row in group:
        lean[came(row)] += 1
        lean[row.balance] -= 1
    while more := {value for row in group for value in (came(row), row.balance) if {came(row), row.balance} & linked} - linked:
        linked |= more
    if not all(row.balance in linked for row in group) or any(abs(count) > 1 for count in lean.values()):
        return False
    begins, stops = ([value for value, count in lean.items() if count == sign] for sign in (1, -1))
    if not begins:      # 走一圈回到原处
        return bool((linked if first is None else first) & (linked if last is None else last) & linked)
    return len(begins) == 1 and (first is None or begins[0] in first) and (last is None or stops[0] in last)


def _given_back(order, found, owner):
    """失败或撤销后的冲回：标志与被冲的那笔相同，余额却按同额退了回去。{冲回行: (被冲行, 去向)}。
    被冲的是紧挨的上一笔，或五十行内同额同对方的一笔；下一行须从退回后的余额接上，近旁没有同额的反向收付。
    紧挨着的也可能是中间漏了一笔两倍金额的收入，所以都须同一可靠流水号、相隔不超过两分钟或有冲正一类字样。不满足的，上一笔自己的变动没有余额可证的，
    整本账没有收付两向都接得上的，为 rebound_unproven：不能认定，也不能计入。"""
    wrote, back = (lambda row: row.direction or row.minus), {}
    whole = {side for side, row in found.values() if wrote(row) == side} >= {"in", "out"}      # 只导出付款的账，中间缺了收入，不能认定

    def near_by(first, row, ends):
        apart = _seconds_apart(first, row)
        return _same_serial(*ends) or apart is not None and abs(apart) <= 120 or any(area.says_cancelled(number) for number, area in ends)

    for place, row in enumerate(order):
        flag = wrote(row)
        if not flag or found.get(row.number, (flag,))[0] == flag:
            continue
        near = order[max(place - 2, 0):place] + order[place + 1:place + 3]
        after = next((later for later in order[place + 1:place + 2] if later.usable), None)
        if any(other.amount == row.amount and wrote(other) not in {None, flag} for other in near) or after and after.number not in found:
            continue
        first = order[place - 1]
        if _only_shuffled(order, place, wrote):
            continue
        if first.amount == row.amount and wrote(first) == flag:
            if found.get(first.number, ("",))[0] == flag:
                back[row.number] = first.number, "rebound" if whole and _same_party(*(ends := [(each.number, owner[each.number]) for each in (first, row)])) is not False and near_by(first, row, ends) else "rebound_unproven"
            elif first.number not in found:
                back[row.number] = first.number, "rebound_unproven"
            continue
        for start in range(place - 1, max(place - 50, 0) - 1, -1):
            first = order[start]
            if first.amount == row.amount and wrote(first) == flag and found.get(first.number, ("",))[0] == flag \
                    and _same_party(*(ends := [(each.number, owner[each.number]) for each in (first, row)])):
                if whole and all(mid.number in found for mid in order[start + 1:place]) and near_by(first, row, ends):
                    back[row.number] = first.number, "rebound"
                    break
                back.setdefault(row.number, (first.number, "rebound_unproven"))      # 再往前找有没有认得准的
    return back


def _named_kinds(owner):
    """账单标题、工作表名和账户类型写明的账类。"""
    said = set()
    for area in {id(area): area for area in owner.values()}.values():
        for text in area.titles():
            said |= {"liability"} if re.search(r"信用卡|贷记卡|贷款|账单日|应还|还款日", text) else set()
            said |= {"asset"} if re.search(r"借记卡|储蓄|活期|存款", text) else set()
    return said


def _votes(moves, owner):
    """摘要的票数。取款、消费、手续费使存款减少、使欠款增加。代发、工资、存款既可能是收入也可能是付出，不作证。
    结息使余额增加、折合年息不到百分之一的是存款，贷款没有这样低的利率。"""
    votes, interest, retail, repaid = Counter(), {}, False, False
    for number, (side, entry) in sorted(moves.items(), key=lambda item: item[1][1].clock() if item[1][1].moment else ()):
        area = owner[number]
        row = area.table.rows[number]
        text = "|".join(squash(row[index].text) for index, name in enumerate(area.names)
                       if index < len(row) and (area.heads[index].role == "note" or re.search(r"摘要|说明|备注|附言|交易(类型|种类)", name)))
        if "结息" in text and side == "in" and entry.moment and entry.balance > 0:
            interest[entry.moment.day] = entry.amount / entry.balance
        elif re.search(r"取款|取现|消费(?!贷)|零售交易|手续费|年费", text) and not re.search(r"退|冲(正|销|账|回|抵|减|还)|撤销|还款|贷款|放款|收回|归还|偿还|返(还|现|利|回|款)|减免|抵扣|(消费|零售交易)(款|资金)?(入账|结算|清算|收款|收入)", text):
            votes["asset" if side == "out" else "liability"] += 1
            retail = retail or "零售交易" in text and side == "in"
        repaid = repaid or "还款" in text and side == "out"
    votes["liability"] += retail and repaid     # 零售交易使欠款增加、还款使欠款减少，两样都有的多算一票
    days = sorted(interest)
    low = [interest[later] * 365 < Decimal("0.01") * (later - earlier).days for earlier, later in zip(days, days[1:])]
    if low.count(True) >= 2 and low.count(True) > 10 * low.count(False):
        votes["asset"] += low.count(True)
    return votes


def _kind_of_book(moves, owner):
    """余额是存款还是欠款。先看账单标题、工作表名和账户类型，再看摘要：至少要两票，反证不到十分之一。
    证据不足或互相矛盾的归 unclear。"""
    votes, said = _votes(moves, owner), _named_kinds(owner)
    if len(said) > 1:
        return "unclear"
    if said:
        kind = said.pop()
        return kind if votes[kind] >= votes["asset" if kind == "liability" else "liability"] else "unclear"
    kind = max(("asset", "liability"), key=lambda name: votes[name])
    most, least = votes[kind], min(votes["asset"], votes["liability"])
    return kind if most >= 2 and most > 10 * least else "unclear"


_TOTAL = re.compile(r"(本页|本期|累计|当页)?(合计|小计|总计|累计)(金额)?:?")


def foreign_format(fmt):
    """金额格的显示格式写明了人民币以外的币种。工作簿内置的货币格式不算。"""
    if not fmt or not re.search(r"[$€£₩¥￥]|[A-Z]{3}", fmt) or fmt in _builtin_formats():
        return False
    for symbol, place in re.findall(r"\[\$([^\]-]*)-?([0-9A-Fa-f]*)\]", fmt):
        if symbol and (place.upper().endswith("411") or currency_of(symbol) != "CNY"):
            return True
    rest = re.sub(r"\[[^\]]*\]", "", fmt)
    return bool(re.search(r"[$€£₩]", rest)) or any(
        currency_of(text) not in {"", "CNY", None} for text in re.findall(r'"([^"]*)"', rest))


def _builtin_formats():
    import openpyxl.styles.numbers
    import xlrd.formatting

    return {*openpyxl.styles.numbers.BUILTIN_FORMATS.values(), *xlrd.formatting.std_format_strings.values()}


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
    known = set(found)
    for number, (names, columns) in fallback.items():
        found.setdefault(number, (list(names), columns))
    starts = sorted(found)
    last = max(table.rows, default=0)
    areas = []
    for position, number in enumerate(starts):
        areas.append(Region(table, number, found[number][0], number + 1, starts[position + 1] - 1 if position + 1 < len(starts) else last,
                            registered=found[number][1], registered_only=number not in known, previous=areas[-1] if areas else None, siblings=areas))
    return areas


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
        if "E+" in stored and (isinstance(cell.value, float) or isinstance(cell.value, int) and abs(cell.value) > 2**53):
            # 工作簿只保存 15 位有效数字的长号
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
        wrong("book_direction" if out.settled == "book" else "minus_direction" if out.minus else "direction")
    if out.unknown.get("direction") == "minus_undecided" and _direction(record) not in {None, out.minus}:
        wrong("minus_direction")     # 余额证明不了时，负号至多是重复标志，不能登记成相反方向
    if out.moment:
        stored = record["trade_time"]
        if stored is None:
            wrong("time")
        elif not out.moment.agrees(stored):
            # 判重时保留的是先到来源的时间，精度可以更细
            same = duplicate and stored.date() == out.moment.day and (
                out.moment.clock is None or stored.time() == dt.time()
                or (stored.hour, stored.minute) == out.moment.clock[:2] and out.moment.clock[2] in {None, stored.second})
            if not same:
                wrong("time")
        if not duplicate and out.moment.offset and (record.get("trade_time_offset") or "").replace("Z", "+00:00") != out.moment.offset:
            wrong("time_offset")
    if record["balance"] is None:
        if out.balance is not None:
            report.add("review", "balance_not_stored", *where)
    elif out.balance is not None:
        if record["balance"] != out.balance:
            wrong("balance")
    elif out.unknown.get("balance") in {"blank", "no_column"}:
        wrong("balance_invented")
    _compare_accounts(report, region, record, out, wrong)
    for name in out.unknown:
        if name != "status" and (name != "balance" or out.unknown[name] not in {"no_column", "blank"}):
            report.add("unverified", f"{name}:{out.unknown[name]}")
    for name in region.borrowed:
        report.add("unverified", f"borrowed:{name}")   # 只核了取值和换算，列的用途没有核
    report.add("info", "rows_by_registered_column" if region.borrowed else "rows_by_own_reading")
    return before == sum(report.wrong.values()) and not skipped - {"balance"}


def _compare_accounts(report, region, record, out, wrong):
    own = record["self_account"] or ""
    ends = region.columns("payer") + region.columns("payee")
    for role in ("payer", "payee") if ends else ():
        cells, stored = getattr(out, role), record[f"{role}_account"] or ""
        if not stored:
            if _numbers(cells):
                _dropped(report, record, wrong, f"{role}_account")
        elif cells:
            if not _same_account(stored, cells + (out.own if stored == own else ())):
                wrong(f"{role}_account")
        elif not (stored == own and (_same_account(own, out.own) or region.states_account(own)) or _same_account(stored, out.peer)):
            if region.columns(role):
                wrong(f"{role}_account_invented")
            else:
                report.add("unverified", f"{role}_account:no_column")
    if own:
        if out.own:
            if not _same_account(own, out.own):
                wrong("own_account_is_peer" if _same_account(own, out.peer) else "own_account")
        elif not _same_account(own, out.payer + out.payee):
            if region.states_account(own):
                report.add("info", "own_account_outside_row")
            else:
                wrong("own_account_unsourced")
    elif _numbers(out.own):
        wrong("own_account_dropped")
    if ends:
        return
    side = _direction(record)
    if side is None:
        if own and out.direction and record["payer_account"] == record["payee_account"]:
            wrong("both_ends_same_account")     # 收付两边各算一次，方向也看不出
        else:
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


def _chain(report, region, rows, others, agreed=()):
    """逐行闭合。rows: [(行号, 本方, 币种, 带方向金额, 余额)]，按物理行。只断开不算错；
    前后都闭合、中间一行换个方向或倍数才闭合，说明这一行读错；但 agreed 中的行原件自己就写明了这个
    方向和金额，是原件与余额矛盾，列为待看。others 是未计入的行号，
    两笔之间夹着这种行（如冲正对）时余额另有变动，不作比较。返回余额证明确按金额变动的行号。"""
    books, proven = defaultdict(list), set()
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
            if good:
                proven.add(book[index + 1][0])
            if good is not False:
                continue
            near = [links[other] for other in (index - 1, index + 1) if 0 <= other < len(links)]
            moved, amount = book[index + 1][4] - book[index][4], book[index + 1][3]
            misread = moved == -amount or any(moved in (amount * factor, -amount * factor) for factor in (100, CENT, 10000, Decimal("0.0001")))
            if near and all(near) and misread:
                where = region.table.member, book[index + 1][0]
                if where[1] in agreed and moved == -amount:
                    report.add("review", "balance_break", *where)   # 方向与余额相反的另计 balance_opposes_flag
                elif where[1] in agreed:
                    report.add("review", "balance_contradicts_original", *where)
                else:
                    report.add("wrong", "balance_contradicts", *where)
            else:
                report.add("review", "balance_break", region.table.member, book[index + 1][0])
    return proven


def _totals(report, region, readings, dispositions):
    """表尾合计与明细之和。收入、支出列只与该方向之和比；金额列与收、付、合计或净额任一相等即可。"""
    page, whole = [], []
    for number in region.numbers():
        row = region.table.rows[number]
        if not region.total(number):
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
                    stated.append((abs(read[0]), region.heads[index].role))
            except ValueError:
                report.add("unverified", "total:cell")
        for value, role in stated:
            sums, partial = set(), set()
            for scope in (page, whole):
                for accepted, bucket in ((True, sums), (False, partial)):
                    chosen = [out for out, state in scope if state in {"imported", "duplicate"} or not accepted]
                    money = {side: sum((out.amount for out in chosen if out.direction == side), Decimal(0)) for side in ("in", "out")}
                    bucket |= {money[role]} if role in money else {
                        money["in"], money["out"], abs(money["in"] - money["out"]), sum((out.amount for out in chosen), Decimal(0))}
            if value in sums:
                report.info["totals_equal"] += 1
            elif value in partial:
                report.add("review", "total_equals_only_with_held_rows", region.table.member, number)
            else:
                report.add("review", "total_differs", region.table.member, number)
        page = []


def reconcile(tables, unread, source, kept=None):
    """tables、unread 来自 read_original；source 为产品登记；kept(report, table, 登记的行号, 表区外的行号) 另核原行回查。返回 Report。"""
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
    counted = set()   # 已计入各行的整行内容，跨表累计
    serials = {}   # 流水 -> (成员, 流水号)：不同成员并成一笔而流水号不同的列为待看
    for table in tables:
        member = table.member
        records = by_member.pop(member, None)
        if records is None:
            filled = [number for number, row in table.rows.items() if any(cell.text.strip() for cell in row)]
            if filled and [area.header for area in regions(table)] == filled:
                report.info["table_heading_only"] += 1   # 只有表头，没有一行数据
            elif filled:
                report.add("wrong", "table_not_registered", member)
            continue
        report.info["tables"] += 1
        counted |= {_whole_row(table.rows[number]) for record in records
                    if record["disposition"] == "imported" and (number := int(record["source_row"])) in table.rows}
        registered = [(int(document["header_row"]), document["columns"], document["fields"])
                      for document in documents[member] if document.get("header_row") and document.get("columns")]
        areas = regions(table, registered)
        headers = {int(row) for document in documents[member] for row in
                   [document.get("header_row") or 0, *(document.get("header_rows") or ())]}
        _rows_kept(report, table, records, {area.header for area in areas} | headers)
        _headers_are_not_data(report, table, areas, headers)
        area_of = {number: area for area in areas for number in area.numbers()}
        readings, dispositions, chains, uses, pairs = {}, {}, defaultdict(list), defaultdict(list), defaultdict(list)
        for record in records:
            number = int(record["source_row"])
            dispositions[number] = record["disposition"]
            area = area_of.get(number)
            if area is None or number not in table.rows:
                if record["disposition"] in {"imported", "duplicate"}:
                    report.add("unverified", "row:no_header")
                    complete = False
                    if record["disposition"] == "imported" and record["amount"] is not None:
                        booked[record["currency"]] += record["amount"]
                elif number in table.rows and _like_a_trade(table.rows[number]):
                    report.add("unverified", f"left_out_unread:{record['disposition']}:{record['reason_code'] or ''}")
                else:
                    report.info["left_out_not_a_trade"] += 1
                continue
            out = readings[number] = area.read(number)
            if out.minus and out.settled != "book" and not out.hold:
                report.info[f"minus_by_{out.settled}" if out.settled else "minus_undecided"] += 1
            if record["disposition"] not in {"imported", "duplicate"}:
                _left_out(report, area, record, out, (member, number), counted)
                if record["reason_code"] in {"matched_cancellation", "reversal_pair"} and out.amount:
                    own = tuple(account_text(cell.text) for cell in out.own)
                    serial = _serial_of(number, area)
                    pairs[own, out.currency, abs(out.amount), record["reason_code"]].append((number, area.cancels(number), serial, area._read_row(number), area))
                continue
            if record["flow_id"] is None:
                report.add("wrong", "flow_missing", member, number)
                continue
            uses[record["flow_id"]].append(number)
            serial = next((squash(table.rows[number][index].text) for index, name in enumerate(area.names)
                           if index < len(table.rows[number]) and re.fullmatch(r"(银行|交易)?流水号", squash(name))), "")
            if serial and (kept_member := serials.setdefault(record["flow_id"], (member, serial))) and kept_member[0] != member \
                    and kept_member[1] != serial:
                report.add("review", "merged_across_files_serial_differs", member, number)
            for name in area.misused:
                report.add("wrong", f"column_use:{name}", member, number)
            whole = _compare(report, area, record, out, (member, number))
            if record["disposition"] == "imported":
                booked[record["currency"]] += record["amount"]
                if out.amount is not None and out.currency and not out.hold:
                    expected[out.currency] += out.amount
                complete = complete and not area.borrowed & {"amount", "income", "expense", "currency"} and (
                    whole or out.amount is not None and out.currency is not None or bool(out.hold))
            if record["balance"] is not None and (side := _direction(record)):
                owes = area.turned.get(number, ("",))[0] == "liability"   # 余额是欠款，付出使余额增加
                chains[area.header].append((number, record["self_account"], record["currency"],
                                            record["amount"] if (side == "in") != owes else -record["amount"], record["balance"]))
        groups = []
        for rows in pairs.values():     # 流水号恰好相同的两行自成一对，其余按金额成组
            serials = Counter(row[2] for row in rows if row[2])
            groups += [[row for row in rows if row[2] == serial] for serial, count in serials.items() if count == 2]
            rest = [row for row in rows if serials[row[2]] != 2]
            for one in rest[:]:     # 同额的不止一对时，先把凭余额认得出的两行配成一对
                if len(rest) > 2 and one in rest and not one[1] and \
                        (two := next((two for two in rest if two is not one and not two[1] and _paid_and_returned(one, two)), None)):
                    groups.append([one, two])
                    rest = [row for row in rest if row is not one and row is not two]
            groups.append(rest)
        for rows in groups:     # 一对里至少一行要写明冲正、退汇，或写成冲销的负数；流水号相同不算依据
            marked = [row for row in rows if row[1] and row[4].cancels(row[0], remarks=False)]
            if len(marked) < sum(bool(row[1]) for row in rows) and not (len(rows) == 2 and marked):
                _by_remarks(report, member, rows, marked)
                continue
            unproved = [row[0] for row in rows if not row[1]]
            two = len(rows) == 2 and [row[3] for row in rows]
            if two and len(unproved) == 2 and (known := _paid_and_returned(*rows)) is not False:
                if known is None:
                    report.add("review", "pair_order_unclear", member, rows[0][0])
                else:
                    report.info["pairs_by_balance"] += 1
                continue
            days = abs((two[0].moment.day - two[1].moment.day).days) if two and all(out.moment for out in two) else 0
            if days and rows[0][2] == rows[1][2] and len(rows[0][2]) in range(1, 9) and (len(unproved) == 2 or not _balance_back(*two)) \
                    and (days > 1 or len(unproved) < 2):    # 短流水号会循环重复；没有字样的隔日一对就是没有依据
                report.add(*("wrong", "pair_by_short_serial") if days > 1 else ("review", "pair_by_short_serial_next_day"), member, rows[0][0])
                continue
            for number in unproved[:max(len(rows) - 2 * (len(rows) - len(unproved)), 0)]:
                report.add("wrong", "pair_without_evidence", member, number)
        for numbers in uses.values():
            _merged(report, table, area_of, numbers)
        for area in areas:
            area._settle()
            for number, rows, kind in area.reversed_books:   # 负债账的余额是欠款，方向相反是正常的
                report.add("review", f"book_reversed:{kind}", member, number)
                report.info[f"rows_in_reversed_books:{kind}"] += rows
            report.info["rebounds"] += len(area.rebounds)
            for number in sorted(area.opposed):
                report.add("review", "balance_opposes_flag", member, number)
            _totals(report, area, readings, dispositions)
            proven = _chain(report, area, sorted(chains[area.header]),
                            [number for number in readings if dispositions[number] not in {"imported", "duplicate"}],
                            {number for number, out in readings.items() if out.direction and out.amount is not None
                             and not area.borrowed & {"amount", "income", "expense", "direction"}})
            for number in area.numbers():
                if number not in readings or dispositions[number] not in {"imported", "duplicate"}:
                    continue
                if "status" in readings[number].unknown:   # 状态说不清的，余额确实按这笔金额变动才算核过
                    if number in proven:
                        report.info["status_proven_by_balance"] += 1
                    else:
                        report.add("unverified", "status:word")
                if readings[number].limit and dispositions[number] == "imported" and number not in proven:
                    report.add("wrong", "hold:limit_change", member, number)
        if kept:
            kept(report, table, set(dispositions) & set(table.rows), set(table.rows) - set(area_of))
    for records in by_member.values():
        report.unverified["rows_original_unread"] += len(records)
        for record in records:
            if record["disposition"] == "imported" and record["amount"] is not None:
                booked[record["currency"]] += record["amount"]
                complete = False
    for reason in unread.values():
        report.add("unverified", f"file:{reason}")
    if not report.info["rows_imported"] + report.info["rows_duplicate"]:
        report.add("review", "nothing_counted")
    stated = {code: Decimal(value) for code, value in source.totals.items() if Decimal(value)}
    if stated == {code: value for code, value in (booked + repeated).items() if value} and repeated:
        report.add("review", "reported_total_includes_duplicates")
    elif stated != {code: value for code, value in booked.items() if value}:
        report.add("wrong", "reported_total")
    if not complete:
        report.add("unverified", "currency_total")
    elif {code: value for code, value in expected.items() if value} != {code: value for code, value in booked.items() if value}:
        report.add("wrong", "currency_total")
    else:
        report.info["currency_totals_equal"] += 1
    return report


def _side(out):
    """标志给出的方向；两端式的表看本方在付款还是收款一栏。"""
    own, payer, payee = ({account_text(cell.text) for cell in cells} for cells in (out.own, out.payer, out.payee))
    return out.direction or ("out" if own & payer and not own & payee else "in" if own & payee and not own & payer else None)


def _balance_back(one, two):
    """一进一出的两行，收入那行的余额正好是付出那行变动之前的余额。先后不论。"""
    out, into = sorted((one, two), key=lambda row: _side(row) != "out")
    return (_side(out), _side(into)) == ("out", "in") and None not in (out.balance, into.balance) and into.balance == out.balance + into.amount


_BLANK_WORD = re.compile(r"无|空|N/?A|NULL|NONE|NIL|[-0_./ —]*|([^0-9A-Za-z\u4e00-\u9fff])\1*", re.I)     # 占位的写法等于没有写


def _serial_of(number, area):
    """这一行的流水号；占位的写法不作依据。"""
    row = area.table.rows[number]
    text = next((squash(row[index].text) for index, name in enumerate(area.names)
                 if index < len(row) and re.fullmatch(r"(银行|交易)?流水号", squash(name))), "")
    return "" if _BLANK_WORD.fullmatch(text) else text


def _seconds_apart(one, two):
    """第二行比第一行晚多少秒；有一行没写时刻的为 None。"""
    if not one.moment or not two.moment or not one.moment.clock or not two.moment.clock:
        return None
    first, second = (sum(int(part or 0) * unit for part, unit in zip(row.moment.clock, (3600, 60, 1))) for row in (one, two))
    return (two.moment.day - one.moment.day).days * 86400 + second - first


def _same_serial(one, two):
    """两行是否写了同一可靠流水号。八位以内的会循环重复，只在同一天作证。"""
    serial, days = _serial_of(*one), [area._read_row(number).moment for number, area in (one, two)]
    return bool(serial) and serial == _serial_of(*two) and (len(serial) > 8 or all(days) and days[0].day == days[1].day)


def _same_party(one, two):
    """两行的对方是否相同；没有可比的为 None。两边都写了账号且不同的，户名相同也不算同一对方；一边没写账号的比户名。
    账号带星号或只有尾号的，对得上的部分不冲突、户名也不冲突就算相同。"""
    accounts, names = [], []
    for number, area in (one, two):
        out = area._read_row(number)
        row, ends = area.table.rows[number], out.peer or {"out": out.payee, "in": out.payer}.get(_side(out), ())     # 两端式的表，对方在本方的另一头
        accounts.append({text for cell in ends if not _BLANK_WORD.fullmatch(text := account_text(cell.text))})
        names.append({text for index, name in enumerate(map(squash, area.names)) if index < len(row)
                      and re.search(r"(对方|对手).*(户名|姓名|名称)", name) and not re.search(r"开户行|银行|行名|机构|网点", name)
                      and not _BLANK_WORD.fullmatch(text := squash(row[index].text))})
    same_name = bool(names[0] & names[1]) if all(names) else None
    if not all(accounts):
        return same_name
    partly = any(_same_name(first, second) or len(short := min(first, second, key=len)) in range(4, 9) and len(set(short)) > 1
                 and first.endswith(short) and second.endswith(short)
                 for first in accounts[0] for second in accounts[1])
    return bool(accounts[0] & accounts[1]) or partly and same_name is not False


def _by_remarks(report, member, rows, marked):
    """有几行的冲正字样只写在摘要、备注里：两行另有余额或长流水号佐证的成对取出，其余的不够依据。"""
    rest, marked = [row for row in rows if not any(row is one for one in marked)], list(marked)
    for one in marked[:]:       # 两侧都写明了的自成一对，不替别的行作保
        ends = [two for two in marked if {_side(one[3]), _side(two[3])} == {"in", "out"}] if any(one is row for row in marked) else []
        if ends:
            other = next((two for two in ends if one[2] and one[2] == two[2]), ends[0])
            marked = [row for row in marked if row is not one and row is not other]

    def proof(one, two):
        """佐证：真、假，或只能待看的理由。"""
        if not (one[1] or two[1]) or {_side(one[3]), _side(two[3])} != {"in", "out"} or _same_party((one[0], one[4]), (two[0], two[4])) is False:
            return False
        known = len(one[2]) > 8 and one[2] == two[2] or _paid_and_returned(one, two, serial=False)
        if known is None:
            return "pair_order_unclear"
        # 先收后付又写了冲正的，是到账后转出还是收入被冲掉，字样定不了
        return known or _balance_back(one[3], two[3]) and "pair_income_then_payment"

    for sure in (True, False):      # 先配证据足的，再配只能待看的
        for one in rest[:]:
            for two in rest[:]:
                if one is two or not any(one is row for row in rest) or not (why := proof(one, two)) or sure and why is not True:
                    continue
                if why is not True:
                    report.add("review", why, member, one[0])
                rest = [row for row in rest if row is not one and row is not two]
                break
    worded, plain = ([row[0] for row in rest if bool(row[1]) is wanted] for wanted in (True, False))
    for number in worded[:max(len(worded) - max(len(marked) - len(plain), 0), 0)]:
        report.add("wrong", "pair_by_remark_only", member, number)
    for number in plain[:max(len(plain) - len(marked) - len(worded), 0)]:
        report.add("wrong", "pair_without_evidence", member, number)


def _paid_and_returned(one, two, serial=True):
    """两行都没有字样时，能否凭余额认作冲正：先付出、后按同额退回，余额回到原数，且同一可靠流水号；写了不同对方的不算。
    对方相同、相隔很近不够，先收入后付出是到账后转出，两笔都是真的。活期、定期各有余额，互转的两行对不上。先后分不出时返回 None。"""
    paid, back = sorted((one, two), key=lambda row: _side(row[3]) != "out")
    out, into = paid[3], back[3]
    ends = (paid[0], paid[4]), (back[0], back[4])
    if not _balance_back(out, into) or serial and not _same_serial(*ends) or _same_party(*ends) is False:
        return False
    if not out.moment or not into.moment:
        return None
    later = _seconds_apart(out, into)
    if later or into.moment.day != out.moment.day:
        return later > 0 if later is not None else into.moment.day > out.moment.day
    # 同一时刻：看紧邻的行从哪一个余额接上
    ends = set()
    for number, area in ((paid[0], paid[4]), (back[0], back[4])):
        if not area.beside:
            numbers = area.numbers()
            area.beside.update({here: [near for near in pair if near] for here, *pair in zip(numbers, [0, *numbers], [*numbers[1:], 0])})
        for near in area.beside[number]:
            row = area._read_row(near)
            if near in (paid[0], back[0]) or row.balance is None or not row.amount or row.direction not in {"in", "out"} \
                    or [account_text(cell.text) for cell in row.own] != [account_text(cell.text) for cell in out.own]:
                continue
            before = row.balance - (row.amount if row.direction == "in" else -row.amount)
            ends |= {state for state in (into.balance, out.balance) if state in (row.balance, before)}
    return into.balance in ends if len(ends) == 1 else None


def _whole_row(row):
    return hashlib.sha256("\x1f".join(cell.text.strip() for cell in row).encode()).digest()


def _left_out(report, region, record, out, where, counted=()):
    """没有计入的行，按产品写明的处置和原因分计。金额、方向、本方账号都读得清的就该计入，漏了是错；
    整行与另一笔已计入的完全相同的，以及只是读得出金额的，列为待看。"""
    reason = f"{record['disposition']}:{record['reason_code'] or ''}"
    if region.total(where[1]):
        report.info["left_out_total_line"] += 1
    elif out.hold or out.limit and record["reason_code"] == "limit_change":
        report.info["left_out_agreed"] += 1
    elif record["reason_code"] in {"matched_cancellation", "reversal_pair"}:
        report.info["left_out_cancelled_pair"] += 1
    elif out.amount == 0:
        report.info["left_out_zero"] += 1
    elif not out.amount or set(out.unknown) - {"balance"}:
        if _like_a_trade(region.table.rows[where[1]]) or out.amount or out.moment and any(
                column < len(region.table.rows[where[1]]) and region.table.rows[where[1]][column].text.strip()
                for column in region.columns("amount") + region.columns("in") + region.columns("out")):
            report.add("unverified", f"left_out_unread:{reason}")
        else:
            report.info["left_out_not_a_trade"] += 1
    elif out.direction and _numbers(out.own) and not region.borrowed and _whole_row(region.table.rows[where[1]]) not in counted:
        report.add("wrong", f"dropped:{reason}", *where)
    else:
        report.add("review", f"held:{reason}", *where)


_DATED = re.compile(r"\d{2,4}[-/.年]\d{1,2}[-/.月]\d{1,2}(?![\d.])|(19|20)\d{6}(\d{4}|\d{6})?(?!\d)|[上下]午|星期|周[一二三四五六日]"
                    r"|\d{1,2}:\d{2}(:\d{2})?(?![:\d])")


def _like_a_trade(row):
    """不靠表头也看得出像一笔交易：一格以日期或时刻开头，另有一格整格是金额。"""
    dated = money = False
    for cell in row:
        text = unicodedata.normalize("NFKC", cell.text).strip()
        if isinstance(cell.value, (dt.datetime, dt.date, dt.time)) or _DATED.match(text):
            dated = True
            continue
        try:
            money = money or read_money(cell) is not None and not re.fullmatch(r"\d{9,}", text)
        except (ValueError, InvalidOperation):
            pass
    return dated and money


def _real_date(cell):
    try:
        return bool((moment := read_moment(cell, "dmy")) and 1990 <= moment.day.year < 2100)
    except (ValueError, OverflowError, LookupError):
        return False


def _headers_are_not_data(report, table, areas, headers):
    """产品登记为表头、本工具却读得出时间和金额的行，是被吞掉的一笔。"""
    known = {area.header for area in areas if not area.registered_only}
    if not known:
        for number in sorted(headers & set(table.rows)):
            if _like_a_trade(table.rows[number]) and any(_real_date(cell) for cell in table.rows[number]):
                report.add("wrong", "data_row_as_header", table.member, number)
    elif odd := [number for number in sorted(headers - known) if number in table.rows]:
        for area in regions(table):
            for number in odd:
                if area.first <= number <= area.last and (out := area.read(number)).moment and out.amount is not None \
                        and not area.total(number):
                    report.add("wrong", "data_row_as_header", table.member, number)


def _merged(report, table, area_of, numbers):
    """同一张表里并成一笔的几行：任一格写得不同（序号除外）就是几笔。余额、流水号等都相同，
    只有说明文字不同的（翻页重印时常见）和完全相同的列为待看。同一本账导出两遍时，本方卡号可以写得不同，
    但须本方账号、余额和流水号都写了且相同；这样的列为 ``merged_under_two_cards``，不算错并。"""
    first = numbers[0]
    for number in numbers[1:]:
        area = area_of[number]
        names = area.names
        balances = [index for index in area.columns("balance") if index < len(table.rows[number]) and table.rows[number][index].text.strip()]
        differs = blank = text = cards = False
        ledger = [index for index in area.columns("own") if "账号" in squash(names[index])]
        both = [(line, area_of[line]) for line in (first, number)]
        one_book = bool(ledger) and list(map(squash, area_of[first].names)) == list(map(squash, names)) and all(
            _serial_of(line, each) and each._read_row(line).balance is not None and all(
                index < len(table.rows[line]) and not _BLANK_WORD.fullmatch(squash(table.rows[line][index].text)) for index in ledger)
            for line, each in both)
        for index, (one, other) in enumerate(zip_longest(table.rows[first], table.rows[number], fillvalue=EMPTY)):
            left, right = squash(one.text), squash(other.text)
            if left == right or index < len(names) and re.fullmatch(r"序号|行号|NO\.?", squash(names[index]), re.I):
                continue
            if left and right and one_book and index in area.columns("own") and index not in ledger:
                cards = True
                continue
            if left and right:
                plain = balances and index < len(names) and (
                    area.heads[index].role == "note" or re.fullmatch(r"(交易)?(渠道|网点|机构)(名称)?", squash(names[index])))
                text, differs = text or bool(plain), differs or not plain
            blank = True
        if differs:
            report.add("wrong", "merged_distinct", table.member, number)
        else:
            report.add("review", "merged_under_two_cards" if cards else "merged_with_other_text" if text else "merged_with_blank_cells" if blank else "merged_identical", table.member, number)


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


def compare_kept_cells(report, table, items, outside=()):
    """回查接口给出的原行与原件逐格相同，含 IP、MAC、设备号等没有入库为字段的列。outside 是表区以外的行号。"""
    for item in items:
        number = int(item["source_row"])
        row = table.rows.get(number, [])
        if item.get("original") is None:
            report.add("unverified", "kept:not_shown")
            continue
        shown = {int(cell["column"]): cell for cell in item["original"]}
        if number in outside and len(shown) != len(row) and _joined(cell.text for cell in row) == _joined(shown[column]["value"] for column in sorted(shown)):
            report.info["rows_kept_split_differently"] += 1  # 不是表格的文字，两边分列不同而字符相同
            continue
        good = True
        for column in sorted({*range(1, len(row) + 1), *shown}):
            cell, kept = row[column - 1] if column <= len(row) else EMPTY, shown.get(column)
            if not cell.text.strip():
                if kept is not None and str(kept["value"] or "").strip():
                    good = False
                    report.add("wrong", "kept:cell_invented", table.member, number)
                continue
            if cell.value is BROKEN and kept is not None and str(kept["value"]).strip() != cell.text:
                report.add("unverified", "kept:cell_unreadable")
                good = False
            elif kept is None or not _same_text(cell, kept["value"]):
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
            exact = isinstance(value, int) and abs(value) <= 2**53
            return Decimal(shown) == value if exact else float(shown) == float(value)
        except (InvalidOperation, ValueError, OverflowError):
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
        if revision := (view.get("ready_evidence") or view.get("layout_review") or {}).get("revision"):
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


def _readable_rows(tables):
    """没有产品登记时，本工具自己读得清的笔数。"""
    count = 0
    for table in tables:
        for region in regions(table):
            for number in region.numbers():
                out = region.read(number)
                count += bool(out.amount) and not out.hold and not set(out.unknown) - {"balance"} and not region.total(number)
    return count


def check_file(product, name, data):
    """导入一份原件并核对。返回 Report。"""
    case_id, source_id, receipt = product.import_file(name, data)
    unread = {}
    if case_id is None:
        report = Report()
        report.add("unverified", f"refused:{receipt}")
        if rows := _readable_rows(read_original(name, data, unread)):
            report.add("review", "refused_but_readable")
            report.info["refused_readable_rows"] += rows
        return report
    pages = [MAX_PAGES]

    def kept(report, table, numbers, outside):
        seen = set()
        for items in product.kept_pages(case_id, source_id, table.member, pages):
            if items is None:
                report.add("unverified", "kept:page")
            else:
                seen |= {int(item["source_row"]) for item in items}
                compare_kept_cells(report, table, items, outside)
        if missing := len(numbers - seen):
            report.unverified["kept:rows_not_checked"] += missing

    source = load_source(product.query, case_id, source_id, receipt)
    report = reconcile(read_original(name, data, unread), unread, source, kept)
    compare_case(report, source, product.query("select id, currency, amount from flows where case_id=?", [int(case_id)]))
    answer = product.client.get(f"/api/v1/cases/{case_id}/sources/{source_id}/file")
    if answer.status_code != 200 or hashlib.sha256(answer.content).digest() != hashlib.sha256(data).digest():
        report.add("wrong", "original_changed")
    return report


def compare_case(report, source, flows):
    """案件里的流水恰好是这份原件登记的那些：没有多出、缺少，金额币种一致。"""
    registered = {record["flow_id"]: (record["currency"], record["amount"]) for record in source.records if record["flow_id"] is not None}
    if registered != {flow["id"]: (flow["currency"], Decimal(str(flow["amount"]))) for flow in flows}:
        report.add("wrong", "case_flows")


def main(argv=None):
    """异常只写类型：消息里可能有路径或原值。"""
    try:
        return _run(argv)
    except Exception as error:
        print(f"工具异常 {type(error).__name__}")
        return 3


def _run(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, help="计数结果 JSON，不得已存在")
    parser.add_argument("--detail", type=Path, help="本机定位清单，不含原值，不得已存在，不得放在仓库内")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    for target in (args.output, args.detail):
        if target and target.exists():
            parser.error("输出文件已存在")
        if target and not target.parent.is_dir():
            parser.error("输出目录不存在")
    if args.detail and args.detail.resolve().is_relative_to(root):
        parser.error("定位清单不得放在仓库内")
    warnings.simplefilter("ignore")  # 读取库的告警会带出格内原值
    files, seen, unreadable = [], set(), 0
    for path in args.paths:
        if not path.exists():
            unreadable += 1
        for item in sorted(path.rglob("*")) if path.is_dir() else [path]:
            if item.is_file() and item.suffix.lower() in SUFFIXES and not item.name.startswith("."):
                try:
                    digest = hashlib.sha256(item.read_bytes()).digest()
                except OSError:
                    unreadable += 1
                    continue
                if digest not in seen:
                    seen.add(digest)
                    files.append(item)
    if not files:
        print("没有可核的文件")
        return 3
    files.sort(key=lambda item: item.stat().st_size)
    with tempfile.TemporaryDirectory(prefix="funds-trace-reconcile-") as scratch:
        os.environ.update(FUND_DATA_DIR=str(Path(scratch) / "data"), MPLCONFIGDIR=scratch,
                          FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
        sys.path.insert(0, str(root))
        from fastapi.testclient import TestClient

        from app import db
        from app.main import app

        total = {name: Counter() for name in ("wrong", "review", "unverified", "info")}
        clean = full = 0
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
                full += not report.wrong and not report.unverified
                members = {}
                if args.detail:
                    with args.detail.open("a", encoding="utf-8") as stream:
                        stream.writelines(json.dumps({
                            "file": number, "kind": kind, "code": code,
                            "member": members.setdefault(member, len(members) + 1), "row": row}) + "\n"
                            for kind, code, member, row in report.places)
                print(f"{number}/{len(files)} 不符 {dict(report.wrong)} 待看 {dict(report.review)} 未核 {dict(report.unverified)}", flush=True)
    if unreadable:
        total["unverified"]["file:not_opened"] += unreadable
    result = {"files": len(files) + unreadable, "files_without_wrong": clean, "files_fully_checked": full, **{name: dict(sorted(counter.items())) for name, counter in total.items()}}
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    if total["wrong"]:
        return 1
    failed = any(code.startswith(("refused:", "tool_error:", "file:")) for code in total["unverified"])
    return 3 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
