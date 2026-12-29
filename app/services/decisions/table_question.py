"""What each money heading of an unread table says, and whether the arithmetic of the whole table agrees.

`table_shape` reads a table by its cells: one movement of the money closes the running balance and no other does.
That isn't enough to count a row: a debt closes with every way turned, a running total closes with every way one, and
neither shows in a figure. So the two judges are asked, heading by heading, what the words say. They are not told what
the arithmetic found, or they would only repeat it. An answer is a statement about words, and a row's sum comes from
the cells alone.

`check` puts both together: every heading of the reading has to be said to be what the arithmetic found it to be.
Without a closing balance there is nothing to check an answer with, and it stays a suggestion for the user.

Pure; nothing calls it yet, and nothing may write from it without a passed sealed test.
"""
from decimal import Decimal
import re
import unicodedata
from typing import NamedTuple

from . import shown_text, table_shape

VERSION = "table-question-v2|" + table_shape.VERSION + "|" + shown_text.VERSION
QUESTION = "这个表头说的是什么金额？只按表头的字面意思选一项。"
MEANINGS = {
    "IN": "收到的钱：记入本账户的金额",
    "OUT": "付出的钱：从本账户付出的金额",
    "SUM": "这笔交易本身的金额（成交额、发生额、合计金额都算），表头没有说是收到还是付出",
    "HELD": "这笔交易以后账户里有的钱：余额",
    "BEFORE": "这笔交易以前账户里有的钱",
    "OWED": "还欠着的钱：欠款、应还款、已用的额度",
    "OTHER": "不是这笔钱本身的数：手续费、可用额度、份额、数量、单价、从头累计的数等",
}
# Whose book the table is, asked before the headings: a balance runs on in every one of these, and in most of them the
# other way round. A printed bank name decides nothing: a supplier prints its bank for payment, a card its issuer.
DOCUMENT = "document"
DOCUMENT_QUESTION = "这张表是谁记的、记的是什么账？按标题、全部表头和行内文字选一项。"
DOCUMENTS = {
    "BANK": "银行或支付机构给账户本人的收支流水：余额是本人存在账户里的钱",
    "CARD": "信用卡或透支账户的账单：余额是欠银行的钱",
    "LOAN": "贷款、借款的还款或放款明细：余额是还没还的钱",
    "FUND": "基金、理财、股票、积分、分红等的份额或数量明细",
    "PARTY": "一家单位记的与某个客户、供应商、员工之间的往来账或对账单：余额是应收或应付",
    "CASH": "单位自己记的现金或银行日记账",
    "OTHER": "别的表：存货、保函、工资表、费用清单、汇总表等",
}
ROW_TEXTS = 8
# Rows and different sums a relation must hold in before it explains a figure, and different values of its first part.
EXPLAINED, VARIED = 5, 4
FEE = re.compile(r"(?<!息)费|税|佣金|\b(?:fees?|charges?|commission|tax|duty)\b", re.I)
HEADING_CHARS, LINES_CHARS = 60, 200
# Debit and credit name a side of a ledger, and whose ledger it is no heading says: a bank's debit is money out, a
# company's own cash book writes money in there. Not asked; the balance alone tells which side is which.
LEDGER = re.compile(r"借方|贷方|貸方|借记|贷记|(?<![a-z])(?:debits?|credits?|dr|cr)(?![a-z])", re.I)
# A printed sign that the balance is a debt, in a heading or a line above the table. "信用卡" alone is a kind of card.
DEBT = re.compile(r"欠款|欠付|透支|应还|應還|已用额度|信用额度|信用額度|贷款余额|amount owed|outstanding|credit limit|overdrawn|overdraft|(?<![a-z])od(?![a-z])", re.I)
# A balance whose heading says no more than money on an account. Any other (本期余额, New Balance, 净支出累计) may be a
# card's debt or a count of something else, which closes as well with every way turned.
HELD = re.compile(r"(?:账面|帐面|账户|帐户|戶口|本次|资金|当前|交易后|交易後|期后|后)?(?:余额|餘額|结余|結餘|结存|結存|资金额)|(?:running|account|ledger|book)?balance", re.I)
# A column of the holder's own accounts.
OWN_COLUMN = re.compile(r"(?:本方|我方|本人|查询|所属|签约)\S*(?:账|帐|卡)")
PARTY_COLUMN = re.compile(r"(?:对方|对手|往来|交易对象|收款|付款|counterparty|beneficiary)\S*(?:账|帐|卡|户|account)", re.I)
ACCOUNT = re.compile(r"[\d*][\d* -]{7,}")
OTHER_BOOK = re.compile(r"应收|應收|应付|應付|预收|预付|积分|積分|receivable|payable|points", re.I)
# The same in the lines above the table, where 往来账号 is no heading of the other party.
OTHER_TITLE = re.compile(r"往来(?:明细|对账|對賬|账(?!号|户)|帐(?!号|户))|(?:客户|供应商|供應商|供货商|员工|职工)\S{0,4}(?:往来|对账|對賬)|借支|备用金"
                         r"|supplier|vendor|customer (?:account|statement|ledger)", re.I)
