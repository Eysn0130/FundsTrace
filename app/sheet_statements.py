"""Which cells of a sheet speak for the sheet, and which for one transaction.

User ruling of 2026-12-24: a heading says what its column means, and nothing a
cell holds may change that. The parties of a payment write much of its text
themselves (摘要, 备注, 户名, 开户行). So

- a cell of a transaction gives its own row's value in its own column; it
  states nothing of another row, another column or the table;
- what holds for the table (unit, currency, sign, kind of material, whether its
  rows were posted) is read above the heading, in it and in a line of the
  source's own among the rows (合计, 制表人, 注：);
- a row that cannot be told from a transaction is taken for one. Text in the
  parties' columns may go on from a remark above, over a page, a total or a
  blank row too, unless it opens as a footnote (注：);
- in a row that shows nothing of a transaction, a day at most, the cells of the
  other columns (收付标志, 交易网点) are the source's: 币种：美元, 本表各行均未入账;
- a blank cell is no record: nothing else is inferred from it.

Every reader that looks through a whole sheet for such statements asks here.
"""
import re
import unicodedata
from bisect import bisect_right

from . import retained_directions as original
from . import table_import as table, table_status

# A transaction with its cells; a line of the source's own; a row that shows nothing of a transaction but words
# in its parties' columns too; and one that shows too little to be any of these.
PAYMENT, SOURCE, LINE, UNCLEAR = "payment", "source", "line", "unclear"

EFFECT_STATEMENT = "交易效力说明"
ADDITIONAL_NOTES = frozenset(("附注", "资金说明", "金额说明", EFFECT_STATEMENT))
# The columns of a transaction kept for what holds for its table: a sign, a unit, a leg, what the paper proves.
_CONTRACT_HEADINGS = frozenset(("金额符号约定", "金额说明", "腿说明", "单位说明", "计量说明", "币额说明", "币种说明",
                                "重要提示", "特别提示", "温馨提示", "回执说明"))
# Headings read in this order (Section). A column the
# transaction's parties write in states nothing about its posting, whatever
# else the heading names (备注标识, 失败原因/备注).
_PARTIES_HEADING = re.compile(
    r"摘要|备注|附言|附注|附记|用途|事由|留言|附加信息|商品|(?:交易|付款|收款|支付|转账|汇款|申请)(?:原因|理由)|"
    r"memo|remark|purpose|narrative|comment", re.I)
# A column in which the source itself reports whether a transaction went through.
_OUTCOME_HEADING = re.compile(
    r"状[态態]|[结結]果|效力|有效|是否|成[败敗]|成功|失[败敗]|标志|標誌|标识|標識|标记|標記|拒|退回|退汇|退票|错误|錯誤|异常|响应|"
    r"应答|返回|回复|反馈|回执|与否|(?:交易|处理|受理|执行|入账|记账|扣款|支付|付款|收款|转账|到账)(?:情况|意见)|"
    r"(?:处理|受理|执行|入账|记账|到账|扣款|退款|银行|系统)(?:说明|描述)|"
    r"status|result|error|response", re.I)
# What opens a cell of a line the source itself adds to its table: a total, a
# balance, who printed it, a footnote (合 计 人民币, 期末余额, 制表人 张三, 注：).
# A printed table may space the characters out (期 末 余 额). It must end there,
# since the cell may name a party (合计科技公司).
_SOURCE_LINE = re.compile(re.sub(
    r"(?=[一-鿿])", r"\\s*",
    r"(?:[0-9]+[年月日])*(?:"
    r"(?:借方|贷方|收入|支出|本页|本月|本日|当日|当页|本年|本期|全部|本表|账户|人民币|交易|金额|笔数|余额)*"
    r"(?:合计|总计|小计|累计|共计|发生额|总额|总金额|总收入|总支出|总笔数|交易笔数)"
    r"(?:人民币|借方|贷方|收入|支出|合计|发生额|金额|笔数|数|元|\(?大写\)?)*|"
    r"(?:期初|期末|上日|上期|上月|昨日|本期|当日|当前|日初|日终)+(?:账户|可用)?(?:余额|结余)|承前页|过次页|"
    r"(?:制表|复核|审核|经办|打印|制单|填表|导出)(?:人员?|员|日期|时间|(?:机构|网点|单位)(?=\s*:))?|柜员号?|"
    r"(?:特别|重要|温馨)?(?:说明|提示)|备注|附注|注释|注)(?=$|[\s:(\[【,.、;/]|[0-9])|"
    r"共\s*[0-9]+(?:笔|条|行|页|项)(?:交易|流水|记录|明细|数据)?(?!\s*[\u4e00-\u9fff])|以下(?:空白|无|为空)"))
