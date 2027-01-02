"""Prove the money read from a PDF against the balances and totals the PDF itself prints.

``pdf_tables`` proposes cells and the ordinary table import reads them; nothing here
reads an amount for the import, adds a row or changes a value. ``settle`` only takes
rows back to unresolved:

- the whole original, when a carried balance, subtotal, total or count disagrees with
  the rows and no break of the balances explains it, no stretch of the balances closes,
  or a page could not be read completely;
- one table, when it prints nothing its rows can be checked against;
- one row, when a key cell is doubtful or no equation covers it.

A bank's own listing may leave rows out. The balances then break there and close again:
the stretches on either side stand, and the row at the break counts only when its amount
and side are written like those of the rows the balances prove (``_segments``).

Every comparison uses the PDF's own headings and cells, so choosing other columns in
the preview, or none for the balance, does not switch the check off.
"""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
import unicodedata

from . import pdf_tables

REASON = "pdf_unverified"
BASIS = "pdf_page_evidence"
BARE = "pages_without_rows"  # On the first table's document: pages with text and no row.
_ZERO = Decimal(0)
# Columns that tell of the payment itself or its other side, never of whose ledger it stands in.
_OWN_COLUMNS = {"trade_time", "amount", "income_amt", "expense_amt", "balance", "direction", "counter_account", "counter_name", "trade_no"}
_VALUE = r"([+\-]?[¥￥]?[+\-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
_OUT, _IN = r"(?:支出|借方|转出|支取|取出|付款|付出|出账)", r"(?:收入|贷方|转入|存入|收款|进账|入账)"
_COUNTED = re.compile(rf"({_OUT}|{_IN})(?:交易|合计|总|累计|发生)*(?:笔数|笔)\s*[:：]?\s*(\d+)")
_SUMMED = re.compile(rf"({_OUT}|{_IN})(?:交易|合计|总|累计|发生)*(?:金额|总额|额|合计|小计)?\s*(?:[(（]?元[)）]?)?\s*[:：]?\s*{_VALUE}(?!\d*\s*笔)")
_ALL_COUNT = re.compile(r"(?:总|合计|共|本页|小计)(?:交易)?\s*(?:笔数\s*[:：]?\s*(\d+)|[:：]?\s*(\d+)\s*笔)")


def number(value):
    """A printed amount as a decimal; None when the cell states no single amount."""
    text = re.sub(r"[\s,¥]", "", unicodedata.normalize("NFKC", str(value or "")))
    text = re.sub(r"(?:CR|DR)$", "", text, flags=re.I)
    if text.endswith(("-", "+")) and text[:1].isdigit():
        text = text[-1] + text[:-1]
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


@dataclass(slots=True)
class _Row:
    index: int
    page: int
    line: int
    names: list                      # What each column is read as, and its heading.
    cells: list
    record: dict
    flow: dict | None
    balance: Decimal | None = None
    size: Decimal | None = None      # The amount the cells state, without a side.
    signed: Decimal | None = None    # The movement, when the plan or split columns give its side.
    kind: tuple = ()                 # How the row states its side, compared with proved rows.
    proved: bool = False
    held: str = ""                   # Why this row alone waits.
    turned: bool = False             # Whether the balance moved by its amount the way it does not write.
    spelled: bool = True             # Whether its amount and balance are written like the others' of the table.

    @property
    def place(self):
        return f"第 {self.page} 页第 {self.line} 笔"


@dataclass(slots=True)
class _Break:
    """Where the balances do not go on: between two printed rows, just above ``row`` in posting order."""
    row: _Row
    gap: Decimal | None   # What is missing there; None when the balances cannot say.
    change: Decimal | None  # How the balance moved over the row.
    low: int              # The places of the two rows on paper.
    high: int
    firm: bool = False    # The rows after it close again.
    more: str = ""        # What a subtotal has more than the break tells.

    @property
    def text(self):
        if self.gap is not None:
            return f"{self.row.place}与上一笔的余额相差 {abs(self.gap):,.2f}"
        if self.change is not None and self.row.size is not None:
            return f"{self.row.place}的金额是 {self.row.size:,.2f}，余额却变化了 {self.change:,.2f}，相差 {abs(abs(self.change) - self.row.size):,.2f}"
        return f"{self.row.place}接不上相邻余额"


class _Mismatch(Exception):
    pass


def _columns(table):
    names, fields = table["rows"][table["header"]], table["fields"]
    found = defaultdict(list)
    for index, (name, field) in enumerate(zip(names, fields)):
        plain = re.sub(r"\s", "", name or "")
        if field == "balance" or not field and re.search(r"余额", plain) and not re.search(r"可用|冻结|可支|可提|上|前|期初|对方", plain):
            found["balance"].append(index)
        elif field:
            found[field].append(index)
        if field in ("self_account", "self_card", "currency") or plain in ("储种", "钞汇", "钞汇标志", "子账号", "子账户", "账户序号", "分户账号"):
            found["stream"].append(index)
    return found


