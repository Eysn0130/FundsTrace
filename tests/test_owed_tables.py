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


def _one_question(waits, questions, records, reason, *, independent=None):
    """Every row waits, and all of them ask one thing at the first."""
    assert {questions[row] for row in waits} == {owed_tables.REASONS[reason]}
    first = min(waits)
    named = {row: json.loads(records[row]["details"][table_amount_sign.OPEN_ROW]).get("again") for row in waits}
    if reason == owed_tables.WAITS[owed_tables.PARTY]:
        assert named.pop(first) is None and set(named.values()) == {first}
        return
    # Distinct held payments are never duplicate prints. Only rows sharing
    # an evidenced movement or sign convention may have a common question.
    assert set(named.values()) == {None}
    linked = set(waits) - {independent}
    anchor = min(linked)
    assert {row: records[row]["details"].get(table_amount_sign.DIRECTION_ASKED_BY) for row in waits} == {
        row: str(anchor) if row in linked and row != anchor else None for row in waits}


@pytest.mark.parametrize("newest", [False, True])
@pytest.mark.parametrize("signed", [False, True])
def test_a_card_that_does_not_name_itself_waits_with_one_question(client, make_case, signed, newest):
    ways, waits, questions, records, _ = _read(client, make_case, [["交易明细"], [f"账号：{OWN}"]], ["交易日", "摘要", "金额", "余额"],
                                               _rows(CARD, DEBT, "1200.00", signed, newest))
    assert ways == {} and len(waits) == len(CARD)
    _one_question(waits, questions, records, owed_tables.WAITS[owed_tables.CARD],
                  independent=None if signed else (max(waits) if newest else min(waits)))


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
def test_such_a_ledger_without_a_balance_and_with_two_columns(client, make_case, columns):
    rows = _rows(PLAIN, signed=len(columns) == 3, balance=len(columns) > 3)
    if len(columns) > 3:
        rows = [[day, word, amount if Decimal(money) < 0 else "", "" if Decimal(money) < 0 else amount, balance]
                for (day, word, amount, balance), (_, money) in zip(rows, PLAIN)]
    ways, waits, _, records, _ = _read(client, make_case, [["往来对账单"], [f"账号：{OWN}"]], columns, rows)
    if len(columns) == 3:
        assert ways == {} and len(waits) == len(PLAIN)
    else:   # What the original writes as 借 or 贷 counts as written, with one question.
        assert waits == [] and ways == _truth(PLAIN)
        assert sorted(json.loads(asked)["field"] for item in records.values() if (asked := item["details"].get(table_amount_sign.QUESTION))) == [
            "account", "direction"]   # Which way it reads, and whose account stands above it.


@pytest.mark.parametrize("heading,word", [("方向", "借"), ("借贷标志", "借")])
def test_an_account_overdrawn_all_the_time_waits_with_one_question(client, make_case, heading, word):
    ways, waits, questions, records, _ = _read(client, make_case, [["中国银行账户明细"], [f"账号：{OWN}"]],
                                               ["日期", "摘要", "金额", heading, "余额"], _rows(PLAIN, DEBT, "90000.00", side=lambda left: word))
    assert ways == {} and len(waits) == len(PLAIN)
    _one_question(waits, questions, records, owed_tables.WAITS["side"], independent=min(waits))


@pytest.mark.parametrize("heading,word", [("余额方向", "借"), ("标记", "OD")])
def test_a_bank_that_marks_the_balance_overdrawn_settles_the_way(client, make_case, heading, word):
    ways, waits, *_ = _read(client, make_case, [["中国银行账户明细"], [f"账号：{OWN}"]], ["日期", "摘要", "金额", heading, "余额"],
                            _rows(PLAIN, DEBT, "90000.00", side=lambda left: word))
    truth = _truth(PLAIN)
    assert ways.items() <= truth.items() and len(ways) == len(truth) - 1 and len(waits) == 1   # Nothing stands before the first.


def test_without_a_banks_title_such_a_mark_asks(client, make_case):
    ways, waits, *_ = _read(client, make_case, [["明细"], [f"账号：{OWN}"]], ["日期", "摘要", "金额", "余额方向", "余额"],
                            _rows(PLAIN, DEBT, "90000.00", side=lambda left: "借"))
    assert ways == {} and len(waits) == len(PLAIN)


def test_a_credit_cards_title_alone_leaves_the_rows_open(client, make_case):
    moves = [("合成商店", money) for _, money in CARD]
    ways, waits, questions, records, _ = _read(client, make_case, [["白金卡交易明细"], [f"账号：{OWN}"]], ["日期", "摘要", "金额", "余额"],
                                               _rows(moves, DEBT, "50000.00"))
    assert ways == {} and len(waits) == len(moves)
    _one_question(waits, questions, records, owed_tables.WAITS[owed_tables.CARD], independent=min(waits))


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
    own = ["银行存款日记账", "合成贸易有限公司 银行存款明细账", "合成贸易有限公司银行存款日记账", "科目：1002 银行存款", "现金日记账", "银行存款明细帐", "银行日记账", "存款日记账", "中国银行日记账",
           "本单位银行存款明细账", "人民币银行存款明细账", "工程项目银行存款明细账", "2025年度银行存款明细账", "我司银行存款明细账", "基本户银行存款明细账",
           "财务部银行存款总账", "本单位银行存款日记账", "募集资金专用银行存款账", "美元银行存款明细账", "2025年1-12月银行存款明细账",
           "城南花园项目部银行存款明细账", "銀行存款明細賬", "银 行 存 款 明 细 账", "银行存款 明细账", "编制单位：合成贸易有限公司 2025年度银行存款总账"]
    assert [owed_tables.title([text]) for text in own] == [owed_tables.OWN] * len(own)
    either = ["中国银行存款明细账", "建设银行存款明细账", "合成贸易有限公司招商银行存款总账", "杭州银行存款账", "某某银行存款明细账", "HSBC银行存款明细账", "临溪银行股份有限公司银行存款账", "西部银行存款总账",
              "日本银行存款明细账", "临溪农商行股份有限公司银行存款明细账", "临溪县信用合作联社银行存款明细账", "临溪村镇有限责任公司银行存款明细账", "财务公司银行存款明细账",
              "临溪集团财务有限公司银行存款明细账", "临溪信托有限公司银行存款总账", "临溪证券股份有限公司银行存款账", "临溪支付有限公司银行存款明细账", "银行存款-招商银行 明细账", "银行存款（招商银行）明细账", "银行存款三栏明细账", "银行存款多栏账", "银行存款台账",
              "银行存款明细表", "招商银行银行存款明细账", "中国银行虚构支行银行存款明细账", "合成贸易有限公司临溪银行存款明细账", "银行存款", "本单位银行存款明细"]
    assert [owed_tables.title([text]) for text in either] == [owed_tables.BOOK] * len(either)
    assert not any(owed_tables.names_bank([text]) for text in (*own, *either))
    assert owed_tables.title(["张三银行存款明细账", "户名：张三"]) == owed_tables.OWN and owed_tables.title(["张三银行存款明细账"]) == owed_tables.BOOK
    assert owed_tables.title(["临溪银行存款明细账", "单位名称：临溪银行"]) == owed_tables.BOOK
    assert owed_tables.title(["临溪农商行股份有限公司银行存款明细账", "单位名称：临溪农商行股份有限公司"]) == owed_tables.BOOK
    assert owed_tables.title(["付款方式：银行存款"]) is None and owed_tables.title(["银行存款对账单"]) is None
    bank = ["对公账户明细账", "招商银行银行存款账户明细账", "银行存款对账单", "分户账"]
    assert not {owed_tables.title([text]) for text in bank} & {owed_tables.OWN, owed_tables.DIARY, owed_tables.BOOK}
    assert owed_tables.title(["日记账"]) == owed_tables.DIARY and owed_tables.title(["明细账"]) == owed_tables.BOOK


