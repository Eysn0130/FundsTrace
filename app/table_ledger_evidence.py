"""Physical ledger evidence for inferred sums and explained outcome codes.

Neither a fee equation nor a code supplies an account, a currency, an ordering
or a balance. Keep the rows in the original order within each physical book.
"""
from collections import defaultdict
from decimal import Decimal, localcontext
import re
import unicodedata

from . import account_keys, balance_chain
from .table_unseen_headings import NET_BASIS, _A_CHARGE, _OPENS_WITH


_SUBACCOUNT = re.compile(
    r"(?:本方|本端)?(?:(?:子账[号户]?|分户|账簿|子簿|分账|subaccount|ledger)(?:号|编号|号码|序号|账号|标识|后缀|id|no|number)?"
    r"|(?:卡号?|账号|账户)(?:尾号|后缀|后[一二三四五六七八九\d]位))")


def region(parser, rows, first, headers, candidates, profile):
    """Return the dated lines, end and whether a proof can span the region.

    A broken line cannot disappear between two balances. The next header is
    a boundary even if the bank reprinted exactly the same words.
    """
    lines, end, complete = [], len(rows), True
    names = [parser._text(cell) for cell in headers]
    for at in range(first, end):
        row = rows[at]
        if not row or not any(map(parser._cell_present, row)):
            continue
        if any(parser._posted_day(parser._value(row, item)) is not None for item in candidates.get("trade_time", ())):
            lines.append(at)
            complete &= len(row) == len(headers)
        elif ([parser._text(cell) for cell in row] == names
              or parser._later_header(row, candidates, profile, checking_roles=True)):
            end = at
            break
        elif (sum(map(parser._cell_present, row)) > 2 or any(parser._money_cell(cell) for cell in row)
              or parser.table_structure_reading.states_own_number(row, parser._text)):
            complete = False
    return lines, end, complete


def _side(parser, row, candidates):
    sides = set()
    for item in candidates.get("direction", ()):
        text = parser.table_structure_reading.plain(parser._text(parser._value(row, item))).lower()
        way = parser.table_amount_sign.flag_word(text)
        if not way:
            return None
        sides.add(way)
    if len(sides) > 1:
        return None
    return next(iter(sides), "")


def _stamp(parser, row, candidates):
    issues = []
    times = parser._financial_times(row, candidates, issues)
    zoned, error = parser._zoned_fields(row, candidates, True)
    if issues or not times or error:
        return None
    return balance_chain.clock(zoned.get("trade_time_utc", times[0]), bool(zoned))


def _number(parser, row, item, currency):
    value = parser._value(row, item)
    if (not parser._money_cell(value) or item.get("unit_currency") not in (None, "", currency)
            or currency != "CNY" and re.search("[¥￥]", parser._text(value))
            or isinstance(value, parser._WorkbookValue) and (
                value.invalid_type or value.formula or parser._format_names_other_currency(value.number_format))):
        return None
    return parser._money(value, item)[0]


def _preamble(parser, rows, first):
    """Never borrow a previous table's owner or opening balance."""
    start = max(0, first - 1)
    while start:
        row = rows[start - 1] or ()
        if sum(map(parser._cell_present, row)) > 2 and any(parser._time(cell) is not None for cell in row):
            break
        start -= 1
    return rows[start:max(0, first - 1)]


def _openings(parser, above):
    stated = set()
    for row in above:
        cells = [text for cell in row or () if (text := parser._text(cell))]
        for at, text in enumerate(cells):
            if match := _OPENS_WITH.fullmatch(unicodedata.normalize("NFKC", text)):
                value = match[1] or (cells[at + 1] if at + 1 < len(cells) else "")
                stated.add(parser._money(value, {"factor": Decimal(1)})[0])
    return stated


