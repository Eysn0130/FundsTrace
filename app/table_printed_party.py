"""The other party a table prints elsewhere than in a column of its own (v25).

A payment company stands in the party's column and the real party in a further one; the payer has one column and the
payee another, one of them filled; name and number stand on the line below the payment, or in its text behind their
labels. Each is read only where the whole table bears it out. Otherwise the column is named as unread: a printed party
is never lost without a word, and never guessed. No amount, direction or count of rows depends on anything here.
"""
from collections import Counter
from decimal import Decimal
import re
import unicodedata

from . import table_unseen_headings


BASIS = "printed_party"
_NAME = r"(?:名称|全称|简称|户名|姓名|名)?"
_REAL = re.compile(rf"(?:交易)?(?:实际|真实|最终)(?:交易)?(?P<who>收付款?(?:方|人|单位)|(?:交易)?对(?:方|手方?)|(?P<payee>收款(?:方|人|单位)|收款)|(?P<payer>付款(?:方|人|单位)|付款))(?:账户|单位)?{_NAME}")
_REAL_NUMBER = re.compile(r"(?P<stem>(?:交易)?(?:实际|真实|最终).*?)(?:的)?(?:账号|账户|卡号|账户号|账卡号)")
_MERCHANT = re.compile(rf"(?:交易|消费|收单|特约|实际|真实|入网)?(?P<deep>二级|子)?(?:商户|商家|店铺|门店){_NAME}|(?:sub)?merchant(?:s)?(?:name)?", re.I)
_WHO = r"(?:人|方|单位|者)?(?:户名|名称|姓名|单位名称)?"
_PAYER = re.compile(rf"(?:缴存|缴款|交款|存入|存款|付款|汇款|打款|转出|来款|支付){_WHO}")
_PAYEE = re.compile(rf"(?:收款受益|受益|收款|支取|取款|领款|提取|转入){_WHO}")
_SOMEONE = re.compile(r"人|方|单位|者|户名|名称|姓名")
# Who moves money for others: licensed payment companies by the names they are printed under, and clearing accounts.
CLEARER = re.compile(
    r"支付宝|财付通|微信支付|网银在线|云闪付|银联|网联|备付金|待清算|拉卡拉|快钱|汇付天下|易付宝|钱袋宝|随行付|壹钱包|盛付通|国付宝|合利宝|瑞银信|海科融通|"
    r"联动优势|首信易|宝付网络|连连银通|富友支付|易宝支付|通联支付|杉德支付|平安付|(?:支付|清算)(?:网络|科技|技术|服务|信息|数据|平台|中心|集团|股份|有限|公司|账户|专户|资金|款项?$|户)|"
    r"(?:京东|美团|抖音|翼|和包|连连|新生|易生|嘉联|先锋|度小满|银盛|合众易宝|开联通)支付|alipay|tenpay|paypal|we(?:chat|ixin)\s*pay|unionpay|nets\s*union", re.I)
_LABEL = re.compile(r"(?:^|(?<=[\s,;|/。\]】)]))([一-鿿][一-鿿A-Za-z]{0,11}|[A-Za-z][A-Za-z /]{0,15})\s*:")
_SPEAKS = re.compile(r"(?:对方|对手|收款|付款|payer|payee|counterparty)[^:：]{0,12}[:：]", re.I)
_PARTY_NAME = re.compile(r"(?:交易)?(?:对方|对手方?)(?:单位|账户|客户)?(?:户名|名称|姓名|名)?|(?:payer|payee|counterparty)(?: ?name)?|(?P<payee>收款(?:人|方|单位)(?:户名|名称|姓名)?)|(?P<payer>付款(?:人|方|单位)(?:户名|名称|姓名)?)", re.I)
_ITS_NUMBER = re.compile(r"(?:(?:交易)?(?:对方|对手方?)|收款(?:人|方|单位)|付款(?:人|方|单位))?(?:账户|客户)?(?:账号|卡号|账卡号)|a/?c(?: ?no)?|account(?: ?no)?", re.I)
_BANKS_OWN = re.compile(r"结息|利息|计息|手续费|工本费|年费|管理费|短信|服务费|扣税|利息税")
_REFUND = re.compile(r"退[款货貨费費]|refund|return", re.I)
_COLLECTS = re.compile(r"收款|收单|收單|结算|結算|到账|入账|提现|二维码|扫码|营业款|销售|collect|settle|payout", re.I)
_COMPANY_END = re.compile(r"(?:公司|厂|店|中心|集团|商行|合作社|学校|医院|事务所|经营部|超市|ltd\.?|limited|inc\.?|llc)$", re.I)
_PARTY_FIELDS = ("counter_name", "payer_name", "payee_name")
_NUMBER_FIELDS = ("counter_account", "counter_card", "payer_account", "payee_account", "payer_card", "payee_card")