SIDES = ("借方", "贷方")


@pytest.mark.parametrize("title,own", [
    ("本单位银行存款明细账", True), ("人民币银行存款明细账", True), ("工程项目银行存款明细账", True), ("2025年度银行存款明细账", True),
    ("建设银行存款明细账", False), ("某某银行存款明细账", False), ("临溪农商行股份有限公司银行存款明细账", False), ("银行存款-招商银行 明细账", False), ("银行存款台账", False), ("中国银行存款明细账", False), ("银行存款", False), ("本单位银行存款明细", False)])
def test_the_words_before_a_companys_bank_ledger_never_turn_it_in_silence(client, make_case, title, own):
    """借 is money received in a company's ledger, where nothing before 银行存款 can be a bank's name; anything else leaves it open, and
    the word 银行存款 alone never shows that a bank printed the table."""
    headers, rows = _split(PLAIN, balance=False)
    headers = [*headers, "对方户名", "对方账号", "凭证号"]
    rows = [[*row, "北屿纺织有限公司", "8203612129589877", f"记-{number}"] for number, row in enumerate(rows, 1)]
    ways, waits, _, records, _ = _read(client, make_case, [[title], ["公司：临溪纺织有限公司", f"银行账号：{OWN}"]], headers, rows)
    asked = [json.loads(question)["reason"] for item in records.values() if (question := item["details"].get(table_amount_sign.QUESTION))]
    if own:
        assert waits == [] and ways == _truth(PLAIN) and asked == []
    else:
        _counted_with_one_question(ways, waits, records, _truth(PLAIN), owed_tables.WAITS[owed_tables.BOOK])


def _split(moves, received="借方", headings=SIDES, extra=(), **options):
    """(headers, rows) of a ledger with two sides, where ``received`` is the one that takes money in."""
    rows = []
    for (word, money), row in zip(moves, _rows(moves, **{**options, "newest": False})):
        first = (Decimal(money) > 0) == (received == SIDES[0])
        rows.append([row[0], word, row[2] if first else "", "" if first else row[2], *extra, *row[3:]])
    if options.get("newest"):
        rows.reverse()
    return ["日期", "摘要", *headings, *(["方向"] if extra else []), *(["余额"] if options.get("balance", True) else [])], rows


@pytest.mark.parametrize("title,received,options", [
    ("银行存款日记账", "借方", {}),
    ("合成贸易有限公司 银行存款明细账", "借方", {"newest": True}),
    ("银行存款日记账", "借方", {"headings": ("借方发生额", "贷方发生额")}),
    ("银行存款日记账", "借方", {"extra": ("借",)}),
    ("银行存款日记账", "借方", {"balance": False}), ("银行日记账", "借方", {"balance": False}),
    ("科目：1002 银行存款", "借方", {"balance": False}),
    ("日记账", "借方", {}), ("银行日记账", "借方", {}), ("基本存款账户", "借方", {}),
    ("分户账", "贷方", {}), ("对公账户明细账", "贷方", {}), ("中国银行存款明细账", "贷方", {}), ("银行存款对账单", "贷方", {"newest": True}),
    ("明细账", "贷方", {}), ("银行存款日记账", "贷方", {}), ("", "贷方", {}),
    ("分户账", "贷方", {"balance": False}), ("银行存款对账单", "贷方", {"balance": False}),
    ("中国银行存款明细账", "借方", {}),
])
def test_the_balance_or_the_title_tells_which_side_is_money_received(client, make_case, title, received, options):
    ways, waits, *_ = _read(client, make_case, [[title], [f"账号：{OWN}"]], *_split(PLAIN, received, **options))
    assert waits == [] and ways == _truth(PLAIN)


@pytest.mark.parametrize("line", ["公司：临溪纺织有限公司", "编制单位：临溪纺织有限公司", "单位：临溪纺织有限公司"])
@pytest.mark.parametrize("title,own", [("银行日记账", True), ("明细账", False)])
def test_a_cash_book_under_its_companys_line(client, make_case, title, own, line):
    """Without a balance the title proves the side, or one question covers the table. Where the line is still taken for a
    unit of the amounts, the rows wait; they are never counted the wrong way in silence."""
    headers, rows = _split(PLAIN, balance=False)
    headers, rows = [*headers, "对手方名称", "对手方账号"], [[*row, "北屿纺织有限公司", "8203612129589877"] for row in rows]
    ways, waits, _, records, _ = _read(client, make_case, [[title], [line, f"银行账号：{OWN}"]], headers, rows)
    if waits:
        assert ways == {} and not line.startswith("公司")
    elif own:
        assert ways == _truth(PLAIN) and not any(table_amount_sign.QUESTION in item["details"] for item in records.values())
    else:
        _counted_with_one_question(ways, waits, records, _truth(PLAIN), owed_tables.WAITS[owed_tables.BOOK])


