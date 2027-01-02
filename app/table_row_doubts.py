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

# A row whose figures alone look like a balance and whose words don't say so: it counts and asks (ruling of 2026-12-29).
LIKE_BALANCE_REASON = "本行的金额等于余额，余额与更早的一行相同，也没有写对方，可能是结余行，不是一笔交易；原表没有写明，已照常计入"
LIKE_OPENING_REASON = "本行是这个账户最早的一行，金额等于余额，没有写对方，文字又像结余又像一笔存入；原表没有写明，已照常计入"

# A line that writes a balance and nothing of a payment: what the balances beside it say of it, never a proof.
BALANCE_ALONE_OPEN = ("本行只写余额，没有金额、收付和对方，{}。是余额行请选不计入；"
                      "若这里漏读或漏印了交易，请选计入，本行没有金额，仍会待核，请核对原件")
BALANCE_GOES_ON = "余额与相邻交易的余额接得上，像余额行；漏印的交易恰好相抵时也会这样"
BALANCE_MOVED = "余额与前一笔交易相差 {:,.2f}，其间可能漏了交易"
BALANCE_UNTOLD = "相邻交易的余额看不出它是什么"
BALANCE_ALONE_MISSING = "由用户指定：这里漏读或漏印了一笔交易。本行没有金额，不能计入资金统计，待补齐原件；若它只是余额行，请改选不计入"

_TRADITIONAL = str.maketrans("餘額結轉頁帳過賬終總計貸", "余额结转页账过账终总计贷")
_PERIOD = r"(?:期初|期末|上期|本期|年初|年末|上年度?末?|本年度?末?|去年|月初|月末|上月|本月|季初|季末|上季|本季|日初|日末|日终|上日|本日|昨日|当日|上页|本页|前页|承前|承上|结转|开户)"
# 余额 and 账户余额 alone say how a payment was made: they are no such words.
_BALANCE_CELL = re.compile(
    rf"(?:账户|账面|人民币)?{_PERIOD}{{1,2}}(?:账户|账面|人民币|可用)?(?:余额|结余|结存|结存额|余额数)|期[初末]数"
    r"|(?:承|接)(?:前|上)(?:页|期|年)(?:余额|结余)?|承前余额|(?:过|转|接)入?(?:次|下)(?:页|期|年)(?:余额|结余)?"
    r"|(?:上|前)(?:年|期|月|页|季|年度)(?:余额)?(?:结转|转入|转来)|结转(?:至|到)?(?:下|次)(?:年|期|月|页|季|年度)|余额(?:承前页?|结转|过次页|转下页|转次页)|(?:年度|月度)结转")
_ENGLISH_BALANCE = re.compile(
    r"(?:opening|openning|beginning|starting|initial|closing|ending|final|previous|prior)(?:ledger|account|book)?(?:balance|bal)"
    r"|(?:balance|bal)(?:b/?f|c/?f|b/?d|c/?d|(?:(?:brought|carried)(?:forward|down|over|fwd)|\.?fwd|\.?forward))|(?:b/f|c/f|b/d|c/d)(?:balance|bal)?"
    r"|(?:brought|carried)forward(?:balance)?")
_ENGLISH_TOTAL = re.compile(r"(?:sub-?|grand|page|overall|period|monthly|daily)?totals?(?:amount|debits?|credits?|withdrawals?|deposits?)?")
# 结转 is a bank's word for a posting too (interest, a closed period): only its place tells a carried-over balance.
_CARRIED_CELL = re.compile(r"结转|转入余额|余额转入|结转余额转入|期初结转|年初结转|建账|开账|期初"
                           # 余额 on its own says how a payment was made as well: it needs the same proof.
                           r"|(?:初始|起始|原|旧|原账户|上折|旧折|上册|旧册|前期|移行|迁移|系统迁移|账户|账面|当前|可用|账单|对账)?(?:余额|结余|结存)(?:合计)?"
                           r"|(?:current|ledger|available|account|statement|net|total)*(?:balance|bal)")
# What may stand in the cell beside such a word: a day, a year, a unit; the caller adds the amount of the row.
_MONTH = "jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
_ASIDE = re.compile(
    r"截[至止]|(?:as)?(?:at|of|on)?(?:\d{1,4}[-/.年]\d{1,2}[-/.月]\d{1,4}日?|\d{4}年度?|\d{4}[-/.]\d{1,2}(?!\d)|\d{1,2}月\d{1,2}日"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?(?:{_MONTH})(?:\d{{4}})?|(?:{_MONTH})\d{{1,2}}(?:st|nd|rd|th)?,?(?:\d{{4}})?)"
    r"|(?:as)?at(?:the)?(?:period|month|year)-?end|(?:\d{1,2}|[一二三四五六七八九十]{1,2})月(?:份|(?=[^末初底]))"
    r"|(?:\d{1,2}|[一二三四五六七八九十]{1,2})(?=月[末初])|[(\[](?:单位:?)?(?:人民币)?(?:元|万元|cny|rmb|人民币)[)\]]|人民币|(?<![a-z])(?:cny|rmb)(?![a-z])|[¥￥]")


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