CASH_BOOK = re.compile(r"(?:现金|銀行|银行|存款|出纳)\S{0,4}日记[账帐]|日记[账帐]|cash ?book|bank ?book", re.I)
# A card's bill that doesn't call itself one.
CARD = re.compile(r"信用卡|贷记卡|白金卡|金卡|钻石卡|普卡|消费明细|visa|master\s?card|amex|american express|platinum|credit card", re.I)
# The side a balance or a payment stands on, printed in a column of its own (spelled as `_side` leaves it).
SIDES = {**dict.fromkeys(("借", "借方", "借余", "借记", "d", "dr", "debit", "od", "透支", "欠", "付", "付方", "支出", "出", "out"), -1),
         **dict.fromkeys(("贷", "貸", "贷方", "貸方", "贷余", "贷记", "c", "cr", "credit", "收", "收方", "收入", "进", "in"), 1)}
LEDGER_SIDE = re.compile(r"借.?|d|dr|debit|od|透支|欠")
SIDE_LIKE = re.compile(r".{0,2}[借贷貸欠透].{0,2}|d|c|dr|cr|od|debit|credit|[收付进出]|收入|支出|in|out")
SIDE_NAME = re.compile(r"借贷|借貸|余额方向|餘額方向|余额性质|(?<![a-z])(?:dr ?/ ?cr|cr ?/ ?dr|d/?c)(?![a-z])", re.I)
NO_SIDE = {"", "平", "-", "--", "—", "0"}
# What may stand in the brackets of a money heading: a currency at its plain unit, or the way the money goes.
_CURRENCY = r"(?:人民币|人民幣|本币|原币|美元|港元|港币|港幣|欧元|英镑|日元|澳元|加元|新加坡元|瑞士法郎|rmb|cny|cnh|usd|hkd|eur|gbp|jpy|aud|cad|sgd|chf|mop)"
IN_BRACKETS = re.compile(rf"(?:单位[:：]?\s*)?(?:{_CURRENCY}?\s*元?|{_CURRENCY})|收入?|支出?|付|借方?|贷方?|[+-]|cr|dr", re.I)
# Everything that speaks of a unit, and the sayings that are understood: yuan, a currency, or the holder's own name.
UNIT_TALK = re.compile(r"单位|單位|[百千万亿萬億]\s*(?:元|圆|美元|港元|港币|欧元|日元|英镑|澳元)|百万|千万|百萬|千萬|以\s*[百千万亿萬億角分]|[(\[【][^)\]】]*[百千万亿萬億角分][)\]】]"
                       r"|[:：]\s*[百千万亿萬億角分]\s*$|[百千万亿萬億角分]\s*为|(?<![a-z])(?:thousands?|millions?|billions?|cents?|units?|k|mn|mio|bn|m)(?![a-z])"
                       r"|['’]000|[x×*]\s*1[,\s]?0{2,}|1[,\s]?000s|^[百千万亿萬億角分]$", re.I)
UNIT_KNOWN = re.compile(rf"(?:户名|戶名|账户名称|(?:客户|单位)(?:名称|全称|姓名))\s*[:：]\s*\S+|(?:开户|编制|填报|所属|本)?单位(?:名称|全称)?\s*[:：]?\s*[^\s:：,，;；]{{2,40}}?(?:公司|集团|厂|店|社|院|校|局|所|中心|委员会|合作社|事务所|经营部)"
                        rf"|(?:对方|收款|付款|往来|交易|开户|所属|本方|我方)单位|单位(?:名称|全称|账号|帐号|代码|地址)|(?:金额|计量|货币)?单位\s*[:：]?\s*{_CURRENCY}?\s*元(?![/a-z整])"
                        rf"|以\s*{_CURRENCY}?\s*元\s*为\s*单位|(?:币种|幣種|货币|貨幣|currency)\s*[:：]?\s*{_CURRENCY}元?", re.I)