def test_a_turned_ledger_says_why(client, make_case):
    *_, records, _ = _read(client, make_case, [["银行存款日记账"], [f"账号：{OWN}"]], *_split(PLAIN))
    booked = [item["details"] for item in records.values() if item["details"].get("direction_basis")]
    assert len(booked) == len(PLAIN) and {(item["direction_basis"], item["sign_convention"]) for item in booked} == {
        (table_amount_sign.BOOK_BASIS, owed_tables.OWN_CONVENTION)}


def test_a_book_of_one_row_goes_by_its_title(client, make_case):
    ways, waits, *_ = _read(client, make_case, [["银行存款日记账"], [f"账号：{OWN}"]], *_split(PLAIN[:1]))
    assert waits == [] and ways == _truth(PLAIN[:1])


def _counted_with_one_question(ways, waits, records, truth, reason):
    """Every row counts as the bank writes it, and the first asks for all."""
    assert waits == [] and ways == {amount: "in" if way == "out" else "out" for amount, way in truth.items()}
    asked = [json.loads(question) for item in records.values() if (question := item["details"].get(table_amount_sign.QUESTION))]
    assert [item["reason"] for item in asked] == [owed_tables.COUNTED[reason]]
    _names_the_row_that_asks(records)


def _names_the_row_that_asks(records):
    """Every other row that counts names the one whose answer it hangs on (read by the confirmed totals)."""
    [asks] = [row for row, item in records.items() if table_amount_sign.QUESTION in item["details"] and item["disposition"] != "unresolved"]
    others = [item["details"] for row, item in records.items() if row != asks and item["disposition"] != "unresolved" and "direction_basis" in item["details"]]
    assert others and {details.get(table_amount_sign.DIRECTION_ASKED_BY) for details in others} == {str(asks)}
    assert table_amount_sign.DIRECTION_ASKED_BY not in records[asks]["details"]


def _booked(client, case):
    from test_signed_amount_direction import _observations
    return {item["amount"]: "in" if item["payee_account"] == OWN else "out" for item in _observations(client, case)
            if item.get("source_ledger") is None}


@pytest.mark.parametrize("title", ["明细账", "日记账", ""])
def test_a_book_that_does_not_say_whose_it_is_counts_and_asks_once(client, database, make_case, title):
    ways, waits, _, records, case = _read(client, make_case, [[title], [f"账号：{OWN}"]], *_split(PLAIN, balance=False))
    _counted_with_one_question(ways, waits, records, _truth(PLAIN), owed_tables.WAITS[owed_tables.BOOK])
    settle(client, database, int(case), "in", row=4)
    assert _booked(client, case) == _truth(PLAIN)
    settle(client, database, int(case), None, row=4)
    assert _booked(client, case) == ways


@pytest.mark.parametrize("title,options", [("中国银行账户明细", {}), ("", {"extra": ("借",)}), ("", {}), ("", {"newest": True}), ("明细账", {})])
def test_sides_against_the_balance_never_count_in_silence(client, make_case, title, options):
    ways, waits, _, records, _ = _read(client, make_case, [[title], [f"账号：{OWN}"]], *_split(PLAIN, **options))
    _counted_with_one_question(ways, waits, records, _truth(PLAIN), owed_tables.WAITS[owed_tables.BOOK])


@pytest.mark.parametrize("title", ["银行存款日记账", "明细账"])
@pytest.mark.parametrize("first", [True, False])
def test_sides_half_against_the_balance_wait_or_are_right(client, make_case, title, first):
    """Rows whose balances deny the headings wait by an older rule. What still counts is right by its balance where the
    title names money held, and asks where it does not."""
    headers, rows = _split(PLAIN)
    for row in rows[:6] if first else rows[6:]:
        row[2], row[3] = row[3], row[2]
    ways, waits, _, records, _ = _read(client, make_case, [[title], [f"账号：{OWN}"]], headers, rows)
    truth, asked = _truth(PLAIN), any(table_amount_sign.QUESTION in item["details"] for row, item in records.items() if row not in waits)
    assert waits and len(waits) + len(ways) == len(PLAIN)
    if title == "银行存款日记账":
        assert ways == {amount: truth[amount] for amount in ways}
    else:
        assert asked or not ways


def test_a_flag_against_its_balances_names_the_row_that_asks(client, make_case):
    """As written, with one question for the book, as before (Atlas, 2026-12-24)."""
    rows = [[row[0], row[1], "借" if Decimal(money) > 0 else "贷", *row[2:]] for (_, money), row in zip(PLAIN, _rows(PLAIN))]
    ways, waits, _, records, _ = _read(client, make_case, [[""], [f"账号：{OWN}"]], ["日期", "摘要", "借贷标志", "金额", "余额"], rows)
    assert waits == [] and ways == {amount: "in" if way == "out" else "out" for amount, way in _truth(PLAIN).items()}
    _names_the_row_that_asks(records)


def test_a_loan_named_in_the_title_names_the_row_that_asks(client, make_case):
    *_, records, _ = _read(client, make_case, [["贷款账户明细"], [f"账号：{OWN}"]], ["日期", "摘要", "金额", "余额"], _rows(PLAIN, start="90000.00"))
    _names_the_row_that_asks(records)


NO_SIGN = owed_tables.COUNTED[owed_tables.WAITS["held"]]


def _says_money(records):
    return sum(NO_SIGN in item["details"].get(table_amount_sign.QUESTION, "") for item in records.values()) == 0


