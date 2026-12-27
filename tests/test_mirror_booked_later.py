"""Two books that write each other, the receipt booked later the same day than the payment (``mutual_later``, v56).

A pays 43 to B on 15 March. Only the books in ``whole`` write balances."""
import pytest

from app import db, mirror_mutual, mirror_pairs
from test_cross_source_support import register
from test_mirror_mutual import _answer
from test_mirror_second_review import HEAD, book

A, B, C, D = "6217000000000101", "6217000000000202", "6217000000000303", "6217000000000404"
CLEARING = "243300133"
NAMES = {A: "合成甲", B: "合成乙", C: "合成丙", D: "合成丁戊", "": ""}
P, R = ("10:00:00", B, -43), ("10:09:30", A, 43)
LOST = "lost"


def _ledger(own, moves, balances=False, first="2041-02-10 09:00:00", last="2041-04-20 09:00:00"):
    """The book's rows, one of its own business well before and one well after. A LOST move is in the balances only."""
    stamp = lambda clock: clock if len(clock) > 8 else f"2041-03-15 {clock}"  # noqa: E731
    balance, rows = 1000, []
    for clock, peer, amount, *rest in sorted([*moves, (first, D, -1), (last, D, -1)], key=lambda move: stamp(move[0])):
        balance += amount
        given = next((item for item in rest if isinstance(item, dict)), {})
        if LOST not in rest:
            rows.append([stamp(clock), own, NAMES[own], peer, given.get("name", NAMES.get(peer, "")), "贷" if amount > 0 else "借",
                         f"{abs(amount)}.00", given.get("balance", f"{balance}.00" if balances else ""), given.get("currency", "CNY"),
                         given.get("serial", ""), "转账", given.get("summary", "")])
    return rows


def _case(client, make_case, ours, theirs, whole=(A,), third=(), **options):
    cid = make_case("Synthetic receipts booked later")
    for own, moves in ((A, ours), (B, theirs), *([(C, third)] if third else [])):
        register(client, cid, book(f"{own}.csv", _ledger(own, moves, own in whole, **options), head=HEAD))
    return cid


