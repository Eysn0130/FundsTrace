"""A savings account pays its own credit card and both statements are read: one payment, counted once.

The books are made up row by row and the expected totals come from the events, never from the product. A card
statement writes its balance as the debt (a repayment lowers it) or as money held (a debt is negative); the whole
ledger has to prove which before its balances may speak for a pair.
"""
import itertools
import random
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import balance_chain, db, mirror_pairs
from test_card_ledger_direction import _csv
from test_cross_source_support import register
from test_mirror_pending_groups import export_import

SAVINGS, CARD, SHOP, OTHER = "1100000000000000011", "6250000000000000019", "1100000000000000035", "1100000000000000042"
REPAID = "还款"
_NUMBER = itertools.count(1)


def _events(rng):
    """(savings, card): each a list of [time, way, amount, peer, summary]. A card's fees and instalments, two
    repayments of one amount a few minutes and several days apart, one that pays more than is owed."""
    clock, savings, card, owed = datetime(2026, 1, 3, 9), [], [], Decimal(0)

    def later(minutes=None):
        nonlocal clock
        clock += timedelta(minutes=minutes or rng.randrange(300, 2000), seconds=rng.randrange(60))
        return clock

    def spend(amount, words="消费", peer=SHOP):
        nonlocal owed
        owed += amount
        card.append([later(), "出", amount, peer, words])

    def repay(amount, minutes=None):
        nonlocal owed
        owed -= amount
        when = later(minutes)
        savings.append([when, "出", amount, CARD, "信用卡还款"])
        card.append([when + timedelta(seconds=rng.randrange(1, 60)), "进", amount, SAVINGS, REPAID])

    def money(low, high):
        return Decimal(rng.randrange(low, high)) / 100

    savings.append([later(), "进", money(5_000_000, 9_000_000), OTHER, "工资"])
    spend(money(200_000, 300_000))
    twice = money(1_000, 50_000)
    steps = [lambda: repay(twice), lambda: (repay(twice), repay(twice, rng.randrange(5, 40))),
             lambda: repay(owed + money(1_000, 9_000)),                      # more than is owed
             lambda: spend(money(100, 5_000), "手续费", OTHER),
             lambda: [spend(part, "分期") for part in [money(1_000, 30_000)] * 3],
             lambda: spend(money(100, 90_000)),
             lambda: savings.append([later(), rng.choice("进出"), money(100, 90_000), OTHER, "转账"])]
    rng.shuffle(steps)
    for step in steps:
        step()
    spend(money(100, 90_000))
    savings.append([later(), "出", money(100, 90_000), OTHER, "转账"])
    return savings, card


def _table(own, events, *, owed=False, signed=False, title="", opening=0, stated=True):
    headers = ["交易时间", "本方账号", "对方账号", *([] if signed else ["收付标志"]), "交易金额", "币种", "摘要", "余额"]
    balance, rows = Decimal(opening), []
    for when, way, amount, peer, words in events:
        balance += amount if (way == "进") != owed else -amount
        # A signed card statement writes spending positive and money back negative.
        value = -amount if signed and way == "进" else amount
        rows.append([f"{when:%Y-%m-%d %H:%M:%S}", own, peer, *([] if signed else [way]), f"{value:.2f}", "CNY", words,
                     f"{balance:.2f}" if stated else ""])
    return _csv([title] + [""] * (len(headers) - 1), [headers, *rows]) if title else _csv(headers, rows)


def _counted(client, make_case, savings, *cards, stated=True):
    case_id = make_case(f"还款 {next(_NUMBER)}")
    register(client, case_id, ("savings.csv", _table(SAVINGS, savings, opening=1000, stated=stated)))
    for number, table in enumerate(cards):
        register(client, case_id, (f"card{number}.csv", table))
    stats = client.get("/api/stats", params={"case_id": case_id}).json()
    (total,) = stats["amount_totals"]
    return case_id, stats["flows"], Decimal(total["amount"])


def _expected(savings, card, folded=True):
    rows = [*savings, *(row for row in card if not folded or row[4] != REPAID)]
    return len(rows), sum(row[2] for row in rows)


