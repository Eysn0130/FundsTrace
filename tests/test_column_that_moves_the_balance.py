"""A sum under a heading no list knows, named by the balance alone (table_unseen_headings.read_moving, 2026-12-29).

The bar was written down before any table was measured: every step closes by that one column, in one order of the page
only, at least 8 steps, 6 different sums, 2 steps each way, no second column that fits, no sign of a debt. What fails
it waits as before. Whether the balance is money held is asked once where the table doesn't show it."""
from decimal import Decimal
import json

import pytest

from app import owed_tables, table_amount_sign
from tests.test_statements_of_unseen_banks import OWN, PARTY, sums, upload  # noqa: F401 (fixture)

MOVES = ["1200.00", "-350.50", "80.25", "-1999.99", "4300.00", "-12.30", "660.00", "-75.00", "2500.10", "-430.00", "91.00", "-1000.00"]
TITLE = [["虚构信托公司 信托财产专户 资金明细"], ["户名：合成甲", "", f"账号：{OWN}"]]
HELD = [["虚构证券 资金账户对账单"], ["户名：合成甲", "", f"账号：{OWN}"]]
HEAD = ["发生日期", "资金性质", "资金金额", "账面余额", "对方户名", "对方账号"]


def ledger(moves=MOVES, start="50000.00", sign=False):
    """[day, kind, sum, balance, name, number] of each payment."""
    found, balance = [], Decimal(start)
    for at, move in enumerate(map(Decimal, moves)):
        balance += move
        found.append([f"2025-03-{at + 1:02d}", "划转", format(move if sign else abs(move), ".2f"), format(balance, ".2f"), "合成乙", PARTY])
    return found


def asks(records):
    """The questions of the rows that count; one whose way nothing tells waits with its own."""
    return {line: json.loads(question)["reason"] for line, record in records.items()
            if record["disposition"] != "unresolved" and (question := record["details"].get(table_amount_sign.QUESTION))}


TRUE = {at + 1: format(Decimal(move), ".2f") for at, move in enumerate(MOVES)}
LATER = {line: sum_ for line, sum_ in TRUE.items() if line > 1}  # Nothing tells the way of the first payment.


def test_the_column_is_read_and_the_table_asks_once(upload):  # noqa: F811
    for name in ("资金金额", "本次划转", "确认资金", "交易确认额"):
        counted, waits, records = upload([*HEAD[:2], name, *HEAD[3:]], *ledger(), above=TITLE)
        assert (sums(counted), set(waits)) == (LATER, {1}), name
        [(line, said)] = asks(records).items()
        assert said.startswith(owed_tables.COUNTED[owed_tables.WAITS["held"]]) and f"「{name}」" in said and "余额升降" in said
        hanging = {at for at, record in records.items() if record["details"].get(table_amount_sign.DIRECTION_ASKED_BY)}
        assert hanging == LATER.keys() - {line}  # All of them stay in the open part of the totals.


def test_where_the_title_names_an_account_that_holds_money_nothing_is_asked(upload):  # noqa: F811
    counted, waits, records = upload(HEAD, *ledger(), above=HELD)
    assert (sums(counted), set(waits), asks(records)) == (LATER, {1}, {})


def test_a_balance_nobody_names_is_read_with_it(upload):  # noqa: F811
    head = ["发生日期", "交易类别", "资金发生数", "后资金额", "存管银行"]
    counted, waits, _ = upload(head, *(row[:4] + ["虚构银行"] for row in ledger(sign=True)), above=HELD)
    assert {line: sum_ for line, sum_ in sums(counted).items() if line > 1} == LATER and set(waits) <= {1}


def test_the_newest_payment_may_stand_first(upload):  # noqa: F811
    counted, waits, _ = upload(HEAD, *ledger()[::-1], above=TITLE)
    last = len(MOVES)
    assert (sums(counted), set(waits)) == ({last + 1 - line: sum_ for line, sum_ in LATER.items()}, {last})


def test_units_and_price_beside_the_money_are_no_payment(upload):  # noqa: F811
    head = ["发生日期", "确认份额", "单位净值", "确认资金", "账面余额", "产品名称"]
    rows = [[row[0], format(Decimal(row[2]) / 2, ".4f"), "2.0000", row[2], row[3], "虚构1号"] for row in ledger()]
    counted, _, _ = upload(head, *rows, above=TITLE)
    assert sums(counted) == LATER
    # A balance of units runs on by the units: no money.
    units = [["发生日期", "确认份额", "确认资金", "账面余额", "产品名称"], *([row[0], row[2], format(Decimal(row[2]) * 2, ".2f"), row[3], "虚构1号"] for row in ledger())]
    assert upload(*units, above=TITLE)[0] == {}


