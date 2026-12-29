"""Statements of banks no rule was written for: plain headings, and a clock column told by its cells (v25).

A heading here is read only where no other column of the region names its item (importer.UNSEEN_SYNONYMS). Those
that could mean something else are read only where their cells agree. ``region_rows`` None is a look for the
header line alone: the region decides again with its rows.
"""
from collections import Counter
from functools import lru_cache
import re
import unicodedata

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
_OTHER_CLOCK = re.compile(r"打印|查询|导出|下载|制表|更新|创建|申请|预约|营业|到期|截止|反馈|登[录陆]|提交|受理|处理|复核|授权|时长|耗时|时差|"
                          r"print|quer|export|updat|creat|expir|duration|elapsed", re.I)
_CLOCK_OF_THE_PAYMENT = re.compile(r"交易|发生|业务|转账|支付|付款|transaction|trade|txn|trx", re.I)
_CLOCK_OF_THE_BOOKING = re.compile(r"[入记过]?[账帐]|会计|清算|结算|起息|posting|booking|value|settle", re.I)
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


def _each_row_one_payment(parser, found, columns, rows):
    """Whether 本期收入 and 本期支出 state payments, not the sums of a day or a month: every row writes one of the
    two, and with it a clock, a serial number or the other party, which no sum has."""
    beside = [item["index"] for field in ("time_part", "trade_no", "counter_account", "counter_name") for item in found.get(field, ())]
    beside += [index for index, clock in enumerate(_clock_columns(parser, rows)) if clock]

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
    order = ("self_account", "self_card", "self_name", "trade_no", "counter_name", "counter_account", "summary", "balance", "balance_before", "amount", *_SIDES)
    for field in order:
        if len(found_columns := columns.get(field, ())) != 1 or any(found.get(name) for name in _TAKEN.get(field, (field,))):
            continue
        [column] = found_columns
        index, base = column[:2]
        if region_rows is not None:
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
        if len(pair) == 2 and not _each_row_one_payment(parser, found, pair, dated()):
            for field in _SIDES:
                if columns.get(field) and found[field][0]["index"] == columns[field][0][0]:
                    del found[field]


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


def read_net(headers, parser, found, dated):
    """Read the column whose sums move the balance where no heading of money is known: gross less fee is net in every
    row, and the balance runs on by the net. The figures prove it, whatever the columns are called."""
    if any(found.get(field) for field in _TAKEN["amount"]) or len(found.get("balance", ())) != 1:
        return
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
                    for _fee, fee in columns.values():
                        if gross != net and any(fee) and all(one - two == three for one, two, three in zip(gross, fee, net)):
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
            or _NO_HOLDER.search(name)):
        return None
    return ({"row": at, "column": first, "value": name, "label": "户名"}, {"row": at, "column": second, "value": number, "label": "账号"})


_NO_HOLDER = re.compile(r"号|编码|代码|流水|电话|手机|凭证|税|证件|合计|笔|金额|余额|日期|时间|对方|对手|查询|打印|明细|清单|对[账帐]单|no\.?$|number|\bid\b", re.I)


def _identity_card(number):
    if len(number) != 18 or not re.fullmatch(r"(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])", number[6:14]):
        return False
    return "10X98765432"[sum(int(digit) * 2 ** (17 - at) for at, digit in enumerate(number[:17])) % 11] == number[17]


def _clock_columns(parser, rows):
    """For each column whether every cell it writes in a payment is a clock with its colon."""
    return [bool(texts := [text for row in rows if (text := parser._text(row[index]).strip())])
            and all(_COLON_CLOCK.fullmatch(parser._plain_stamp(text)) for text in texts) for index in range(len(rows[0]) if rows else 0)]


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


def pair_clock(parser, headers, profile, found, region_rows, dated):
    """Give the one clock column of a table to its day (入账时间 09:30 beside 发生日期).

    With one column of days the clock is that day's, whatever it is called; with several only the one whose name it
    shares, else the table is left as it was, which asks. A clock the heading gives to the transaction beside a day of
    booking stays a note of the row (_day_beside_clock), and a booking's own clock is no time of the payment (P1).
    """
    items = found.get("trade_time", ())
    if not items or any(item.get("time_format") for item in (*items, *found.get("time_part", ()))):
        return
    ahead = Counter(index for row in region_rows[0][region_rows[1]:region_rows[1] + 40] for index, cell in enumerate(row or ())
                    if _COLON_CLOCK.fullmatch(parser._plain_stamp(parser._text(cell).strip())))
    if not ahead:
        return
    _late_day(parser, headers, profile, found, ahead)
    items = found["trade_time"]
    rows = dated()
    clocks = [index for index, clock in enumerate(_clock_columns(parser, rows)) if clock]
    names = [parser._norm(parser._text(header)) for header in headers]
    clocks = [index for index in clocks if not _OTHER_CLOCK.search(names[index])]
    placed = {item["index"]: field for field, held in found.items() for item in held if "index" in item}
    if len(clocks) != 1 or placed.get(clocks[0]) not in (None, "trade_time", "time_part"):
        return
    [clock] = clocks
    days = _day_columns(parser, rows)
    if len(days) > 1:
        days = [index for index in days if _stem(names[index]) and _stem(names[index]) == _stem(names[clock])]
    read = [item for item in items if item["index"] != clock]
    if len(days) != 1 or [item["index"] for item in read] != days:
        return
    [day] = read
    role = day.get("time_role", "unspecified")
    own = next((item for field in ("trade_time", "time_part") for item in found.get(field, ()) if item["index"] == clock), {})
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