@pytest.mark.parametrize("seed", range(6))
def test_a_repayment_written_in_both_books_counts_once(client, make_case, seed):
    rng = random.Random(seed)
    savings, card = _events(rng)
    signed = seed % 2 == 1  # signs alone need a title names_card knows, which 准贷记卡 is not
    title = rng.choice(["信用卡账单（合成）", "贷记卡交易明细（合成）", *([] if signed else ["准贷记卡对账单（合成）"])])
    for owed in (True, False):
        case_id, *counted = _counted(client, make_case, savings, _table(CARD, card, owed=owed, signed=signed, title=title))
        assert tuple(counted) == _expected(savings, card), owed
        assert balance_chain.owed_ledgers(case_id) == ({(CARD, "CNY")} if owed else set())
        # Each repayment met its own row of the other book, not another of its amount.
        when = {row["id"]: row["trade_time"] for row in db.q_raw("select id,trade_time from flows where case_id=?", [case_id])}
        assert {tuple(sorted((when[row["kept_id"]], when[row["flow_id"]]))) for row in db.q_raw(
            "select kept_id,flow_id from mirror_pairs where case_id=? and flow_id<>kept_id", [case_id])} == set(zip(
                [row[0] for row in savings if row[3] == CARD], [row[0] for row in card if row[4] == REPAID]))
        if seed == 1:  # what named the book travels with the case
            _, restored = export_import(client, case_id)
            assert balance_chain.owed_ledgers(restored) == balance_chain.owed_ledgers(case_id)
            assert client.get("/api/stats", params={"case_id": restored}).json()["flows"] == counted[0]


@pytest.mark.parametrize("ways,amount", [("进进", 500), ("进进进出进", 200)])
def test_a_book_that_could_join_both_ways_names_no_writing(client, make_case, ways, amount):
    """Money held, from -1000. Read as a debt, the rows of the one second join in another order too; where one of them
    is written twice alike, money held is left undecided rather than ruled out."""
    start = datetime(2026, 1, 10, 10)
    card = [[start, way, Decimal(amount), OTHER, "退款" if way == "进" else "消费"] for way in ways]
    if len(ways) == 2:
        card.append([start + timedelta(days=1), "出", Decimal(250), SHOP, "消费"])
    case_id = make_case(f"两种写法都接得上 {ways}")
    register(client, case_id, ("card.csv", _table(CARD, card, opening=-1000, title="信用卡账单（合成）")))
    assert client.get("/api/stats", params={"case_id": case_id}).json()["flows"] == len(card)
    assert balance_chain.owed_ledgers(case_id) == frozenset()


@pytest.mark.parametrize("balances", [(-800, -600, -600), (-800, -600, -400, -400), (-800, -800, -600)])
def test_a_book_with_one_row_printed_twice_names_no_writing(client, make_case, balances):
    """Money held, 200 received each time in one second: as a debt the rows seem to join once one is taken for a copy."""
    headers = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "摘要", "余额"]
    rows = [["2026-01-10 10:00:00", CARD, OTHER, "进", "200.00", "CNY", "退款", f"{balance}.00"] for balance in balances]
    case_id = make_case(f"重复行 {balances}")
    register(client, case_id, ("card.csv", _csv(["信用卡账单（合成）"] + [""] * 7, [headers, *rows])))
    assert balance_chain.owed_ledgers(case_id) == frozenset()


@pytest.mark.parametrize("rows", [
    [("2026-01-10 11:00:00", "进", 300, -600), ("2026-01-12 10:00:00", "进", 200, -800)],
    [("2026-01-10", "出", 200, -200), ("2026-01-10", "出", 200, -400), ("2026-01-11", "进", 100, -300),
     ("2026-01-12", "进", 100, -400)]])
def test_money_held_that_lacks_one_record_is_not_a_debt(client, make_case, rows):
    """A payment of 400, then of 200, is missing before the last row; read as a debt what is left joins."""
    headers = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "摘要", "余额"]
    lines = [[when, CARD, OTHER, way, f"{amount}.00", "CNY", "退款" if way == "进" else "消费", f"{balance}.00"]
             for when, way, amount, balance in rows]
    case_id = make_case(f"缺一行 {len(rows)}")
    register(client, case_id, ("card.csv", _csv(["信用卡账单（合成）"] + [""] * 7, [headers, *lines])))
    assert balance_chain.owed_ledgers(case_id) == frozenset()


