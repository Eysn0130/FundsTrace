"""Rows written like a payment that may be none, or whose cells may say something else than they seem to.

Only words and shapes are read here; table_import looks at the rows beside them. Each rule is narrow: it speaks of a
cell that says nothing else, and what it doubts waits with its reason. It never changes an amount or a direction.
"""
from decimal import Decimal
from functools import lru_cache
import re

from . import table_structure_reading

# A row held because it states a balance, or a sum, and no payment.
BALANCE_LINE_REASON = "balance_line_pending"
BALANCE_LINE_DEFAULT = "像结余行或结转行，不能证明是一笔交易，未计入资金统计，待核"

_TRADITIONAL = str.maketrans("餘額結轉頁帳過賬終總計貸", "余额结转页账过账终总计贷")
_PERIOD = r"(?:期初|期末|上期|本期|年初|年末|上年|本年|去年|月初|月末|上月|本月|季初|季末|上季|本季|日初|日末|日终|上日|本日|昨日|当日|上页|本页|前页|承前|承上|结转|开户)"
# 余额 and 账户余额 alone say how a payment was made: they are no such words.
_BALANCE_CELL = re.compile(
    rf"(?:账户|账面|人民币)?{_PERIOD}(?:账户|账面|人民币)?(?:余额|结余|结存|结存额|余额数)|期[初末]数"
    r"|(?:承|接)(?:前|上)(?:页|期|年)(?:余额|结余)?|承前余额|(?:过|转|接)入?(?:次|下)(?:页|期|年)(?:余额|结余)?"
    r"|(?:上|前)(?:年|期|月|页|季|年度)(?:余额)?(?:结转|转入|转来)|结转(?:至|到)?(?:下|次)(?:年|期|月|页|季|年度)|余额(?:承前|结转|过次页|转下页|转次页)")
_ENGLISH_BALANCE = re.compile(
    r"(?:opening|openning|beginning|starting|initial|closing|ending|final|previous|prior)(?:ledger|account|book)?(?:balance|bal)"
    r"|(?:balance|bal)(?:b/?f|c/?f|b/?d|c/?d|(?:brought|carried)(?:forward|down|over|fwd))|(?:b/f|c/f|b/d|c/d)(?:balance|bal)?"
    r"|(?:brought|carried)forward(?:balance)?")
_ENGLISH_TOTAL = re.compile(r"(?:sub-?|grand|page|overall|period|monthly|daily)?totals?(?:amount|debits?|credits?|withdrawals?|deposits?)?")
# 结转 is a bank's word for a posting too (interest, a closed period): only its place tells a carried-over balance.
_CARRIED_CELL = re.compile(r"结转|转入余额|余额转入|结转余额转入|期初结转|年初结转|建账|开账|期初")


def _plain(text):
    return table_structure_reading.plain(text).translate(_TRADITIONAL).casefold().strip(".。:：-—*()[]【】")


def balance_cell(text):
    """Whether a cell says nothing but that a balance stands here (期末余额, 承前页, BALANCE B/F)."""
    if not text or len(text) > 40:
        return False
    text = _plain(text)
    return bool(_BALANCE_CELL.fullmatch(text) or _ENGLISH_BALANCE.fullmatch(text))


def total_cell(text):
    """Whether a cell says nothing but TOTAL. The Chinese words have their own rule (table_structure_reading.total_cell)."""
    return bool(text) and len(text) <= 40 and bool(_ENGLISH_TOTAL.fullmatch(_plain(text)))


def carried_cell(text):
    """Whether a cell says nothing but 结转 or another word that may be a carried-over balance or a real posting."""
    return bool(text) and len(text) <= 20 and bool(_CARRIED_CELL.fullmatch(_plain(text)))


_HINT = re.compile("[余餘结結转轉承页頁期账帳數数计計]|bal|total|[bc]/?[fd]|forward", re.I)


@lru_cache(maxsize=4096)
def _kind(text):
    if balance_cell(text):
        return "balance"
    if total_cell(text):
        return "total"
    if table_structure_reading.total_cell(text) or table_structure_reading.running_total_cell(text):
        return "sum"
    return "carried" if carried_cell(text) else None


def line_kind(text):
    """"balance", "total", "sum" (合计, which has its own rule in a remark), "carried" or None."""
    return _kind(text) if len(text) <= 40 and _HINT.search(text) else None


# Headings of a column that names somebody or some place, never what a row is.
NAMING_HEADING = re.compile("户名|姓名|名称|单位|网点|机构|行名|开户|商户|商家|地点|地区|柜员|终端|对方|对手|name|branch|merchant|payee|payer", re.I)


# Marks for "as above". In a name only those no name is.
_DITTO = frozenset(("同上", "同前", "上同", "如上", "同上行", "同上一行", "ditto", "〃", "''", "′′"))
_DITTO_NUMBER = _DITTO | {"同", "do", '"', "”", "“", "''", "↑", "々", ",,"}


def ditto(text, name=False):
    """Whether a party cell writes only a mark for the row above. Such a mark is no account and no name."""
    if not text or len(text) > 12:
        return False
    text = table_structure_reading.plain(text).casefold()
    return (text.strip(".-—()[]") or text) in (_DITTO if name else _DITTO_NUMBER)
