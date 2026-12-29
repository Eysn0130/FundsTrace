"""An open question whether two records are one payment does not keep a step open that it cannot change.

Synthetic: A's book shows a payment to C, C's book opens with a receipt from A. Nothing stands before that receipt, so
whether the two are one payment is not settled. A's own balances say what paid for the payment either way."""
import pytest

from app import db
from test_proven_destinations import A, B, C, E, HEADER, NAMES, imported, rows_by, trace


def book(own, *rows):
    return ("\n".join([HEADER + ",余额", *(",".join((f"2026-05-25 {clock}", own, NAMES[own], party, NAMES.get(party, ""), way, amount, "CNY", "转账", balance))
                                         for clock, party, way, amount, balance in rows)]) + "\n").encode()


START = ("07:00:00", E, "进", "3.00", "3.00"), ("08:00:00", E, "出", "3.00", "0.00")
CAME, PAID = ("09:00:00", B, "进", "100.00", "100.00"), ("10:00:00", C, "出", "100.00", "0.00")
END = ("15:00:00", E, "进", "5.00", "5.00")


def traced(client, make_case, own, other):
    cid = make_case("SYN open pair")
    imported(client, cid, book(A, *own), "a.csv")
    imported(client, cid, book(C, *other), "c.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    [anchor] = db.q_raw("select id from flows where case_id=? and self_account=? and payee_account=self_account and amount=100", [cid, A])
    return cid, trace(client, cid, anchor["id"])


def test_a_record_of_the_same_payment_in_another_book_keeps_nothing_open(client, make_case):
    cid, detail = traced(client, make_case, (*START, CAME, PAID, END), (("10:00:01", A, "进", "100.00", "100.00"),))
    assert detail["decision"] == {"status": "proven", "rule": "exact_amount"}
    # The question itself is as it was: the two are not joined by this.
    assert not db.q_raw("select 1 from mirror_pairs where case_id=?", [cid])


@pytest.mark.parametrize("own, other", [
    # A's book has no row for the second receipt: a payment of A's that it lacks.
    ((*START, CAME, PAID, END), (("10:00:01", A, "进", "100.00", "100.00"), ("10:00:30", A, "进", "100.00", "200.00"))),
    ((*START, CAME, PAID, END), (("09:30:00", A, "进", "40.00", "40.00"),)),
    # The time is not that of A's payment.
    ((*START, CAME, PAID, END), (("09:30:00", A, "进", "100.00", "100.00"),)),
    # The other way round: C's book says it paid A.
    ((*START, CAME, PAID, END), (("10:00:01", A, "出", "100.00", "0.00"),)),
    # A's balances do not run on, so they do not say what paid for it.
    ((*START, (*CAME[:4], "160.00"), PAID, END), (("10:00:01", A, "进", "100.00", "100.00"),)),
], ids=["second_record", "another_amount", "another_time", "other_way", "balances_break"])
def test_a_record_the_own_book_does_not_answer_for_keeps_the_step_open(client, make_case, own, other):
    _, detail = traced(client, make_case, own, other)
    assert detail["decision"]["status"] == "pending" and detail["picked_ids"] == []