# Two columns by these names say that money came and went. 收方 and 付方, 入库 and 出库, 增加 and 减少 are said of goods and debts too.
_SUM = r"(?:金额|金額|额|款|款项|发生额|资金)?"
RECEIVED = re.compile(rf"(?:本期|本次|交易)?(?:收入|存入|转入|轉入|汇入|匯入|进账)(?:方)?{_SUM}|(?:money|paid|transfer(?:red)?)in|deposits?|received", re.I)
PAID = re.compile(rf"(?:本期|本次|交易)?(?:支出|支取|取出|提取|转出|轉出|汇出|匯出|付出|付款)(?:方)?{_SUM}|(?:money|paid|transfer(?:red)?)out|withdrawals?|withdrawn", re.I)
# Kinds of account that hold money.
HOLDING = re.compile(r"活期|储蓄|儲蓄|存折|存款(?:账户|帐户|户)|(?:结算|結算|基本存款|一般存款|专用存款|备付金|监管|托管|资金|第三方存管)(?:账户|帐户|賬戶|专户|户(?![名口]))|借记卡|一卡通"
                     r"|savings|(?:current|checking|chequing|deposit) account|debit card", re.I)
# A statement of an account, with whose it is and its number: three signs that a supplier's or a loan's paper lacks one of.
STATEMENT = re.compile(r"(?:账户|帐户|賬戶)(?:交易|资金|收支|历史)*(?:明细|明細|流水|对账单|對賬單)|(?:银行|銀行)(?:交易)?(?:流水|对账单|對賬單)|account (?:statement|transactions?|activity)|statement of account", re.I)
HOLDER = re.compile(r"(?:户名|戶名|账户名称|帐户名称|account (?:name|holder))\s*[:：]?\s*\S", re.I)
NUMBER = re.compile(r"(?:账号|帐号|賬號|卡号|account (?:no|number)\.?)\s*[:：]?\s*[\d*][\d* -]{7,}", re.I)
# What only a debt, goods or a plan of payments has among its headings and lines.
BORROWED = re.compile(r"贷款|貸款|借款(?:合同|余额|账户)|放款|本金|罚息|利息[费額额]?|期数|分期|额度|額度|循环|垫款|入库|出库|发出|发货|供应商|供货|对账函|loan|principal|instal|credit (?:line|limit)|supplier", re.I)
# Goods, units and holdings, by the title or a heading: they come and go under the words of money.
HOLDINGS = re.compile(r"原料|物料|物资|收发|领料|库存|庫存|存货|仓库|持仓|持倉|份额|份額|申购|申購|赎回|贖回|计提|inventory|stock|units? held|holdings", re.I)
SHOP = re.compile(r"商店|超市|便利店|餐厅|餐饮|饭店|酒店|宾馆|药店|药房|加油站|影城|影院|百货|商场|专卖|咖啡|书店|面包|火锅|外卖|\b(?:store|market|mart|cafe|restaurant|hotel|pharmacy)\b", re.I)
TRADE = re.compile(r"货款|貨款|结算|結算|转账|轉賬|汇|匯|工资|薪|租|服务费|往来", re.I)
GOODS = re.compile(r"数量|數量|单价|單價|规格|品名|quantity|unit price", re.I)
# Two parties to a trade: the paper is one's account of the other, whatever bank is printed for paying.
RELATION = re.compile(r"供应商|供應商|供货|供貨|购货|销货|采购|採購|购销|甲方|乙方|往来(?:单位|客户|款项?|余额|结算)?\s*(?:对账|對賬|明细|明細|账(?!号|户)|函|单(?!位))|往来单位\s*[:：]|收款(?:银行|銀行|账户|帐户|账号|帐号|单位|人)\s*[:：]"
                      r"|(?:公司|厂|廠|集团|商行|经营部|门市部|合作社)\S{0,6}\s*(?:对账单|對賬單|对账函)|(?:欠|应收|应付|未付|未收|未结)(?:款|货款)|vendor|remit(?:tance)? to|pay(?:able)? to|invoice", re.I)