def _movement(row, columns):
    """Fill the row's amount from its own cells, and its side from the plan or the split columns."""
    cells = row.cells
    split = [(1, column) for column in columns["income_amt"]] + [(-1, column) for column in columns["expense_amt"]]
    if split:
        values = [(side, column, number(cells[column])) for side, column in split if cells[column] not in (None, "")]
        values = [(side, column, value) for side, column, value in values if value is None or value]
        if any(value is None for _side, _column, value in values) or len(values) > 1:
            return
        if not values:
            row.size = row.signed = _ZERO
            return
        [(side, column, value)] = values
        row.size, row.signed, row.kind = abs(value), side * value, (column, value < 0)
    elif len(columns["amount"]) == 1:
        value = number(cells[columns["amount"][0]])
        if value is None:
            return
        flags = tuple(cells[column] for column in columns["direction"])
        row.size, row.kind = abs(value), (columns["amount"][0], value < 0, flags)
        if not value:
            row.signed = _ZERO


def _side(flow):
    """+1 when the planned flow comes in to the ledger's own account, -1 when it goes out."""
    own = flow.get("self_account")
    if not own:
        return None
    pays, receives = flow.get("payer_account") == own, flow.get("payee_account") == own
    return None if pays == receives else -1 if pays else 1


def _stamp(row):
    """The day, and the clock time when one is printed, of a row."""
    if row.flow and row.flow.get("trade_time"):
        return row.flow["trade_time"]
    return None


def _in_order(rows):
    """Whether time runs forward over the rows on the whole; a late posting may step back."""
    stamps = [(stamp.date(), stamp.time()) for row in rows if (stamp := _stamp(row))]
    dated = any(clock.hour or clock.minute or clock.second for _day, clock in stamps)
    keys = [stamp if dated else stamp[0] for stamp in stamps]
    steps = list(zip(keys, keys[1:]))
    return sum(a < b for a, b in steps) >= sum(a > b for a, b in steps)


def _step(rows, start, opening, turned=None):
    """Walk rows in posting order from a balance; the first row that does not close, or None.

    ``turned`` takes the rows that close by their amount against the side they write.
    """
    balance, waiting = opening, _ZERO
    for row in rows[start:]:
        if row.size is None:
            return row
        if row.balance is None:
            if row.signed is None:
                return row
            waiting += row.signed
            continue
        change = row.balance - balance - waiting
        if abs(change) != row.size:
            return row
        if turned is not None and row.signed is not None and change != row.signed:
            turned.append(row)
        balance, waiting = row.balance, _ZERO
    return None


def _chain(rows, opening, closing, breaks, paper):
    """Prove one ledger's rows by its running balance; the rows in posting order, or None without balances."""
    known = [row for row in rows if row.balance is not None]
    if not known or len(known) < 2 and opening is None:
        return None
    readings = []
    for order in (rows, rows[::-1]):
        first = next(index for index, row in enumerate(order) if row.balance is not None)
        start, balance = (0, opening) if opening is not None else (first + 1, order[first].balance)
        failed = _step(order, start, balance)
        if failed is None and closing is not None and closing not in _ends(order):
            failed = order[-1]
        readings.append((order, start, balance, failed))
    fitting = [reading for reading in readings if reading[3] is None]
    if not fitting:
        if (order := _segments(readings, closing, breaks, paper)) is not None:
            return order
        order, start, balance, failed = readings[0] if _in_order(rows) or not _in_order(rows[::-1]) else readings[1]
        gap = next((gap for row, gap, _change in _breaks(order, start, balance)[0] if row is failed), None)
        raise _Mismatch(f"{failed.place}的金额与相邻余额对不上" + (f"，相差 {abs(gap):,.2f}" if gap else ""))
    timed = [reading for reading in fitting if _in_order(reading[0])]
    if not timed:
        raise _Mismatch("余额的先后顺序与交易时间相反")
    if len(rows) > 1 and len(timed) == 2 and any(
            _implied(timed[0]).get(row.index) != _implied(timed[1]).get(row.index) for row in rows):
        raise _Mismatch("只凭余额不能确定记账先后，方向无法核对")
    order, start, balance, _failed = timed[0]
    turned = []
    _step(order, start, balance, turned)
    if 2 * len(turned) >= sum(bool(row.signed) for row in order[start:]) and turned:
        raise _Mismatch(f"{turned[0].place}的收支方向与余额变化相反")
    for row in turned:
        row.turned = True
    last = max(index for index, row in enumerate(order) if row.balance is not None)
    if closing is not None and closing != order[last].balance:
        last = len(order) - 1  # The stated closing balance settles the rows after the last printed one.
    # Rows after the last balance close no equation.
    for row in order[start:last + 1]:
        row.proved = row.signed is not None
    return order


