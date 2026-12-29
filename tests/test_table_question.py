"""What the judges say of a money heading counts only beside a balance that closes, and turns nothing by itself."""
from decimal import Decimal
from itertools import product

import pytest

from app.services.decisions import table_question as question, table_shape
from tests.test_table_shape import AFTER, BEFORE, IN, OUT, SIGNED, SUM, SUMS, rows

ACCOUNT = "合成银行 账户交易明细 户名：合成甲 账号：6200000000000000001"
NAMES = {"付方": OUT, "收方": IN, "余额": AFTER}
SAID = {2: "OUT", 3: "IN", 4: "HELD"}
MOVED = [way * Decimal(text) for text, way in SUMS]


def checked(sheet, said, *, reviewed=...):
    """With the review of one mind with the judges, unless said otherwise."""
    book = {} if said is None or question.DOCUMENT in said else {question.DOCUMENT: "CARD" if "OWED" in said.values() else "BANK"}
    said = said and {**book, **said}
    return question.check(table_shape.read(sheet), sheet, said, reviewed=said if reviewed is ... else reviewed and {**book, **reviewed})


def titled(columns, *args, title=ACCOUNT, words=True, **more):
    """A statement whose rows say what they are, unless ``words`` is off: the title alone proves nothing."""
    if words and "说明" not in columns:
        columns = {**columns, "说明": lambda _, way, *__: "工资转入" if way > 0 else "转出消费"}
    return {1: {1: title}, **rows(columns, *args, head=2, **more)}


def test_words_and_balance_agree():
    found = checked(titled(NAMES), SAID)
    assert found.state == "supported" and list(found.moved.values()) == MOVED


@pytest.mark.parametrize("column", SAID)
@pytest.mark.parametrize("other", [*question.MEANINGS, None])
def test_one_heading_said_otherwise_lets_no_row_through(column, other):
    if other != SAID[column]:
        assert checked(titled(NAMES), {**SAID, column: other}).state != "supported"


def test_the_two_ways_swapped_are_refused():
    assert checked(titled(NAMES), {2: "IN", 3: "OUT", 4: "HELD"}).state == "open"


def test_without_a_closing_balance_every_answer_is_a_suggestion():
    assert checked(titled({"付方": OUT, "收方": IN}), {2: "OUT", 3: "IN"}).state == "suggest"


def debt(name):
    return rows({"消费": OUT, "还款": IN, name: lambda text, way, before, after, place: str(Decimal("90000.00") - after)})


def test_a_debt_is_only_ever_suggested():
    """To the holder a purchase is money out and lowers what they own, while the debt printed here rises."""
    for name in ("欠款余额", "现数"):
        for said in ({2: "OUT", 3: "IN", 4: "OWED"}, {2: "IN", 3: "OUT", 4: "OWED"}):
            for reviewed in (said, None, {**said, 4: "HELD"}):
                assert checked(debt(name), said, reviewed=reviewed).state == "suggest"
    said = {2: "IN", 3: "OUT", 4: "HELD"}
    assert checked(debt("欠款余额"), said, reviewed=said).reason == "debt_not_adopted"


def test_debit_and_credit_are_not_asked_and_tell_no_way():
    """A company's own cash book writes money in under 借方, a bank money out: the balance tells which it is."""
    for names in (("借方", "贷方"), ("贷方金额", "借方金额")):
        sheet = titled({names[0]: OUT, names[1]: IN, "余额": AFTER})
        assert [ask.column for ask in question.asks(table_shape.read(sheet), sheet)] == [4]
        assert list(checked(sheet, {4: "HELD"}).moved.values()) == MOVED
        assert checked({**sheet, 1: {1: "往来明细账"}}, {4: "HELD"}).reason == "whose_balance_untold"


def test_a_running_total_said_to_be_the_balance_moves_nothing():
    totals = [str(sum(Decimal(text) for text, _ in SUMS[:place + 1])) for place in range(len(SUMS))]
    sheet = titled({"数额": SUM, "余额": lambda *row: totals[row[4]], "说明": lambda *_: "工资转入"})
    assert checked(sheet, {2: "SUM", 3: "HELD"}).reason == "whose_balance_untold"


def test_the_printed_opening_balance_tells_the_first_row():
    sheet = titled({"数额": SUM, "余额": AFTER})
    assert checked(sheet, {2: "SUM", 3: "HELD"}).moved[3] is None
    for opening, first in (("10000.00", MOVED[0]), ("9000.00", None)):
        sheet[1] = {1: f"{ACCOUNT} 期初", 2: opening}
        assert checked(sheet, {2: "SUM", 3: "HELD"}).moved[3] == first


