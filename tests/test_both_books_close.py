"""One row names the other's book and the balances of both books close around the two: one transfer (``both_books``, v99).

Every number is synthetic."""
from collections import Counter

import pytest

from app import db, mirror_pairs, mirror_whole_stretch
from test_mirror_cards import A, B, CA, D, SHOP, _case, _holders
from test_mirror_named import _whole

NOTE, OTHER = "6222000011119999", "6222000011118888"  # Nothing in the case explains them.
FIRST, LAST = ("09:00:00", "进", SHOP, "2.00"), ("19:00:00", "进", SHOP, "3.00")
PAID, GOT = ("10:00:00", "出", B, "300.00"), ("10:00:02", "进", A, "300.00")
# An equal payment of the same week keeps the older rules, which look fifteen days around, from deciding.
WEEK = ("2041-03-13 10:00:00", "出", SHOP, "300.00")
WEEK_IN = ("2041-03-13 11:00:00", "进", SHOP, "300.00")


def _a(*moves, **more):
    return _whole(A, CA, WEEK, WEEK_IN, FIRST, *moves, LAST, **more)


def _b(*moves, **more):
    return _whole(B, "", WEEK, WEEK_IN, FIRST, *moves, LAST, **more)


def _at(move, clock):
    return (clock, *move[1:])


def _says(move, number, **more):
    return (*move[:2], number, move[3], *([more] if more else []))


