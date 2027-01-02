"""Statements of banks no rule was written for: plain headings, and a clock column told by its cells (v28).

A heading here is read only where no other column of the region names its item (importer.UNSEEN_SYNONYMS). Those
that could mean something else are read only where their cells agree. ``region_rows`` None is a look for the
header line alone: the region decides again with its rows.
"""
from collections import Counter
import datetime as dt
from decimal import Decimal
from functools import lru_cache, partial
import re
import unicodedata

from . import reversal_spelling, table_structure_reading
from .importer import UNSEEN_SYNONYMS


# What a column leaves unread when one of these is found already.
_TAKEN = {"amount": ("amount", "income_amt", "expense_amt"), "income_amt": ("amount", "income_amt"), "expense_amt": ("amount", "expense_amt"),
          "counter_name": ("counter_name", "payer_name", "payee_name"),
          "counter_account": ("counter_account", "counter_card", "payer_account", "payer_card", "payee_account", "payee_card"),
          "self_account": ("self_account", "self_card", "payer_account", "payee_account"),
          "self_card": ("self_account", "self_card", "payer_account", "payee_account"),
          "self_name": ("self_name", "payer_name", "payee_name")}
_SIDES = ("income_amt", "expense_amt")
NET_BASIS = "gross_less_fee_moves_the_balance"
_OF_THE_PERIOD = {"本期支出", "本期收入"}
_MAYBE_OF_THE_EXPORT = {"账面余额", "帐面余额", "賬面餘額"}
_MAYBE_NO_SERIAL = {"业务编号", "業務編號", "核心流水", "核心流水号"}
_MAYBE_OWN = re.compile("往来")
_NAMES_OWN = re.compile(r"户名|戶名|账号|帐号|賬號|卡号|账户|帐户|戶口|单位名称|客户|持卡人|account", re.I)
_NUMBER = re.compile(r"(?<!\d)\d{10,25}(?!\d)")
_COLON_CLOCK = re.compile(r"(?:[01]?\d|2[0-4]):[0-5]\d(?::[0-5]\d(?:\.\d{1,6})?)?")
# A clock of something else than the payment or its booking.
_VALUE_DAY = re.compile(r"清算|交收|起息|计息|value|settle", re.I)
_PLAIN_CLOCK = frozenset(("时间", "時間", "时刻", "時刻", "时分秒", "time", "clock"))
_CLOCK_OF_THE_PAYMENT = re.compile(r"交易|发生|业务|转账|支付|付款|transaction|trade|txn|trx", re.I)
_CLOCK_OF_THE_BOOKING = re.compile(r"[入记过]?[账帐]|会计|清算|结算|起息|posting|booking|value|settle", re.I)
# What the clock a bank writes for a payment may be called. Any other clock (审批时间, 录入时间, 上传时间) is of other work.
_OF_THE_PAYMENT = re.compile(
    r"(?:(?:交易|发生|發生|业务|業務|转[账帐]|轉賬|汇款|匯款|支付|付款|收款|到[账帐]|成交|消费|工作|具体|当日|[入记記登过過][账帐賬帳]|会计|核算|银行|主机|系统)*"
    r"(?:日期?)?(?:时间|時間|时刻|時刻|时分秒?|時分秒?|钟点|时钟)戳?|"
    r"(?:transaction|trans|trade|txn|trx|tran|posting|booking|book|entry|payment|pay)?[\s_.-]*(?:date)?[\s_.-]*(?:time|clock|hms)(?:[\s_.-]*(?:hms|stamp))?)", re.I)
_BOOKING_ROLES = {"posting", "receipt", "settlement"}


def dated_rows(parser, profile, found, region_rows, width):
    """The rows of this region that write a day under a heading of time: its payments."""
    rows, first = region_rows[:2]
    dated = []
    for row in rows[first:]:
        if not row or len(row) != width:
            continue
        if any(parser._posted_day(parser._value(row, item)) is not None for item in found.get("trade_time", ())):
            dated.append(row)
        elif parser._later_header(row, found, profile, checking_roles=True):
            break
    return dated


def _each_row_one_payment(parser, headers, found, columns, rows):
    """Whether 本期收入 and 本期支出 state payments, not the sums of a day or a month: every row writes one of the
    two, and with it a clock, a serial number or the other party, which no sum has."""
    beside = [item["index"] for field in ("time_part", "trade_no", "counter_account", "counter_name") for item in found.get(field, ())]
    beside += _clock_columns(parser, rows, headers, found)

    def moves(row, index):
        text = parser._text(row[index]).strip()
        return not re.fullmatch(r"[-—/\s0.,]*", text)  # What cannot be read is a sum too; its row waits on its own.
    return bool(rows) and all(sum(moves(row, index) for index in columns) == 1 for row in rows) and any(
        all(parser._text(row[index]).strip() for row in rows) for index in beside)


def _named_beside(headers, found, region_rows):
    """Whether the own account or its holder is named: by a column, above the table or on the sheet."""
    if any(found.get(field) for field in ("self_account", "self_card", "self_name", "payer_account", "payee_account")):
        return True
    rows, first = region_rows[:2]
    return any(_NAMES_OWN.search(text) and len(text) < 200 or _NUMBER.search(text) for row in rows[:max(first - 1, 0)]
               for cell in row or () if (text := str(cell or ""))) or len(region_rows) > 2 and bool(_NUMBER.search(str(region_rows[2] or "")))


def time_names():
    return frozenset(word for word, field in _fields().items() if field == "trade_time")


def read_plain(parser, headers, profile, found, region_rows, dated):
    """Add the columns whose heading a person reads at a glance and no older list holds."""
    placed = {item["index"] for items in found.values() for item in items if "index" in item}
    columns = {}
    for index, header in enumerate(headers):
        base, factor, unit = parser._header_parts(header, profile)
        if index not in placed and (field := _fields().get(base)):
            columns.setdefault(field, []).append((index, base, factor, unit))
    if not columns:
        return
    # One side of the money alone is not guessed, nor which of several sums states the payment.
    sides = [len(columns.get(field, ())) + len(found.get(field, ())) for field in _SIDES]
    money = {column[0] for field in _TAKEN["amount"] for column in columns.get(field, ())}
    money |= {item["index"] for field in _TAKEN["amount"] for item in found.get(field, ())}
    if any(sides) and (sides != [1, 1] or "amount" in columns) or any(
            index not in money and parser.other_sum(header) for index, header in enumerate(headers)):
        columns = {field: value for field, value in columns.items() if field not in _TAKEN["amount"]}

    def put(field, column):
        index, _base, factor, unit = column
        found[field] = [{"index": index, "factor": factor, "unit": unit, "signed": False,
                         "unit_currency": "CNY" if unit in {"人民币元", "cny"} else "", "basis": parser.table_structure_reading.SYNONYM_BASIS,
                         **({"same_entry_before": False, "same_entry_after": False} if field in {"balance", "balance_before"} else {})}]
    # The own side first, then the other: 往来户名 needs to know whether the own side is named.
    order = ("trade_time", "direction", "self_account", "self_card", "self_name", "trade_no", "counter_name", "counter_account", "summary", "balance", "balance_before", "amount", *_SIDES)
    for field in order:
        if len(found_columns := columns.get(field, ())) != 1 or any(found.get(name) for name in _TAKEN.get(field, (field,))):
            continue
        [column] = found_columns
        index, base = column[:2]
        if region_rows is not None:
            if field == "trade_time" and not _writes_days(parser, region_rows, index, len(headers)):
                continue  # 工作时间 09:30: no day stands there.
            if _MAYBE_OWN.search(base) and not _named_beside(headers, found, region_rows):
                continue
            if base in _MAYBE_OF_THE_EXPORT or base in _MAYBE_NO_SERIAL:
                texts = [text for row in dated() if (text := parser._text(row[index]).strip())]
                if base in _MAYBE_OF_THE_EXPORT and len(texts) > 1 and len(set(texts)) == 1:
                    continue  # The balance of the day of the export.
                if base in _MAYBE_NO_SERIAL and (len(set(texts)) != len(texts) or any(len(text) < 8 for text in texts)):
                    continue  # The number of a kind of business, a batch or a line.
        put(field, column)
    if region_rows is not None and "balance_before" in columns:
        _prove_same_entry(parser, found, dated())
    if region_rows is not None and any(columns.get(field) and columns[field][0][1] in _OF_THE_PERIOD for field in _SIDES):
        pair = [found[field][0]["index"] for field in _SIDES if found.get(field)]
        if len(pair) == 2 and not _each_row_one_payment(parser, headers, found, pair, dated()):
            for field in _SIDES:
                if columns.get(field) and found[field][0]["index"] == columns[field][0][0]:
                    del found[field]


def _writes_days(parser, region_rows, index, width):
    """Whether a column writes a day with its clock wherever it writes a number (工作时间 2025-03-01 09:30:01)."""
    rows, first = region_rows[:2]
    cells = [text for row in rows[first:] if row and len(row) == width and re.search(r"\d", text := parser._text(row[index]).strip())]
    return bool(cells) and all(parser._posted_day(row_text) is not None and parser._time(row_text) is not None for row_text in cells)


def read_repeated_minus(parser, found, rows):
    """Read a minus beside payer and payee as the side they already say, where the whole table proves it: one number is
    the payer on every row with a minus and the payee on every row without one, on two or more and one or more, no row
    speaks of a reversal, and the balance moves the same way. Anything else may be a payment taken back, and asks."""
    if any(len(found.get(field, ())) != 1 or "index" not in found[field][0] for field in ("payer_account", "payee_account", "amount")) or any(
            found.get(field) for field in ("direction", *_SIDES)):
        return
    sign, ends, moved, held = parser.table_amount_sign, [], [], []
    for row in rows:
        amount = parser._money(parser._value(row, found["amount"][0]), found["amount"][0])[0]
        if amount is None or not amount or any(sign.reversal(text) or sign.offset(text) or _taken_back(text) for text in map(parser._text, row) if text):
            return
        ends.append([parser.table_structure_reading.number_key(parser._text(parser._value(row, found[field][0]))) for field in ("payer_account", "payee_account")])
        moved.append(amount)
        held.append(parser._money(parser._value(row, item), item)[0] if (item := next(iter(found.get("balance", ())), None)) else None)
    if sum(amount < 0 for amount in moved) < 2 or not any(amount > 0 for amount in moved) or not any(
            all(number == own and other != own for (number, other) in (pair if amount < 0 else pair[::-1] for pair, amount in zip(ends, moved)))
            for own in {*ends[0]} - {""}):
        return
    if None not in held:
        steps = [(after - before, one, two) for before, after, one, two in zip(held, held[1:], moved, moved[1:])]
        if 2 * max(sum(step == two for step, _one, two in steps), sum(-step == one for step, one, _two in steps)) <= len(steps):
            return
    found["amount"][0]["minus_repeats"] = True