CUSTOMER = re.compile(r"客户|客戶|customer", re.I)
# Rows a debt rises or falls by. On an account of money each of them goes the other way.
RAISES_DEBT = re.compile(r"计提|計提|申购|申購|消费|消費|取现|取現|放款|年费|手续费|购物|purchase|cash advance|drawdown", re.I)
LOWERS_DEBT = re.compile(r"赎回|贖回|结息|还款到账|存款利息|payment received", re.I)
SPENT = re.compile(r"消费|消費|购物|purchase", re.I)
# Money a holder receives, by the words of a row, and what is lent or drawn on credit.
PAID_IN = re.compile(r"工资|薪资|薪金|奖金|代发|公积金|养老金|存款|现金存入|存入现金|结息|存款利息|利息收入|salary|payroll|deposit|interest paid", re.I)
LENT = re.compile(r"贷|貸|借款|放款|垫|分期|额度|loan|advance|drawdown", re.I)
# Words of a row that state its way by themselves. 工资, 退款, 消费 and the like do not.
# A return, a fee or a certificate names the payment it is about, and moves the other way or for another reason.
SAYS_NOTHING = re.compile(r"退|返|冲|沖|撤|费|費|证明|證明|失败|失敗|refund|return|revers|fee|charge|certificate", re.I)
SAYS_IN, SAYS_OUT = re.compile(r"收入|转入|轉入|汇入|匯入|存款|transfer in\b", re.I), re.compile(r"支出|转出|轉出|汇出|匯出|取款|取现|取現|withdrawal|transfer out\b", re.I)
_UNIT = re.compile(r"[（(][^（）()]*[）)]|\s")
_OPENING = re.compile(r"期初|承上|上期|上页|上頁|承前|opening|brought forward|b/f", re.I)


class Ask(NamedTuple):
    column: int | str  # a column, or DOCUMENT
    material: str
    question: str
    options: dict


class Checked(NamedTuple):
    state: str  # "supported", "suggest" or "open"
    reason: str
    moved: dict  # row -> signed sum, None where neither a step nor the words tell its way; empty unless supported


def figures(shape, rows):
    """The columns of the shape that hold sums on its postings."""
    found = []
    for column in sorted({column for row in shape.postings for column in rows[row]}):
        cells = [str(rows[row][column]).strip() for row in shape.postings if str(rows[row].get(column) or "").strip()]
        if (column not in (*shape.dates, *shape.segment) and cells
                and sum(table_shape.money(cell) is not None and len(re.sub(r"\D", "", cell.split(".")[0])) < 10 for cell in cells)
                >= len(cells) * table_shape.FILLED) and (any("." in cell for cell in cells) or not _coded(cells)):
            found.append(column)
    return found


def _fee(shape, column):
    """Whether the heading names a fee and nothing that belongs to a debt."""
    name = shape.headings.get(column, "")
    return bool(FEE.search(name)) and not re.search(r"息|本金|罚|interest|principal|penalt", name, re.I)


def explained(shape, rows):
    """The figures beside the payment that arithmetic accounts for in every row: they make up the very sum that moved
    the balance (gross less fee, units times price), or stand at one distance from the balance, or never change.

    Only towards that sum. Where the sum itself is a factor or a part of a further figure, the chain may be one of
    units or of principal and the money may stand elsewhere: nothing is explained then, and the words are asked.
    Principal and interest make a total just as a payment and its fee make the gross sum, so there the part taken off
    has to be a fee by its heading."""
    reading = shape.reading
    main = {reading.amount, reading.received, reading.paid, reading.fee, reading.balance} - {None}
    beside = [column for column in figures(shape, rows) if column not in main]
    if not beside or reading.scale != 100 or reading.fee:
        return set()
    cell = lambda row, column: table_shape.money(rows[row].get(column))
    figure = {column: {row: abs(cell(row, column) or Decimal(0)) for row in shape.postings} for column in beside}
    ways = [column for column in (reading.amount, reading.received, reading.paid) if column]
    moved = {row: sum(abs(cell(row, column) or Decimal(0)) for column in ways) for row in shape.postings}
    if any(len([column for column in ways if cell(row, column)]) != 1 for row in shape.postings):
        return set()

    def made(whole, parts, how):
        """Whether ``how`` of the parts gives ``whole`` in every row that has any of them, often enough to be no chance."""
        told = [row for row in shape.postings if any(part[row] for part in parts)]
        return len({whole[row] for row in told}) >= EXPLAINED and len(told) >= EXPLAINED and all(
            all(len({part[row] for row in told}) >= VARIED for part in parts[:1]) and how(whole[row], *(part[row] for part in parts))
            for row in told)

    # As far off as the coarser part was rounded when it was printed; a whole number is a count.
    half = lambda sum_: Decimal(5).scaleb(at - 1) if (at := sum_.as_tuple().exponent) < 0 else Decimal(0)

    def times(whole, one, other):
        off = {part: half(part) * two for part, two in ((one, other), (other, one)) if half(part) == max(half(one), half(other))}
        return one and other and abs(one * other - whole) <= half(whole) + max(off.values())
    plus = lambda whole, one, other: one and whole == one + other
    fee = lambda whole, gross, less: gross and less < gross and whole in (gross - less, gross + less)
    for one in beside:
        if made(figure[one], (moved,), lambda whole, part: whole == part):
            continue  # the same sum once more
        for other in beside:
            if one != other and (made(figure[one], (moved, figure[other]), times)
                                 or not _fee(shape, other) and made(figure[one], (moved, figure[other]), plus)):
                return set()
    found, sums, named = set(), [moved], HELD.fullmatch(_UNIT.sub("", shape.headings.get(reading.balance, "").split("·")[-1]))
    for column in beside:
        after = [cell(row, column) for row in shape.postings]
        held = [cell(row, reading.balance) for row in shape.postings]
        apart = {one - two for one, two in zip(after, held) if one is not None and two is not None}
        # The balance before the payment stands beside the one after it.
        before = None not in after and None not in held and all(abs(two - one) == moved[row] for row, one, two in zip(shape.postings, after, held))
        if len(after) >= EXPLAINED and None not in after and (len(set(after)) == 1 or named and (
                before or None not in held and len(apart) == 1)):  # else the words have to say which is the balance
            found.add(column)
        elif made(moved, (figure[column],), lambda whole, part: whole == part):
            found.add(column)
    while sums:
        whole = sums.pop()
        for one in beside:
            for other in beside:
                if one != other and not {one, other} <= found and (
                        made(whole, (figure[one], figure[other]), fee) or one < other and made(whole, (figure[one], figure[other]), times)):
                    found |= {one, other}
                    sums += [figure[one]]
    return found


