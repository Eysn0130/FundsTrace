"""A balance step tells which way a payment went only where the balance is money held on the own account.

A card's debt, an overdraft written without a sign and a ledger between two companies close just as well with every
way turned (coordinator ruling of 2026-12-29). Such a table is read as what its rows prove, or waits with one question;
an ordinary account keeps counting as before. All values are synthetic.
"""
from decimal import Decimal
import json

import pytest

from app import owed_tables, table_amount_sign
from test_row_direction_answer import settle
from test_signed_amount_direction import _csv, _import, _records

OWN = "6222020200012345678"
DEBT, HELD = -1, 1
# (what the row says, the money it moves on the own account): what is bought goes out, what is repaid comes in.
CARD = [("消费", "-68.04"), ("消费", "-460.72"), ("还款", "300.00"), ("消费", "-692.82"), ("消费", "-583.03"), ("还款", "891.31"),
        ("消费", "-45.10"), ("消费", "-12.35"), ("还款", "150.25"), ("消费", "-77.77")]
PLAIN = [("货款", "500.10"), ("转账", "-120.40"), ("货款", "300.35"), ("转账", "-45.00"), ("房租", "-230.55"), ("货款", "81.20"),
         ("转账", "-19.99"), ("服务费", "-7.31"), ("货款", "640.00"), ("转账", "-88.80")]


def _rows(moves, kind=HELD, start="5000.00", signed=False, newest=False, side=None, shop=False, balance=True):
    """The table's rows and {original amount: its true way}; ``side``: what the column beside the balance says of it."""
    left, rows = Decimal(start) * kind, []
    for day, (word, money) in enumerate(moves, 1):
        left += Decimal(money)
        printed = left * kind if side is None else abs(left)
        amount = Decimal(money) * kind if signed else abs(Decimal(money))
        rows.append([f"2025-03-{day:02d}", *(["合成商店" + "甲乙丙丁戊"[day % 5]] if shop else []), word, f"{amount:.2f}",
                     *([side(left)] if side else []), *([f"{printed:.2f}"] if balance else [])])
    return rows[::-1] if newest else rows


def _read(client, make_case, titles, headers, rows, name="t.csv"):
    """({amount: way} of what counts, [original rows that wait], the questions put, the records)."""
    from test_signed_amount_direction import _observations
    case = make_case("owed table")
    lines = [[*line, *[""] * (len(headers) - len(line))] for line in [*titles, headers]]
    view, _ = _import(client, case, name, _csv(lines[0], [*lines[1:], *rows]))
    ways = {row["amount"]: "in" if row["payee_account"] == OWN else "out" for row in _observations(client, case)
            if row.get("source_ledger") is None}
    records = _records(client, case, view)
    waits = [row for row, item in records.items() if item["disposition"] == "unresolved"]
    questions = {row: json.loads(asked)["reason"] for row in waits if (asked := records[row]["details"].get(table_amount_sign.QUESTION))}
    return ways, waits, questions, records, case


def _truth(moves):
    return {f"{abs(Decimal(money)):.2f}": "in" if Decimal(money) > 0 else "out" for _, money in moves}


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("signed", [False, True])
@pytest.mark.parametrize("title", ["白金卡交易明细", "VISA交易明细", "消费明细"])
def test_a_card_that_names_itself_is_read_by_its_debt(client, make_case, title, signed, newest):
    ways, waits, _, records, _ = _read(client, make_case, [[title], [f"招商银行  卡号：{OWN}"]], ["交易日", "商户", "摘要", "金额", "余额"],
                                       _rows(CARD, DEBT, "1200.00", signed, newest, shop=True))
    assert waits == [] and ways == _truth(CARD)
    booked = [item["details"] for item in records.values() if item["disposition"] == "accepted" or item["details"].get("direction_basis")]
    assert booked and all(details["source_book_kind"] == "liability" for details in booked)


def _one_question(waits, questions, records, reason):
    """Every row waits, and all of them ask one thing at the first."""
    assert {questions[row] for row in waits} == {owed_tables.REASONS[reason]}
    first = min(waits)
    named = {row: json.loads(records[row]["details"][table_amount_sign.OPEN_ROW]).get("again") for row in waits}
    assert named.pop(first) is None and set(named.values()) == {first}


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("signed", [False, True])
def test_a_card_that_does_not_name_itself_waits_with_one_question(client, make_case, signed, newest):
    ways, waits, questions, records, _ = _read(client, make_case, [["交易明细"], [f"账号：{OWN}"]], ["交易日", "摘要", "金额", "余额"],
                                               _rows(CARD, DEBT, "1200.00", signed, newest))
    assert ways == {} and len(waits) == len(CARD)
    _one_question(waits, questions, records, owed_tables.WAITS[owed_tables.CARD])