def _prove_same_entry(parser, found, rows):
    """期前余额 and 期后余额 may be of the payment or of a period: of the payment where each row moves by its amount."""
    if any(len(found.get(field, ())) != 1 for field in ("amount", "balance", "balance_before")):
        return
    items = [found[field][0] for field in ("amount", "balance_before", "balance")]
    figures = [[parser._money(parser._value(row, item), item)[0] for item in items] for row in rows]
    if figures and all(None not in row and row[0] and abs(row[2] - row[1]) == abs(row[0]) for row in figures):
        items[1]["same_entry_before"] = items[2]["same_entry_after"] = True


def leave_untold_sides(headers, parser, found, region_rows, dated):
    """Take no own account from two groups of 户名 and 账号 that nothing names: the first may be the other party's."""
    def twice(field):
        names = Counter(parser._norm(parser._text(headers[item["index"]])) for item in found.get(field, ()))
        return next((name for name, count in names.items() if count > 1), None)
    if found.get("counter_account") or not (name := twice("self_account")) or not twice("self_name"):
        return
    rows, first = region_rows[:2]
    if first > 1 and any(parser.table_structure_reading.names_side(parser._text(cell)) for cell in rows[first - 2] or ()):
        return  # The line above says whose they are.
    items = [item for item in found["self_account"] if parser._norm(parser._text(headers[item["index"]])) == name]
    if any(len({parser._text(parser._value(row, item)) for item in items} - {""}) > 1 for row in dated()):
        del found["self_account"], found["self_name"]


_BARE_NUMBER = frozenset(("账号", "帐号", "賬號", "帳號", "卡号", "卡號", "账户", "帐户", "账号/卡号", "账/卡号", "卡号/账号"))


def leave_numbers_of_others(headers, parser, found, region_rows, dated):
    """Read a bare 账号 column as the other party's where one own account stands above the table and the column never
    writes it: the balance that runs on through rows of several numbers is that of one book. Without that proof a
    column of ever new numbers is nobody's and asks; numbers that come back may be accounts under the one above."""
    items = [item for field in ("self_account", "self_card") for item in found.get(field, ())]
    if (len(items) != 1 or items[0].get("index") is None or any(found.get(field) for field in _TAKEN["counter_account"])
            or parser._norm(parser._text(headers[items[0]["index"]])) not in _BARE_NUMBER):
        return
    reading, (rows, first) = parser.table_structure_reading, region_rows[:2]
    stated = reading.stated_own_numbers(rows[:max(first - 1, 0)], parser._text)
    lines = [(reading.number_key(parser._text(parser._value(row, items[0]))), row) for row in dated()] if len(stated) == 1 else []
    numbers = [number for number, _row in lines if number]
    if len(set(numbers)) < 2 or stated & set(numbers) or not all(re.fullmatch("[0-9*]{6,}", number) for number in numbers):
        return
    if _one_book(parser, found, lines):
        found["counter_account"] = [{key: value for key, value in items[0].items() if key not in ("late_own", "query_condition")}]
        for field in ("self_account", "self_card"):
            found.pop(field, None)
    elif len(set(numbers)) == len(numbers):
        items[0]["query_condition"] = True  # Its several values wait for the user, as those of a query do.


def _one_book(parser, found, lines):
    """Whether the balance moves by each row's amount, in one order throughout, also from one number to another."""
    if len(found.get("balance", ())) != 1:
        return False
    [item] = found["balance"]
    figures = [(number, parser._money(parser._value(row, item), item)[0], abs(parser._movement(row, found)[0])) for number, row in lines]
    if any(balance is None or not amount for _number, balance, amount in figures):
        return False
    pairs = [(one[0] != two[0], abs(two[1] - one[1]), one[2], two[2]) for one, two in zip(figures, figures[1:])]
    return sum(crosses for crosses, *_ in pairs) >= 2 and any(all(pair[1] == pair[at] for pair in pairs) for at in (2, 3))


_A_CHARGE = re.compile(r"(?<!消)[费費]|佣金|税|稅|(?<![a-z])(?:fees?|charges?|commissions?|tax(?:es)?|vat|duty)(?![a-z])", re.I)


def net_heading(parser, headers, candidates):
    """A possible boundary, never authority to assign a sum."""
    if (not candidates.get("trade_time") or len(candidates.get("balance", ())) != 1
            or any(candidates.get(field) for field in _TAKEN["amount"])
            or not any(candidates.get(field) for field in parser._ACCOUNT_USES)):
        return False
    placed = {item.get("index") for items in candidates.values() for item in items}
    free = [name for i, cell in enumerate(headers) if i not in placed and (name := parser._text(cell))]
    return len(free) >= 3 and any(_A_CHARGE.search(name) for name in free)


def read_net(headers, parser, found, dated, *, region_rows=None, profile=None):
    """Read the column whose sums move the balance where no heading of money is known: gross less fee is net in every
    row, and the balance runs on by the net. The column taken off must be named as a charge: principal, interest and
    total add up as well, and which of them was paid no figure says."""
    if any(found.get(field) for field in _TAKEN["amount"]) or len(found.get("balance", ())) != 1:
        return
    if region_rows is not None:
        from .table_ledger_evidence import net_column
        if item := net_column(parser, headers, found, region_rows, profile):
            found["amount"] = [item]
        return
    # Frozen readings through v34 saw only the dated rows.
    rows, [after] = dated(), found["balance"]
    if len(rows) < 3:
        return
    placed = {item["index"] for items in found.values() for item in items if "index" in item}
    columns = {}
    for index, header in enumerate(headers):
        _base, factor, unit = parser._header_parts(header)
        if index in placed or factor != after["factor"] or not parser._text(header).strip():
            continue
        item = {"index": index, "factor": factor, "unit": unit, "signed": False, "unit_currency": "CNY" if unit in {"人民币元", "cny"} else "",
                "basis": NET_BASIS}
        figures = [parser._money(parser._value(row, item), item)[0] if parser._money_cell(row[index]) else None for row in rows]
        if None not in figures and all(figure >= 0 for figure in figures):
            columns[index] = item, figures
    balances = [parser._money(parser._value(row, after), after)[0] for row in rows]
    if len(columns) < 3 or None in balances:
        return
    moves = [abs(later - earlier) for earlier, later in zip(balances, balances[1:])]

    def nets():
        for item, net in columns.values():
            if all(net) and moves in (net[1:], net[:-1]):
                for _gross, gross in columns.values():
                    for charge, fee in columns.values():
                        if gross != net and any(fee) and _A_CHARGE.search(unicodedata.normalize("NFKC", parser._text(headers[charge["index"]]))) and all(
                                one - two == three for one, two, three in zip(gross, fee, net)):
                            yield item
    proved = {item["index"]: item for item in nets()}
    if len(proved) == 1:
        found["amount"] = list(proved.values())


_CARRIED_PAGE = re.compile(r"(?:承|接)(?:上|前)页(?:余额|结余|结转)?|(?:过|转|接)(?:次|下)页(?:余额|结余)?|上页(?:余额|结余|结转)|余额(?:承前|过次|转下)页"
                           r"|(?:balance|bal)?\.?(?:brought|carried)forward|(?:balance|bal)\.?[bc]/?f|[bc]/f")


def carried_page(parser, row, candidates, previous):
    """Whether a line says only which balance the page takes over (接上页, 2,292.91): no day, no sum, the balance before."""
    items = candidates.get("balance", ())
    if len(items) != 1 or not previous:
        return False
    written = [(index, text) for index, cell in enumerate(row or ()) if (text := parser._text(cell).strip())]
    if len(written) != 2 or written[1][0] != items[0]["index"] or not _CARRIED_PAGE.fullmatch(
            parser.table_structure_reading.plain(written[0][1]).casefold().strip(":.")):
        return False
    here, before = (parser._money(parser._value(line, items[0]), items[0])[0] for line in (row, previous))
    return here is not None and here == before


def carried_days(parser, rows, header, candidates):
    """{line: (day, the line that writes it)} of the payments of a book that writes each day once, on its first payment.

    The balances must run on over every such row, from one written balance to the next. A table that writes one day on
    two payments in a row writes every day, and its blank cell is a gap; so is a single blank cell, which proves no habit.
    Where the first payment has no day, the day may stand on the last row of its group, and where another column of days
    (起息日) moves below one day, it does not hold for them: nothing is filled."""
    times, balances = candidates.get("trade_time", ()), candidates.get("balance", ())
    split = [candidates.get(field, ()) for field in ("income_amt", "expense_amt")]
    if (len(times) != 1 or len(balances) != 1 or "index" not in times[0] or times[0].get("time_format") or candidates.get("time_part")
            or [len(items) for items in split] != [1, 1] or candidates.get("amount")):
        return {}
    money = lambda row, item: parser._money(parser._value(row, item), item)[0] if parser._text(parser._value(row, item)).strip() else None
    balance = None
    for row in reversed(rows[max(header - 4, 0):header - 1]):  # 承上結餘 | 90000.00 stands above the heading.
        written = [text for cell in row or () if (text := parser._text(cell).strip())]
        if len(written) == 2 and re.search("承|上[期页頁日]|期初|[结結][余餘]|[余餘][额額]", written[0]) and len(row) > balances[0]["index"]:
            balance = money(row, balances[0])
        if written:
            break
    found, open_rows, moved, day, days, blanks, beside = {}, [], Decimal(0), None, [], 0, {}
    for line, row in enumerate(rows[header:], header + 1):
        if not row or not any(parser._text(cell).strip() for cell in row):
            continue
        into, out = (money(row, items[0]) for items in split)
        after, text = money(row, balances[0]), parser._text(parser._value(row, times[0])).strip()
        stamp = parser._time(parser._value(row, times[0])) if text else None
        if not into and not out or text and stamp is None:
            if after is not None and not text:
                balance, moved, open_rows = after, Decimal(0), []  # 承上結餘 on the next page.
                continue
            if text or into is not None or out is not None:
                balance, day, open_rows = None, None, []
            continue
        if stamp is not None:
            if stamp.time() != dt.time.min or days and stamp.date() < days[-1]:
                return {}
            day = stamp.date().isoformat(), line
            days.append(stamp.date())
        elif day is None and not days:
            return {}
        else:
            blanks += 1
            open_rows.append((line, day))
        for index, cell in enumerate(row):
            if index != times[0]["index"] and parser._date_only(cell) and (other := parser._posted_day(cell)) is not None:
                if stamp is None and beside.get(index, other) != other:
                    return {}
                beside[index] = other
        moved += (into or 0) - (out or 0)
        if after is not None:
            if balance is not None and balance + moved == after:
                found.update((at, told) for at, told in open_rows if told)
            balance, moved, open_rows = after, Decimal(0), []
    return found if blanks > 1 and len(set(days)) == len(days) else {}


_DAY_ABOVE = re.compile(r"以上(?:各[笔行])?(?:均?[为是系])?\s*(\d{4}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}\s*日?)\s*的?(?:交易|明细|流水|记录|发生额|账务)?(?:明细|记录)?\s*[。.]?")
_CLOCK_ONLY = re.compile(r"([01]?\d|2[0-3])[:：]([0-5]\d)(?:[:：]([0-5]\d))?")


