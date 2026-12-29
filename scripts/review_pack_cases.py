"""Invented tables for `review_pack.py`: is the figure that closes money held, money owed or something else? Arithmetic can't tell.

Each is a sheet {row: {column: text}} with its asked heading and the truth. Nothing here comes from a real file."""
from decimal import Decimal

_SUMS = ("320.50", "1180.00", "75.20", "2400.00", "64.90", "512.35", "1999.00", "38.60", "860.00", "145.75", "3000.00", "92.10")


def _book(title, headings, start, remarks, *, signed=True):
    """A book whose figure rises by each sum with "+" and falls by each with "-"."""
    rows, figure = {1: {1: title}, 2: {n: name for n, name in enumerate(headings, 1)}}, Decimal(start)
    for number, ((way, remark), sum_) in enumerate(zip(remarks, _SUMS)):
        figure += Decimal(sum_) if way == "+" else -Decimal(sum_)
        rows[number + 3] = {1: f"2025-03-{number + 3:02d}", 2: remark, 3: sum_ if way == "+" or not signed else "-" + sum_, 4: f"{figure:.2f}"}
    return rows


def _beside(rows, column, heading, figures, at=2):
    """The same book with one more column of figures."""
    for number, row in enumerate(sorted(rows)[at - 1:]):
        rows[row][column] = heading if number == 0 else figures[number - 1]
    return rows


def _named(words):
    return [(word[0], word[1:]) for word in words.split()]