# In a cell that holds a number, a time or an account but no name, a total is
# told by the word it ends with, whatever period or side it names before it
# (7月份合计, 转入合计, 一季度发生额共6笔); 余额宝 and 总金库 end otherwise.
_TOTAL_WORDS = re.compile(
    r"(?:合计|总计|小计|累计|共计|总额|总数|发生额|笔数|总(?:金额|借方|贷方|收入|支出)|(?:借方|贷方|收入|支出|转入|转出)金额)"
    r"(?:借方|贷方|收入|支出|发生额|金额|笔数|数|元|大写|共)*$|"
    r"(?:[期年月日季][初末终]|[上前本当昨今][日月年期页季天]|当前|账面)(?:账户|账面)?(?:余额|结余|结存|结转)$|"
    r"[承转过接][前上次下]页$|^[本当全][日月年页期季]计$")
# These tell a line that shows no more of a transaction than a time and a sum.
# Those ending in a balance also stand for the account a payment was made from
# (支付宝余额), so such a line must hold its sum.
_LINE_WORDS = re.compile(
    r"^(?:制表|复核|审核|经办|打印|制单|填表|导出|操作)(?:人|员|日期|时间|柜员|(?:机构|网点|单位):|(?![一-鿿]))|^柜员|"
    r"^(?:特别|重要|温馨)?(?:说明|提示|备注|附注|注释|注)(?![一-鿿])|^第[0-9]+页|"
    r"^以下(?:空白|无|为空)")
_DAY = re.compile(r"[0-9]{4}([-/.年]?)[0-9]{1,2}[-/.月]?[0-9]{1,2}日?|")
_COUNT = re.compile(r"[0-9]{0,4}")
_NOTHING = re.compile(r"\s*|null|none|n/?a|[-*/]+", re.I)
# What stands before its own content, where a transaction has its time or number (查询日期 2026-08-01, 账号 6217...).
_LABEL_WORDS = re.compile(r"^[一-鿿]{0,4}(?:日期|时间|期间|账号|卡号|户名|姓名|币种)$")
_SUM_WORDS = re.compile(r"(?:余额|结余|结存|金额|汇总|记录数)$")
_HAN = re.compile(r"[一-鿿]+")
_CURRENCY_WORDS = re.compile(r"人民币|RMB|CNY|元(?![一-鿿])", re.I)
_SERIAL_HEADING = re.compile(r"(?:序|编|行|项|笔)[号次数]|no\.?|#", re.I)
# What stands in place of a time, or writes one, without saying anything else (无, 不详, 2026年7月1日星期三).
_CLOCK = re.compile(r"[0-9]{1,2}[:时点]")
_MIDNIGHT = re.compile(r"[\sT]+00:00(?::00(?:\.0+)?)?$")
_NO_TIME_WORDS = re.compile(r"[年月日号时分秒点整上中下午晚凌晨早星期周礼拜一二三四五六天]|无|不详|未知|未提供|暂缺|缺失|空白?")
# How the source begins a statement, where a name may be wrapped from the row above (单位：万元, 本表各行均未入账; not
# 有限公司：美元户 nor the response code R2：已拒付).
_LEAD = re.compile(r"^(?![^:：]*(?:户名|名称|开户[行银名]|公司|[支分]行|网点|返回|应答|响应)|[Rr]?[0-9]+\s*[:：])[^:：]+[:：]|^(?:本(?:表|页|文件|行|笔|账户|工作表)|以[上下]|上述|[上前下]一?[笔行条]|全[部表]|所有|"
                   r"各[笔行]|均|[正负]数|正负|金额|单位|币种|第\s*[0-9]+\s*[笔行条])")
_NAME_HEADING = re.compile(r"户名|名称|姓名|name", re.I)
# Any other description is free text (交易说明, 业务描述, 交易内容).
_DESCRIPTION_HEADING = re.compile(r"说明|描述|内容|description|detail", re.I)


def _prose(text):
    """How many Chinese characters of a cell say something else than a time or its absence."""
    return sum(map(len, _HAN.findall(_NO_TIME_WORDS.sub("", text))))


def reports_outcome(name):
    """Whether a column of this heading (normalised) is the source's own report on its transactions."""
    return bool(_OUTCOME_HEADING.search(name)) and not _PARTIES_HEADING.search(name)


def names_someone(name):
    """Whether a column of this heading holds a name (对方户名, 商户名称)."""
    return bool(_NAME_HEADING.search(name))


