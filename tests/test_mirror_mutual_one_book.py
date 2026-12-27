"""The ``mutual`` rule alone, where the numbers of one ledger and the rows counted once are given: what is known of any
record of a posting holds for the posting."""
from itertools import count

import pytest

from app import db, event_resolution, mirror_mutual, mirror_pairs, mirror_relations
from test_cross_source_support import register
from test_mirror_mutual import NAMES, _ledger
from test_mirror_second_review import HEAD, book

P, Q, A, B, C = "SYN-P-0011", "SYN-Q-0012", "SYN-A-0021", "SYN-B-0022", "SYN-E-0023"
CASES = count()


@pytest.fixture(autouse=True)
def _names(monkeypatch):
    for number, name in ((P, "付甲乙"), (Q, "钱丙丁"), (A, "李四五"), (B, "李四五"), (C, "李四五")):
        monkeypatch.setitem(NAMES, number, name)


def _paid(to, clock="10:00:00"):
    return clock, to, -43, {"name": ""}


def _got(clock="10:00:05", sender=P):
    return clock, sender, 43


def _ids(client, make_case, books, whole=(A, B, C)):
    """(case, {(book, other number, time): record})."""
    cid = make_case(f"Synthetic one book {next(CASES)}")
    for own, moves in books.items():
        register(client, cid, book(f"{own}.csv", _ledger(own, moves, own in whole), head=HEAD))
    return cid, {(row["own"], row["other"], f"{row['clock']:%H:%M:%S}"): row["id"] for row in db.q_raw(
        """select id,self_account own,if(self_account=payer_account,payee_account,payer_account) other,trade_time clock
           from flows where case_id=? and amount=43""", [cid])}


def _folds(monkeypatch, cid, kept, change=lambda classes: None):
    monkeypatch.setattr(mirror_pairs, "same_side_representatives", lambda case_id: dict(kept))
    monkeypatch.setattr(mirror_relations, "one_book", lambda case_id: {A: A, B: A, C: A})
    classes = mirror_pairs._Classes(cid)
    change(classes)
    serials = mirror_pairs._Serials(cid, mirror_pairs._mark_reused(
        mirror_pairs._rule_candidates(cid, classes.books), classes.reused_numbers))
    return [(payer["self_account"], payee["self_account"]) for group in mirror_mutual.folds(cid, classes, {}, frozenset(), serials)
            for payer, payee in group]


def test_the_pair_is_proved_in_the_book_the_payment_names(client, make_case, monkeypatch):
    cid, ids = _ids(client, make_case, {P: [_paid(B)], A: [_got()], B: [_got()], C: [_got()]})
    kept = ids[A, P, "10:00:05"]
    assert _folds(monkeypatch, cid, {ids[own, P, "10:00:05"]: kept for own in (B, C)}) == [(P, B)]


@pytest.mark.parametrize("own", [A, B, C])
def test_a_mark_or_a_reference_on_any_record_speaks_for_the_posting(client, make_case, monkeypatch, own):
    cid, ids = _ids(client, make_case, {P: [_paid(B)], A: [_got()], B: [_got()], C: [_got()]})
    kept, one = {ids[other, P, "10:00:05"]: ids[A, P, "10:00:05"] for other in (B, C)}, ids[own, P, "10:00:05"]
    assert _folds(monkeypatch, cid, kept, lambda classes: classes.__dict__.update(reversals=({one}, set()))) == []
    stated = {ids[P, B, "10:00:00"]: {("i", "c", "b"): {"R1"}}, one: {("i", "c", "b"): {"R2"}}}
    monkeypatch.setattr(event_resolution, "declared_references",
                        lambda case_id, asked: {key: value for key, value in stated.items() if key in set(asked)})
    assert _folds(monkeypatch, cid, kept) == []


@pytest.mark.parametrize("first", [P, Q])
def test_a_payment_judged_one_under_two_counterparts_folds_through_no_copy(client, make_case, monkeypatch, first):
    cid, ids = _ids(client, make_case, {P: [_paid(B)], A: [_got(), _got("10:00:06", Q)], B: [_got()]}, whole=(B,))
    kept = ids[A, first, "10:00:05" if first == P else "10:00:06"]
    assert _folds(monkeypatch, cid, {one: kept for (own, *_), one in ids.items() if own != P and one != kept}) == []


@pytest.mark.parametrize("kept", [A, B])
def test_rows_of_two_clocks_are_no_copies_of_one_posting(client, make_case, monkeypatch, kept):
    """Two accounts' own receipts, wrongly counted once: neither stands for the other."""
    cid, ids = _ids(client, make_case, {P: [_paid(A)], A: [_got()], B: [_got("10:00:09")]})
    own = {A: ids[A, P, "10:00:05"], B: ids[B, P, "10:00:09"]}
    assert _folds(monkeypatch, cid, {own[B if kept == A else A]: own[kept]}) == []


def test_a_receipt_only_another_number_holds_is_not_the_one_paid(client, make_case, monkeypatch):
    cid, _ = _ids(client, make_case, {P: [_paid(A)], A: [], B: [_got()]})
    assert _folds(monkeypatch, cid, {}) == []
