"""The other party a table prints elsewhere than in a column of its own (v25).

It is read only from a column whose heading names the other party: 实际收付方 beside a payment company, or one column for the
payer and another for the payee, one of them filled. What a merchant's column, a bracket, the payment's text or the line below
it says is a note on the payment, never its party and never an account number (ruling of 2026-12-29). Nobody is read who may be
the holder. So a printed party is never lost without a word, and never guessed. No amount, direction or count of rows depends on
anything here.
"""
from collections import Counter
from decimal import Decimal
from functools import lru_cache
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
# Who moves money for others: licensed payment companies by their whole names, less place and legal form, and clearing accounts.
_CLEARERS = frozenset("""支付宝 支付宝网络技术 支付宝网络科技 财付通 财付通支付科技 微信支付 网银在线 网银在线科技 京东支付 云闪付 银联 银联商务 银联在线 网联 网联清算
拉卡拉 拉卡拉支付 快钱 快钱支付 快钱支付清算信息 汇付天下 汇付支付 易付宝 易付宝网络科技 苏宁易付宝网络科技 钱袋宝 钱袋宝支付技术 随行付 随行付支付 壹钱包 平安付 平安付科技服务 平安付电子支付
盛付通 盛付通电子支付服务 国付宝 国付宝信息科技 合利宝 合利宝支付科技 瑞银信 瑞银信支付技术 海科融通 海科融通支付服务 联动优势 联动优势电子商务 首信易 首信易支付 宝付 宝付支付 宝付网络科技
连连支付 连连银通 连连银通电子支付 富友支付 富友支付服务 易宝支付 通联支付 通联支付网络服务 杉德支付 杉德支付网络服务发展 翼支付 天翼电子商务 和包支付 中移电子商务 新生支付 新生支付服务 易生支付
嘉联支付 先锋支付 度小满支付 银盛支付 银盛支付服务 合众易宝 合众易宝科技 开联通支付 开联通支付服务 美团支付 抖音支付 联通支付 中付支付 中付支付科技 汇聚支付 智付支付 智付电子支付 易票联支付
alipay alipay.com tenpay wechatpay weixinpay paypal unionpay netsunionclearing""".split())
_CLEARING = re.compile(r"(?:客户)?备付金(?:存管|存款)?(?:账户|专户|户)?|待清算(?:商户)?(?:消费|交易)?(?:款项?|资金)?(?:账户|专户|户)?")
_PLACE = r"(?:中国|(?:北京|上海|天津|重庆|深圳|广州|广东|杭州|浙江|南京|江苏|苏州|成都|四川|福州|福建|厦门|山东|济南|青岛|武汉|湖北|长沙|湖南|西安|陕西|海口|海南|珠海|南昌|江西|昆明|云南|china)(?:市|省)?)"
_LEGAL = r"(?:股份有限公司|有限责任公司|有限公司|集团|公司|co\.?,?ltd\.?|ltd\.?|limited|inc\.?|corporation|corp\.?)"
# What no table means as a name: a purpose, a kind of payment, a word of the bank's or of a reversal.
_NO_NAME = re.compile(
    r"(?:(?:pos|atm|网上|网银|手机|扫码|快捷|线上|线下|现金|银行|电子|跨行|行内|微信|支付宝|财付通|条码|二维码|代收|代付|已|未|自动|[\s,，、/\-])*"
    r"(?:(?:消费|支付|转账|转帐|转入|转出|汇款|付款|收款|货款|尾款|余款|工资|薪酬|奖金|房租|租金|运费|往来款?|借款|还款|贷款|报销|定金|订金|押金|保证金|材料费?|费用|退款|退货|退回|冲正|冲账|冲销|抹账|撤销|取现|取款|存款|存现|"
    r"结算|结息|利息|手续费|服务费|管理费|其他|其它|备用金|报酬|劳务费?|采购|提现|充值|缴费|水电费?|商品|商户|客户|个人|对公|对私|柜面|柜台|柜员|本人|本行|他行|现金|现钞|成功|失败|正常|人民币|"
    r"暂[收付]|应[收付]|预[收付]|员工|职工|部门[0-9]*|内部|过渡|[账帐]户|零钱通?|余额宝?|待(?:确认|核实?|查实?|定|补)|详?见(?:备注|附言|附件|摘要|说明))[款费户]?)+(?:[\s,，、/\-]|$))+|"
    r"[*＊×]+(?:先生|女士|小姐)|pos|cash|transfer|payment|refund|other|fee|interest|n/?a", re.I)