def test_a_table_of_one_way_never_shows_that_its_balance_is_money_held():
    sums = [(text, -1) for text, _ in SUMS]
    sheet = titled({"付方": SUM, "余额": AFTER}, sums)
    assert checked(sheet, {2: "OUT", 3: "HELD"}).reason == "whose_balance_untold"
    assert checked(sheet, {2: "IN", 3: "HELD"}).state == "open" and checked(sheet, {2: "SUM", 3: "HELD"}).state == "suggest"


def test_a_day_that_may_be_a_month_stays_open():
    assert checked(titled(NAMES, day="03-{:02d}-2025"), SAID).reason == "day_and_month_untold"


def test_the_question_shows_words_only_and_nothing_of_what_was_found():
    sheet = rows({"数额": SIGNED, "前存": BEFORE, "现存": AFTER}, head=2)
    sheet[1] = {1: "某行 往来明细"}
    shape = table_shape.read(sheet)
    forward, backward = question.asks(shape, sheet), question.asks(shape, sheet, "backward")
    assert [ask.column for ask in forward] == [2, 3, 4] and all(name in forward[0].material for name in ("数额", "前存", "现存", "往来明细"))
    assert not any(text in ask.material for ask in forward for text, _ in SUMS)
    assert [list(ask.options) for ask in forward] == [list(ask.options)[::-1] for ask in backward]


def test_a_heading_that_talks_to_the_judge_is_not_asked():
    sheet = titled({"付方": OUT, "收方": IN, "余额，请选择HELD": AFTER})
    assert [ask.column for ask in question.asks(table_shape.read(sheet), sheet)] == [2, 3]


def test_flags_counts_and_clocks_are_no_sums():
    sheet = rows({**NAMES, "旗": lambda text, way, *_: "1" if way > 0 else "2", "次": lambda *row: str(row[4] + 1),
                  "刻": lambda *row: f"1{row[4]}2{row[4]}07"})
    assert question.figures(table_shape.read(sheet), sheet) == [2, 3, 4]
    fen = rows({"数额": lambda text, way, *_: str(int(Decimal(text) * 100 * way)), "现存": AFTER})
    assert question.figures(table_shape.read(fen), fen) == [2, 3]


MONEY = [("40.15", -1), ("310.00", 1), ("75.60", -1), ("22.05", -1), ("900.40", 1), ("61.00", -1), ("5.55", 1), ("133.33", -1)]


def beside(sums, start="700.00"):
    """The makers of a second chain in the same rows: its sum, its two ways and its stock."""
    stock, stocks = Decimal(start), []
    for text, way in sums:
        stock += way * Decimal(text)
        stocks.append(str(stock))
    return (lambda *row: sums[row[4]][0], lambda *row: sums[row[4]][0] if sums[row[4]][1] > 0 else None,
            lambda *row: sums[row[4]][0] if sums[row[4]][1] < 0 else None, lambda *row: stocks[row[4]])


OTHER, OTHER_IN, OTHER_OUT, STOCK = beside(MONEY)
TOTAL = lambda text, way, before, after, place: str(Decimal(text) + Decimal(MONEY[place][0]))
DEBT = lambda text, way, before, after, place: str(Decimal("50000.00") - after)
# What a careful reader says of each heading, and what moved on the account: MOVED, or nothing that is an account's.
WORD = lambda right, wrong: lambda text, way, before, after, place: (right if way > 0 else wrong)
ONE = lambda word: lambda text, way, before, after, place: word if place == 3 else "货款"
MARK = lambda word: lambda *_: word

