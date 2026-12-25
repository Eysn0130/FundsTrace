"""What a transaction's summary or remark says never decides whether a row is counted.

The parties to a payment write its summary and remark, so the words there are
clues for a search or a review, never a statement that a row, another row or
the table was not posted (user ruling of 2026-12-24). One registered book lost
2,016 rows whose status read 成功 because a number in the note held an R and
digits, which was read as "row N".

Independent expectation: the ledger below is written by hand. Every balance is
the one before it plus the income or minus the payment of its own row, so each
row did move the account and all six count, whatever the note says.
"""
import csv
from datetime import datetime, timedelta
from decimal import Decimal
import io
import json
import re

from openpyxl import Workbook
import pytest

from app import import_preview_cache, source_posting_scope, table_amount_sign, table_import
from app.services import upgrade_reread
from test_automatic_table_import import preview
from test_feedback_import_api import complete

OWN, PEER = "6200990000000001", "6200990000000002"
OPENING = Decimal("10000.00")
MOVES = [("进", "500.00"), ("出", "120.50"), ("出", "79.50"), ("进", "33.00"), ("出", "1200.00"), ("进", "8.25")]
BOOKED = [(PEER, OWN, "500.00"), (OWN, PEER, "120.50"), (OWN, PEER, "79.50"),
          (PEER, OWN, "33.00"), (OWN, PEER, "1200.00"), (PEER, OWN, "8.25")]
NOTES = [
    # Numbers with an R and digits inside, as gateways print them.
    "ABC20261224R20300107 货款", "网银R1023456789跨行转账", "代付X9R3 工资", "TR3-20261224 往来款", "R4C2 样品款", "R3 已拒付",
    # Words on some posting's effect, in the parties' mouths.
    "失败", "交易失败", "未入账", "已拒付", "银行已拒付", "本行未入账", "本笔为申请金额", "本笔交易不成功", "本笔已撤销",
    "上一笔已拒付", "上一笔交易已被拒绝", "原第3行已拒付", "第4行未入账", "下一行作废",
    "本表各行均未入账", "本表所列均为申请", "全表均未实际入账", "资金收付尚未确认", "实际入账待核",
]
# Anything else a party may write: numbers, dates, totals, currencies, column titles, words of a bank's own fields.
ANYTHING = [
    "R3", "R20300107", "R3C2", "第3行", "3", "0", "-100", "500.00", "100%", "=1+1", "'=SUM(A1:A3)", "2026-07-05", "2026-07-05 10:00:00",
    "6200990000000009", "合计", "本页合计", "小计", "总计", "累计", "合计人民币", "期末余额", "承前页", "共6笔", "制表人张三", "注：本表均为申请",
    "以下空白", "说明", "CN", "CNY", "USD", "美元", "HKD", "港币", "日元", "JPY 100", "€", "$100", "币种美元", "结汇", "外汇",
    "处理中", "待确认", "已撤销", "作废", "无效", "撤销", "冲正", "已冲正", "抹账", "红字", "退款", "退货", "重复打印", "余额不足",
    "收款", "付款", "转入", "转出", "汇入", "汇出", "来账", "往账", "借", "贷", "收入", "支出", "进", "出", "借方为收入", "正负号相反",
    "回执", "电子回执", "交易受理回执", "受理成功", "付款账号仅供查询", "对方账号有误", "本方账号", "交易时间", "摘要", "本行", "本表", "全表",
    "手续费", "利息", "转存", "活期转定期", "信用卡还款", "提现", "贷款发放", "测试", "样例", "NaN", "null", "N/A", "-", "/",
    "万元", "单位:万元", "金额单位：分", "本表单位为万元", "本表金额单位为万元", "本表以分计", "1万元货款", "已乘100",
    "冻结", "圈存", "止付", "解冻", "扣划", "预授权", "预授权撤销", "未冻结", "冻结100.00",
    "负数表示支出", "负数表示收入", "正数表示支出", "本表金额负数表示收入，绝对值为万元", "正负号按对方视角", "收付标志相反", "金额符号仅适用于甲",
    "本文件交易金额负值表示本方收入，绝对值为万元；正值表示本方支出。", "本表收付标志为对方视角",
    "本行付款账号仅供查询", "第3行对方账号仅供查询", "付款账号为申请账号", "本表交易仅为银行受理回执，不作为转账到账依据",
    "本行取款,手续费10.02元", "跨行转账,金额5000元", "本表腿别a-为本方腿;腿别b-为对方腿;金额符号规则只适用于a-",
]
# Columns that are no note, yet hold what the parties, a branch or a network wrote.
FREE_HEADINGS = ["对方户名", "对方开户行", "商户名称", "交易渠道", "交易网点", "IP地址", "代办人", "核算栏"]
NOTE_HEADINGS = ["摘要", "备注", "附言", "用途", "说明", "交易说明", "附注", "资金说明", "金额说明", "客户附言", "交易描述", "事由"]


