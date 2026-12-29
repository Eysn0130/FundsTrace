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

VERSION = "table-question-v1|" + table_shape.VERSION + "|" + shown_text.VERSION
QUESTION = "这个表头说的是什么金额？只按表头的字面意思选一项。"
MEANINGS = {
    "IN": "收到的钱：记入本账户的金额",
    "OUT": "付出的钱：从本账户付出的金额",
    "SUM": "这笔交易的金额，表头没有说是收到还是付出",
    "HELD": "这笔交易以后账户里有的钱：余额",
    "BEFORE": "这笔交易以前账户里有的钱",
    "OWED": "还欠着的钱：欠款、应还款、已用的额度",
    "OTHER": "别的数：手续费、可用额度、份额、单价、成交额、累计合计等",
}
HEADING_CHARS, LINES_CHARS = 60, 200
# Debit and credit name a side of a ledger, and whose ledger it is no heading says: a bank's debit is money out, a
# company's own cash book writes money in there. Not asked; the balance alone tells which side is which.
LEDGER = re.compile(r"借方|贷方|貸方|借记|贷记|(?<![a-z])(?:debits?|credits?|dr|cr)(?![a-z])", re.I)
# A printed sign that the balance is a debt, in a heading or a line above the table. "信用卡" alone is a kind of card.
DEBT = re.compile(r"欠款|欠付|透支|应还|應還|已用额度|信用额度|信用額度|贷款余额|amount owed|outstanding|credit limit", re.I)
_OPENING = re.compile(r"期初|承上|上期|上页|上頁|承前|opening|brought forward|b/f", re.I)


class Ask(NamedTuple):
    column: int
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
    asked = []
    for column in figures(shape, rows):
        name = shape.headings.get(column)
        if not name or len(name) > HEADING_CHARS or LEDGER.search(name) or shown_text.steers(name, guard):
            continue
        asked.append(Ask(column, f"{shown_text.PREFACE}一张账户流水表，每行是一笔交易。表上方写着：{quote(above, LINES_CHARS) if above else '（没有文字）'}。"
                                 f"全部表头依次是：{names}。\n现在只问其中一个表头：{quote(name, HEADING_CHARS)}。", QUESTION, dict(options)))
    return asked


def _expected(shape):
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


def check(shape, rows, said, *, reviewed=None):
    """``said``: {column: the one meaning both judges give in both orders, or None}; ``reviewed``: the same of the review.

    A debt turns every way and shows in no figure: it needs the review as well, and a printed sign."""
    if not shape or not shape.reading:
        return Checked("suggest", "no_balance_closes", {})
    if shape.header is None:
        return Checked("suggest", "no_heading", {})
    if len({order for orders in shape.day_orders.values() for order in orders}) != 1 and any(
            _year_last(rows[row].get(column)) for column in shape.day_orders for row in shape.postings):
        return Checked("open", "day_and_month_untold", {})
    if not shape.day_orders:
        return Checked("open", "dates_out_of_line", {})
    reading, expected = shape.reading, _expected(shape)
    ledger = {column for column in expected if LEDGER.search(shape.headings.get(column, ""))}
    balance = said.get(reading.balance)
    debt = balance == "OWED"
    if debt or shape.owed or "OWED" in said.values():
        words = " ".join(str(text) for row, cells in rows.items() if row <= shape.header for text in cells.values() if text)
        if not reviewed or reviewed.get(reading.balance) != balance or balance not in ("OWED", "HELD") or reading.before:
            return Checked("suggest", "debt_needs_the_review", {})
        if debt and not DEBT.search(words):
            return Checked("suggest", "debt_without_a_printed_sign", {})
        if not debt and DEBT.search(shape.headings.get(reading.balance, "")):
            return Checked("open", "words_against_the_printed_sign", {})
        if debt:
            expected[reading.balance] = {"OWED"}
            if reading.kind == "split":
                expected |= {reading.received: {"OUT"}, reading.paid: {"IN"}}
            else:
                expected[reading.amount] = {"SUM"}
    for column, fits in expected.items():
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
    if shape.one_way and not opened and not named and (reading.kind != "split" or ledger):
        return Checked("suggest", "one_way_only", {})
    return Checked("supported", "words_and_balance_agree", {row: sum_ if sum_ is None or not debt else -sum_ for row, sum_ in moved.items()})


def _year_last(text):
    return bool(re.match(r"\d{1,2}[-/.]\d{1,2}[-/.]\d{4}", str(text or "").strip()))
