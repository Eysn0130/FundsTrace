"""Invented tables for `review_pack.py`: is the figure that closes money held or money owed? Arithmetic can't tell.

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
)