@pytest.mark.parametrize("lowered,more,proved", [("还款", 0, True), ("消费", 0, False), ("消费", 1, True)])
def test_a_direction_the_balances_tell_does_not_prove_them_a_debt(client, make_case, lowered, more, proved):
    """A 消费 written negative is read by the debt it lowers and cannot vouch for it in turn. Three others can."""
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "币种", "摘要", "余额"]
    rows = [["2026-01-05 10:00:00", CARD, SHOP, "75.00", "CNY", "消费", "75.00"],
            ["2026-01-05 11:00:00", CARD, SHOP, "-20.00", "CNY", lowered, "55.00"],
            ["2026-01-06 12:00:00", CARD, SHOP, "31.00", "CNY", "消费", "86.00"],
            ["2026-01-07 12:00:00", CARD, SHOP, "8.00", "CNY", "消费", "94.00"]][:3 + more]
    case_id = make_case(f"方向只凭余额 {lowered} {more}")
    register(client, case_id, ("card.csv", _csv(["信用卡账单（合成）"] + [""] * 6, [headers, *rows])))
    assert client.get("/api/stats", params={"case_id": case_id}).json()["flows"] == len(rows)
    assert balance_chain.owed_ledgers(case_id) == ({(CARD, "CNY")} if proved else set())


def test_ways_read_from_the_balances_beside_a_row_prove_no_debt(client, make_case):
    """Money held, no way written: each row's two balances say it. Read as a debt they turn a payment of the card to
    the savings account into a receipt, which must not meet the real repayment of the same amount. The savings book,
    whole, writes the money it got back too."""
    day = datetime(2026, 1, 10, 10)
    savings = [[day - timedelta(days=5), "进", Decimal(6000), OTHER, "工资"], [day, "出", Decimal(500), CARD, "转账"],
               [day + timedelta(minutes=1), "进", Decimal(500), CARD, "转账"], [day + timedelta(days=5), "出", Decimal(12), OTHER, "转账"]]
    held, balance, rows = [(day - timedelta(days=2), -700, SHOP), (day - timedelta(days=1), -90, OTHER),
                           (day + timedelta(minutes=1), -500, SAVINGS), (day + timedelta(days=6), -33, SHOP)], -100, []
    for when, moved, peer in held:
        rows.append([f"{when:%Y-%m-%d %H:%M:%S}", CARD, peer, f"{abs(moved)}.00", "CNY", "转账", f"{balance}.00",
                     f"{balance + moved}.00"])
        balance += moved
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "币种", "摘要", "交易前账面余额", "交易后账面余额"]
    case_id, count, total = _counted(client, make_case, savings, _csv(["信用卡账单（合成）"] + [""] * 7, [headers, *rows]))
    assert balance_chain.owed_ledgers(case_id) == frozenset()
    assert (count, total) == (8, Decimal(6000 + 500 + 500 + 12 + 700 + 90 + 500 + 33))


PAID_BACK, BILL = "个人活期账户明细（贷款还款账户）", "信用卡账单（合成）"
INTEREST = [(-700, "转账"), (3, "利息"), (-90, "转账"), (4, "利息"), (5, "利息"), (-60, "转账"), (-500, "转账"), (-33, "转账")]
LOAN = [(-700, "还款"), (-90, "还款"), (-60, "还款"), (-500, "转账"), (-33, "还款")]
SHOP_SALES = [(-700, "转账"), (300, "POS消费"), (-90, "转账"), (410, "POS消费"), (55, "手续费返还"), (-500, "转账"), (-33, "手续费")]


@pytest.mark.parametrize("title,moves", [(PAID_BACK, INTEREST), (BILL, INTEREST), (PAID_BACK, LOAN), (BILL, LOAN),
                                         (PAID_BACK, SHOP_SALES), ("存款账户交易明细（信用卡还款账户）", SHOP_SALES)])
