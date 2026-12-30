"""The same amount paid again and again to a book that names the payer: proved as a set by its count, and only so."""
import pytest

from app import db, mirror_pairs, principal_multihop
from test_mirror_cards import A, B, D, SHOP, _book, _case, _holders
from test_mirror_named import LAST, NOTE, _a, _facts, _whole, _why


def _paid(day, number=NOTE, amount="300.00", clock="10:00:00", **more):
    return (f"2041-03-{day:02d} {clock}", "出", number, amount, *([more] if more else ()))


def _got(day, amount="300.00", clock="10:00:02", peer=A):
    return (f"2041-03-{day:02d} {clock}", "进", peer, amount)


def _b(*moves, **options):
    return _whole(B, "", ("2041-03-10 08:00:00", "进", SHOP, "2.00"), *moves, LAST, **options)


def _ran(client, make_case, *members):
    """(rules, records counted, groups waiting) without the rows a book opens and closes with, and the records of each set."""
    cid = _case(client, make_case, *members)
    sets = db.q_raw("select group_key,count(*) n from mirror_fold_groups where case_id=? group by 1 order by 2", [cid])
    return cid, _facts(client, cid), [row["n"] for row in sets]


DAYS = (14, 15, 16)  # Each three days from where either book begins and ends.


@pytest.mark.parametrize("number", [NOTE, ""], ids=["a-number-nobody-explains", "nobody-named"])
def test_equal_payments_of_three_days_are_one_set(client, make_case, number):
    cid, facts, sets = _ran(client, make_case, _a(*(_paid(day, number) for day in DAYS)), _b(*map(_got, DAYS)))
    assert facts == (["mutual_group"] * 3, 3, 0) and sets == [6]
    ids = [row["flow_id"] for row in db.q_raw("select flow_id from mirror_fold_groups where case_id=?", [cid])]
    for one in mirror_pairs.rule_pairs(cid, ids).values():
        assert one["peer_id"] is None and "3 笔付款对 3 笔收款" in one["statement"] and "不单独证明哪笔对哪笔" in one["statement"]
    # Tracing may count them, and rests nothing on which is whose.
    rows = db.q_raw("""select cast(id as varchar) id,self_account,case when self_account=payer_account then 'out' else 'in' end direction,cast(amount as varchar) amount,
        payer_account,payee_account,trade_time,trade_time_utc from effective_flows where case_id=? and id in (select unnest(?::bigint[]))""", [cid, ids])
    joined = principal_multihop._joined(cid, {own: [row for row in rows if row["self_account"] == own] for own in (A, B)})
    assert len(joined) == 6 and set(joined.values()) == {None}


def test_far_equal_payments_are_sets_of_their_own(client, make_case):
    cid, facts, sets = _ran(client, make_case, _a(_paid(13), _paid(14), _paid(16)), _b(_got(13), _got(14), _got(16)))
    assert facts == (["mutual_group"] * 3, 3, 0) and sets == [2, 4]


def test_twice_in_two_minutes_goes_by_the_order_of_time(client, make_case):
    paid = [_paid(14), _paid(14, clock="10:01:00")]
    _, facts, sets = _ran(client, make_case, _a(*paid), _b(_got(14), _got(14, clock="10:01:02")))
    assert facts == (["mutual_group"] * 2, 2, 0) and sets == [4]


def _gone(day, **more):
    return (*_paid(day), {"skip": True, **more})


