"""Rebuild the ledger tables of a text PDF from its placed characters.

A PDF keeps no table: only characters at positions and, at best, ruled lines. This
module proposes the cells and says where the page leaves a doubt; it reads no amount
and decides no direction. The rows then go through the ordinary table import, and
``pdf_ledger`` proves the money against the page's own balances and totals.

``read(raw)`` returns ``{"pages", "holds", "tables"}``. A table has:

``name``, ``rows``
    A sheet as the workbook readers give it: the statements above the table, the
    heading row, then one row a transaction. Repeated headings, page numbers,
    subtotals and page footers are no rows.
``header``, ``fields``
    The heading row's index and the field each heading names (None when unknown).
``origins``
    ``(page, line)`` of each row, both from one; ``line`` counts the data rows of a page.
``doubts``
    ``{row index: reason}`` of rows whose key cells are not certain.
``holds``
    Reasons that leave the whole table undecided.
``accounts``, ``currency``
    The account numbers stated above the table, and the currency when it is not 人民币.
``notes``
    Opening and closing balances, carried balances, subtotals and totals:
    ``{"kind", "page", "after", "cells", "text"}``; ``after`` is the number of data rows above it.
"""
from bisect import bisect_left
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
import hashlib
import json
import pickle
import re
import threading
import time
import unicodedata
import zlib

from . import pdf_glyphs

# The reading recorded with a source: this module's behaviour and the PDFium that placed
# the characters. Either change asks a waiting preview to be made again.
PDFIUM = "5.15.2"
READING = f"pdf-v2/{PDFIUM}"
REPREVIEW = "pdf_reading_repreview"
REPREVIEW_MESSAGE = "PDF 的读法已更新，请按同一原件重新预览后确认。"
NO_TEXT = "无法读取文字：这份 PDF 是扫描件或图片，未导入"
NO_CODES = "无法读取文字：这份 PDF 的字体没有可用的文字编码，未导入"
NO_TABLE = "PDF 中没有找到带交易时间和金额的流水表格，未导入"
NOT_IMPORTED = "，未导入"

# Headings bank PDFs print that the workbook readings do not know. They apply to PDF
# tables only, so no registered workbook changes its reading.
HEADINGS = {
    "收入/支出金额": "amount", "支出/收入金额": "amount", "本次余额": "balance",
    "对方卡号/账号": "counter_account", "对方账号/卡号": "counter_account", "对方账/卡号": "counter_account",
    "对方卡/账号": "counter_account", "借方": "expense_amt", "贷方": "income_amt",
    "存入": "income_amt", "支取": "expense_amt", "存入金额": "income_amt", "支取金额": "expense_amt",
}
_ACTIVE = ContextVar("pdf_headings", default=False)

_MONEY = re.compile(r"[+\-]?[¥￥]?[+\-]?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{1,2}(?:[+\-]|CR|DR)?", re.I)
_NUMBER = re.compile(r"[+\-]?[¥￥]?[+\-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[+\-]|CR|DR)?", re.I)
_DATE = re.compile(r"(?:19|20)\d{2}(?:[-/.年]\d{1,2}[-/.月]\d{1,2}(?!\d)日?|(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))"
                   r"(?:\s*[T-]?\s*\d{1,2}:?\d{2}(?::?\d{2})?(?:\.\d+)?)?")
_CLOCK = re.compile(r"\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?")
# An account with other characters run into it; NRA, OSA and FT accounts carry their own letters.
_MIXED_ACCOUNT = re.compile(r"[\u3400-\u9fff]\s*\d{6}|\d{6}\s*[\u3400-\u9fff]|\d{6}[A-Za-z]+\d"
                            r"|^(?!NRA|OSA|FT[A-Z])[A-Za-z]+\s*\d{15}")
_DASHES = re.compile(r"[-—–_]{3,}")
# 第 1 页, 第 1/3 页, 页码：1/3, 1/3 页, Page 1 of 3, 当前页：1; and apart from it 共 3 页, 总页数：3.
_COUNT = r"(\d+|[一二三四五六七八九十]+)"
_PAGE_AT = re.compile(rf"第\s*{_COUNT}\s*(?:[/／]\s*(\d+)\s*)?页(?:\s*[/／]\s*(\d+)\s*页)?|第\s*(\d+)\s*张\s*[/／,，]?\s*共\s*(\d+)\s*张"
                      r"|(?:当前页(?:\s*[/／]\s*总页数?)?|页码|页次|页号|页数(?=\s*[:：]?\s*\d+\s*[/／])|(?i:\bpage|\bp(?=\d+\s*/)))"
                      r"\s*[:：]?\s*(\d+)(?:\s*(?:[/／]\s*(?i:total)?|(?i:of))\s*(\d+))?"
                      r"|(?<![\d/.-])(\d{1,4})\s*(?:[/／]\s*(\d{1,4})\s*页|(?i:of)\s*(\d{1,4})(?![\d/.-]))")
_PAGE_ALL = re.compile(rf"(?:共|总共|总计|共计|合计|总)\s*{_COUNT}\s*页(?:数)?|总?页数\s*[:：]?\s*(\d+)(?!\s*[/／\d])")
_PAGE_SHARE = re.compile(r"(?<![\d/.-])(\d{1,4})\s*[/／]\s*(\d{1,4})(?![\d/.-])")
_PAGE_REST = re.compile(r"[-—\s,，/|:：()（）]*(?:\d{1,4}\s*页)?[-—\s,，/|:：()（）]*|[-—]\s*\d{1,4}\s*[-—]")
_CARRY_IN = re.compile(r"承前页|承上页|承上|上页(?:余额|结转|结余)")
_CARRY_OUT = re.compile(r"过次页|转下页|结转下页|转次页")
_OPENING = re.compile(r"(?:期初|上期|上日|起始|上月|年初|昨日)(?:账户|存款)?(?:余额|结余|结转)|承前余额")
_CLOSING = re.compile(r"(?:期末|本期末|截止日|终止)(?:账户|存款)?(?:余额|结余)"
                      rf"|截[止至](?:日期)?\s*(?:{_DATE.pattern})\s*(?:日)?(?:账户|存款)?(?:余额|结余)")
# A total's own word stands alone or before what it adds up; 本月结息 and 合计付款 are remarks.
_AFTER = r"(?=[^\u3400-\u9fff]|人民币|发生|借方|贷方|收入|支出|转入|转出|存入|支取|金额|交易|余额|总|共|笔|$)"
_OF = r"(?:收入|支出|借方|贷方|借贷|转入|转出|存入|支取|交易|金额|发生额|本期|全部|账户)*"
_PAGE_TOTAL = re.compile(rf"(?:本页|当页){_OF}(?:小计|合计|累计)?{_AFTER}|{_OF}小计{_AFTER}|页计{_AFTER}")
_TOTAL = re.compile(rf"{_OF}(?:合计|总计|共计|总额){_AFTER}|总笔数|发生笔数|本期发生额|共\s*\d+\s*笔"
                    r"|(?:收入|支出|借方|贷方|转入|转出|存入|支取)(?:(?:金额|发生额)?(?:笔数|总)|\s*\d+\s*笔)"
                    r"|总(?:收入|支出|借方|贷方|转入|转出|存入|支取)")
_LONGER = re.compile(rf"(?:累计|本年|本月|本日|当日|当月){_OF}(?:累计|合计|小计)?{_AFTER}|日计{_AFTER}|月计{_AFTER}")
_ACCOUNT_LABEL = (r"(?:(?<!客)[账帐卡户]\s*号?(?:号码|码)?(?:\s*[/／]\s*[账帐卡]号)?|(?i:account|a/c|card)\s*(?i:no\.?|number)?)"
                  r"(?:\s*[(（][^)）]{1,8}[)）])?\s*[:：]?\s*")
_ACCOUNT = re.compile(_ACCOUNT_LABEL + r"(?<![A-Za-z\d*])([A-Za-z]{0,6}[\d*][\d*-]{6,}[\d*])")
_LONG_NUMBER = re.compile(r"(?<![\d.,])\d{12,30}(?![\d.,])")
_SERIAL = re.compile(r"流水|编号|查询|验证|防伪|序列|单号|回单|凭证|客户号|客服|电话|热线|机构|网点|柜员|打印|对方|对手")
_CARD = re.compile(r"(?<![\w*-])\d[\d-]+\d(?![\w*-])")
_GROUPS = re.compile(r"\d{4}(?:-\d{4}){2,}(?:-\d{1,4})?")
# What a statement line says its table is of: each new value starts another ledger.
_LEDGER_OF = re.compile(r"(币种|货币|钞汇|储种|子[账帐]户?号?|账户序号|分户账号|(?i:currency|\bccy|\bcur(?!rent\b)[a-z]*\.?(?=\s*[:：])))[^:：]{0,4}[:：]\s*(\S+)")
_OWNER = re.compile(r"(?:户\s*名|[账帐]\s*[号户]|卡\s*号|客户|币\s*种|货\s*币|(?i:account|currency|card))[^:：]{0,8}[:：]")
_FOREIGN_MONEY = re.compile(r"(?:美元|港币|港元|欧元|日元|英镑|澳元|加元|澳大利亚元|加拿大元|新加坡元|瑞士法郎|USD|HKD|EUR|JPY|GBP|AUD|CAD|SGD|CHF)"
                            r"(?:账户|帐户|户|活期|定期|存款|现钞|现汇|钞|汇|交易|对账单|明细|清单)*(?=$|[\s(（])")
# A line of its own that says whose, or which money, the rows below it are, with a label known here or not.
_NEW_OWNER = re.compile(rf"^\W*(?:[一二三四五六七八九十\d]{{1,2}}[、.．]\s*)?(?:.{{0,4}}(?:[账帐]\s*号|卡\s*号|户\s*名|储\s*种|币\s*种|货\s*币|介质)"
                        rf"|.{{0,4}}[账帐]\s*户\s*(?:名称|序号|明细)?\s*(?:[:：]|[\w*]*\d)|(?i:account|a/c|card|curr)|.{{0,20}}?{_FOREIGN_MONEY.pattern}|\d[\d* -]{{10,30}}$)")
# What a page may say anew without naming another ledger: hints, then days, numbers behind their own label and titles.
_OWNER_WORDS = re.compile(r"定期|活期|储蓄(?!银行)|理财|存款|子户|尾号|姓名|合约|[主副附]卡|附属卡|结算户|资金户|保证金|以下[为是]"
                          r"|(?:以下|下列|本页起|属于|对账单为|明细为)(?!账?户明细)[^，。；,;]{0,8}?(?<![开客])(?:户|卡)(?!信息)|(?:结算|贷款|工资)账?户|[另乙副]一?账?户|账户\s*(?:[一二三四五六七八九十\d]|[A-Z](?![A-Za-z]))|第\s*[二三四五六七八九十\d]+\s*(?:个|账)?户")