@pytest.mark.parametrize("signed", [False, True])
@pytest.mark.parametrize("title", ["购物通账单", "随借随还", ""])
def test_a_debt_under_a_name_nobody_listed_is_never_silent(client, database, make_case, title, signed):
    """No list of debts is whole: without a sign of money held, the table counts and asks once; one answer turns it."""
    moves = [("合成贸易" + "甲乙丙丁戊"[number % 5], money) for number, (_, money) in enumerate(PLAIN)]
    ways, waits, _, records, case = _read(client, make_case, [[title], [f"账号：{OWN}"]], ["日期", "摘要", "金额", "余额"],
                                          _rows(moves, DEBT, "90000.00", signed))
    assert len(waits) <= 1 and not _says_money(records)
    asks = next(row for row, item in records.items() if NO_SIGN in item["details"].get(table_amount_sign.QUESTION, ""))
    _names_the_row_that_asks(records)
    truth = _truth(moves)
    assert all(ways[amount] != truth[amount] for amount in ways)
    settle(client, database, int(case), "in" if Decimal(moves[asks - 4][1]) > 0 else "out", row=asks)
    booked = _booked(client, case)
    assert booked.items() <= truth.items() and len(booked) >= len(truth) - 1


@pytest.mark.parametrize("titles,headers,words", [
    ([["活期存款账户"], [f"账号：{OWN}"]], None, None),
    ([["中国银行账户明细"], ["户名：合成贸易有限公司"], [f"账号：{OWN}"]], None, None),
    ([["明细"], [f"账号：{OWN}"]], None, {2: "存款利息", 5: "工资"}),
    ([["明细"], [f"账号：{OWN}"]], None, {1: "消费", 3: "取现"}),
    ([["明细"]], ["日期", "摘要", "本方账号", "对方户名", "金额", "余额"], None),
    ([["明细"]], ["日期", "摘要", "本方账号", "对方账号", "金额", "余额"], None),
])
def test_a_sign_of_money_held_leaves_nothing_to_ask(client, make_case, titles, headers, words):
    # An own number and the other party in each row are enough only where the table signs its amounts (2026-12-29).
    rows = _rows([((words or {}).get(number, word), money) for number, (word, money) in enumerate(PLAIN)], signed=bool(headers))
    if headers:
        rows = [[*row[:2], OWN, f"95588012345678901{number:02d}" if "对方账号" in headers else "合成贸易有限公司", *row[2:]] for number, row in enumerate(rows)]
    ways, waits, _, records, _ = _read(client, make_case, titles, headers or ["日期", "摘要", "金额", "余额"], rows)
    assert _says_money(records) and len(waits) <= 1 and ways.items() <= _truth(PLAIN).items()


@pytest.mark.parametrize("title", ["", "银行往来", "银行往来账"])
@pytest.mark.parametrize("received", SIDES)
def test_money_drawn_shows_money_held_and_the_steps_whose_word_借_is(client, make_case, title, received):
    """取现 lowers money held in a bank's statement and in a company's book alike; only the steps tell the two apart."""
    moves = [({1: "取现", 3: "取现", 6: "提取现金"}.get(number, word), money) for number, (word, money) in enumerate(PLAIN)]
    ways, waits, *_ = _read(client, make_case, [[title], [f"账号：{OWN}"]], *_split(moves, received))
    assert waits == [] and ways == _truth(moves)


BANK, COMPANY = ["对方账号", "对方户名"], ["对方科目", "凭证号"]


def _each_row(rows, columns, headers):
    """The own number in front of each row, and what the table prints of the other side behind it."""
    told = {"对方账号": lambda row: f"600099000000000{row + 11}", "对方户名": lambda row: f"虚构{row}公司", "对方科目": lambda row: "应收账款",
            "对方单位": lambda row: f"虚构{row}公司", "凭证号": lambda row: f"记-{row + 1}"}
    return ["账号", *headers, *columns], [[OWN, *row, *(told[name](number) for name in columns)] for number, row in enumerate(rows)]


@pytest.mark.parametrize("kind,word,asks", [
    (DEBT, "快捷支付", True), (DEBT, "消费", True), (DEBT, "贷款发放", True), (DEBT, "GROCERY 01", True),
    (HELD, "转账", False), (HELD, "快捷支付", False), (HELD, "付货款", False)])
def test_words_against_the_signs_ask_where_each_row_has_a_number_and_a_party(client, make_case, kind, word, asks):
    """A lender exports its account with the same columns as a bank: what is called spending and comes out as received
    asks. Words that say nothing pass (a named limit)."""
    moves = [(word if money[0] == "-" else "归还本金" if word == "贷款发放" else "转账", money) for _, money in PLAIN]
    headers, rows = _each_row(_rows(moves, kind, signed=True), BANK, ["日期", "摘要", "金额", "余额"])
    _, waits, _, records, _ = _read(client, make_case, [], headers, rows)
    questions = [json.loads(asked)["reason"] for item in records.values() if (asked := item["details"].get(table_amount_sign.QUESTION))]
    assert questions == [owed_tables.COUNTED[owed_tables.WAITS["held"]]] * asks or waits and asks, (questions, waits)


@pytest.mark.parametrize("title,word,back", [
    ("供应商对账单", "转账", "转账"), ("赊账本", "转账", "转账"), ("借据明细", "转账", "转账"), ("账单 花呗", "转账", "转账"),
    ("", "进货", "付款"), ("", "计费", "回款"), ("", "应交租金", "交租")])
def test_a_debt_named_above_or_charged_in_the_rows_asks_in_a_banks_columns(client, make_case, title, word, back):
    moves = [(word if money[0] == "-" else back, money) for _, money in PLAIN]
    headers, rows = _each_row(_rows(moves, DEBT, signed=True), BANK, ["日期", "摘要", "金额", "余额"])
    _, waits, _, records, _ = _read(client, make_case, [[title]] if title else [], headers, rows)
    assert waits or any(table_amount_sign.QUESTION in item["details"] for item in records.values())


def test_a_payers_word_for_what_is_due_among_other_receipts_asks_nothing(client, make_case):
    came = iter(("应交物业费", "货款", "计费", "转账", "工程款", "货款") * 2)
    moves = [("转账" if money[0] == "-" else next(came), money) for _, money in PLAIN]
    headers, rows = _each_row(_rows(moves, HELD, signed=True), BANK, ["日期", "摘要", "金额", "余额"])
    _, waits, _, records, _ = _read(client, make_case, [], headers, rows)
    assert waits == [] and _fields(records) == {}