def rows(notes, *, status=None):
    """The hand-written ledger, ``notes`` by its data row (from 1)."""
    balance, at, table = OPENING, datetime(2026, 7, 1, 9), []
    for number, (way, amount) in enumerate(MOVES, 1):
        balance += Decimal(amount) if way == "进" else -Decimal(amount)
        table.append([(at + timedelta(hours=number)).strftime("%Y-%m-%d %H:%M:%S"), OWN, PEER, way, amount,
                      str(balance), "CNY", *([status[number - 1]] if status else []), notes.get(number, "")])
    return table


def head(heading, *, status=None):
    return ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "账户余额", "交易币种", *([status] if status else []), heading]


def content(table):
    csv.writer(stream := io.StringIO(newline=""), lineterminator="\n").writerows(table)
    return stream.getvalue().encode()


def read(raw, suffix=".csv"):
    return table_import.parse(raw, suffix=suffix, _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)


def booked(plan):
    return [(row["payer_account"], row["payee_account"], str(row["amount"])) for row in plan["rows"]]


def outcomes(plan):
    return {record["source_row"]: (record["disposition"], record["reason_code"]) for record in plan["records"]}


@pytest.mark.parametrize("note", NOTES)
def test_the_note_of_one_row_changes_no_row(note):
    for heading in NOTE_HEADINGS:
        plan = read(content([head(heading), *rows({3: note})]))
        assert booked(plan) == BOOKED, (heading, outcomes(plan))


def test_whatever_a_note_holds_the_same_rows_and_amounts_count():
    """The column is a note by its heading; its cells change neither the number of rows booked nor any amount."""
    for note in [*NOTES, *ANYTHING]:
        for noted in ({3: note}, dict.fromkeys(range(1, 7), note)):
            plan = read(content([head("摘要"), *rows(noted)]))
            assert booked(plan) == BOOKED, note
            assert {row: state for row, (state, _) in outcomes(plan).items()} == dict.fromkeys(range(2, 8), "accepted"), note


# The same six movements where another column carries the direction; without a balance nothing corrects a row.
SHAPES = {
    "sign and balance": (["交易金额", "账户余额"], lambda way, amount, balance: ["-" * (way == "出") + amount, balance]),
    "sign": (["交易金额"], lambda way, amount, balance: ["-" * (way == "出") + amount]),
    "two columns": (["收入", "支出"], lambda way, amount, balance: ["" if way == "出" else amount, amount if way == "出" else ""]),
    "flag": (["收付标志", "交易金额"], lambda way, amount, balance: [way, amount]),
    "flag and minus": (["收付标志", "交易金额"], lambda way, amount, balance: [way, "-" * (way == "出") + amount]),
    "payer and payee": (["交易金额"], None),
}


def shaped(shape, heading, notes):
    columns, cells = SHAPES[shape]
    ends = ["付款账号", "收款账号"] if cells is None else ["本方账号", "对方账号"]
    table = [["交易时间", *ends, *columns, heading]]
    for number, row in enumerate(rows({}), 1):
        way, amount, balance = row[3:6]
        pair = [PEER, OWN] if cells is None and way == "进" else [OWN, PEER]
        table.append([row[0], *pair, *([amount] if cells is None else cells(way, amount, balance)), notes.get(number, "")])
    return table


@pytest.mark.parametrize("shape", SHAPES)
def test_no_free_text_of_a_transaction_changes_a_row_in_any_layout(shape):
    """Units, signs, receipts, holds, queries, refunds: only the source's own lines and columns state them."""
    wide = shape in ("sign", "flag")
    for heading in ["备注", *(FREE_HEADINGS if wide else FREE_HEADINGS[-1:])]:
        for note in [*NOTES, *ANYTHING]:
            # 撤销 beside a flag and a minus names a payment taken back, unless the other payments show the minus is
            # the table's way to write one: a ledger of nothing but such rows shows no way.
            every = heading == "备注" and not (shape == "flag and minus" and table_amount_sign.reversal(note))
            for noted in ({3: note}, *([dict.fromkeys(range(1, 7), note)] if every else [])):
                assert booked(read(content(shaped(shape, heading, noted)))) == BOOKED, (heading, note, len(noted))