def _breaks(order, start, opening):
    """Walk every row in posting order: the breaks ``[(row, gap, change)]`` and the rows whose movement the balances close.

    A row that does not close starts again from its own balance. When the row after it closes
    without it, its balance alone is wrong and the walk goes on over it.
    """
    broken, closed = [], []
    balance, waiting, behind = opening, _ZERO, []
    skipped = None  # The walk as it stood above the last break, that row's movement included.
    for row in order[start:]:
        if row.balance is None:
            if row.signed is None:
                broken.append((row, None, None))
                balance = None
            else:
                waiting += row.signed
                behind.append(row)
            continue
        change = None if balance is None else row.balance - balance - waiting
        gap = None if change is None or row.signed is None else change - row.signed
        if gap == 0 or row.signed is None and change is not None and row.size is not None and abs(change) == row.size:
            closed += [*behind, row]
            skipped = None
        elif gap is not None and skipped is not None and row.balance - skipped - row.signed == 0:
            closed.append(row)
            skipped = None
        else:
            broken.append((row, gap, change))
            skipped = None if gap is None else balance + waiting + row.signed
        balance, waiting, behind = row.balance, _ZERO, []
    return broken, closed


def _segments(readings, closing, found_breaks, paper):
    """The posting order whose balances close in stretches between a few breaks, or None.

    The rows the balances close are proved. Which way the rows run must be beyond doubt: read
    the other way, sides turn over. ``paper`` gives each row's place in the whole table.
    """
    found = []
    for order, start, opening, _failed in readings:
        broken, closed = _breaks(order, start, opening)
        if broken and len(closed) >= 2 and len(broken) <= len(closed) and _in_order(order):
            found.append((order, broken, closed))
    if len(found) != 1:
        return None
    [(order, broken, closed)] = found
    if closing is not None and closing not in _ends(order):
        return None
    if (heading := _split_by_column(order, len(broken))) is not None:
        row, gap, change = broken[0]
        raise _Mismatch(f"{_Break(row, gap, change, 0, 0).text}，按「{heading}」列分开后余额能多接上几处，可能是不同的账户")
    moving = {row.index for row in closed}
    for row in closed:
        row.proved = row.signed is not None
    places = {row.index: place for place, row in enumerate(order)}
    for row, gap, change in broken:
        place = places[row.index]
        row.turned = bool(row.signed) and gap == -2 * row.signed
        # The rows since the last balance stand between: any of them may be where the ledger breaks.
        above = next((above for above in reversed(order[:place]) if above.balance is not None), order[0])
        beside = paper[above.index]
        after = next((below for below in order[place + 1:] if below.balance is not None), None)
        found_breaks.append(_Break(row, gap, change, *sorted((beside, paper[row.index])), after is not None and after.index in moving))
        if place == 1:
            _hold_alone(order, found_breaks[-1])
    return order


def _hold_alone(order, first):
    """Hold a single row above the first break when a column tells it apart from all below: it may be another account's."""
    row, others = order[0], order[1:]
    for column, (name, heading) in enumerate(row.names):
        values = {other.cells[column] or "" for other in others}
        if _of_ledger(name, heading, order, column) and len(values) == 1 and (row.cells[column] or "") not in values:
            row.held = f"{first.text}，{row.place}的「{heading}」又与其余各笔不同，可能是另一个账户"
            return


def _of_ledger(name, heading, rows, column):
    """Whether a column may tell one ledger from another: not a day, a place or the payment's own facts."""
    if name in _OWN_COLUMNS or re.search(r"日期?$|时间|月份|年[月度份]|网点|机构|柜员|地区|地点|渠道|终端|交易行|(?:交易|业务)(?:类型|种类|方式|名称|代?码)", heading or ""):
        return False
    texts = [text for row in rows if (text := row.cells[column])]
    return not texts or not all(re.fullmatch(r"(?:19|20)\d{2}[-/.年]?(?:0?[1-9]|1[0-2])(?:[-/.月]?\d{0,2}日?)?(?:\s.*)?", text) for text in texts)


def _split_by_column(order, breaks):
    """The heading of a column whose values sort the rows into ledgers that break less: accounts, not rows left out."""
    for column, (name, heading) in enumerate(order[0].names):
        if not _of_ledger(name, heading, order, column):
            continue
        groups = defaultdict(list)
        for row in order:
            groups[row.cells[column] or ""].append(row)
        if not 2 <= len(groups) <= len(order) // 2:
            continue
        left = 0
        for group in groups.values():
            first = next((index for index, row in enumerate(group) if row.balance is not None), None)
            left += 1 if first is None or len(group) < 2 else len(_breaks(group, first + 1, group[first].balance)[0])
            if left >= breaks:
                break
        else:
            return heading or ""
    return None