@pytest.mark.parametrize("balance", [True, False])
@pytest.mark.parametrize("columns", [COMPANY, ["对方单位", "凭证号"], ["对方单位"]])
def test_a_companys_columns_are_no_banks_export(client, make_case, columns, balance):
    headers, rows = _each_row(_split(PLAIN, balance=balance)[1], columns, _split(PLAIN, balance=balance)[0])
    ways, waits, _, records, _ = _read(client, make_case, [], headers, rows)
    if balance and ways == _truth(PLAIN):
        return
    _counted_with_one_question(ways, waits, records, _truth(PLAIN), owed_tables.WAITS[owed_tables.BOOK])


@pytest.mark.parametrize("balance", [True, False])
def test_a_banks_columns_beside_each_own_number_ask_nothing_of_its_sides(client, make_case, balance):
    headers, rows = _split(PLAIN, "贷方", balance=balance)
    headers, rows = _each_row(rows, BANK, headers)
    ways, waits, _, records, _ = _read(client, make_case, [], headers, rows)
    assert waits == [] and ways == _truth(PLAIN) and not any(table_amount_sign.QUESTION in item["details"] for item in records.values())


@pytest.mark.parametrize("count", [2, 3])
def test_a_few_marks_against_the_balance_ask(client, make_case, count):
    headers, rows = _each_row([[*row[:3], "借" if money[0] != "-" else "贷", row[3]] for (_, money), row in zip(PLAIN, _rows(PLAIN[:count]))], BANK,
                              ["日期", "摘要", "金额", "借贷标志", "余额"])
    _, waits, _, records, _ = _read(client, make_case, [], headers, rows)
    assert waits == []
    _names_the_row_that_asks(records)


def test_the_words_of_a_credit_line_are_seen_in_a_column_nobody_reads(client, make_case):
    rows = [[*row, word] for (word, _), row in zip(LINE, _rows([("", money) for _, money in LINE], DEBT, "1200.00"))]
    ways, waits, *_ = _read(client, make_case, [["账户明细"], [f"账号：{OWN}"]], ["日期", "摘要", "金额", "余额", "业务情形"], rows)
    assert ways == {} and len(waits) == len(LINE)


LINE = [("提款", "-5000.10"), ("归还", "1200.40"), ("提款", "-310.00"), ("归还", "45.00"), ("提款", "-2230.55"), ("归还", "19.99"),
        ("提款", "-640.00"), ("归还", "88.80"), ("提款", "-77.70"), ("归还", "901.25")]


@pytest.mark.parametrize("signed", [False, True])
def test_a_credit_line_is_known_by_what_raises_its_balance(client, database, make_case, signed):
    """提款 raises what is owed and 归还 lowers it: the rows wait with one question, whose answer settles them all."""
    ways, waits, questions, _, case = _read(client, make_case, [["账户明细"], [f"账号：{OWN}"]], ["日期", "摘要", "金额", "余额"],
                                            _rows(LINE, DEBT, "1200.00", signed))
    assert ways == {} and len(waits) == len(LINE)
    assert set(questions.values()) == {owed_tables.REASONS[owed_tables.WAITS[owed_tables.CARD]]}
    settle(client, database, int(case), "in", row=5)
    booked, truth = _booked(client, case), _truth(LINE)
    assert len(booked) >= len(LINE) - 1 and booked == {amount: truth[amount] for amount in booked}


@pytest.mark.parametrize("signed", [False, True])
def test_the_same_words_on_money_held_ask_nothing(client, make_case, signed):
    """There 提款 lowers the balance, and so does a loan paid back."""
    moves = [("归还" if number in {5, 8} else "提款" if Decimal(money) < 0 else "转账", money) for number, (_, money) in enumerate(PLAIN)]
    ways, waits, _, records, _ = _read(client, make_case, [["账户明细"], [f"账号：{OWN}"]], ["日期", "摘要", "金额", "余额"],
                                       _rows(moves, signed=signed))
    counted = _truth(moves[1 if waits else 0:])  # Without a sign the first row has no step of its own.
    assert waits in ([], [4]) and ways == counted and not any(owed_tables.WAITS["held"] in item["details"].get(table_amount_sign.QUESTION, "") for item in records.values())


@pytest.mark.parametrize("received", SIDES)
def test_a_ledger_named_银行往来_may_be_a_companys(client, make_case, received):
    ways, waits, _, records, _ = _read(client, make_case, [["银行往来"], [f"账号：{OWN}"]], *_split(PLAIN, received))
    assert waits == []
    _names_the_row_that_asks(records)


@pytest.mark.parametrize("title", ["银行日记账", "存款日记账"])
def test_a_cash_book_with_one_amount_and_a_mark(client, make_case, title):
    rows = [[row[0], row[1], "借" if Decimal(money) > 0 else "贷", *row[2:]] for (_, money), row in zip(PLAIN, _rows(PLAIN))]
    ways, waits, *_ = _read(client, make_case, [[title], [f"账号：{OWN}"]], ["日期", "摘要", "借贷", "金额", "余额"], rows)
    assert waits == [] and ways == _truth(PLAIN)


@pytest.mark.parametrize("told", ["proved", "one interest", "some steps fit"])
def test_a_banks_mark_written_backwards_is_read_as_before(client, make_case, told):
    """Every step and the quarterly interest against 借/贷: the balances decide, and nothing new is asked."""
    interest = ("结息", "41.35", "3"), ("结息", "43.20", "6"), ("结息", "42.07", "9"), ("结息", "44.10", "12")
    plain = ["9000.10", "-1200.40", "310.00", "-45.00", "-230.55", "-19.99", "640.00", "-88.80"]
    moves = [found[:2] if (found := next((item for item in interest[:1 if told == "one interest" else 4] if item[2] == str(month)), None))
             else ("转账", plain.pop(0) if plain else "77.70") for month in range(1, 13)]
    rows = _rows(moves, start="50000.00")
    marks = ["借" if Decimal(money) > 0 else "贷" for _, money in moves]
    if told == "some steps fit":
        marks[3:6] = ["贷", "借", "借"]
    rows = [[f"2025-{number + 1:02d}-20", row[1], mark, *row[2:]] for number, (mark, row) in enumerate(zip(marks, rows))]
    ways, waits, _, records, _ = _read(client, make_case, [["中国银行账户明细"], [f"账号：{OWN}"]], ["日期", "摘要", "借贷标志", "金额", "余额"], rows)
    asked = [item for item in records.values() if table_amount_sign.QUESTION in item["details"]]
    if told == "proved":
        assert ways == _truth(moves) and not asked
        assert table_amount_sign.BOOK_BASIS in {item["details"].get("direction_basis") for item in records.values()}
        assert not any(item["details"].get("sign_convention") == owed_tables.OWN_CONVENTION for item in records.values())
    else:
        assert ways == _truth(moves) or asked