class Reading:
    """What one table prints of its other parties: ``rows`` {line: {"name", "number": (column, text), "company"}},
    ``parts`` {line below: its payment}, ``unread`` {column: heading}, ``used`` columns, ``aside`` {line: what it prints that was
    not read as its party}: said on the payment itself, because the list of a table's columns stays with its import."""

    def __init__(self):
        self.rows, self.parts, self.unread, self.used, self.aside = {}, {}, {}, set(), {}

    def candidates(self, line, candidates):
        """The candidates of one row with the party printed for it, and what is to be said of the row, or None."""
        if not (told := self.rows.get(line)):
            return candidates, self.aside.get(line)
        changed = {field: list(candidates.get(field, ())) for field in ("counter_name", "counter_account", "counter_card")}
        changed["counter_name"] = [_item(*told["name"])]
        if "company" in told or "number" in told:
            changed["counter_account"], changed["counter_card"] = [_item(*told["number"])] if "number" in told else [], []
        return {**candidates, **{field: items for field, items in changed.items() if items or field in candidates}}, told.get("company") or self.aside.get(line)


def _item(column, text):
    return {"index": column, "source_component": text, "factor": Decimal(1), "unit": "元/默认基础单位", "signed": False, "unit_currency": "",
            "identity_kind": "account", "basis": BASIS}


def clearer(text):
    """Whether a name is plainly a payment company's or a clearing account's."""
    return bool(CLEARER.search(unicodedata.normalize("NFKC", text)))