def test_a_column_of_units_or_principal_is_no_payment_whatever_its_name(upload):  # noqa: F811
    """The balance runs on by the units, or by the principal: the money stands in another column."""
    for name in ("确认额", "本次划转"):
        rows = [[row[0], row[2], "1.3710", format((Decimal(row[2]) * Decimal("1.3710")).quantize(Decimal("0.01")), "f"), row[3]] for row in ledger()]
        assert upload(["发生日期", name, "单价", "合计值", "账面余额"], *rows, above=TITLE)[0] == {}
        rows = [[row[0], row[2], "3.50", format(Decimal(row[2]) + Decimal("3.50"), "f"), row[3]] for row in ledger()]
        assert upload(["发生日期", name, "加收", "合计值", "账面余额"], *rows, above=TITLE)[0] == {}
        rows = [[row[0], row[2], format(Decimal(row[2]) * (1 + at % 3), "f"), row[3]] for at, row in enumerate(ledger())]
        assert upload(["发生日期", name, "成交金额", "账面余额"], *rows, above=TITLE)[0] == {}  # Nothing accounts for the other sum.
    # The fee taken off is named so: the net is the payment.
    rows = [[row[0], row[2], "3.50", format(Decimal(row[2]) + Decimal("3.50"), "f"), row[3]] for row in ledger()]
    assert sums(upload(["发生日期", "资金划转额", "手续费", "成交总值", "账面余额"], *rows, above=TITLE)[0]) == LATER
    for name, balance in (("变动", "账面余额"), ("确认数", "账面余额"), ("基金变动额", "账面余额"), ("黄金发生额度", "账面余额")):
        assert upload(["发生日期", name, balance, "说明"], *([row[0], row[2], row[3], "划转"] for row in ledger()), above=TITLE)[0] == {}, name
    for line in ("黄金积存明细", "会员积分明细", "库存收发明细"):
        assert upload(HEAD, *ledger(), above=[[line], TITLE[1]])[0] == {}, line


def waits_whole(read, head, rows, above=TITLE):
    counted, waits, _ = read(head, *rows, above=above)
    return counted == {} and set(range(1, len(rows) + 1)) <= waits.keys()


def test_anything_left_over_makes_the_table_wait(upload):  # noqa: F811
    rows = ledger()
    changed = lambda at, column, value: [[value if (one, index) == (at, column) else cell for index, cell in enumerate(row)] for one, row in enumerate(rows)]
    beside = lambda figure: [[*row[:3], figure(at, Decimal(row[2])), *row[3:]] for at, row in enumerate(rows)]
    twin = [*HEAD[:3], "业务数", *HEAD[3:]]
    # One payment misread, one missing, one blank, one of nothing, a balance left out.
    assert waits_whole(upload, HEAD, changed(5, 2, "12.31"))
    assert waits_whole(upload, HEAD, rows[:6] + rows[7:])
    assert waits_whole(upload, HEAD, changed(5, 2, ""))
    assert waits_whole(upload, HEAD, changed(5, 2, "0.00"))
    assert waits_whole(upload, HEAD, changed(5, 3, ""))
    # The same sums twice; all but the same: one of the two is before a fee.
    assert waits_whole(upload, twin, beside(lambda _, sum_: format(sum_, ".2f")))
    assert waits_whole(upload, twin, beside(lambda at, sum_: format(sum_ + (1 if at in (3, 7) else 0), ".2f")))
    # Too few steps, sums that repeat, one way only.
    assert waits_whole(upload, HEAD, rows[:8])
    assert waits_whole(upload, HEAD, ledger(["100.00", "-50.00"] * 6))
    assert waits_whole(upload, HEAD, ledger([move.lstrip("-") for move in MOVES]))
    # Signs that go against the balance.
    assert waits_whole(upload, HEAD, [[*row[:2], ("" if Decimal(move) < 0 else "-") + row[2], *row[3:]] for row, move in zip(rows, MOVES)])


def test_two_accounts_in_one_table_wait(upload):  # noqa: F811
    other = ledger(["-20.00", "31.00", "-7.50", "64.00", "-3.00", "18.00", "-9.90", "77.00", "-41.00", "5.00", "-6.00", "12.00"], start="900.00")
    mixed = [row for pair in zip(ledger(), other) for row in pair]
    assert waits_whole(upload, HEAD, mixed)
    # One after the other: the balance breaks where the second begins.
    assert waits_whole(upload, HEAD, ledger() + other)