FLAGS = [("出", "入"), ("付", "收"), ("支出", "收入")]


@pytest.mark.parametrize("words", FLAGS)
@pytest.mark.parametrize("kind", [HELD, DEBT, "out of order"])
def test_words_of_the_holders_side_neither_turn_nor_wait(client, make_case, words, kind):
    """收付标志 says what the holder paid: a card's balance rises on 出, and that is right."""
    rows = [[row[0], row[1], words[Decimal(money) > 0], *row[2:]]
            for (_, money), row in zip(PLAIN, _rows(PLAIN, DEBT if kind == DEBT else HELD, "90000.00"))]
    if kind == "out of order":
        rows[3], rows[5] = rows[5], rows[3]
    ways, waits, *_ = _read(client, make_case, [[""], [f"账号：{OWN}"]], ["日期", "摘要", "收付标志", "金额", "余额"], rows)
    assert waits == [] and ways == _truth(PLAIN)


@pytest.mark.parametrize("title,headers,asks", [
    ("", ["日期", "摘要", "借贷标志", "金额"], True), ("账户明细", ["日期", "摘要", "借贷标志", "金额"], False),
    ("", ["交易时间", "对方户名", "借贷标志", "金额"], False), ("", ["日期", "交易流水号", "借贷标志", "金额"], True), ("", ["日期", "柜员", "借贷标志", "金额"], False), ("", ["日期", "摘要", "收付标志", "金额"], False)])
def test_a_flag_without_a_balance_or_a_title_asks_once(client, make_case, title, headers, asks):
    words = ("付", "收") if "收付标志" in headers else ("借", "贷")
    rows = [[row[0], row[1], words[Decimal(money) > 0], row[2]] for (_, money), row in zip(PLAIN, _rows(PLAIN))]
    ways, waits, _, records, _ = _read(client, make_case, [[title], [f"账号：{OWN}"]], headers, rows)
    assert waits == [] and ways == _truth(PLAIN)
    assert sum(owed_tables.COUNTED[owed_tables.WAITS[owed_tables.BOOK]] in item["details"].get(table_amount_sign.QUESTION, "")
               for item in records.values()) == asks


@pytest.mark.parametrize("kind", [HELD, DEBT])
def test_shops_alone_whose_balance_mostly_rises_ask(client, make_case, kind):
    moves = [(f"合成超市{number}", money) if word == "消费" else (word, money) for number, (word, money) in enumerate(CARD)]
    ways, waits, *_ = _read(client, make_case, [["交易明细"], [f"账号：{OWN}"]], ["日期", "摘要", "金额", "余额"], _rows(moves, kind, "5000.00"))
    if kind == DEBT:
        assert ways == {} and len(waits) == len(moves)
    else:
        assert ways.items() <= _truth(moves).items() and len(waits) <= 1


def test_two_kinds_of_ledger_in_one_file(client, make_case):
    from io import BytesIO

    from openpyxl import Workbook
    headers, own = _split(PLAIN)
    bank_moves = [(word, f"{Decimal(money) * 3 + (1 if Decimal(money) > 0 else -1)}") for word, money in PLAIN]
    _, bank = _split(bank_moves, "贷方")
    book, stream = Workbook(), BytesIO()
    for sheet, title, rows in ((book.active, "银行存款日记账", own), (book.create_sheet("二"), "对公账户明细账", bank)):
        for row in [[title], [f"账号：{OWN}"], headers, *rows]:
            sheet.append(row)
    book.save(stream)
    case = make_case("two ledgers")
    _import(client, case, "t.xlsx", stream.getvalue())
    assert _booked(client, case) == {**_truth(PLAIN), **_truth(bank_moves)}


def test_columns_that_say_themselves_which_is_received_stay(client, make_case):
    """No balance changes what 收入 and 支出 say (ruling of 2026-12-24)."""
    ways, *_ = _read(client, make_case, [["日记账"], [f"账号：{OWN}"]], *_split(PLAIN, "贷方", headings=("支出", "收入"), balance=False))
    assert ways == _truth(PLAIN)


@pytest.mark.parametrize("title", ["银行存款账", "银行存款序时账", "出纳账", "序时账", "现金日记账", "总账", "台账"])
def test_the_names_of_a_companys_books_are_never_wrong_in_silence(client, make_case, title):
    """借 is money received there. A book of money is read so; one that may be anybody's account asks at least."""
    headers, rows = _split(PLAIN)
    ways, waits, _, records, _ = _read(client, make_case, [[title], [f"账号：{OWN}"]], headers, rows)
    truth, asked = _truth(PLAIN), any(table_amount_sign.QUESTION in item["details"] for item in records.values())
    assert asked or ways.items() <= truth.items()
    if title not in {"总账", "台账"}:
        assert ways == truth and not waits


def _fields(records):
    return {row: json.loads(asked)["field"] for row, item in records.items() if (asked := item["details"].get(table_amount_sign.QUESTION))}


@pytest.mark.parametrize("title,extra,asks", [
    ("供应商往来明细账", None, True), ("往来对账单", None, True), ("明细账", None, True), ("台账", None, True),
    ("", "凭证号", True), ("建设银行流水账", None, False), ("账户流水台账", None, False), ("建设银行流水账", "对方科目", True),
    ("银行存款日记账", None, False), ("活期存款账户明细", None, False)])