def _books(parser, headers, candidates, rows, first, lines, profile, above):
    """Resolve only whole, literal own identifiers. Never key a ledger on an empty tuple."""
    if (not lines or len(candidates.get("balance", ())) != 1 or not candidates.get("trade_time")
            or any(candidates.get(field) for field in ("amount_unit", "balance_unit"))):
        return
    [after] = candidates["balance"]
    if (after.get("index") is None or after["index"] >= len(headers) or not after["factor"]
            or not balance_chain.eligible_heading(parser._text(headers[after["index"]]))):
        return
    identity = candidates
    if not candidates.get("self_account") and not candidates.get("self_card"):
        # The ordinary parser binds this account only after selecting a sum.
        stated, _ = parser._own_account_above(above, {**candidates, "amount": [{}]}, profile, headers, bare=True)
        if not stated:
            return
        identity = stated["candidates"]
    own = [items for field in ("self_account", "self_card") if (items := identity.get(field))]
    # An extra suffix may separate books. It cannot be the sole proof of one.
    if not own:
        return
    own.extend([{"index": i}] for i, name in enumerate(headers) if _SUBACCOUNT.fullmatch(parser._norm(parser._text(name))))
    if not candidates.get("currency"):
        candidates = dict(candidates)
        parser._currency_without_heading(headers, candidates, (rows, first))
    currency_items = candidates.get("currency", ())
    extra = tuple(parser._unbound_currency_columns(headers, candidates, deselected=True))
    if not currency_items and parser._preamble_withholds_cny(above):
        return
    by_book = defaultdict(list)
    for at in lines:
        row = rows[at]
        ids = []
        for items in own:
            cells = [parser._value(row, item) for item in items]
            if any(isinstance(cell, parser._WorkbookValue) and (cell.formula or cell.invalid_type
                    or isinstance(cell.value, (int, float)) and abs(cell.value) >= 10**15) for cell in cells):
                return
            values = set(map(parser._text, cells))
            if len(values) != 1:
                return
            [text] = values
            if (parser._identity_placeholder(text) or parser._unusable_identifier(text)
                    or account_keys.masked(text) or not parser._literal_identity(text)):
                return
            ids.append(text)
        codes = {parser._source_currency(parser._text(parser._value(row, item))) or "CNY" for item in currency_items}
        currency = next(iter(codes), "CNY")
        if (len(codes) > 1 or currency not in parser._ISO_CURRENCIES
                or any((value := parser._text(row[i - 1])) and parser._source_currency(value) != currency for i in extra)):
            return
        balance, clock, side = _number(parser, row, after, currency), _stamp(parser, row, candidates), _side(parser, row, candidates)
        if balance is None or clock is None or side is None:
            return
        by_book[tuple(ids), currency].append((at, balance, clock, side))
    return by_book


# A positive fee name is necessary but not sufficient: a fee rate, a tax
# number, a charge code and a count of fees are not a charge in money.
_NOT_A_SUM = re.compile(
    r"号|號|凭证|憑證|序列|流水|标识|代码|页|笔数|次数|件数|数量|率|[%‰]|单价|折扣|积分|本金|利息|余额|结余|结存|额度|"
    r"回单|凭单|单据|累计|汇总|尾数|尾[几\d一二三四五六七八九]*位|[(\[]笔[)\]]|"
    r"(?<![a-z])(?:ref(?:erence)?|id|no|num|number|serial|seq(?:uence)?|voucher|code|count|page|index|rate|ratio|percent|"
    r"qty|quantity|interest|principal|balance|points?|iban|invoice|receipt)(?![a-z])|(?:ref|(?<!pa)id|no|num|index|rate|count|qty)$", re.I)
_FEE_NAME = re.compile(r"(?:(?<!消)[费費]用?|佣金|[税稅][金款]?)(?:金额|数额|额)?$|"
                       r"(?:fees?|charges?|commissions?|tax(?:es)?|vat|duty)(?:amount|amt|value)?$", re.I)
_FEE_QUALIFIER = re.compile(r"含|免|未扣|应收|应付|减免|返还|退回|预估|[税费]前|[税费]后|before|after|incl|excl|waiv", re.I)
_GROSS = re.compile(r"订单(?:总)?(?:金额|价|额)|合计(?:数|额|金额)?|总(?:额|价|金额)|毛(?:额|收入)|原(?:价|始?金额)|"
                    r"(?:order)?(?:gross|total)(?:amount|amt|sum|value|price)?|order(?:amount|amt|sum|value|price)", re.I)
