"""What a payment table states by its cells alone, before any word of its headings is understood.

The import finds a table by the words it knows. An unfamiliar bank writes others, and the whole table stays unread,
although its dates, sums and running balance leave one reading only. Here the balance decides: every reading of the
money columns that closes the chain, row by row in exact decimals, is tried, and only one movement of the money may
remain. Words are asked for afterwards, for what no cell can show: whose the other numbers are, what a remark is, and
whether a balance is money held or money owed (``owed``): a card's debt closes as well, turned round.

Pure and read-only; nothing calls it yet. ``rows`` are all original rows of one sheet, {row: {column: text}}.
"""
from collections import Counter
from decimal import Decimal, InvalidOperation
from itertools import combinations, permutations
import re
import unicodedata
from typing import NamedTuple

VERSION = "table-shape-v1"
SCAN = 30         # rows a heading is looked for in
STEPS = 6         # closing steps, with
AMOUNTS = 5       # different sums among them
FILLED = 0.9      # of a column's written cells have its form

_DATE = re.compile(r"(?:19|20)\d\d\s*([-/.年])\s*\d{1,2}\s*[-/.月]\s*\d{1,2}日?(?:[\sT]+\d{1,2}[:：]\d\d(?:[:：]\d\d)?(?:\.\d+)?)?"
                   r"|(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?:\d{6})?|\d{1,2}[-/.]\d{1,2}[-/.](?:19|20)\d\d(?:\s+\d{1,2}:\d\d(?::\d\d)?)?")
_FIGURE = re.compile(r"[-+−－]?\s*(?:\d{1,3}(?:,\d{3})+|\d{1,11})(?:\.\d{1,4})?|\((?:\d{1,3}(?:,\d{3})+|\d{1,11})(?:\.\d{1,4})?\)|[-+−－]?\.\d{1,4}")
_OWED = re.compile(r"欠|应还|应付款|已用|透支|未还|贷款|借款余额|信用卡|贷记卡|(?<!对)账单|owed|due|outstanding|credit card|loan", re.I)


_NAME_LABEL = re.compile(r"(?:户名|戶名|(?:账户|帐户|賬戶|客户|客戶|单位|持有人)(?:名称|名稱|姓名)|姓名|account (?:name|holder)|customer name)\s*[:：]?", re.I)
_NAMED = re.compile(_NAME_LABEL.pattern.removesuffix("?") + r"\s*(\S+)", re.I)


class Reading(NamedTuple):
    """How the money columns are read; physical columns, None where unused."""
    kind: str  # "split" (paid and received), "signed", "balance" (the way comes from the balance)
    amount: int | None
    received: int | None
    paid: int | None
    fee: int | None
    balance: int
    order: str  # "down" or "up": the way the postings run in time
    before: bool  # the balance is the one before the posting
    scale: int  # a sum in the balance column's unit times this


class Shape(NamedTuple):
    header: int | None  # the heading's last line, None where the table has none
    headings: dict  # column -> heading, an upper line before it
    postings: tuple  # the rows that state a posting
    beside: tuple  # the other written rows below the heading: totals, repeated headings, continuations
    dates: tuple  # the columns that hold a date
    segment: tuple  # the columns whose values part the chains (accounts, currencies)
    reading: Reading | None
    moved: dict  # row -> the signed sum of the posting, None where no step tells its way, zero on a ``still`` row
    steps: int
    day_orders: dict  # date column -> "mdy", "dmy" or both: the readings that keep the dates in line
    still: tuple | None  # (column, value): the balance does not move on any row with this value, and on every other
    one_way: bool  # every closed step goes one way: a running total of the sums closes just so
    owed: bool  # words say or may say that the balance is a debt: the ways are then the other way round


def money(text):
    text = unicodedata.normalize("NFKC", str(text or "")).strip().replace("−", "-").lstrip("¥").strip()
    if not _FIGURE.fullmatch(text):
        return None
    if text.startswith("("):
        text = "-" + text[1:-1]
    try:
        return Decimal(text.replace(",", "").replace(" ", ""))
    except InvalidOperation:
        return None


def dated(text):
    return bool(_DATE.fullmatch(unicodedata.normalize("NFKC", str(text or "")).strip()))