def _coded(cells):
    """Whole numbers that are no sums: a flag of few values, a count of the rows, a clock written without colons."""
    figures_ = [int(re.sub(r"\D", "", cell) or 0) for cell in cells]
    return (len(set(figures_)) <= 4 or {abs(after - one) for one, after in zip(figures_, figures_[1:])} == {1}
            or all(re.fullmatch(r"(?:[01]?\d|2[0-3])[0-5]\d(?:[0-5]\d)?", cell) for cell in cells))


def asks(shape, rows, order="forward"):
    """One question per money heading, in one option order. The words shown are the table's headings and the lines
    above it, quoted as data; no figure is shown and nothing of what the arithmetic found."""
    if not shape or shape.header is None:
        return []
    options = MEANINGS if order == "forward" else dict(reversed(MEANINGS.items()))
    guard = (*MEANINGS, *MEANINGS.values())
    quote = lambda text, limit: shown_text.as_data(" ".join(str(text).split()), options=guard, limit=limit).text
    names = "、".join(quote(name, HEADING_CHARS) for _, name in sorted(shape.headings.items()))
    above = " ".join(str(text) for row in sorted(rows) if row < shape.header for _, text in sorted(rows[row].items())
                     if text is not None and str(text).strip() and str(text) not in shape.headings.values())
    asked, told = [], explained(shape, rows) if shape.reading else set()
    for column in figures(shape, rows):
        name = shape.headings.get(column)
        if column in told:
            continue
        if not name or len(name) > HEADING_CHARS or LEDGER.search(name) or shown_text.steers(name, guard):
            continue
        asked.append(Ask(column, f"{shown_text.PREFACE}一张账户流水表，每行是一笔交易。表上方写着：{quote(above, LINES_CHARS) if above else '（没有文字）'}。"
                                 f"全部表头依次是：{names}。\n现在只问其中一个表头：{quote(name, HEADING_CHARS)}。", QUESTION, dict(options)))
    return asked


