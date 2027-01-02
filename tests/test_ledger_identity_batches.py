"""The number of a batch is no transaction number, however it looks in one listing: each account stands in a batch once, so
only the rest of the case tells. Where a third own number bears it on another sum or balance it proves no posting
(2026-12-29). The amounts are counted by hand. Synthetic rows only, through preview, commit, totals and canvas.
"""
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import combinations, permutations

import pytest

from app import account_identity, confirmed_totals, db
from app.same_side_pairs import undecided_count
from test_confirmed_totals import shown
from test_cross_source_support import cold_reopen, register, withdraw
from test_mirror_pending_groups import decide
from test_one_payment_many_prints import _answer
from test_ledger_fold_evidence import _check
from test_ledger_identity import ACCOUNT, COUNTERS, THIRD, _busy, _total
from test_ledger_identity_copies import OTHER_CARD
from test_ledger_identity_listed import _rows, _table

DAY, SECOND = "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"


def _loan(times=1, count=16):
    """One drawdown and its instalments, a month apart, each row with the number of its monthly batch."""
    rows, balance = [], Decimal(0)
    for number in range(count):
        side, amount = ("借", Decimal(120000)) if not number else ("贷", Decimal(5000 + 10 * number))
        balance += times * amount * (1 if side == "贷" else -1)
        rows.append((datetime(2024, 1, 21, 2, 15, 33) + number * timedelta(days=30), COUNTERS[0], side, times * amount, balance,
                     f"PL{20301001 + 7919 * number}{number:03}"))
    return rows


def _count(client, case, counted, prints):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
    _check(client, case, len(counted), prints, _total(counted))


@pytest.mark.parametrize("form", [DAY, SECOND], ids=["day", "second"])
@pytest.mark.parametrize("count", [16, 5])
def test_two_equal_loans_in_the_batches_of_a_third_are_asked(client, make_case, count, form):
    """Long enough to be read as one listing, or a few rows judged one by one."""
    loan, larger = _loan(count=count), _loan(2, count)
    case = make_case()
    register(client, case, _table("loans.csv", [(ACCOUNT, _rows(loan, form=form)), (THIRD, _rows(loan, form=form)), (OTHER_CARD, _rows(larger, form=form))]))
    _count(client, case, loan * 2 + larger, 3 * count)
    assert undecided_count(case) == count


@pytest.mark.parametrize("count,days", [(16, 0), (16, 1), (16, 3), (16, 45), (5, 3)])
def test_a_batch_taken_days_later_on_the_third_is_asked(client, make_case, count, days):
    """One batch may take two accounts on Friday and the third on Monday: an issued number names it at any distance."""
    loan = _loan(count=count)
    larger = [(at + timedelta(days=days), *row) for at, *row in _loan(2, count)]
    case = make_case()
    register(client, case, _table("loans.csv", [(ACCOUNT, _rows(loan)), (THIRD, _rows(loan))]))
    register(client, case, _table("third.csv", [(OTHER_CARD, _rows(larger))]))
    _count(client, case, loan * 2 + larger, 3 * count)
    assert undecided_count(case) == count


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_the_third_account_tells_in_every_order(client, make_case, order):
    """The third account stands in a file of its own; a file that does not bear on the loans comes too."""
    loan, larger = _loan(), _loan(2)
    files = [_table("loans.csv", [(ACCOUNT, _rows(loan, form=DAY)), (THIRD, _rows(loan, form=DAY))]),
             _table("third.csv", [(OTHER_CARD, _rows(larger, form=DAY))]),
             _table("other.csv", [("6230000000000907", _rows([(*_loan()[0][:3], Decimal(7), Decimal(7), "SYN-ELSE-30991001")], form=DAY))])]
    case = make_case()
    for place in order:
        register(client, case, files[place])
    _count(client, case, [*loan * 2, *larger, (*loan[0][:3], Decimal(7))], 49)
    assert undecided_count(case) == 16