_NAMES_BALANCE = re.compile(r"[\u4e00-\u9fff]{0,6}(?:余额|结余|结存)|[a-z.]{0,12}bal(?:ance|\.)?", re.I)


_POSTING = re.compile("消费(?:撤[销消])?|购物|转[账帐支]|转出|汇款|汇[入出兑划]|退货|退款|退税|退回|撤[销消单]|冲[正销账帐]|抹[账帐]|工资|薪资|发薪|奖金|代[发扣付收]|[取存]现|[取存]款|支取"
                      "|利息|结息|手续费|服务费|扣款|缴费|缴税|还款|贷款|放款|[收付]款|支付|提现|充值|红包|理财|赎回|申购|分红|税款|票据|保险|社保|公积金|报销|借款|货款|租金|[pP][oO][sS]")


# Columns that say what a row is: its kind, its summary, its remark.
TELLING_HEADING = re.compile("摘要|备注|備註|附言|用途|说明|說明|^(?:交易|业务)(?:类型|种类|类别|名称)$|remark|memo|narrative", re.I)


def ends_in_balance(text):
    """Whether a cell closes with the word for a balance (活期存款余额, 取款后余额, 费用结存): it names no posting."""
    return bool(text) and table_structure_reading.plain(text).translate(_TRADITIONAL).endswith(("余额", "结余", "结存"))


_BALANCE_WORD = re.compile("余额(?!宝|不足)|结余|结存|结转|承[前上]|承接|[过转][次下]页?|上日")
_CARRIED = re.compile("结转|承[前上]|承接|[过转][次下]页?|上日|(?:上[期年月季页]|期初)[^，,；;。]{0,4}(?:余额|结余|结存)")
_MOVED_IN = re.compile(r"(?:余额|结余|结存).*(?:转[入存]|存入)[\W_\d]*$")
_KINDS_OF_MONEY = re.compile("账户|账号|存折|活期|定期|存款|取款|转[账存]|转入|人民币|本期|上期|旧[账折卡]|新[账折卡]|前|后|页|的")


def moved_in(text):
    """Whether a text ends by saying that a balance was moved in (旧卡余额转入, 余额转存): on a first row that may be a receipt."""
    return bool(_MOVED_IN.search(table_structure_reading.plain(text).translate(_TRADITIONAL)))


@lru_cache(maxsize=4096)
def mixed_line(text):
    """What a cell that isn't only a balance word says on a row whose amount is its balance: "balance" where a balance word
    stands beside nothing but a kind of money (转账余额结转, 承前存款, 账户存款余额), "moved" where such a balance was moved in
    (旧卡余额转入), "unclear" where other words stand there or it says 账户存款 alone, else ""."""
    if not text or len(text) > 40 or line_kind(text):
        return ""
    said = table_structure_reading.plain(text).translate(_TRADITIONAL)
    if _BALANCE_WORD.search(said):
        if not re.sub(r"[\W_\d]", "", _KINDS_OF_MONEY.sub("", _BALANCE_WORD.sub("", said))):
            return "moved" if moved_in(text) else "balance"
        # 余额 inside a longer remark (a sentence about 理财) is no word of such a line (ruling of 2026-12-30).
        return "unclear" if _CARRIED.search(said) or len(said) <= 12 and ends_in_balance(said) else ""
    return "unclear" if re.fullmatch("账户(?:活期|定期)?存款", said) else ""


def names_posting(text):
    """Whether a cell names a kind of posting (消费, 转账, 工资, 消费撤销/退货) and no balance."""
    return bool(text) and len(text) <= 40 and line_kind(text) is None and not ends_in_balance(text) and all(
        _POSTING.fullmatch(part) for part in re.split(r"[/、]", table_structure_reading.plain(text).translate(_TRADITIONAL)))


def names_balance(text):
    """Whether a cell names a balance and nothing else (账户余额, Available Balance); 退余额, 销户余额 and 余额宝 say more."""
    said = table_structure_reading.plain(text).translate(_TRADITIONAL)
    return bool(_NAMES_BALANCE.fullmatch(said)) and not re.search("[退转还提取付支清扣销息补收交缴归划调充]|refund|transfer|pay", said, re.I)


def line_kind(text, figures=set):
    """"balance", "total", "sum" (合计, which has its own rule in a remark), "carried" or None.

    The word may stand with a day, a year, a unit or one of ``figures()``, the row's own amount and balance (期末余额8,439.00,
    2024年期末余额). Any other word beside it, and the cell says something else."""
    if len(text) > 40 or not _HINT.search(text):
        return None
    if kind := _kind(text):
        return kind
    bare = table_structure_reading.plain(text).translate(_TRADITIONAL).casefold()
    if re.search("[0-9]", bare) and (own := figures()):
        bare = re.sub(r"(?<![\d.])\d[\d,]*(?:\.\d+)?(?:元)?(?![\d.])", lambda found: "" if Decimal(re.sub("[^0-9.]", "", found[0])) in own else found[0], bare)
    bare = _ASIDE.sub("", bare)
    return _kind(bare) if bare and bare != text else None