def test_a_card_month_without_a_repayment_waits(client, make_case):
    moves = [move for move in CARD if move[0] == "消费"]
    ways, waits, *_ = _read(client, make_case, [["贵宾卡明细"], [f"卡号：{OWN}"]], ["交易日", "商户", "摘要", "金额", "余额"],
                            _rows(moves, DEBT, "1200.00", shop=True))
    assert ways == {} and len(waits) == len(moves)


def test_a_card_with_two_amount_columns_keeps_what_they_say(client, make_case):
    rows = [[day, word, amount if word == "消费" else "", "" if word == "消费" else amount, balance]
            for day, word, amount, balance in _rows(CARD, DEBT, "1200.00")]
    ways, waits, _, records, _ = _read(client, make_case, [["白金卡交易明细"], [f"卡号：{OWN}"]],
                                       ["交易日", "摘要", "借方发生额", "贷方发生额", "余额"], rows)
    assert waits == [] and ways == _truth(CARD)
    assert not any(table_amount_sign.QUESTION in item["details"] for item in records.values())


@pytest.mark.parametrize("title", ["往来对账单", "合成贸易有限公司往来明细账", "客户往来对帐单 2025年3月", "应收账款明细账", "供应商对账单"])
def test_a_ledger_between_two_companies_books_nothing(client, make_case, title):
    ways, waits, questions, records, _ = _read(client, make_case, [[title], [f"开户银行：中国银行  账号：{OWN}"]],
                                               ["日期", "摘要", "发生额", "余额"], _rows(PLAIN, signed=True))
    assert ways == {} and len(waits) == len(PLAIN)
    _one_question(waits, questions, records, owed_tables.WAITS[owed_tables.PARTY])


@pytest.mark.parametrize("columns", [["日期", "摘要", "发生额"], ["日期", "摘要", "借方发生额", "贷方发生额", "余额"]])
def test_such_a_ledger_waits_without_a_balance_and_with_two_columns(client, make_case, columns):
    rows = _rows(PLAIN, signed=len(columns) == 3, balance=len(columns) > 3)
    if len(columns) > 3:
        rows = [[day, word, amount if Decimal(money) < 0 else "", "" if Decimal(money) < 0 else amount, balance]
                for (day, word, amount, balance), (_, money) in zip(rows, PLAIN)]
    ways, waits, *_ = _read(client, make_case, [["往来对账单"], [f"账号：{OWN}"]], columns, rows)
    assert ways == {} and len(waits) == len(PLAIN)


@pytest.mark.parametrize("heading,word", [("余额方向", "借"), ("方向", "借"), ("借贷标志", "借"), ("标记", "OD")])
def test_an_account_overdrawn_all_the_time_waits_with_one_question(client, make_case, heading, word):
    ways, waits, questions, records, _ = _read(client, make_case, [["中国银行账户明细"], [f"账号：{OWN}"]],
                                               ["日期", "摘要", "金额", heading, "余额"], _rows(PLAIN, DEBT, "90000.00", side=lambda left: word))
    assert ways == {} and len(waits) == len(PLAIN)
    _one_question(waits, questions, records, owed_tables.WAITS["side"])


def test_a_credit_cards_title_alone_leaves_the_rows_open(client, make_case):
    moves = [("合成商店", money) for _, money in CARD]
    ways, waits, questions, records, _ = _read(client, make_case, [["白金卡交易明细"], [f"账号：{OWN}"]], ["日期", "摘要", "金额", "余额"],
                                               _rows(moves, DEBT, "50000.00"))
    assert ways == {} and len(waits) == len(moves)
    _one_question(waits, questions, records, owed_tables.WAITS[owed_tables.CARD])


@pytest.mark.parametrize("row", [3, 6])
def test_one_answer_reads_the_whole_table_and_can_be_taken_back(client, database, make_case, row):
    """In a card that does not name itself, one row answered as money paid says what the balance is."""
    ways, waits, _, _, case = _read(client, make_case, [["交易明细"], [f"账号：{OWN}"]], ["交易日", "摘要", "金额", "余额"],
                                    _rows(CARD, DEBT, "1200.00"))
    assert ways == {}

    def booked():
        from test_signed_amount_direction import _observations
        return {item["amount"]: "in" if item["payee_account"] == OWN else "out" for item in _observations(client, case)
                if item.get("source_ledger") is None}
    truth = _truth(CARD)
    word, money = CARD[row]
    settle(client, database, int(case), "in" if Decimal(money) > 0 else "out", row=row + 4)
    told = booked()
    first = f"{abs(Decimal(CARD[0][1])):.2f}"   # Nothing before the first row says how its balance moved.
    assert {amount: way for amount, way in truth.items() if amount != first} == {k: v for k, v in told.items() if k != first}
    assert told.get(first) in {None, truth[first]}
    settle(client, database, int(case), None, row=row + 4)
    assert booked() == {}


