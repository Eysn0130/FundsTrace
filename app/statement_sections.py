"""Locate a following table that cannot safely inherit the old mapping.

Ordinary registered statements only. A known replacement heading still goes
through the regular column reader. This module never guesses new bindings.
"""
from collections import deque
from decimal import Decimal
import re
import unicodedata

from . import table_import as cells


_UNITS = re.compile(r"(?:万元|千元|百万元|美元|港元|港币|欧元|英镑|日元|[万千]?人民币|[万千]?元|分|CNY|USD|HKD|EUR|JPY)", re.I)
_QUALIFIED = re.compile(r"[(\[]\s*" + _UNITS.pattern + r"\s*[)\]]", re.I)
_LOCAL_AMOUNT = re.compile(r"(?:交易|借方|贷方)?(?:收入|支出|发生额|余额|金额|合计|小计)(?:金额)?\s*"
                            + _QUALIFIED.pattern, re.I)
_NOTE = re.compile(r"^(?:备注|说明|注[:：]|第\s*[0-9一二三四五六七八九十]+\s*页|打印时间|制表[人:]|经办人|复核人"
                   r"|本页共|页脚|温馨提示|以上数据|操作员|柜员|Prepared by|Checked by|已核对)", re.I)
_BASE = re.compile(r"(?:单位[:：]?)?(?:人民币)?元")
_SUM_CURRENCY = re.compile(r"^(?:本页|当日|本日|本月)?(?:合计|小计|总计|累计)\s*(USD|HKD|EUR|JPY|美元|欧元|港元|日元)$", re.I)


def _amount(row, column):
    value = cells._money(cells._value(row, column), column)[0]
    if value is None or not value.is_finite():
        return
    # Use exact cents even if a caller has reduced Decimal's precision.
    n, d = value.as_integer_ratio()
    if (n * 100) % d == 0:
        return (n * 100) // d


def _follows(moves, balances):
    if any(x is None for x in (*moves, *balances)):
        return False
    steps = list(zip(balances, balances[1:]))
    return (any(moves) and len(steps) >= 2 and
            (all(b - a == change for (a, b), change in zip(steps, moves[1:]))
             or all(a - b == change for (a, b), change in zip(steps, moves))))


def _moves(values, sides):
    return [None if value is None or not side else abs(value) * (1 if side == "in" else -1)
            for value, side in zip(values, sides)]