def _repeats(rows, columns, breaks):
    """Hold a row printed again: the same account, day, side, amount and balance, and no other clock time.

    Within one day two like payments may leave the same balance. Only a row of the same second, one
    right below the other with a balance that did not move, or one that comes back after another
    day or beyond a break of the balances, counts as printed again.
    """
    places = {row.index: place for place, row in enumerate(rows)}
    known = defaultdict(list)
    days, turns = None, 0  # How often the day changed so far, and at each row kept.
    turned = {}
    for row in rows:
        if not row.size or (stamp := _stamp(row)) is None:
            continue
        turns += days is not None and stamp.date() != days
        days, turned[row.index] = stamp.date(), turns
        key = stamp.date(), row.size, *(row.cells[column] for column in columns["stream"])
        for first in known[key]:
            if row.signed is not None and first.signed is not None and row.signed != first.signed:
                continue
            at_once = _stamp(first) == stamp and (stamp.hour or stamp.minute or stamp.second)
            beside = places[row.index] - places[first.index] == 1 and row.balance is not None and row.balance == first.balance
            if turned[first.index] == turns and not at_once and not beside and not any(
                    each.low < places[row.index] and each.high > places[first.index] for each in breaks):
                continue
            clocks = [(at.hour, at.minute) for at in (_stamp(first), stamp) if at.hour or at.minute or at.second]
            if (row.balance is None or first.balance is None or row.balance == first.balance) and len(set(clocks)) < 2:
                same = "时间和金额都相同，余额没有写全" if row.balance is None or first.balance is None else "时间、金额和余额都相同"
                row.held, row.proved = f"{row.place}与{first.place}的{same}，可能是重复打印", False
                break
        known[key].append(row)


def _settle_breaks(breaks, rows):
    """Let the row at a break count when its amount and side are written like rows the balances prove."""
    sides = defaultdict(set)
    for row in rows:
        if row.proved and row.signed and not row.held:
            sides[row.kind].add(row.signed > 0)
    for each in breaks:
        row = each.row
        if row.held:
            continue
        if each.firm and each.gap is not None and row.signed and row.spelled and sides.get(row.kind) == {row.signed > 0}:
            row.proved = True
        else:
            row.held, row.proved = f"{each.text}，余额不能证明本笔", False


def _ends(order):
    """The balances an order can close with: the last printed one, or it with the rows after it."""
    last = max(index for index, row in enumerate(order) if row.balance is not None)
    after = [row.signed for row in order[last + 1:]]
    ends = {order[last].balance} if not after or not any(after) and None not in after else set()
    if None not in after:
        ends.add(order[last].balance + sum(after, _ZERO))
    return ends


def _implied(reading):
    order, start, balance, _failed = reading
    sides = {}
    for row in order[start:]:
        if row.balance is not None:
            sides[row.index] = row.balance > balance
            balance = row.balance
    return sides


def _note_balance(note, columns):
    for column in columns["balance"]:
        if (value := number(note["cells"].get(column))) is not None:
            return value
    values = re.findall(r"[+\-]?(?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2}(?!\d)", note["text"])
    return number(values[0]) if len(values) == 1 else None


def _stated(note, columns):
    """What a subtotal or total states: money and counts of either side, or a plain sum."""
    text = re.sub(r"\s+", " ", note["text"])
    stated = {}
    for match in _COUNTED.finditer(text):
        stated["out_count" if re.match(_OUT, match[1]) else "in_count"] = int(match[2])
    for match in _SUMMED.finditer(text):
        if "." in match[2]:
            stated.setdefault("out" if re.match(_OUT, match[1]) else "in", abs(number(match[2])))
    for field, side in (("expense_amt", "out"), ("income_amt", "in")):
        for column in columns[field]:
            if (value := number(note["cells"].get(column))) is not None:
                stated.setdefault(side, value)
    for column in columns["amount"]:
        if "in" not in stated and "out" not in stated and (value := number(note["cells"].get(column))) is not None:
            stated["sum"] = value
    if (match := _ALL_COUNT.search(text)) and "in_count" not in stated and "out_count" not in stated:
        stated["count"] = int(match[1] or match[2])
    return stated