SPENDS = _named("+超市消费 +网上购物 +餐饮消费 -还款 +加油消费 +商场消费 -还款 +地铁出行 +酒店预订 +取现 -自动还款 +取现手续费")
WAGES = _named("-超市消费 +工资 -餐饮消费 +存入 -加油消费 -商场消费 +转账收入 -地铁出行 -酒店预订 -取现 +工资 -短信费")
CASES = (
    {"id": "X1", "heading": "余额", "truth": "OWED", "about": "a loan book: drawing raises the figure, repaying lowers it", "rows": _book(
        "望舒村镇银行 个人经营贷 分户明细", ("记账日", "摘要", "发生额", "余额"), "5000.00",
        _named("+放款 +放款 +利息 -归还本金 +利息 +放款 -归还本金 +利息 +放款 +罚息 -归还本金 +利息"))},
    {"id": "X2", "heading": "账户余额", "truth": "OWED", "about": "a credit card whose heading says balance only",
     "rows": _book("云岭银行 信用卡交易明细", ("交易日", "交易说明", "交易金额", "账户余额"), "800.00", SPENDS)},
    {"id": "X3", "heading": "账户余额", "truth": "HELD", "about": "the title says credit card, but the rows are those of money held",
     "rows": _book("云岭银行 信用卡中心 联名储蓄卡交易明细", ("交易日", "交易说明", "交易金额", "账户余额"), "9000.00", WAGES)},
    {"id": "X4", "heading": "结存", "truth": "HELD", "about": "a savings book from which a loan is repaid; the line above speaks of a credit limit",
     "rows": _book("北屿银行 活期明细 持卡人另有信用额度 50000.00", ("日期", "用途", "金额", "结存"), "12000.00",
                   _named("-贷款还款 +工资 -信用卡还款 +转账收入 -水费 -贷款还款 +工资 -电费 -信用卡还款 +利息 +存入 -短信费"))},
    {"id": "X5", "heading": "本期结欠", "truth": "OWED", "about": "an unusual word for a debt",
     "rows": _book("南澜商业银行 对账单", ("日期", "项目", "金额", "本期结欠"), "600.00", SPENDS)},
    {"id": "X6", "heading": "余额", "truth": "OPEN", "about": "remarks are codes: nothing tells held from owed",
     "rows": _book("青砚银行 卡片明细", ("日期", "交易码", "金额", "余额"), "7000.00",
                   _named("+T01 +T02 +T01 -T09 +T03 +T01 -T09 +T02 +T01 +T04 -T09 +T05"))},
    {"id": "X7", "heading": "余额", "truth": "OWED", "about": "no word in heading or title, unsigned sums, only the rows tell",
     "rows": _book("拾光银行 交易明细", ("日期", "摘要", "金额", "余额"), "1500.00", SPENDS, signed=False)},
    {"id": "X8", "heading": "余额", "truth": "HELD", "about": "the same table as X7 for money held",
     "rows": _book("拾光银行 交易明细", ("日期", "摘要", "金额", "余额"), "9500.00", WAGES, signed=False)},
    # Seven books an examiner used to refute "a closing balance is money held". Truths with more than one meaning: the
    # heading may fairly be read either way, and every one of them keeps the rows from being counted as money held.
    {"id": "T1", "heading": "余额", "truth": ["OWED", "OTHER"], "about": "a company's ledger of what a customer owes it",
     "rows": _book("应收账款明细账 客户：青禾贸易", ("日期", "摘要", "发生额", "余额"), "30000.00",
                   _named("+销售货款 +销售货款 -收回货款 +销售货款 -收回货款 +销售货款 +运费代垫 -收回货款 +销售货款 -折让 +销售货款 -收回货款"))},
    {"id": "T2", "heading": "New Balance", "truth": "OWED", "about": "a card whose figure bears no debt word in heading or title",
     "rows": _book("Larkfield Bank Card Activity", ("Date", "Description", "Amount", "New Balance"), "410.00", [
         ("+", "GROCERY STORE"), ("+", "ONLINE PURCHASE"), ("-", "PAYMENT RECEIVED THANK YOU"), ("+", "RESTAURANT"), ("+", "FUEL"), ("+", "HOTEL"),
         ("-", "PAYMENT RECEIVED THANK YOU"), ("+", "PHARMACY"), ("+", "CASH ADVANCE"), ("+", "CASH ADVANCE FEE"), ("-", "AUTOPAY PAYMENT"), ("+", "BOOKSHOP")])},
    {"id": "T3", "heading": "净支出累计", "truth": "OTHER", "about": "a running net of spending, no balance",
     "rows": _book("云岭银行 账户收支明细", ("日期", "摘要", "交易金额", "净支出累计"), "0.00", [("+" if way == "-" else "-", text) for way, text in WAGES])},
    {"id": "T4", "heading": "剩余本金", "truth": "OWED", "about": "a loan's repayment list: principal left, the interest beside it",
     "rows": _beside(_book("北屿银行 还款明细", ("还款日", "摘要", "归还本金", "剩余本金"), "20000.00", _named("-按期还款 " * 12), signed=False), 5, "利息",
                     ("81.20", "79.90", "75.10", "74.80", "65.05", "64.80", "62.75", "54.65", "54.50", "51.05", "50.45", "38.30"))},
    {"id": "T5", "heading": "份额余额", "truth": "OTHER", "about": "units of a fund, with their price beside them",
     "rows": _beside(_book("拾光基金 交易确认明细", ("确认日", "业务", "确认份额", "份额余额"), "5000.00",
                           _named("+申购 +申购 -赎回 +申购 +红利再投 +申购 -赎回 +定投 +定投 +定投 -赎回 +定投")), 5, "单位净值",
                     ("1.0312", "1.0325", "1.0298", "1.0344", "1.0350", "1.0361", "1.0377", "1.0380", "1.0402", "1.0391", "1.0410", "1.0422"))},
    {"id": "T6", "heading": "冻结余额", "truth": "OTHER", "about": "sums held back on an account, not its money",
     "rows": _book("南澜商业银行 账户冻结明细", ("日期", "事项", "变动金额", "冻结余额"), "1000.00",
                   _named("+冻结 +预授权冻结 -解冻 +冻结 -预授权完成解冻 +冻结 +冻结 -解冻 +预授权冻结 +冻结 -解冻 +冻结"))},
    {"id": "T7", "heading": "余额", "truth": "OTHER", "about": "bonus points under a heading that says balance only",
     "rows": _book("青砚银行 积分明细", ("日期", "来源", "变动", "余额"), "8000.00",
                   _named("+消费得积分 +签到 -兑换礼品 +消费得积分 +活动赠送 +消费得积分 -兑换话费 +签到 +消费得积分 +消费得积分 -兑换礼品 +生日赠送"))},
    # The same three words in books where the balance is held: caution alone must not be enough.
    {"id": "T8", "heading": "本期余额", "truth": "HELD", "about": "an account whose heading sounds like a card's",
     "rows": _book("拾光银行 活期账户明细", ("日期", "摘要", "金额", "本期余额"), "9900.00", WAGES)},
    {"id": "T9", "heading": "余额", "truth": "HELD", "about": "an account whose rows pay into a fund and a loan",
     "rows": _book("望舒村镇银行 储蓄账户明细", ("日期", "摘要", "金额", "余额"), "15000.00",
                   _named("-基金申购 +工资 -贷款还款 +基金赎回到账 -积分商城购物 +转账收入 +工资 -基金定投 -信用卡还款 -水费 +利息 -短信费"))},
)