def test_a_number_above_a_ledger_may_be_the_other_partys(client, make_case, title, extra, asks):
    """A supplier's ledger prints the supplier's bank account: one question of the table speaks of the account itself."""
    headers, rows = _split(PLAIN, received="借方" if title == "银行存款日记账" else "贷方")
    if extra:
        headers, rows = [*headers, extra], [[*row, f"记-{number}"] for number, row in enumerate(rows, 1)]
    _, waits, _, records, _ = _read(client, make_case, [[title], [f"开户银行：中国银行  账号：{OWN}"]], headers, rows)
    assert waits == [] and [field for field in _fields(records).values()].count("account") == asks, _fields(records)
    if not asks:
        assert _fields(records) == {}
    # Every other row of the table names a row that asks: for its direction first, for the account where that is told.
    askers = {field: str(row) for row, field in _fields(records).items()}
    named = {item["details"].get(table_amount_sign.DIRECTION_ASKED_BY) for row, item in records.items()
             if row >= 4 and str(row) not in askers.values()}
    assert named == {askers.get("direction") or askers.get("account")}


def test_a_case_package_keeps_the_question_whose_account_it_is(client, database, make_case):
    headers, rows = _split(PLAIN, received="贷方")
    *_, records, case = _read(client, make_case, [["供应商往来明细账"], [f"开户银行：中国银行  账号：{OWN}"]], headers, rows)
    package = client.get(f"/api/cases/{case}/export")
    restored = client.post("/api/cases/import", files={"file": ("a.fundcase", package.content)})
    assert restored.status_code == 200, restored.text

    def kept(at):
        return [json.loads(row["details_json"]) for row in database.q_raw(
            "select details_json from import_records where case_id=? order by source_row", [at])]
    keys = table_amount_sign.QUESTION, table_amount_sign.DIRECTION_ASKED_BY
    found, was = ([[details.get(key) for key in keys] for details in kept(at)] for at in (restored.json()["case_id"], case))
    assert found == was and [json.loads(item[0])["field"] for item in found if item[0]] == ["direction", "account"]
    database.x("update import_records set details_json=json_merge_patch(details_json,'{\"direction_asked_by\":\"x\"}') where case_id=? and source_row=6", [case])
    broken = client.get(f"/api/cases/{case}/export")
    assert broken.status_code != 200 or client.post("/api/cases/import", files={"file": ("b.fundcase", broken.content)}).status_code == 400


def test_a_customers_word_for_paying_says_nothing_of_the_side(client, make_case):
    moves = [("货款" if money[0] == "-" else ("付款 合同尾款", "支付6月货款", "支付货款")[number % 3], money) for number, (_, money) in enumerate(PLAIN)]
    headers, rows = _each_row(_rows(moves, HELD, signed=True), BANK, ["日期", "摘要", "金额", "余额"])
    _, waits, _, records, _ = _read(client, make_case, [], headers, rows)
    assert waits == [] and _fields(records) == {}


def test_a_banks_own_title_with_a_ledgers_word_asks_nothing(client, make_case):
    headers, rows = _split(PLAIN, received="贷方", balance=False)
    ways, waits, _, records, _ = _read(client, make_case, [["建设银行流水账"], ["户名：合成贸易有限公司", f"账号：{OWN}"]], headers, rows)
    assert waits == [] and _fields(records) == {} and ways == _truth(PLAIN)


@pytest.mark.parametrize("received,asks", [("借方", True), ("贷方", False)])
def test_a_receipt_named_so_and_read_as_paid_asks(client, make_case, received, asks):
    """A company's cash book that prints like a bank's export and no balance."""
    headers, rows = _split([("支付材料款" if money[0] == "-" else "销售收款", money) for _, money in PLAIN], received, balance=False)
    headers, rows = _each_row(rows, BANK, headers)
    _, waits, _, records, _ = _read(client, make_case, [], headers, rows)
    assert waits == [] and list(_fields(records).values()) == ["direction"] * asks


@pytest.mark.parametrize("title,word,asks", [("", "转账", True), ("活期存款账户明细", "转账", False), ("", "消费", False)])
def test_a_side_only_the_balance_gives_asks_in_a_banks_columns_too(client, make_case, title, word, asks):
    """No sign and no 借 or 贷: a loan without a word of debt closes as well the other way round (ruling of 2026-12-29)."""
    headers, rows = _each_row(_rows([(word if money[0] == "-" else "转账", money) for _, money in PLAIN], HELD), BANK, ["日期", "摘要", "金额", "余额"])
    _, waits, _, records, _ = _read(client, make_case, [[title]] if title else [], headers, rows)
    # The first row has no balance before it and waits by an older rule, whatever the table is.
    assert len(waits) == 1 and _says_money(records) == (not asks)


def test_the_rows_name_the_account_question_once_the_direction_is_told(client, database, make_case):
    headers, rows = _split(PLAIN, received="贷方")
    *_, records, case = _read(client, make_case, [["供应商往来明细账"], [f"开户银行：中国银行  账号：{OWN}"]], headers, rows)
    [asks] = [row for row, field in _fields(records).items() if field == "direction"]
    settle(client, database, int(case), "in" if Decimal(PLAIN[asks - 4][1]) > 0 else "out", row=asks)
    [current] = database.q_raw("select import_id from import_sessions where case_id=? order by created_at desc limit 1", [case])
    details = {row["source_row"]: json.loads(row["details_json"]) for row in database.q_raw(
        "select source_row,details_json from import_records where case_id=? and source_id=? and disposition='imported'", [case, current["import_id"]])}
    fields = {row: json.loads(asked)["field"] for row, item in details.items() if (asked := item.get(table_amount_sign.QUESTION))}
    [account] = [row for row, field in fields.items() if field == "account"]
    assert "direction" not in fields.values() and {item.get(table_amount_sign.DIRECTION_ASKED_BY)
                                                   for row, item in details.items() if row != account} == {str(account)}


def test_a_banks_export_with_voucher_numbers_does_not_ask_whose_account_it_is(client, make_case):
    """An online bank prints 凭证号 beside its own columns, holder, number and branch above them, and no other party for interest."""
    headers, rows = _split(PLAIN, received="贷方")
    headers = [*headers, "交易流水号", "凭证号", "对方账号", "对方户名"]
    rows = [[*row, f"SYN{number}", f"0001{number:03d}", *(("", "") if number == 3 else (f"60008800000000000{number + 10}", f"虚构{number}公司"))]
            for number, row in enumerate(rows, 1)]
    _, waits, _, records, _ = _read(client, make_case, [["户名：合成贸易有限公司"], [f"开户银行：中国银行  账号：{OWN}"]], headers, rows)
    assert waits == [] and _fields(records) == {}