def days_below(parser, rows, header, candidates):
    """{line: (day and clock, the line that writes the day)} of the payments of a book that writes each day at the end
    of its group: on the group's last payment, or on a line of its own below it (以上为 2025-02-06 交易).

    On the last payment it is proved by the clocks: they never fall inside a group and fall after a day at least twice,
    which no day on a group's first payment would leave so, while the balances run on over every row. Without that the
    place isn't known and the rows wait."""
    times, balances = candidates.get("trade_time", ()), candidates.get("balance", ())
    split = [items[0] for field in ("income_amt", "expense_amt", "amount") if (items := candidates.get(field, ()))]
    clocks = candidates.get("time_part", ())
    if len(times) == 2 and not clocks and all("index" in item for item in times):  # 交易日期 beside 交易时间.
        times, clocks = times[:1], times[1:]
    clocks = clocks or times
    if len(times) != 1 or "index" not in times[0] or times[0].get("time_format") or len(clocks) != 1 or "index" not in clocks[0] or not split:
        return {}
    cell = lambda row, item: parser._text(parser._value(row, item)).strip()
    money = lambda row, item: parser._money(parser._value(row, item), item)[0] if cell(row, item) else None
    apart = clocks[0] is not times[0]
    groups, days, open_rows, told_by_line, before = [], [], [], False, None
    runs = len(balances) == 1 and len(split) == 2 and not candidates.get("amount")
    for line, row in enumerate(rows[header:], header + 1):
        written = [text for value in row or () if (text := parser._text(value).strip())]
        if not written:
            continue
        if names_the_day_above(parser, row):
            above = _DAY_ABOVE.fullmatch(unicodedata.normalize("NFKC", written[0]))
            stamp = parser._posted_day(re.sub(r"\s", "", above[1]))
            if stamp is None or not open_rows or groups and not told_by_line:
                return {}
            told_by_line = True
            groups, days, open_rows = [*groups, (line, open_rows)], [*days, stamp], []
            continue
        if len(row) <= max(item["index"] for item in (*times, *clocks, *split)):
            continue
        sums = [money(row, item) for item in split]
        if not any(sums):
            continue
        text = cell(row, times[0])
        clock = _CLOCK_ONLY.fullmatch(unicodedata.normalize("NFKC", cell(row, clocks[0])))
        if clock is None:
            return {}
        if runs:
            after = money(row, balances[0])
            runs = after is not None and (before is None or before + (sums[0] or 0) - (sums[1] or 0) == after)
            before = after
        open_rows.append((line, tuple(int(part or 0) for part in clock.groups())))
        if apart and text:
            stamp = parser._posted_day(parser._value(row, times[0]))
            if stamp is None or told_by_line:
                return {}
            groups, days, open_rows = [*groups, (line, open_rows)], [*days, stamp], []
    if len(groups) < 2 or any(later <= earlier for earlier, later in zip(days, days[1:])) or any(
            one[1] > two[1] for _line, group in groups for one, two in zip(group, group[1:])):
        return {}
    if not told_by_line:
        falls = sum(group[-1][1] > following[0][1] for (_a, group), (_b, following) in zip(groups, groups[1:]))
        if not runs or open_rows or len(groups[0][1]) < 2 or falls < 2:
            return {}
    return {at: (day.strftime("%Y-%m-%d") + ("" if apart else " {:02d}:{:02d}:{:02d}".format(*clock)), line)
            for (line, group), day in zip(groups, days) for at, clock in group if at != line}


def names_the_day_above(parser, row):
    """Whether a line says only of which day the payments above it are (以上为 2025-02-06 交易)."""
    written = [text for cell in row or () if (text := parser._text(cell).strip())]
    return len(written) == 1 and bool(_DAY_ABOVE.fullmatch(unicodedata.normalize("NFKC", written[0])))


def english_total(parser, row):
    """Whether a line opens with Page total, Subtotal or Total, as 小计 and 合计 open theirs."""
    first = next((text for cell in row or () if (text := parser._text(cell).strip())), "")
    return bool(re.fullmatch(r"(?:(?:page|grand|overall|report|statement)\s*|sub[\s-]?)?totals?\s*:?", first, re.I))


def holder_and_number(rows, text):
    """The one line above a heading that writes a name and a number without labels (合成甲 | 6200…): (name cell, number cell)."""
    found = []
    for at, row in enumerate(rows, 1):
        cells = [(column, value) for column, cell in enumerate(row or (), 1) if (value := unicodedata.normalize("NFKC", text(cell)).strip())]
        if any(_NUMBER.search(re.sub(r"[\s-]", "", value)) for _column, value in cells):
            found.append((at, cells))
    if len(found) != 1 or len(found[0][1]) != 2:
        return None
    [(at, [(first, name), (second, number)])] = found
    if (not re.fullmatch(r"\d{12,23}", number) or _identity_card(number) or re.search(r"[\d:]", name) or not 2 <= len(name) <= 60
            or _NO_HOLDER.search(name) or len(number) == 12 or _A_BANK.search(name)):
        return None  # Twelve digits are a bank's code (联行号), and what stands beside a branch is its own number.
    return ({"row": at, "column": first, "value": name, "label": "户名"}, {"row": at, "column": second, "value": number, "label": "账号"})


_NO_HOLDER = re.compile(r"号|^(?:(?:交易|业务|支付|商户|借款|贷款)?(?:订单|合同|批次|文件|任务|工单|案件|单据|票据|标识))$|编码|代码|流水|电话|手机|凭证|税|证件|合计|笔|金额|余额|日期|时间|对方|对手|查询|打印|明细|清单|对[账帐]单|no\.?$|number|\bid\b", re.I)


_A_BANK = re.compile("银行|銀行|支行|分行|营业[部厅室]|營業[部廳]|网点|網點|分理处|储蓄所|信用社|信用联社|农商行|邮储|bank|branch", re.I)


def _identity_card(number):
    if len(number) != 18 or not re.fullmatch(r"(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])", number[6:14]):
        return False
    return "10X98765432"[sum(int(digit) * 2 ** (17 - at) for at, digit in enumerate(number[:17])) % 11] == number[17]


_NAMES_CLOCK = re.compile(r"时间|時間|时刻|時刻|时分|钟|(?<![a-z])(?:time|clock|hms)(?![a-z])|time$", re.I)
_NAMES_A_SUM = re.compile(r"资金|資金|款|存|额|額|余|餘|数|數|费|費|积|deposit|amount|balance|limit|number", re.I)


def _bare_clock(parser, text):
    """The clock of up to six figures, their leading noughts filled up (71452 is 07:14:52), else None."""
    return parser.table_financial.clock(text.zfill(6)) if re.fullmatch(r"\d{1,6}", text) else None


def _figures_are_clocks(parser, rows, index, texts, found):
    """Whether bare figures are clocks: every one is once filled up, one has all six, and they neither count the rows nor
    write a day beside them. The caller asks for a heading that names a time or a clock with a colon in the column."""
    figures = [text for text in texts if ":" not in text]
    if not any(len(text) == 6 for text in figures) or any(_bare_clock(parser, text) is None for text in figures):
        return False
    items = [item for item in found.get("trade_time", ()) if item["index"] != index]
    written = [(text, [day for item in items if (day := parser._time(parser._value(row, item))) is not None])
               for row in rows if row and index < len(row) and re.fullmatch(r"\d{1,6}", text := parser._text(row[index]).strip())]
    return not parser._counts_or_repeats([(text, min(days, default=None)) for text, days in written]) and not (
        all(any(len(text) > 4 and parser._spells_this_day(text, day, 9) for day in days) for text, days in written))


_NO_CLOCK = re.compile(r"[-—–－_/\\]+|无|無|空|n/?a|null|\\N", re.I)


def _clock_columns(parser, rows, headers, found, *, hours=(), unsaid=False):
    """The columns whose every written cell in these rows is a clock.

    Figures alone never make one: 100000.00 is 10:00:00 as a workbook may write it, and a credit line. Their heading
    must name a time, or another cell of the column write its clock with a colon. A column read as anything but a time
    is none. With ``unsaid`` a cell that says there is no clock (-, 无) counts as an empty one. A column of such cells
    alone is one of clocks where its heading names the payment's own (业务时刻); of any other it is like an empty one."""
    placed = {item["index"] for field, items in found.items() if field not in ("trade_time", "time_part") for item in items if "index" in item}
    clocks = []
    for index, header in enumerate(headers):
        if index in placed:
            continue
        texts = [text for row in rows if row and index < len(row) and (text := parser._text(row[index]).strip())
                 and not (unsaid and _NO_CLOCK.fullmatch(text))]
        if unsaid and not texts and _NAMES_CLOCK.search(name := parser._norm(parser._text(header))) and _CLOCK_OF_THE_PAYMENT.search(name) and any(
                row and index < len(row) and parser._text(row[index]).strip() for row in rows):
            clocks.append(index)
        if not texts or not all(_COLON_CLOCK.fullmatch(parser._plain_stamp(text)) or _bare_clock(parser, text)
                                or index in hours and parser.table_time_formats.printed_hour(text) is not None for text in texts) or any(
                text.isdigit() for text in texts) and not _figures_are_clocks(parser, rows, index, texts, found):
            continue
        name = parser._norm(parser._text(header))
        if any(re.search("[:：]", text) for text in texts) or _NAMES_CLOCK.search(name) and not _NAMES_A_SUM.search(name):
            clocks.append(index)
    return clocks


def _day_columns(parser, rows):
    """The columns whose every cell in a payment is a day without a clock, whatever heads them."""
    days = []
    for index in range(len(rows[0])):
        values = [row[index] for row in rows if parser._text(row[index]).strip()]
        if values and all(parser._date_only(value) and parser._posted_day(value) is not None for value in values):
            days.append(index)
    return days


def _stem(name):
    return re.sub(r"日期|时间|时刻|时分秒|日$|date|time|_", "", name).strip()


def _late_day(parser, headers, profile, found, clocks):
    """Read 记账日 where the only other time of the table is a column of clocks (发生时间), which names no day."""
    items = found.get("trade_time", ())
    if not items or any(item["index"] not in clocks for item in items):
        return
    trial = {field: held for field, held in found.items() if field != "trade_time"}
    parser._late_fields(headers, profile, trial, {name: field for name, field in (
        *parser._LATE_FIELDS.items(), *parser._NEAR_FIELDS.items()) if field == "trade_time"})
    if trial.get("trade_time"):
        found["trade_time"] = [*trial["trade_time"], *items]


def prefer_working_day(parser, headers, found, region_rows):
    """Read 工作日期 with its own 工作时间 where 入帐时间 stands beside them: the day and the clock of one moment belong
    together, and the day of the booking stays a note (administrator's mapping, ruling of 2026-12-29)."""
    names = [parser._norm(parser._text(header)) for header in headers]
    items = found.get("trade_time", ())
    if (names.count("工作日期") != 1 or names.count("工作时间") != 1 or len(items) != 1 or items[0].get("index") is None
            or not _BOOKED_AT.fullmatch(names[items[0]["index"]]) or found.get("time_part")):
        return
    day, clock = names.index("工作日期"), names.index("工作时间")
    rows = [row for row in region_rows[0][region_rows[1]:] if row and len(row) == len(headers) and parser._posted_day(parser._text(row[day])) is not None]
    clocks = [text for row in rows if (text := parser._text(row[clock]).strip())]
    if clocks and all(_COLON_CLOCK.fullmatch(parser._plain_stamp(text)) or _bare_clock(parser, text) for text in clocks):
        found["trade_time"] = [{**items[0], "index": day, "source_name": parser._text(headers[day]), "booked_beside": items[0]["index"]}]


