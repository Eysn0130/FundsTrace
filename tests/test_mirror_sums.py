"""A whole book may still hold several transfers in one row: a row that fits by amount and minute is then no proof (``mirror_sums``).

Two books pay an outsider and B the same amounts at the same minutes, B's inside a larger sum. Every number is synthetic.
"""
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app import db, mirror_pairs, mirror_sums, number_proof
from test_mirror_cards import A, B, D, SHOP, _book, _case, _holders, _state
from test_number_proof import E, N, PAYMENTS, _members

CLEAN = ["number"] * 4


def _sums(*, name="", number="", day=None, times=7, beside=range(4)):
    """A larger row beside each payment, or beside those numbered ``beside``."""
    more = {A: [], E: []}
    for book, clock, amount in (PAYMENTS[at] for at in beside):
        when = f"{date.fromisoformat(clock[:10]) + timedelta(days=day)} 00:20:00" if day else clock[:-1] + "9"
        more[book].append((when, "出", number, f"{Decimal(amount) * times:.2f}", {"对手户名": name}))
    return more


def test_the_proof_stands_without_a_sum(client, make_case):
    assert _state(client, _case(client, make_case, *_members())) == (CLEAN, 4, 0)


@pytest.mark.parametrize("sums", [_sums(), _sums(name="合成代发"), _sums(day=1), _sums(day=-1), _sums(number="6222000099990077"), _sums(number=B)],
                         ids=["nobody", "name", "next-day", "day-before", "unexplained-number", "to-the-receiver"])
def test_payments_that_may_lie_in_a_sum_are_asked(client, make_case, sums):
    """Eight rows of the four amounts and the four sums are counted, and every payment has its question."""
    rules, counted, waiting = _state(client, _case(client, make_case, *_members(extra=sums)))
    assert (rules, counted) == ([], 12) and waiting >= 4


def test_a_sum_paid_to_a_company_the_case_knows_is_a_sum_too(client, make_case):
    members = [*_members(extra=_sums(number=SHOP)), _holders((SHOP, "", "合成代发公司"))]
    rules, counted, waiting = _state(client, _case(client, make_case, *members))
    assert (rules, counted) == ([], 12) and waiting >= 4


# Beside one payment only: the three others, on three days, of three amounts and from two books, still prove the number.
@pytest.mark.parametrize("beside,folded", [((0,), 4), ((3,), 4), ((0, 1), 0), ((0, 2), 0)], ids=["first", "last", "two-days-left", "one-book-left"])
def test_a_sum_takes_the_evidence_and_not_the_match(client, make_case, beside, folded):
    rules, counted, waiting = _state(client, _case(client, make_case, *_members(extra=_sums(beside=beside))))
    assert (len(rules), counted) == (folded, 8 + len(beside) - folded) and waiting >= 4 - folded


@pytest.mark.parametrize("sums", [
    # Too far away, no larger than the payment, under the very number, or to a third book of the case.
    _sums(day=9), _sums(times=Decimal("0.5")), _sums(number=N), _sums(number=D),
], ids=["far", "smaller", "same-number", "to-a-book"])
def test_other_rows_take_nothing_away(client, make_case, sums):
    assert _state(client, _case(client, make_case, *_members(extra=sums), _book(D, "", ("2041-06-01 10:00:00", "进", SHOP, "5.00"))))[0] == CLEAN


@pytest.mark.parametrize("number", [B, SHOP], ids=["to-the-receiver", "to-a-known-company"])
def test_a_right_match_beside_such_a_row_stays_where_the_others_prove_the_number(client, make_case, number):
    members = [*_members(extra=_sums(number=number, beside=(1,))), _holders((SHOP, "", "合成代发公司"))]
    cid = _case(client, make_case, *members)
    writers = {row["id"]: B for row in db.q_raw("select id from flows where case_id=? and self_account in (?,?) and amount in (300,410,520,630)", [cid, A, E])}
    # The sign is there, on that one payment, and all four are matched.
    assert list(mirror_sums.signs(cid, writers, mirror_pairs._Classes(cid), ()).values()) == ["sum"]
    assert _state(client, cid)[0] == CLEAN


def _balanced(book, moves):
    left, rows = Decimal("9000.00"), []
    for clock, flag, peer, amount in sorted(moves):
        left += Decimal(amount) if flag == "进" else -Decimal(amount)
        rows.append((clock, flag, peer, amount, {"交易余额": f"{left:.2f}"}))
    return _book(book, "", *rows)