@pytest.mark.parametrize("name", ["手续费", "本金", "累计金额", "成交数量", "应还金额", "资金金额（万元）", "可用额度"])
def test_a_heading_that_names_something_else_is_never_the_payment(upload, name):  # noqa: F811
    counted, _, _ = upload([*HEAD[:2], name, *HEAD[3:]], *ledger(), above=TITLE)
    assert counted == {}


def test_any_sign_of_a_debt_makes_the_table_wait(upload):  # noqa: F811
    rows = ledger()
    for above in ([["虚构银行 信用卡对账单"], TITLE[1]], [["虚构银行 贷款明细"], TITLE[1]], [["供应商往来对账单"], TITLE[1]], [["授信额度使用明细"], TITLE[1]]):
        assert waits_whole(upload, HEAD, rows, above=above), above
    said = [[row[0], "消费" if Decimal(move) > 0 else "还款", *row[2:]] for row, move in zip(rows, MOVES)]
    assert waits_whole(upload, HEAD, said)
    side = [*HEAD[:4], "方向", *HEAD[4:]]
    assert waits_whole(upload, side, [[*row[:4], "借", *row[4:]] for row in rows])
    assert waits_whole(upload, [*HEAD[:3], "本期应还余额", *HEAD[4:]], rows)


def beside_another(name, code, other, balance="账面余额", rate="0.5000", rate_name="汇率"):
    """A ledger with a column of currencies, a second sum of its own and a rate."""
    rows = [[*row[:2], code, format(Decimal(row[2]) * 2, ".2f"), rate, *row[2:]] for row in ledger()]
    return [["发生日期", "资金性质", "币种", other, rate_name, name, balance, "对方户名", "对方账号"], *rows]


def test_the_currency_of_a_row_is_not_that_of_a_sum_turned_into_yuan(upload):  # noqa: F811
    """币种 USD, 原币数, 汇率, 划转金额折人民币: the balance moves by the yuan, and 币种 speaks of the other sum."""
    for name in ("划转金额折人民币", "划转本币额", "本次划转（RMB）"):
        counted, waits, _ = upload(*beside_another(name, "USD", "原币数"), above=TITLE)
        assert not counted and set(waits) == {*TRUE}, name
        for code in ("CNY", ""):
            counted, _, _ = upload(*beside_another(name, code, "原币数"), above=TITLE)
            assert sums(counted) == LATER and {item["currency"] for item in counted.values()} == {"CNY"}, name


def test_the_currency_of_a_row_is_that_of_its_original_sum(upload):  # noqa: F811
    """Its own heading says so: 原币, 外币 or the currency."""
    for name in ("资金原币额", "划转外币额", "划转美元额", "本次划转(US$)", "资金金额"):
        for signed in (False, True):
            rows = [[*row[:2], "USD", *row[2:]] for row in ledger(sign=signed)]
            counted, _, _ = upload(["发生日期", "资金性质", "币种", name, *HEAD[3:]], *rows, above=TITLE)
            assert {line: sums(counted)[line] for line in LATER} == LATER and {item["currency"] for item in counted.values()} == {"USD"}, name
            # Beside the sum before a fee, which is in the same currency.
            rows = [[*row[:2], "USD", format(abs(Decimal(row[2])) + 1, ".2f"), "1.00", *row[2:]] for row in ledger(sign=signed)]
            counted, _, _ = upload(["发生日期", "资金性质", "币种", "登记款", "手续费", name, *HEAD[3:]], *rows, above=TITLE)
            assert {line: sums(counted)[line] for line in LATER} == LATER and {item["currency"] for item in counted.values()} == {"USD"}, name


def test_a_foreign_currency_beside_a_second_sum_counts_nothing_in_silence(upload):  # noqa: F811
    for name, code, other in (("资金金额", "USD", "原币数"), ("本次划转", "美元", "折算数"), ("确认资金", "HKD", "折人民币数"), ("资金金额", "USD", "登记款"),
                              ("划转美元额", "HKD", "登记款"), ("划转美元额", "", "登记款"), ("资金金额($)", "USD", "登记款"), ("划转外币额", "", "登记款"),
                              ("本次划转", "", "折人民币数"), ("本次划转", "", "原币数")):
        counted, waits, records = upload(*beside_another(name, code, other), above=TITLE)
        assert not counted and set(waits) == {*TRUE} or all(record["details"].get(table_amount_sign.QUESTION) and "币种" in record["details"][table_amount_sign.QUESTION]
                                                           for line, record in records.items() if line in counted), (name, code, other, counted)
    counted, _, _ = upload(*beside_another("本次划转", "USD", "原币数", balance="账面余额（人民币）"), above=TITLE)
    assert not counted


