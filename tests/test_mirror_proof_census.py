"""The proof census (diagnostic for measurement, 2026-12-11) names what each window fold rests on and
whether both ledgers' balance chains close around it."""
from app import mirror_pairs
from test_cross_source_support import register
from test_mirror_second_review import A, B, Z, book, row


def books(client, cid, balance, payer_serial, payee_serial):
    bal = (lambda value: value) if balance else (lambda value: "")
    register(client, cid, book("a.csv", [row("2041-03-01 09:00:00", A, Z, "借", 1, bal(999)),
                                         row("10:00:00", A, B, "借", 100, bal(899), payer_serial),
                                         row("2041-03-03 09:00:00", A, Z, "贷", 1, bal(900))]))
    register(client, cid, book("b.csv", [row("2041-03-01 09:00:00", B, Z, "借", 1, bal(499)),
                                         row("10:00:30", B, A, "贷", 100, bal(599), payee_serial),
                                         row("2041-03-03 09:00:00", B, Z, "贷", 1, bal(600))]))


def test_an_order_fold_between_closed_ledgers(client, make_case):
    cid = make_case("SYN census order closed")
    books(client, cid, True, "SYN-P1", "SYN-R1")
    tally, _ = mirror_pairs.proof_census(cid)
    assert tally == {("order_one", True, True): 1}


def test_an_order_fold_without_balances(client, make_case):
    cid = make_case("SYN census order open")
    books(client, cid, False, "SYN-P1", "SYN-R1")
    tally, _ = mirror_pairs.proof_census(cid)
    assert tally == {("order_one", False, True): 1}


def test_a_serial_fold(client, make_case):
    cid = make_case("SYN census serial")
    books(client, cid, True, "SYN-S1", "SYN-S1")
    tally, _ = mirror_pairs.proof_census(cid)
    assert tally == {("serial", True, True): 1}