def opening_way(parser, rows, header, candidates):
    """{line: "in" or "out"} of the first payment of a book, by the balance the statement opens with (期初余额).

    Read only where every later balance moves by its row's amount, in one order throughout, one own account at most is
    written, one opening balance is stated, and it differs from the first balance by exactly the amount of that row."""
    amounts, balances = candidates.get("amount", ()), candidates.get("balance", ())
    if (len(amounts) != 1 or len(balances) != 1 or "index" not in amounts[0] or "index" not in balances[0]
            or any(candidates.get(field) for field in ("direction", *_SIDES, "payer_account", "payee_account"))):
        return {}
    figure = lambda row, item: parser._money(parser._value(row, item), item)[0] if parser._text(parser._value(row, item)).strip() else None
    stated, lines, owns = set(), [], set()
    for row in rows[:header - 1]:
        cells = [text for cell in row or () if (text := parser._text(cell).strip())]
        for at, text in enumerate(cells):
            if match := _OPENS_WITH.fullmatch(unicodedata.normalize("NFKC", text)):
                stated.add(parser._money(match[1] or (cells[at + 1] if at + 1 < len(cells) else ""), {"factor": 1})[0])
    for line, row in enumerate(rows[header:], header + 1):
        if not row or not any(parser._text(cell).strip() for cell in row):
            continue
        amount, balance = figure(row, amounts[0]), figure(row, balances[0])
        if not amount and balance is not None and not lines and any(_OPENS_WITH.fullmatch(unicodedata.normalize("NFKC", parser._text(cell).strip())) for cell in row):
            stated.add(balance)
        elif amount and balance is not None and any(parser._time(parser._value(row, item)) is not None for item in candidates.get("trade_time", ())):
            lines.append((line, abs(amount), balance))
            owns |= {text for field in ("self_account", "self_card") for item in candidates.get(field, ()) if "index" in item and (text := parser._text(parser._value(row, item)).strip())}
        elif amount or balance is not None:
            break
    if len(stated) != 1 or None in stated or len(lines) < 2 or len(owns) > 1:
        return {}
    [opening], steps = stated, list(zip(lines, lines[1:]))
    down = all(abs(after[2] - before[2]) == after[1] for before, after in steps)
    up = all(abs(after[2] - before[2]) == before[1] for before, after in steps)
    if down == up:
        return {}
    line, amount, balance = lines[0] if down else lines[-1]
    return {line: "in" if balance > opening else "out"} if abs(balance - opening) == amount else {}


_OPENS_WITH = re.compile(r"(?:期初|上期|上日|昨日|上月|承前|承前页|上页|起始)(?:账户|帐户)?(?:余额|餘額|结余|結餘|结存|結存)\s*(?::\s*([-+]?[0-9][0-9,]*(?:\.[0-9]+)?)?)?\s*元?")
_BOOKED_AT = re.compile("[入记過过][账帐](?:日期?|时间|日期时间)")


def pair_clock(parser, headers, profile, found, region_rows, dated):
    """Give the one clock column of a table to its day (入账时间 09:30 beside 发生日期).

    With one column of days the clock is that day's, whatever it is called; with several only the one whose name it
    shares, else the table is left as it was, which asks. A clock the heading gives to the transaction beside a day of
    booking stays a note of the row (_day_beside_clock), and a booking's own clock is no time of the payment (P1).
    """
    items = found.get("trade_time", ())
    if not items or any(item.get("time_format") for item in (*items, *found.get("time_part", ()))):
        return
    # An unassigned 时刻 column can carry an hour. Do not reassign an existing time role or
    # use this extra reading to decide whether amounts are payments or totals.
    hours = set()
    if parser.table_structure_reading.printed_clocks():
        bound = {item["index"] for item in (*items, *found.get("time_part", ())) if "index" in item}
        hours = {i for i, header in enumerate(headers) if i not in bound
                 and _OF_THE_PAYMENT.fullmatch(name := parser._norm(parser._text(header)))
                 and not _CLOCK_OF_THE_BOOKING.search(name)}
    # Any cell written as a clock: the rows of payments are not known yet, and a line between them may write another word.
    ahead = {index for row in region_rows[0][region_rows[1]:region_rows[1] + 40] for index, cell in enumerate(row or ())
             if (text := parser._text(cell).strip()) and (_COLON_CLOCK.fullmatch(parser._plain_stamp(text))
                    or len(text) == 6 and _bare_clock(parser, text)
                    or index in hours and parser.table_time_formats.printed_hour(text) is not None)
             and (re.search("[:：]", text) or index < len(headers) and _NAMES_CLOCK.search(parser._norm(parser._text(headers[index]))))}
    if not ahead:
        return
    _late_day(parser, headers, profile, found, ahead)
    items = found["trade_time"]
    rows = dated()
    # Two clocks of one table stay two where a row writes "-" under one of them: the other is not taken for it.
    clocks = _clock_columns(parser, rows, headers, found, hours=hours, unsaid=parser.table_structure_reading.clocks_left_out())
    names = [parser._norm(parser._text(header)) for header in headers]
    # The clock of a day bears its name (清算时间 beside 清算日期), or one a payment's own clock bears.
    stems = {_stem(names[item["index"]]) for item in items if item["index"] not in clocks and item["index"] < len(names)} - {""}
    clocks = [index for index in clocks if _OF_THE_PAYMENT.fullmatch(names[index]) or _stem(names[index]) in stems]
    if len(clocks) != 1:
        return
    [clock] = clocks
    if any(item["index"] != clock for item in found.get("time_part", ())):
        return  # Another column is read as a clock too: where the two contradict each other the row waits.
    own = next((item for field in ("trade_time", "time_part") for item in found.get(field, ()) if item["index"] == clock), {})
    if any(re.fullmatch(r"\d{1,5}", parser._text(row[clock]).strip()) for row in rows if row and clock < len(row)):
        own["short_clock"] = True
    days = _day_columns(parser, rows)
    if len(days) > 1:
        # A day of settlement or interest has no clock: 时间 beside 清算日期 and 记账日期 is the clock of the booking.
        tied = [index for index in days if _stem(names[index]) and _stem(names[index]) == _stem(names[clock])]
        days = tied or ([index for index in days if not _VALUE_DAY.search(names[index])] if names[clock] in _PLAIN_CLOCK else [])
    read = [item for item in items if item["index"] != clock]
    if len(days) != 1 or [item["index"] for item in read] != days:
        return
    [day] = read
    role = day.get("time_role", "unspecified")
    named = names[clock]
    if role in _BOOKING_ROLES:
        if _CLOCK_OF_THE_PAYMENT.search(named):
            new = "transaction"
        elif _CLOCK_OF_THE_BOOKING.search(named):
            new = role
        else:
            new = day["time_role"] = "unspecified"
    elif role == "transaction" and own.get("time_role") in _BOOKING_ROLES:
        return  # 交易日期 beside 记账时间: two moments, each named.
    else:
        new = role
    if own.get("time_role") == new:
        return
    found["trade_time"] = read
    found["time_part"] = [{**{key: day[key] for key in ("zoned_time", "time_corroborates", "time_note_indices") if key in day},
                           "factor": day["factor"], "unit": day["unit"], "signed": False, "unit_currency": "",
                           **own, "index": clock, "time_role": new, "basis": parser.table_structure_reading.CLOCK_BASIS}]


# Columns of places, banks and shops: a word of a reversal in their names says nothing of the payment.
_PLACE = re.compile(r"网点|網點|机构|機構|[支分银总]行|銀行|行[名号]|柜[员台面]|地$|地[区点址]|城市|省|国家|商户|商家|商店|branch|bank|teller|address|city|place|location|country|merchant|shop", re.I)


# 柜员备注, 网点附言, 商户说明: a remark, whoever or whatever it is about.
_NOTE_END = re.compile(r"(?:备注|備註|附言|附注|附註|附记|说明|說明|摘要|用途|留言|批注|注释|註釋|事由|意见|remarks?|notes?|memo|comments?)[)\]]?\s*[0-9一二三]?$", re.I)


_NAMES_A_KIND = re.compile("(?:交易|业务|类型|类别|种类|代码|码|方式|渠道|摘要|用途|事项|功能|科目)名称$")


def _own_words(heading):
    """The heading of a remark without the place, shop or bank's staff it names, and 业务类型名称 without 名称, which
    names nobody there; any other heading as it is."""
    if _NAMES_A_KIND.search(heading):
        return heading[:-2]
    return _PLACE.sub("", heading) if _NOTE_END.search(heading) else heading


# A code and its meaning as a legend writes them: A=交易成功；D=交易未成功, "E102"表示失败.
_MEANS = r"(?:[\"'“”‘’]?\s*(?:=|:|-{1,2}|—{1,2}|表示|代表|为|是)\s*|[\"'“”‘’]?\s+(?=(?:交易|处理|已|未|不)*(?:成功|失败|入账|到账|撤销|退回|成交)))"
_LEGEND = re.compile(rf"(?<![0-9A-Za-z.])(?<!\d:)([0-9A-Za-z]{{1,8}}){_MEANS}((?:(?![;。|\n]|[,，、\s/][\"'“‘]?[0-9A-Za-z]{{1,8}}{_MEANS}).)+)")


# With nothing but a space between code and meaning a line may as well count payments (3 成功 1 失败) or number its notes
# (1 未成功交易不在本表列示): it explains codes only where each meaning is the outcome and nothing else, one of a success
# and one of a failure stand there, and the line counts nothing (2026-12-29).
_BARE_OUTCOME = re.compile("(?:交易|处理|已|未|不)*(?:成功|失败|入账|到账|撤销|退回|成交)[\"'”’]?")
_WENT_WRONG = re.compile("未|不|失败|撤销|退回")
_COUNTS_PAYMENTS = re.compile("共|合计|合計|小计|累计|总|總|笔|筆|[条次]数")
# What a note says of the table or to the reader is no meaning of a code (1：未成功交易不在本表列示).
_OF_THE_TABLE = re.compile("不在|本表|列示|另行|不收|收取|不计|计入|联系|请")


class Codes(dict):
    """{code: meaning}; ``spaced``: nothing but a space stands between them."""
    spaced = False


def _explained(text):
    """[the match of each code and its meaning] of one line, without those that a space alone joins and that prove no legend."""
    found = [*_LEGEND.finditer(text)]
    spaced = [match for match in found if not text[match.end(1):match.start(2)].strip(" \t\"'“”‘’")]
    said = [reversal_spelling.read(match[2].strip(" ,，、/()\t。")) for match in spaced]
    if spaced and (_COUNTS_PAYMENTS.search(text) or not all(map(_BARE_OUTCOME.fullmatch, said))
                   or len({bool(_WENT_WRONG.search(meaning)) for meaning in said}) < 2):
        return [match for match in found if match not in spaced], False
    return found, bool(spaced)