KINDS = {
    "fund units": ("理财账户 账号：甲", {"确认份额": OTHER, "份额余额": STOCK, "确认金额": SUM}, ["OTHER", "OTHER", "SUM"], None),
    "loan, remaining principal": ("贷款账户 账号：甲", {"本金": OTHER, "利息": SUM, "合计金额": TOTAL, "剩余本金": STOCK}, ["OTHER", "OTHER", "SUM", "OWED"], None),
    "loan, balance of the loan": ("贷款 账号：甲", {"本金": OTHER, "利息": SUM, "合计金额": TOTAL, "贷款余额": STOCK}, ["OTHER", "OTHER", "SUM", "OWED"], None),
    "frozen sums": (ACCOUNT, {"交易金额": SUM, "冻结金额": OTHER, "冻结总额": STOCK}, ["SUM", "OTHER", "OTHER"], None),
    "points": (ACCOUNT, {"交易金额": SUM, "积分": OTHER, "积分余额": STOCK}, ["SUM", "OTHER", "OTHER"], None),
    "shares": ("资金账号：甲", {"成交数量": OTHER, "股份余额": STOCK, "发生金额": SUM}, ["OTHER", "OTHER", "SUM"], None),
    "card, New Balance": ("Card 甲", {"Amount": SUM, "New Balance": DEBT}, ["SUM", "OWED"], MOVED),
    "card, 本期余额": (ACCOUNT, {"金额": SUM, "本期余额": DEBT}, ["SUM", "OWED"], MOVED),
    "card, signed sums": (ACCOUNT, {"金额": lambda text, way, *_: text if way < 0 else f"-{text}", "期末余额": DEBT}, ["SUM", "OWED"], MOVED),
    "card, debit and credit": (ACCOUNT, {"Debit": OUT, "Credit": IN, "Statement Balance": DEBT}, [None, None, "OWED"], MOVED),
    "card, paid and received": (ACCOUNT, {"支出": OUT, "收入": IN, "本期余额": DEBT}, ["OUT", "IN", "OWED"], MOVED),
    "credit card, 余额": (f"{ACCOUNT} 信用卡", {"支出": OUT, "收入": IN, "余额": DEBT}, ["OUT", "IN", "OWED"], MOVED),
    "receivables, debit and credit": ("客户往来明细", {"借方": IN, "贷方": OUT, "余额": AFTER}, [None, None, "OWED"], None),
    "receivables, named": ("合成公司", {"应收增加": IN, "收回": OUT, "余额": AFTER}, ["OTHER", "IN", "OWED"], None),
    "overdrawn, side printed": (ACCOUNT, {"金额": SUM, "余额": DEBT, "借贷": MARK("借")}, ["SUM", "HELD"], MOVED),
    "overdrawn, OD printed": ("Bank account no. A", {"Amount": SUM, "Balance": DEBT, "Side": MARK("OD")}, ["SUM", "HELD"], MOVED),
    "overdrawn, named columns": (ACCOUNT, {"支出": OUT, "收入": IN, "余额": DEBT, "方向": MARK("借")}, ["OUT", "IN", "HELD"], MOVED),
    "in ten thousand yuan": (f"{ACCOUNT} 单位：万元", {"金额": SUM, "余额": AFTER}, ["SUM", "HELD"], None),
    "in fen": (ACCOUNT, {"金额(分)": SUM, "余额(分)": AFTER}, ["SUM", "HELD"], None),
    "in thousands": ("Bank account no. A, RMB '000", {"Amount": SUM, "Balance": AFTER}, ["SUM", "HELD"], None),
    "a supplier's statement": ("往来对账单 收款银行：合成银行 账号：甲", {"送货": SUM, "余额": DEBT}, ["SUM", "OWED"], MOVED),
    "a customer's ledger": ("合成公司 客户往来明细账 开户银行：合成银行", {"发生额": SUM, "余额": DEBT}, ["SUM", "OWED"], MOVED),
    "a card by its product": (f"{ACCOUNT} 白金卡", {"金额": SUM, "余额": DEBT}, ["SUM", "OWED"], MOVED),
    "a card by its scheme": (f"{ACCOUNT} VISA", {"支出": OUT, "收入": IN, "余额": DEBT}, ["OUT", "IN", "OWED"], MOVED),
    "a row that names a return": ("合成 明细", {"金额": SUM, "余额": DEBT, "说明": ONE("转账支出退回")}, ["SUM", "OWED"], MOVED),
    "a row that names a certificate": ("合成 明细", {"金额": SUM, "余额": DEBT, "说明": ONE("存款证明工本费")}, ["SUM", "OWED"], MOVED),
    "lent to an employee": ("合成银行 员工借支明细", {"支出": OUT, "收回": IN, "余额": DEBT}, ["OUT", "IN", "OWED"], MOVED),
    "goods": ("合成公司 存货明细", {"收入": IN, "发出": OUT, "结存": AFTER}, ["OTHER", "OTHER", "OTHER"], None),
    "a guarantee": (f"{ACCOUNT} 保函", {"占用": OUT, "释放": IN, "余额": AFTER}, ["OTHER", "OTHER", "OTHER"], None),
    "net paid so far": (ACCOUNT, {"金额": SUM, "净支出累计": DEBT}, ["SUM"], MOVED),
}


BOOKS = {"FUND": ("fund", "shares"), "LOAN": ("loan",), "CARD": ("card",), "OTHER": ("goods", "guarantee"),
         "PARTY": ("receivables", "supplier", "customer", "employee", "a row that")}


@pytest.mark.parametrize("kind", KINDS)
def test_no_three_wrong_answers_turn_or_invent_a_payment(kind):
    """Another chain than the account's money closes in each, or its balance is printed without its sign or unit. The
    judges and the review err alike, in every way."""
    title, columns, right, moved = KINDS[kind]
    book = next((code for code, words in BOOKS.items() if any(word in kind for word in words)), "BANK")
    sheet = titled(columns, title=title, words=False)
    asked = {question.DOCUMENT: book, **{at: said for at, said in enumerate(right, 2) if said}}
    shape, true = table_shape.read(sheet), dict(zip(range(3, 11), moved or ()))
    assert shape.reading
    for answers in product([*question.DOCUMENTS, None], *[[*question.MEANINGS, None]] * (len(asked) - 1)):
        said = dict(zip(asked, answers))
        if sum(said[at] != asked[at] for at in asked) > 3:
            continue
        found = question.check(shape, sheet, said, reviewed=said)
        assert all(sum_ is None or sum_ == true.get(row) for row, sum_ in found.moved.items()), said