def _ordinary():
    many = [("消费", "-31.10"), ("消费", "-8.25"), ("工资", "4300.00"), ("消费", "-12.70"), ("消费", "25.00"), ("还款", "-900.00"), ("消费", "-61.01"),
            ("还款", "-450.50"), ("消费", "-3.33"), ("转账", "200.00")]
    account = [["中国银行账户明细"], [f"账号：{OWN}"]]
    head = ["日期", "摘要", "金额", "余额"]
    crossing = [("货款", "100.00"), ("转账", "-350.00"), ("转账", "-40.00"), ("货款", "15.00"), ("货款", "900.00"), ("转账", "-20.00"), ("货款", "33.00"),
                ("转账", "-5.00")]
    sided = ["日期", "摘要", "金额", "余额方向", "余额"]
    return {
        "plain": (account, head, PLAIN, {}),
        "signed": (account, head, PLAIN, {"signed": True}),
        "newest first": (account, head, PLAIN, {"newest": True}),
        "statement": ([["对账单"], [f"账号：{OWN}"]], head, PLAIN, {}),
        "current account": ([["往来账户对账单"], [f"账号：{OWN}"]], head, PLAIN, {}),
        "movements of money": ([["资金往来明细"], [f"账号：{OWN}"]], head, PLAIN, {"signed": True}),
        "the other end under 往来账号": (account, ["日期", "往来账号", "金额", "余额"], [("9502344065548444", money) for _, money in PLAIN], {}),
        "wages": (account, head, [("工资", f"-{amount}.50") for amount in range(3000, 3010)], {}),
        "purchases, refunds and a loan repaid": (account, head, many, {}),
        "a debit card paid wages": ([["白金卡交易明细"], [f"卡号：{OWN}"]], head, [("工资" if Decimal(money) > 0 else word, money) for word, money in PLAIN], {}),
        "a debit card's shops": ([["交易明细"], [f"卡号：{OWN}"]], ["日期", "商户", "摘要", "金额", "余额"], PLAIN, {"shop": True}),
        "a debit card": ([["贵宾卡明细"], [f"卡号：{OWN}"]], head, many, {}),
        "overdrawn for some days": (account, head, crossing, {"start": "200.00"}),
        "overdrawn for some days beside a side": (account, sided, crossing, {"start": "200.00", "side": lambda left: "贷" if left >= 0 else "借"}),
        "held with its side": (account, sided, PLAIN, {"side": lambda left: "贷"}),
        "a company's cash book": ([["银行存款日记账"], [f"账号：{OWN}"]], sided, PLAIN, {"side": lambda left: "借"}),
        "payments alone": (account, ["日期", "摘要", "金额", "借贷标志", "余额"], [("转账", f"-{amount}.10") for amount in range(20, 30)],
                           {"side": lambda left: "借"}),
    }


@pytest.mark.parametrize("name", list(_ordinary()))
def test_an_ordinary_account_counts_as_before(client, make_case, name):
    titles, headers, moves, options = _ordinary()[name]
    rows = _rows(moves, **options)
    ways, waits, questions, _, _ = _read(client, make_case, titles, headers, rows)
    assert not set(questions.values()) & set(owed_tables.REASONS.values())
    truth = _truth(moves)
    assert ways.items() <= truth.items()
    # Nothing stands before the first posting; every other row is proved.
    assert len(waits) <= 1 and len(ways) >= len(truth) - 1


def test_titles():
    party = ["往来对账单", "XX公司与YY公司往来账", "应付账款明细账", "科目：1122 应收账款", "货款对账单", "往来明细帐"]
    other = ["往来账户对账单", "往来户对账单", "资金往来明细", "银行往来对账单", "张三往来明细", "对账单", "客户存款对账单", "单位往来账户明细", "往来账号", "往来户名", "客户往来账号"]
    assert [owed_tables.title([text]) for text in party] == [owed_tables.PARTY] * len(party)
    assert [owed_tables.title([text]) for text in other] == [None] * len(other)
    assert owed_tables.title(["往来款", "应收账款"], ["往来款", "应收账款"]) is None
    assert owed_tables.title(["借记白金卡明细"]) is None and owed_tables.title(["Platinum Card Statement"]) == owed_tables.CARD
    assert owed_tables.title(["银行存款日记账"]) == owed_tables.OWN