class _Table:
    def __init__(self, parser, rows, header, headers, candidates, holders, numbers):
        self.parser, self.rows, self.header, self.headers, self.candidates = parser, rows, header, headers, candidates
        self.names = [parser._norm(re.sub(r"[(（\[【].*?[)）\]】]", "", parser._text(cell))) for cell in headers]
        self.placed = {item["index"] for items in candidates.values() for item in items if item.get("index") is not None}
        self.holders, self.numbers = {parser._party_name_key(name) for name in holders if name}, set(numbers)
        self.payments, self.others, self.headings = [], [], []

    def lines(self):
        """The (line, row) of this table, over every page that prints its heading again, but not of another between."""
        parser, inside = self.parser, True
        heading = [parser._text(cell).strip() for cell in self.headers]
        first = next((at for at, text in enumerate(heading) if text), 0)
        for line, row in enumerate(self.rows[self.header:], self.header + 1):
            if not row:
                continue
            if first < len(row) and parser._text(row[first]).strip() == heading[first] and [parser._text(cell).strip() for cell in row] == heading:
                inside = True
                self.headings.append(line)
            elif inside and (yield line, row):
                inside = False  # The caller met another heading.
                yield

    def sort(self):
        """Tell the payments of the table from its other lines."""
        parser, lines = self.parser, self.lines()
        times = self.candidates.get("trade_time", ())
        for line, row in lines:
            if not any(parser._cell_present(cell) for cell in row):
                continue
            days = any(parser._posted_day(parser._value(row, item)) is not None for item in times)
            if not days and parser._later_header(row, self.candidates, checking_roles=True):
                self.headings.append(line)
                lines.send(True)
                continue
            (self.payments if self.moves(row) and (days or not self.any(row, ("trade_time",))) else self.others).append(line)
        # The lines above a heading printed again may name another holder; elsewhere a labelled name is somebody else's.
        paid = set(self.payments)
        after = {line for line in self.others if line - 1 in paid and _party_line(self, line)}
        habit = after if len(after) > 1 and 2 * len(after) > len(paid) else ()  # The payments' own second lines.
        others = [self.rows[line - 1] for line in self.others if line not in habit and any(line < heading <= line + 6 for heading in self.headings)]
        structure = parser.table_structure_reading
        self.holders |= {parser._party_name_key(cell["value"]) for cell in structure.stated_names(others, parser._text)}
        self.numbers |= structure.stated_own_numbers(others, parser._text)
        for field in ("self_account", "self_card", "self_name"):
            for value in {self.any(self.rows[line - 1], (field,)) for line in self.payments if self.candidates.get(field)} - {""}:
                (self.holders if field == "self_name" else self.numbers).add(
                    parser._party_name_key(value) if field == "self_name" else self.key(value))

    def worth_reading(self):
        """Whether anything here may print a party elsewhere: most tables are done with their headings and one look at each line."""
        open_names = [name for column, name in enumerate(self.names) if column not in self.placed]
        if any(heading.fullmatch(name) for name in open_names for heading in (_REAL, _MERCHANT, _PAYER, _PAYEE)):
            return True
        if not any(self.candidates.get(field) for field in (*_PARTY_FIELDS, *_NUMBER_FIELDS)):
            return True
        texts, below = self.texts(), 0
        for _line, row in self.lines():
            if any(column < len(row) and isinstance(row[column], str) and _SPEAKS.search(row[column]) for column in texts):
                return True
            written = [text for cell in row if cell is not None and cell != "" and (text := self.parser._text(cell).strip())]
            if len(written) <= 2 and sum(map(str.isdigit, "".join(written))) >= 10 and re.search(r"[^\W\d_]{2}", " ".join(written)):
                below += 1
                if below > 1:
                    return True
        return False

    def texts(self):
        """The columns that may speak of the payment: its remarks, and those no rule reads."""
        read = {item["index"] for field in ("summary", "remarks") for item in self.candidates.get(field, ()) if item.get("index") is not None}
        return sorted(read | {column for column in range(len(self.headers)) if column not in self.placed})

    def key(self, number):
        return self.parser.table_structure_reading.number_key(number)

    def heading(self, column):
        return (self.parser._text(self.headers[column]).strip() if column < len(self.headers) else "") or f"第 {column + 1} 列"

    def cell(self, line, column):
        row = self.rows[line - 1]
        return self.parser._text(row[column]).strip() if column < len(row) else ""

    def any(self, row, fields):
        return next((text for field in fields for item in self.candidates.get(field, ()) if self.parser._states_someone(
            text := self.parser._text(self.parser._value(row, item)).strip())), "")

    def moves(self, row):
        return any(self.parser._money(self.parser._value(row, item), item)[0] for field in ("amount", "income_amt", "expense_amt")
                   for item in self.candidates.get(field, ()))

    def parts(self, text):
        """(name, number) of a cell that writes a name and perhaps its own number, else None."""
        parts = self.parser._party_parts(text) if self.parser._states_someone(text) else None
        if not parts or not parts[1] or len(parts[1]) > 80 or not re.search(r"[^\W\d_]{2}", parts[1]) or re.search(r"[:;]", unicodedata.normalize("NFKC", parts[1])):
            return None
        return parts[1], parts[0]

    def own(self, name, number=""):
        return self.parser._party_name_key(name) in self.holders or bool(number) and self.key(number) in self.numbers

    def ways(self):
        """{line: "in" or "out"}, as the table writes it, or as its balance moves by each amount."""
        parser, found, open_lines = self.parser, {}, []
        for line in self.payments:
            _moved, sides = parser._movement(self.rows[line - 1], self.candidates)
            if len(sides) == 1 and (side := next(iter(sides))):
                found[line] = side
            else:
                open_lines.append(line)
        if not open_lines or len(self.candidates.get("balance", ())) != 1:
            return found
        [item] = self.candidates["balance"]
        steps = [(line, parser._money(parser._value(self.rows[line - 1], item), item)[0],
                  abs(parser._movement(self.rows[line - 1], self.candidates)[0])) for line in self.payments]
        if any(balance is None for _line, balance, _amount in steps):
            return found
        runs = [{two[0]: two[1] - one[1] for one, two in zip(steps, steps[1:]) if abs(two[1] - one[1]) == two[2]},
                {one[0]: one[1] - two[1] for one, two in zip(steps, steps[1:]) if abs(two[1] - one[1]) == one[2]}]
        run = max(runs, key=len)
        if len(run) >= 2 and 5 * len(run) >= 4 * (len(steps) - 1):
            found.update((line, "in" if step > 0 else "out") for line, step in run.items() if line in open_lines)
        return found


def read(parser, rows, header, headers, candidates, holders=(), numbers=()):
    """The other parties a table prints outside a column of their own."""
    reading = Reading()
    table = _Table(parser, rows, header, headers, candidates, holders, numbers)
    if table.worth_reading():
        table.sort()
    if table.payments:
        _further_columns(table, reading)
        _payer_and_payee(table, reading)
        _lines_below(table, reading)
        _in_the_text(table, reading)
    return reading