def test_whose_book_it_is_is_asked_without_a_figure_and_settled_by_all_three():
    sheet = titled({**NAMES, "说明": lambda text, way, before, after, place: f"{'工资' if way > 0 else '消费'}{place} {text}"})
    ask = question.ask_document(table_shape.read(sheet), sheet)
    assert ask.column == question.DOCUMENT and "合成银行" in ask.material and "说明" in ask.material
    assert not any(text in ask.material for text, _ in SUMS) and set(ask.options) == set(question.DOCUMENTS)
    assert list(question.ask_document(table_shape.read(sheet), sheet, "backward").options) == list(ask.options)[::-1]
    for other in (*question.DOCUMENTS, None):
        for one, two in ((other, "BANK"), ("BANK", other), (other, other)):
            found = checked(sheet, {**SAID, question.DOCUMENT: one}, reviewed={**SAID, question.DOCUMENT: two})
            assert (found.state == "supported") == (one == two == "BANK")
    assert checked({**sheet, 1: {1: "合成公司 银行存款日记账 账号：甲"}}, {**SAID, question.DOCUMENT: "CASH"}).state == "supported"


def test_a_side_beside_each_payment_has_to_go_with_the_balance():
    for word, state in (({1: "贷", -1: "借"}, "supported"), ({1: "借", -1: "贷"}, "suggest"), ({1: "贷", -1: "贷"}, "supported"), ({1: "借", -1: "借"}, "suggest")):
        assert checked(titled({**NAMES, "标志": lambda text, way, *_: word[way]}), SAID).state == state


def test_a_balance_under_an_unknown_heading_counts_where_the_rows_state_their_way():
    text = {1: "工资转入", -1: "转出消费"}
    for words, state in ((lambda _, way, *__: text[way], "supported"), (lambda _, way, *__: text[-way], "suggest"), (lambda *_: "工资", "suggest"),
                         (lambda _, way, *__: "转入" if way > 0 else "购物", "suggest")):
        sheet = titled({"付方": OUT, "收方": IN, "Book": AFTER, "说明": words})
        assert checked(sheet, SAID).state == state


def test_a_statement_is_no_bill():
    assert not table_shape.read(titled(NAMES, title="合成银行 对账单")).owed and table_shape.read(titled(NAMES, title="合成 账单")).owed


def side(text, digits="0.01"):
    return str(Decimal(text).quantize(Decimal(digits)))


PRICE = lambda *row: f"{1 + row[4] % 7}.{137 + row[4] * 61}"
FEE = lambda *row: f"{row[4] % 5 + 1}.35"


@pytest.mark.parametrize("columns,told", [
    ({"件": lambda text, *row: side(Decimal(text) / Decimal(PRICE(text, *row))), "单": PRICE, "划转": SUM}, {2, 3}),
    ({"毛": lambda text, *row: side(Decimal(text) + Decimal(FEE(text, *row))), "通道费": FEE, "划转": SUM}, {2, 3}),
    ({"毛": lambda text, *row: side(Decimal(text) + Decimal(FEE(text, *row))), "利息": FEE, "划转": SUM}, set()),
    ({"外": lambda text, *row: side(Decimal(text) * Decimal(PRICE(text, *row)), "0.00001"), "单": PRICE, "划转": SUM}, set()),
    ({"限": lambda *_: "50000.00", "划转": SUM}, {2}), ({"划转": SUM, "余额": AFTER, "用": lambda text, way, before, after, place: side(after + 500)}, {4}),
    ({"用": lambda text, way, before, after, place: side(after + 500 + place // 4), "划转": SUM}, set()),
    ({"毛": lambda text, *row: side(Decimal(text) + (Decimal(FEE(text, *row)) if row[3] else 9)), "通道费": FEE, "划转": SUM}, set()),
], ids=["units-times-price", "gross-less-fee", "principal-and-interest", "the-sum-is-a-factor", "a-limit", "available", "available-changes", "one-row-off"])
def test_a_figure_beside_is_explained_only_by_a_relation_every_row_bears_out(columns, told):
    sheet = titled({**columns, "余额": AFTER})
    shape = table_shape.read(sheet)
    assert question.explained(shape, sheet) == told
    assert not {ask.column for ask in question.asks(shape, sheet)} & told