THREE, GOT = [_paid(day) for day in DAYS], [_got(day) for day in DAYS]
NEAR = {
    # One payment more than receipts, inside the set or a day beside it; one receipt more.
    "a-payment-more": [_a(*THREE, _paid(16, clock="15:00:00")), _b(*GOT)],
    "a-payment-more-the-next-day": [_a(*THREE, _paid(17, clock="09:00:00")), _b(*GOT)],
    "a-payment-with-another-number": [_a(*THREE, _paid(15, "6222000011118888", clock="18:00:00")), _b(*GOT)],
    "a-receipt-more": [_a(*THREE), _b(*GOT, _got(16, clock="15:00:00"))],
    # As many, but one pair is hours apart: each of the two may be another payment.
    "one-pair-hours-apart": [_a(*THREE[:2], _paid(16, clock="09:00:00")), _b(*GOT)],
    # A book lacks a row: it may be the payment.
    "the-payer-lacks-a-row": [_a(*THREE, _gone(16)), _b(*GOT)],
    "the-receiver-lacks-a-row": [_a(*THREE), _b(*GOT, (*_got(16, clock="17:00:00"), {"skip": True}))],
    "the-receiver-writes-no-balance": [_a(*THREE), _book(B, "", *GOT)],
    # A third book says that one of these payments was its own.
    "another-book-claims-one": [_a(*THREE), _b(*GOT), _book(D, "", _got(15))],
    # The amount comes back within the days.
    "one-comes-back": [_a(*THREE, ("2041-03-18 11:00:00", "进", NOTE, "300.00")), _b(*GOT)],
    # The number is told to be another's.
    "the-number-is-anothers": [_a(*THREE), _b(*GOT), _holders((D, NOTE, "合成丙"))],
    # One of the rows names another person.
    "one-names-another": [_a(THREE[0], _paid(15, 对手户名="欧阳戊己"), THREE[2]), _b(*GOT), _holders((B, "", "合成乙"))],
}


WHY = {"the-payer-lacks-a-row": {"a book lacks a row": 1}, "the-receiver-lacks-a-row": {"a book lacks a row": 3},
       "the-receiver-writes-no-balance": {"named book not whole": 3}, "one-names-another": {"another name": 1}, "the-number-is-anothers": {},
       "one-pair-hours-apart": {"rival": 2}, "another-book-claims-one": {"rival": 4}}


@pytest.mark.parametrize("near", NEAR)
def test_what_is_no_set_folds_nothing(client, make_case, near):
    cid, (rules, count, waiting), sets = _ran(client, make_case, *NEAR[near])
    # Counted as the books show them, and asked about, but where the number is another's.
    assert rules == [] and sets == [] and count in (6, 7) and waiting == (near != "the-number-is-anothers")
    assert _why(cid) == WHY.get(near, {"rival": 3})


def test_a_set_told_apart_stays_apart(client, make_case):
    from app import analysis_snapshot
    cid, _, _ = _ran(client, make_case, _a(*THREE), _b(*GOT))
    [flow] = db.q_raw("select min(flow_id) id from mirror_fold_groups where case_id=?", [cid])
    [group] = mirror_pairs.rule_groups(cid, [flow["id"]])
    mirror_pairs.decide(cid, group["group_key"], list(map(int, group["member_ids"])), "separate", analysis_snapshot.revision(cid))
    assert _facts(client, cid) == ([], 6, 0)


def test_a_claim_of_a_later_file_undoes_the_set(client, make_case):
    from test_folder_evidence import accepted
    cid, _, _ = _ran(client, make_case, _a(*THREE), _b(*GOT))
    accepted(client, cid, [_book(D, "", _got(15))], scope_bank=None)
    assert _facts(client, cid)[0] == []


@pytest.mark.parametrize("back", [False, True])
def test_a_set_of_which_one_payment_came_back_is_asked_about(client, make_case, back):
    """The payer names the book. One of three payments comes back two days later: a stranger's receipt may stand in its place."""
    paid = [_paid(day, B) for day in DAYS] + [("2041-03-18 10:00:00", "进", "", "300.00")] * back
    cid, (rules, count, waiting), sets = _ran(client, make_case, _a(*paid), _b(*(_got(day, peer="") for day in DAYS)))
    assert (rules, sets) == (([], []) if back else (["mutual_group"] * 3, [6])) and count == (7 if back else 3) and bool(waiting) is back