def _rules(cid):
    return sorted({row["rule"] for row in db.q_raw("select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])})


def _why(cid):
    """What the rule says of the pairs it looked at, in a rebuild of its own."""
    census, folds = Counter(), mirror_whole_stretch.folds
    with pytest.MonkeyPatch.context() as patch, db.transaction():
        patch.setattr(mirror_whole_stretch, "folds", lambda *args, **more: folds(*args, **more, census=census))
        mirror_pairs.rebuild(cid)
    return dict(census)


@pytest.mark.parametrize("backwards", [False, True], ids=["in-order", "other-order"])
@pytest.mark.parametrize("members", [
    (_a(PAID), _b(_says(GOT, NOTE))),
    (_a(PAID), _b(_says(GOT, ""))),
    (_a(_says(PAID, NOTE)), _b(GOT)),
    (_a(_says(PAID, "")), _b(GOT)),
], ids=["receipt-unknown", "receipt-blank", "payment-unknown", "payment-blank"])
def test_one_row_names_the_other_book(client, make_case, members, backwards):
    cid = _case(client, make_case, *members[::-1 if backwards else 1])
    assert _rules(cid) == ["both_books"], _why(cid)
    [pair] = db.q_raw("select flow_id from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])
    assert "双方余额规则" in mirror_pairs.rule_pairs(cid, [pair["flow_id"]])[pair["flow_id"]]["statement"]


def _c(*moves, **more):
    return _whole(D, "", FIRST, *moves, LAST, **more)


C_PAID = ("10:00:01", "出", B, "300.00")
GAP = ("10:04:00", "出", SHOP, "11.00", {"skip": True})


@pytest.mark.parametrize("members, why", [
    ((_a(PAID), _b(_says(GOT, D)), _c()), None),
    ((_a(PAID), _b(_says(GOT, ""), _says(_at(GOT, "10:09:00"), OTHER))), "second row"),
    ((_a(PAID, _at(PAID, "10:09:00")), _b(_says(GOT, ""))), "second row"),
    ((_a(PAID), _b(_says(GOT, NOTE), GAP)), "balances"),
    ((_a(PAID, GAP), _b(_says(GOT, NOTE))), "balances"),
    ((_a(PAID), _b(_says(GOT, NOTE), **{"交易余额": ""})), "balances"),
    ((_a(PAID), _b(_says(GOT, NOTE), **{"交易余额": "0.00"})), "balances"),
    ((_a(PAID), _b(_says(GOT, NOTE), ("10:05:00", "进", SHOP, "7.00", {"skip": True}), ("10:05:00", "出", SHOP, "7.00", {"交易是否成功": "0"}))), "balances"),
    ((_a(PAID), _b(_says(GOT, NOTE)), _c(C_PAID)), "other row"),
    ((_a(PAID), _b(_says(GOT, NOTE)), _c(_says(C_PAID, OTHER))), "other row"),
    ((_a(PAID), _b(_says(GOT, NOTE, 对手户名="合成丙")), _c(), _holders((D, "", "合成丙"))), "holder of another book"),
    ((_a(PAID), _b(_says(_at(GOT, "10:02:30"), NOTE))), None),
    ((_a(PAID), _b(_says(_at(GOT, "09:59:00"), NOTE))), "order"),
], ids=["third-book", "second-receipt", "second-payment", "gap-in-named", "gap-in-naming", "no-balance", "zero-balance", "failed-row",
        "third-pays-named", "third-unknown", "third-holder", "too-late", "before"])
def test_what_is_not_proved_is_not_joined(client, make_case, members, why):
    cid = _case(client, make_case, *members)
    found = _why(cid)
    assert _rules(cid) == [] and not found.get("folded") and (found == {} if why is None else found.get(why)), found


@pytest.mark.parametrize("members, count", [
    # A second receipt eleven minutes later, and a second payment that names nobody.
    ((_a(PAID), _b(_says(GOT, ""), _says(_at(GOT, "10:12:00"), OTHER))), 1),
    ((_a(PAID, _says(_at(PAID, "10:09:00"), "")), _b(_says(GOT, NOTE))), 1),
    # A second receipt that names a third book and is joined there, each freeing the other.
    ((_a(PAID), _b(_says(GOT, NOTE), _says(_at(GOT, "10:05:02"), D)), _c(_at(PAID, "10:05:00"))), 2),
    # Rows of one second in any order are one step.
    ((_a(PAID, ("10:03:00", "进", SHOP, "5.00")), _b(("10:00:02", "进", SHOP, "8.00"), _says(GOT, NOTE), ("10:00:02", "出", SHOP, "9.00"))), 1),
], ids=["far-receipt", "payment-naming-nobody", "joined-elsewhere", "one-second"])
def test_rows_that_take_no_place(client, make_case, members, count):
    cid = _case(client, make_case, *members)
    found = _why(cid)
    assert len(db.q_raw("select 1 from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])) == count, found


def test_a_third_book_takes_the_pair_back_and_gives_it_back(client, make_case):
    from test_folder_evidence import accepted
    cid = _case(client, make_case, _a(PAID), _b(_says(GOT, NOTE)))
    assert _rules(cid) == ["both_books"]
    known = {row["batch_id"] for row in db.q_raw("select distinct batch_id from flows where case_id=?", [cid])}
    accepted(client, cid, [_c(C_PAID)], scope_bank=None)
    assert _rules(cid) == [] and db.q_raw("select 1 from mirror_card_ends where case_id=?", [cid]) == []
    [later] = {row["batch_id"] for row in db.q_raw("select distinct batch_id from flows where case_id=?", [cid])} - known
    client.delete(f"/api/batches/{later}", params={"case_id": cid}).raise_for_status()
    assert _rules(cid) == ["both_books"]


def test_the_users_two_stands_and_travels_with_the_case(client, make_case):
    from app import analysis_snapshot
    from test_mirror_pending_groups import export_import
    cid = _case(client, make_case, _a(PAID), _b(_says(GOT, "")))
    _, restored = export_import(client, cid)
    assert _rules(restored) == ["both_books"]
    ids = [row["flow_id"] for row in db.q_raw("select flow_id from mirror_pairs where case_id=?", [cid])]
    [group] = mirror_pairs.rule_groups(cid, ids)
    mirror_pairs.decide(cid, group["group_key"], ids, "separate", analysis_snapshot.revision(cid))
    with db.transaction():
        mirror_pairs.rebuild(cid)
    assert _rules(cid) == []


@pytest.mark.parametrize("backwards", [False, True], ids=["in-order", "other-order"])
def test_two_rows_that_name_each_other_beside_equal_ones_of_the_day(client, make_case, backwards):
    """A second transfer an hour later keeps neither open."""
    members = (_a(PAID, _at(PAID, "11:00:00")), _b(GOT, _at(GOT, "11:00:02")))
    cid = _case(client, make_case, *members[::-1 if backwards else 1])
    assert len(db.q_raw("select 1 from mirror_pairs where case_id=? and flow_id<>kept_id", [cid])) == 2
    assert db.q_raw("select 1 from mirror_groups where case_id=? and verdict is null", [cid]) == []