_BANK = re.compile(r"银行|支行|分行|信用社|信用联社|农商行|网点|bank", re.I)
_NO_PARTY_LINE = re.compile(r"合计|小计|总计|共计|累计|余额|承前|过次|第.{0,6}页|打印|制表|复核|经办|total|balance|page", re.I)
_LONG_NUMBER = re.compile(r"(?<![0-9])(?:[0-9][ \-]?){11,}")
_REVERSAL = re.compile(r"冲正|冲账|冲销|抹账|冲回|撤销|退回|revers", re.I)
# A label of the other party in a text, and what is written behind it.
_SPEAKS = re.compile(r"(?:(?:对方|对手|收款|付款|商户|商家|payer|payee|counterparty|merchant)[^:：]{0,12}[:：]|(?:对方|对手)(?:单位|账户|客户)?(?:户名|名称|姓名|账号|卡号)\s)\s*(?=\S)", re.I)
_BANKS_OWN = re.compile(r"结息|利息|计息|手续费|工本费|年费|管理费|短信|服务费|扣税|利息税")
_COMPANY_END = re.compile(r"(?:公司|厂|店|中心|集团|商行|合作社|学校|医院|事务所|经营部|超市|ltd\.?|limited|inc\.?|llc)$", re.I)
_PARTY_FIELDS = ("counter_name", "payer_name", "payee_name")
_NUMBER_FIELDS = ("counter_account", "counter_card", "payer_account", "payee_account", "payer_card", "payee_card")


NOTE = "printed_party_note"  # The record detail that says it: a field of its own, so that it takes no room from another note.
NOTE_BYTES = 1000  # A package keeps 1,024 bytes of a detail.


def shortened(text, limit):
    """The text in at most ``limit`` bytes, with a mark where it is cut."""
    raw = text.encode("utf-8")
    return text if len(raw) <= limit else raw[:limit - 3].decode("utf-8", "ignore") + "…"


def read_note(value):
    """Whether this may stand in a record as ``NOTE``."""
    return isinstance(value, str) and 0 < len(value.encode("utf-8")) <= NOTE_BYTES


class Reading:
    """What one table prints of its other parties: ``rows`` {line: {"name", "number": (column, text), "company": beside one}}, ``parts`` {line below: its
    payment}, ``unread`` {column: heading}, ``used`` columns, ``aside`` {line: [what it prints that was not read as its party]}: said
    on the payment itself, because the list of a table's columns stays with its import."""

    def __init__(self):
        self.rows, self.parts, self.unread, self.used, self.aside = {}, {}, {}, set(), {}

    def note(self, line):
        return shortened("；".join(self.aside[line]), NOTE_BYTES) if self.aside.get(line) else None

    def candidates(self, line, candidates):
        """The candidates of one row with the party printed for it."""
        if not (told := self.rows.get(line)):
            return candidates
        changed = {field: list(candidates.get(field, ())) for field in ("counter_name", "counter_account", "counter_card")}
        changed["counter_name"] = [_item(*told["name"])]
        if told.get("company") or "number" in told:  # Never with the number of the company beside it.
            changed["counter_account"], changed["counter_card"] = [_item(*told["number"])] if "number" in told else [], []
        return {**candidates, **{field: items for field, items in changed.items() if items or field in candidates}}


def _item(column, text):
    return {"index": column, "source_component": text, "factor": Decimal(1), "unit": "元/默认基础单位", "signed": False, "unit_currency": "",
            "identity_kind": "account", "basis": BASIS}