def _with_payer(client, make_case, fee=Decimal(0)):
    loan = _loan()
    payer = "6230000000000907"
    # Sums the payer keeps as its own balance; the first row runs the other way.
    balance, book = Decimal(500000), []
    for stamp, _, side, amount, _, serial in loan:
        if side == "借":
            amount -= fee
        balance += amount if side == "借" else -amount
        book.append((stamp, ACCOUNT, "贷" if side == "借" else "借", amount, balance, serial))
    cells = [[payer if name == COUNTERS[0] else name for name in row] for row in _rows(loan)]
    case = make_case()
    register(client, case, _table("listed.csv", [(ACCOUNT, cells), (THIRD, cells)]))
    source = register(client, case, _table("payer.csv", [(payer, _rows(book))]))
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
    return case, payer, source


def test_two_copies_beside_a_short_receipt_can_still_be_one_payment(client, make_case):
    case, _, _ = _with_payer(client, make_case, Decimal("5.00"))

    def check(count, amount, waiting, open_amount):
        account_identity.ensure_all()
        assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
        stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
        assert (stats["flows"], stats["amount_totals"]) == (count, [{"currency": "CNY", "amount": amount}])
        assert shown(stats["certainty"]) == (16, "196200.00", waiting, open_amount)

    # Two copies of 120000 and a receipt for 119995 can all stand for one transfer.
    check(35, "522555.00", 19, "326355.00")
    [pair] = db.q_raw("""select p.group_key,p.left_id,p.right_id from same_side_group_pairs p
        join flows f on f.case_id=p.case_id and f.id=p.left_id
        where p.case_id=? and f.amount=120000 and judged is null""", [case])
    _answer(client, case, pair, "same")
    check(17, "316195.00", 1, "119995.00")
    [group] = db.q_raw("""select g.group_key,list(cast(g.flow_id as varchar) order by g.flow_id) member_ids
        from mirror_group_members g join flows f on f.case_id=g.case_id and f.id=g.flow_id
        where g.case_id=? and f.amount in (120000,119995) group by 1""", [case])
    assert decide(client, case, group, "same").status_code == 200
    check(16, "196200.00", 0, "0.00")


@pytest.mark.parametrize("action", ["same side", "mirror first", "withdraw"])
def test_a_loan_listed_twice_is_asked_beside_its_payer(client, database, make_case, action):
    """The other half of each payment bears its number on the payer's own account: the same sum, the other way. The book
    of one lender alone may be two loans: every row of both numbers counts and is asked, and the payer's row never adds one unasked."""
    case, payer, source = _with_payer(client, make_case)
    assert undecided_count(case) == 16
    folded = {row["flow_id"] for row in db.q("select flow_id from mirror_pairs where case_id=?", [case])}
    asked = {row["flow_id"] for row in db.q("select flow_id from mirror_group_members where case_id=?", [case])}
    paid = {row["id"] for row in db.q("select id from flows where case_id=? and self_account=?", [case, payer])}
    assert len(paid) == 16 and len(paid - folded) == 2 and paid <= folded | asked
    # 120000 + 15 × 5000 + 10 × (1 + ... + 15) = 196200 on each statement.
    # The two end rows have no neighbours on both sides. The fourteen interior rows
    # remove 71050 from 588600. Either end can still be one payment in all three prints.
    assert db.q_raw("select count(*) n, sum(amount) total from flows where case_id=?", [case]) == [
        {"n": 48, "total": Decimal("588600.00")}]
    ends = db.q_raw("""select f.id,f.self_account,f.amount from flows f where case_id=? and amount in (120000,5150)
        order by amount,id""", [case])
    assert len(ends) == 6
    assert {row["id"] for row in ends if row["self_account"] == payer} == paid - folded
    assert asked == {row["id"] for row in ends if row["self_account"] in (ACCOUNT, payer)}

    def totals(number, amount, waiting, possible):
        account_identity.ensure_all()
        assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
        stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
        assert (stats["flows"], stats["amount_totals"]) == (number, [{"currency": "CNY", "amount": amount}])
        assert shown(stats["certainty"]) == (16, "196200.00", waiting, possible)

    totals(34, "517550.00", 18, "321350.00")
    questions = confirmed_totals.questions(case)
    for amount in (Decimal("120000.00"), Decimal("5150.00")):
        facts = [questions.fact_of[row["id"]] for row in ends if row["amount"] == amount]
        assert len(set(facts)) == 3
        for size in (1, 2, 3):
            for subset in combinations(facts, size):
                assert questions.open_part(set(subset)) == ({"CNY": (size - 1, amount * (size - 1))} if size > 1 else {})
    if action == "withdraw":
        cold_reopen(database)
        totals(34, "517550.00", 18, "321350.00")
        assert withdraw(client, case, source) == 200
        totals(32, "392400.00", 16, "196200.00")
        assert undecided_count(case) == 16
        return
    if action == "mirror first":
        [group] = db.q_raw("""select g.group_key,list(cast(g.flow_id as varchar) order by g.flow_id) member_ids
            from mirror_group_members g join flows f on f.case_id=g.case_id and f.id=g.flow_id
            where g.case_id=? and f.amount=120000 group by 1""", [case])
        assert decide(client, case, group, "same").status_code == 200
        totals(33, "397550.00", 17, "201350.00")
    [pair] = db.q_raw("""select p.group_key,p.left_id,p.right_id from same_side_group_pairs p
        join flows f on f.case_id=p.case_id and f.id=p.left_id
        where p.case_id=? and f.amount=120000 and judged is null""", [case])
    _answer(client, case, pair, "same")
    totals(16, "196200.00", 0, "0.00")