_BANK = re.compile(r"[\u3400-\u9fff]{2,10}?(?:银行|信用社|信用联社|农商行)")
_HINT = re.compile(r"\W*(?:温馨提示|重要提示|提示|说明|声明|注\s*[:：意]|备注|客服|投诉|咨询|谨防|防范|警惕|请(?:您|勿|妥善|核对|及时|注意)|如有|如对|本对账单|本明细|本回单|以下空白|下无正文|https?|www)")
_NO_OWNER = re.compile(
    r"(?:19|20)\d{2}\s*[-/.年]\s*\d{1,2}(?:\s*[-/.月]\s*\d{1,2}(?!\d))?\s*[日月]?|(?<!\d)(?:19|20)\d{6}(?!\d)|(?:19|20)\d{2}\s*年度?|\d{1,2}:\d{2}(?::\d{2})?"
    r"|(?<!\d)\d{1,2}\s*月(?:份|\s*\d{1,2}\s*日)?|第?\s*[一二三四1-4]\s*季度|[一二三四五六七八九十]{1,2}月份?|Q[1-4]\b|第\s*\d+\s*[张页次册]|共\s*\d+\s*[张页笔条次]"
    r"|(?:校验码|验证码|防伪码|流水号|回单编号|回单号|申请号|受理号|业务编号|编号|凭证号|网点号?|机构号?|电话|热线|传真|网址)\s*[:：]?\s*[\w*./-]{4,}|(?:打印次数|笔数|条数|页数)\s*[:：]?\s*\d+|(?:柜员号?|操作员|经办人?|复核人?|授权人?|打印人)\s*[:：]?\s*[\w*]+"
    r"|(?:打印|受理|交易)?(?:网点|机构)\s*[:：]\s*\S+"
    r"|(?:个人|客户|电子|历史|银行|账户|账号|交易|资金|往来|收支|查询|打印)*(?:流水|明细|清单|对账单|账单|回单)(?:查询)?(?:表|单)?"
    r"|单位\s*[:：]?\s*(?:人民币)?\s*元|起止|起始|开始|结束|截止|查询|交易|打印|盖章|印章|日期|时间|期间|区间|范围|年度|月份|仅供参考|[合小总累]计|承前页|过次页|转下页|接上页|续[上表页]?|[至到页共第张次笔条止]")
_FOOTER = re.compile(r"打印|温馨提示|客服|说明|声明|注[:：]|备注[:：]|盖章|印章|经办|柜员|操作员|复核|验证码|仅供参考|以下空白|下无正文|http|www\.", re.I)
_FOREIGN = re.compile(r"[A-Za-z()/.,&'\s-]+")
_CJK = re.compile(r"[\u3400-\u9fff]")

# Fonts often map a character to the radical that looks like it.
_RADICALS = dict(zip(map(ord, "⺟⺠⻁⻄⻅⻆⻉⻋⻓⻔⻘⻙⻚⻛⻜⻝⻢⻣⻤⻥⻦⻧⻨⻩⻬⻮⻰"), "母民虎西见角贝车长门青韦页风飞食马骨鬼鱼鸟卤麦黄齐齿龙"))
_RADICALS.update({code: unicodedata.normalize("NFKC", chr(code))
                  for code in (*range(0x2F00, 0x2FD6), *range(0xF900, 0xFAD0)) if unicodedata.normalize("NFKC", chr(code)) != chr(code)})
_RADICALS.update({0x2212: "-", 0x00AD: "-", 0x2010: "-", 0x2011: "-"})
_SILENT = frozenset("\u200b\u200c\u200d\u2060\ufeff")

MIDDLE, TOP, BOTTOM = "middle", "top", "bottom"


@contextmanager
def headings(on):
    """Read headings with the PDF vocabulary while a PDF is parsed."""
    token = _ACTIVE.set(bool(on))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def reading():
    """Whether a PDF is being parsed as its tables."""
    return _ACTIVE.get()


def heading_field(base):
    """The field a heading names under the PDF vocabulary, while a PDF is parsed."""
    return HEADINGS.get(base) if _ACTIVE.get() else None


@lru_cache(4096)
def field(heading):
    """The field one heading names, as the table import will read it."""
    from . import table_import, table_structure_reading
    with table_structure_reading.reading(True, ""), headings(True):
        found = table_import._candidates([heading], table_import.VOUCHER_REFERENCE_XLS_PROFILE)
    return next(iter(found), None)


_MONEY_FIELDS = frozenset(("amount", "income_amt", "expense_amt", "balance", "balance_before"))


def _money_heading(heading):
    return field(heading) in _MONEY_FIELDS or bool(re.search(r"余额|金额|发生额", heading))


def _key(heading):
    """Whether a cell under this heading may change money, time, direction or identity."""
    return _money_heading(heading) or field(heading) not in (None, "summary", "channel", "trade_no")


class Word:
    """Adjacent characters of one line."""
    __slots__ = ("text", "lefts", "rights", "objects", "doubt")

    def __init__(self, glyphs):
        self.text = "".join(glyph[0] for glyph in glyphs)
        self.lefts, self.rights = [glyph[1] for glyph in glyphs], [glyph[2] for glyph in glyphs]
        self.objects = [glyph[3] for glyph in glyphs]
        self.doubt = any(glyph[4] or glyph[0] == "\ufffd" for glyph in glyphs)

    x0 = property(lambda self: self.lefts[0])
    x1 = property(lambda self: self.rights[-1])

    def split(self, cuts):
        """The parts between character indices ``cuts``."""
        glyphs = [(char, left, right, item, self.doubt) for char, left, right, item in
                  zip(self.text, self.lefts, self.rights, self.objects)]
        bounds = [0, *cuts, len(glyphs)]
        return [Word(glyphs[start:end]) for start, end in zip(bounds, bounds[1:]) if end > start]


class Line:
    __slots__ = ("y", "size", "words")

    def __init__(self, y, size, words):
        self.y, self.size, self.words = y, size, words

    @property
    def text(self):
        return _spaced(self.words, self.size)


def _spaced(words, size):
    """Words of one line as text, with one blank where the page leaves one."""
    text, last = "", None
    for word in words:
        if last is not None and word.x0 - last > 0.12 * size:
            text += " "
        text += word.text
        last = word.x1
    return text


def _overprinted(words, size):
    """Mark the characters of two strings printed through each other: whose each one is, the page no longer says."""
    flat = [(row, at) for row, word in enumerate(words) for at in range(len(word))]
    last, marked = {}, set()
    for index, (row, at) in enumerate(flat):
        glyph = words[row][at]
        before = last.get(glyph[3])
        if before is not None and index - before > 1:
            above = words[flat[before][0]][flat[before][1]]
            if glyph[1] - above[2] < 0.3 * size:
                marked.update(range(before, index + 1))
        last[glyph[3]] = index
    for index in marked:
        row, at = flat[index]
        words[row][at] = (*words[row][at][:4], True, words[row][at][5])
    return words