@lru_cache(maxsize=4096)
def clearer(text):
    """Whether a name is a payment company's or a clearing account's, and nothing else: the whole name less place, legal form and
    brackets around these. A shop, a treasury or a party named behind the company is a party (ruling of 2026-12-29)."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold()
    text = re.sub(rf"[(\[【]{_PLACE}[)\]】]", "", text)
    parts = [re.sub(rf"^{_PLACE}+", "", re.sub(_LEGAL, "", part)) for part in re.split(r"[\-_/—]", text)]

    def whole(part):
        core = re.sub(r"(?:客户)?备付金(?:存管|存款)?(?:账户|专户|户)?$", "", part)
        return part in _CLEARERS or core in _CLEARERS or bool(_CLEARING.fullmatch(part))
    return bool(text) and all(map(whole, parts))


def _masks(one, other):
    """Whether two names may be one where a mask hides characters of either."""
    return any(re.search(r"[*×]", mask) and re.fullmatch(".*".join(map(re.escape, re.split(r"[*×]+", mask))), name)
               for mask, name in ((one, other), (other, one)))


class _Table:
    def __init__(self, parser, rows, header, headers, candidates, holders, numbers):
        self.parser, self.rows, self.header, self.headers, self.candidates = parser, rows, header, headers, candidates
        self.names = [parser._norm(re.sub(r"[(（\[【].*?[)）\]】]", "", parser._text(cell))) for cell in headers]
        self.placed = {item["index"] for items in candidates.values() for item in items if item.get("index") is not None}
        self.holders, self.numbers = {parser._party_name_key(name) for name in holders if name}, set(numbers)
        self.payments, self.others, self.headings, self.constant = [], [], [], set()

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

    def names_somebody(self, text):
        """Whether a cell may name a party: words that are no number, no bank and no kind of payment."""
        return bool(re.search(r"[^\W\d_]{2}|\S\*+\S?|\*+\S", text)) and self.parser._states_someone(text) and not _NO_NAME.fullmatch(text) and not _BANK.search(text)

    def unknown(self, line):
        """Whether nobody but perhaps a payment company stands in the party's column of a row."""
        beside = self.any(self.rows[line - 1], _PARTY_FIELDS)
        return not beside or clearer(beside) or beside in self.constant

    def find_constant(self):
        """The names that stand in the party's column of three rows or more while another column names a new one beside each:
        a payment company this program does not know, perhaps."""
        found = {}
        for line in self.payments:
            if beside := self.any(self.rows[line - 1], _PARTY_FIELDS):
                found.setdefault(beside, []).append(line)
        open_columns = [column for column in range(len(self.headers)) if column not in self.placed]
        self.constant = {name for name, lines in found.items() if len(lines) >= 3 and any(
            len({text for line in lines if self.names_somebody(text := self.cell(line, column))}) >= 3 for column in open_columns)}

    def worth_reading(self):
        """Whether anything here may print a party elsewhere: most tables are done with their headings and one look at each line."""
        open_names = [name for column, name in enumerate(self.names) if column not in self.placed]
        if any(heading.fullmatch(name) for name in open_names for heading in (_REAL, _REAL_NUMBER, _MERCHANT, _PAYER, _PAYEE)):
            return True
        if not any(self.candidates.get(field) for field in (*_PARTY_FIELDS, *_NUMBER_FIELDS)):
            return True
        texts, below, names = self.texts(), 0, Counter()
        for _line, row in self.lines():
            if beside := self.any(row, _PARTY_FIELDS):
                names[beside] += 1
                if clearer(beside) or names[beside] > 2:
                    return True
            if any(column < len(row) and isinstance(row[column], str) and _SPEAKS.search(row[column]) for column in texts):
                return True
            written = [text for cell in row if cell is not None and cell != "" and (text := self.parser._text(cell).strip())]
            if len(written) <= 3 and re.search(r"[^\W\d_]{2}", " ".join(written)):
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

    def own(self, name="", number=""):
        name = self.parser._party_name_key(name)
        return bool(name) and any(name == holder or _masks(name, holder) for holder in self.holders) or bool(number) and self.key(number) in self.numbers

    def party(self, text):
        """The name of a cell that names somebody who is not the holder, else None: where no holder is known nobody can tell."""
        parts = self.parts(text)
        if not parts or not self.holders or clearer(parts[0]) or _NO_NAME.fullmatch(parts[0]) or self.own(*parts):
            return None
        return parts[0]

    def account(self, text, beside):
        """The account number of a cell of the party's own numbers, else None: not the holder's, nor the one beside the company."""
        number, parser = re.sub(r"[ \-]", "", unicodedata.normalize("NFKC", text)), self.parser
        if (not parser._PARTY_NUMBER.fullmatch(number) or "*" in number or parser._FIGURES_ELSE.fullmatch(number) or parser._CREDIT_CODE_FORM.fullmatch(number)
                or self.own(number=number) or beside and self.key(beside) == self.key(number)):
            return None
        return number

    def say(self, reading, line, columns, why="未读作对方"):
        """Note what the cells of these columns say on the payment, and name the columns as unread."""
        said = [(column, text) for column in columns if (text := self.cell(line, column)) and self.parser._states_someone(text)]
        if said:
            reading.aside.setdefault(line, []).append("、".join(
                f"「{shortened(self.heading(column), 60)}」写有「{shortened(text, 120)}」" for column, text in said[:3]) + (f"等 {len(said)} 栏" if len(said) > 3 else "") + f"，{why}")
            reading.unread.update((column, self.heading(column)) for column, _text in said)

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
        table.find_constant()
        _further_columns(table, reading)
        _payer_and_payee(table, reading)
        _lines_below(table, reading)
        _in_the_text(table, reading)
        _in_other_columns(table, reading)
    return reading