def ask_document(shape, rows, order="forward"):
    """The question whose book the table is, from its words alone: the lines above, the headings and some of the rows'
    texts, quoted as data. No figure, date or number is shown."""
    options = DOCUMENTS if order == "forward" else dict(reversed(DOCUMENTS.items()))
    guard = (*DOCUMENTS, *DOCUMENTS.values())
    quote = lambda text, limit: shown_text.as_data(" ".join(str(text).split()), options=guard, limit=limit).text
    read, texts = {*shape.dates, *figures(shape, rows)}, []
    for row in shape.postings:
        for column, cell in sorted(rows[row].items()):
            text = " ".join(str(cell or "").split())
            if (column not in read and text and text not in texts and not re.search(r"\d{3}|\d[.,]\d|^[\W\d]+$", text)
                    and not shown_text.steers(text, guard)):
                texts.append(text)
    step = max(1, len(texts) // ROW_TEXTS)
    above = _above(shape, rows)
    return Ask(DOCUMENT, f"{shown_text.PREFACE}一张有余额的表。表上方写着：{quote(above, LINES_CHARS) if above else '（没有文字）'}。\n"
                         f"全部表头依次是：{'、'.join(quote(name, HEADING_CHARS) for _, name in sorted(shape.headings.items()))}。\n"
                         f"行内文字举例：{'、'.join(quote(text, HEADING_CHARS) for text in texts[::step][:ROW_TEXTS]) or '（没有文字）'}。",
               DOCUMENT_QUESTION, dict(options))


def expected(shape):
    """{column: the meanings that fit what the arithmetic found}."""
    reading = shape.reading
    said = {reading.balance: {"BEFORE"} if reading.before else {"HELD"}}
    if reading.kind == "split":
        said |= {reading.received: {"IN"}, reading.paid: {"OUT"}}
    else:
        # A table that lists one way only may name its one sum by that way.
        ways = {sum_ > 0 for sum_ in shape.moved.values() if sum_}
        said[reading.amount] = {"SUM"} | ({"IN" if ways == {True} else "OUT"} if len(ways) == 1 else set())
    if reading.fee:
        said[reading.fee] = {"OTHER"}
    return said


def _opening(shape, rows):
    """The one balance a line above the first posting names as brought forward, or None."""
    found = set()
    for row, cells in rows.items():
        if row < shape.postings[0] and any(_OPENING.search(str(text or "")) for text in cells.values()):
            found |= {table_shape.money(text) for text in cells.values()} - {None}
    return found.pop() if len(found) == 1 else None


def _first(shape, rows, moved):
    """(the sums with those of the rows up to the first balance, whether the printed opening balance bears them out).

    No step tells these rows. The opening balance does, where it is printed and the chain is one and runs down."""
    reading, opening, start = shape.reading, _opening(shape, rows), []
    if opening is None or shape.segment or shape.still or reading.order != "down" or reading.before or reading.fee:
        return moved, False
    for row in shape.postings:
        start.append(row)
        if (after := table_shape.money(rows[row].get(reading.balance))) is not None:
            break
    else:
        return moved, False
    figure = lambda row, column: table_shape.money(rows[row].get(column)) or Decimal(0)
    if reading.kind == "split":
        told = {row: figure(row, reading.received) - figure(row, reading.paid) for row in start}
    else:
        told = {row: figure(row, reading.amount) for row in start}
    told = {row: sum_ * reading.scale / 100 for row, sum_ in told.items()}
    if reading.kind == "balance" and len(start) == 1 and after - opening == -told[start[0]]:
        told = {start[0]: after - opening}
    return ({**moved, **told}, True) if after - opening == sum(told.values()) else (moved, False)


def _above(shape, rows):
    return " ".join(str(text) for row, cells in rows.items() if row < shape.header for text in cells.values() if text)


def _plain(shape, rows, stated=False):
    """Whether the balance is by its heading money on an account, or the rows have ``stated`` it, and nothing beside it
    says another book or a debt."""
    name = _UNIT.sub("", shape.headings.get(shape.reading.balance, "").split("·")[-1])
    words = f"{_above(shape, rows)} {' '.join(shape.headings.values())}"
    return (bool(HELD.fullmatch(name)) or stated) and not shape.owed and not OTHER_BOOK.search(words) and not (
        OTHER_TITLE.search(_above(shape, rows)) or CARD.search(words))


def _rows_say(shape, rows, moved):
    """How many different texts of the rows state the way the row moved, and how many the other one."""
    read = {*shape.dates, *figures(shape, rows)}
    told = {True: set(), False: set()}
    for row, sum_ in moved.items():
        text = " ".join(str(cell) for column, cell in rows[row].items() if cell and column not in read)
        came, went = bool(SAYS_IN.search(text)), bool(SAYS_OUT.search(text))
        if sum_ and came != went and not SAYS_NOTHING.search(text):
            told[came == (sum_ > 0)].add(row)
    return len(told[True]), len(told[False])


def _unit_open(text):
    """Whether a line or a heading speaks of a unit in any way that is not plain yuan or a known currency."""
    text = unicodedata.normalize("NFKC", str(text)).strip()
    return bool(UNIT_TALK.search(UNIT_KNOWN.sub(" ", text)))


def _heading_open(name):
    """The same for a money heading, where anything in brackets or behind the name has to be understood."""
    name = unicodedata.normalize("NFKC", str(name)).split("·")[-1].strip()
    rest = re.sub(r"[(\[【]([^()\[\]【】]*)[)\]】]", lambda found: "" if IN_BRACKETS.fullmatch(found[1].strip()) else "?", name)
    return "?" in rest or bool(re.search(r"[\d*×/|]|['’]0", rest)) or _unit_open(rest)


def _both_ways(shape, rows, moved):
    return all(_rows_say(shape, rows, {row: sum_ for row, sum_ in moved.items() if sum_ and (sum_ > 0) == up})[0] for up in (True, False))


def doubt(shape, rows):
    """Why the figures may not be the money they look like, whatever a heading is said to mean, or None.

    A unit multiplies every sum, wherever it is named: what speaks of one and is not understood stops the table. A side
    printed in a column (借, 借余, OD) has to be a known one in every row and go the way the balance went; an empty one
    stands only beside a balance of nothing, and one side throughout only where it says that the money is held."""
    reading, postings = shape.reading, set(shape.postings)
    money_ = [column for column in (reading.amount, reading.received, reading.paid, reading.balance) if column]
    if any(_heading_open(shape.headings.get(column, "")) for column in money_) or any(
            _unit_open(text) for row, cells in rows.items() if row not in postings and row != shape.header
            for text in cells.values() if text and table_shape.money(text) is None):
        return "unit_named"
    figures_ = {*shape.dates, *figures(shape, rows)}
    for column in sorted({column for row in shape.postings for column in rows[row]} - figures_):
        written = {row: _side(rows[row].get(column)) for row in shape.postings}
        values = {text for text in written.values() if text not in NO_SIDE}
        if not (SIDE_NAME.search(shape.headings.get(column, "")) or values and len(values) <= 4 and any(map(SIDE_LIKE.fullmatch, values))):
            continue
        for row, text in written.items():
            if SIDES.get(text) is None and (text not in NO_SIDE or table_shape.money(rows[row].get(reading.balance)) != 0):
                return "side_not_understood"
        if {SIDES[text] for text in values} == {-1} and any(LEDGER_SIDE.fullmatch(text) for text in values) or any(
                sum_ and written[row] in SIDES and (sum_ > 0) != (SIDES[written[row]] > 0) for row, sum_ in shape.moved.items()
                ) and not {SIDES[text] for text in values} == {1}:
            return "side_against_the_balance"
    return None


def _side(text):
    text = unicodedata.normalize("NFKC", str(text or "")).strip().casefold()
    return re.sub(r"[\s.()/\\]", "", text) or text


def money_held(shape, rows, moved):
    """Whether the table itself shows that its balance is the holder's money, so that a rise is money received.

    Every debt, stock or other party's book closes as well with every way turned, and no list of their names is ever
    whole. So it takes a sign only money held has: two columns named for money received and paid, the one that raises
    the balance being the received one; a kind of account that holds money named above; or two rows and more that rise
    under words no debt rises by (a salary, a deposit). A sign of a debt or another's book stops it."""
    reading = shape.reading
    above = _above(shape, rows)
    agree, against = _rows_say(shape, rows, moved)
    # An unknown balance heading is made good only by rows that say both ways: money in as it rises, out as it falls.
    if not _plain(shape, rows, stated=agree >= 2 and not against and _both_ways(shape, rows, moved)):
        return False
    words, holding = f"{above} {' '.join(shape.headings.values())}", HOLDING.search(above)
    if against > 1 or BORROWED.search(words) or HOLDINGS.search(words) or RELATION.search(above) or GOODS.search(words) and not holding or _like_a_debt(shape, rows, moved):
        return False
    name = lambda column: _UNIT.sub("", unicodedata.normalize("NFKC", shape.headings.get(column, "")).split("·")[-1])
    return bool(reading.kind == "split" and RECEIVED.fullmatch(name(reading.received)) and PAID.fullmatch(name(reading.paid))
                or not against and _received(shape, rows, moved) >= 2
                or _fits(shape, rows, moved) and (
                    holding or _both_accounts(shape, rows) or not (CASH_BOOK.search(above) or CUSTOMER.search(words))
                    and STATEMENT.search(above) and HOLDER.search(above) and NUMBER.search(above)))


def _texts(shape, rows, moved):
    """(how the balance moved, the words) of the rows that moved it. A side (贷) is no word: `doubt` reads it."""
    read = {*shape.dates, *figures(shape, rows)}
    return [(sum_, " ".join(str(cell) for column, cell in rows[row].items()
                             if cell and column not in read and _side(cell) not in SIDES))
            for row, sum_ in moved.items() if sum_]


def _fits(shape, rows, moved):
    """Whether any row moves the balance as money held moves and a debt doesn't: a title alone leaves that open."""
    return any(not SAYS_NOTHING.search(text) and not LENT.search(text) and (
        (SAYS_IN.search(text) or PAID_IN.search(text)) if sum_ > 0 else (SAYS_OUT.search(text) or SPENT.search(text)))
        for sum_, text in _texts(shape, rows, moved))


def _both_accounts(shape, rows):
    """Whether each row prints the holder's own account number and has a column for the other party's: a list of
    transfers between accounts, which no supplier, card or loan writes of itself."""
    own = [column for column, name in shape.headings.items() if OWN_COLUMN.search(name.split("·")[-1]) and not PARTY_COLUMN.search(name)]
    return any(all(ACCOUNT.fullmatch(str(rows[row].get(column) or "").strip()) for row in shape.postings) for column in own) and any(
        PARTY_COLUMN.search(name) and any(ACCOUNT.fullmatch(str(rows[row].get(column) or "").strip()) for row in shape.postings)
        for column, name in shape.headings.items())


def _like_a_debt(shape, rows, moved):
    """Whether any row moves the balance the way a debt moves: up with a purchase, down with a payment received."""
    return any((RAISES_DEBT.search(text) or SHOP.search(text) and not TRADE.search(text) if sum_ > 0 else LOWERS_DEBT.search(text))
               and not re.search(r"退|返|冲|撤|refund|revers", text, re.I) for sum_, text in _texts(shape, rows, moved))


def _received(shape, rows, moved):
    """How many rows rise under words that name money a holder receives."""
    return sum(bool(sum_ > 0 and PAID_IN.search(text)) and not (SAYS_NOTHING.search(text) or LENT.search(text))
               for sum_, text in _texts(shape, rows, moved))


def check(shape, rows, said, *, reviewed=None):
    """``said``: {column: the one meaning both judges give in both orders, or None}, and under ``DOCUMENT`` whose book
    they say it is; ``reviewed``: the same of the review.

    A debt turns every way and shows in no figure, and so do another party's ledger, a card's balance under a neutral
    heading and a running net. So the review always says as well what the balance is and whose book the table is, and
    anything but plain money on an account needs rows that state their way in words. A debt is only ever suggested."""
    if not shape or not shape.reading:
        return Checked("suggest", "no_balance_closes", {})
    if shape.header is None:
        return Checked("suggest", "no_heading", {})
    if len({order for orders in shape.day_orders.values() for order in orders}) != 1 and any(
            _year_last(rows[row].get(column)) for column in shape.day_orders for row in shape.postings):
        return Checked("open", "day_and_month_untold", {})
    if not shape.day_orders:
        return Checked("open", "dates_out_of_line", {})
    if reason := doubt(shape, rows):
        return Checked("suggest", reason, {})
    reading, expected_ = shape.reading, expected(shape)
    ledger = {column for column in expected_ if column != reading.balance and LEDGER.search(shape.headings.get(column, ""))}
    balance = said.get(reading.balance)
    if balance == "OWED" or shape.owed or DEBT.search(f"{_above(shape, rows)} {' '.join(shape.headings.values())}"):
        return Checked("suggest", "debt_not_adopted", {})
    if not reviewed or not balance or reviewed.get(reading.balance) != balance:
        return Checked("suggest", "balance_needs_the_review", {})
    book = said.get(DOCUMENT)
    if not book or reviewed.get(DOCUMENT) != book:
        return Checked("suggest", "document_unsettled", {})
    if book != "BANK" and not (book == "CASH" and CASH_BOOK.search(_above(shape, rows))):
        return Checked("suggest", "not_an_accounts_book", {})
    # Units with their stock, points, frozen sums and a loan's principal close a chain of their own beside the money.
    told = explained(shape, rows)
    for column in figures(shape, rows):
        if column not in told and column not in expected_ and said.get(column) in (None, "SUM", "IN", "OUT", "OWED"):
            return Checked("suggest", "another_sum_beside", {})
    for column, fits in expected_.items():
        if column not in ledger and said.get(column) not in fits:
            return Checked("open" if said.get(column) else "suggest", "words_against_the_balance" if said.get(column) else "heading_unsettled", {})
    if ledger and reading.kind != "split":
        return Checked("suggest", "ledger_side_alone", {})
    moved, opened = _first(shape, rows, shape.moved)
    named = reading.amount and said.get(reading.amount) in ("IN", "OUT")
    if named and reading.kind == "balance" and not reading.fee:
        way = 1 if said[reading.amount] == "IN" else -1
        moved = {row: sum_ if sum_ is not None else way * table_shape.money(rows[row].get(reading.amount)) * reading.scale / 100
                 for row, sum_ in moved.items()}
    if not money_held(shape, rows, moved):
        return Checked("suggest", "whose_balance_untold", {})
    if shape.one_way and not opened and not named and (reading.kind != "split" or ledger):
        return Checked("suggest", "one_way_only", {})
    return Checked("supported", "words_and_balance_agree", moved)


def _year_last(text):
    return bool(re.match(r"\d{1,2}[-/.]\d{1,2}[-/.]\d{4}", str(text or "").strip()))