def _named(table, column, lines):
    return {line: parts for line in lines if (parts := table.parts(table.cell(line, column)))}


def _further_columns(table, reading):
    """A column headed as the real party, or as the merchant, beside the party's column or without one."""
    real, merchants, numbers = [], [], {}
    for column, name in enumerate(table.names):
        if column in table.placed:
            continue
        if found := _REAL.fullmatch(name):
            real.append((column, "in" if found["payer"] else "out" if found["payee"] else ""))
        elif found := _MERCHANT.fullmatch(name):
            merchants.append((column, bool(found["deep"]) or name.startswith("sub")))
        elif found := _REAL_NUMBER.fullmatch(name):
            numbers[found["stem"]] = column
    if not real and not merchants:
        return
    ways = table.ways()
    fits = {column: _named(table, column, table.payments) for column, _kind in (*real, *merchants)}
    fits = {column: cells for column, cells in fits.items() if cells}
    trusted = {column: {line for line in fits[column] if not way or ways.get(line) == way} for column, way in real if column in fits}
    card = table.parser.table_amount_sign.names_card([table.parser._text(cell) for row in table.rows[:table.header - 1] for cell in row or ()])
    for column, _deep in merchants:
        if column in fits:
            trusted[column] = _bought_from(table, fits[column], ways, card)
    order = [[column for column, _way in real if column in fits], [column for column, deep in merchants if deep and column in fits],
             [column for column, deep in merchants if not deep and column in fits]]
    left = set()
    for line in table.payments:
        row = table.rows[line - 1]
        beside, number = table.any(row, _PARTY_FIELDS), table.any(row, _NUMBER_FIELDS)
        company = bool(beside) and clearer(beside)
        said = [(column, *fits[column][line]) for level in order for column in level if line in fits[column]]
        if not said:
            continue
        differ = [entry for entry in said if not table.parser._one_name(entry[1], beside)] if beside else said
        first = next(([entry for entry in said if entry[0] in level] for level in order if any(entry[0] in level for entry in said)))
        name = first[0][1]
        if not differ or company and all(clearer(entry[1]) for entry in differ):
            continue  # The same name, or another word for the company.
        if (beside and not company or number and not beside or any(table.candidates.get(field) for field in ("payer_name", "payee_name"))
                or len({table.parser._party_name_key(entry[1]) for entry in first}) > 1 or company and clearer(name)
                or table.own(name, first[0][2]) or line not in trusted[first[0][0]]):
            left |= {entry[0] for entry in differ}
            reading.aside[line] = "、".join(f"「{table.heading(entry[0])}」写有「{entry[1][:40]}」" for entry in differ) + "，未读作对方"
            continue
        column, name, own_number = first[0]
        told = {"name": (column, name)}
        stem = next((stem for stem in numbers if re.sub(rf"(?:账户|单位)?{_NAME}$", "", table.names[column]).startswith(stem)), None)
        if not own_number and stem and table.parser._PARTY_NUMBER.fullmatch(re.sub(r"[ \-]", "", value := table.cell(line, numbers[stem]))) and not table.own("", value):
            own_number, at = value, numbers[stem]
            reading.used.add(at)
        else:
            at = column
        if own_number:
            told["number"] = at, own_number
        if company:
            heading = next(table.heading(item["index"]) for item in table.candidates["counter_name"] if item.get("index") is not None)
            told["company"] = (f"「{heading}」写的是支付或清算机构「{beside[:60]}」" + (f"（{number[:40]}）" if number else "")
                               + f"，对方取自「{table.heading(column)}」，不沿用该机构的账号")
        reading.rows[line] = told
        reading.used.add(column)
    # A column read on some rows only is named where a name of it is passed over.
    reading.unread.update((column, table.heading(column)) for column in left)


def _bought_from(table, cells, ways, card):
    """The lines on which a merchant is the other party. The holder must buy from two or more: a shop's own collections
    name the shop under the same heading. Money received is a merchant's where the holder also bought there, where the
    line speaks of a refund, or where the name stands once and nothing speaks of a collection: a name that comes back on
    money received alone may be the holder's own shop. A credit card's bill lists purchases."""
    names = {line: table.parser._party_name_key(name) for line, (name, _number) in cells.items()}
    if len(set(names.values())) < 2 or any(name in table.holders for name in names.values()):
        return set()
    if card:
        return set(names)
    paid = {line for line in names if ways.get(line) == "out"}
    received = {line for line in names if ways.get(line) == "in"}
    bought, often = {names[line] for line in paid}, Counter(names[line] for line in received)
    if len(bought) < 2:
        return set()

    def says(line, words):
        return any(words.search(table.cell(line, column)) for column in table.texts())
    return paid | {line for line in received if names[line] in bought or says(line, _REFUND) or (
        often[names[line]] == 1 and not says(line, _COLLECTS))}