def _word_line(row, core):
    """'units' or a row of unknown headings starts an unproved section.
    Mere pagination, remarks, or an ordinary erroneous cell do not.
    """
    texts = [unicodedata.normalize("NFKC", cells._text(x)).strip() for x in row]
    written = [s for s in texts if s]
    if not written:
        return
    for s in written:
        base = s.strip("()[]【】").strip()
        if (_UNITS.fullmatch(base) and not _BASE.fullmatch(base)
                or any(not _BASE.fullmatch(x[1:-1].strip()) for x in _QUALIFIED.findall(s))
                or re.search(r"/(?:万元|千元|美元|港元|欧元)$", s)):
            return "unit"
    if (len(written) < max(3, (len(texts)+1)//2) or _NOTE.match(written[0])
            or all(cells._no_entry(s) or s in {"无", "续", "(续)", "已核对"} for s in written)
            or sum(i < len(texts) and bool(texts[i]) for i in core) < 2):
        return
    if any(s in {"续", "续前"} for s in written) and not any(texts[:2]):
        return
    if written == [str(i) for i in range(1, len(written)+1)]:
        return "ordinal"
    if (all(len(s) <= 96 for s in written)
            and sum(bool(re.search(r"[^\W\d_]", s)) for s in written) >= max(3, (len(written)+1) // 2)
            and not any(re.search(r"\d{5}|\d+[.]\d+", s) for s in written)):
        return "heading"


def local_amount_heading(row):
    # A new column heading states a currency of its own. A separate
    # sheet-wide declaration or an unidentified currency still applies.
    written = [unicodedata.normalize("NFKC", text).strip() for cell in row if (text := cells._text(cell))]
    if len(written) == 1:
        return _LOCAL_AMOUNT.fullmatch(written[0]) is not None
    return any(re.fullmatch(r"[甲乙丙丁戊己庚辛壬癸A-Z]" + _QUALIFIED.pattern, s) for s in written)


def total_currency(row):
    """A footer can print its unit as one token, for example 合计USD."""
    for value in row or ():
        label = _SUM_CURRENCY.fullmatch(cells._text(value))
        if label:
            return label[1]


def _text(row, item):
    return cells._text(cells._value(row, item)) if item else ""


# A payment described in an unassigned column is not a second posting
# under the first table's headings. Cite its physical cells for review.
_DUPLICATE = re.compile(r"(?:[2-9]|\([2-9乙丙二三BC]\))$", re.I)
_DESCRIBED = re.compile(r"时间|日期|[账帐]号|户名|发生额|金额|[笔数率]|地址|说明|标志|名称|用途|摘要|备注"
                        r"|费|卡号|币种|余额|支付|网点|柜员|终端|编号|银行|证件|设备|机构|流水|账号|[a-z]{3}", re.I)
_IN_WORDS = re.compile(
    r"(?:[收支付转存借贷还取给][^\d]{0,3}\d+(?![\d年月日号笔次])|(?<!\d)\d+\.\d{1,2}(?!\d)"
    r"|\d\s*(?:万|千|元|圆|角|块|港币|美元|欧元)|(?:[¥￥$€£]|RMB|CNY|USD|EUR|HKD|JPY|人民币)\s*[-+]?\d"
    r"|[壹贰叁肆伍陆柒捌玖拾佰仟零一二三四五六七八九十百千万亿]\s*(?:美|港|欧|日)?[元圆块])", re.I)
_FIGURE = re.compile(r"[+-]?(?:[1-9][0-9,]{0,11}|0)(?:\.\d{1,2})?")


def _beside_columns(headers, candidates):
    bound = {item.get("index") for items in candidates.values() for item in items}
    free = [i for i in range(len(headers)) if i not in bound]
    if not free:
        return ()
    bands = []
    for pos in free:
        if not bands or bands[-1][-1]+1 != pos:
            bands.append([])
        bands[-1].append(pos)
    searches = []
    for band in bands:
        labels = [unicodedata.normalize("NFKC", cells._text(headers[i])).strip() for i in band]
        repeated = sum(bool(_DUPLICATE.search(s)) for s in labels) * 2 > len(labels)
        unknown = [i for i, label in zip(band, labels) if not _DESCRIBED.search(label) or repeated]
        detached = not labels[0] or not labels[-1]
        if unknown:
            searches.append((tuple(band), frozenset(unknown), detached or len(unknown)*2 >= len(band)))
    return tuple(searches)


def beside(row, bands):
    found = []
    for band, unknown, check_pair in bands:
        present = [(i, cells._text(row[i])) for i in band if i < len(row) and cells._cell_present(row[i])]
        if not present:
            continue
        stated = any(i in unknown and any(map(str.isalpha, s)) and _IN_WORDS.search(s) for i, s in present)
        if not stated and check_pair and len(present) >= 2:
            clocks = {i for i, s in present if sum(map(str.isdigit, s)) >= 6 and cells._time(s) is not None}
            stated = clocks and any(i not in clocks and _FIGURE.fullmatch(s)
                                    and (i in unknown or "." in s) for i, s in present)
        if stated:
            found.extend(i+1 for i, _ in present)
    return found


class Layout:
    """A small look-ahead keeps the guard independent of a retained copy
    of the rows. Archive readers can discard each row as usual.
    """
    def __init__(self, candidates, headers, top):
        self.headers, self.top = headers, top
        self.near = deque(maxlen=7)
        self.bands = _beside_columns(headers, candidates)
        self.fields = candidates
        self.clocks = candidates.get("trade_time", ())
        self.money = candidates.get("amount", ())
        self.totals = candidates.get("balance", ())
        self.own = (candidates.get("self_account") or candidates.get("self_card") or [None])[0]
        self.peer = (candidates.get("counter_account") or candidates.get("counter_card") or [None])[0]
        self.core = {i["index"] for field in ("amount", "trade_time", "income_amt", "expense_amt",
                                               "self_account", "counter_account", "balance", "direction")
                     for i in candidates.get(field, ()) if i.get("index") is not None}
        self.names = [(candidates.get(k) or [None])[0] for k in ("self_name", "counter_name")]
        self.incoming, self.outgoing = candidates.get("income_amt", ()), candidates.get("expense_amt", ())
        self.split = not self.money and len(self.incoming) == len(self.outgoing) == 1
        self.comparable = (len(self.totals) == 1 and (self.split or len(self.money) == 1)
                           and all(item.get("index") != self.totals[0].get("index")
                                   and item.get("factor", 1) == self.totals[0].get("factor", 1)
                                   for item in (*self.money, *self.incoming, *self.outgoing)))

    def partial_header(self, row):
        if not self.near or len(row) != len(self.headers):
            return False
        shown = [i for i, value in enumerate(row) if cells._cell_present(value)]
        return (3 <= len(shown) < len(row) and len(self.core.intersection(shown)) >= 2
                and all(cells._norm(row[i]) == cells._norm(self.headers[i]) for i in shown)
                and any(i not in shown and cells._cell_present(v) for i, v in enumerate(self.headers)))

    def remember(self, number, entry):
        # Only the known cells already retained by the parser. Unknown
        # labels, invalid times and footers do not replace a posting here.
        if self._dated(entry):
            self.near.append((number, entry))

    def _move(self, row):
        if self.split:
            inc, out = _amount(row, self.incoming[0]), _amount(row, self.outgoing[0])
            if bool(inc) == bool(out):
                return None if inc or out or inc is out is None else 0
            return abs(inc) if inc else -abs(out)
        n = _amount(row, self.money[0])
        if n is not None:
            return abs(n)

    def _name_shift(self, row):
        if not any(self.names) or len(self.near) < 2:
            return False
        for name, number in zip(self.names, (self.own, self.peer)):
            if not name:
                continue
            title = _text(row, name)
            if title and not cells._money_cell(title):
                continue
            for item in (number, *self.totals):
                if not item or not (value := _text(row, item)) or cells._money_cell(value):
                    continue
                if not title and item is number:
                    continue
                if all(cells._money_cell(_text(prior, item)) and _text(prior, name)
                       and not cells._money_cell(_text(prior, name)) for _, prior in list(self.near)[-2:]):
                    return True
        return False

    def _dated(self, row):
        return any(cells._time(cells._value(row, clock)) is not None for clock in self.clocks)

    def _sample(self, rows, number, included, kind):
        for pos in range(number, min(len(rows), number + 8)):
            if included is not None and pos + 1 not in included:
                break
            following = rows[pos]
            if not following or not any(map(cells._cell_present, following)):
                if kind:
                    continue
                break
            if self._dated(following):
                yield following
                kind = None
            elif not (kind in ("heading", "unit") and _word_line(following, self.core) in ("ordinal", "unit")):
                break

    def _figures(self, rows):
        return [self._move(r) for r in rows], [_amount(r, self.totals[0]) for r in rows]

    @staticmethod
    def _running(amounts, balances):
        if any(x is None for x in (*amounts, *balances)):
            return False
        steps = [abs(b - a) for a, b in zip(balances, balances[1:])]
        return (len(steps) >= 2 and any(steps)
                and (steps == list(map(abs, amounts[1:])) or steps == list(map(abs, amounts[:-1]))))

    @staticmethod
    def _sense(movements, balances):
        # A debt account moves in the opposite sense. Trust a *change*
        # of convention, never the sign of an isolated balance.
        normal = _follows(movements, balances)
        debt = _follows([None if v is None else -v for v in movements], balances)
        return int(normal) - int(debt)

    def _instead(self, sample, amounts, balances):
        # Do not confuse a shortened export with another amount column.
        if len(sample) < 6 or None in balances or None in amounts:
            return False
        if self._running(amounts, balances):
            return False
        mapped = self.core
        figures = []
        for row in sample:
            figures.append({abs(n) for j, value in enumerate(row) if j not in mapped
                            and cells._money_cell(value) and (n := _amount(row, {"index": j, "factor": Decimal(1)}))})
        return sum(abs(b-a) in figures[i] | figures[i+1] for i, (a, b) in enumerate(
            zip(balances, balances[1:])) if a != b and abs(b-a) not in (abs(amounts[i]), abs(amounts[i+1]))) >= 4

    def starts(self, rows, number, row, included):
        if not self.clocks or number <= self.top:
            return False
        timed = self._dated(row)
        kind = None if timed else _word_line(row, self.core)
        if not timed and not kind:
            return False
        if not self.near and not kind:
            return False
        if kind in ("heading", "unit") and (kind == "unit" or self.near or number > self.top+1):
            return next(self._sample(rows, number, included, kind), None) is not None
        if timed and self._name_shift(row):
            return True
        if not self.comparable:
            return False

        last, before = self.near[-1] if self.near else (0, None)
        gap = number > last + 1
        previous = _text(before, self.own) if last else ""
        continuous = False
        if timed:
            if len(self.near) < 2:
                return False
            a, b = _amount(before, self.totals[0]), _amount(row, self.totals[0])
            if a is None or b is None:
                return False
            movement = self._move(row)
            old = self._move(before)
            if movement is None or old is None:
                return False
            continuous = abs(b-a) in (abs(movement), abs(old))
            if continuous:
                if not self.split:
                    return False
                sense = self._sense(*self._figures([v for _, v in list(self.near)[-4:]]))
                if not sense or b-a in (sense * movement, -sense * old):
                    return False
        sample = [row] if timed else []
        for following in self._sample(rows, number, included, kind):
            sample.append(following)
            if len(sample) == 6:
                break
        indices = kind == "ordinal"
        if len(sample) < 3 or len({cells._written_currency(r, self.fields) for r in sample}) != 1:
            return indices and bool(sample)
        amounts, balances = self._figures(sample)
        own = {_text(r, self.own) for r in sample}
        other = {_text(r, self.peer) for r in sample}
        steady = len(own) == 1 and "" not in own
        fixed = len(other) == 1 and "" not in other
        if indices and last and previous in own and steady:
            carried = _amount(before, self.totals[0])
            if all(v is None for v in balances) and carried is None:
                return False
            if amounts[0] is not None and balances[0] is not None and carried is not None:
                continuous = abs(balances[0] - carried) == abs(amounts[0])
                if continuous and not any(amounts) and all(v == carried for v in balances):
                    return False
        if None in balances or None in amounts:
            return indices
        start = 4 if len(sample) >= 4 else 3
        normal = self._running(amounts[:start], balances[:start])
        swapped = self._running(balances[:start], amounts[:start])
        if normal and swapped and not self.split:
            # A balance alternating with zero can make *both* absolute
            # differences appear right. Retain direction and row order.
            sides = [cells._sum_category(r, self.fields, "amount") for r in sample[:start]]
            follows = _follows(_moves(amounts[:start], sides), balances[:start])
            exchanged = _follows(_moves(balances[:start], sides), amounts[:start])
            if follows != exchanged:
                normal, swapped = follows, exchanged
        if normal and not swapped and indices and steady:
            return fixed and not continuous or previous not in own and len(other - {""}) < 2
        if indices:
            return True
        if not last:
            return swapped and not normal
        earlier = [v for _, v in list(self.near)[-4:]]
        prior = self._figures(earlier)
        coherent = self._running(*prior)
        if not normal and swapped and (coherent or gap):
            return True
        if normal and self.split and coherent:
            sense = self._sense(*prior)
            if sense and self._sense(amounts[:start], balances[:start]) == -sense:
                return True
        varied = len({_text(r, self.peer) for r in earlier} - {""}) >= 2
        if (normal and fixed and varied and not continuous and previous
                and (gap and steady and previous in own or len(own) >= 3 and "" not in own
                     and all(_text(r, self.own) == previous for r in earlier))):
            return True
        return coherent and not normal and self._instead(sample, amounts, balances)