def legend(parser, cells):
    """{code: meaning} of the lines beside the payments that say which code means a payment that went through or failed;
    a code with two meanings keeps neither ("")."""
    found, outcomes = Codes(), set()
    for cell in cells:
        text = unicodedata.normalize("NFKC", cell)
        pairs, spaced = _explained(text)
        found.spaced |= spaced
        for code, meaning in (match.groups() for match in pairs):
            # What the code means stands first; what follows explains it (D=交易未成功，资金未划转) or speaks to the reader.
            code, meaning = code.upper(), re.split("[,，]", meaning.strip(" \"'“”‘’,，、()"))[0].strip(" \"'“”‘’()")
            meaning = "" if _OF_THE_TABLE.search(meaning) else re.sub("^被?(?:退回|拒绝)(?=未)", "", meaning)  # 被退回未入账
            if meaning and parser.table_status.status([("交易状态", meaning, "state")]) in {"counted", "not_happened"}:
                outcomes.add(code)
            found[code] = "" if found.get(code, meaning) != meaning else meaning
    return found if outcomes else {}


_OUTCOME = re.compile("成功|失败|拒|未|不|无效|撤销|冲|fail|succ|reject|declin|cancel|revers|void", re.I)


def beside_legend(cell):
    """What a line that explains codes says besides: 0=失败，本表均未入账 still speaks of the table."""
    text = unicodedata.normalize("NFKC", cell)
    for found in reversed(_explained(text)[0]):
        text = text[:found.start()] + "，".join(re.split("[,，]", found[2])[1:]) + text[found.end():]
    return text


# What a code may mean where a line of codes closes a table. 01：存入500 or 1：漏打一笔 is no meaning of a code.
_MEANING = re.compile(
    r"(?:该笔|本笔)?(?:交易|处理|支付|付款|收款|转账|记账|入账|扣款|状态|资金)?(?:为|已|被|是)*(?:"
    r"(?:未|不|没有)?成功|失败|(?:未|不)?(?:入账|到账|记账|完成|处理|生效)|借方?|贷方?|收入?|支出?|付出?|进账?|出账?|转入|转出|汇入|汇出|现金|转账|"
    r"柜面|柜台|网银|网上银行|手机银行|电话银行|自助(?:设备|终端)?|ATM|POS|批量|代理|第三方支付|冲正|冲销|抹账|撤销|取消|作废|退回|退汇|退款|拒绝|拒付|正常|异常|有效|无效|处理中|待处理|在途|超时|"
    r"success(?:ful)?|succeeded|fail(?:ed|ure)?|debit|credit|revers(?:ed|al)|cancell?ed|reject(?:ed)?|declined|pending|void|posted|normal"
    r")(?:的?交易|标志|状态)?", re.I)


def only_legend(texts):
    """Whether each text explains codes (说明：A=交易成功；D=交易未成功) and says nothing of the table besides: every
    meaning is a listed one, and nothing before the first code holds a figure, as a day or a clock does."""
    for cell in texts:
        text = unicodedata.normalize("NFKC", cell)
        found = _explained(text)[0]
        if not found:
            return False
        subject = re.sub(r"""[\s:'"“”‘’()]""", "", text[:found[0].start()])
        rest = text[found[0].start():]
        if re.search(r"\d", subject) or not all(_MEANING.fullmatch(re.sub(r"[\s'\"“”‘’().。、]", "", re.split("[,，]", match[2])[0])) for match in found):
            return False
        if len(subject) > 12 or _COUNTS_PAYMENTS.search(subject) or _OF_THE_TABLE.search(text) or re.search(
                r"\w", re.sub("(?:资金|款项)未(?:划转|变动|扣划|到账)|未扣款", "", beside_legend(rest))):
            return False
    return bool(texts)


def legend_cells(parser, sheets):
    """The texts of all sheets that may explain a code of an outcome: notes of a line of their own, no heading and no payment."""
    return [cell for sheet in sheets for row in sheet["rows"] if row and sum(cell not in (None, "") for cell in row) <= 2
            for cell in row if isinstance(cell, str) and 4 <= len(cell) <= 600 and _OUTCOME.search(reversal_spelling.read(cell)) and _explained(
                unicodedata.normalize("NFKC", cell))[0] and not any(parser._time(other) is not None for other in row if other not in (None, ""))]


def legend_names(cells):
    """What the legend lines say before their first code (交易状态：A=成功；D=失败): the column they stand for, if they name one."""
    return tuple(name for cell in cells if (found := _explained(text := unicodedata.normalize("NFKC", cell))[0])
                 and (name := re.sub(r"[\s:'\"“”‘’()]", "", text[:found[0].start()])))


def legend_columns(parser, headers, candidates, rows, codes, names=()):
    """({column: heading} of the columns the legend stands for, {column: heading} of those it only may stand for,
    {column: codes} of the headings that explain their own: 处理结果（Y为已入账，F为未入账）).

    A legend belongs to a column whose own heading speaks of success or state, or that the legend names, or whose
    failing codes stand on the very rows whose balance does not move. Where the table has no such column, another one
    whose cells are the legend's codes (现转标志 0, 1) takes nothing out: it asks. So does a column that writes a failing code
    on every payment, where the line gives a meaning to failures only or a space alone joins its codes: such a line may
    be a numbered note or a count of payments."""
    own = {index: said for index, header in enumerate(headers) if "(" in (text := unicodedata.normalize("NFKC", parser._text(header)))
           and (said := legend(parser, [text.partition("(")[2]])) and parser.table_status.outcome_heading(text.partition("(")[0].strip())}
    if not codes and not own:
        return {}, {}, {}
    codes = codes or Codes()
    placed = {item["index"] for field, items in candidates.items() if field != "status" for item in items if "index" in item}
    states = {item["index"] for item in candidates.get("status", ()) if "index" in item} | {
        index for index, heading in enumerate(headers) if parser.table_status.outcome_heading(parser._text(heading))} | own.keys()
    found, open_columns, always, lines = {}, {}, {}, None
    went = {text for said in (codes, *own.values()) for text, meaning in said.items() if meaning and not fails(parser, said, text)}
    for index, header in enumerate(headers):
        if index in placed:
            continue
        said = own.get(index, codes)
        written = [(at, text.upper()) for at, row in enumerate(rows) if row and index < len(row) and any(
            parser._posted_day(parser._value(row, item)) is not None for item in candidates.get("trade_time", ()))
            if (text := parser._text(row[index]).strip())]
        cells = Counter(text for _at, text in written)
        known = sum(count for text, count in cells.items() if text in said)
        if known and (2 * known >= sum(cells.values()) or len(said) == 1 and all(re.fullmatch("[0-9A-Z]{1,8}", text) for text in cells)):
            heading = parser._text(header)
            belongs = index in states or len(name := re.sub(r"\s", "", unicodedata.normalize("NFKC", heading))) > 1 and any(name in line for line in names)
            if not belongs and not states:
                moved, still = lines = lines or moved_lines(parser, candidates, rows)
                failed = {at for at, text in written if fails(parser, said, text)}
                belongs = bool(failed) and failed <= still and len(rest := {at for at, _text in written} - failed) > 1 and not rest & still and len(rest - moved) < 2
            if all(fails(parser, said, text) for text in cells) and (said.spaced or not went & said.keys()):
                always[index] = heading or f"第{index + 1}列"
                continue
            (found if belongs else open_columns)[index] = heading or f"第{index + 1}列"
    return found, {**always, **({} if found or states else open_columns)}, own


def moved_lines(parser, candidates, rows):
    """(the lines whose balance moved by exactly their amount, those whose balance stands where it stood), read in the
    one order in which more of the balances run on."""
    balances, amounts = candidates.get("balance", ()), [item for field in ("amount", *_SIDES) for item in candidates.get(field, ())]
    if len(balances) != 1 or not amounts or "index" not in balances[0]:
        return frozenset(), frozenset()
    figure = lambda row, item: parser._money(parser._value(row, item), item)[0] if parser._text(parser._value(row, item)).strip() else None
    lines = [(at, sums[0], balance) for at, row in enumerate(rows) if row and (balance := figure(row, balances[0])) is not None
             and len(sums := [abs(money) for item in amounts if (money := figure(row, item))]) == 1]
    steps = list(zip(lines, lines[1:]))
    orders = [({row[0] for row, other in pairs if abs(row[2] - other[2]) == row[1]}, {row[0] for row, other in pairs if row[2] == other[2]})
              for pairs in ([(after, before) for before, after in steps], steps)]
    (down, _), (up, _) = orders
    if len(down) == len(up):
        return frozenset(down & up), frozenset()
    moved, still = orders[len(up) > len(down)]
    # The first payment of all is told by the balance the statement opens with, where it prints one.
    first, stated = lines[-1 if len(up) > len(down) else 0], set()
    for row in rows[:lines[0][0]]:
        cells = [text for cell in row or () if (text := parser._text(cell).strip())]
        for at, text in enumerate(cells):
            if match := _OPENS_WITH.fullmatch(unicodedata.normalize("NFKC", text)):
                stated.add(parser._money(match[1] or (cells[-1] if at + 1 < len(cells) else ""), {"factor": 1})[0])
    if len(stated) == 1 and None not in stated and abs(first[2] - next(iter(stated))) == first[1]:
        moved = moved | {first[0]}
    return frozenset(moved), frozenset(still)


def fails(parser, codes, text):
    """Whether the legend says that a payment with this code did not go through."""
    return bool(meaning := codes.get(text.strip().upper())) and parser.table_status.status([("交易状态", meaning, "state")]) != "counted"


def outcome(codes, text):
    """What a cell of a legend's column says of its payment, for table_status: the meaning, or that nothing explains it."""
    if not text:
        return ""
    meaning = codes.get(text.strip().upper())
    if meaning:
        return meaning
    # A note that explains one failing code alone leaves the others as they are.
    return "" if meaning is None and len(codes) == 1 else f"来源未说明的代码{text}"


# A dictionary of another operation is not a dictionary of the posting. The
# subject may stand above a column, beside a note or in the note itself.
_OTHER_PROCESS = re.compile(
    r"短信|通知|提醒|推送|发送|回单|打印|出票|开票|发票|导出|下载|上传|登录|验证|校验|核验|审批|审核|查询|"
    r"账户状态|账号状态|对账|退款|退货|冲正|撤销状态|sms|e-?mail|notification|print|export|delivery|refund|verification", re.I)