def test_a_sum_after_a_fee_keeps_to_the_same_rule(upload):  # noqa: F811
    """登记款 less 手续费 is 划转额 (read_net): in the currency of the row, unless a further sum stands there."""
    for further, booked in (((), {"USD"}), ((("原币数", "3.10"),), set())):
        rows = [[row[0], "USD", *(cell for _, cell in further), format(Decimal(row[2]) + 1, ".2f"), "1.00", *row[2:]] for row in ledger()]
        head = ["发生日期", "币种", *(name for name, _ in further), "登记款", "手续费", *HEAD[2:]]
        for name in ("划转额", "资金金额"):
            counted, _, _ = upload([name if cell == "资金金额" else cell for cell in head], *rows, above=TITLE)
            assert {item["currency"] for item in counted.values()} == booked, (further, name)


def test_yuan_beside_a_second_sum_are_read_as_before(upload):  # noqa: F811
    counted, _, _ = upload(*beside_another("资金金额", "CNY", "原币数"), above=TITLE)
    assert sums(counted) == LATER and {item["currency"] for item in counted.values()} == {"CNY"}


def test_a_loan_or_a_credit_line_without_a_word_of_it_asks(upload):  # noqa: F811
    """The balance is owed and closes as well. No figure shows it, so it never counts in silence."""
    for words in (("到账", "扣款"), ("支用", "转回"), ("划入", "划出"), ("", "")):
        rows = [[row[0], words[Decimal(move) < 0], *row[2:]] for row, move in zip(ledger(sign=words[0] == "支用"), MOVES)]  # With its signs too.
        for above in (TITLE, [["虚构银行 明细"], TITLE[1]], [["虚构银行 对账单"], TITLE[1]], [["虚构银行 账户交易明细"], TITLE[1]], [["合成甲"], [OWN]]):
            counted, _, records = upload(HEAD, *rows, above=above)
            assert not counted or len(asks(records)) == 1, (words, above)


def test_the_balance_printed_before_the_first_payment_tells_its_way(upload):  # noqa: F811
    head = ["交易日期", "发生金额", "交易前余额", "交易后余额", "对方户名", "对方账号"]
    rows = [[row[0], row[2], format(Decimal(row[3]) - Decimal(move), ".2f"), *row[3:]] for row, move in zip(ledger(), MOVES)]
    above = [["虚构商业银行 账户交易明细"], TITLE[1]]
    assert sums(upload(head, *rows, above=above)[0]) == TRUE
    # A column of sides nobody reads is asked about first, whether it fits the balances or not.
    for turned in (False, True):
        flagged = [[*row, "贷" if (Decimal(move) > 0) != turned else "借"] for row, move in zip(rows, MOVES)]
        counted, waits, _ = upload([*head, "本账借贷标记"], *flagged, above=above)
        assert 1 not in counted and 1 in waits, turned
    # One that does not fit its own row is a balance of something else.
    rows[4][2] = "1.00"
    counted, waits, _ = upload(head, *rows, above=above)
    assert 1 not in counted and 1 in waits


def test_one_answer_turns_the_whole_table_and_can_be_taken_back(client, database, make_case):
    from test_owed_tables import OWN as HERE, _booked, _read
    from test_row_direction_answer import settle
    rows = [[row[0], row[1], row[2], row[3], "", ""] for row in ledger()]
    ways, waits, _, records, case = _read(client, make_case, [TITLE[0], ["户名：合成甲", f"账号：{HERE}"]], HEAD, rows)
    truth = {sum_.lstrip("-"): "out" if sum_.startswith("-") else "in" for sum_ in LATER.values()}
    [asking] = asks(records)
    assert ways == truth and waits == [4]
    settle(client, database, int(case), {"in": "out", "out": "in"}[ways[rows[asking - 4][2]]], row=asking)
    turned = _booked(client, case)
    assert {amount: turned[amount] for amount in truth} == {amount: "in" if way == "out" else "out" for amount, way in truth.items()}
    settle(client, database, int(case), None, row=asking)
    assert _booked(client, case) == ways
