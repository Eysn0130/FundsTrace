"""Two equal transfers, and one of the two books' clocks off by a fixed time: the second receipt bears the time of the first payment.

The two minutes alone would join a payment with the other one's receipt. Every number is synthetic.
"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import db
from test_mirror_cards import A, B, CA, CB, SHOP, _book, _case, _holders, _state

DAY = 86400


def _whole(own, card, moves):
    """A book whose balances follow its rows, with business of its own ten days before and after."""
    left, rows = Decimal("5000.00"), []
    for clock, flag, peer, amount in (("2041-03-05 09:00:00", "进", SHOP, "2.00"), *moves, ("2041-03-25 09:00:00", "进", SHOP, "2.00")):
        left += Decimal(amount) if flag == "进" else -Decimal(amount)
        rows.append((clock, flag, peer, amount, {"交易余额": f"{left:.2f}"}))
    return _book(own, card, *rows)


def _at(seconds):
    return (datetime(2041, 3, 15, 10) + timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")


def _members(off, paid, *, whole, card):
    """A's payments ``paid`` seconds after ten, B's receipts of them by a clock ``off`` seconds away."""
    pay = [(_at(at), "出", CB if card else B, "300.00") for at in paid]
    got = [(_at(at + off), "进", A, "300.00") for at in paid]
    make = _whole if whole else lambda own, number, moves: _book(own, number, *moves)
    return [make(A, CA, sorted(pay)), make(B, CB if card else "", sorted(got))]


def _joined(cid):
    """The seconds between the payment and the receipt of every joined pair of 300."""
    return [(row["got"] - row["paid"]).total_seconds() for row in db.q_raw("""select p.trade_time paid,g.trade_time got from mirror_pairs m
        join flows p on p.id in (m.flow_id,m.kept_id) and p.self_account=p.payer_account join flows g on g.id in (m.flow_id,m.kept_id) and g.self_account=g.payee_account
        where m.case_id=? and m.flow_id<>m.kept_id and p.amount=300""", [cid])]


@pytest.mark.parametrize("card,whole", [(False, True), (True, False), (True, True)], ids=["accounts", "card", "card-whole"])
@pytest.mark.parametrize("off,paid", [
    (-1200, (0, 1200)), (-1200, (0, 1195)), (-1200, (0, 1300)), (-10000, (0, 10000)), (-DAY - 3600, (0, DAY + 3603)), (-128, (0, 130)), (-128, (0, 190)),
    (1200, (0, 1200)), (DAY, (0, DAY)), (-1200, (0, 1200, 2400)), (1200, (0, 1200, 2400)), (-1200, (0, 1200, 2400, 3600)),
    # Three in even steps: no lone payment and lone receipt are equally far from any one pair, only the whole chain is.
    (-4000, (0, 4000, 8000)), (-5400, (0, 5400, 10800)), (-20000, (0, 20000, 40000)), (20000, (0, 20000, 40000)), (-20000, (0, 20000, 40060, 59990)),
    # The two transfers take up to ten minutes more or less.
    (-1200, (0, 1500)), (-1200, (0, 700)),
])
def test_two_transfers_read_crosswise_wait(client, make_case, card, whole, off, paid):
    cid = _case(client, make_case, *_members(off, paid, whole=whole, card=card))
    assert _joined(cid) == [] and _state(client, cid)[2] >= 1


@pytest.mark.parametrize("card,whole", [(False, True), (True, False)], ids=["accounts", "card"])
def test_the_right_clock_joins_them(client, make_case, card, whole):
    cid = _case(client, make_case, *_members(2, (0, 10000), whole=whole, card=card))
    assert _joined(cid) == [2, 2]


@pytest.mark.parametrize("lone_paid,lone_got", [
    # Both lone rows stand there, and no one clock makes them this pair's: 50 and 30 minutes, or beyond three days.
    (3000, -1800), (4 * DAY, -4 * DAY),
], ids=["two-clocks", "far"])
def test_lone_rows_that_no_one_clock_explains_leave_the_pair(client, make_case, lone_paid, lone_got):
    pay = [(_at(at), "出", CB, "300.00") for at in (0, lone_paid)]
    got = [(_at(at), "进", A, "300.00") for at in (0, lone_got)]
    cid = _case(client, make_case, _book(A, CA, *pay), _book(B, CB, *sorted(got)))
    assert _joined(cid) == [0]


def test_the_order_of_import_does_not_matter(client, make_case):
    members = [*_members(-1200, (0, 1200), whole=False, card=True), _holders((A, CA, "合成甲"), (B, CB, "合成乙"))]
    states = [_state(client, _case(client, lambda name, turn=turn: make_case(f"{name} {turn}"), *order))
              for turn, order in enumerate((members, members[::-1]))]
    assert states[0] == states[1] and states[0][0] == []