def _further_columns(table, reading):
    """A column headed as the real party beside the party's column or without one. A merchant's column is only noted: it names the
    holder's own shop, a platform or a kind of payment as well."""
    real, merchants, numbers = [], [], {}
    for column, name in enumerate(table.names):
        if column in table.placed:
            continue
        if found := _REAL.fullmatch(name):
            real.append((column, "in" if found["payer"] else "out" if found["payee"] else ""))
        elif _MERCHANT.fullmatch(name):
            merchants.append(column)
        elif found := _REAL_NUMBER.fullmatch(name):
            numbers[column] = found["stem"]
    if not real and not merchants and not numbers:
        return
    ways = table.ways()
    for line in table.payments:
        row = table.rows[line - 1]
        beside, number = table.any(row, _PARTY_FIELDS), table.any(row, _NUMBER_FIELDS)
        company = bool(beside) and clearer(beside)
        open_columns = [column for column in (*(column for column, _way in real), *numbers, *merchants) if not (
            beside and table.parser._one_name(table.cell(line, column), beside) or number and table.key(table.cell(line, column)) == table.key(number))]
        filled = [(column, way) for column, way in real if column in open_columns and table.parser._states_someone(table.cell(line, column))]
        names = [table.party(table.cell(line, column)) for column, _way in filled]
        if (filled and all(names) and len(set(map(table.parser._party_name_key, names))) == 1 and (company or not beside and not number)
                and not any(table.candidates.get(field) for field in ("payer_name", "payee_name")) and all(not way or ways.get(line) == way for _column, way in filled)):
            column = filled[0][0]
            reading.rows[line] = told = {"name": (column, names[0]), "company": company}
            own = [at for at, stem in numbers.items() if re.sub(rf"(?:账户|单位)?{_NAME}$", "", table.names[column]).startswith(stem)
                   and table.account(table.cell(line, at), number)]
            if len(own) == 1:
                told["number"] = own[0], table.account(table.cell(line, own[0]), number)
            # A cell that writes more than the name keeps its rest as a note.
            read = {at for at, _way in filled if table.parts(table.cell(line, at))[1] == ""} | set(own if len(own) == 1 else ())
            reading.used |= {column, *read}
            open_columns = [column for column in open_columns if column not in read]
            if company:
                heading = next(table.heading(item["index"]) for item in table.candidates["counter_name"] if item.get("index") is not None)
                reading.aside.setdefault(line, []).append(
                    f"「{shortened(heading, 60)}」写的是支付或清算机构「{shortened(beside, 120)}」" + (f"（{number[:40]}）" if number else "")
                    + f"，对方取自「{shortened(table.heading(column), 60)}」，不沿用该机构的账号")
        table.say(reading, line, open_columns)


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
    [payer], [payee] = sides["in"], sides["out"]
    for line in table.payments:
        written = [(side, column, text) for side, column in (("in", payer), ("out", payee)) if table.parser._states_someone(text := table.cell(line, column))]
        if not written:
            continue
        side, column, text = written[0]
        if len(written) > 1 or not (name := table.party(text)) or ways.get(line, side) != side:
            refused = True
            break
        told[line] = {"name": (column, name)}
    if not refused and sum(line in ways for line in told) >= 2:
        reading.rows.update(told)
        reading.used |= {payer, payee}
        for line, party in told.items():
            if table.parts(table.cell(line, party["name"][0]))[1]:
                table.say(reading, line, [party["name"][0]], "号码未读作对方账号")
        return
    for line in table.payments:
        table.say(reading, line, [column for column in (payer, payee) if not table.own(table.cell(line, column))])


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
    """Name and number on a line of their own below each payment: a note on it. Where they hold through the whole table the line
    belongs to its payment and begins no other account; a line that speaks of a reversal stays to be seen."""
    lines = {line: party for line in table.others if (party := _party_line(table, line)) and not _REVERSAL.search(party[1])}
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
        reading.parts.update((below, line) for line, below in told.items())
    for column, _name, _number in lines.values():
        reading.unread[column] = table.heading(column)
    for line, below in told.items():
        reading.aside.setdefault(line, []).append(f"下一行写有「{shortened(lines[below][1], 120)}」和号码 {lines[below][2][:40]}，未读作对方")


