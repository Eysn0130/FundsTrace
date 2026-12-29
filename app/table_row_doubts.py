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


# Number formats of a workbook: what a cell shows may be another number than it holds -------------------------------------

_FORMAT_TOKEN = re.compile(r'"([^"]*)"|[\\!](.)|\[([^\]]*)\]|[_*].|(.)', re.S)
_CONDITION = re.compile(r"(<=|>=|<>|<|>|=)(-?\d+(?:\.\d+)?)")
_UNIT_LITERAL = re.compile(r"(?:人民币|RMB|CNY|[¥￥])?(亿|千万|百万|十万|万|千|百|K|M)?元?", re.I)
_UNIT_VALUE = {"亿": 10 ** 8, "千万": 10 ** 7, "百万": 10 ** 6, "十万": 10 ** 5, "万": 10 ** 4, "千": 1000, "百": 100, "K": 1000, "M": 10 ** 6}
_HOLDS = {"<": lambda a, b: a < b, ">": lambda a, b: a > b, "=": lambda a, b: a == b, "<=": lambda a, b: a <= b,
          ">=": lambda a, b: a >= b, "<>": lambda a, b: a != b}


@lru_cache(maxsize=512)
def _format_sections(number_format):
    """[(condition or None, divisor, unit written behind the digits or None)] of a number format."""
    sections, tokens, condition = [], [], None

    def close():
        places = [at for at, (kind, _) in enumerate(tokens) if kind == "digit"]
        if not places:
            sections.append((condition, 1, None))
            return
        point = next((at for at, (kind, _) in enumerate(tokens) if kind == "point"), None)
        whole = [at for at in places if point is None or at < point]
        divisor, last = 1, whole[-1] if whole else None
        # A comma behind the last digit divides by a thousand each.
        at = places[-1] + 1
        for start in {at, last + 1 if last is not None else at}:
            while start < len(tokens) and tokens[start][0] == "comma":
                divisor, start = divisor * 1000, start + 1
        # A point that is only text (0!.0000, 0"."0000) shifts the number by the digits behind it.
        dot = next((at for at, (kind, text) in enumerate(tokens) if kind == "text" and text.strip() in (".", "．")
                    and whole and whole[0] < at < whole[-1]), None)
        if dot is not None:
            divisor *= 10 ** sum(at > dot for at in whole)
        tail = re.sub(r"[\s()（）+-]", "", "".join(text for kind, text in tokens[places[-1] + 1:] if kind == "text"))
        unit = _UNIT_LITERAL.fullmatch(tail) if tail else None
        word = unit and (unit[1] or "").upper()
        sections.append((condition, divisor, Decimal(_UNIT_VALUE[word]) if word else Decimal(1) if unit and tail.endswith("元") else None))

    for match in _FORMAT_TOKEN.finditer(number_format):
        quoted, escaped, bracket, plain = match.groups()
        if quoted is not None or escaped is not None:
            tokens.append(("text", quoted if quoted is not None else escaped))
        elif bracket is not None:
            if found := _CONDITION.fullmatch(bracket):
                condition = found[1], Decimal(found[2])
        elif plain == ";":
            close()
            tokens, condition = [], None
        elif plain is not None:
            tokens.append((("digit" if plain in "0#?" else "comma" if plain == "," else "point" if plain == "."
                            else "text" if ord(plain) > 127 else "other"), plain))
    close()
    return tuple(sections)


def shown_scale(number_format, value):
    """(divisor, unit) of what a workbook shows for a number: 100000 under 0!.0000 stands as 10.0000, a divisor of 10,000;
    unit is the scale of a word the format writes behind the digits (万), None where it writes none."""
    if not number_format or number_format == "General" or not re.search(r'[,!\\"]|[^\x00-\x7f]', number_format):
        return 1, None
    sections = _format_sections(number_format)
    if any(condition for condition, *_ in sections):
        chosen = next((section for section in sections if section[0] is None or _HOLDS[section[0][0]](value, section[0][1])), sections[-1])
    else:
        chosen = sections[1 if value < 0 and len(sections) > 1 else 2 if value == 0 and len(sections) > 2 else 0]
    return chosen[1:]


def held_factor(number_format, value, factor):
    """What a number a cell holds is multiplied by to give yuan where its format shows another number or a unit of its
    own: ``factor`` is the heading's. The shown number and its unit count; None where they and the heading disagree."""
    divisor, unit = shown_scale(number_format, value)
    if divisor == 1 and unit is None:
        return factor
    if unit is not None and unit != factor and factor != 1:
        return None
    if divisor == 1:
        return factor if unit == factor else None
    return Decimal(1) if (unit if unit is not None else factor) == divisor else None


# A comma inside an amount that no quotes protect ---------------------------------------------------------------------------

_HEAD_FIGURE = re.compile(r"[+-]?[¥￥]?[+-]?[1-9][0-9]{0,2}")
_REST_FIGURE = re.compile(r"[0-9]{3}(?:\.[0-9]{1,2})?")


def split_figure(cells, columns):
    """The first of these columns whose cell and the next may be one figure cut at its comma (1 and 250.50), else None."""
    return next((column for column in columns if column + 1 < len(cells) and _HEAD_FIGURE.fullmatch(cells[column].strip())
                 and _REST_FIGURE.fullmatch(cells[column + 1].strip())), None)