# Headings of a column that names somebody or some place, never what a row is.
NAMING_HEADING = re.compile("户名|姓名|名称|单位|网点|机构|行名|开户|商户|商家|地点|地区|柜员|终端|对方|对手|name|branch|merchant|payee|payer", re.I)


# Marks for "as above". In a name only those no name is.
_DITTO = re.compile(r"同上(?:一?[账帐行笔户页个条列格]|账号|帐号|卡号|账户|帐户|户名|一?(?:账户|账号|对方|单位|人))?|同前|上同|如上|如前|同左|同下|同一(?:账号|帐号|卡号|账户|帐户|户名|户|人|单位)"
                    r"|ditto|(?:same)?asabove|〃+|''|′′")
_DITTO_NUMBER = re.compile(r"(?:同上|同一)\D*|同|do|same|idem|id|[\"“”″〞〟'‘’′〃,、↑↓→々|~]+|\.{2,}")


def ditto(text, name=False):
    """Whether a party cell writes only a mark for the row above. Such a mark is no account and no name."""
    if not text or len(text) > 16:
        return False
    text = table_structure_reading.plain(text).casefold()
    text = text.strip(".。-—()[];；:") or text
    return bool(_DITTO.fullmatch(text) or not name and _DITTO_NUMBER.fullmatch(text))


# Number formats of a workbook: what a cell shows may be another number than it holds -------------------------------------

_GENERAL = re.compile(r"G/通用格式|General", re.I)
_FORMAT_TOKEN = re.compile(r'"([^"]*)"|[\\!](.)|\[([^\]]*)\]|[_*].|(.)', re.S)
_CONDITION = re.compile(r"(<=|>=|<>|<|>|=)(-?\d+(?:\.\d+)?)")
_UNIT_LITERAL = re.compile(r"(?:人民币|RMB|CNY|[¥￥])?(亿|千万|百万|十万|万|千|百|分|K|M|W)?[元圆]?(?:整)?", re.I)
_UNIT_WORD = re.compile(r"[亿万千百十仟佰億萬角分]|(?<![A-Za-z])[WKM](?![A-Za-z])", re.I)
_UNIT_VALUE = {"亿": 10 ** 8, "千万": 10 ** 7, "百万": 10 ** 6, "十万": 10 ** 5, "万": 10 ** 4, "千": 1000, "百": 100, "K": 1000, "M": 10 ** 6,
               "W": 10 ** 4, "分": Decimal("0.01")}
_HOLDS = {"<": lambda a, b: a < b, ">": lambda a, b: a > b, "=": lambda a, b: a == b, "<=": lambda a, b: a <= b,
          ">=": lambda a, b: a >= b, "<>": lambda a, b: a != b}


@lru_cache(maxsize=512)
def _format_sections(number_format):
    """[(condition or None, divisor, unit written beside the digits, 0 for one not understood, or None)] of a number format."""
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
        lead, tail = (re.sub(r"[\s()（）+-]", "", "".join(text for kind, text in part if kind == "text"))
                      for part in (tokens[:places[0]], tokens[places[-1] + 1:]))
        written = tail if _UNIT_WORD.search(tail) or not _UNIT_WORD.search(lead) else lead
        unit = _UNIT_LITERAL.fullmatch(written) if written else None
        word = unit and (unit[1] or "").upper()
        if _UNIT_WORD.search(lead + tail) and (not word or _UNIT_WORD.search(lead) and _UNIT_WORD.search(tail)):
            scale = Decimal(0)
        else:
            scale = Decimal(_UNIT_VALUE[word]) if word else Decimal(1) if unit and re.search("[元圆]整?$", written) and written is tail else None
        sections.append((condition, divisor, scale))

    for match in _FORMAT_TOKEN.finditer(_GENERAL.sub("0", number_format)):
        quoted, escaped, bracket, plain = match.groups()
        if quoted is not None or escaped is not None:
            tokens.append(("text", quoted if quoted is not None else escaped))
        elif bracket is not None:
            if found := _CONDITION.fullmatch(bracket):
                condition = found[1], Decimal(found[2])
            elif bracket.startswith("$"):
                tokens.append(("text", bracket[1:].partition("-")[0]))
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
    unit is the scale of a word the format writes beside the digits (万), 0 where it is not understood, None where it writes none."""
    if not number_format or number_format == "General" or not re.search(r'[,!\\"]|\[\$[^\]-]|[^\x00-\x7f]', number_format):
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
    if unit == 0:
        return None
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