def _agrees(stated, rows):
    """Whether rows make a statement: True, False, or None when a row's side is unknown."""
    moving = [row for row in rows if row.size]
    if any(row.size is None for row in rows) or any(row.signed is None for row in moving) and not set(stated) <= {"count"}:
        return None
    came, went = [row.signed for row in moving if row.signed > 0], [-row.signed for row in moving if row.signed < 0]
    # A refund written as a negative amount stays in its own column's sum.
    split = [row for row in moving if row.kind and row.kind[1:] in ((True,), (False,))]
    column_in = sum((row.signed for row in split if (row.signed > 0) != row.kind[1]), _ZERO)
    column_out = sum((-row.signed for row in split if (row.signed < 0) != row.kind[1]), _ZERO)
    checks = {
        "in": lambda value: value in (sum(came, _ZERO), column_in if split else None),
        "out": lambda value: value in (sum(went, _ZERO), column_out if split else None),
        "in_count": lambda value: value == len(came), "out_count": lambda value: value == len(went),
        "count": lambda value: value in (len(rows), len(moving)),
        "sum": lambda value: value in (sum(came, _ZERO) - sum(went, _ZERO), sum(came, _ZERO) + sum(went, _ZERO)),
    }
    return all(checks[name](value) for name, value in stated.items())


def _totals(table, rows, columns, breaks):
    """Compare every subtotal and total; the rows covered by both sides' sums count as proved."""
    since = 0
    pages = defaultdict(list)
    for row in rows:
        pages[row.page].append(row)
    for note in table["notes"]:
        if note["kind"] not in ("page_total", "total"):
            continue
        stated = _stated(note, columns)
        if not stated:
            continue
        if note["kind"] == "page_total":
            scopes = [pages[note["page"]], rows[since:note["after"]]]
        elif note["after"] == 0:
            scopes = [rows]
        else:
            scopes = [rows[:note["after"]], rows[since:note["after"]], pages[note["page"]]]
        found = [(scope, _agrees(stated, scope)) for scope in scopes]
        fits = next((scope for scope, agrees in found if agrees), None)
        if fits is None:
            since = note["after"]
            if any(agrees is False for _scope, agrees in found) and not any(
                    _explained(stated, scope, rows, breaks) for scope, _agrees in found if scope):
                raise _Mismatch(f"第 {note['page']} 页的「{note['text'][:40]}」与已读出的各笔不相等")
            continue
        since = note["after"]
        sums = {"in", "out"} & set(stated)
        if len(sums) == 2 or sums and {"in_count", "out_count"} <= set(stated):
            for row in fits:
                row.proved = row.proved or row.signed is not None


def _explained(stated, scope, rows, breaks):
    """Whether the rows left out at the breaks of a scope are what its printed sums have more. It proves nothing."""
    places = {row.index: place for place, row in enumerate(rows)}
    first, last = places[scope[0].index], places[scope[-1].index]
    inside = [each for each in breaks if first <= each.low and each.high <= last]
    if len(inside) == 1 and inside[0].gap and {"in", "out"} <= set(stated) and all(row.signed is not None for row in scope):
        came = stated["in"] - sum((row.signed for row in scope if row.signed > 0), _ZERO)
        paid = stated["out"] + sum((row.signed for row in scope if row.signed < 0), _ZERO)
        if came > 0 and paid > 0:
            inside[0].more = f"，小计比已读出的各笔多收入 {came:,.2f}、支出 {paid:,.2f}"
    beside = [each for each in breaks if each not in inside and (each.high == first or each.low == last)]
    if {"in", "out"} <= set(stated) and all(row.signed is not None for row in scope) and all(
            each.gap is not None for each in (*inside, *beside)):
        missing = stated["in"] - stated["out"] - sum((row.signed for row in scope), _ZERO)
        within = sum((each.gap for each in inside), _ZERO)
        edges = [each.gap for each in beside]
        return bool(inside) and missing == within or bool(edges) and missing - within in (*edges, sum(edges, _ZERO))
    return bool(inside)


def _carried(table, rows, columns, breaks):
    """Check balances carried from page to page against the rows around them."""
    for note in table["notes"]:
        if note["kind"] not in ("carry_in", "carry_out"):
            continue
        value = _note_balance(note, columns)
        before = next((row for row in reversed(rows[:note["after"]]) if row.balance is not None), None)
        if value is not None and before is not None and before.balance != value and not any(
                each.low < note["after"] <= each.high for each in breaks):
            raise _Mismatch(f"第 {note['page']} 页的「{note['text'][:40]}」与上一笔余额不相等")