def _lines_beside(table, reading):
    """What the lines between two payments say, where most payments have such lines, in whatever layout: a note on the payment above,
    or on the one below where the lines begin the table and none stands behind the last payment."""
    paid, others = set(table.payments), set(table.others)
    first = next((line for line in sorted(paid | others)), None)
    step = -1 if first in others and table.payments[-1] + 1 not in others else 1
    found = {}
    for line in table.payments:
        at, said = line + step, []
        while at in others and at not in table.headings and len(said) < 3:
            said.append(" ".join(text for column in range(len(table.rows[at - 1] or ())) if (text := table.cell(at, column))))
            at += step
        text = " / ".join(said[::step])
        if re.search(r"[^\W\d_]{2}|[0-9]{10}", text) and not _NO_PARTY_LINE.search(text):
            found[line] = text
    if len(found) > 1 and 2 * len(found) > len(table.payments):
        for line, text in found.items():
            if line not in reading.rows and table.unknown(line) and not any("下一行写有" in said for said in reading.aside.get(line, ())):
                reading.aside.setdefault(line, []).append(f"{'下' if step > 0 else '上'}一行写有「{shortened(text, 240)}」，未读作对方")


def _in_other_columns(table, reading):
    """A name in a column no rule reads, beside a payment company or a name that stands on many rows, whatever its heading says."""
    _lines_beside(table, reading)
    for line in table.payments:
        if line in reading.rows or not table.any(table.rows[line - 1], _PARTY_FIELDS) or not table.unknown(line):
            continue
        noted = " ".join(reading.aside.get(line, ()))
        table.say(reading, line, [column for column in range(len(table.headers)) if column not in table.placed and (text := table.cell(line, column))
                                  and table.names_somebody(text) and f"「{shortened(text, 120)}」" not in noted
                                  and not table.parser._one_name(text, table.any(table.rows[line - 1], _PARTY_FIELDS))])


def _in_the_text(table, reading):
    """A label of the other party in the payment's text, or a text that ends in a name, is a note on a payment without a party."""
    texts, loose = [column for column in table.texts() if column not in reading.used and not _MERCHANT.fullmatch(table.names[column])], {}
    for line in table.payments:
        beside = table.any(table.rows[line - 1], _PARTY_FIELDS)
        if line in reading.rows or not table.unknown(line):
            continue
        for column in texts:
            text = table.cell(line, column)
            if not text:
                continue
            label = _SPEAKS.search(text)
            if label and text[label.end():].strip() != beside or not label and _LONG_NUMBER.search(text) and re.search(
                    r"[^\W\d_]{2}", re.sub(r"订单|单号|流水|编号|凭证|交易|支付|消费|转账|付款|号", "", text)) and not (beside and beside in text):
                start = label.start() if label and len(text.encode("utf-8")) > 240 else 0
                reading.aside.setdefault(line, []).append(f"「{shortened(table.heading(column), 60)}」写有「{shortened(text[start:], 240)}」，未读作对方")
                reading.unread[column] = table.heading(column)
            elif not label and (tail := re.fullmatch(r"[一-鿿]{2,6}[\s\-/|,，、]+([一-鿿·]{2,}(?:[(（][一-鿿]+[)）][一-鿿]*)?|.*(?:ltd\.?|limited|inc\.?|llc))", text, re.I)):
                loose.setdefault(column, {})[line] = tail[1]
    if not reading.rows:
        for column, ends in loose.items():
            tails = list(ends.values())
            if len(tails) >= 2 and 3 * len(tails) >= len(table.payments) and 2 * len(set(tails)) >= len(tails) and (
                    any(map(_COMPANY_END.search, tails)) or len(set(tails)) > 2):
                reading.unread[column] = table.heading(column)
                for line, tail in ends.items():
                    reading.aside.setdefault(line, []).append(f"「{shortened(table.heading(column), 60)}」末尾写有「{shortened(tail, 120)}」，没有标明是对方，未读作对方")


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