def _lines(page):
    runs = sorted(page["runs"], key=lambda run: run[1])
    groups = []
    for run in runs:
        if groups and run[1] - groups[-1][0] <= 0.22 * min(run[2], groups[-1][1]):
            groups[-1][2].append(run)
        else:
            groups.append((run[1], run[2], [run]))
    result = []
    for y, _size, members in groups:
        glyphs = []
        for text, _y, size, item, faint, lefts, rights in members:
            for char, left, right in zip(text, lefts, rights):
                if char not in _SILENT:
                    glyphs.append((_RADICALS.get(ord(char), char), left, right, (item, size), bool(faint), size))
        glyphs.sort(key=lambda glyph: (glyph[1], glyph[2]))
        size = max(sorted(glyph[5] for glyph in glyphs)[len(glyphs) // 2], 1.0)
        words, current, struck = [], [], {}
        for glyph in glyphs:
            if glyph[0].isspace():
                if current:
                    words.append(current)
                current = []
                continue
            if current:
                last = current[-1]
                wide = max(min(last[2] - last[1], glyph[2] - glyph[1]), 0.1)
                overlap = last[2] - glyph[1]
                if glyph[0] == last[0] and glyph[1] - last[1] <= 0.3 * wide:
                    struck.setdefault((last[3], glyph[3]), []).append(current)
                    continue  # The same character struck twice for a bold face.
                if overlap > (0.5 if glyph[3] == last[3] else 0.25) * wide:
                    # Two different characters on one place: neither is certain.
                    glyph = (*glyph[:4], True, glyph[5])
                    current[-1] = (*last[:4], True, last[5])
                elif -overlap > 0.3 * min(last[5], glyph[5]):
                    words.append(current)
                    current = []
            current.append(glyph)
        if current:
            words.append(current)
        for (first, second), places in struck.items():
            # Only a whole string struck again is a bold face; one shared character is two strings run together.
            if len(places) < min(sum(glyph[3] == item and not glyph[0].isspace() for glyph in glyphs) for item in (first, second)):
                for place in places:
                    place[:] = [(*glyph[:4], True, glyph[5]) for glyph in place]
        if words:
            result.append(Line(y, size, [Word(word) for word in _overprinted(words, size)]))
    return result


def _cluster(values, width=1.5):
    groups = []
    for value in sorted(values):
        if groups and value - groups[-1][-1] <= width:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [sum(group) / len(group) for group in groups]


def _join_rules(rules, vertical):
    """Collinear pieces of one drawn line as one: ``[position, start, end]``."""
    pieces = sorted([rule[1], rule[2], rule[3]] for rule in rules if rule[0] == vertical)
    tracks = []
    for position, start, end in pieces:
        if tracks and position - tracks[-1][0] <= 1.0:
            tracks[-1][1].append((start, end))
        else:
            tracks.append((position, [(start, end)]))
    result = []
    for position, spans in tracks:
        spans.sort()
        current = list(spans[0])
        for start, end in spans[1:]:
            if start - current[1] <= 3.0:
                current[1] = max(current[1], end)
            else:
                result.append((position, *current))
                current = [start, end]
        result.append((position, *current))
    return result


class _Header:
    __slots__ = ("names", "spans", "edges", "top", "bottom")

    def __init__(self, names, spans, edges, top, bottom):
        self.names, self.spans, self.edges, self.top, self.bottom = names, spans, edges, top, bottom


def _merge_letters(words):
    """Join a heading set with wide letter spacing (摘　要): single characters whose join is a heading."""
    result, index = [], 0
    while index < len(words):
        for size in (4, 3, 2):
            part = words[index:index + size]
            if (len(part) == size and all(len(word.text) == 1 and _CJK.match(word.text) for word in part)
                    and (size == 2 or field("".join(word.text for word in part)))):
                joined = "".join(word.text for word in part)
                if field(joined) or size == 2 and joined in ("序号", "钞汇", "储种", "地区", "柜员", "网点", "渠道"):
                    result.append((joined, part[0].x0, part[-1].x1))
                    index += size
                    break
        else:
            result.append((words[index].text, words[index].x0, words[index].x1))
            index += 1
    return result


def _heading_cells(lines, edges):
    """The heading texts of up to three lines, by ruled column or by overlap."""
    pieces = []
    for line in lines:
        for text, left, right in _merge_letters(line.words):
            pieces.append((left, right, line.y, text, line.size))
    if edges:
        cells = [[] for _ in range(len(edges) - 1)]
        for piece in pieces:
            middle = (piece[0] + piece[1]) / 2
            for index, (left, right) in enumerate(zip(edges, edges[1:])):
                if left <= middle < right:
                    cells[index].append(piece)
                    break
            else:
                return None
        spans = [(left, right) for left, right in zip(edges, edges[1:])]
    else:
        cells, spans = [], []
        for piece in sorted(pieces):
            if cells and piece[0] < spans[-1][1] - 0.3:
                cells[-1].append(piece)
                spans[-1] = (spans[-1][0], max(spans[-1][1], piece[1]))
            elif (cells and len(lines) == 1 and piece[0] - spans[-1][1] <= 0.6 * piece[4]
                  and re.fullmatch(r"[A-Za-z()/. ]+", piece[3]) and re.search(r"[A-Za-z.]$", cells[-1][-1][3])):
                cells[-1].append(piece)  # The next word of an English heading.
                spans[-1] = (spans[-1][0], piece[1])
            elif (cells and len(lines) == 1 and piece[0] - spans[-1][1] <= 0.6 * piece[4]
                  and re.match(r"[A-Za-z(（]", piece[3]) and not re.fullmatch(r"[\u3400-\u9fff]+", piece[3])):
                cells[-1].append(piece)  # 交易日期 Date, 金额 (元).
                spans[-1] = (spans[-1][0], piece[1])
            else:
                cells.append([piece])
                spans.append((piece[0], piece[1]))
    names = []
    for cell in cells:
        cell.sort(key=lambda piece: (round(piece[2], 1), piece[0]))
        text, last = "", None
        for _left, _right, y, value, _size in cell:
            if text and y == last and re.search(r"[A-Za-z]$", text) and re.match(r"[A-Za-z]", value):
                text += " "
            elif text and _CJK.search(text) and re.match(r"[A-Za-z]", value):
                text += "\n"
            text += value
            last = y
        names.append(text)
    # A bilingual heading keeps its Chinese half, where most headings are bilingual.
    halves = [name.split("\n", 1)[0] if "\n" in name else name for name in names]
    bilingual = sum("\n" in name for name in names)
    names = halves if bilingual * 2 >= sum(bool(name) for name in names) else [name.replace("\n", "") for name in names]
    return names, spans


def _score(names):
    kinds = [field(name) for name in names if name]
    if (len([name for name in names if name]) < 3 or "trade_time" not in kinds
            or not {"amount", "income_amt", "expense_amt"} & set(kinds)
            or any(_DATE.search(name) or _MONEY.fullmatch(name) for name in names)):
        return 0
    return sum(kind is not None for kind in kinds)


def _find_header(lines, verticals, start=0):
    """``(first line, last line, header)`` of the next heading at or below ``start``."""
    for first in range(start, len(lines)):
        best = None
        for count in (1, 2, 3):
            band = lines[first:first + count]
            if len(band) < count or count > 1 and band[-1].y - band[-2].y > 2.2 * band[-1].size:
                break
            if any(_DATE.search(line.text) or re.search(r"[:：]", line.text) for line in band):
                break
            if count > 1 and _FOREIGN.fullmatch(band[-1].text) and _CJK.search(band[0].text):
                break  # The same heading in a second language, taken below.
            if not any(re.search(r"[日时⽇]|date|time", line.text, re.I) for line in band):
                continue
            xs = _cluster([x for x, top, bottom in verticals
                           if top <= band[0].y and bottom >= band[-1].y - 0.8 * band[-1].size])
            edges = xs if len(xs) >= 4 else None
            cells = _heading_cells(band, edges)
            if cells is None:
                continue
            score = _score(cells[0])
            if score and (best is None or score > best[0]):
                best = score, first + count - 1, cells, edges
        if best is None:
            continue
        _score_, last, (names, spans), edges = best
        # A second language, a unit or a wrapped end printed right under the heading belongs to it.
        while last + 1 < len(lines):
            line, above = lines[last + 1], lines[last]
            # Half the headings must have one: a foreign name wrapped in the first row stands under its own only.
            named = [span for span, name in zip(spans, names) if name]
            below = sum(any(word.x0 < right and word.x1 > left for word in line.words) for left, right in named)
            if (line.y - above.y <= 2.2 * above.size and below >= max(3, len(named) / 2)
                    and _FOREIGN.fullmatch(line.text) and _CJK.search("".join(names))):
                spans = _widened(spans, line) if not edges else spans
                last += 1
                continue
            if (line.y - above.y > 2.0 * above.size or re.search(r"\d", line.text)
                    or not all(any(word.x0 < right and word.x1 > left for left, right in spans) for word in line.words)):
                break
            if edges or not re.fullmatch(r"[(（]?(?:单位[:：]?)?(?:人民币)?元[)）]?", line.text):
                break
            last += 1
        if edges:
            keep = [index for index, name in enumerate(names) if name]
            # An unnamed ruled column stays: a value under it must not move to a neighbour.
            names = [name if index in keep else "" for index, name in enumerate(names)]
        return first, last, _Header(names, spans, edges, lines[first].y - lines[first].size, lines[last].y)
    return None


def _widened(spans, line):
    """Heading spans with the second-language words printed under them, where each clearly belongs to one."""
    groups = []
    for word in line.words:
        if groups and word.x0 - groups[-1][1] <= 0.6 * line.size:
            groups[-1][1] = word.x1
        else:
            groups.append([word.x0, word.x1])
    owners = [[index for index, span in enumerate(spans) if left < span[1] and right > span[0]] for left, right in groups]
    if any(len(owner) != 1 for owner in owners):
        return spans
    result = list(spans)
    for (left, right), [owner] in zip(groups, owners):
        result[owner] = min(result[owner][0], left), max(result[owner][1], right)
    return result


class _Row:
    __slots__ = ("cells", "page", "line", "y", "doubt", "continued")

    def __init__(self, cells, page, y, doubt=None):
        self.cells, self.page, self.line, self.y, self.doubt, self.continued = cells, page, 0, y, doubt, False


class _Table:
    def __init__(self, header, preamble, above, page):
        self.names, self.preamble = header.names, preamble
        self.accounts, self.numbers, self.ledger = _statement_account(above), _statement_numbers(above), _statement_ledger(above)
        self.first_page = self.last_page = page
        self.segments, self.notes, self.holds = [], [], []
        self.extents = {}
        self.seen = set()
        self.banks = set()
        self.said, self.switches = set(), []  # Lines that may name an owner; where a new one stands among the rows.

    def owner(self, line, number, new=True, alone=True):
        """Mark where a line not said before may name another ledger; it matters only where the balances break.

        A line that stands ``alone``, no foot of the page and no cell going on, counts unless its words
        are known to name none; any other only when it says so.
        """
        if _page_line(line.text) or re.search(r"对方|对手", line.text):
            return
        rest = line.text
        for bank in self.banks:  # The bank named before, with its branch; a new one is new.
            rest = re.sub(re.escape(bank) + r"(?:股份有限公司|有限责任公司)?(?:\s*[\u3400-\u9fff]{2,8}[分支]行)*", " ", rest)
        self.banks.update(_BANK.findall(line.text))
        if not _NEW_OWNER.match(line.text) and (not alone or not _OWNER_WORDS.search(line.text) and (
                _HINT.match(line.text) or not re.search(r"\w", _NO_OWNER.sub(" ", rest)))):
            return
        said = re.sub(r"[\s:：]", "", line.text)
        if said not in self.said:
            self.said.add(said)
            if new:
                self.switches.append((number, line.y))

    def hold(self, reason):
        if reason not in self.holds:
            self.holds.append(reason)


class _Entry:
    """One data line cut into columns."""
    __slots__ = ("y", "size", "cells", "doubts", "money", "date", "run_on", "ruled")

    def __init__(self, line, cells, doubts, header, ruled):
        self.y, self.size, self.doubts = line.y, line.size, doubts
        texts = {column: _spaced(words, line.size) for column, words in cells.items()}
        # One page's characters are let go here: a long original keeps texts and edges only.
        self.cells = {column: (text, cells[column][0].x0, cells[column][-1].x1) for column, text in texts.items()}
        # Digits that may have run over from another column make no row of their own.
        self.money = any(_money_heading(header.names[column]) and column not in doubts and _NUMBER.fullmatch(text.replace(" ", ""))
                         for column, text in texts.items())
        self.date = any(field(header.names[column]) == "trade_time" and _DATE.fullmatch(text)
                        for column, text in texts.items())
        # Digits right after a date may be its hour, given to the next column.
        self.run_on = {column for column in texts if field(header.names[column]) == "trade_time"
                       and any(text[:1].isdigit() and -0.3 <= left - self.cells[column][2] <= 0.9 * line.size
                               for text, left, _right in self.cells.values())}
        self.ruled = ruled


def _priced(line):
    return any(_MONEY.fullmatch(word.text) for word in line.words)


def _counted(text):
    """A page number in digits or in Chinese, 十二."""
    if text.isdigit():
        return int(text)
    tens, _ten, ones = text.rpartition("十")
    digits = "零一二三四五六七八九"
    return (digits.find(tens) if tens else 1 if _ten else 0) * 10 + (digits.find(ones) if ones else 0)


def _page_line(text):
    """Whether a line says nothing but which page this is."""
    rest = _PAGE_SHARE.sub("", _PAGE_ALL.sub("", _PAGE_AT.sub("", text)))
    return rest != text and _PAGE_REST.fullmatch(rest) is not None or re.fullmatch(r"[-—]\s*\d{1,4}\s*[-—]", text) is not None


# A date with a clock only where it reads as one: 2024-01-02 1234 is a day and an amount.
_DAY = re.compile(r"(?:19|20)\d{2}(?:[-/.年]\d{1,2}[-/.月]\d{1,2}(?!\d)日?|(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?:\d{6}(?!\d))?)"
                  r"(?:[T\s]*\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?)?")
_DAY_WORD = re.compile(rf"(?<!\d)(?:{_DAY.pattern})(?!\d)")
# A period, or a date behind its own label: when the statement was printed or what it spans, no row's date.
_SPAN = re.compile(rf"{_DAY.pattern}\s*(?:至|到|[-—–~～]+)\s*{_DAY.pattern}")
_NAMED_DATE = re.compile(rf"(?:(?:日期?|期间|区间|时间|(?i:date|time|period))\s*[:：]|(?:^|\s)(?:截[止至]|打印于)|(?:^|\s)[\u3400-\u9fff]{{0,4}}(?:日期|时间|期间|区间)"
                         rf"|(?:^|\s)(?:交易|查询|起止|明细)(?:日期|时间)?(?:期间|区间|范围))\s*{_DAY.pattern}")
_NAMED_NUMBER = re.compile(r"[:：][^\s:：]+|(?:余额|笔数|条数|总数|记录数|页数?|[号户码])\s*[:：]\s*\S+|(?:笔数|条数|总数|记录数|电话|热线|[\u3400-\u9fff]号)\s*\d+|第\s*\d+\s*次|\d+\s*[笔条份页](?=\s|$|[,，;；。])")


# Under a known heading the columns tell a teller's number from an amount.
_TELLER = re.compile(r"(?:柜员|操作员|网点|机构|客服|版本)\s*[A-Za-z]?\d+(?=\s|$)")
_NAMES_AMOUNT = re.compile(r"[:：]$|(?:收入|支出|借方|贷方|转入|转出|存入|支取|余额|结余|结转|额度|[合总累小]计|总额|金额|发生额|净额|差额|收支差|[入出取存]额|流[入出]|笔数|(?i:credits?|debits?|withdrawals?|deposits?|balance|total))"
                           r"(?:[(（][^)）]{1,6}[)）])?$")
# What a box of sums names beside its amounts, and of these what covers a time.
_BOX_MORE = re.compile(r"^(?:[(（][^)）]{1,6}[)）]|(?!(?i:.*(?:date|day|time)))[A-Za-z./&]+)$")
_BOX_NAME = re.compile(r"币\s*种|货币|[账帐卡]\s*号|户\s*名|项目|类型|储种|钞汇|[笔次]数|利息|可用|冻结|额$|^(?:本期|本页|总)$|" + _BOX_MORE.pattern)
_BOX_TIME = re.compile(r"月份|期间|周期|(?:起|止|始|束)(?:日期?|时间)$")
_BOX_DAY = re.compile(_DAY_WORD.pattern + r"|^\d{1,2}([-/])\d{1,2}(?:\1\d{2,4})?$|^\d{1,2}\.\d{1,2}\.\d{2,4}$|\d{1,2}月\d{1,2}日|^\d{1,2}[-/ ]?[A-Za-z]{3}[-/ ]?\d{2,4}$")
# 0105 and 240105 may be days or numbers; beside amounts they are taken for days.
_SHORT_DAY = re.compile(r"(?:\d{2})?(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])")
_BOX_MONEY = re.compile(r"(?:人民币|CNY|RMB|[¥￥])?\s*(?:[-－—]+|(?P<number>[+-]?[\d,]+(?:\.\d+)?))?\s*[元笔次]?")
_NAMES_NUMBER = re.compile(r"(?:余额|结余|金额|发生额|[合总]计|总额|[笔条总页]数|[号户码])\s*[:：]$")


def _ledger_text(text):
    """Whether a line of text states an unlabelled date and an unlabelled number, as a ledger row does."""
    text = _NAMED_DATE.sub(" ", _SPAN.sub(" ", text))
    if not (found := list(_DAY_WORD.finditer(text))):
        return False
    for match in reversed(found):
        text = f"{text[:match.start()]} {text[match.end():]}"
    if any(_MONEY.fullmatch(word) for word in text.split()):
        return True
    text = _NAMED_NUMBER.sub(" ", _PAGE_SHARE.sub(" ", _PAGE_ALL.sub(" ", _PAGE_AT.sub(" ", _CLOCK.sub(" ", text)))))
    # 00123 is a teller's or a voucher's number, and twelve digits are an account's.
    return any(_NUMBER.fullmatch(word.removesuffix("元")) and not re.match(r"0\d|\d{12}", word) or re.search(r"\d\.\d{2}(?!\d)", word)
               for word in text.split())


def _row_like(line, header=None):
    """Whether a line reads as a ledger row, by its words or by the columns it stands in.

    Such a line is a row or it holds the original; it never goes aside as a statement or a page's foot.
    """
    if _ledger_text(line.text if header is None else _TELLER.sub(" ", line.text)):
        return True
    if header is None:
        return False
    under = lambda word, wanted: any(name and wanted(name) and _overlaps(word, span) for name, span in zip(header.names, header.spans))
    return (_dayed(line) and any(_DAY_WORD.match(word.text) and under(word, lambda name: field(name) == "trade_time") for word in line.words)
            and any(_NUMBER.fullmatch(word.text) and under(word, _money_heading) and not (above and _NAMES_NUMBER.search(above.text))
                    for above, word in zip([None, *line.words], line.words)))


def _dayed(line):
    """Whether a line names a day that is neither labelled nor part of a period."""
    return _DAY_WORD.search(_NAMED_DATE.sub(" ", _SPAN.sub(" ", line.text))) is not None


def _box_values(names, line):
    """Whether every word of a line is a value under its name in a box of sums, and one of them a sum."""
    slack, sums, days, ended, apart = 2 * line.size, 0, 0, False, ("至", "到", "~", "－", "—", "-")
    for before, word in zip([None, *line.words], line.words):
        over = [name.text for name in names.words if name.x0 < word.x1 + slack and name.x1 > word.x0 - slack]
        sum_named = any(_NAMES_AMOUNT.search(name) for name in over)
        value = _BOX_MONEY.fullmatch(word.text)
        if (found := len(_BOX_DAY.findall(word.text))) or _SHORT_DAY.fullmatch(word.text) and not sum_named:
            if not any(_BOX_TIME.search(name) for name in over) and (before is None or before.text not in apart):
                return False
            days += max(found, 1)
            ended = ended or any(re.search(r"(?:止|束)(?:日期?|时间)$", name) for name in over)
        elif word.text in apart and days:
            continue
        elif value and over:
            sums += value["number"] is not None and sum_named
        # A line of values may have its own name at the left: 支出, 笔数.
        elif not (any(_BOX_NAME.search(name) or _BOX_TIME.search(name) for name in over)
                  or not over and (_NAMES_AMOUNT.search(word.text) or _BOX_NAME.search(word.text))):
            return False
    # A period has two ends and a box is made up to a day; any other day alone would be a row's.
    return sums > 0 and (not days or days > 1 or ended)


def _box(names, lines):
    """How many of the lines under a line of names make a box of sums with it: every name is a sum's or tells whose or of
    what time it is, and every value stands under its name. Another date's name makes it a table's heading."""
    if (len(names.words) < 2 or not any(_NAMES_AMOUNT.search(word.text) for word in names.words)
            or not all(any(kind.search(word.text) for kind in (_NAMES_AMOUNT, _BOX_NAME, _BOX_TIME)) for word in names.words)
            or any(field(word.text) == "trade_time" for word in names.words)):
        return 0
    # The unit or the English may stand on a line of its own.
    dated = any(_BOX_TIME.search(word.text) for word in names.words)
    start = 1 if lines and all(_BOX_MORE.search(word.text) or dated and re.fullmatch(r"[A-Za-z./&]+", word.text)
                               for word in lines[0].words) else 0
    end, above = start, lines[0] if start else names
    # Only the first line of values may hold dates: a dated line further down may be a row.
    while (end < len(lines) and lines[end].y - above.y <= 3 * above.size and _box_values(names, lines[end])
           and not (end > start and any(_BOX_DAY.search(word.text) for word in lines[end].words))):
        end, above = end + 1, lines[end]
    return end if end > start else 0


def _boxes(lines):
    found = set()
    for index, names in enumerate(lines):
        if count := _box(names, lines[index + 1:]):
            found.update(id(line) for line in lines[index:index + 1 + count])
    return found


def _row_part(line, header):
    """Whether a line reads as part of a row set on several lines: bare amounts, or a bare date in the date's column."""
    if _note_kind(line) is not None:
        return False
    amounts = [(before, word) for before, word in zip([None, *line.words], line.words) if _MONEY.fullmatch(word.text)]
    if len(amounts) >= 2 and not all(before and _NAMES_AMOUNT.search(before.text) for before, _word in amounts):
        return True
    return header is not None and _dayed(line) and not _FOOTER.search(line.text) and any(
        name and field(name) == "trade_time" and _DAY_WORD.match(word.text) and _overlaps(word, span)
        for word in line.words for name, span in zip(header.names, header.spans))


def _stands_alone(line, header):
    """Whether a line among the rows begins with words where only a day, an amount or nothing is written: no cell going on."""
    word = line.words[0]
    if not re.search(r"[A-Za-z$\u3400-\u9fff]|^0\d{2,3}$", word.text) or any(_MONEY.fullmatch(word.text) for word in line.words):
        return False
    touched = [field(name) if name else None for name, span in zip(header.names, header.spans) if _overlaps(word, span)]
    return not touched or all(name in ("trade_time", "amount", "income_amt", "expense_amt", "balance") for name in touched)


def _strayed(lines):
    """The lines of a page that were not read and yet may state a row: a day and an amount, however either is written,
    on one line or on lines close under each other."""
    found = []
    for index, line in enumerate(lines):
        near = [line]
        for below in lines[index + 1:index + 3]:
            if below.y - near[-1].y > 2.2 * max(below.size, near[-1].size):
                break
            near.append(below)
        text = " ".join(one.text for one in near)
        if _ledger_text(_TELLER.sub(" ", text)) and not any(_FOOTER.search(one.text) or _note_kind(one) for one in near) or _any_day(line.text):
            found.append(line)
    return found


def _any_day(text):
    """Whether a line has an amount or two numbers beside a day of any spelling, neither under a label."""
    for pattern in (_SPAN, _NAMED_DATE, _TELLER, _CLOCK, _PAGE_AT, _PAGE_ALL, _PAGE_SHARE, _NAMED_NUMBER):
        text = pattern.sub(" ", text)
    words = [word for before, word in zip(["", *text.split()], text.split()) if not re.search(r"[:：]$|日期?$|时间$", before)]
    days = [word for word in words if _BOX_DAY.search(word)]
    others = [word for word in words if word not in days]
    if any(_MONEY.fullmatch(word) for word in others):
        return bool(days) or any(_SHORT_DAY.fullmatch(word) for word in others)
    return bool(days) and sum(_NUMBER.fullmatch(word) is not None and not re.match(r"0\d|\d{12}", word) for word in others) > 1


def _ledger_aside(lines):
    """Whether lines of text left out of a page hold a row, set on one line or on several."""
    if any(_ledger_text(" ".join(lines[index:index + 3])) for index in range(len(lines))):
        return True
    return (any(re.search(r"\d\.\d{2}(?!\d)", text) for text in lines)
            and any(_DAY_WORD.search(_NAMED_DATE.sub(" ", _SPAN.sub(" ", text))) for text in lines))


def _note_kind(line):
    if any(_CLOCK.fullmatch(word.text) for word in line.words):
        return None
    # The line says what it is in its first words; the same characters in a remark further on do not.
    for text in (line.text.strip(), line.words[0].text):
        text = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", text)
        for pattern, kind in ((_CARRY_IN, "carry_in"), (_CARRY_OUT, "carry_out"), (_OPENING, "opening"),
                              (_CLOSING, "closing"), (_LONGER, "longer"), (_PAGE_TOTAL, "page_total"), (_TOTAL, "total")):
            if pattern.match(text):
                return kind
    return None


def _cut(line, header, verticals):
    """Ruled columns: words go to the column they stand in, cut where a rule passes between characters."""
    own = [x for x, top, bottom in verticals if top <= line.y and bottom >= line.y - 0.6 * line.size]
    cells, doubts = {}, {}
    edges = header.edges
    ruled = sum(any(abs(x - edge) <= 1.5 for x in own) for edge in edges)
    if ruled < len(edges) - 1:
        return None
    for before, word in zip(line.words, line.words[1:]):
        if (before.objects[-1] == word.objects[0] and word.x0 - before.x1 <= 0.8 * line.size
                and any(before.x1 - 0.5 < edge < word.x0 + 0.5 for edge in edges)):
            before.doubt = word.doubt = True
    for word in line.words:
        cuts = []
        for edge in edges:
            if word.x0 + 0.5 < edge < word.x1 - 0.5:
                index = next((i for i, (left, right) in enumerate(zip(word.lefts, word.rights)) if (left + right) / 2 >= edge), None)
                straddled = any(left + 0.25 * (right - left) < edge < right - 0.25 * (right - left)
                                for left, right in zip(word.lefts, word.rights))
                if index and index not in cuts:
                    cuts.append(index)
                # A rule through one string, or characters set on without a gap: it may belong whole to either side.
                if straddled or index and (word.objects[index] == word.objects[index - 1]
                                           or word.lefts[index] - word.rights[index - 1] < 0.1 * line.size):
                    word.doubt = True
        for part in word.split(cuts) if cuts else [word]:
            middle = (part.x0 + part.x1) / 2
            column = next((i for i, (left, right) in enumerate(zip(edges, edges[1:])) if left <= middle < right), None)
            if column is None:
                if middle < edges[0] - 1 or middle > edges[-1] + 1:
                    return None
                column = 0 if middle < edges[0] else len(edges) - 2
            cells.setdefault(column, []).append(part)
            if part.doubt and any(_key(header.names[index]) for index in
                                  range(max(column - 1, 0), min(column + 2, len(header.names)))):
                doubts[column] = "字压在竖线上或无法读清"
    return cells, doubts


def _overlaps(word, span):
    """Whether a word stands under a span, not merely grazes its edge."""
    shared = min(word.x1, span[1]) - max(word.x0, span[0])
    return shared > max(0.3, 0.15 * min(word.x1 - word.x0, span[1] - span[0]))


def _place(lines, header, extents):
    """Unruled columns: assign every word of a page's data lines by the page's own blank bands."""
    spans = header.spans
    words = [(line, word) for line in lines for word in line.words]
    # A word that reaches into two headings is cut where the page began a new string.
    pieces = []
    for line, word in words:
        touched = [index for index, span in enumerate(spans) if _overlaps(word, span)]
        if len(touched) > 1:
            cuts = [index for index in range(1, len(word.objects)) if word.objects[index] != word.objects[index - 1]]
            parts = word.split(cuts) if cuts else [word]
            if 1 < len(parts) and (len(parts) <= len(touched)
                                   or all(sum(_overlaps(part, span) for span in spans) <= 1 for part in parts)):
                pieces.extend((line, part) for part in parts)
                continue
        pieces.append((line, word))
    blocks = []
    marks = sorted([(word.x0, word.x1, None) for _line, word in pieces]
                   + [(left, right, index) for index, (left, right) in enumerate(spans)], key=lambda mark: mark[:2])
    for left, right, index in marks:
        if blocks and left < blocks[-1][1] - 0.3:
            blocks[-1][1] = max(blocks[-1][1], right)
        else:
            blocks.append([left, right, []])
        if index is not None:
            blocks[-1][2].append(index)
    filled = {block[2][0] for block in blocks if len(block[2]) == 1
              and any(_overlaps(word, block) for _line, word in pieces)}
    result, spill = {}, []
    for line, word in pieces:
        block = next(block for block in blocks if block[0] <= word.x0 + 0.01 and word.x1 <= block[1] + 0.01)
        column, doubt = None, False
        if len(block[2]) == 1:
            column = block[2][0]
        elif block[2]:
            touched = [index for index in block[2] if _overlaps(word, spans[index])]
            if len(touched) == 1:
                column = touched[0]
            else:
                spill.append((line, word, touched or block[2], touched or block[2]))
                continue
        else:
            spill.append((line, word, *_neighbours(block, spans, filled)))
            continue
        result.setdefault(id(line), []).append((column, word, doubt))
        extents.setdefault(column, [word.x0, word.x1])
        extents[column] = [min(extents[column][0], word.x0), max(extents[column][1], word.x1)]
    for line, word, choices, sides in spill:
        beside = _written_beside(line, word, choices if len(choices) > 1 else sides, result.get(id(line), ()))
        known = [index for index in choices if index in extents and _overlaps(word, extents[index])]
        aligned = [index for index in choices if index in extents and (
            abs(word.x0 - extents[index][0]) <= 0.8 or abs(word.x1 - extents[index][1]) <= 0.8)]
        # A word over two headings that begins just where one of them begins is that one's, run over the next.
        headed = [index for index in choices if _overlaps(word, spans[index]) and abs(word.x0 - spans[index][0]) <= 0.8]
        vacant = []
        if _MONEY.fullmatch(word.text):
            # One amount a cell: of the headings it may stand under, one still without its own.
            taken = {column for column, _word, _doubt in result.get(id(line), ())}
            vacant = [index for index in sides if _money_heading(header.names[index]) and index not in taken]
        if len(vacant) == 1:
            column, doubt = vacant[0], False
        elif len(headed) == 1:
            column, doubt = headed[0], False
        elif beside is not None:
            column, doubt = beside, False
        elif len(choices) == 1:
            # The empty heading takes it only when nothing beside it could own it as well.
            column = choices[0]
            doubt = (len(sides) > 1 and any(_key(header.names[index]) for index in sides)
                     and any(-1 < max(word.x0 - other.x1, other.x0 - word.x1) <= 1.4 * line.size
                             for placed, other, _doubt in result.get(id(line), ()) if placed in sides and placed != column))
        elif len(known) == 1 or len(aligned) == 1:
            column = (known if len(known) == 1 else aligned)[0]
            # A heading nothing stands under yet has shown no place of its own to rule it out by.
            doubt = any(index not in extents and _key(header.names[index]) for index in choices if index != column)
        else:
            column = min(choices, key=lambda index: max(spans[index][0] - word.x1, word.x0 - spans[index][1]))
            doubt = any(_key(header.names[index]) for index in choices)
        result.setdefault(id(line), []).append((column, word, doubt))
    return result


def _left_edges(placed):
    """Where the cells of each column mostly begin on this page, and whether that shows a left-aligned column."""
    starts = {}
    for words in placed:
        cells = {}
        for column, word, _doubt in words:
            left, right = cells.get(column, (word.x0, word.x1))
            cells[column] = min(left, word.x0), max(right, word.x1)
        for column, cell in cells.items():
            starts.setdefault(column, []).append(cell)
    result = {}
    for column, cells in starts.items():
        middle = sorted(cells)[len(cells) // 2][0]
        ends = [right for left, right in cells if abs(left - middle) <= 0.6]
        # Right-aligned or centred cells of one length share a start as well; those of several lengths do not.
        if len(cells) >= 3 and len(ends) >= 0.6 * len(cells):
            result[column] = middle, len(ends) >= 0.95 * len(cells) or max(ends) - min(ends) > 2
    return result


def _written_beside(line, word, choices, placed):
    """The column of the one neighbour this word is written on with, a blank apart, when the other side stands off."""
    near = []
    for column, other, _doubt in placed:
        gap = max(word.x0 - other.x1, other.x0 - word.x1)
        if column in choices and gap <= 0.7 * line.size:
            near.append((column, gap))
    others = [max(word.x0 - other.x1, other.x0 - word.x1) for other in line.words if other is not word]
    close = [gap for gap in others if 0 <= gap <= 1.4 * line.size]
    return near[0][0] if len(near) == 1 and len(close) == 1 else None


def _neighbours(block, spans, filled):
    """The headings a block without one may belong to: an empty neighbour first, else the near one."""
    left = max((index for index, span in enumerate(spans) if span[1] <= block[0] + 0.3), default=None)
    right = min((index for index, span in enumerate(spans) if span[0] >= block[1] - 0.3), default=None)
    sides = [index for index in (left, right) if index is not None]
    empty = [index for index in sides if index not in filled]
    return empty if len(empty) == 1 else sides, sides


def _statement_account(lines):
    return frozenset(match[1] for line in lines if not re.search(r"对方|对手", line.text)
                     for match in _ACCOUNT.finditer("  ".join(_statement_cells(line))) if not _DATE.fullmatch(match[1]))


def _statement_numbers(lines):
    """Numbers as long as an account under a label not known; a serial number or a printed time is none."""
    return {number for line in lines for cell in _statement_cells(line) if not _SERIAL.search(cell)
            for match in _LONG_NUMBER.finditer(cell) if not _DATE.fullmatch(number := match[0])}


def _statement_ledger(lines):
    """Currency, deposit kind and sub-account the lines name."""
    named = {}
    for line in lines:
        cells = _statement_cells(line)
        for match in _LEDGER_OF.finditer("  ".join(cells)):
            money = re.match(r"币种|货币|(?i:c)", match[1])
            named["币种" if money else match[1]] = "人民币" if money and re.match(r"人民币|(?i:cny|rmb)", match[2]) else match[2]
        # 美元 on its own, 美元活期明细, or behind the account number.
        for cell in cells:
            if match := _FOREIGN_MONEY.match(cell) or re.search(rf"(?:[\d*]|[活定]期)\s+(?:{_FOREIGN_MONEY.pattern})|单位\s*[:：]\s*(?:{_FOREIGN_MONEY.pattern})", cell):
                named.setdefault("币种", re.split(r"[\s:：]", match[0])[-1])
    return named


def _joined_groups(words, size):
    """``(text, left, right)`` of each word, an account printed in groups as one; and whether its end is unclear."""
    items, index, unclear = [], 0, False
    while index < len(words):
        word = words[index]
        text, right, index = word.text, word.x1, index + 1
        head = re.fullmatch(r"(.*[:：)）])?([A-Za-z]{0,6}[\d*]+)", text)
        if head is None or _DATE.fullmatch(head[2]):
            items.append((text, word.x0, right))
            continue
        before = f"{' '.join(item[0] for item in items[-3:])} {head[1] or ''}"
        named = re.search(_ACCOUNT_LABEL + "$", before) is not None
        after, last = [], right
        for following in words[index:]:
            if not re.fullmatch(r"[\d*]+", following.text) or _DATE.fullmatch(following.text) or following.x0 - last > 3 * size:
                break
            after.append((following.text, following.x0 - last, following.x1))
            last = following.x1
        follower = words[index + len(after)] if index + len(after) < len(words) else None
        if after and follower is not None and follower.x0 - last <= size and re.match(r"[笔条份页张年月日元/／]", follower.text):
            after.pop()
        count = len(re.sub(r"[^\d*]", "", head[2]))
        if named and count >= 12:
            # Parts of 19 digits together are most likely one card, also a little further apart.
            unclear |= bool(after) and count + len(after[0][0]) <= 21 and after[0][1] <= (2 if count + len(after[0][0]) == 19 else 0.8) * size
            after = []
        elif not named and not (count == 4 and len(after) > 1 and len(after[0][0]) == len(after[1][0]) == 4):
            after = []
        joined = []
        for group, gap, end in after:
            if joined and gap > 1.3 * after[0][1] + 0.1 * size:
                unclear |= gap <= 1.8 * after[0][1]
                break
            joined.append((group, end))
        total = count + sum(len(group) for group, _end in joined)
        if joined:
            plain = [count, *(len(group) for group, _end in joined)]
            # Behind a card's sixteen digits, 3 more or 4 are its own; 1, 0001 or 2024 may be a page or a year.
            tail = [group for group, _end in joined][3:]
            unclear |= named and (total < 12 or total > 30 or plain[:4] == [4] * 4 and bool(tail) and not (
                len(tail) == 1 and (plain[4] == 3 or plain[4] == 4 and not re.match(r"19|20|00", tail[0]))))
            text, right = text + "".join(group for group, _end in joined), joined[-1][1]
            index += len(joined)
        items.append((text, word.x0, right))
    return items, unclear


def _label_words(line):
    """The words of a line, with a label printed apart, 币　种：, as one."""
    words = []
    for word in line.words:
        if words and _CJK.fullmatch(words[-1].text) and re.match(r"[\u3400-\u9fff]{1,2}(?:[:：]|$)", word.text) and re.match(
                r"[账帐卡]号|户名|币种|货币|姓名|储种", words[-1].text + word.text):
            glyphs = [(*glyph, False) for part in (words[-1], word) for glyph in zip(part.text, part.lefts, part.rights, part.objects)]
            words[-1] = Word(glyphs)
        else:
            words.append(word)
    return words


def _statement_cells(line):
    """One line above the table as cells: words closer than a character read as one."""
    cells, last = [], None
    for text, left, right in _joined_groups(_label_words(line), line.size)[0]:
        gap = 0 if last is None else left - last
        if last is not None and gap <= 1.1 * line.size:
            cells[-1] += (" " if gap > 0.35 * line.size else "") + text
        else:
            cells.append(text)
        last = right
    merged = []
    for cell in cells:
        if merged and re.search(r"[:：]$", merged[-1]):
            merged[-1] += cell
        else:
            merged.append(cell)
    return [_CARD.sub(_undashed, cell) for cell in merged]


def _undashed(match):
    """A card's number without the dashes it is printed with; 11-0149… keeps the one that is its own."""
    digits = match[0].replace("-", "")
    return digits if _GROUPS.fullmatch(match[0]) or digits[0] == "6" and 16 <= len(digits) <= 19 else match[0]


def _statement_key(line):
    text = re.sub(r"\s", "", line.text)
    return text if re.search(r"[账帐卡户]号|单位|币|金额|元", text) else re.sub(r"\d", "#", text)


_LEFT_OUT = "有流水样的文字横置、隐藏或落在页面之外，没有读入"


class _Document:
    def __init__(self):
        self.tables, self.current, self.header = [], None, None
        self.loose, self.holds = [], []
        self.pages = self.pictures = self.characters = self.unmapped = self.hidden = 0
        self.numbered, self.read, self.headers = None, set(), []
        self.bare, self.strayed = [], None  # Pages with text and no row; the first with a line that reads as one.
        self.left, self.marks, self.covered, self.paper, self.boxes = [], None, [], None, set()

    def hold(self, reason):
        if reason not in self.holds:
            self.holds.append(reason)

    def add(self, page):
        number = self.pages = page["number"]
        self.unmapped += page["unmapped"]
        self.hidden += page["hidden"]
        lines = _lines(page)
        if page["unseen"]:
            self.hold(f"第 {number} 页有 {page['unseen']} 处文字缺少中文字体，读不出来")
        # What every page repeats is a watermark, and what stands beside it must be no row.
        self.marks = set(page["aside"]) if self.marks is None else self.marks & set(page["aside"])
        beside = [text for text in page["aside"] if text not in self.marks]
        if _ledger_aside(beside) or beside and page["turned"] and not lines:
            self.hold(f"第 {number} 页{_LEFT_OUT}")
        elif number == 1 and page["aside"] or _ledger_aside(page["aside"]) or page["turned"] and not lines:
            self.left.append((number, page["aside"]))
        rows = sum(len(table.segments) for table in self.tables)
        headers, self.boxes = [self.header], _boxes(lines)
        self.headers = headers
        self._page(number, page, lines)
        # Whatever became of a line that reads as a row, it is among the rows or the original waits.
        headers = [header for header in headers if header is not None] or [None]
        unread = [line for line in lines if id(line) not in self.read and id(line) not in self.boxes]
        strayed = [line for line in unread if any(_row_like(line, header) or _row_part(line, header) for header in headers)]
        if headers == [None] and len(dayed := [line for line in unread if _dayed(line) and not _FOOTER.search(line.text)]) > 1:
            strayed += dayed
        if strayed := strayed or _strayed(unread):
            self.strayed = self.strayed or number
            more = f"等 {len(strayed)} 行" if len(strayed) > 1 else ""
            self.hold(f"第 {number} 页有流水样的行没有读进表格：{strayed[0].text[:40]}{more}")
        self.read.clear()
        if lines and rows == sum(len(table.segments) for table in self.tables):
            self.bare.append(number)
        pictures = {tuple(picture) for picture in page["pictures"]}
        self.paper = pictures if self.paper is None else self.paper & pictures
        blank = [picture for picture in pictures if not any(picture[1] < line.y <= picture[2] for line in lines)]
        if lines and (page["picture"] > 0.3 or page["shapes"] > 300) and rows == sum(len(table.segments) for table in self.tables):
            self.pictures += 1
            self.hold(f"第 {number} 页主要是图片，图里的内容读不到")
        elif lines and sum(picture[0] for picture in blank) > 0.3:
            self.covered.append((number, blank))

    def _page(self, number, page, lines):
        self.characters += sum(len(word.text) for line in lines for word in line.words)
        if page["fields"]:
            self.hold(f"第 {number} 页有填在表单或批注里的内容，不在正文里，无法核对")
        if not lines:
            if page["picture"] > 0.02 or page["shapes"] > 20 or page["hidden"]:
                self.pictures += 1
                self.hold(f"第 {number} 页是图片，读不到文字")
            return
        self._page_number(number, lines)
        verticals, horizontals = _join_rules(page["rules"], 1), _join_rules(page["rules"], 0)
        position, resumes = 0, None  # Whether the page's next rows go on with the table; None before its first heading.
        while True:
            found = _find_header(lines, verticals, position)
            above = lines[position:found[0]] if found else lines[position:]
            if resumes is None and self.current is not None and not (found and self._heads_page(above)):
                # The page goes on with the last table before any heading of its own.
                split = self._page_top(above)
                if self._another_ledger(above[:split]):
                    self.hold(f"第 {number} 页换了账号或币种，却没有新的表头")
                self._statements(above[:split])
                end = self._next_statements(above, split) if found else len(above)
                self._body(number, above[split:end], self.header, verticals, horizontals, True)
                above = above[end:]
            elif resumes is not None:
                end = self._next_statements(above, 0) if found else len(above)
                self._body(number, above[:end], self.header, verticals, horizontals, resumes)
                above = above[end:]
            if not found:
                if self.current is None:
                    self.loose.extend(above)
                return
            resumes = self._open(number, above, found[2])
            position = found[1] + 1

    def _another_ledger(self, above):
        """Whether statement lines name another account, currency or sub-account than the running table's."""
        table, numbers = self.current, _statement_numbers(above)
        return bool(_statement_account(above) - table.accounts
                    or numbers and table.numbers and numbers.isdisjoint(table.numbers)
                    or any(table.ledger.get(label, "人民币" if label == "币种" else value) != value
                           for label, value in _statement_ledger(above).items()))

    def _next_statements(self, lines, start):
        """Where, above another heading, the running table ends and the next one's own statements begin."""
        last = max((index for index in range(start, len(lines)) if id(lines[index]) not in self.boxes and _row_like(lines[index], self.header)
                    or id(lines[index]) not in self.boxes and _priced(lines[index]) and _note_kind(lines[index]) is None and not _OWNER.search(lines[index].text)),
                   default=start - 1)
        for index in range(last + 1, len(lines)):
            line, above, kind = lines[index], lines[index - 1] if index else lines[index], _note_kind(lines[index])
            if (kind == "opening" or id(line) in self.boxes or _OWNER.search(line.text)
                    or kind is None and line.y - above.y > 2.2 * max(line.size, above.size)):
                return index
        return len(lines)

    def _heads_page(self, above):
        """Whether the lines above a page's first heading hold no data of the running table."""
        return not any(_row_like(line, self.header) or _row_part(line, None) for line in above if id(line) not in self.boxes)

    def _page_top(self, lines):
        """How many first lines of a page without a heading are its running head."""
        count = 0
        for line in lines:
            if (_page_line(line.text) or id(line) in self.boxes or not _row_like(line, self.header) and (
                    _statement_key(line) in self.current.seen or re.search(r"[:：]", line.text) and not _priced(line))):
                count += 1
            else:
                break
        return count

    def _page_number(self, number, lines):
        marks, totals = set(), set()
        for line in lines:
            if len(line.text) > 160 or _row_like(line, self.header):
                continue
            text = line.text.replace("頁", "页").replace("張", "张")
            for match in _PAGE_AT.finditer(text):
                marks.add(_counted(match[1] or match[4] or match[6] or match[8]))
                totals.update(int(total) for total in (match[2], match[3], match[5], match[7], match[9], match[10]) if total)
            totals.update(_counted(match[1] or match[2]) for match in _PAGE_ALL.finditer(text))
        if not marks:
            shares = {(int(match[1]), int(match[2])) for line in lines if not _priced(line)
                      for word in (line.text, line.words[-1].text) if (match := _PAGE_SHARE.fullmatch(word.strip("-—() （）")))}
            if len(shares) == 1 and 0 < min(shares)[0] <= min(shares)[1]:
                [(mark, total)] = shares
                marks, totals = {mark}, {total}
        if not marks and totals and self.numbered is None and number == 1:
            marks = {1}
        if len(marks) != 1:
            return
        mark = marks.pop()
        # A total said once holds until the numbering starts again.
        total = max(totals, default=self.numbered[2] if self.numbered is not None and mark != 1 else 0)
        if self.numbered is not None:
            page, last, _total = self.numbered
            if mark == 1:
                self._all_pages(number - 1)
            elif mark - last != number - page:
                self.hold(f"页码不连续：第 {number} 张写明第 {mark} 页，上一张写明第 {last} 页，可能缺页")
        elif mark != 1 and number == 1:
            self.hold(f"第一张写明第 {mark} 页，前面的页不在这份 PDF 里")
        self.numbered = number, mark, total

    def _all_pages(self, until):
        """Hold a statement that ends, on sheet ``until``, before the number of pages it names."""
        page, mark, total = self.numbered
        if mark + until - page < total:
            self.hold(f"写明共 {total} 页，这份 PDF 里只有 {mark + until - page} 页")

    def _statements(self, lines, table=None):
        table = table or self.current
        for line in lines:
            table.owner(line, self.pages, bool(table.segments))
            if _page_line(line.text):
                continue
            if _joined_groups(_label_words(line), line.size)[1]:
                table.hold(f"第 {self.pages} 页表格上方的账号分组不清：{line.text[:40]}")
            key = _statement_key(line)
            if key not in table.seen:
                table.seen.add(key)
                table.preamble.append(_statement_cells(line))

    def _open(self, number, above, header):
        """Go on with the running table under a repeated heading, or start another; whether rows may continue."""
        above = self.loose + above
        self.loose = []
        # A page whose own heading could not be read leaves its rows up here.
        if sum(_note_kind(line) is None and sum(_MONEY.fullmatch(word.text) is not None for word in line.words) >= 2 for line in above) >= 3:
            self.hold(f"第 {number} 页或之前有流水样的行没有读进表格")
        table = self.current
        if table is not None and table.names == header.names and not self._another_ledger(above):
            totals = [line for line in above if _note_kind(line) in ("opening", "carry_in")]
            for line in totals:
                self._note(table, number, line, _note_kind(line), None)
            self._statements([line for line in above if line not in totals])
            self.header = header
            self.headers.append(header)
            return True
        table = self.current = _Table(header, [], above, number)
        self.tables.append(table)
        self._statements(above, table)
        for line in above:
            if (kind := _note_kind(line)) in ("opening", "closing", "total"):
                self._note(table, number, line, kind, None)
        self.header = header
        self.headers.append(header)
        return False

    def _note(self, table, number, line, kind, cells):
        texts = {column: _spaced(words, line.size) for column, words in (cells or {}).items()}
        table.notes.append({"kind": kind, "page": number, "y": line.y, "cells": texts, "text": line.text})

    def _body(self, number, lines, header, verticals, horizontals, resumes):
        """Cut one page's lines under a heading into data, notes and running foot."""
        table = self.current
        table.last_page = number
        data, notes = [], []
        for line in lines:
            text = line.text
            if _page_line(text) or _DASHES.fullmatch(text.replace(" ", "").replace("=", "-")):
                continue
            kind = _note_kind(line)
            if kind and _row_like(line, header):
                # A dated amount is a row, whatever its remark says; only a line that begins as a total, over a
                # span of dates, is one.
                total = re.match(r"(?:本页|当页)?(?:合计|总计|小计|累计)(?:[^\u3400-\u9fff]|$)", line.text)
                if not total or sum(bool(_DATE.match(word.text)) for word in line.words) < 2:
                    kind = None
            if kind and (any(re.search(r"\d", word.text) for word in line.words) or len(line.words) <= 2):
                notes.append((line, kind))
                self.read.add(id(line))
                continue
            if _OWNER.match(text) and not _row_like(line, header) and self._another_ledger([line]):
                table.hold(f"第 {number} 页表格中间换了账号或币种，却没有新的表头")
            data.append(line)
        data, foot = self._foot(data, header)
        for line in data:
            if not _row_like(line, header) and not _row_part(line, header):
                table.owner(line, number, alone=_stands_alone(line, header))
        for line in foot:
            table.owner(line, number, alone=False)
        for line in foot:
            if any(_MONEY.fullmatch(word.text) for word in line.words):
                table.hold(f"第 {number} 页表格下方有带金额的内容无法归类：{line.text[:40]}")
            if (_OWNER.search(line.text) or "币种" in _statement_ledger([line])) and self._another_ledger([line]):
                table.hold(f"第 {number} 页表格下方写有另一个账号或币种")
        table.seen.update(_statement_key(line) for line in foot)
        entries = self._entries(table, number, data, header, verticals)
        for line, kind in notes:
            cut = _cut(line, header, verticals) if header.edges else None
            if cut is None:
                placed = {}
                for word in line.words:
                    touched = [index for index in range(len(header.names)) if _overlaps(
                        word, table.extents.get(index, header.spans[index])) or _overlaps(word, header.spans[index])]
                    if len(touched) == 1:
                        placed.setdefault(touched[0], []).append(word)
                cut = placed, {}
            self._note(table, number, line, kind, cut[0])
        bands = self._bands(header, horizontals)
        cuts = sorted(line.y for line, _kind in notes)
        groups = {}
        for entry in entries:
            band = next((index for index, (top, bottom) in enumerate(bands) if top < entry.y - 0.3 * entry.size <= bottom), -1)
            groups.setdefault((sum(cut < entry.y for cut in cuts), band), []).append(entry)
        order = sorted(groups.items(), key=lambda item: item[1][0].y)
        for index, ((_part, band), group) in enumerate(order):
            table.segments.append((number, resumes and index == 0 and not any(cut < group[0].y for cut in cuts),
                                   band >= 0, group))

    @staticmethod
    def _bands(header, horizontals):
        left, right = header.spans[0][0], header.spans[-1][1]
        ys = _cluster([y for y, start, end in horizontals
                       if y > header.bottom - 1 and min(end, right) - max(start, left) >= 0.85 * (right - left)], 1.0)
        return list(zip(ys, ys[1:]))

    @staticmethod
    def _foot(lines, header):
        """Split off what stands under the last row: a gap, a keyword or a full sentence starts the foot."""
        last = max((index for index, line in enumerate(lines)
                    if _row_like(line, header) or _priced(line) and not _FOOTER.search(line.words[0].text)
                    or _dayed(line) and not _FOOTER.search(line.text)), default=-1)
        for index in range(last + 1, len(lines)):
            line, above = lines[index], lines[index - 1] if index else None
            if (_FOOTER.search(line.text) or above is None or line.y - above.y > 2.2 * max(line.size, above.size)):
                return lines[:index], lines[index:]
        return lines, []

    def _entries(self, table, number, lines, header, verticals):
        if not lines:
            return []
        entries, free = {}, []
        verticals = [rule for rule in verticals if any(abs(rule[0] - edge) <= 1.5 for edge in header.edges or ())]
        for line in lines:
            cut = _cut(line, header, verticals) if header.edges else None
            if cut is None:
                free.append(line)
            else:
                entries[id(line)] = _Entry(line, cut[0], cut[1], header, True)
        if header.edges and entries and free:
            for line in free:
                table.hold(f"第 {number} 页有一行没有落在表格线内：{line.text[:40]}")
        elif free:
            placed = _place(free, header, table.extents)
            starts = _left_edges(placed.values())
            for line in free:
                cells, doubts = {}, {}
                for column, word, doubt in placed.get(id(line), ()):
                    cells.setdefault(column, []).append(word)
                    # A doubtful place counts whichever column the word was given: a key one may miss it.
                    if doubt or word.doubt and _key(header.names[column]):
                        doubts[column] = "列界不清" if doubt else "文字无法读清"
                    if (field(header.names[column]) in ("self_account", "counter_account") and len(set(word.objects)) == 2
                            and re.match(r"[A-Za-z]+\d", word.text)):
                        doubts[column] = "与旁边一列的文字连在一起"
                    for other, (edge, sure) in starts.items():
                        if (word.x0 < edge + 0.6 < word.x1 and not _MONEY.fullmatch(word.text)
                                and (other != column and (sure or abs(word.x0 - edge) <= 0.6)
                                     or sure and word.x0 < edge - 1)
                                and any(abs(left - edge) <= 0.6 for left in word.lefts)):
                            doubts[other] = "压着旁边一列的文字"
                for words in cells.values():
                    words.sort(key=lambda word: word.x0)
                entries[id(line)] = _Entry(line, cells, doubts, header, False)
        self.read.update(entries)
        return [entries[id(line)] for line in lines if id(line) in entries]

    def finish(self):
        if not self.characters:
            raise pdf_glyphs.PdfReadError(NO_TEXT)
        if self.unmapped > 0.3 * self.characters:
            raise pdf_glyphs.PdfReadError(NO_CODES)
        if self.numbered is not None:
            self._all_pages(self.pages)
        # What every page repeats, a watermark or the paper's own ground, is no row and hides none.
        several = self.pages > 1
        for number, texts in self.left:
            beside = [text for text in texts if not several or text not in self.marks]
            if _ledger_aside(beside) or beside and not several and not self.characters:
                self.hold(f"第 {number} 页{_LEFT_OUT}")
        for number, blank in self.covered:
            if sum(picture[0] for picture in blank if not several or picture not in self.paper) > 0.3:
                self.pictures += 1
                self.hold(f"第 {number} 页主要是图片，图里的内容读不到")
        tables = [table for table in self.tables if table.segments]
        if not tables:
            if self.strayed:
                raise pdf_glyphs.PdfReadError(f"PDF 第 {self.strayed} 页有流水样的行，但没有认出表头，未导入")
            raise pdf_glyphs.PdfReadError(NO_TEXT if self.pictures or self.hidden
                                          else NO_CODES if self.unmapped > 0.02 * self.characters else NO_TABLE)
        return {"pages": self.pages, "holds": self.holds, "bare": self.bare,
                "tables": [_finish(table) for table in tables]}


def _rows_under(table, how):
    """The rows of a table under one vertical alignment, or None when a line cannot belong to any row."""
    rows, last = [], None
    for number, resumes, ruled, group in table.segments:
        anchors = [index for index, entry in enumerate(group) if entry.money or how == TOP and entry.date]
        if ruled and len([entry for entry in group if entry.money]) <= 1:
            # Drawn lines close this row, however its cells are set.
            anchor = next((entry for entry in group if entry.money), None)
            if anchor is None and not any(entry.date for entry in group):
                if not (resumes and last is not None):
                    return None
                last.append((number, group, True))
                continue
            last = [(number, group, False)]
            rows.append(last)
            continue
        if not anchors:
            if not resumes or last is None or how != TOP:
                return None
            if not _continues(last[-1][1], group):
                return None
            last.append((number, group, True))
            continue
        shares = {index: [] for index in anchors}
        for index, entry in enumerate(group):
            if index in shares:
                shares[index].append(entry)
                continue
            before = max((anchor for anchor in anchors if anchor < index), default=None)
            after = min((anchor for anchor in anchors if anchor > index), default=None)
            if how == TOP:
                if before is None:
                    if not resumes or last is None or not _continues(last[-1][1], [entry]):
                        return None
                    last.append((number, [entry], True))
                    continue
                owner = before
            elif how == BOTTOM:
                owner = after
            else:
                near = sorted((abs(group[anchor].y - entry.y), anchor) for anchor in (before, after) if anchor is not None)
                if len(near) == 2 and near[1][0] - near[0][0] < 0.3 * entry.size:
                    return None
                owner = near[0][1]
            if owner is None:
                return None
            shares[owner].append(entry)
        for index in anchors:
            entries = sorted(shares[index], key=lambda entry: entry.y)
            if not _aligned(entries, group[index], how):
                return None
            last = [(number, entries, False)]
            rows.append(last)
    return rows


def _spaced_apart(rows):
    """Whether the lines of one row always stand closer than two rows do."""
    inside, between, last = 0.0, float("inf"), None
    for row in rows:
        for number, group, more in row:
            ys = [entry.y for entry in group]
            inside = max([inside, *(low - high for high, low in zip(ys, ys[1:]))])
            if last is not None and last[0] == number and not more:
                between = min(between, ys[0] - last[1])
            last = number, ys[-1]
    return inside < between - 0.5


def _filled_lines(rows):
    """Whether every line of a wrapped cell but its last fills the cell, as wrapping leaves it."""
    columns, wrapped = {}, []
    for row in rows:
        cells = {}
        for _number, group, _more in row:
            for entry in group:
                for column, (_text, left, right) in entry.cells.items():
                    cells.setdefault(column, []).append((right - left, entry.size))
        for column, widths in cells.items():
            columns[column] = max([columns.get(column, 0), *(width for width, _size in widths)])
            wrapped += [(column, width, size) for width, size in widths[:-1]]
    return all(width >= columns[column] - 2.1 * size for column, width, size in wrapped)


def _torn(rows):
    """A reading that leaves some rows only a date and others only the money has cut rows in two."""
    dated = [(any(entry.date for _number, group, _more in row for entry in group),
              any(entry.money for _number, group, _more in row for entry in group)) for row in rows]
    return (True, False) in dated and (False, True) in dated


def _continues(above, group):
    """Whether lines at a page's top carry on cells of the page before."""
    open_columns = {column for entry in above for column in entry.cells}
    return all(not entry.money and not entry.date and set(entry.cells) <= open_columns for entry in group)


def _aligned(entries, anchor, how):
    columns = {}
    for entry in entries:
        for column in entry.cells:
            columns.setdefault(column, []).append(entry)
    for lines in columns.values():
        if how == TOP and lines[0] is not anchor or how == BOTTOM and lines[-1] is not anchor:
            return False
        if how == MIDDLE and abs((lines[0].y + lines[-1].y) / 2 - anchor.y) > 0.4 * anchor.size:
            return False
        if any(low.y - high.y > 2.4 * anchor.size for high, low in zip(lines, lines[1:])):
            return False
    return True


def _join_pieces(pieces, room, widths):
    """One cell's lines as text, with a doubt when digits may not be one number."""
    text, doubt = pieces[0][0], None
    for index, (piece, _left, _right) in enumerate(pieces[1:], 1):
        above, left, right = pieces[index - 1]
        if _DATE.fullmatch(text) and re.fullmatch(r"\d{1,2}:?\d{2}(?::?\d{2})?(?:\.\d+)?", piece):
            text += " " + piece
        elif above[-1:].isdigit() and piece[:1].isdigit():
            digits = max((right - left) / max(len(above), 1), 0.1)
            first, second = re.search(r"\d+$", above)[0], re.match(r"\d+", piece)[0]
            if len(first) >= 12 and len(second) >= 12:
                doubt = "两行各是一个完整号码"
            elif room is not None and right - left < room - 2.6 * digits and widths.get(len(above), 0) < 3:
                doubt = "折行的数字不能确定是同一个号码"
            elif above.isdigit() and len(above) < max(widths, key=widths.get) and max(widths.values()) >= 3:
                doubt = "比同列其他号码先折行，可能少了数字"
            text += piece
        elif re.search(r"[A-Za-z]$", text) and re.match(r"[A-Za-z]", piece):
            text += " " + piece
        else:
            text += piece
    return text, doubt


def _finish(table):
    names = table.names
    used = {column for *_place_, group in table.segments for entry in group for column in entry.cells}
    readings = {}
    for how in (TOP, MIDDLE, BOTTOM):
        rows = _rows_under(table, how)
        if rows is not None and not _torn(rows):
            signature = [[(id(entry)) for _number, group, _more in row for entry in group] for row in rows]
            if signature not in [known for known, _rows in readings.values()]:
                readings[how] = signature, rows
    if len(readings) > 1:
        apart, filled = ({how for how, found in readings.items() if evidence(found[1])} for evidence in (_spaced_apart, _filled_lines))
        # Where spacing and filling speak for different readings, neither decides.
        if (kept := apart & filled or (not (apart and filled) and (apart or filled))):
            readings = {how: readings[how] for how in kept}
    if len(readings) == 1:
        [(_signature, rows)] = readings.values()
        if not _spaced_apart(rows) and not _filled_lines(rows):
            # The one reading left may only be the one a misprinted line did not rule out.
            table.hold("折行的文字不能确定属于上一行还是下一行")
    else:
        table.hold("折行的文字不能确定属于上一行还是下一行" if readings else "有的文字不能归到任何一行")
        rows = readings[TOP][1] if TOP in readings else _anchored(table)
    ruled = {}
    pieces_of, widths = [], {}
    for row in rows:
        columns, doubts, run_on = {}, {}, set()
        for _number, group, _more in row:
            for entry in group:
                for column, piece in entry.cells.items():
                    columns.setdefault(column, []).append(piece)
                    ruled[column] = max(ruled.get(column, 0), piece[2] - piece[1])
                doubts.update(entry.doubts)
                run_on.update((column, entry.ruled) for column in entry.run_on)
        # Between rules only an hour of one digit speaks for it; without them any clock on the next line does.
        doubts.update((column, "列界不清") for column, closed in run_on if len(columns[column]) > 1
                      and (not closed or any(re.match(r"\d:", text) for text, _left, _right in columns[column])))
        pieces_of.append((columns, doubts))
        for column, pieces in columns.items():
            for above, below in zip(pieces, pieces[1:]):
                if above[0][-1:].isdigit() and below[0][:1].isdigit():
                    counts = widths.setdefault(column, {})
                    counts[len(above[0])] = counts.get(len(above[0]), 0) + 1
    result, origins, doubtful, ordinals = [], [], {}, {}
    balances = [index for index, name in enumerate(names) if field(name) == "balance"]
    time_columns = [index for index, name in enumerate(names) if field(name) == "trade_time"]
    for row, (columns, doubts) in zip(rows, pieces_of):
        number, group, _more = row[0]
        cells = []
        reasons = [f"{names[column] or '未命名列'}{reason}" for column, reason in sorted(doubts.items())]
        for column in range(len(names)):
            pieces = columns.get(column)
            if not pieces:
                cells.append(None)
                continue
            text, doubt = _join_pieces(pieces, ruled.get(column), widths.get(column, {}))
            if doubt and _key(names[column]):
                reasons.append(f"{names[column]}{doubt}")
            if (column in time_columns and (len(pieces) > 1 or " " in text)
                    and not (_DATE.fullmatch(text) or _CLOCK.fullmatch(text) or re.fullmatch(r"\d{6}", text))):
                reasons.append(f"{names[column]}拼不成一个完整时间")
            if field(names[column]) in ("self_account", "counter_account") and _MIXED_ACCOUNT.search(text):
                reasons.append(f"{names[column]}混有别的文字")
            if (field(names[column]) in ("self_account", "counter_account") and len(pieces) == 1 and text.isdigit()
                    and widths.get(column, {}).get(len(text), 0) >= 3):
                reasons.append(f"{names[column]}可能少了折到下一行的数字")
            if column in time_columns and sum(bool(_DATE.fullmatch(piece[0])) for piece in pieces) > 1:
                reasons.append(f"{names[column]}有两个日期")
            if _money_heading(names[column]) and len(pieces) > 1:
                reasons.append(f"{names[column]}折成两行")
            if not names[column]:
                reasons.append("有内容落在没有表头的列")
            cells.append(None if _DASHES.fullmatch(text) else text)
        for column in balances:
            beside = [cells[index] for index in (column - 1, column + 1) if 0 <= index < len(cells) and cells[index]]
            if cells[column] is None and any(re.search(r"^[-+]?[\d,]+\.\d{2}(?=[^\d%])|[^\d,.+-][-+]?[\d,]+\.\d{2}$", text) for text in beside):
                reasons.append(f"{names[column]}与旁边一列的文字连在一起")
        ordinals[number] = ordinals.get(number, 0) + 1
        if reasons:
            doubtful[len(result)] = "、".join(dict.fromkeys(reasons))
        result.append(cells)
        origins.append((number, ordinals[number], next((entry.y for entry in group if entry.money), group[0].y)))
    # A ruled column without a heading stays only when something is written in it.
    kept = [column for column, name in enumerate(names) if name or column in used]
    names, result = [names[column] for column in kept], [[row[column] for column in kept] for row in result]
    offset = len(table.preamble) + 1
    notes, places = [], sorted((page, y) for page, _line, y in origins)
    for note in table.notes:
        after = bisect_left(places, (note["page"], note["y"]))
        notes.append({"kind": note["kind"], "page": note["page"], "after": after, "text": note["text"],
                      "cells": {kept.index(column): text for column, text in note["cells"].items() if column in kept}})
    return {"name": f"第{table.first_page}页" if table.first_page == table.last_page else f"第{table.first_page}-{table.last_page}页",
            "rows": [*table.preamble, list(names), *result], "header": offset - 1, "fields": [field(name) if name else None for name in names],
            "origins": [None] * offset + [(page, line) for page, line, _y in origins],
            "doubts": {offset + index: reason for index, reason in doubtful.items()},
            "holds": list(table.holds), "notes": notes, "switches": sorted({bisect_left(places, place) for place in table.switches}), "accounts": sorted(table.accounts),
            "currency": None if table.ledger.get("币种") in (None, "人民币") else table.ledger["币种"]}


def _anchored(table):
    """The rows to show when no reading holds: one a money line, with every other line kept on the row above."""
    rows = []
    for number, _resumes, _ruled, group in table.segments:
        for entry in group:
            if entry.money or entry.date or not rows:
                rows.append([(number, [entry], False)])
            else:
                rows[-1].append((number, [entry], True))
    return rows


def rebuild(pages):
    document, started = _Document(), time.monotonic()
    for page in pages:
        if time.monotonic() - started > 2 * pdf_glyphs.TOTAL_SECONDS:
            raise pdf_glyphs.PdfReadError(pdf_glyphs.STALLED)
        document.add(page)
    return document.finish()


def read(raw):
    return rebuild(pdf_glyphs.pages(raw))


def is_pdf(head):
    """Whether a file's first bytes are a PDF's, after a byte order mark or blanks at most."""
    return bytes(head[:1024]).lstrip(b"\xef\xbb\xbf\0 \t\r\n").startswith(b"%PDF-")


# Reading an original costs seconds and the same one is read for its preview, its
# commit and every cell lookup, so the last few results are kept, packed.
_KEPT_BYTES = 48 * 1024 * 1024
_kept, _keeping = OrderedDict(), threading.Lock()


def result(raw):
    """``read(raw)``, remembered by the original's digest; each caller gets its own copy."""
    key = hashlib.sha256(raw).hexdigest(), READING
    with _keeping:
        packed = _kept.get(key)
        if packed is not None:
            _kept.move_to_end(key)
    if packed is None:
        try:
            found = read(raw)
        except pdf_glyphs.PdfReadError as error:
            if str(error) in pdf_glyphs.PASSING or str(error) == pdf_glyphs.TOO_LARGE:  # Memory counts there too.
                raise
            # A letter or a scan in an archive is not read again for its commit.
            found = error
        packed = zlib.compress(pickle.dumps(found, protocol=pickle.HIGHEST_PROTOCOL), 1)
        with _keeping:
            _kept[key] = packed
            while len(_kept) > 1 and sum(map(len, _kept.values())) > _KEPT_BYTES:
                _kept.popitem(last=False)
    else:
        found = pickle.loads(zlib.decompress(packed))
    if isinstance(found, pdf_glyphs.PdfReadError):
        raise found
    return found


def sheets(raw):
    """The tables of a PDF as sheet dictionaries, like every other workbook reader."""
    from .table_import import MAX_COLUMNS, MAX_RECORDS, MAX_SHEETS, TableImportError
    try:
        tables = result(raw)["tables"]
    except pdf_glyphs.PdfReadError as error:
        raise TableImportError(str(error)) from None
    if (len(tables) > MAX_SHEETS or sum(len(table["rows"]) for table in tables) > MAX_RECORDS
            or any(len(row) > MAX_COLUMNS for table in tables for row in table["rows"])):
        raise TableImportError(pdf_glyphs.TOO_LARGE)
    digest, found = hashlib.sha256(raw).hexdigest(), []
    for index, table in enumerate(tables, 1):
        width = max(map(len, table["rows"]))
        found.append({
            "path": f"worksheets/{index:04d}", "name": table["name"],
            "rows": [[*row, *[None] * (width - len(row))] for row in table["rows"]],
            "sha256": hashlib.sha256(json.dumps([digest, index, table["name"]], ensure_ascii=False).encode()).hexdigest(),
            "size": 0, "encoding": "xls", "delimiter": ""})
    return found