@pytest.mark.parametrize("words", ["负数表示支出", "金额以负数表示支出", "负数表示收入", "正数表示支出", "收付标志相反", "本表金额负数表示收入，绝对值为万元"])
def test_a_sign_explained_in_one_row_reads_the_table_as_if_unwritten(words):
    """Found again in the review of the funds batch (2026-12-24): one remark 负数表示支出 left the whole table out.
    With a flag, with a flag and no balance, and with nothing but the sign."""
    for heading in ("备注", "摘要", "用途", "附言", "对方户名"):
        table = [head(heading), *rows({})]
        signed = [table[0], *([*row[:4], ("-" if row[3] == "出" else "") + row[4], *row[5:]] for row in table[1:])]
        for lines, dropped in ((table, ()), (table, (5,)), (signed, (3,)), (signed, (3, 5))):
            shown = [[cell for i, cell in enumerate(row) if i not in dropped] for row in lines]
            assert booked(read(content(shown))) == BOOKED, heading
            for written in ({3}, set(range(1, len(shown)))):
                said = [[*row[:-1], words] if number in written else row for number, row in enumerate(shown)]
                assert booked(read(content(said))) == BOOKED, (heading, dropped, written)


def test_a_note_in_every_row_changes_no_row():
    for note in NOTES:
        for status in (None, ["成功"] * 6):
            table = [head("摘要", status=status and "交易状态"), *rows(dict.fromkeys(range(1, 7), note), status=status)]
            assert booked(read(content(table))) == BOOKED, (note, status)


def workbook(table):
    book = Workbook()
    for row in table:
        book.active.append(row)
    book.save(stream := io.BytesIO())
    return stream.getvalue()


@pytest.mark.parametrize("after", [3, 6])
def test_a_note_wrapped_onto_a_line_of_its_own_changes_no_row(after):
    """It stands alone under its heading, among the rows or below the last one, with or without a total line."""
    closing = ["合计", "", "", "", "1941.25", "", "", ""]
    for note in NOTES:
        wrapped = [""] * 7 + [note]
        table = [head("摘要"), *rows({after: note})]
        table.insert(after + 1, wrapped)
        for lines in (table, [*table, closing]):
            assert booked(read(content(lines))) == BOOKED, note
    assert booked(read(workbook(table), ".xlsx")) == BOOKED


@pytest.mark.parametrize("after", [3, 6])
@pytest.mark.parametrize("beside", [{2: "有限公司"}, {0: "15:00:00"}, {0: "15时00分"}, {0: "15:00:00", 2: "有限公司"}, {2: "0002"}])
def test_a_name_an_account_or_a_clock_wrapped_beside_the_note_changes_no_row(after, beside):
    closing = ["合计", "", "", "", "1941.25", "", "", ""]
    for note in NOTES:
        wrapped = [beside.get(column, "") for column in range(7)] + [note]
        table = [head("摘要"), *rows({after: note})]
        table.insert(after + 1, wrapped)
        for lines in (table, [*table, closing]):
            assert booked(read(content(lines))) == BOOKED, note


def test_a_workbook_reads_alike():
    table = [head("摘要"), *rows({2: NOTES[0], 3: "本表各行均未入账", 5: "上一笔已拒付"})]
    assert booked(read(workbook(table), ".xlsx")) == BOOKED


@pytest.mark.parametrize("cover", [
    "查询编号 CXR20261224 本方资料", "客户号KHR20001 对账单", "打印流水 A1R7 共一页"])
def test_a_number_above_the_header_is_no_row_and_withholds_nothing(cover):
    """These held the whole table: an R and digits inside a number, beside other words."""
    assert booked(read(content([[cover], head("摘要"), *rows({})]))) == BOOKED


@pytest.mark.parametrize("unread", [
    {4: ""}, {4: "--"}, {4: "79.50元人民币"}, {4: "人民币79.50元"}, {4: "", 5: ""},   # no amount that can be read
    {0: ""}, {0: "无"}, {0: "2026年7月1日星期三"},                                  # no time that can be read
    {3: "另", 5: ""},                                                              # no direction, and no balance that shows it
])
def test_the_note_of_a_row_that_cannot_be_booked_changes_no_other_row(unread):
    """The third row waits for its own cell, whatever its note says; the other five are booked."""
    seen = []
    for note in ["货款", *NOTES]:
        table = rows({3: note})
        for column, value in unread.items():
            table[2][column] = value
        for numbered in (False, True):
            lines = [head("摘要"), *table]
            if numbered:
                lines = [["序号", *lines[0]], *([str(number), *row] for number, row in enumerate(lines[1:], 1))]
            plan = read(content(lines))
            assert booked(plan) == BOOKED[:2] + BOOKED[3:], (note, numbered, outcomes(plan))
            seen.append(outcomes(plan))
    assert seen[2:] == seen[:2] * len(NOTES)