_CODE_LABEL = re.compile(r"代码|代号|编码|码值|代碼|code", re.I)
_CODE_VALUE = re.compile("[0-9A-Z]{1,8}", re.I)
_CODE_OUTCOME = re.compile(_OUTCOME.pattern + "|入账|到账|完成|关闭|作废|取消|正常|closed|completed|succeeded", re.I)
_LEGEND_PREFIX = re.compile(r"^(?:(?:说明|注释?|备注|附注|提示|note)[:：]\s*)+", re.I)
_LEGEND_BREAK = re.compile(r"""[;。|,\n]\s*(?=[^;。|,\n:=()]{2,48}[:(]\s*["'“‘]?[0-9a-zA-Z]{1,8}""" + _MEANS + ")")
_FIELD_PREFIX = re.compile(r"""^([^;。|,\n:=()]{2,48})[:(]\s*(?=["'“‘]?[0-9a-zA-Z]{1,8}""" + _MEANS + ")")


def _subject(text):
    """A whole field name, or the empty string for a non-specific note."""
    name = _LEGEND_PREFIX.sub("", unicodedata.normalize("NFKC", text).strip())
    name = re.sub(r"""[\s:'"“”‘’()【】《》_\-]""", "", name).casefold()
    name = re.sub(r"(?:字段|一栏|一列|说明|释义|定义|含义|解释|代码表|码表|对照表|字典|描述|代码|编码|(?<=状态)码|(?<=结果)码)+$", "", name)
    return "" if name in {"", "注", "附注", "备注", "提示", "状态", "结果", "成败", "码", "status", "code", "codes", "legend"} else name


def _definitions(parser, text, label=""):
    """Split changes of subject, retaining even a foreign label for its continuation line."""
    for part in _LEGEND_BREAK.split(unicodedata.normalize("NFKC", text).strip()):
        prefix = _FIELD_PREFIX.match(part)
        if prefix:
            name, part = prefix[1], part[prefix.end():]
        else:
            pairs, _ = _explained(part)
            if not pairs:
                continue
            name = part[:pairs[0].start()]
        subject = _subject(name) or _subject(label)
        meanings = legend(parser, [part])
        if _OTHER_PROCESS.search(subject) or any(_OTHER_PROCESS.search(word) for word in meanings.values()):
            meanings = {}
        yield subject, meanings


def _other_state(parser, name):
    """Only a whole outcome heading can claim that the state of a named process is the payment's."""
    if _OTHER_PROCESS.search(name):
        return True
    if parser._norm(name) in parser._ALIASES["status"] or parser.table_status.outcome_heading(name):
        return False
    return bool(re.search("状态|狀態|结果|結果|成败|status|result", name, re.I)
                and not parser.table_status.plain_word(name, "交易失败"))


def _dictionary_rows(parser, sheet, separate, explanations):
    """Yield (row, subject, meanings). A mere mention of I/A explains no value but prevents treating it as blank."""
    title = sheet["name"]
    default = _subject(title) if separate and not re.fullmatch(r"(?:sheet|工作表)\s*\d*", title, re.I) else ""
    labels, continued, matrix = {}, {}, None
    for at, row in enumerate(sheet["rows"]):
        if not row:
            continue
        if not separate and sum(cell not in (None, "") for cell in row) > 2:
            if parser._lists_codes(row):
                yield at, "", None
            labels, continued = {}, {}
            continue
        cells = {i: text for i, cell in enumerate(row) if (text := parser._text(cell).strip())}
        if not cells or any(parser._time(text) is not None for text in cells.values()):
            continue
        first = cells.get(0, "")
        if separate and len(cells) >= 2 and (_CODE_LABEL.fullmatch(first) or (
                first in {"字段", "字段名", "列名"} and _CODE_LABEL.fullmatch(cells.get(1, "")))):
            matrix = cells
            continue
        if separate and matrix:
            vertical = not _CODE_LABEL.fullmatch(matrix.get(0, ""))
            code = cells.get(int(vertical), "")
            if _CODE_VALUE.fullmatch(code):
                for i, meaning in cells.items():
                    if i > int(vertical) and i in matrix:
                        name = first if vertical else matrix[i]
                        label = "" if name in {"含义", "说明", "名称", "描述", "meaning"} else _subject(name)
                        for subject, meanings in _definitions(parser, f"{code}={meaning}", label or default):
                            yield at, subject, meanings
                continue
            matrix = None
        notes = {i: cell for i, cell in cells.items() if 4 <= len(cell) <= 600 and _CODE_OUTCOME.search(reversal_spelling.read(cell))
                 and _explained(unicodedata.normalize("NFKC", cell))[0]}
        if notes:
            beside = [word for i, word in cells.items() if i not in notes]
            for i, text in notes.items():
                # A numbered note can match the syntax without explaining
                # a code. The original note must still reach posting review.
                if legend(parser, [text]) and isinstance(raw := parser._raw(row[i]), str):
                    explanations[raw] = beside_legend(raw)
                label = _subject(beside[0]) if len(beside) == 1 else _subject(labels.get(i, ""))
                if not _FIELD_PREFIX.match(unicodedata.normalize("NFKC", text)):
                    label = label or continued.get(i)
                for subject, meanings in _definitions(parser, text, label or default):
                    continued[i] = subject
                    yield at, subject, meanings
        elif separate and len(cells) == 2 and _CODE_VALUE.fullmatch(first) and 1 in cells and (labels or default):
            for subject, meanings in _definitions(parser, f"{first}={cells[1]}", _subject(labels.get(0, "")) or default):
                yield at, subject, meanings
        elif parser._lists_codes(row) or parser.table_status.explains_codes(cells.values()):
            if not any(_OTHER_PROCESS.search(text) for text in cells.values()):
                yield at, default, None
        elif any(parser.table_status.outcome_heading(cell) or _other_state(parser, cell) for cell in cells.values()):
            labels, continued = cells, {}


def _merge_codes(parser, definitions):
    """Conflicts belong to a code of one column. Neither source order nor another code resolves them."""
    combined = Codes()
    for codes in definitions:
        combined.spaced |= codes.spaced
        for code, meaning in codes.items():
            previous = combined.get(code, meaning)
            if previous != meaning:
                kinds = {parser.table_status.status([("交易状态", word, "state")]) for word in (previous, meaning) if word}
                meaning = min(previous, meaning) if len(kinds) == 1 and kinds <= {"counted", "not_happened"} else ""
            combined[code] = meaning
    return combined


def _is_code(parser, heading, text):
    """Even an ASCII word like CLOSED may be a literal, as may a Y/N answer."""
    return bool(_CODE_VALUE.fullmatch(text)) and (
        text.isdigit() or parser.table_status.status([(heading, text, "state")]) == "unknown")


def _code_key(text):
    return unicodedata.normalize("NFKC", text).strip().upper()


class PostingLegends(dict):
    """Text remaining beside each legend, and verified codes for the posting check."""

    def __init__(self):
        super().__init__()
        self.flags = {}
        self.outcomes = {}

    def outcome_meaning(self, parser, key, column, text):
        # Use the row reader's column and code test. A definition for
        # another field, or a literal that looks like a code, cannot vote.
        known = self.outcomes.get(key, {}).get(column)
        if known:
            heading, codes = known
            value = _code_key(text)
            if _is_code(parser, heading, value):
                return codes.get(value)
        return None

    def flag_meaning(self, key, column, text):
        return self.flags.get(key, {}).get(column, {}).get(_code_key(text))


class ScopedLegends:
    """Definitions of one workbook. A footer stays on its own sheet and under its own header."""

    def __init__(self, parser, sheets, profile):
        self.parser, self.profile = parser, profile
        self.local, self.shared, self.regions, self.explanations = {}, [], {}, PostingLegends()
        for sheet in sheets:
            header = parser._locate_header(sheet["rows"][:parser._OPEN_HEADER_ROWS], profile)[0]
            definitions = list(_dictionary_rows(parser, sheet, header is None, self.explanations))
            if header is None and definitions:
                # A ledger opened by the figures alone has no recognized money
                # heading. Its footer is still local to that sheet.
                header = next((i for i, row in enumerate(sheet["rows"][:parser._OPEN_HEADER_ROWS]) if row
                               and sum(map(parser._cell_present, row)) >= 3 and parser._candidates(row, profile).get("trade_time")), None)
            if header is None:
                self.shared.extend((name, meanings) for _, name, meanings in definitions)
            elif definitions:
                self.local[sheet["path"]] = header, definitions

    def for_row(self, sheet, first, headers, candidates, index, unsaid):
        key = sheet["path"], first
        if key not in self.regions:
            rows = sheet["rows"]
            bare = unsaid.region(key[0], first or None, headers, candidates, rows)["codes"]
            bare = {i: name for i, name in bare.items() if not _other_state(self.parser, name)}
            found, possible, codes, moved, explained = self._columns(key[0], first, headers, candidates, rows)
            flags = {i: name for i, name in {**bare, **found}.items()
                     if self.parser.table_status.reported_success_question(name)}
            if found and self.parser.table_structure_reading.reported_outcomes():
                # Only confirmed transaction outcomes. The other control
                # columns in possible, bare or another section stay separate.
                self.explanations.outcomes[key] = {i: (heading, codes[i]) for i, heading in found.items()}
                self.explanations.flags[key] = {i: codes[i] for i in flags if i in found}
            self.regions[key] = found, possible, codes, bare, moved, explained, flags
        found, possible, codes, bare, moved, explained, flags = self.regions[key]
        # A dense column may mix answers and codes. Defer only the answers
        # to the named question, keeping the region's dictionaries immutable.
        if flags:
            row = sheet["rows"][index - 1] or ()
            answers = {i for i, name in flags.items() if i < len(row) and (text := self.parser._text(row[i]))
                       and _code_key(text) not in codes.get(i, {}) and self.parser.table_status.reported_heading(name, text)}
            if answers:
                bare = {i: name for i, name in bare.items() if i not in answers}
                found = {i: name for i, name in found.items() if i not in answers}
        return {"legend": ({}, found, possible, codes, bare, index - 1 in moved), "status_unexplained": not explained}

    def moved(self, path, first):
        """The lines of this region whose cells moved, as far as the region was read."""
        return region[4] if (region := self.regions.get((path, first))) else ()

    def _columns(self, path, first, headers, candidates, rows):
        from . import table_ledger_evidence as ledger

        parser = self.parser
        names = [unicodedata.normalize("NFKC", parser._text(cell)) for cell in headers]
        origin, local = self.local.get(path, (-1, ()))
        explained = parser.table_status.explains_codes(name for name in names if not _other_state(parser, name))
        if not (local or self.shared or any("(" in name and _CODE_OUTCOME.search(name) for name in names)):
            return {}, {}, {}, set(), explained
        lines, end, complete = ledger.region(parser, rows, first, headers, candidates, self.profile)
        definitions = [*self.shared, *((name, codes) for at, name, codes in local if at < end and (at >= first or origin == first - 1))]
        explained |= any(codes is None and not name for name, codes in definitions)
        definitions = [(name, codes) for name, codes in definitions if codes]
        placed = {item["index"] for field, items in candidates.items() if field != "status" for item in items if "index" in item}
        states = {item["index"] for item in candidates.get("status", ()) if item.get("index") is not None}
        states.update(i for i, name in enumerate(names) if parser.table_status.outcome_heading(name))
        moved, still = (ledger.moved_lines(parser, headers, candidates, rows, first, lines, self.profile)
                        if complete else (set(), set()))
        found, possible, own, always = {}, {}, {}, {}
        for i, name in enumerate(names):
            if i in placed or _other_state(parser, name):
                continue
            base, _, bracket = name.partition("(")
            key = _subject(base)
            direct = [codes for subject, codes in definitions if subject and subject == key]
            if bracket and parser.table_status.outcome_heading(base):
                direct.extend(codes for subject, codes in _definitions(parser, bracket)
                              if codes and (not subject or subject == key))
            belongs = bool(direct)
            if not states or i in states and len(states) == 1:
                direct.extend(codes for subject, codes in definitions if not subject)
            if not direct:
                continue
            said = _merge_codes(parser, direct)
            written = {at: _code_key(text) for at in lines if i < len(rows[at]) and (text := parser._text(rows[at][i]).strip())}
            flag = parser.table_status.reported_success_question(name)
            cells = Counter(text for text in written.values() if _is_code(parser, name, text)
                            and (not flag or text in said or not parser.table_status.reported_heading(name, text)))
            if i in states and said.keys() & {"I", "A"}:
                explained = True
            known = sum(count for code, count in cells.items() if code in said)
            if not known or 2 * known < sum(cells.values()) and len(said) != 1:
                continue
            failed = {at for at, code in written.items() if fails(parser, said, code)}
            belongs |= i in states
            if not belongs and not states and not _CODE_OF_ELSE.search(name):
                rest = set(written) - failed
                belongs = bool(failed) and failed <= still and len(rest) > 1 and not rest & still and len(rest - moved) < 2
            own[i] = said
            if len(failed) == len(written) and (said.spaced or not any(
                    word and not fails(parser, said, code) for code, word in said.items())):
                always[i] = name
            else:
                (found if belongs else possible)[i] = name
        return found, {**always, **({} if found or states else possible)}, own, moved, explained