def _payer_and_payee(table, reading):
    """One column for the payer and one for the payee, of which each payment fills the other party's."""
    if any(table.candidates.get(field) for field in _PARTY_FIELDS) or reading.rows:
        return
    sides = {"in": [], "out": []}
    for column, name in enumerate(table.names):
        if column not in table.placed and _SOMEONE.search(name):
            for side, heading in (("in", _PAYER), ("out", _PAYEE)):
                if heading.fullmatch(name):
                    sides[side].append(column)
    if [len(columns) for columns in sides.values()] != [1, 1]:
        return
    ways, told, refused = table.ways(), {}, False
    named = {line: [(side, column, text) for side, [column] in sides.items() if table.parser._states_someone(text := table.cell(line, column))]
             for line in table.payments}
    for line, written in named.items():
        if not written:
            continue
        side, column, text = written[0]
        parts = table.parts(text)
        if len(written) > 1 or not parts or ways.get(line, side) != side or table.own(*parts):
            refused = True
            break
        told[line] = {"name": (column, parts[0]), **({"number": (column, parts[1])} if parts[1] else {})}
    if not refused and sum(line in ways for line in told) >= 2:
        reading.rows.update(told)
        reading.used |= {column for columns in sides.values() for column in columns}
        return
    for line, written in named.items():
        reading.unread.update((column, table.heading(column)) for _side, column, _text in written)
        if written := [entry for entry in written if not table.own(entry[2])]:
            reading.aside[line] = "、".join(f"「{table.heading(column)}」写有「{text[:40]}」" for _side, column, text in written) + "，未读作对方"


def _party_line(table, line):
    """(column, name, number) of a line that writes a name and a number and nothing else, else None."""
    row = table.rows[line - 1]
    cells = [(column, text) for column in range(len(row)) if (text := table.cell(line, column))]
    sums = {item["index"] for field in ("trade_time", "time_part", "amount", "income_amt", "expense_amt", "balance", "balance_before", "trade_no", "currency", "direction")
            for item in table.candidates.get(field, ()) if item.get("index") is not None}
    if not 1 <= len(cells) <= 2:
        return None
    if len(cells) == 1:
        parts = table.parts(cells[0][1])
        return (cells[0][0], *parts) if parts and parts[1] else None
    parts = [table.parser._party_parts(text) for _column, text in cells]
    if None in parts or sorted(map(bool, (parts[0][0], parts[1][0]))) != [False, True] or any(all(part) for part in parts):
        return None
    at = 0 if parts[0][1] else 1
    if cells[1 - at][0] in sums:
        return None  # A serial number, or a sum.
    named = table.parts(cells[at][1])
    return (cells[at][0], named[0], parts[1 - at][0]) if named else None


def _lines_below(table, reading):
    """Name and number on a line of their own below each payment."""
    if reading.rows:
        return
    lines = {line: party for line in table.others if (party := _party_line(table, line))}
    if len(lines) < 2:
        return
    written = [line for line in range(table.header + 1, len(table.rows) + 1) if any(
        table.parser._cell_present(cell) for cell in table.rows[line - 1] or ())]
    after = dict(zip(written, written[1:]))
    told = {line: after[line] for line in table.payments if after.get(line) in lines}
    bare = [line for line in table.payments if line not in told]
    if (set(told.values()) == set(lines) and table.payments[-1] in told and len({number for _column, _name, number in lines.values()}) > 1
            and all(any(_BANKS_OWN.search(table.cell(line, column)) for column in range(len(table.headers))) for line in bare)
            and 2 * len(bare) < len(told)
            and not any(table.own("", number) for _column, _name, number in lines.values())
            and not any(table.any(table.rows[line - 1], (*_PARTY_FIELDS, *_NUMBER_FIELDS)) for line in table.payments)):
        for line, below in told.items():
            column, name, number = lines[below]
            reading.rows[line] = {"name": (column, name), "number": (column, number)}
            reading.parts[below] = line
        return
    for column, _name, _number in lines.values():
        reading.unread[column] = table.heading(column)
    reading.aside.update((line, f"下一行写有「{lines[below][1][:40]}」和一个号码，未能确认属于本行，未读作对方") for line, below in told.items())