# Other layouts, by hand: 500.00 in, 120.50 out and 79.50 out are booked beside
# one row that lacks its own amount or time.
LAYOUTS = {
    "split": ("账号:6200990000000001,户名:合成甲\n交易日期,收入,支出,对方户名,摘要\n",
              ["2026-07-01 10:00:00,500.00,,合成乙,货款", "2026-07-01 11:00:00,,120.50,合成乙,货款",
               "2026-07-01 13:00:00,,79.50,合成乙,货款"],
              ["2026-07-01 12:00:00,,,合成乙,{}", "无,,33.00,合成乙,{}", "2026-07-01 12:00:00,,,,{}"]),
    "split with balance": ("账号:6200990000000001,户名:合成甲\n交易日期,收入,支出,余额,对方户名,摘要\n",
                           ["2026-07-01 10:00:00,500.00,,1500.00,合成乙,货款", "2026-07-01 11:00:00,,120.50,1379.50,合成乙,货款",
                            "2026-07-01 13:00:00,,79.50,1300.00,合成乙,货款"],
                           ["2026-07-01 12:00:00,,,,合成乙,{}", "2026-07-01 12:00:00,,,1379.50,,{}"]),
    "flag": ("账号:6200990000000001,户名:合成甲\n交易日期,借贷标志,交易金额,对方户名,摘要\n",
             ["2026-07-01 10:00:00,贷,500.00,合成乙,货款", "2026-07-01 11:00:00,借,120.50,合成乙,货款",
              "2026-07-01 13:00:00,借,79.50,合成乙,货款"],
             ["2026-07-01 12:00:00,,,合成乙,{}", "无,,33.00,合成乙,{}"]),
    "payer and payee": ("付款账号,付款户名,收款账号,收款户名,交易金额,交易时间,摘要\n",
                        [f"6200990000000001,合成甲,6200990000000002,合成乙,{amount},2026-07-01 1{hour}:00:00,货款"
                         for hour, amount in enumerate(("500.00", "120.50", "79.50"))],
                        ["6200990000000001,合成甲,6200990000000002,合成乙,33.00元,无,{}"]),
}


@pytest.mark.parametrize("layout", LAYOUTS)
def test_the_note_of_such_a_row_changes_no_other_row_in_any_layout(layout):
    top, entries, waiting = LAYOUTS[layout]
    for row in waiting:
        seen = [outcomes(plan) for note in ["货款", *NOTES]
                for plan in [read((top + "\n".join([*entries[:2], row.format(note), entries[2]]) + "\n").encode())]
                if [str(line["amount"]) for line in plan["rows"]] == ["500.00", "120.50", "79.50"]]
        assert len(seen) == 1 + len(NOTES) and all(item == seen[0] for item in seen), row


@pytest.mark.parametrize("line,left", [
    ("注：第3行已拒付", {2, 4, 5, 6, 7}),       # the file's row 3, the second transaction
    ("注：本表各笔均未入账", set()),
    ("本表所列均为申请", set()),
    # The source's own closing lines, their statement under the summary heading.
    ("2026-07-02,制表,本表各笔均未入账", set()),
    ("2026-07-02,制表人,,,共6笔,,,本表各行均未入账", set()),
    ("合计,,,,1941.25,9141.25,,本表所列均为申请", set()),
    ("合计6笔,,,,1941.25,9141.25,,本表所列均为申请", set()),
    ("共6笔,,,,1941.25,9141.25,,本表所列均为申请", set()),
    ("2026-07-02,合计6笔,,,1941.25,9141.25,,本表各行均未入账", set()),
    ("2026-07-02,共6笔,,,1941.25,,,本表各行均未入账", set()),
    ("2026-07-02,制表人,,,620.50,,,本表各行均未入账", set()),
    (f"借方合计,{OWN},,出,1400.00,,CNY,本表各行均未入账", set()),
    (f"期末余额,{OWN},,,,9141.25,CNY,本表各行均未入账", set()),
    (f"打印日期2026-07-02,{OWN},,,6,,,本表各行均未入账", set()),
    (",共6笔,,,1941.25,,,本表各行均未入账", set()),
    (",制表人,,,共6笔,,,本表各行均未入账", set()),
    ("2026-07-02,合 计,,,1941.25,9141.25,,本表各行均未入账", set()),
    ("2026-07-02,借方发生额合计,,,1400.00,,,本表各行均未入账", set()),
    ("温馨提示,,,,,,,本表各行均未入账", set()),
    ("合计 人民币,,,,1941.25,9141.25,,本表各行均未入账", set()),
    ("合 计 人民币,,,,1941.25,9141.25,,本表各行均未入账", set()),
    ("2026-07-02,制表人 张三,,,620.50,,,本表各行均未入账", set()),
    ("制 表 人 张三,,,,,,,本表各行均未入账", set()),
    ("注,,,,,,,第3行已拒付", {2, 4, 5, 6, 7}),
    # Alone under the summary heading, yet opening as a footnote does.
    (",,,,,,,注：本表各行均未入账", set()),
])
def test_a_line_outside_the_transactions_still_says_what_was_not_posted(line, left):
    """The counterexample kept: the source's own statement beside its table."""
    cells = line.split(",")
    plan = read(content([head("摘要"), *rows({}), [*cells, *[""] * (8 - len(cells))]]))
    assert {number for number, (disposition, _) in outcomes(plan).items() if disposition == "accepted"} == left