def parties_words(headings, column, text):
    """Whether a cell under one of these headings holds what the parties write (备注, 摘要) and does not open as a footnote."""
    return column < len(headings) and column in Section(headings).parties and not _SOURCE_LINE.match(
        unicodedata.normalize("NFKC", text).strip())


class Section:
    """The columns below one heading, by who writes them.

    ``outcomes``: in these the source reports whether a transaction went
    through (交易状态, 失败原因). ``others``: neither those nor a place where the
    parties write their words (摘要, 用途, any 说明), which are ``parties``.
    """
    def __init__(self, headings):
        self.names = names = [table._norm(table._text(heading)) for heading in headings]
        self.notes = frozenset(i for i, name in enumerate(names) if name in original._NOTE_HEADINGS | ADDITIONAL_NOTES)
        self.statuses = tuple(i for i, name in enumerate(names) if name in table._ALIASES["status"])
        # Match the printed name before _norm removes separators that distinguish aliases.
        self.success_flags = frozenset(i for i, heading in enumerate(headings)
                                       if table_status.reported_success_question(table._text(heading)))
        outcomes, others = set(), set()
        for i, name in enumerate(names):
            if (i in self.statuses or i in self.success_flags or name == EFFECT_STATEMENT
                    or i not in self.notes and reports_outcome(name)):
                outcomes.add(i)
            elif i not in self.notes and not _PARTIES_HEADING.search(name) and not _DESCRIPTION_HEADING.search(name):
                others.add(i)
        self.outcomes, self.others = frozenset(outcomes), frozenset(others)
        self.parties = frozenset(range(len(names))) - self.outcomes - self.others

    def kind(self, row, shown, typed):
        """What a row read whole is. ``shown``, ``typed``: table_import._row_evidence."""
        said = [i for i, cell in enumerate(row) if table._cell_present(cell)]
        if not said or self._source_line(row, shown, typed):
            return SOURCE
        if not shown - {"footer", "time"} or not shown - {"footer", "sum"}:
            days = {i for i in said if typed.get(i) == "time"
                    and not _CLOCK.search(_MIDNIGHT.sub("", unicodedata.normalize("NFKC", table._text(row[i]))))}
            rest = [i for i in said if i not in days]
            words = [i for i in rest if typed.get(i) != "sum"]
            if not any(i in typed for i in words) and not self.parties.issuperset(words):
                return SOURCE if len(rest) == 1 and not _NAME_HEADING.search(self.names[rest[0]]) else LINE
        return PAYMENT if len(shown - {"footer"}) > 1 else UNCLEAR

    def speaks(self, column, kind, typed, cell):
        """Whether what the cell at ``column`` (from 0) says may hold for more than its own row."""
        if kind not in {LINE, UNCLEAR}:
            return kind == SOURCE
        if column >= len(self.names):
            return True
        if column not in self.parties and _LEAD.search(table._text(cell).strip()):
            return True  # No name and no branch, wrapped or whole, begins so.
        # In a row that may have lost its other cells, also words in place of a time or an account or at its start.
        return not _NAME_HEADING.search(self.names[column]) and (
            column not in self.parties if kind == LINE else (column in typed or not column) and column in self.others)

    def states(self, column, kind, typed, cell):
        """``speaks``, or the column is kept for what holds for the table (金额符号约定)."""
        return column < len(self.names) and self.names[column] in _CONTRACT_HEADINGS or self.speaks(column, kind, typed, cell)

    def stated(self, row, kind, typed):
        """The row with None for each cell in which a transaction speaks of itself alone."""
        return [cell if self.states(column, kind, typed, cell) else None for column, cell in enumerate(row)]

    def _source_line(self, row, shown, typed):
        """Whether a row that was not booked is a line of the source's own (a total, a footer), read whole.

        ``shown``: what of a transaction its cells show; ``typed``: its columns
        of a time, an account, a currency or a sum, whose cells hold no name
        (table_import._row_evidence). ``others``: the columns its parties do
        not write in. Where nothing settles it the row is no such line: what its
        note says then changes nothing.
        """
        names, others = self.names, self.others
        if "total" in shown:
            return True
        if {"time", "account"} <= shown and shown & {"accounts", "direction"}:
            return False
        if {"time", "account", "sum"} <= shown and not any(
                i < len(row) and _prose(table._text(row[i])) for i, kind in typed.items() if kind == "time"):
            return False
        said = {i: unicodedata.normalize("NFKC", raw).strip() for i, cell in enumerate(row)
                if isinstance(raw := table._raw(cell), str) and raw.strip()}
        count = len(shown & {"time", "account", "accounts", "direction", "sum"})
        for i, text in said.items():
            words = _CURRENCY_WORDS.sub("", re.sub(r"\s+", "", text))
            total = any(map(_TOTAL_WORDS.search, _HAN.findall(words)))
            opens = _SOURCE_LINE.match(text)
            party = i < len(names) and i not in others
            name = i < len(names) and _NAME_HEADING.search(names[i])
            if (typed.get(i) == "time" or not i and not typed.get(i)) and not party and _LABEL_WORDS.search(words):
                return True
            if (i in typed or not i) and not party and not name:
                if total or (opens or _LINE_WORDS.search(words) or "sum" in shown and _SUM_WORDS.search(words)) and (
                        typed.get(i) == "time" or count < 3 and "account" not in shown):
                    return True
            elif opens and (count < 2 and (not party or not i) or total and not party and not shown & {"account", "direction"}):
                return True
        if shown == {"time", "sum"} and "account" in typed.values() and all(
                {"time": _DAY, "sum": _COUNT}.get(typed.get(i), _NOTHING).fullmatch(table._text(cell))
                for i, cell in enumerate(row) if i in typed or i in others):
            return True  # A day and a bare count, and nothing of a transaction beside them (2026-08-01, 4).
        if said and all(i < len(names) and i not in others for i in said):
            # Text in the parties' columns alone goes on from a remark above, also over a page or a blank line and
            # where the remark is the first column, unless it opens like a footnote itself (注：).
            return any(map(_SOURCE_LINE.match, said.values()))
        if 0 in said and "footer" in shown and _prose(said[0]):
            return not (names and _NAME_HEADING.search(names[0]))
        # A number or a time gives way to words only in such a line (盖章, 以下无正文).
        return count < 2 and "account" not in shown and any(
            _prose(text) > 1 for i, text in said.items()
            if typed.get(i) == "time" or not i and names and _SERIAL_HEADING.fullmatch(names[0]))


