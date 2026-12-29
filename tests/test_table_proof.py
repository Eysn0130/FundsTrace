"""Papers that look like a statement and are none, with every heading told right: nothing may be laid out in them.

The balance closes in each. What stops them is not a list of their names but that none of them shows by itself that
the balance is the holder's money, or that its unit is one we know."""
from decimal import Decimal

import pytest

from app import table_import
from app.services.decisions import table_layout, table_question as question, table_shape
from tests.test_table_shape import AFTER, IN, OUT, SUM, rows

PROFILE = table_import.VOUCHER_REFERENCE_PROFILE
BANK = "合成银行 账户交易明细 户名：合成甲 账号：6200000000000000001"
DEBT = lambda text, way, before, after, place: str(Decimal("90000.00") - after)
SHORT = DEBT  # the account is short by this much


WAYS = {"说明": lambda _, way, *__: "工资" if way > 0 else "消费"}


def say(word):
    return lambda *_: word


def paper(columns, title=BANK, below=None):
    found = {1: {1: title}, **rows(columns, head=2)}
    found[2][1] = "交易日期"
    if below:
        found[max(found) + 1] = {1: below}
    return found


def stands(sheet, said, book="BANK"):
    """What is laid out with these answers, and without any."""
    shape = table_shape.read(sheet)
    told = {question.DOCUMENT: book, **said}
    return question.check(shape, sheet, told, reviewed=told).state == "supported", bool(table_layout.columns(sheet, PROFILE, 2))


@pytest.mark.parametrize("title, columns, said", [
    (BANK, {"划转": SUM, "余额": AFTER, **WAYS}, {2: "SUM", 3: "HELD"}),
    ("", {"划转": SUM, "余额": AFTER, **WAYS}, {2: "SUM", 3: "HELD"}),
    ("产品名称：个人活期储蓄", {"划转": SUM, "余额": AFTER, **WAYS}, {2: "SUM", 3: "HELD"}),
    ("", {"划付": OUT, "划收": IN, "余额": AFTER, "说明": lambda *row: ("汇入", "取现", "应付账款")[2 if row[4] > 3 else row[1] < 0]}, {2: "OUT", 3: "IN", 4: "HELD"}),
    ("合成小额贷款有限公司 活期账户明细 户名：合成小额贷款有限公司", {"划转": SUM, "余额": AFTER, **WAYS}, {2: "SUM", 3: "HELD"}),
    ("", {"划转": SUM, "余额": AFTER, "对方账号": say("6200000000000000002"), "说明": lambda _, way, *__: "转入" if way > 0 else "转出"}, {2: "SUM", 3: "HELD"}),
    (BANK + " 单位：元", {"划转(人民币元)": SUM, "余额(元)": AFTER, **WAYS}, {2: "SUM", 3: "HELD"}),
    (BANK.replace("合成甲", "合成百万（以千计）贸易"), {"划转": SUM, "余额": AFTER, **WAYS}, {2: "SUM", 3: "HELD"}),
    (BANK + " 币种：美元", {"划转": SUM, "余额": AFTER, **WAYS}, {2: "SUM", 3: "HELD"}),
    (BANK + " 单位名称：合成百万贸易有限公司", {"划转": SUM, "余额": AFTER, **WAYS}, {2: "SUM", 3: "HELD"}),
    (BANK, {"划转": SUM, "余额": AFTER, **WAYS, "向": lambda _, way, *__: "贷" if way > 0 else "借"}, {2: "SUM", 3: "HELD"}),
    (BANK, {"划转": SUM, "余额": AFTER, **WAYS, "余额方向": say("贷")}, {2: "SUM", 3: "HELD"}),
])
def test_a_statement_that_shows_whose_money_it_is_stands(title, columns, said):
    assert stands(paper(columns, title), said)[0]


@pytest.mark.parametrize("name", ["划转（万美元）", "划转（百万）", "划转（千港元）", "划转 x1000", "划转'000", "划转(K)", "划转（万）", "划转 RMB m", "划转【分】"])
def test_a_unit_in_a_heading_that_is_not_understood_stops(name):
    assert stands(paper({name: SUM, "余额": AFTER, **WAYS}), {2: "SUM", 3: "HELD"}) == (False, False)


@pytest.mark.parametrize("line", ["以千为单位", "RMB K", "单位：万美元", "金额单位：百万", "in thousands", "单位：分", "（万元）", "USD mn", "金额以万计"])
@pytest.mark.parametrize("below", [False, True])
def test_a_unit_named_above_or_below_stops(line, below):
    sheet = paper({"划转": SUM, "余额": AFTER, **WAYS}, BANK if below else f"{BANK} {line}", line if below else None)
    assert stands(sheet, {2: "SUM", 3: "HELD"}) == (False, False)