SERIAL = ["序号", "交易时间", "本方账号", "对方账号", "对方户名", "收付标志", "交易金额", "账户余额", "交易币种", "摘要"]


def numbered(cells=None, line=None, at=7):
    """The ledger with serial numbers and names: ``cells`` replaces some of its third transaction, ``line`` is added."""
    table = [[str(number), *row[:3], "张三商行", *row[3:]] for number, row in enumerate(rows({}), 1)]
    for column, text in (cells or {}).items():
        table[2][column] = text
    if line is not None:
        table.insert(at - 1, [line.get(column, "") for column in range(len(SERIAL))])
    return [SERIAL, *table]


@pytest.mark.parametrize("opening", [
    "本 月 合 计", "本 日 小 计", "期 末 余 额", "期 初 余 额", "账 户 余 额", "人民币 合计", "借方 合计", "本 月 合 计 人民币",
    "借 方 发 生 额 合 计", "合计人民币", "合计人民币:", "本月合计人民币", "合计人民币元", "本月发生额", "借方发生额", "合计支出", "总金额",
    "总收入", "余额合计", "期末账户余额", "7月合计", "2026年7月合计", "合计 人民币", "合计(大写)", "本月累计发生额", "7月份总计",
    "7月份合计", "2026年度合计", "一季度合计", "上月合计", "全年合计", "七月合计", "2026-07合计", "7月1日至7月31日合计", "转入合计",
    "支取合计", "收付合计", "收方合计", "收支发生额", "年初余额", "月末余额", "账面余额", "上页余额", "上月结转", "承上页", "(合计)",
    "【合计】", "*合计", "合计。", "合计CNY", "合计共6笔", "收入笔数", "支出金额", "本页汇总", "本月计"])
def test_a_total_of_the_source_is_known_however_it_is_written(opening):
    """In the serial, time or account column, among the rows or below them, with or without a date."""
    for spelled in {opening, opening.replace(" ", ""), " ".join(opening), opening.replace(" ", "\u3000")}:
        for column in (0, 1, 3):
            for dated in {False, column != 1}:
                line = {**({1: "2026-07-31"} if dated else {}), column: spelled, 6 + dated: "1941.25", 9: "本表各行均未入账"}
                for at in (4, 7):
                    assert booked(read(content(numbered(line=line, at=at)))) == [], (line, at)


@pytest.mark.parametrize("opening", ["以 下 空 白", "制 表 人 张三", "制表人张三", "打印柜员001", "制表单位：某某支行", "共 6 笔", "温 馨 提 示", "注：", "第1页共1页"])
def test_a_footer_is_known_in_a_serial_time_or_account_column(opening):
    for column in (0, 1, 3):
        for at in (4, 7):
            assert booked(read(content(numbered(line={column: opening, 9: "本表各行均未入账"}, at=at)))) == [], (column, at)


ACCOUNTS = ["余额宝", "支付宝余额", "账户余额", "中国银行总金库", "工行总支行", "经办网点", "共6笔代发户", "批量汇总", "备用金", "/"]
PARTIES = ["有限公司", "合计科技公司", "合计人民币收藏公司", "说明书印刷厂", "注册会计师事务所", "打印店", "总额网络公司", "共5笔代发", "余额宝"]
WANTING = {
    "no sum": {6: "", 7: ""}, "zero": {6: "0.00"}, "no amount": {6: ""}, "no time": {1: ""}, "time unknown": {1: "不详"},
    "time in words": {1: "以回单为准"}, "weekday": {1: "2026年7月1日 星期三", 6: ""}, "no direction": {5: ""}, "no own account": {2: "", 6: ""}}