@pytest.mark.parametrize("dealings", [True, False], ids=["a holder's dealings", "a loan"])
def test_a_third_number_with_the_same_book_speaks_for_no_batch(client, make_case, dealings):
    """What the holder pays to many at many hours is one book. A loan of one lender may be three: each row counts and is asked."""
    book = _busy() if dealings else _loan()
    case = make_case()
    register(client, case, _table("listed.csv", [(own, _rows(book)) for own in (ACCOUNT, THIRD, OTHER_CARD)]))
    _count(client, case, book * (1 if dealings else 3), 3 * len(book))
    assert undecided_count(case) == (0 if dealings else len(book))


@pytest.mark.parametrize("verdict", ["same", "separate"])
def test_a_short_receipt_stays_open_beside_the_other_copy_after_the_mirror_decision(client, make_case, verdict):
    case, _, _ = _with_payer(client, make_case, Decimal("5.00"))
    [group] = db.q_raw("""select g.group_key,list(cast(g.flow_id as varchar) order by g.flow_id) member_ids
        from mirror_group_members g join flows f on f.case_id=g.case_id and f.id=g.flow_id
        where g.case_id=? and f.amount in (120000,119995) group by 1""", [case])
    assert decide(client, case, group, "same").status_code == 200
    selected = [row["id"] for row in db.q_raw("""select id from flows where case_id=?
        and (amount=119995 or (amount=120000 and self_account=?))""", [case, THIRD])]
    assert len(selected) == 2
    def certain():
        return shown(client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["certainty"])
    assert certain() == (16, "196200.00", 18, "206360.00")
    assert confirmed_totals.open_among(int(case), selected) == ("settled", {"CNY": (1, Decimal("119995.00"))})
    assert confirmed_totals.open_among(int(case), group["member_ids"]) == ("settled", {})
    [pair] = db.q_raw("""select p.group_key,p.left_id,p.right_id from same_side_group_pairs p
        join flows f on f.case_id=p.case_id and f.id=p.left_id
        where p.case_id=? and f.amount=120000 and judged is null""", [case])
    _answer(client, case, pair, verdict)
    assert confirmed_totals.open_among(int(case), selected) == ("settled", {})
    if verdict == "same":
        assert certain() == (16, "196200.00", 0, "0.00")