def replace_codes(parser, cells, places, told, headings, definitions, moved):
    """Substitute code tokens only. Keep the existing heading, question polarity and text for every literal."""
    changed = {}
    for i, text in told.items():
        value = _code_key(text)
        if not _is_code(parser, headings[i], value):
            if i not in places:
                changed[i] = text
            continue
        codes = definitions[i]
        if value in codes or len(codes) > 1 or i not in places:
            changed[i] = outcome(codes, value)
    kept = [cell for cell, place in zip(cells, places) if place not in changed]
    kept.extend(("交易状态", value, "state") for value in changed.values())
    if moved and any(fails(parser, definitions[i], _code_key(told[i])) for i in changed):
        kept.append(("交易状态", "交易成功", "state"))
    return kept


@lru_cache(maxsize=1)
def _fields():
    from .table_import import _norm
    return {_norm(word): field for field, words in UNSEEN_SYNONYMS.items() for word in words}


# Headings whose cells, unread, change nothing about a payment: who handled it, where, on which paper, of what kind.
_HARMLESS = re.compile(
    r"网点|网點|柜[员台面]|機構|机构|分行|支行|开户行|開戶行|行[名号]|银行|地[区点址方]|城市|省|国家|终端|設備|设备|\bip\b|\bmac\b|证件|证照|身份|电话|手机|联系|邮|"
    r"凭证|传票|日志|流水|编号|編號|序号|序號|批[次号]|页[次码]|行次|单号|訂單|订单|日期|时间|日期|時間|打印|操作员|经办人|复核|授权|制单|记账员|"
    r"渠道|现转|钞汇|鈔匯|科目|产品|商户|币[种别]|幣|类[型别]|種類|种类|方式|"
    r"branch|teller|terminal|channel|currency|ccy|country|city|address|phone|serial|sequence|seq|voucher|date|time|product|merchant|type|category", re.I)
# A heading that says what its codes are: a kind, a side, a party, an amount. Its two values are no question of the outcome.
_CODE_OF_ELSE = re.compile(
    _HARMLESS.pattern + r"|类|種|种|级|次数|笔数|号|號|部门|来源|系统|客户|收付|收支|借贷|借/贷|方向|进出|对方|对手|户|账|帐|卡|余额|金额|费|利[率息]|期数|"
    r"备注|摘要|用途|附言|(?:交易|业务)代?码|是否|现金|转账|本行|跨行|境|公私|"
    r"bank|card|account|class|kind|mode|side|direction|dr|cr|amount|balance|name|party|remark|no\b|number|source", re.I)
_BARE_CODE = re.compile(r"[0-9]{1,4}|[A-Za-z]{1,2}|[A-Za-z][0-9]{1,3}")
# A payment taken back, in words that a column no rule reads may write.
_TAKEN_BACK = re.compile(r"撤[销銷消回单單]|取消|错账|錯賬|更正|返销|反向|退[回汇匯票]|冲\s*[正销账帐抵补红回]|沖\s*[正銷賬帳回]|红\s*冲|抹[账帐]|作废|作廢|revers|cancel|void|revok|storno|undo|correct|returned", re.I)
_NOT_TAKEN_BACK = re.compile(r"(?:未|无|没有|不|不可|可|反|非|不得|不予)(?:被|曾|能|可以)?(?:撤|取消|冲|沖|抹|作|红)|(?:撤|取消|冲|沖|抹).{0,4}(?:失败|不成功|未成功)|(?:not|non|ir|un)[- ]?(?:be )?(?:revers|cancel|revok)|"
                             r"(?:revers|cancel|revok)(?:a|i)ble", re.I)

_HOLDER_LABEL = re.compile(r"(?:本方|账户|帐户|客户|单位)?(?:户名|名称|姓名)|客户|持有人|account ?name|name", re.I)


def owner_above(parser, preamble, candidates, rows):
    """The own account of a table of payers and payees, where a line above names it: a number or a holder that stands
    on one side of every payment, and no second one. None where nothing above tells whose book it is."""
    from .table_structure_reading import OWN_ACCOUNT_BASIS, cited
    text = lambda row, field: next((value for item in candidates.get(field, ()) if (value := parser._text(parser._value(row, item)).strip())), "")
    payments = [[(text(row, side + "_account"), text(row, side + "_name")) for side in ("payer", "payee")] for row in rows
                if row and any(parser._time(parser._value(row, item)) is not None for item in candidates.get("trade_time", ()))]
    if not payments:
        return None
    every = set.intersection(*({number for number, _name in ends if _NUMBER.fullmatch(number)} for ends in payments))
    holders = {}
    for ends in payments:
        for number, name in ends:
            holders.setdefault(number, set()).add(re.sub(r"\s", "", name))
    told = {}
    for at, row in enumerate(preamble, 1):
        before = ""
        for column, cell in enumerate(row or (), 1):
            said = unicodedata.normalize("NFKC", parser._text(cell)).strip()
            if not said:
                continue
            label, _colon, value = said.rpartition(":")
            label, value = label.strip() or before.rstrip(": "), re.sub(r"\s", "", value)
            if not re.search("对方|对手|收款|付款|往来|开户行|查询|经办|打印", label + value):
                for number in every:
                    names = holders[number]
                    if re.search(rf"(?<!\d){number}(?!\d)", value) or (
                            _HOLDER_LABEL.fullmatch(label) and names == {value} and sum(value in others for others in holders.values()) == 1):
                        told.setdefault(number, {"row": at, "column": column, "value": value})
            before = said
    if len(told) != 1:
        return None
    [(number, cell)] = told.items()
    return {"candidates": {"self_account": [{"index": None, "factor": Decimal(1), "unit": "元/默认基础单位", "signed": False, "unit_currency": "",
                                             "basis": OWN_ACCOUNT_BASIS, "source_name": cited(cell), "source_component": number, "identity_kind": "account"}]},
            "source": cited(cell), "cell": cell}


UNREAD_COLUMNS = "unread_columns"