# D says it paid A long before; A's book is whole there.
SAID = ("2041-02-15 10:00:00", "出", A, "77.00")
ITS_ROW = (("2041-02-15 10:00:01", "进", "", "77.00"),)


@pytest.mark.parametrize("own,folded", [
    ((), 0),  # A's book has no such row.
    (ITS_ROW, 4),
    ((("2041-02-17 10:00:01", "进", "", "77.00"),), 4),  # Booked two days later.
    ((("2041-02-15 10:00:01", "进", "", "76.50"),), 4),  # Less a fee.
    ((("2041-02-15 10:00:01", "进", "", "50.00"),), 0),
], ids=["none", "its-row", "later", "fee", "another-amount"])
def test_a_book_that_leaves_out_a_transfer_others_name_proves_nothing(client, make_case, own, folded):
    moves = [("2041-02-11 10:00:00", "进", SHOP, "5.00"), *own, ("2041-02-25 10:00:00", "进", SHOP, "5.00"),
             *((clock, "出", N, amount) for book, clock, amount in PAYMENTS if book == A), ("2041-03-25 10:00:00", "进", SHOP, "5.00")]
    members = [one for one in _members() if A[-3:] not in one[0]]
    cid = _case(client, make_case, _balanced(A, moves), *members, _book(D, "", SAID))
    rules, counted, waiting = _state(client, cid)
    # What A and D write of each other is a question of its own where A's row may be it. D names A, A's book is whole and
    # holds one such row a second later: that is the transfer, by the rule for a named book.
    named = own == ITS_ROW
    # Three five-yuan control credits, one payment by D, four debits and
    # four receipts, plus the optional credit on A. No other row can vanish.
    assert counted == 3 + 1 + 2 * len(PAYMENTS) + len(own) - folded - int(named)
    assert Counter(rules) == Counter(["number"] * folded + ["named"] * named)

    def members(rows):
        by_pair = {}
        for row in rows:
            by_pair.setdefault(row["g"], []).append((row["owner"], row["amount"]))
        return sorted(sorted(pair) for pair in by_pair.values())

    # Check both sides of each economic payment, even when their plausible
    # partners happen to have the same amount. A/D are a separate question.
    expected = sorted(sorted([(payer, Decimal(value)), (B, Decimal(value))]) for payer, _, value in PAYMENTS)
    paired = db.q_raw("""select p.kept_id g,f.self_account owner,f.amount from mirror_pairs p
                         join flows f on f.id=p.flow_id and f.case_id=p.case_id
                         where p.case_id=? and p.rule='number'""", [cid])
    asked = db.q_raw("""select g.group_key g,f.self_account owner,f.amount from mirror_group_members m
                        join mirror_groups g using(case_id,group_key)
                        join flows f on f.id=m.flow_id and f.case_id=m.case_id
                        where m.case_id=? and g.verdict is null and f.amount in (300,410,520,630)""", [cid])
    assert members(paired) == (expected if folded else [])
    assert members(asked) == ([] if folded else expected)
    assert waiting >= len(expected) - folded
    if named:
        assert counted == 8
        pair = db.q_raw("""select f.self_account own,f.amount from mirror_pairs p
            join flows f on f.id=p.flow_id and f.case_id=p.case_id
            where p.case_id=? and p.rule='named'""", [cid])
        assert sorted((r["own"], r["amount"]) for r in pair) == sorted([(A, Decimal("77.00")), (D, Decimal("77.00"))])


def test_a_book_whose_balances_do_not_tell_is_not_said_to_leave_out(client, make_case):
    """Without balances the row may just be missing from the file: that is no sign of a sum."""
    cid = _case(client, make_case, *_members(), _book(D, "", SAID))
    assert _state(client, cid)[0] == CLEAN


def test_the_signs_by_themselves(client, make_case):
    cid = _case(client, make_case, *_members(extra=_sums()))
    writers = [row["id"] for row in db.q_raw("select id from flows where case_id=? and payee_account=?", [cid, N])]
    classes = mirror_pairs._Classes(cid)
    writers = dict.fromkeys(writers, B)
    assert mirror_sums.signs(cid, writers, classes, ()) == dict.fromkeys(writers, "sum")
    # A sum that is one transfer with another row holds nothing else.
    larger = [row["id"] for row in db.q_raw("select id from flows where case_id=? and coalesce(payee_account,'')='' and amount>1000", [cid])]
    assert len(larger) == 4 and mirror_sums.signs(cid, writers, classes, larger) == {}
    assert not number_proof.prove(cid, N, B).proved