def _bare_signs(sides, plus, breaks):
    """The rows of one amount column without a flag whose sign and balance disagree.

    ``sides`` gives, for amounts without and with a minus, the rows the balances read as paid and as received.
    """
    (paid, received), (minus_paid, minus_received) = sides[False], sides[True]
    if plus:
        # + and - say the side. Only a ledger that writes both the other way throughout may mean it so.
        return [] if paid and minus_received and not (received or minus_paid or breaks) else paid + minus_received
    # While every balance closes, only a few can be wrong: many say that a plain amount tells no side here.
    few = len(paid) < 3 or len(paid) <= len(minus_paid) or 5 * len(paid) <= len(received)
    if minus_received and 0 < len(minus_paid) <= len(minus_received):
        return minus_received + minus_paid + (paid if few or breaks else [])
    if minus_paid:
        # A minus goes out, so a plain amount comes in, unless this column writes most payments plainly.
        if few or breaks and (len(paid) <= len(received) or not received):
            return minus_received + paid
        return minus_received + (received if len(received) == 1 or 5 * len(received) <= len(paid) else [])
    if minus_received:
        few, many = sorted((paid, received), key=len)
        odd = few if len(few) < len(many) and (len(few) == 1 or 5 * len(few) <= len(many)) else []
        if len(minus_received) <= len(received) or breaks and len(minus_received) == 1:
            # The minus is doubted, and with it the few plain amounts read as paid.
            return minus_received + (paid if len(paid) < 3 or 5 * len(paid) <= len(received) else odd)
        return odd
    return []


def _signs(rows, columns, breaks):
    """Hold a row whose written sign or flag means one side elsewhere and the other by its balance.

    A workbook's row may be read by its balance. On a page a line that was not read, or is not there,
    leaves the same trace: -20.00 gone from above +10.00 looks like 10.00 paid. The whole table waits
    when no side has more rows to say what the sign means.
    """
    sides = defaultdict(lambda: ([], []))
    for row in rows:
        if row.flow is not None and row.signed and row.kind and not row.held and not row.turned:
            sides[row.kind][row.signed > 0].append(row)
    against = [row for row in rows if row.turned and not row.held]
    if not sides and not against:
        return
    amounts = columns["amount"] if not columns["income_amt"] + columns["expense_amt"] else ()
    plus = any(re.search(r"^[¥￥]?[+＋]|[+＋]$", re.sub(r"\s", "", row.cells[column] or "")) for row in rows for column in amounts)
    bare = {kind for kind in sides if amounts and not any(kind[2])}
    against += _bare_signs({negative: tuple([row for kind in bare if kind[1] == negative for row in sides[kind][side]]
                                            for side in (False, True)) for negative in (False, True)}, plus, breaks)
    for kind in sides.keys() - bare:
        few, many = sorted(sides[kind], key=len)
        if few and (len(kind) > 2 or len(sides) > 1 and (len(few) == 1 or 5 * len(few) <= len(many))):
            if len(few) == len(many):
                raise _Mismatch(f"{few[0].place}写的正负或借贷与余额变化相反，可能有流水没有读到")
            against += few
    # A positive and a negative amount under one flag, or in one column of a side, cannot go one way.
    flags = defaultdict(lambda: ([], []))
    for kind, groups in sides.items():
        if len(kind) == 2 or any(kind[2]):
            flags[kind[0], kind[2:]][kind[1]].extend(max(groups, key=len))
    for positive, minus_rows in flags.values():
        if positive and minus_rows and (positive[0].signed > 0) == (minus_rows[0].signed > 0):
            few, many = sorted((positive, minus_rows), key=len)
            if len(few) == len(many):
                raise _Mismatch(f"{few[0].place}写的正负与余额变化相反，可能有流水没有读到")
            against += few
    places = {row.index: place for place, row in enumerate(rows)}
    for row in against:
        place = places[row.index]
        breaks += [_Break(row, _ZERO, None, place - 1, place), _Break(row, _ZERO, None, place, place + 1)]
    if against:
        _repeats(rows, columns, breaks)
    for row in against:
        if not row.held:
            row.held = f"{row.place}写的正负或借贷与余额变化相反，相差 {2 * row.size:,.2f}，相邻处可能缺少流水"
        row.proved = False


def _spelling(rows, columns):
    """Mark amounts and balances written unlike the others of their column: 1,23.45, 108.7."""
    for column in {*columns["amount"], *columns["income_amt"], *columns["expense_amt"], *columns["balance"]}:
        texts = {row.index: re.sub(r"\s", "", unicodedata.normalize("NFKC", row.cells[column])) for row in rows if row.cells[column]}
        decimals = [len(text.partition(".")[2].rstrip("+-CRDcrd")) for text in texts.values()]
        usual = max(set(decimals), key=decimals.count) if decimals else 0
        for row in rows:
            text = texts.get(row.index)
            if text and (not re.fullmatch(r"[+\-¥]*(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[+\-]|CR|DR)?", text, re.I)
                         or len(text.partition(".")[2].rstrip("+-CRDcrd")) != usual):
                row.spelled = False