def test_a_deposit_whose_signs_read_like_a_cards_is_no_debt(client, make_case, title, moves):
    """Money held, a minus for money paid. A card's bill writes interest as plus and a repayment as minus, for the other
    way: read so, the payment of 500 to the savings account would meet the 500 it sent a minute before. The
    savings book, whole, writes both."""
    day, balance, rows = datetime(2026, 1, 3, 10), 5000, []
    for number, (moved, words) in enumerate(moves):
        balance += moved
        met = moved == -500
        when = datetime(2026, 1, 20, 10, 1) if met else day + timedelta(days=number if number < 6 else number + 20)
        rows.append([f"{when:%Y-%m-%d %H:%M:%S}", CARD, SAVINGS if met else OTHER, f"{moved}.00", "CNY", words, f"{balance}.00"])
    savings = [[day, "进", Decimal(6000), OTHER, "工资"], [datetime(2026, 1, 20, 10), "出", Decimal(500), CARD, "转账"],
               [datetime(2026, 1, 20, 10, 1), "进", Decimal(500), CARD, "转账"], [day + timedelta(days=40), "出", Decimal(12), OTHER, "转账"]]
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "币种", "摘要", "余额"]
    case_id, count, _ = _counted(client, make_case, savings, _csv([title] + [""] * 6, [headers, *rows]))
    assert balance_chain.owed_ledgers(case_id) == frozenset()
    assert db.q_raw("select 1 from mirror_pairs where case_id=?", [case_id]) == []


@pytest.mark.parametrize("broken", ["a row is missing", "two writings", "no such name"])
def test_a_book_that_does_not_prove_its_writing_vouches_for_nothing(client, make_case, broken):
    """The debt reading needs the name and the whole ledger. Each repayment waits as before, counted in both books:
    the savings book states no balance that could show by itself that it lacks no row (mirror_mutual)."""
    savings, card = _events(random.Random(7))
    title = "信用卡账单（合成）"
    if broken == "a row is missing":
        # The last purchase but one: far from every repayment before it, and still nothing is read as a debt.
        lost = max(number for number, row in enumerate(card[:-1]) if row[4] == "消费" and number)
        tables = [_table(CARD, card, owed=True, title=title).decode("utf-8-sig").splitlines(keepends=True)]
        del tables[0][lost + 2]
        tables, kept = ["".join(tables[0]).encode("utf-8-sig")], card[:lost] + card[lost + 1:]
    elif broken == "two writings":
        half, kept = len(card) - 1, card
        debt = sum(row[2] if row[1] == "出" else -row[2] for row in card[:half])
        tables = [_table(CARD, card[:half], owed=True, title=title),
                  _table(CARD, card[half:], opening=-debt, title=title)]
    else:
        tables, kept = [_table(CARD, card, owed=True)], card
    case_id, *counted = _counted(client, make_case, savings, *tables, stated=False)
    assert balance_chain.owed_ledgers(case_id) == frozenset()
    assert tuple(counted) == _expected(savings, kept, folded=False)


def test_two_repayments_of_one_second_stand_in_the_order_the_debt_states():
    """The debt falls from 500 to 250 to 0: the row left at 250 was booked first. Money held rises instead."""
    first, second = ({"id": number, "self_account": CARD, "currency": "CNY", "amount": Decimal(250), "balance": Decimal(left)}
                     for number, left in ((1, 250), (2, 0)))
    assert mirror_pairs._chain([second, first], False, {(CARD, "CNY")}) == [first, second]
    assert mirror_pairs._chain([first, second], False) == [second, first]
    assert mirror_pairs._chain([first, second], True) == [first, second]
    assert mirror_pairs._chain([first, second], True, {(CARD, "CNY")}) == [second, first]


def _lines(own, title, moves, *, owed=False, stated=True, lost=None):
    """One book of (day, second, way, amount, peer, summary). ``lost``: the day whose row the file leaves out, which its
    balances count."""
    balance, rows = 0, []
    for day, second, way, amount, peer, words in moves:
        balance += amount if (way == "进") != owed else -amount
        if day != lost:
            rows.append([f"2026-01-{day:02d} 10:00:{second:02d}", own, peer, way, f"{amount}.00", "CNY", words,
                         f"{balance}.00" if stated else ""])
    headers = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "摘要", "余额"]
    return _csv([title] + [""] * 7, [headers, *rows]) if title else _csv(headers, rows)