def _rules(cid):
    return sorted(row["rule"] for row in db.q_raw("select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [cid]))


@pytest.mark.parametrize("ours,theirs,folded", [
    ([P], [R], 1),
    ([P], [("16:00:00", A, 43)], 1),
    # The same again four days later, and another amount and another party meanwhile.
    ([P, ("2041-03-19 10:00:00", B, -43)], [R, ("2041-03-19 11:00:00", A, 43)], 2),
    ([P, ("10:05:00", B, -44), ("11:00:00", C, -43)], [R, ("10:20:00", A, 44)], 2),
    # The same amount to somebody else, too early for this receipt.
    ([("03:00:00", C, -43), P], [R], 1),
    # The amount came in just before the payment, and went on just after the receipt.
    ([("09:59:00", C, 43), P], [R, ("10:10:00", C, -43)], 1),
    # A name left out, a sign for none, a masked one, one of the holder's with a slip; a remark decides nothing.
    ([(*P, {"name": ""})], [(*R, {"name": "-"})], 1),
    ([(*P, {"name": "合**", "summary": "退款"})], [R], 1),
    ([(*P, {"name": "合城乙"})], [R], 1),
])
def test_a_lone_receipt_booked_later_the_same_day_is_the_payments(client, make_case, ours, theirs, folded):
    assert _rules(_case(client, make_case, ours, theirs)) == [mirror_mutual.LATER_RULE] * folded


@pytest.mark.parametrize("ours,theirs", [
    # Over six hours, before its payment, the next day, a day without a time.
    ([P], [("16:00:01", A, 43)]),
    ([P], [("09:50:00", A, 43)]),
    ([("23:50:00", B, -43)], [("2041-03-16 00:20:00", A, 43)]),
    ([("2041-03-15", B, -43)], [R]),
    # Another row of the amount within three days, in either book and either direction; a blank or masked end, or the
    # party's name under another number, may be the party.
    ([P, ("2041-03-13 09:00:00", B, -43)], [R]),
    ([P], [R, ("2041-03-18 09:00:00", A, 43)]),
    ([P, ("2041-03-17 09:00:00", B, 43)], [R]),
    ([P], [R, ("2041-03-14 09:00:00", A, -43)]),
    ([P, ("11:00:00", "", -43)], [R]),
    ([P], [R, ("12:00:00", "6217********0101", 43)]),
    ([P, ("11:00:00", C, -43, {"name": NAMES[B]})], [R]),
    # A day without a time, three days before.
    ([P, ("2041-03-12", B, -43)], [R]),
    # Two of each: which receipt is whose is not known.
    ([P, ("10:03:00", B, -43)], [R, ("10:12:30", A, 43)]),
    # Another amount or currency; an end not written, or not in full.
    ([P], [("10:09:30", A, 44)]),
    ([P], [(*R, {"currency": "USD"})]),
    ([P], [("10:09:30", "", 43)]),
    ([P], [("10:09:30", "6217********0101", 43)]),
    # Another person's name on either side, whatever number both write.
    ([(*P, {"name": "赵六"})], [R]),
    ([(*P, {"serial": "SYN20410315A"})], [(*R, {"name": "赵六", "serial": "SYN20410315A"})]),
])
def test_what_else_could_be_meant_keeps_both_waiting(client, make_case, ours, theirs):
    assert _rules(_case(client, make_case, ours, theirs)) == []


@pytest.mark.parametrize("options", [{"first": "2041-03-13 10:00:00"}, {"last": "2041-03-17 10:00:00"}])
def test_a_book_that_does_not_go_on_beyond_the_days_around_shows_nothing(client, make_case, options):
    assert _rules(_case(client, make_case, [P], [R], **options)) == []


@pytest.mark.parametrize("lost,folded", [((), 1), ((A,), 0), ((B,), 0)])
def test_a_book_its_balances_prove_to_lack_a_row_tells_against_the_pair(client, make_case, lost, folded):
    """A lacks an earlier payment, or B a later receipt: the two left may be halves of two transfers."""
    around = [("2041-03-14 09:00:00", C, -5), ("2041-03-16 09:00:00", C, 6)]
    ours = [P, *around, *([("08:00:00", B, -43, LOST)] if A in lost else [])]
    theirs = [R, *around, *([("15:00:00", A, 43, LOST)] if B in lost else [])]
    assert _rules(_case(client, make_case, ours, theirs, whole=(A, B))) in ([[mirror_mutual.LATER_RULE], ["same_day"], ["three_day"]] if folded else [[]])


def test_a_third_book_with_a_movement_of_its_own_keeps_the_pair_waiting(client, make_case):
    cid = _case(client, make_case, [P], [R], third=[("10:05:00", A, 43)])
    assert _rules(cid) == []


@pytest.mark.parametrize("whole,folded", [((), 0), ((A,), 1), ((B,), 1)])
def test_without_a_balance_in_either_book_the_pair_waits(client, make_case, whole, folded):
    assert _rules(_case(client, make_case, [P], [R], whole=whole)) == [mirror_mutual.LATER_RULE] * folded


@pytest.mark.parametrize("own", [A, B])
@pytest.mark.parametrize("missing,folded", [(False, 1), (True, 0)])
def test_halves_of_two_transfers_are_not_joined_where_the_balances_know_the_row_that_is_gone(client, make_case, own, missing, folded):
    """A paid B at 10:00 and at 13:00. The first receipt and the second payment were not delivered. The balances of the one
    book that has any still count its row, so it is not whole; where no such row was, the same two rows are one transfer."""
    ours, theirs = [P], [("13:00:05", A, 43)]
    if missing:
        (ours if own == A else theirs).append(("13:00:00", B, -43, LOST) if own == A else ("10:00:05", A, 43, LOST))
    assert _rules(_case(client, make_case, ours, theirs, whole=(own,))) == [mirror_mutual.LATER_RULE] * folded


def test_balances_that_prove_nothing_leave_the_pair_waiting(client, make_case):
    """A column of zeros, or a balance on the pair's own row alone, tells of no missing row."""
    before, after = ("2041-03-14 09:00:00", C, -5, {"balance": "0.00"}), ("2041-03-16 09:00:00", C, -6, {"balance": "0.00"})
    assert _rules(_case(client, make_case, [before, (*P, {"balance": "0.00"}), after], [R], whole=())) == []
    assert _rules(_case(client, lambda name: make_case("SYN another"), [(*P, {"balance": "957.00"})], [R], whole=())) == []


def test_receipts_within_two_minutes_keep_the_rule_they_had(client, make_case):
    assert _rules(_case(client, make_case, [P], [("10:01:00", A, 43)], whole=())) == []


def test_the_pair_shows_its_basis_and_is_taken_back(client, make_case):
    cid = _case(client, make_case, [P], [R])
    ids = [row["id"] for row in db.q_raw("select id from flows where case_id=? and amount=43", [cid])]
    count = lambda: client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["funds"]["count"]["upper"] - 4  # noqa: E731
    said = mirror_pairs.rule_pairs(cid, ids)
    assert len(said) == 2 and all("不超过 6 小时" in one["statement"] and "可改答为两笔" in one["statement"] for one in said.values())
    assert count() == 1
    _answer(client, cid, mirror_pairs.rule_groups(cid, ids)[0], ids, "separate")
    assert _rules(cid) == [] and count() == 2


@pytest.mark.parametrize("whole", [(B,), (A, B)])
@pytest.mark.parametrize("ours,theirs", [
    # Two transfers, each written by one of the books with the bank's clearing number for the party.
    ([P, ("12:00:00", CLEARING, -43)], [("10:00:02", CLEARING, 43), ("12:00:02", A, 43)]),
    ([P, ("12:00:00", CLEARING, -43)], [("10:09:00", CLEARING, 43), ("12:09:00", A, 43)]),
    # Both booked over an hour late: the payment before may be the receipt's, the receipt after the payment's.
    ([("08:00:00", CLEARING, -43), P], [("10:09:30", A, 43), ("11:00:00", CLEARING, 43)]),
    ([("08:00:00", CLEARING, -43), P], [("10:09:30", A, 43)]),
    ([P], [("10:09:30", A, 43), ("11:00:00", CLEARING, 43)]),
    # The better receipt alone, the better payment alone.
    ([P], [("10:00:02", CLEARING, 43), ("12:00:02", A, 43)]),
    ([P, ("12:00:00", CLEARING, -43)], [("12:00:02", A, 43)]),
    # The bank gave it back meanwhile.
    ([P, ("10:02:00", CLEARING, 43)], [("15:00:00", A, 43)]),
    # A receipt of the payment's bank number, two days later.
    ([(*P, {"serial": "SYN20410315A"})], [("12:00:02", A, 43), ("2041-03-17 12:00:00", CLEARING, 43, {"serial": "SYN20410315A"})]),
])
def test_a_better_half_under_another_number_keeps_the_pair_waiting(client, make_case, ours, theirs, whole):
    assert mirror_mutual.LATER_RULE not in _rules(_case(client, make_case, ours, theirs, whole=whole))


def test_many_equal_transfers_a_day_are_not_compared_pair_by_pair(client, make_case, monkeypatch):
    """300 payments a second apart, each booked ten minutes later: 45,000 pairs lie within six hours, none is alone."""
    compared, follows = [], mirror_mutual._Relation._follows
    monkeypatch.setattr(mirror_mutual._Relation, "_follows", lambda self, *pair: compared.append(pair) or follows(self, *pair))
    clock = lambda minute, n: f"10:{minute + n // 60:02d}:{n % 60:02d}"  # noqa: E731
    cid = _case(client, make_case, [(clock(0, n), B, -43) for n in range(300)], [(clock(10, n), A, 43) for n in range(300)])
    assert mirror_mutual.LATER_RULE not in _rules(cid) and not compared