_NO_NOTE = re.compile(r"[账帐卡]号|户名|余额|金额|日期|时间|币种|状态|标[志识记]|是否|流水|网点|柜员|机构|编号|代码", re.I)


def read_reversing_note(parser, headers, found, dated):
    """Read a second column of text as a remark where it writes a reversal of a payment that the rows would hide."""
    from .sheet_statements import names_someone
    summary = found.get("summary", ())
    if len(summary) != 1:
        return
    placed = {item["index"] for items in found.values() for item in items if "index" in item}
    named = {index for index, _heading in (*parser._status_columns(headers)[0], *((index, "") for index in (
        *parser._reversal_mark_columns(headers), *parser._posting_kind_columns(headers))))}
    sign = parser.table_amount_sign
    for index, header in enumerate(headers):
        name = parser._norm(parser._text(header))
        if index in placed or index in named or not name or _NO_NOTE.search(name) or names_someone(name):
            continue
        if any(sign.reversal(text) or sign.offset(text) for row in dated() if (text := parser._text(row[index]).strip())):
            found["summary"] = [*found["summary"], {**summary[0], "index": index, "basis": parser.table_structure_reading.SYNONYM_BASIS}]


# A code and its meaning as a legend writes them: A=交易成功；D=交易未成功, "E102"表示失败.
_MEANS = r"[\"'“”‘’]?\s*(?:=|:|-{1,2}|—{1,2}|表示|代表|为|是)\s*"
_LEGEND = re.compile(rf"(?<![0-9A-Za-z.])(?<!\d:)([0-9A-Za-z]{{1,8}}){_MEANS}((?:(?![;。|\n]|[,，、\s/][\"'“‘]?[0-9A-Za-z]{{1,8}}{_MEANS}).)+)")


def legend(parser, cells):
    """{code: meaning} of the lines beside the payments that say which code means a payment that went through or failed;
    a code with two meanings keeps neither ("")."""
    found, outcomes = {}, set()
    for cell in cells:
        text = unicodedata.normalize("NFKC", cell)
        for code, meaning in _LEGEND.findall(text):
            # What the code means stands first; what follows explains it (D=交易未成功，资金未划转) or speaks to the reader.
            code, meaning = code.upper(), re.split("[,，]", meaning.strip(" \"'“”‘’,，、()"))[0].strip(" \"'“”‘’()")
            if meaning and parser.table_status.status([("交易状态", meaning, "state")]) in {"counted", "not_happened"}:
                outcomes.add(code)
            found[code] = "" if found.get(code, meaning) != meaning else meaning
    return found if outcomes else {}


_OUTCOME = re.compile("成功|失败|拒|未|不|无效|撤销|冲|fail|succ|reject|declin|cancel|revers|void", re.I)


def legend_cells(parser, sheets):
    """The texts of all sheets that may explain a code of an outcome: notes of a line of their own, no heading and no payment."""
    return [cell for sheet in sheets for row in sheet["rows"] if row and sum(cell not in (None, "") for cell in row) <= 2
            for cell in row if isinstance(cell, str) and 4 <= len(cell) <= 600 and _OUTCOME.search(cell) and _LEGEND.search(
                unicodedata.normalize("NFKC", cell)) and not any(parser._time(other) is not None for other in row if other not in (None, ""))]


def legend_columns(parser, headers, candidates, rows, codes):
    """The columns whose cells are codes of the legend, but for a few it leaves out: {column: heading}."""
    if not codes:
        return {}
    placed = {item["index"] for field, items in candidates.items() if field != "status" for item in items if "index" in item}
    found = {}
    for index, header in enumerate(headers):
        if index in placed:
            continue
        cells = Counter(text.upper() for row in rows if row and index < len(row) and any(
            parser._posted_day(parser._value(row, item)) is not None for item in candidates.get("trade_time", ()))
            if (text := parser._text(row[index]).strip()))
        known = sum(count for text, count in cells.items() if text in codes)
        if known and (2 * known >= sum(cells.values()) or len(codes) == 1 and all(re.fullmatch("[0-9A-Z]{1,8}", text) for text in cells)):
            found[index] = parser._text(header) or f"第{index + 1}列"
    return found


def outcome(codes, text):
    """What a cell of a legend's column says of its payment, for table_status: the meaning, or that nothing explains it."""
    if not text:
        return ""
    meaning = codes.get(text.strip().upper())
    if meaning:
        return meaning
    # A note that explains one failing code alone leaves the others as they are.
    return "" if meaning is None and len(codes) == 1 else f"来源未说明的代码{text}"


@lru_cache(maxsize=1)
def _fields():
    from .table_import import _norm
    return {_norm(word): field for field, words in UNSEEN_SYNONYMS.items() for word in words}