@pytest.mark.parametrize("owed", [True, False])
@pytest.mark.parametrize("lost,rules", [(None, ["mutual"]), (16, [])])
def test_a_cards_book_alone_shows_by_its_debt_that_it_lacks_no_row(client, make_case, owed, lost, rules):
    """The savings book states no balance, so only the card's own balances may prove
    that the two are one repayment. With a row missing beside the receipt they prove nothing."""
    savings = [(1, 0, "进", 5000, OTHER, "工资"), (15, 0, "出", 300, CARD, "信用卡还款"), (28, 0, "出", 20, OTHER, "转账")]
    card = [(2, 0, "出", 700, SHOP, "消费"), (12, 0, "出", 40, SHOP, "消费"), (15, 20, "进", 300, SAVINGS, REPAID),
            (16, 0, "出", 90, SHOP, "消费"), (25, 0, "出", 60, SHOP, "消费")]
    case_id = make_case(f"只有信用卡账写余额 {next(_NUMBER)}")
    register(client, case_id, ("savings.csv", _lines(SAVINGS, "", savings, stated=False)))
    register(client, case_id, ("card.csv", _lines(CARD, "信用卡账单（合成）", card, owed=owed, lost=lost)))
    assert balance_chain.owed_ledgers(case_id) == ({(CARD, "CNY")} if owed and not lost else set())
    assert sorted(row["rule"] for row in db.q_raw(
        "select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [case_id])) == rules


@pytest.mark.parametrize("owed", [True, False])
@pytest.mark.parametrize("missing", [True, False])
def test_a_debt_that_follows_its_amounts_lacks_no_row(owed, missing):
    """300 spent, 300 repaid, 300 spent, 40 spent: read the other way round the balances never follow."""
    moves, balance, rows = [-300, 300, -300, -40], 0, []
    for number, amount in enumerate(moves):
        balance += -amount if owed else amount
        if number != 1 or not missing:
            rows.append({"id": number, "self_account": CARD, "payer_account": CARD if amount < 0 else SAVINGS,
                         "payee_account": SAVINGS if amount < 0 else CARD, "amount": Decimal(abs(amount)),
                         "balance": Decimal(balance), "trade_time": datetime(2026, 1, 1 + number)})
    index = ({(CARD, "CNY"): ([row["trade_time"] for row in rows], rows)}, {}, set(), set(),
             lambda row: (row["trade_time"],) * 2)
    span = [(CARD, "CNY", datetime(2026, 1, 1), datetime(2026, 1, 4))]
    told = lambda debts: balance_chain.broken_by_time(span, index, lambda *_: False, owed=debts)
    assert told({(CARD, "CNY")} if owed else frozenset()) == [missing]


@pytest.mark.parametrize("owed,left,folds", [
    # The card owed 370 before it paid out 100 and 470 after. The receipt that comes to 370 is the 100 sent back,
    # written under the payee; one that comes to 570, what money held would have come from, is the payee's own.
    (True, "370.00", False), (True, "570.00", True), (True, "100.00", True), (True, "", True),
    # The same book as money held: -370 before, -470 after.
    (False, "-370.00", False), (False, "370.00", True), (False, "570.00", True),
])
def test_one_number_does_not_fold_what_was_sent_back_to_a_card(client, make_case, owed, left, folds):
    def book(own, *rows):
        return _csv(["信用卡账单（合成）" if own == CARD else "交易明细"] + [""] * 8, [
            ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "摘要", "余额", "交易流水号"],
            *([when, own, peer, way, amount, "CNY", "转账", balance, number] for when, peer, way, amount, balance, number in rows)])
    debt, moves = 0, []
    for day, peer, way, amount in ((3, SHOP, "出", 300), (4, OTHER, "出", 120), (6, OTHER, "进", 50), (9, SAVINGS, "出", 100),
                                   (12, SHOP, "出", 70)):
        debt += amount if way == "出" else -amount
        moves.append((f"2026-01-{day:02d} 10:00:07", peer, way, f"{amount}.00", f"{debt if owed else -debt}.00",
                      "SYN77001" if peer == SAVINGS else f"SYN8{day:04d}"))
    case_id = make_case("一个流水号，付款方是信用卡")
    register(client, case_id, ("card.csv", book(CARD, *moves)))
    register(client, case_id, ("savings.csv", book(SAVINGS, ("2026-01-09 10:00:07", CARD, "进", "100.00", left, "SYN77001"))))
    assert balance_chain.owed_ledgers(case_id) == ({(CARD, "CNY")} if owed else set())
    rules = [row["rule"] for row in db.q_raw("select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [case_id])]
    assert rules == (["serial"] if folds else [])