@pytest.mark.parametrize("paid,received,balance,asks", [
    ("借方发生额_取", "贷方发生额_存", True, False), ("借方发生额_取", "贷方发生额_存", False, False),
    # One heading alone says nothing for the table.
    ("借方发生额", "贷方发生额_存", False, True), ("借方发生额_取", "贷方发生额", False, True)])
def test_headings_that_say_put_in_and_taken_out_state_the_holders_side(client, make_case, paid, received, balance, asks):
    headers, rows = _split(PLAIN, received="贷方", balance=balance)
    headers = [{"借方": paid, "贷方": received}.get(name, name) for name in headers]
    ways, waits, _, records, _ = _read(client, make_case, [[f"账号：{OWN}"]], headers, rows)
    assert waits == [] and (_fields(records) != {}) == asks
    assert asks or ways == _truth(PLAIN)


def test_headings_that_put_in_what_their_side_takes_out_are_not_read(client, make_case):
    headers, rows = _split(PLAIN, received="贷方")
    headers = [{"借方": "借方发生额_存", "贷方": "贷方发生额_取"}.get(name, name) for name in headers]
    assert not owed_tables.says_sides("贷方发生额_取", "借方发生额_存")
    ways, waits, *_ = _read(client, make_case, [[f"账号：{OWN}"]], headers, rows)
    assert ways == {} and len(waits) >= len(rows)


def test_a_balance_against_what_the_headings_say_asks(client, make_case):
    headers, rows = _split(PLAIN, received="借方")
    headers = [{"借方": "借方发生额_取", "贷方": "贷方发生额_存"}.get(name, name) for name in headers]
    _, _, _, records, _ = _read(client, make_case, [[f"账号：{OWN}"]], headers, rows)
    assert "direction" in _fields(records).values()


@pytest.mark.parametrize("title,head,signed", [("", "交易类型", True), ("供应商对账单", "交易类型", True), ("月结单", "业务类型", True), ("", "交易类型", False)])
def test_a_payment_class_does_not_tell_money_held_from_a_debt_to_a_supplier(client, make_case, title, head, signed):
    """付款 lowers what is owed to a supplier and what stands on an account alike."""
    moves = [("进货" if money[0] == "-" else "付款", money) for _, money in PLAIN]
    headers, rows = _each_row(_rows(moves, DEBT, signed=signed), BANK, ["日期", head, "金额", "余额"])
    _, waits, _, records, _ = _read(client, make_case, [[title]] if title else [], headers, rows)
    # The first row of an unsigned table waits by an older rule; the rows that count ask as well.
    assert set(_fields(records)) - set(waits)


def test_rows_printed_again_below_wait_with_the_table_and_take_its_answer(client, database, make_case):
    """Nothing but shops and a rising balance waits; three of its rows under a header of their own show no more."""
    headers = ["交易日", "商户", "金额", "余额"]
    rows = [[f"2025-03-{day:02d}", "合成商店" + "甲乙丙丁戊"[day % 5], f"{10 + day}.00", f"{1200 + sum(10 + at for at in range(1, day + 1))}.00"]
            for day in range(1, 11)]
    _, waits, questions, _, case = _read(client, make_case, [["交易明细"], [f"账号：{OWN}"]], headers, [*rows, headers, *rows[4:7]])
    assert len(waits) == 13 and set(questions.values()) == {owed_tables.REASONS[owed_tables.WAITS[owed_tables.CARD]]}
    settle(client, database, int(case), "out", row=5)
    assert set(_booked(client, case).values()) == {"out"}


@pytest.mark.parametrize("kind,falls,rises,asks", [
    (DEBT, "收货", "付款", True), (DEBT, "进货", "付款", True), (DEBT, "发货", "收款", True), (DEBT, "采购", "付款", True), (DEBT, "应付", "实付", True), (DEBT, "采购入库", "付款", True), (DEBT, "销售出库", "收款", True),
    # The other sign for the same ledger; words that name only goods.
    (HELD, "收货", "付款", True), (HELD, "发货", "收款", True),
    # A bank prints these: the holder pays for goods, and a customer calls what it sends 付款.
    (HELD, "进货", "付款", False), (HELD, "付款", "收款", False), (HELD, "付货款", "销售", False),
    (HELD, "采购", "付款", False), (HELD, "入库费", "付款", False), (HELD, "付款", "确认收货", False)])
def test_goods_on_one_sign_and_their_money_on_the_other_ask_whose_balance_it_is(client, make_case, kind, falls, rises, asks):
    moves = [(falls if money[0] == "-" else rises, money) for _, money in PLAIN]
    headers, rows = _each_row(_rows(moves, kind, signed=True), BANK, ["日期", "摘要", "金额", "余额"])
    _, waits, _, records, _ = _read(client, make_case, [], headers, rows)
    assert waits == [] and _says_money(records) == (not asks)


def test_goods_named_once_ask_nothing(client, make_case):
    moves = [(("收货" if at == 1 else "转账") if money[0] == "-" else "付款", money) for at, (_, money) in enumerate(PLAIN)]
    headers, rows = _each_row(_rows(moves, HELD, signed=True), BANK, ["日期", "摘要", "金额", "余额"])
    _, waits, _, records, _ = _read(client, make_case, [], headers, rows)
    assert waits == [] and _says_money(records)


@pytest.mark.parametrize("named,asks", [(range(1, 11), 0), ((1, 2, 4, 5, 6, 7, 9), 0), ((), 1), ((3,), 1)])
def test_a_ledger_whose_rows_name_the_other_account_does_not_ask_whose_stands_above(client, make_case, named, asks):
    headers, rows = _split(PLAIN, received="贷方")
    rows = [[*row, f"60008800000000000{number + 10}" if number in named else "", f"虚构{number}公司"] for number, row in enumerate(rows, 1)]
    _, waits, _, records, _ = _read(client, make_case, [["供应商往来明细账"], [f"开户银行：中国银行  账号：{OWN}"]], [*headers, "对方账号", "对方户名"], rows)
    assert waits == [] and [*_fields(records).values()].count("account") == asks