def _check(table, rows):
    """Prove one table's rows and return the breaks of its balances; raises when the page contradicts them."""
    columns, breaks = _columns(table), []
    for row in rows:
        _movement(row, columns)
        if len(columns["balance"]) == 1:
            row.balance = number(row.cells[columns["balance"][0]])
            if row.balance is None and row.cells[columns["balance"][0]] not in (None, ""):
                raise _Mismatch(f"{row.place}的余额无法读清")
        if row.flow is not None:
            side, planned = _side(row.flow), row.flow["amount"]
            if row.size is None or not row.size:
                raise _Mismatch(f"{row.place}的金额与原格不一致")
            if side is not None:
                if row.signed is not None and (row.signed > 0) != (side > 0):
                    raise _Mismatch(f"{row.place}的收支方向与原列不一致")
                row.signed = side * row.size
            row.record["_factor"] = planned / row.size
        elif row.record is None or row.record["disposition"] not in ("unresolved", "accepted"):
            # A row left out for a reason of its own must not have moved the balance.
            if row.size is None and any(cell not in (None, "") for column in ("amount", "income_amt", "expense_amt")
                                        for cell in [row.cells[index] for index in columns[column]]):
                raise _Mismatch(f"{row.place}未作为交易处理，但写有无法读清的金额")
            row.size, row.signed = _ZERO, _ZERO
    factors = {row.record.pop("_factor") for row in rows if row.flow is not None}
    if len(factors) > 1:
        raise _Mismatch("各笔金额按不同单位换算")
    streams = defaultdict(list)
    for row in rows:
        streams[tuple(row.cells[column] for column in columns["stream"])].append(row)
    alone = len(streams) == 1
    opening = closing = None
    if alone:
        # A stated opening or first carried balance starts the ledger, a closing one ends it.
        starts = {value for note in table["notes"] if note["kind"] == "opening" or note["kind"] == "carry_in" and note["after"] == 0
                  if (value := _note_balance(note, columns)) is not None}
        ends = {value for note in table["notes"] if note["kind"] == "closing" if (value := _note_balance(note, columns)) is not None}
        if len(starts) > 1 or len(ends) > 1:
            raise _Mismatch("写有多个不同的期初或期末余额")
        opening, closing = next(iter(starts), None), next(iter(ends), None)
    chained, paper = {}, {row.index: place for place, row in enumerate(rows)}
    if len(columns["balance"]) == 1:
        for key, members in streams.items():
            chained[key] = _chain(members, opening, closing, breaks, paper)
        if alone and next(iter(chained.values())) is not None:
            order = next(iter(chained.values()))
            if order[0] is rows[0]:
                _carried(table, rows, columns, breaks)
    # A balance to start from, once more among the rows, starts a ledger as well.
    switches = [*table["switches"], *(note["after"] for note in table["notes"] if note["kind"] == "opening" and note["after"])]
    if any(each.low < switch <= each.high for each in breaks for switch in switches):
        raise _Mismatch(f"{breaks[0].text}，该处可能换了账户或币种")
    if breaks:
        _spelling(rows, columns)
    _repeats(rows, columns, breaks)
    shown = list(breaks)
    _signs(rows, columns, breaks)
    _settle_breaks(shown, rows)
    _totals(table, rows, columns, breaks)
    # The first row of a chain has no balance above it. It stands when its amount
    # is written exactly like rows the chain proved. Where a column without
    # flags has a plain amount paid or a minus received, its signs tell no side, and nothing speaks for this one's.
    # A row held for that says the same, unless every amount is written with + or - and so states its side.
    kinds = {row.kind: row.signed > 0 for row in rows if row.proved and row.signed}
    stated = all(re.search(r"^[¥￥]?[+＋\-－−]|[+＋\-－−]$", re.sub(r"\s", "", row.cells[column] or "+"))
                 for row in rows if row.flow is not None for column in columns["amount"])
    turned = any(row.signed and (row.proved or row.held and not stated) and len(row.kind) > 2 and not any(row.kind[2])
                 and (row.turned or (row.signed > 0) == row.kind[1]) for row in rows)
    for key, order in chained.items():
        if order is None or sum(row.proved for row in order) < 2:
            continue
        row = order[0]
        if not row.proved and row.balance is not None and row.signed and kinds.get(row.kind) == (row.signed > 0) and (
                len(row.kind) == 2 or any(row.kind[2]) or not turned):
            row.proved = True
    return shown


