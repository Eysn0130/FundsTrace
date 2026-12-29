"""Where one payment equals a receipt: what the balances of the book let the program say of it, and what it leaves open.
Synthetic books only."""
from datetime import datetime, timedelta
from itertools import groupby, permutations, product
import random

import pytest

from app import db, ledger_navigation
from app.services import tracing
from test_proven_destinations import A, B, C, D, E, NAMES, imported, rows_by, statement, trace
from test_trace_retained_balance import _step

START = datetime(2026, 5, 19, 9)


def book(rows, balances="running", opening=0):
    """(moment, peer, in or out, amount) rows in the order they were booked, as the bank prints them."""
    held, lines = opening, []
    for moment, _peer, side, amount in rows:
        held += amount if side == "进" else -amount
        lines.append({"running": f"{held}.00", "zero": "0.00", "same": "77.00", "none": ""}[balances])
    text = statement(A, *((str(moment), peer, side, f"{amount}.00") for moment, peer, side, amount in rows)).decode().splitlines()
    return "".join(f"{line},{value}\n" for line, value in zip(text, ["余额", *lines], strict=True)).encode()


def at(**after):
    return START + timedelta(**after)


def decided(client, cid, content, peer=B, amount="100.00", direction="target"):
    imported(client, cid, content, "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[(peer, A, amount) if direction == "target" else (A, peer, amount)]
    row = db.q("select *,cast(trade_time as varchar) _precise_time from effective_flows where case_id=? and id=?", [cid, int(anchor)])[0]
    return anchor, ledger_navigation.proven(cid, A, tracing._anchor(row), direction)


OTHERS = [(at(hours=2 * n + 1), E, "出", 7 + n) for n in range(13)]
LATER = [(at(days=2), D, "出", 100), (at(days=5), E, "进", 1), (at(days=6), E, "出", 1)]
RECEIPT = (START, B, "进", 100)


@pytest.mark.parametrize("balances", ["zero", "same", "none"])
@pytest.mark.parametrize("rows, settled", [
    # An equal payment two days on, thirteen others between, and one 63 seconds before the receipt.
    ([(at(seconds=-63), C, "出", 100), RECEIPT, *OTHERS, *LATER], False),
    ([RECEIPT, *OTHERS, *LATER], False),
    ([RECEIPT, OTHERS[0], *LATER], False),
    ([(at(seconds=-63), C, "出", 100), RECEIPT, *LATER], False),
    # Beside another of its second either may be the next.
    ([RECEIPT, (at(days=2), E, "出", 7), *LATER], False),
    # The next row of the book, and no equal payment that may have been made from the receipt.
    ([RECEIPT, *LATER], True),
    ([(at(hours=-1), C, "出", 100), (at(seconds=-63), C, "出", 99), RECEIPT, *LATER], True),
])
def test_an_equal_sum_alone_settles_only_the_next_payment(client, make_case, balances, rows, settled):
    cid = make_case("SYN equal sum alone")
    anchor, decision = decided(client, cid, book([(at(days=-9), E, "进", 1), *rows], balances))
    if settled:
        assert (decision["status"], [row["payee_account"] for row in decision["rows"]]) == ("proven", [D])
    else:
        assert (decision["status"], decision["rule"], decision["rows"]) == ("pending", "equal_sum_alone", [])
        # What may be it is still listed.
        assert D in {row["payee_account"] for row in decision["candidates"]}
        trace(client, cid, anchor, "target")
        assert _step(client, cid, anchor)["status"] == "pending"


@pytest.mark.parametrize("rows, settled", [
    ([(at(hours=-9), D, "进", 100), (at(hours=-8), E, "进", 7), (START, B, "出", 100)], False),
    ([(at(hours=-9), D, "进", 100), (START, B, "出", 100), (at(seconds=26), C, "进", 100)], False),
    ([(at(hours=-9), D, "进", 100), (START, B, "出", 100), (at(hours=1), C, "进", 100)], True),
])
def test_an_equal_sum_alone_settles_only_the_receipt_just_before(client, make_case, rows, settled):
    cid = make_case("SYN equal sum alone")
    rows = [(at(days=-9), E, "出", 1), *rows, (at(days=9), E, "出", 1)]
    _anchor, decision = decided(client, cid, book(rows, "zero"), direction="source")
    assert (decision["status"], decision["rule"]) == (("proven", "exact_amount") if settled else ("pending", "equal_sum_alone"))


def test_balances_that_move_go_on_settling_an_equal_sum(client, make_case):
    cid = make_case("SYN equal sum with balances")
    _anchor, decision = decided(client, cid, book(
        [(at(days=-9), E, "进", 1), (at(seconds=-63), C, "出", 100), RECEIPT, *OTHERS, *LATER], opening=5000))
    assert (decision["status"], decision["rule"]) == ("proven", "exact_amount")


def crowded():
    """A receipt paid out a second later, in an account whose minutes nearly all hold several rows."""
    rows = []
    for minute in range(-4, 5):
        for second, side, amount in ((5, "进", 40 + minute), (5, "出", 40 + minute), (31, "进", 60 + minute), (32, "出", 60 + minute)):
            if minute:
                rows.append((at(minutes=minute, seconds=second), E, side, amount))
    here = [(START, B, "进", 100), (at(seconds=1), D, "出", 100)]
    return [*rows[:16], *here, *rows[16:]]


def test_a_payment_before_the_doubt_is_settled(client, make_case):
    """The next credit shares its second with a debit no balance places; the payment came a minute earlier."""
    cid = make_case("SYN before the doubt")
    anchor, decision = decided(client, cid, book(crowded()))
    assert (decision["status"], [row["payee_account"] for row in decision["rows"]]) == ("proven", [D])
    trace(client, cid, anchor, "target")
    proof = _step(client, cid, anchor)["proof"]
    assert (proof["grade"], proof["lower"], proof["upper"]) == ("balance_proven", "100.00", "100.00")


def orders(rows):
    """Every order the written times and balances allow: [(peer, side, amount), …]. Without one that joins, all."""
    groups = [list(group) for _, group in groupby(rows, key=lambda row: row[0])]
    every = [[row for group in order for row in group] for order in product(*(permutations(group) for group in groups))]

    def joins(order):
        held = None
        for _moment, _peer, side, amount, balance in order:
            if held is not None and held + (amount if side == "进" else -amount) != balance:
                return False
            held = balance
        return True
    return [order for order in every if joins(order)] or every


def paid_from(order):
    """The rows an order lets one call the destination of the receipt: the one equal payment before the next credit,
    or the payment that took all there was, the receipt alone."""
    place = next(index for index, row in enumerate(order) if row[1] == B)
    window = []
    for row in order[place + 1:]:
        if row[2] == "进":
            break
        window.append(row)
    equal = [row for row in window if row[3] == 100]
    alone = equal[:1] if equal and window[0] is equal[0] and order[place][4] == 100 and equal[0][4] == 0 else []
    return {row[1] for row in (equal if len(equal) == 1 else alone)}


def shuffled(rnd, group):
    group = list(group)
    return rnd.sample(group, len(group))


@pytest.mark.parametrize("seed", range(4))
def test_no_order_the_book_allows_denies_what_is_settled(client, make_case, seed):
    """Small books of crowded seconds: a destination is stated only where every order the originals allow has it."""
    rnd, stated = random.Random(seed), 0
    for number in range(6):
        cid = make_case(f"SYN crowded {seed}-{number}")
        opening = rnd.choice([0, 0, 30])
        rows, held = [], opening + 500
        moments = sorted(rnd.choice(range(0, 5)) for _ in range(6))
        rows.append((at(hours=-1), E, "出", 500))
        held -= 500
        place = rnd.randrange(3)
        peers = [C, D, "6222000060000006", "6222000070000007", "6222000080000008", "6222000090000009"]
        for index, second in enumerate(moments):
            if index == place:
                rows.append((at(seconds=second), B, "进", 100))
                held += 100
                continue
            amount = rnd.choice([100, 100, 30, 50])
            side = "出" if held >= amount and rnd.random() < .65 else "进"
            held += amount if side == "进" else -amount
            rows.append((at(seconds=second), peers[index], side, amount))
        rows += [(at(hours=1), E, "进", 9), (at(hours=2), E, "出", 9)]
        held, printed = opening + 500, []
        for row in rows:
            held += row[3] if row[2] == "进" else -row[3]
            printed.append((*row, held))
        # The file lists the rows of one second in any order.
        listed = [row for _, group in groupby(printed, key=lambda row: row[0]) for row in shuffled(rnd, group)]
        lines = statement(A, *((str(row[0]), row[1], row[2], f"{row[3]}.00") for row in listed)).decode().splitlines()
        content = "".join(f"{line},{value}\n" for line, value in zip(lines, ["余额", *(f"{row[4]}.00" for row in listed)], strict=True)).encode()
        _anchor, decision = decided(client, cid, content)
        allowed = [paid_from(order) for order in orders(printed)]
        if decision["status"] == "proven" and decision["rule"] == "exact_amount":
            stated += 1
            [found] = decision["rows"]
            assert all(found["payee_account"] in peers_ for peers_ in allowed), (printed, listed)
    print("stated", seed, stated)