def day(text, order="mdy"):
    """A date as YYYYMMDD, or None where it is none. ``order`` tells which part comes first where the year stands last."""
    parts = re.findall(r"\d+", unicodedata.normalize("NFKC", str(text or "")))
    if not dated(text):
        return None
    if len(parts[0]) >= 8:
        return parts[0][:8]
    if len(parts[0]) == 4:
        year, month, date = parts[:3]
    else:
        (month, date), year = (parts[:2] if order == "mdy" else parts[1::-1]), parts[2]
    return f"{year}{month.zfill(2)}{date.zfill(2)}" if 1 <= int(month) <= 12 and 1 <= int(date) <= 31 else None


def _wordy(text):
    return not dated(text) and money(text) is None and not re.search(r"\d{5}", text)


def _heading(written):
    """(the heading's row or None, the first posting's row), by the first row that has a date and a sum."""
    numbers = list(written)
    first = next((at for at, number in enumerate(numbers[:SCAN]) if any(map(dated, written[number].values()))
                  and sum(money(text) is not None and not dated(text) for text in written[number].values()) >= 1), None)
    if first is None:
        return None, None
    for number in reversed(numbers[:first]):
        cells = written[number]
        if len(cells) >= 3 and all(map(_wordy, cells.values())) and len(cells) * 2 >= len(written[numbers[first]]):
            return number, numbers[first]
    return None, numbers[first]


def _labels(written, header):
    """The heading of each column, with the words of a line above that spans several columns before it."""
    if header is None:
        return {}
    names = dict(written[header])
    above = [number for number in written if number < header]
    if above and len(upper := written[above[-1]]) >= 2 and above[-1] == header - 1 and all(map(_wordy, upper.values())):
        spans, group = {}, None
        for column in range(1, max(names) + 1):
            group = upper.get(column, group)
            spans[column] = group
        if len(set(names.values())) < len(names):  # The lower line alone says a thing twice: it needs the upper one.
            return {column: f"{spans[column]}·{name}" if spans.get(column) and spans[column] != name else name for column, name in names.items()}
    return names


def _steps(rows, reading, still=None):
    """({row: (signed sum, movement of the balance) or None}, closed steps, the ways they went, rows they
    cover) of one chain; None where
    a step does not close."""
    if reading.order == "up":
        rows = rows[::-1]
    found, closed, last, waiting, ways, covered = {}, 0, None, [], set(), 0
    for number, cells in rows:
        balance = money(cells.get(reading.balance))
        if still and cells.get(still[0]) == still[1]:
            if last is None and balance is not None and not reading.before:
                last = balance
            elif balance is None or balance != last or waiting:
                return None
            found[number] = (Decimal(0), Decimal(0))
            continue
        fee = money(cells.get(reading.fee)) or Decimal(0) if reading.fee else Decimal(0)
        if reading.kind == "split":
            got, paid = (money(cells.get(column)) or Decimal(0) for column in (reading.received, reading.paid))
            if bool(got) == bool(paid):
                return None
            sum_ = got - paid
        else:
            sum_ = money(cells.get(reading.amount))
            if not sum_ or reading.kind == "balance" and sum_ < 0:  # a printed sign says the way: it is never passed over
                return None
        waiting.append((number, sum_ * reading.scale / 100, fee))
        if balance is None:
            if reading.kind == "balance" or reading.before:
                return None
            continue
        if last is not None:
            gap = balance - last
            told, waiting = (waiting[:-1], waiting[-1:]) if reading.before else (waiting, [])
            if reading.kind == "balance":
                [(earlier, sum_, fee)] = told
                if not gap or gap not in (abs(sum_) - fee, -abs(sum_) - fee):
                    return None
                found[earlier] = (abs(sum_) if gap > 0 else -abs(sum_), gap)
            else:
                if gap != sum(sum_ - fee for _, sum_, fee in told):
                    return None
                found.update((earlier, (sum_, sum_ - fee)) for earlier, sum_, fee in told)
            closed += 1
            covered += len(told)
            ways |= {found[earlier][0] > 0 for earlier, *_ in told}
        elif not reading.before:
            # Several rows before the first balance hold together by nothing: they stay untold.
            found.update((earlier, None if reading.kind == "balance" or len(waiting) > 1 else (sum_, sum_ - fee)) for earlier, sum_, fee in waiting)
            covered += len(waiting) - 1
            waiting = []
        last = balance
    found.update((earlier, None if reading.kind == "balance" else (sum_, sum_ - fee)) for earlier, sum_, fee in waiting)
    return found, closed, ways, covered


