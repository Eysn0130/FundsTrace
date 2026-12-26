"""The ``mutual`` rule where one ledger was delivered under two numbers and is counted once, though nothing says the
numbers are one account: the payer's book still names whichever number it knows."""
from datetime import timedelta
from decimal import Decimal

import pytest

from app import account_identity, db
from test_cross_source_support import register, withdraw
from test_ledger_identity import ACCOUNT, START, THIRD, _busy
from test_ledger_identity_copies import _sheet

PAYS, SHOP = "6217000000000777", "6217000000000801"
SUM, AT = Decimal("777.77"), START + timedelta(days=4, hours=1)


def _with(*clocks):
    """The busy ledger with one more receipt from PAYS at each of these times."""
    more = [(clock, PAYS, "贷", SUM, None, f"SYN-IN-{number}") for number, clock in enumerate(clocks)]
    rows, balance = [], Decimal(20000)
    for clock, peer, side, amount, _, serial in sorted([*_busy(), *more]):
        balance += amount if side == "贷" else -amount
        rows.append((clock, peer, side, amount, balance, serial))
    return rows


def _payer(*payments):
    """PAYS' own book, which writes no balances: ``(time, number paid)``, among business of its own."""
    ends = [(AT - timedelta(days=30), SHOP, "5.00"), (AT + timedelta(days=30), SHOP, "6.00")]
    lines = [f"{clock:%Y-%m-%d %H:%M:%S},{PAYS},张三,{peer},{'李四' if peer else ''},借,{amount},"
             for clock, peer, amount in sorted([*ends, *((clock, peer, SUM) for clock, peer in payments)])]
    return "payer.csv", "\n".join(["交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额", *lines, ""]).encode()


def _case(client, make_case, payments, receipts=(AT + timedelta(seconds=4),), copies=True):
    cid, rows = make_case("Synthetic copies of one ledger"), _with(*receipts)
    copy = len(rows) - 5  # The second number lacks one posting, so the two are counted once and not one account.
    listed = [(ACCOUNT, rows), (THIRD, rows[:copy] + rows[copy + 1:])] if copies else [(ACCOUNT, rows)]
    first = register(client, cid, _payer(*payments))
    register(client, cid, _sheet("listed.csv", listed))
    _settle(cid, copies)
    return cid, first


def _settle(cid, copies=True):
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)
    verdicts = {row["verdict"] for row in db.q_raw("select verdict from standing_ledger_identity_pairs where case_id=?", [cid])}
    assert (account_identity.ONCE in verdicts) is copies


def _pairs(cid):
    return [row["rule"] for row in db.q_raw("select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])]


def _counted(client, cid):
    """How many payments of the sum the case counts."""
    return db.q_raw("""select count(distinct coalesce(p.kept_id,s.kept_id,f.id)) n from flows f
        left join same_side_folds s on s.case_id=f.case_id and s.flow_id=f.id
        left join mirror_pairs p on p.case_id=f.case_id and p.flow_id=coalesce(s.kept_id,f.id)
        where f.case_id=? and f.amount=?""", [cid, SUM])[0]["n"]


@pytest.mark.parametrize("copies", [False, True])
@pytest.mark.parametrize("paid", [ACCOUNT, THIRD])
def test_a_payment_meets_its_receipt_under_either_number(client, make_case, paid, copies):
    if paid == THIRD and not copies:
        return
    cid, _ = _case(client, make_case, [(AT, paid)], copies=copies)
    assert _pairs(cid) == ["mutual"] and _counted(client, cid) == 1


@pytest.mark.parametrize("paid", [ACCOUNT, THIRD])
@pytest.mark.parametrize("second", [
    timedelta(seconds=1), timedelta(seconds=90), timedelta(days=3)], ids=["at once", "in the window", "days later"])
@pytest.mark.parametrize("named", ["the other number", "nobody"])
def test_a_second_payment_that_may_mean_the_same_ledger_keeps_both_waiting(client, make_case, paid, second, named):
    other = {ACCOUNT: THIRD, THIRD: ACCOUNT}[paid] if named == "the other number" else ""
    cid, _ = _case(client, make_case, [(AT, paid), (AT + second, other)])
    assert _pairs(cid) == [] and _counted(client, cid) == 3


def test_one_receipt_is_never_the_other_side_of_two_payments(client, make_case):
    """One payment to each number, and one receipt, which both numbers hold."""
    later = AT + timedelta(seconds=30)
    cid, _ = _case(client, make_case, [(AT, ACCOUNT), (later, THIRD)], receipts=(AT + timedelta(seconds=15),))
    assert _pairs(cid) == [] and _counted(client, cid) == 3


def test_withdrawing_the_payers_book_leaves_the_receipt_alone(client, make_case):
    cid, payer = _case(client, make_case, [(AT, THIRD)])
    assert _pairs(cid) == ["mutual"]
    assert withdraw(client, cid, payer) == 200
    _settle(cid)
    assert _pairs(cid) == [] and _counted(client, cid) == 1


@pytest.mark.parametrize("paid", [ACCOUNT, THIRD])
def test_a_pair_told_apart_stays_apart_under_either_number(client, make_case, paid):
    cid, _ = _case(client, make_case, [(AT, paid)])
    [pair] = db.q_raw("select kept_id,peer_id from mirror_pairs where case_id=? and flow_id=kept_id", [cid])
    ids = [pair["kept_id"], pair["peer_id"]]
    from app import mirror_mutual, mirror_pairs
    classes = mirror_pairs._Classes(cid)
    serials = mirror_pairs._Serials(cid, mirror_pairs._mark_reused(
        mirror_pairs._rule_candidates(cid, classes.books), classes.reused_numbers))
    assert len(mirror_mutual.folds(cid, classes, {}, frozenset(), serials)) == 1
    assert not mirror_mutual.folds(cid, classes, {}, classes.expand({frozenset(ids)}), serials)
    # What another rule or the user decided of the row kept holds for its copy.
    assert not mirror_mutual.folds(cid, classes, {ids[0]: -1, ids[1]: -2}, frozenset(), serials)
