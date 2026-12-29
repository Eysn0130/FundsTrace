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
FEE = re.compile(r"费|税|佣金|\b(?:fees?|charges?|commission|tax|duty)\b", re.I)
HEADING_CHARS, LINES_CHARS = 60, 200
# Debit and credit name a side of a ledger, and whose ledger it is no heading says: a bank's debit is money out, a
# company's own cash book writes money in there. Not asked; the balance alone tells which side is which.
LEDGER = re.compile(r"借方|贷方|貸方|借记|贷记|(?<![a-z])(?:debits?|credits?|dr|cr)(?![a-z])", re.I)
# A printed sign that the balance is a debt, in a heading or a line above the table. "信用卡" alone is a kind of card.
DEBT = re.compile(r"欠款|欠付|透支|应还|應還|已用额度|信用额度|信用額度|贷款余额|amount owed|outstanding|credit limit|overdrawn|overdraft|(?<![a-z])od(?![a-z])", re.I)
# A balance whose heading says no more than money on an account. Any other (本期余额, New Balance, 净支出累计) may be a
# card's debt or a count of something else, which closes as well with every way turned.
HELD = re.compile(r"(?:账面|帐面|账户|帐户|戶口|本次|资金|当前|交易后|交易後|期后|后)?(?:余额|餘額|结余|結餘|结存|結存|资金额)|(?:running|account|ledger|book)?balance", re.I)
# Whose book it is: a bank, an account or a kind of account named above the table, or a column of own accounts.
OWN_BOOK = re.compile(r"账号|帐号|賬號|戶口號碼|卡号|卡號|开户|開戶|银行|銀行|信用社|(?:活期|储蓄|結算|结算|资金|存款|监管|专用)(?:账户|帐户|戶口)|bank|account n|a/c", re.I)
OWN_COLUMN = re.compile(r"(?:本方|我方|本人|查询|所属|签约)\S*(?:账|帐|卡)")
OTHER_BOOK = re.compile(r"应收|應收|应付|應付|预收|预付|积分|積分|receivable|payable|points", re.I)
# The same in the lines above the table, where 往来账号 is no heading of the other party.
OTHER_TITLE = re.compile(r"往来(?:明细|对账|對賬|账(?!号|户)|帐(?!号|户))|(?:客户|供应商|供應商|供货商|员工|职工)\S{0,4}(?:往来|对账|對賬)|借支|备用金"
                         r"|supplier|vendor|customer (?:account|statement|ledger)", re.I)
CASH_BOOK = re.compile(r"(?:现金|銀行|银行|存款|出纳)\S{0,4}日记[账帐]|日记[账帐]|cash ?book|bank ?book", re.I)
# A card's bill that doesn't call itself one.
CARD = re.compile(r"信用卡|贷记卡|白金卡|金卡|钻石卡|普卡|消费明细|visa|master\s?card|amex|american express|platinum|credit card", re.I)
# The side a balance or a payment stands on, printed in a column of its own.
SIDES = {"借": -1, "借方": -1, "d": -1, "dr": -1, "od": -1, "透支": -1, "贷": 1, "貸": 1, "贷方": 1, "c": 1, "cr": 1}
UNIT_WORD = re.compile(r"[百千万亿萬億]元|单位\s*[:：]?\s*(?:人民币|人民幣)?\s*[分角百千万亿萬億]|[（(\[【/]\s*(?:人民币|人民幣)?\s*[分角百千万亿萬億]\s*(?:[）)\]】]|$)"
                       r"|(?<![积積])[分角]$|'000|(?<![a-z])(?:thousands?|millions?|cents?|k|mn)(?![a-z])", re.I)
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
                                 or not FEE.search(shape.headings.get(other, "")) and made(figure[one], (moved, figure[other]), plus)):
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


def _plain(shape, rows):
    """Whether the balance is by its heading money on an account, and nothing beside it says another book or a debt."""
    name = _UNIT.sub("", shape.headings.get(shape.reading.balance, "").split("·")[-1])
    words = f"{_above(shape, rows)} {' '.join(shape.headings.values())}"
    return bool(HELD.fullmatch(name)) and not shape.owed and not OTHER_BOOK.search(words) and not (
        OTHER_TITLE.search(_above(shape, rows)) or CARD.search(words))


def _own_book(shape, rows):
    return bool(OWN_BOOK.search(_above(shape, rows)) or any(map(OWN_COLUMN.search, shape.headings.values())))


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


def doubt(shape, rows):
    """Why the figures may not be the money they look like, whatever a heading is said to mean, or None.

    A unit named for the table or its balance multiplies every sum. A side printed beside the balance (借, OD) says
    that the account is overdrawn; one beside each payment has to go the way the balance went."""
    reading = shape.reading
    above = [text for row, cells in rows.items() if row < shape.header for text in cells.values() if text]
    if any(UNIT_WORD.search(str(text).strip()) for text in (*above, *(shape.headings.get(column, "") for column in (
            reading.balance, *(() if reading.scale != 100 else (reading.amount, reading.received, reading.paid)))))):
        return "unit_named"
    both = len({sum_ > 0 for sum_ in shape.moved.values() if sum_}) == 2
    for column in {column for row in shape.postings for column in rows[row]}:
        marks = {row: SIDES.get(str(rows[row].get(column) or "").strip().casefold()) for row in shape.postings}
        written = [str(rows[row].get(column) or "").strip() for row in shape.postings]
        if not any(marks.values()) or any(text and mark is None for text, mark in zip(written, marks.values())):
            continue
        found = set(marks.values()) - {None}
        if (both and found == {-1}) or len(found) == 2 and any(
                sum_ and marks[row] and (sum_ > 0) != (marks[row] > 0) for row, sum_ in shape.moved.items()):
            return "side_against_the_balance"
        if not both and any(sum_ and marks[row] and (sum_ > 0) != (marks[row] > 0) for row, sum_ in shape.moved.items()):
            return "side_against_the_balance"
    return None


def money_held(shape, rows, moved):
    """Whether the ways the balance gave stand: it is plainly money on an account of one's own, or the rows say them.

    Two named columns name their ways; a debit, a credit or one sum does not, and needs a book that is one's own."""
    reading = shape.reading
    named = reading.kind == "split" and not any(LEDGER.search(shape.headings.get(column, ""))
                                               for column in (reading.received, reading.paid))
    agree, against = _rows_say(shape, rows, moved)
    # A single row that states the other way may be a slip of the text; two are the table's own voice.
    return against < 2 and (_plain(shape, rows) and (named or _own_book(shape, rows)) or agree >= 2 and not against)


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