def _order(rows, dates):
    """(the ways the postings may run by their dates, {date column: the orders of day and month that keep them in line})."""
    ways, orders = set(), {}
    for column in dates:
        written = [cells[column] for _, cells in rows if cells.get(column)]
        for order in ("mdy", "dmy"):
            days = [day(text, order) for text in written]
            if None in days:
                continue
            if days == sorted(days) or days == sorted(days, reverse=True):
                orders.setdefault(column, []).append(order)
                if days != days[::-1]:
                    ways.add("down" if days == sorted(days) else "up")
    return tuple(ways) if len(ways) == 1 else ("down", "up"), {column: tuple(found) for column, found in orders.items()}


def _readings(cells_of, figures, order):
    whole = [column for column in figures if len(cells_of[column]) == max(len(cells_of[one]) for one in figures)]
    for way in order:
        for before in (False, True):
            for scale in (100, 1, 10000, 1000000):
                for balance in figures:
                    for one in figures:
                        if one == balance:
                            continue
                        fees = [None, *(column for column in figures if column not in (one, balance))]
                        if one in whole:
                            for fee in fees:
                                yield Reading("signed", one, None, None, fee, balance, way, before, scale)
                                yield Reading("balance", one, None, None, fee, balance, way, before, scale)
                    for received, paid in permutations([column for column in figures if column != balance], 2):
                        for fee in (None, *(column for column in figures if column not in (balance, received, paid))):
                            yield Reading("split", None, received, paid, fee, balance, way, before, scale)


def _segments(rows, columns, taken):
    """No parting first, then each column of few, repeated values, then two of them."""
    yield ()
    few = []
    for column in columns:
        values = Counter(cells.get(column, "") for _, cells in rows)
        if column not in taken and 1 < len(values) <= len(rows) // 3 and "" not in values:
            few.append(column)
    yield from ((column,) for column in few)
    yield from combinations(few, 2)


def _codes(rows, columns, taken):
    """Each value of a column of few values that stands on fewer rows than the others together."""
    for column in columns:
        values = Counter(cells.get(column, "") for _, cells in rows)
        if column not in taken and 2 <= len(values) <= 4:
            yield from ((column, value) for value, count in values.items() if value and count * 2 < len(rows))


def _closing(chain, cells_of, figures, columns, dates, order, stills, lone):
    """The first parting of the rows and code that close: (segment, code, reading, sums, steps, one way), None where
    none or several movements of the balance are left. A part without a closed step proves nothing: its rows stay
    untold, and it is allowed only with ``lone``, after a code that holds the balance still was tried."""
    for still in stills:
        for segment in _segments(chain, columns, dates):  # an account number may be written like a sum
            parts, closing = {}, []
            for number, cells in chain:
                parts.setdefault(tuple(cells.get(column) for column in segment), []).append((number, cells))
            if segment and not lone and any(len(part) < 2 for part in parts.values()):
                continue
            for reading in _readings(cells_of, [column for column in figures if column not in segment], order):
                told, steps, ways, covered = {}, 0, set(), 0
                for part in parts.values():
                    if (one := _steps(part, reading, still)) is None:
                        break
                    told.update(one[0] if one[1] else dict.fromkeys(one[0]))
                    steps += one[1]
                    ways |= one[2]
                    covered += one[3]
                else:
                    sums = {abs(found[0]) for found in told.values() if found}
                    resting = sum(found == (0, 0) for found in told.values() if found)
                    if reading.kind == "signed" and all(found[0] >= 0 for found in told.values() if found):
                        continue  # no sign is printed anywhere: the way is not told by this column
                    if steps >= 3 and covered + resting + len(parts) >= len(chain) * FILLED:
                        closing.append((reading, told, ways, steps, len(sums)))
            # A rival objects with fewer sums than an answer needs.
            if not any(steps >= STEPS and sums >= AMOUNTS for *_, steps, sums in closing):
                continue
            # What the balance does is one thing, whichever columns tell it: a gross sum less its fee is the net one.
            moves = {}
            for _, told, *_ in closing:
                for number, found in told.items():
                    if found:
                        moves.setdefault(number, set()).add(found[1])
            if any(len(found) > 1 for found in moves.values()):
                return None
            closing.sort(key=lambda item: (item[0].fee is not None, -sum(map(bool, item[1].values())), item[0].kind != "split", item[0].kind != "signed"))
            reading, told, ways, steps, _ = closing[0]
            # A row at the end of the chain that another reading of the same balance tells is told.
            sums = {number: found[0] if found else next((other[number][0] for one, other, *_ in closing if other[number] and one.fee is None), None)
                    for number, found in told.items()}
            return segment, still, reading, sums, steps, len(ways) == 1
    return None