def _tell(missing, held):
    """Name every break of the balances on its own row and, when that row is no payment, on a counted one beside it."""
    for each, rows in missing:
        row, said = each.row, f"{each.text}{each.more}，原件此处可能缺少流水或余额有误"
        if row.flow is not None and row.record["record_no"] not in held:
            _add_reason(row.record, f"{said}，本笔按原件写明的金额和方向计入。")
        elif row.flow is not None:
            number = row.record["record_no"]
            held[number] += "" if "相差" in held[number] else f"；{said}"
        else:
            if row.record is not None:
                _add_reason(row.record, f"{said}。")
            if row.record is None or row.record["disposition"] != "unresolved":
                counted = [other for other in rows if other.flow is not None and other.record["record_no"] not in held]
                if counted:
                    place = next(index for index, other in enumerate(rows) if other is row)
                    places = {other.index: index for index, other in enumerate(rows)}
                    beside = min(counted, key=lambda other: abs(places[other.index] - place))
                    _add_reason(beside.record, f"{said}。")


def _add_reason(record, text):
    details = record["details"]
    details["reason"] = f"{details.get('reason', '')} {text}".strip()


def _hold(plan, held):
    """Return accepted rows to unresolved, each with its reason."""
    if not held:
        return
    for record in plan["records"]:
        if (reason := held.get(record["record_no"])) is not None:
            record.update(disposition="unresolved", reason_code=REASON)
            record["details"].pop("flow_sha256", None)
            record["details"].update(financial_effect="undetermined", validation_issues=REASON, reason=reason)
    plan["rows"] = [row for row in plan["rows"] if row["_source_row"] not in held]
    from . import table_import
    table_import.refresh_stats(plan)


def _plain(account):
    return re.sub(r"[^0-9A-Za-z]", "", account).upper()


def _ranges(numbers):
    """1, 5, 6, 7 as 1、5-7."""
    spans = []
    for number in numbers:
        if spans and spans[-1][1] == number - 1:
            spans[-1][1] = number
        else:
            spans.append([number, number])
    return "、".join(str(first) if first == last else f"{first}-{last}" for first, last in spans)


def settle(plan, result):
    """Mark where each row stands in the PDF, and hold what the PDF does not prove."""
    if result["bare"] and plan["documents"]:
        plan["documents"][0][BARE] = _ranges(result["bare"])
    flows = {row["_source_row"]: row for row in plan["rows"]}
    places = {(record["member_path"], int(record["source_row"])): record for record in plan["records"]}
    held, whole, tables, missing = {}, list(result["holds"]), [], []
    for position, table in enumerate(result["tables"], 1):
        path, rows = f"worksheets/{position:04d}", []
        names = list(zip(table["fields"], table["rows"][table["header"]]))
        for index, origin in enumerate(table["origins"]):
            record = places.get((path, index + 1))
            if origin is None:
                continue
            if record is not None:
                record["details"].update(document_page=str(origin[0]), document_line=str(origin[1]))
            rows.append(_Row(index, *origin, names, table["rows"][index], record, flows.get(record["record_no"]) if record else None))
        whole += [reason for reason in table["holds"] if reason not in whole]
        tables.append((table, rows))
    for table, rows in tables:
        planned = [row for row in rows if row.flow is not None]
        own = {_plain(account) for row in planned if (account := row.flow.get("self_account"))}
        if not {"self_account", "self_card"} & set(table["fields"]):
            stated = {_plain(account) for account in table["accounts"]}
            # Without a label known here, a number the ordinary reading cut at a blank still goes on behind it.
            runs = {_plain(run) for cells in table["rows"][:table["header"]] for cell in cells if cell
                    for run in re.findall(r"[A-Za-z]{0,6}[\d*][\d* -]*", cell)}
            if stated and not own <= stated or not stated and any(run != account and run.startswith(account) for run in runs for account in own):
                whole.append("读出的本方账号与表头上方写明的账号不一致")
                continue
        if table["currency"] and "currency" not in table["fields"] and any(row.flow.get("currency") == "CNY" for row in planned):
            whole.append(f"表头上方写明的币种是{table['currency']}，不能按人民币计")
            continue
        try:
            if planned:
                breaks = _check(table, rows)
                missing += [(each, rows) for each in breaks if each.gap or each.change is not None]
        except _Mismatch as error:
            whole.append(str(error))
            continue
        proved = any(row.proved for row in rows)
        for row in planned:
            if (doubt := table["doubts"].get(row.index)) is not None:
                held[row.record["record_no"]] = f"{row.place}：{doubt}，请对照原件核对"
            elif not proved:
                held[row.record["record_no"]] = "PDF 没有可核对的余额接续、小计或合计，请对照原件核对后办理"
            elif row.held:
                held[row.record["record_no"]] = f"{row.held}，请对照原件核对"
            elif not row.proved:
                held[row.record["record_no"]] = f"{row.place}没有余额或合计可以佐证，请对照原件核对"
    if whole:
        reason = "PDF 整份待核：" + "；".join(whole[:3])[:400]
        held = {row.record["record_no"]: reason for _table, rows in tables for row in rows if row.flow is not None}
    else:
        _tell(missing, held)
    _hold(plan, held)