def _booked(row, candidates):
    """Whether the parser books a row like this one: a time and a sum that are read, a side, and no total."""
    def cells(*fields):
        return [table._value(row, item) for field in fields for item in candidates.get(field, ()) if item.get("index") is not None]

    def money(cell):
        return bool(table._text(cell)) and table._money_cell(cell) and any(digit in table._text(cell) for digit in "123456789")
    parts = any(map(money, cells("income_amt", "expense_amt")))
    if not any(table._time(cell) is not None for cell in cells("trade_time")) or not (parts or any(map(money, cells("amount")))):
        return False
    flags = cells("direction")
    sided = (parts or any(table._enum(table._raw(cell)) in table._IN | table._OUT for cell in flags)
             or not flags and any(map(table._text, cells("self_account", "self_card", *_COUNTERS)))
             or all(any(map(table._text, cells(f"{side}_account", f"{side}_card"))) for side in ("payer", "payee")))
    return sided and not table._total_candidate(row, candidates)


_COUNTERS = ("counter_account", "counter_card", "counter_name")


def payment_words(rows, first, candidates, profile=None):
    """A test (row, column), counted from one, for the cells in which a transaction speaks of itself alone.

    ``first`` is the index of the sheet's first heading, None where it has
    none. The later headings are looked for only once a cell asks, which must
    be before any row is released. A reader that goes row by row asks the
    section it is in instead (Section.read, Section.stated).
    """
    regions, judged, last = [], {}, None

    def region(index):
        if not regions:
            regions.append((first, candidates, Section(rows[first])))
            for at in range(first + 1, len(rows)):
                if rows[at] and table._later_header(rows[at], regions[-1][1], profile):
                    regions.append((at, table._candidates(rows[at], profile), Section(rows[at])))
        return regions[bisect_right([at for at, *_ in regions], index) - 1]

    def judge(index):
        nonlocal last
        _, found, section = region(index)
        row = rows[index] or ()
        if last is None:
            last = next((at for at in range(len(rows) - 1, first, -1)
                         if len(table._row_evidence(rows[at] or (), region(at)[1], None)[0]) > 1), first)
        shown, typed = table._row_evidence(row, found, None)
        if _booked(row, found):
            return PAYMENT, typed
        if not shown and index > last and sum(map(table._cell_present, row)) <= 2:
            shown = frozenset(("footer",))
        return section.kind(row, shown, typed), typed

    def kind(index):
        if index not in judged:
            judged[index] = judge(index)
        return judged[index]

    def said(number, column):
        index, column = number - 1, column - 1
        if first is None or index <= first:
            return False
        at, _, section = region(index)
        return index != at and not section.states(column, *kind(index), rows[index][column])
    return said
