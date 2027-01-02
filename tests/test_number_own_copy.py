"""A number is proved although the book of one payer was delivered under two names and is counted once (``number_proof._whose``).

Each of its payments may stand beside a receipt of the same book with its bank number, second and amount. Seen from the copy of
the payment that receipt is in "another" book, and the number was taken for that book's: 2027-01-02. Synthetic rows only.
"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import db, number_proof
from test_cross_source_support import register, withdraw
from test_ledger_identity import ACCOUNT, COUNTERS, THIRD, _busy
from test_ledger_identity_copies import _sheet
from test_mirror_cards import B, E, SHOP
from test_mirror_mutual_copies import _settle
from test_number_folds import _force

N, OTHER, UNKNOWN = "6222000099990003", "7000000000000606", "6222000066660007"
PAID = [(datetime(2026, 1, 5, 10, 30), "300.00"), (datetime(2026, 1, 6, 11, 30), "410.00"), (datetime(2026, 1, 8, 12, 30), "520.00")]
BY_E = (datetime(2026, 1, 9, 13, 30), "630.00")


def _payer():
    """The payer's book under both names: every payment to N beside a receipt with its bank number, second and amount."""
    moves = [(at, peer, side, Decimal(amount), None, f"SYN-TX-7300{n}1") for n, (at, amount) in enumerate(PAID)
             for peer, side in ((COUNTERS[n], "贷"), (N, "借"))]
    rows, balance = [], Decimal(20000)
    for at, peer, side, amount, _, serial in sorted([*_busy(), *moves], key=lambda row: row[0]):
        balance += amount if side == "贷" else -amount
        rows.append((at, peer, side, amount, balance, serial))
    late = len(rows) - 5  # The second name lacks one posting, so the two are counted once and not one account.
    return rows, rows[:late] + rows[late + 1:]


def _plain(own, holder, *moves):
    """A book without balances: ``(time, other number, side, amount, bank number)``, among business of its own."""
    ends = [(at, SHOP, "借", "5.00", "") for at in (datetime(2025, 12, 1, 9), datetime(2026, 2, 20, 9))]
    rows = [f"{at:%Y-%m-%d %H:%M:%S},{own},{holder},{peer},,{side},{amount},,{serial}" for at, peer, side, amount, serial in sorted([*ends, *moves])]
    return f"{own}.csv", "\n".join(["交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,交易流水号", *rows, ""]).encode()


def _files(copies):
    """{name: file}: the payer's book, E's, which writes N once more, and B's with the receipt of each."""
    first, second = _payer()
    late = timedelta(seconds=2)
    return {
        "payer": _sheet("payer.csv", [(ACCOUNT, first), (THIRD, second)][:1 + copies]),
        "other": _plain(E, "赵六", (BY_E[0], N, "借", BY_E[1], "")),
        "paid": _plain(B, "张三", *((at + late, ACCOUNT, "贷", amount, "") for at, amount in PAID), (BY_E[0] + late, E, "贷", BY_E[1], "")),
        # A third book holds a receipt with the first payment's own bank number, from a number nothing explains.
        "third": _plain(OTHER, "孙七", (PAID[0][0], UNKNOWN, "贷", PAID[0][1], "SYN-TX-730001")),
    }


def _case(client, make_case, order, copies=True):
    cid, files = make_case("Synthetic payer under two names"), _files(copies)
    for name in order:
        register(client, cid, files[name])
    _settle(cid, copies)
    return cid


def _joined(cid):
    return [row["rule"] for row in db.q_raw("select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])].count("number")


@pytest.mark.parametrize("copies", [False, True])
@pytest.mark.parametrize("order", [("payer", "other", "paid"), ("paid", "other", "payer")])
def test_the_payers_own_second_name_is_no_other_book(client, make_case, order, copies):
    cid = _case(client, make_case, order, copies)
    if copies:
        # The fault needs a copy of a payment to N whose bank number a receipt of the same book bears.
        assert db.q_raw("""select count(*) n from same_side_folds s join flows f on f.id=s.flow_id
            where s.case_id=? and s.flow_id<>s.kept_id and f.payee_account=?""", [cid, N])[0]["n"] == len(PAID)
    assert number_proof.prove(cid, N, B).proved and _joined(cid) == 4


@pytest.mark.parametrize("order", [("payer", "other", "paid", "third"), ("third", "paid", "other", "payer")])
def test_a_third_books_receipt_still_speaks_against_the_number(client, make_case, order):
    cid = _case(client, make_case, order)
    assert number_proof.prove(cid, N, B).reason == "another_book" and _joined(cid) == 0


def test_a_payment_decided_to_be_a_third_books_still_speaks_against_the_number(client, make_case):
    cid = _case(client, make_case, ("payer", "other", "paid"))
    register(client, cid, _plain(OTHER, "孙七", (PAID[0][0], UNKNOWN, "贷", PAID[0][1], "")))
    _settle(cid)
    ids = [db.q_raw("""select min(coalesce(s.kept_id,f.id)) id from flows f left join same_side_folds s on s.case_id=f.case_id and s.flow_id=f.id
        where f.case_id=? and f.amount=? and """ + where, [cid, PAID[0][1], *args])[0]["id"]
           for where, args in (("f.payee_account=?", [N]), ("f.self_account=?", [OTHER]))]
    _force(cid, ids, "user")
    assert number_proof.prove(cid, N, B).reason == "another_book"


def test_the_copy_withdrawn_and_added_again_changes_nothing(client, make_case):
    """A second table lists the book under both names. The proof stands with it, without it, and with it once more."""
    cid, files = make_case("Synthetic copy that comes and goes"), _files(True)
    register(client, cid, _sheet("first.csv", [(ACCOUNT, _payer()[0])]))
    copy = register(client, cid, files["payer"])
    for name in ("other", "paid"):
        register(client, cid, files[name])
    _settle(cid)
    assert _joined(cid) == 4
    assert withdraw(client, cid, copy) == 200
    _settle(cid, False)
    assert _joined(cid) == 4
    register(client, cid, files["payer"])
    _settle(cid)
    assert _joined(cid) == 4 and number_proof.prove(cid, N, B).proved