@pytest.mark.parametrize("peer,name", [*((account, "张三商行") for account in ACCOUNTS), *((PEER, name) for name in PARTIES)])
def test_a_transaction_with_such_an_account_or_name_is_no_line_of_the_source(peer, name):
    """What is booked is what the same row books with an ordinary note, wanting a cell, whole or wrapped."""
    def counted(cells, line=None):
        return [booked(read(content(numbered(cells and {**cells, 9: note}, line and {**line, 9: note}))))
                for note in ("货款", "本表各行均未入账", "上一笔已拒付")]
    for wanting, cells in WANTING.items():
        plain, *others = counted({3: peer, 4: name, **cells})
        assert len(plain) >= 5 and others == [plain, plain], wanting
    for column, text in ((3, peer), (4, name)):
        if not text.isdecimal():
            assert counted(None, {column: text}) == [BOOKED] * 3, column


@pytest.mark.parametrize("peer", ["账户余额", "当前余额", "账面余额", "期末余额", "客户小计", "合计", "余额宝"])
def test_an_account_named_like_a_total_in_a_plain_personal_statement_is_a_posting(peer):
    """The own account stands above the header, the rows carry a date and no flag: such a row is a payment to a
    party named so, and its remark speaks for no table."""
    def counted(note, words):
        return booked(read(content([["账号：" + OWN], ["交易日期", "交易金额", "余额", "对方账号", "备注"],
            ["2026-07-01", "-100.00", "900.00", PEER, words], ["2026-07-02", "-20.00", "880.00", peer, note],
            ["2026-07-03", "50.00", "930.00", PEER, ""]])))
    plain = counted("货款", "")
    assert [amount for _, _, amount in plain] == ["100.00", "20.00", "50.00"]
    for note in ("本表各行均未入账", "本表金额单位为万元", "本表交易金额正数表示本方支出，绝对值为分；负数表示本方收入。", "币种：美元", "失败"):
        assert counted(note, "") == counted("货款", note) == counted(note, note) == plain, note


def test_a_footnote_below_a_table_that_begins_with_its_summary_is_read_by_its_own_opening():
    """In the first column too, a line that holds nothing but a remark may go on from the remark above."""
    table = [head("摘要"), *rows({})]
    table = [[row[-1], *row[:-1]] for row in table]
    for footnote, left in (("注：本表各行均未入账", 0), ("本表各行均未入账", 6), ("以上为全部明细", 6)):
        assert len(read(content([*table, [footnote, *[""] * 7]]))["rows"]) == left


FOOT = ["交易时间", "本方账号", "对方账号", "对方户名", "收付标志", "交易金额", "凭证号", "交易渠道", "交易网点", "备注"]