def labelled(table, text, way):
    """(name, number) behind their labels in a text (对方:虚构甲 账号:6000… 用途:货款); () where a label of the other party
    stands there and what follows it is not plain; None without such a label."""
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).replace("帐", "账").strip()
    marks = list(_LABEL.finditer(text))
    said = [(mark[1].strip(), text[mark.end():marks[at + 1].start() if at + 1 < len(marks) else len(text)].strip(" ,;|/。"))
            for at, mark in enumerate(marks)]
    parties = [(at, found) for at, (label, _value) in enumerate(said) if (found := _PARTY_NAME.fullmatch(label))]
    if not parties:
        return None
    if len(parties) != 1:
        return ()
    [(at, found)] = parties
    if (found["payer"] and way != "in") or (found["payee"] and way != "out"):
        return ()
    value = said[at][1]
    if not value:
        return None
    parts = table.parts(value)
    if not parts or re.search(r"[一-鿿]", parts[0]) and re.search(r"[\s,;|/]", parts[0]):
        return ()  # Words of something else stand behind the name.
    name, number = parts
    beside = [re.sub(r"[ \-]", "", value) for place, (label, value) in enumerate(said) if place in (at - 1, at + 1) and place >= 0 and _ITS_NUMBER.fullmatch(label)]
    if beside:
        if number or len(beside) > 1 or not table.parser._PARTY_NUMBER.fullmatch(beside[0]):
            return ()
        [number] = beside
    return () if table.own(name, number) else (name, number)


def _in_the_text(table, reading):
    """The party behind its label in the payment's text, or a word on a text that ends in names nobody can tell apart."""
    texts = [column for column in table.texts() if column not in reading.used]
    ways, loose = None, {}
    parties = any(table.candidates.get(field) for field in (*_PARTY_FIELDS, *_NUMBER_FIELDS))
    for line in table.payments:
        row = table.rows[line - 1]
        if line in reading.rows or table.any(row, _PARTY_FIELDS):
            continue
        found = {}
        for column in texts:
            text = table.cell(line, column)
            if not text:
                continue
            if ":" in text or "：" in text:
                ways = table.ways() if ways is None else ways
                if (party := labelled(table, text, ways.get(line))) is not None:
                    found[column] = party
            elif not parties and (tail := re.fullmatch(r"[一-鿿]{2,6}[\s\-/|,，、]+([一-鿿·]{2,}(?:[(（][一-鿿]+[)）][一-鿿]*)?|.*(?:ltd\.?|limited|inc\.?|llc))", text, re.I)):
                loose.setdefault(column, {})[line] = tail[1]
        if not found:
            continue
        number = table.any(row, _NUMBER_FIELDS)
        said = {party for party in found.values()}
        if len(said) == 1 and (party := next(iter(said))) and not (number and (not party[1] or table.key(party[1]) != table.key(number))):
            column = next(iter(found))
            reading.rows[line] = {"name": (column, party[0]), **({"number": (column, party[1])} if party[1] and not number else {})}
        else:
            reading.unread.update((column, table.heading(column)) for column in found)
            reading.aside[line] = "、".join(f"「{table.heading(column)}」" for column in found) + "里写有对方的标签，未能读出对方"
    if not reading.rows:
        for column, ends in loose.items():
            tails = list(ends.values())
            if len(tails) >= 2 and 3 * len(tails) >= len(table.payments) and 2 * len(set(tails)) >= len(tails) and (
                    any(map(_COMPANY_END.search, tails)) or len(set(tails)) > 2):
                reading.unread[column] = table.heading(column)
                reading.aside.update((line, f"「{table.heading(column)}」末尾写有「{tail[:40]}」，没有标明是对方，未读作对方") for line, tail in ends.items())


def told(parser, rows, header, headers, candidates, own=None):
    """``read`` with the holder the lines above the heading state."""
    structure, above = parser.table_structure_reading, rows[:max(header - 1, 0)]
    holders = {cell["value"] for cell in structure.stated_names(above, parser._text)}
    numbers = set(structure.stated_own_numbers(above, parser._text))
    if own and own.get("account"):
        numbers.add(structure.number_key(own["account"]["value"]))
        holders |= {own["name"]["value"]} if own.get("name") else set()
    if pair := table_unseen_headings.holder_and_number(above, parser._text):
        holders.add(pair[0]["value"])
    return read(parser, rows, header, headers, candidates, holders, numbers)