def nameless(lines):
    """The text of lines above a table without the holder's name: beside its label, in the next cell, and wherever
    else (in the title) it is written again."""
    texts, names = [], []
    for cells in lines:
        label = False
        for _, cell in sorted(cells.items()):
            if text := str(cell or "").strip():
                names += [text] if label else [found[1] for found in _NAMED.finditer(text)]
                texts.append(text)
                label = bool(_NAME_LABEL.fullmatch(text))
    whole = " ".join(texts)
    for name in sorted({name for name in names if len(name) > 1}, key=len, reverse=True):
        whole = whole.replace(name, " ")
    return whole


def read(rows):
    """The ``Shape`` of a sheet, or None where no row has a date and a sum. Its ``reading`` is None where the balance
    leaves none or several movements of the money: then the headings' words have to say it."""
    written = {number: {column: str(text).strip() for column, text in cells.items() if text is not None and str(text).strip()}
               for number, cells in sorted(rows.items())}
    written = {number: cells for number, cells in written.items() if cells}
    header, first = _heading(written)
    if first is None:
        return None
    headings = _labels(written, header)
    body = {number: cells for number, cells in written.items() if number >= first}
    columns = sorted({column for cells in body.values() for column in cells})
    lines = [cells for cells in body.values() if any(map(dated, cells.values()))]
    cells_of = {column: [cells[column] for cells in lines if column in cells] for column in columns}
    formed = lambda column, form: cells_of[column] and sum(map(form, cells_of[column])) >= FILLED * len(cells_of[column])
    dates = tuple(column for column in columns if formed(column, dated) and len(cells_of[column]) * 2 >= len(lines))
    figures = [column for column in columns if column not in dates and formed(column, lambda text: money(text) is not None)
               and any(money(text) for text in cells_of[column])]
    # A dated row states a posting. In a passbook a day's later rows leave its date out: they are tried where the dated do not close.
    strict = [number for number, cells in body.items() if any(dated(cells.get(column)) for column in dates)
              and any(money(cells.get(column)) is not None for column in figures)]
    undated = [number for number, cells in body.items() if any(money(cells.get(column)) is not None for column in figures)]
    title = nameless(cells for number, cells in written.items() if number < (header or first))

    def shape(postings, segment=(), reading=None, moved=None, steps=0, orders=None, still=None, one_way=False):
        return Shape(header, headings, tuple(postings), tuple(number for number in body if number not in postings), dates, segment, reading,
                     moved or {}, steps, orders or {}, still,
                     one_way, bool(reading and _OWED.search(f"{title} {headings.get(reading.balance, '')}")))

    if len(strict) < 3 or not 2 <= len(figures) <= 8:
        return shape(strict)
    for postings, codes, lone in ((strict, False, False), (undated, False, False), (strict, True, False), (strict, False, True)):
        if postings is undated and undated == strict:
            continue
        chain = [(number, body[number]) for number in postings]
        order, orders = _order(chain, dates)
        stills = _codes(chain, columns, {*dates, *figures}) if codes else (None,)
        if found := _closing(chain, cells_of, figures, columns, dates, order, stills, lone):
            segment, still, reading, moved, steps, one_way = found
            return shape(postings, segment, reading, moved, steps, orders, still, one_way)
    return shape(strict, orders=_order([(number, body[number]) for number in strict], dates)[1])