def footed(line):
    """How many of three payments are booked in yuan above ``line``, the page's last."""
    raw = io.StringIO()
    csv.writer(raw).writerows([FOOT, *([f"2026-07-01 1{at}:00:00", OWN, PEER, "合成商行", way, amount, f"90{at}", "柜面", "合成支行", "货款"]
                                       for at, (way, amount) in enumerate(MOVES[:3])), line])
    plan = table_import.parse(raw.getvalue().encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
    # A line that names another currency leaves theirs open: they count, in none (ruling of 2026-12-24).
    open_ = {row["currency"] for row in plan["rows"]} in ({""}, {table_import._FLAG_WITHOUT_CURRENCY})
    assert not re.search("币.*美元|金额.*美元|USD", "".join(line)) or len(plan["rows"]) >= 3 or not plan["rows"]
    assert open_ or {row["currency"] for row in plan["rows"]} <= {"CNY"}
    return sum(row["currency"] == "CNY" for row in plan["rows"])


@pytest.mark.parametrize("statement,booked", [
    ("币种：美元", 0), ("本表币种为美元", 0), ("以上金额均为美元", 0), ("负数表示收入，正数表示支出", 0), ("本表各行均未入账", 0),
    ("本表仅为付款申请，不作为到账依据", 0), ("上一笔交易已被拒绝", 0), ("以上第2行交易失败", 2), ("单位：万元", 0), ("本表金额以万元列示", 0)])
def test_a_statement_alone_below_the_last_payment_holds_in_any_column_but_the_parties_own(statement, booked):
    """The source writes it wherever its page has room, with or without a day; in the remark it may be a wrapped remark."""
    for heading in ("对方户名", "收付标志", "凭证号", "交易渠道", "交易网点", "备注"):
        line = [statement if name == heading else "" for name in FOOT]
        # Alone on its line a currency stated in the remarks may be the table's (ruling of 2026-12-25): the rows count, open.
        alone = 0 if "美元" in statement else 3
        assert (footed(line), footed(["2026-07-31", *line[1:]])) == ((alone, 3) if heading == "备注" else (booked, booked)), heading
        if heading != "备注":  # Whatever else the line holds.
            for other, text in (("备注", "制表人：张三"), ("交易网点", "第1页"), ("凭证号", "3笔"), ("交易金额", "630"), ("本方账号", OWN), ("收付标志", "出")):
                if other != heading:
                    assert footed([text if name == other else cell for name, cell in zip(FOOT, line)]) == booked, (heading, other)
    for heading in ("对方户名", "交易网点"):
        for statement in ("币别：美元", "Currency：USD", "开户币种：美元", "注意：以上金额为美元", "（说明）：以上金额为美元", "备注一：以上金额为美元"):
            assert footed([statement if name == heading else "" for name in FOOT]) == 0, statement
    for name in ("美元户", "(美元)", "有限公司", "本田汽车", "单位往来款户", "有限公司：美元户", "户名：美元户"):  # A wrapped name.
        assert footed([name if column == "对方户名" else "" for column in FOOT]) == 3
    # A name and a remark wrapped together, and a row that is a payment, state nothing.
    assert footed(["", "", "", "有限公司", "", "", "", "", "", statement]) == 3
    assert footed(["2026-07-01 15:00:00", OWN, PEER, "", "出", "5.00", "", "合计", statement, ""]) == 4


@pytest.mark.parametrize("heading", ["处理结果", "交易状态", "返回信息"])
def test_the_page_may_say_that_its_payments_failed_and_were_returned(heading):
    """In a payment's own cell 付款失败，款项退回 is a question about that row; in a line of the source's own it holds what it names."""
    body = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"]
    for first in (True, False):
        def line(cells, said):
            return [said, *cells] if first else [*cells, said]

        for said, booked in (("注：本表所列交易均付款失败，款项已退回", 0), ("注：第3行付款失败，款项已退回", 2), ("本表各行均未入账。付款失败的，款项原路退回", 0)):
            for place in (2, 4):  # Between the payments and below them; row 3 is the second payment either way.
                rows = [line([f"2026-07-01 1{at}:00:00", OWN, PEER, way, amount], "成功") for at, (way, amount) in enumerate(MOVES[:3])]
                if place == 2:
                    rows.insert(2, line([""] * 5, said))
                else:
                    rows.append(line([""] * 5, said))
                raw = io.StringIO()
                csv.writer(raw).writerows([line(body, heading), *rows])
                plan = table_import.parse(raw.getvalue().encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True,
                                          _structure_reading=True)
                assert plan["stats"]["ok"] == booked, (first, place, said)


def held(heading, values):
    plan = read(content([head("摘要", status=heading), *rows({}, status=values)]))
    return {number for number, (disposition, _) in outcomes(plan).items() if disposition != "accepted" and number > 1}


@pytest.mark.parametrize("value", ["未入账", "已拒付", "本笔未入账", "本笔交易不成功"])
def test_a_column_of_the_bank_that_reports_the_outcome_holds_its_row(value):
    for heading in ("处理结果", "交易结果", "失败原因", "返回描述", "返回说明", "返回消息", "退回原因", "退汇原因", "拒收原因",
                    "处理说明", "处理意见", "入账说明", "到账说明", "成功与否", "交易反馈", "回执", "交易有效性", "交易情况",
                    "退票理由", "拒付理由", "退回理由"):
        assert held(heading, ["", "", value, "", "", ""]) == {4}, heading


def test_only_a_column_that_reports_the_outcome_holds_its_row():
    """A heading never seen, or one that names the kind of the transaction, says nothing of whether it went through."""
    for value in ("未入账", "本笔未入账", "银行已拒付", "已拒付", "失败", "本笔已撤销", "本笔已作废", "本笔为申请金额", "本笔交易因余额不足未入账",
                  "本表各行均未入账", "上一笔已拒付", "第3行未入账", "ABC20261224R20300107 未入账 货款"):
        for heading in ("核算栏", "交易类型", "业务种类", "交易渠道", "对方户名"):
            assert held(heading, ["", "", value, "", "", ""]) == set(), (heading, value)


@pytest.mark.parametrize("heading", ["备注标识", "附言是否加急", "用途标识", "业务摘要", "交易内容", "业务描述", "客户留言", "付款原因", "付款理由", "附加信息"])
def test_a_heading_that_names_a_note_is_a_note(heading):
    for note in NOTES:
        assert held(heading, ["", "", note, "", "", ""]) == set(), note


def test_an_outcome_cell_reports_its_own_row_only():
    """R4 in an outcome column is the bank's response code, not row 4; 第3行 there is no reference either:
    the row that writes it waits and row 3 is counted."""
    assert held("处理结果", ["R4 拒付", "", "", "", "", ""]) == {2}
    assert held("处理结果", ["", "", "", "", "第3行已拒付", ""]) == {6}


def totals(client, case):
    funds = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["funds"]
    return funds["count"]["upper"], funds["totals"][0]["upper"]


def test_the_case_counts_the_same_and_the_note_stays_on_its_flow(client, make_case):
    counts = []
    for notes in ({}, {2: NOTES[0], 3: "本表各行均未入账", 4: "失败", 6: "上一笔已拒付"}):
        case = make_case(f"Synthetic notes {len(notes)}")
        view = preview(client, case, content([head("摘要"), *rows(notes)]))
        assert complete(client, case, view)["stage"] == "done"
        counts.append(totals(client, case))
        records = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/records").json()["items"]
        assert [record["disposition"] for record in records if record["source_row"] > 1] == ["imported"] * 6
        summaries = {row["amount"]: row["summary"] for row in client.get(f"/api/v1/cases/{case}/flows").json()["items"]}
        assert [summaries[amount] for _, amount in MOVES] == [notes.get(number, "") for number in range(1, 7)]
    assert counts == [(6, "1941.25")] * 2


def former(monkeypatch):
    """The reading before generation 29: every text cell of a transaction row states postings."""
    real = source_posting_scope.PostingEvidence.__init__
    monkeypatch.setattr(source_posting_scope.PostingEvidence, "__init__",
                        lambda self, selection=None, *, notes=False: real(self, selection, notes=True))


def test_an_upgrade_counts_the_rows_again_and_one_click_restores_the_former_revision(
        client, database, make_case, monkeypatch):
    case = make_case("Synthetic case read before generation 29")
    with monkeypatch.context() as old:
        former(old)
        old.setattr(upgrade_reread, "REREAD_GENERATION", 26)
        view = preview(client, case, content([head("摘要"), *rows({2: NOTES[0], 5: NOTES[1]})]))
        assert complete(client, case, view)["stage"] == "done"
    assert totals(client, case) == (4, "620.75")  # 500.00 + 79.50 + 33.00 + 8.25
    before = database.q_raw("select id,amount,payer_account,payee_account from flows where case_id=? order by id", [case])
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert totals(client, case) == (6, "1941.25")
    current = client.get(f"/api/v1/cases/{case}/reread").json()
    assert current["state"] == "current" and current["generation"] == upgrade_reread.REREAD_GENERATION >= 29
    assert (current["summary"]["added"], current["summary"]["by_currency"][0]["added_amount"]) == (2, "1320.50")
    reverted = client.post(f"/api/v1/cases/{case}/reread/revert", json={"expected_revision": current["revert_revision"]})
    assert reverted.status_code == 200 and reverted.json()["state"] == "reverted", reverted.text
    assert database.q_raw("select id,amount,payer_account,payee_account from flows where case_id=? order by id", [case]) == before
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_a_preview_held_by_its_notes_asks_for_a_new_preview(client, database, make_case, monkeypatch):
    """A session prepared before this reading never commits rows its preview did not show."""
    case = make_case("Synthetic session prepared before generation 29")
    with monkeypatch.context() as old:
        former(old)
        view = preview(client, case, content([head("摘要"), *rows({2: NOTES[0]})]))
    assert view["table_summary"]["accepted"] == 5
    [stored] = database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    assert json.loads(stored["request_json"])[table_import.SOURCE_POSTING_HOLDS_KEY]["held"] == [[2, "unknown_status"]]
    import_preview_cache.discard()  # the program that kept the parsed preview has exited
    job = complete(client, case, view)
    assert (job["stage"], job["error_code"]) == ("error", "source_posting_repreview")
    assert database.q_raw("select count(*) n from flows where case_id=?", [case]) == [{"n": 0}]
    again = preview(client, case, content([head("摘要"), *rows({2: NOTES[0]})]))
    assert again["table_summary"]["accepted"] == 6
    assert complete(client, case, again)["stage"] == "done" and totals(client, case) == (6, "1941.25")


@pytest.mark.parametrize("heading", ["备注", "摘要", "用途", "附言"])
def test_a_note_of_a_payer_and_payee_table_never_holds_it_for_a_unit(heading):
    """One payment saying 单位万元 once left a table with both accounts out whole (2026-12-24)."""
    lines = [["交易时间", "付款账号", "收款账号", "交易金额", heading],
             *([f"2026-03-0{day} 10:00:00", OWN, PEER, f"{day}.00", "货款"] for day in range(1, 7))]
    plain = booked(read(content(lines)))
    assert len(plain) == 6
    for note in ("单位万元", "本表以分计", "金额单位：万元"):
        for noted in ({3}, set(range(1, 7))):
            said = [[*line[:-1], note] if number in noted else line for number, line in enumerate(lines)]
            assert booked(read(content(said))) == plain, (heading, note)