_NET = re.compile(r"实[收付得]|实际|净[额收付]|到账|入账|net(?:amount|amt|sum|value|paid)?$", re.I)
_SUM_NAME = re.compile(r"[额額款金值价]|收支|收付|结算|到账|入账|实[收付得]|amount|amt|sum|value|paid|^net|gross|proceeds", re.I)
_OPAQUE = re.compile(r"(?:列|栏|col(?:umn)?)?(?:[A-Za-z]{1,3}|[\u4e00-\u9fff])\d{0,2}", re.I)


def _role(parser, text, base):
    """Set aside other roles before looking at the figures, including unbound identifiers."""
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", unicodedata.normalize("NFKC", text))
    if (not base or _NOT_A_SUM.search(words) or _NOT_A_SUM.search(base)
            or parser.table_status.outcome_heading(text) or parser._PROVED_OTHER.search(base)):
        return None
    charge = _A_CHARGE.search(words)
    if charge or _FEE_NAME.search(base):
        return "fee" if charge and _FEE_NAME.search(base) and not _FEE_QUALIFIER.search(words) else None
    if _GROSS.fullmatch(base):
        return "gross"
    if (not (_SUM_NAME.search(base) or _OPAQUE.fullmatch(base)) or parser._names_no_money(base)
            or parser._OTHER_ITEM["amount"].search(base) and not _NET.fullmatch(base)):
        return None
    return "net" if _NET.search(base) else "either"


def _values(parser, rows, books, item, role):
    figures = []
    for (_, currency), book in books.items():
        nonzero = False
        for at, _balance, _clock, side in book:
            value = _number(parser, rows[at], item, currency)
            if value is None or value < 0 and (role == "fee" or side == "in"):
                return
            if role != "fee" and not value:
                return
            nonzero |= bool(value)
            figures.append(value)
        if not nonzero:
            return
    return tuple(figures)


def _runs_on(books, net, before, opening):
    values = iter(net)
    for book in books.values():
        entries = []
        for at, balance, clock, side in book:
            value = next(values)
            moves = ((-abs(value),) if side == "out" or value < 0 else (value,) if side == "in" else (value, -value))
            if at in before:
                if balance - before[at] not in moves:
                    return False
                moves = (balance - before[at],)
            entries.append(balance_chain.Entry(balance, moves, clock))
        chain = balance_chain.analyse(entries)
        if chain.breaks or not chain.proved(0) or sum(step is not None for step in chain.movement) != len(entries) - 1:
            return False
        if opening is not None:
            first = entries[chain.rank.index(1)]
            if first.balance - opening not in first.movements:
                return False
    return True