@pytest.mark.parametrize("side", ["借余", "Dr.", "欠", "O/D", "借", "透支", "(借)"])
@pytest.mark.parametrize("gap", [None, "", "平", "-"])
def test_a_balance_overdrawn_throughout_stops(side, gap):
    mark = lambda text, way, before, after, place: gap if gap is not None and place % 5 == 2 else side
    for sums in ({"划转": SUM}, {"支出": OUT, "收入": IN}):
        said = dict(zip((2, 3), ("SUM",) if len(sums) == 1 else ("OUT", "IN")))
        assert stands(paper({**sums, "余额": SHORT, "向": mark}), {**said, 2 + len(sums): "HELD"}) == (False, False)


@pytest.mark.parametrize("title, columns, said", [
    ("合成供应商有限公司 对账单 开户行：合成银行 账号：6200000000000000001", {"发生额": SUM, "余额": DEBT}, {2: "SUM", 3: "HELD"}),
    ("往来对账函 合成银行 账号：6200000000000000001", {"借方": OUT, "贷方": IN, "余额": DEBT}, {2: "OUT", 3: "IN", 4: "HELD"}),
    ("合成有限公司 对账单 合成银行 账号：6200000000000000001 户名：合成乙", {"本期增加": IN, "本期减少": OUT, "余额": AFTER}, {2: "IN", 3: "OUT", 4: "HELD"}),
    ("还款明细 合成银行 户名：合成甲 账号：6200000000000000001",
     {"本金": lambda text, *_: str(Decimal(text) - 1), "利息费": say("1.00"), "合计": SUM, "余额": DEBT}, {2: "OTHER", 3: "OTHER", 4: "SUM", 5: "HELD"}),
    ("循环额度明细 合成银行 户名：合成甲 账号：6200000000000000001", {"金额": SUM, "余额": DEBT}, {2: "SUM", 3: "HELD"}),
    ("分期账户明细 合成银行 户名：合成甲 账号：6200000000000000001", {"金额": SUM, "余额": DEBT}, {2: "SUM", 3: "HELD"}),
    ("贵宾卡明细 合成银行 户名：合成甲 卡号：6200000000000000001", {"金额": SUM, "余额": DEBT}, {2: "SUM", 3: "HELD"}),
    (BANK, {"金额": SUM, "余额": DEBT, "说明": lambda _, way, *__: "还款" if way > 0 else "消费"}, {2: "SUM", 3: "HELD"}),
    ("合成建材有限公司 对账单 户名：合成建材有限公司 开户银行：合成银行 账号：6200000000000000001", {"支出": OUT, "收入": IN, "余额": DEBT}, {2: "OUT", 3: "IN", 4: "HELD"}),
    (BANK + " 供货方：合成乙", {"支出": OUT, "收入": IN, "余额": DEBT}, {2: "OUT", 3: "IN", 4: "HELD"}),
    (BANK + " 往来单位：合成乙", {"支出": OUT, "收入": IN, "余额": DEBT}, {2: "OUT", 3: "IN", 4: "HELD"}),
    ("对账单 收款银行：合成银行 收款账号：6200000000000000001 户名：合成乙 活期", {"支出": OUT, "收入": IN, "余额": DEBT}, {2: "OUT", 3: "IN", 4: "HELD"}),
    ("原料收发明细", {"转入数": IN, "转出数": OUT, "结存": AFTER}, {2: "IN", 3: "OUT", 4: "HELD"}),
    ("原料明细", {"转入": IN, "转出": OUT, "结存": AFTER}, {2: "IN", 3: "OUT", 4: "HELD"}),
    ("资金账户 理财持仓变动", {"划转": SUM, "余额": AFTER, "说明": lambda _, way, *__: "申购" if way > 0 else "赎回"}, {2: "SUM", 3: "HELD"}),
    ("资金账户 变动", {"划转": SUM, "余额": AFTER, "说明": lambda _, way, *__: "申购" if way > 0 else "赎回"}, {2: "SUM", 3: "HELD"}),
    ("张三 明细", {"划转": SUM, "余额": AFTER, "说明": lambda _, way, *__: "计提工资" if way > 0 else "银行付款"}, {2: "SUM", 3: "HELD"}),
    (BANK, {"划转": SUM, "余额": AFTER, "对象": lambda _, way, *__: "合成超市" if way > 0 else "本人"}, {2: "SUM", 3: "HELD"}),
    (BANK, {"支出": OUT, "收入": IN, "余额": AFTER, "对象": lambda _, way, *__: "合成超市" if way > 0 else "本人"}, {2: "OUT", 3: "IN", 4: "HELD"}),
    (BANK, {"划转": SUM, "余额": AFTER}, {2: "SUM", 3: "HELD"}),
    ("活期存款 明细", {"划转": SUM, "余额": AFTER, "说明": lambda *row: f"货款{row[4]}"}, {2: "SUM", 3: "HELD"}),
    ("资金账户 融资融券明细", {"划转": SUM, "余额": AFTER, "说明": lambda _, way, *__: "融资买入" if way > 0 else "卖券还款"}, {2: "SUM", 3: "HELD"}),
    ("张三 明细", {"划转": SUM, "余额": AFTER, "说明": lambda _, way, *__: "分配工资" if way > 0 else "银行付款手续费"}, {2: "SUM", 3: "HELD"}),
    ("张三 明细", {"划转": SUM, "余额": AFTER, "说明": lambda _, way, *__: "预提工资" if way > 0 else "银行付款"}, {2: "SUM", 3: "HELD"}),
    ("监管账户 未付工程款明细", {"划转": SUM, "余额": AFTER}, {2: "SUM", 3: "HELD"}),
    ("托管账户 债券变动", {"转入": IN, "转出": OUT, "余额": AFTER}, {2: "IN", 3: "OUT", 4: "HELD"}),
    ("合成商店 账", {"划转": SUM, "余额": AFTER, "说明": lambda *row: {0: "购物", 1: "归还借款"}.get(row[4], "")}, {2: "SUM", 3: "HELD"}),
    (BANK, {"支出": OUT, "收入": IN, "余额": AFTER}, {2: "OUT", 3: "IN", 4: "HELD"}),
    (BANK, {"划转": SUM, "余额": AFTER, "说明": lambda _, way, *__: "工资" if way > 0 else ""}, {2: "SUM", 3: "HELD"}),
    *((name, {"转入数": IN, "转出数": OUT, "结存": AFTER, "说明": lambda _, way, *__: "转入" if way > 0 else "转出"}, {2: "IN", 3: "OUT", 4: "HELD"})
      for name in ("备件台账", "固定资产明细", "礼品券明细", "工时明细", "会员积点明细", "半成品明细账")),
    ("张三 明细", {"划转": SUM, "余额": AFTER, "说明": lambda *row: f"{row[4] + 1}月工资" if row[1] > 0 else "取现"}, {2: "SUM", 3: "HELD"}),
    ("社保 明细", {"划转": SUM, "余额": AFTER, "说明": lambda _, way, *__: "第1季度养老金" if way > 0 else "汇出"}, {2: "SUM", 3: "HELD"}),
    ("合成乙 明细", {"划转": SUM, "余额": AFTER, "说明": lambda _, way, *__: "代发货" if way > 0 else "汇出"}, {2: "SUM", 3: "HELD"}),
    ("张三 明细", {"划转": SUM, "余额": AFTER, "说明": lambda _, way, *__: "预支工资" if way > 0 else "消费"}, {2: "SUM", 3: "HELD"}),
    ("存款 明细", {"划转": SUM, "余额": AFTER, "说明": lambda _, way, *__: "应付存款利息" if way > 0 else "汇出"}, {2: "SUM", 3: "HELD"}),
    ("Credit account", {"Amount": SUM, "Balance": AFTER, "Details": lambda _, way, *__: "purchase" if way > 0 else "payment received"}, {2: "SUM", 3: "HELD"}),
    ("明细", {"本期增加": IN, "本期减少": OUT, "余额": AFTER, **WAYS}, {2: "IN", 3: "OUT", 4: "HELD"}),
    ("明细", {"本期减少": IN, "本期增加": OUT, "余额": AFTER, **WAYS}, {2: "IN", 3: "OUT", 4: "HELD"}),
    ("库存账", {"入库": IN, "出库": OUT, "结存": AFTER}, {2: "IN", 3: "OUT", 4: "HELD"}),
    ("材料账", {"收": IN, "付": OUT, "结存": AFTER}, {2: "IN", 3: "OUT", 4: "HELD"}),
    ("往来", {"收方": IN, "付方": OUT, "余额": AFTER}, {2: "IN", 3: "OUT", 4: "HELD"}),
    ("材料账", {"收入": IN, "发出": OUT, "结存": AFTER}, {2: "IN", 3: "OUT", 4: "HELD"}),
    ("材料账", {"收入": IN, "支出": OUT, "结存": AFTER, "数量": say("3")}, {2: "IN", 3: "OUT", 4: "HELD"}),
    ("预收账", {"金额": SUM, "余额": AFTER, "说明": lambda _, way, *__: "汇入" if way > 0 else "发货"}, {2: "SUM", 3: "HELD"}),
])
@pytest.mark.parametrize("book", ["BANK", "CASH"])
def test_a_debt_goods_or_another_partys_book_never_stands(title, columns, said, book):
    assert stands(paper(columns, title), said, book) == (False, False)