class Unsaid:
    """What a table that is read leaves unread or open, said once its rows are known (v28): the columns nobody read, a
    code nothing explains, a payment another column says was taken back, a number a spreadsheet cut, and a table of
    payers and payees that does not say whose it is."""

    def __init__(self, parser):
        self.parser, self.regions, self.places, self.numbers, self.remarks = parser, {}, {}, set(), {}

    def region(self, path, header_row, headers, candidates, rows):
        """The columns of this table no rule reads, and which of them may tell of the outcome."""
        parser = self.parser
        if (path, header_row) in self.places:
            return self.places[path, header_row]
        key = path, tuple(map(parser._text, headers))  # The next page repeats its heading.
        kinds = set(parser._posting_kind_columns(headers))
        # A repeated heading may lose the name of a remark: under a word nobody knows its cells still tell of a reversal.
        former = self.remarks.get(path, frozenset())
        self.remarks[path] = former | kinds | {*parser._reversal_mark_columns(headers)} | {
            item["index"] for field in ("summary", "remarks") for item in candidates.get(field, ()) if "index" in item}
        found = self.places[path, header_row] = self.regions.get(key)
        if found is None:
            found = self.places[path, header_row] = self.regions[key] = {"path": path, "header": header_row, "left": {}, "codes": {}, "words": [], "read": {}, "net": set(), "said": set(), "rows": [], "lost": (), "told": [],
                                         "ended": 0, "first": None}
            if header_row is None or not candidates.get("trade_time"):
                return found
            placed = {item[name] for items in candidates.values() for item in items for name in ("index", "row_count") if name in item}
            stated = {index: parser.table_status.outcome_heading(heading) for index, heading in parser._status_columns(headers)[0]}
            placed |= {index for index, kind in stated.items() if kind == "state"}  # 应答 and 处理说明 tell of failures alone.
            placed |= {*parser._reversal_mark_columns(headers)}
            asked = {index for index, *_rest in parser._open_parties(candidates)}
            open_columns = [index for index in range(len(headers)) if index not in placed]
            payments = [row for row in rows if row and len(row) == len(headers) and any(
                parser._posted_day(parser._value(row, item)) is not None for item in candidates["trade_time"])]
            # A remark that is read tells of 冲正 and 撤销 to the rules, and of 取消, 撤单 and 作废 to nobody.
            sign = parser.table_amount_sign
            for item in candidates.get("summary", ()):
                if "index" in item and any(sign.customers_sentence(key[1][item["index"]], parser._text(row[item["index"]])) for row in payments):
                    found["said"].add(item["index"])
                says = partial(_told_of, sign, _taken_back if item.get("remark") else _called_off)
                if "index" in item and item["index"] in found["said"]:
                    found["words"].append(item["index"])
                    found["net"].add(item["index"])
                    found["read"][item["index"]] = partial(_said, sign, key[1][item["index"]]), key[1][item["index"]]
                elif "index" in item and any(says(parser._text(row[item["index"]])) for row in payments):
                    found["words"].append(item["index"])
                    found["read"][item["index"]] = says, key[1][item["index"]]
            # 冲正 under 交易状态 or 交易结果 is no outcome the status rules know: its row counted without a word.
            states = {index for index, kind in stated.items() if kind == "state"} | {item["index"] for item in candidates.get("status", ()) if "index" in item}
            for index in sorted(index for index in states if index not in found["read"] and index < len(headers)):
                told = [_reversing(parser, parser._text(row[index]).strip()) for row in payments]
                if any(told) and 5 * sum(told) < 4 * max(len(payments), 5):
                    found["words"].append(index)
                    found["net"].add(index)
                    found["read"][index] = partial(_reversing, parser), key[1][index]
            if not open_columns:
                return found
            found["lost"] = former.intersection(open_columns)
            for index in open_columns:
                heading, cells = key[1][index], [(parser._text(row[index]).strip(), row) for row in payments]
                cells = [(text, row) for text, row in cells if text and not parser._no_entry(text)]
                if not cells:
                    continue
                worded = not _PLACE.search(_own_words(heading)) and not _names_a_party(_own_words(heading)) and any(
                    _taken_back(text) or _reversing(parser, text) for text, _row in cells)
                if worded or not _HARMLESS.search(heading) and index not in stated and index not in kinds:
                    found["left"][index] = heading
                if worded:
                    found["words"].append(index)
                    # A reversal's own word marks its row by itself, unless nearly every row bears it.
                    if index not in kinds and 5 * sum(_reversing(parser, text) for text, _row in cells) < 4 * max(len(payments), 5):
                        found["net"].add(index)
                elif index not in asked and index not in kinds and heading and not _CODE_OF_ELSE.search(heading) and self._codes(cells, payments, candidates):
                    found["codes"][index] = heading
        return found

    def _codes(self, cells, payments, candidates):
        """Whether the cells are a few bare codes on every payment that are not the payment's side in other letters."""
        parser, sides = self.parser, {}
        values = Counter(text for text, _row in cells)
        if not (2 <= len(values) <= 4 and len(cells) == len(payments) > len(values) and all(map(_BARE_CODE.fullmatch, values))):
            return False
        for text, row in cells:
            side = tuple(parser._text(parser._value(row, item)) for item in candidates.get("direction", ())) or tuple(
                bool(parser._text(parser._value(row, item)).strip("0.,-+ ")) for field in _SIDES for item in candidates.get(field, ())) or tuple(
                parser._text(parser._value(row, item)).strip()[:1] in ("-", "−", "(", "（") for item in candidates.get("amount", ()))
            sides.setdefault(text, set()).add(side)
        parts = lambda sides: all(len(said) == 1 for said in sides.values()) and len({next(iter(said)) for said in sides.values()}) == len(sides)
        if min(values.values()) < 2 or parts(sides):
            return min(values.values()) < 2
        # Where no column writes the side, the balance shows it: 1 on every rise and 0 on every fall is the side as well.
        return bool(candidates.get("direction") or any(candidates.get(field) for field in _SIDES)) or not any(
            parts(sides) and sides.keys() == values.keys() for sides in self._moves(cells, candidates))

    def _moves(self, cells, candidates):
        """{code: the ways the balance moved beside it}, read from the top and from the bottom."""
        parser, lines = self.parser, []
        figure = lambda row, field: next((value for item in candidates.get(field, ()) if (value := parser._shop_figure(parser._value(row, item))) is not None), None)
        for text, row in cells:
            lines.append((text, figure(row, "amount"), figure(row, "balance")))
        for ordered in (lines, lines[::-1]):
            sides = {}
            for before, (text, amount, balance) in zip(ordered, ordered[1:]):
                if None not in (amount, balance, before[2]) and amount and abs(balance - before[2]) == abs(amount):
                    sides.setdefault(text, set()).add(balance > before[2])
            yield sides

    def counted(self, record, result, row, region, candidates):
        """Note a counted row where its table leaves something to ask."""
        own, payer, payee = (result.get(field) or "" for field in ("self_account", "payer_account", "payee_account"))
        if not own:
            region["ended"] += 1
            region["first"] = region["first"] or (record, [
                {"role": "own", "column": item["index"] + 1, "heading": (item.get("source_name") or "")[:40], "raw": self.parser._text(self.parser._value(row, item))[:80]}
                for side in ("payer", "payee") for item in [*candidates.get(side + "_account", ()), *candidates.get(side + "_name", ())][:1] if "index" in item])
        if region["words"]:
            told = next(((index, text) for index in region["words"] if index < len(row) and region["read"].get(index, (self._told,))[0](text := self.parser._text(row[index]).strip())), None)
            region["rows"].append((record, own, "out" if payer == own else "in", str(abs(result["amount"])), result.get("currency"),
                                   payee if payer == own else payer, (result.get("payee_name") if payer == own else result.get("payer_name")) or "", str(result.get("trade_time") or "")[:10], told))
            if told and (told[0] in region["lost"] or told[0] in region["net"] and _reversing(self.parser, told[1])):
                region["told"].append((record, told))

    def _told(self, text):
        return _taken_back(text) or _reversing(self.parser, text)

    def waiting(self, record, row, region):
        """Mark a row that waits and writes a reversal in a column no rule reads as one."""
        sign = self.parser.table_amount_sign
        if sign.ROLE_NOTE_FIELD not in record["details"] and any(
                index < len(row) and _reversing(self.parser, self.parser._text(row[index]).strip()) for index in region["net"]):
            return {sign.ROLE_NOTE_FIELD: sign.UNMATCHED_NOTE}
        return None

    def damaged(self, path, row, candidates):
        """The cells of this row whose account number a spreadsheet cut (6.20099E+18), each number once a table."""
        from .account_keys import partial_number
        cells = []
        for field in ("self_account", "self_card", "counter_account", "counter_card", "payer_account", "payee_account"):
            for item in candidates.get(field, ()):
                text = self.parser._text(self.parser._value(row, item)).strip()
                if "E" in text.upper() and (part := partial_number(text)) and part[0] == "damaged" and (path, text) not in self.numbers:
                    self.numbers.add((path, text))
                    cells.append({"role": "damaged", "column": item["index"] + 1, "heading": (item.get("source_name") or "")[:40], "raw": text[:80]})
        return cells

    def finish(self, plan, write):
        """Put the questions on the rows that count, and name the unread columns of each table."""
        sign, status = self.parser.table_amount_sign, self.parser.table_status
        documents = {item["member_path"]: item for item in plan["documents"]}
        for region in self.regions.values():
            document = documents.get(region["path"])
            if document is not None and region["left"]:
                document.setdefault(UNREAD_COLUMNS, []).extend(
                    {"header_row": region["header"], "column": index + 1, "heading": heading[:40]} for index, heading in list(region["left"].items())[:64])
            if region["ended"] > 1 and region["first"][1]:
                record, cells = region["first"]
                write(record, sign.PARTY_FIELD, sign.question({f"column_{cell['column']}" for cell in cells}, cells, sign.OWN_OPEN_REASON, field="party"))
            for record, told, other in _returns(region["rows"], sign):
                index, text = told
                heading = region["read"][index][1] if index in region["read"] else region["left"].get(index, "")
                cell = {"role": "status", "column": index + 1, "heading": heading[:40], "raw": text[:80]}
                for asks, beside in ((record, other), (other, record)):
                    write(asks, sign.QUESTION, sign.question({"counted", "not_counted"}, [cell], status.UNREAD_WORD_REASON.format(
                        word=record["source_row"], other=beside["source_row"]), field="status"))
            for record, (index, text) in region["told"]:
                heading = region["read"][index][1] if index in region["read"] else region["left"].get(index, "")
                cell = {"role": "status", "column": index + 1, "heading": heading[:40], "raw": text[:80]}
                write(record, sign.QUESTION, sign.question({"counted", "not_counted"}, [cell], status.LOST_REMARK_REASON if index in region["lost"] else status.SENTENCE_REASON if index in region["said"] else status.UNREAD_REVERSAL_REASON, field="status"))


def _of_else(sign, text):
    """A sentence that calls off something else; but an order cancelled and paid back is a payment of its own."""
    return sign.speaks_of_else(text) and not (re.search("退款|退货|退貨|退订", text) and not re.search("[冲沖]|撤[销銷]", reversal_spelling.read(text)))


def _told_of(sign, says, text):
    if table_structure_reading.reversal_words() and sign.charge_of_reversal(text):
        # A mapped fee has its own single warning. Unmapped cells still go through _told.
        return False
    return says(text) or _of_else(sign, text) or table_structure_reading.reversal_words() and sign.withdrawn_order(text)


def _said(sign, heading, text):
    return _called_off(text) or _of_else(sign, text) or sign.customers_sentence(heading, text)


def _taken_back(text):
    text = reversal_spelling.read(text)
    return bool(_TAKEN_BACK.search(text) and not _NOT_TAKEN_BACK.search(text))


# In a remark the rules read: what they don't know there. Goods sent back or an order cancelled and paid back (订单取消退款)
# and a transfer the other bank returned (退汇) are payments of their own.
_CALLED_OFF = re.compile(r"撤[消回单單]|取消|错账|錯賬|返销|作废|作廢|cancel|(?<![a-z])void|revok|storno", re.I)


def _called_off(text):
    if table_structure_reading.reversal_words():
        # Unconverted 撤单 followed by 位, 退 or 返 is no cancellation of the payment.
        text = re.sub(r"撤[单單](?=\s*[位退返])", " ", text)
    text = reversal_spelling.read(text)
    return bool(_CALLED_OFF.search(text)) and _taken_back(text) and not re.search("退款|退货|退貨|退订|refund", text, re.I)


def _reversing(parser, text):
    """Whether a cell writes that its row is a reversal: 冲正, 冲账, 抹账, 红冲, 撤销, 反交易; not 反冲正, 可撤销, 未冲正."""
    sign = parser.table_amount_sign
    return bool(text) and (sign.reversal(text) or sign.offset(text))


def _names_a_party(heading):
    from .sheet_statements import names_someone
    return names_someone(heading)


def _near(day, other):
    from .table_amount_sign import ADJACENT_DAYS
    try:
        return abs((dt.date.fromisoformat(day) - dt.date.fromisoformat(other)).days) <= ADJACENT_DAYS
    except ValueError:
        return True


def _returns(rows, sign):
    """(record, (column, text), record) of each payment a column says was taken back and the nearest one that fits it:
    the same account, amount, currency and other party, the other way. Beside a sentence that calls off something else
    (an order, a debt) one of any party asks, a week away at most."""
    taken, books = set(), {}
    if any(row[-1] for row in rows):
        for at, (_record, *book, _number, _name, _day, _told) in enumerate(rows):
            books.setdefault(tuple(book), []).append(at)
    for place, (record, own, way, amount, currency, number, name, day, told) in enumerate(rows):
        if told is None or place in taken or record["disposition"] != "accepted":
            continue
        elsewhere = sign.speaks_of_else(told[1])
        fits = [at for at in books.get((own, "in" if way == "out" else "out", amount, currency), ())
                if at not in taken and rows[at][0]["disposition"] == "accepted"
                and (_near(day, rows[at][7]) if elsewhere else number == rows[at][5] if number and rows[at][5] else name == rows[at][6] if name and rows[at][6] else True)]
        if fits:
            at = min(fits, key=lambda at: abs(at - place))
            taken |= {place, at}
            yield record, told, rows[at][0]