def net_column(parser, headers, found, region_rows, profile):
    """Unique physical net whose magnitude is gross minus an actual charge on every line."""
    if not found.get("trade_time"):
        return
    [after] = found["balance"]
    placed = {item["index"] for items in found.values() for item in items if "index" in item}
    choices = []
    for index, header in enumerate(headers):
        if index in placed:
            continue
        text = parser._text(header)
        base, item = parser._chosen_money(header, profile)
        if not item["factor"] or item["factor"] != after["factor"] or not (role := _role(parser, text, base)):
            continue
        choices.append((role, {**item, "index": index, "signed": False, "basis": NET_BASIS}))
    if len(choices) < 3 or not any(role == "fee" for role, _ in choices):
        return
    rows, first = region_rows[:2]
    lines, end, complete = region(parser, rows, first, headers, found, profile)
    if not complete or len(lines) < 3:
        return
    above = _preamble(parser, rows, first)
    title = [parser._text(cell) for row in (*above, headers) for cell in row or ()]
    if parser.table_amount_sign.card_ledger(title) or parser.table_amount_sign.balance_kind(title) in {"owed", "unclear"}:
        return
    for block in (above, rows[lines[-1] + 1:end]):
        for row in block:
            text = " ".join(map(parser._text, row or ()))
            if (_A_CHARGE.search(text) or any(parser._text(headers[item["index"]]) in text for _, item in choices)) and (
                    parser._FOREIGN_WORDS.search(text) or parser._says_another_unit(text, after["factor"], False)):
                return
    states = [*parser._status_columns(headers)[0],
              *((item["index"], parser._text(headers[item["index"]])) for item in found.get("status", ()) if item.get("index") is not None)]
    states = [(i, name, parser.table_status.outcome_heading(name) or "state") for i, name in states]
    if states and any(parser.table_status.status([(name, parser._text(rows[at][i]), kind) for i, name, kind in states])
                      in {"not_happened", "conflicting", "instruction"} for at in lines):
        return
    books = _books(parser, headers, found, rows, first, lines, profile, above)
    if not books or any(len(book) < 3 for book in books.values()):
        return
    openings = _openings(parser, above)
    if openings and (None in openings or len(openings) != 1 or len(books) != 1):
        return
    before = {}
    if previous := found.get("balance_before"):
        if len(previous) != 1:
            return
        for (_, currency), book in books.items():
            for at, *_ in book:
                if parser._text(parser._value(rows[at], previous[0])):
                    before[at] = _number(parser, rows[at], previous[0], currency)
                    if before[at] is None:
                        return
    fees, gross, nets = [], defaultdict(set), []
    for role, item in choices:
        if not (values := _values(parser, rows, books, item, role)):
            continue
        if role == "fee":
            fees.append(values)
        else:
            if role != "net" and (found.get("direction") or all(value > 0 for value in values)):
                gross[tuple(value.copy_abs() for value in values)].add(item["index"])
            if role != "gross":
                nets.append((item, values))
    # Charges are disjoint by construction. Index the gross vectors to avoid
    # a cubic search over numeric columns. A second proved net is ambiguous.
    proved = None
    with localcontext() as context:
        context.prec = 40
        for item, values in nets:
            if not any(gross.get(tuple(abs(n) + f for n, f in zip(values, fee)), set()) - {item["index"]} for fee in fees):
                continue
            if _runs_on(books, values, before, next(iter(openings), None)):
                if proved is not None:
                    return
                proved = item
    return proved


def _movements(parser, row, candidates, currency, side):
    """A row can have moved by its stated amount or have left the book still."""
    stated = []
    for field in ("amount", "income_amt", "expense_amt"):
        for item in candidates.get(field, ()):
            if not parser._text(parser._value(row, item)):
                continue
            value = _number(parser, row, item, currency)
            if value is None:
                return ()
            if value:
                stated.append((field, value))
    if len(stated) != 1:
        return ()
    [(field, value)] = stated
    split = {"income_amt": "in", "expense_amt": "out"}.get(field)
    if split and side and split != side:
        return ()
    way = split or side
    if way == "in" and value < 0:
        return ()
    if way or value < 0:
        return (Decimal(0), abs(value) if way == "in" else -abs(value))
    return (Decimal(0), value, -value)


def moved_lines(parser, headers, candidates, rows, first, lines, profile):
    """Physical zero-based rows with a proved movement or a proved unchanged balance."""
    moved, still = set(), set()
    above = _preamble(parser, rows, first)
    books = _books(parser, headers, candidates, rows, first, lines, profile, above)
    if not books:
        return moved, still
    stated = _openings(parser, above)
    opening = next(iter(stated)) if len(stated) == 1 else None
    for (_, currency), book in books.items():
        entries = [balance_chain.Entry(balance, _movements(parser, rows[at], candidates, currency, side), clock)
                   for at, balance, clock, side in book]
        chain = balance_chain.analyse(entries)
        for (at, *_), step in zip(book, chain.movement):
            if step is not None:
                (moved if step else still).add(at)
        if len(books) == 1 and opening is not None and not chain.breaks and chain.proved(0):
            start = chain.rank.index(1)
            entry = entries[start]
            change = entry.balance - opening
            if change in entry.movements:
                (moved if change else still).add(book[start][0])
    return moved, still
