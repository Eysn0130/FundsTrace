"""Two books that write each other: their only payment and receipt of an amount are one transfer (``mutual``, v39).

A pays 43 to B on 15 March. Every case states what was booked, and how many of the 43 are counted. Only the books in
``whole`` write balances, so no older rule can fold the pair.
"""
import pytest

from app import db, mirror_mutual, mirror_pairs
from test_cross_source_support import register
from test_mirror_second_review import A, B, HEAD, book

C, OTHER = "SYN-C-0003", "SYN-D-0004"
NAMES = {A: "合成甲", B: "合成乙", C: "合成丙", OTHER: "合成丁戊", "": ""}
P, R = ("10:00:00", B, -43), ("10:00:05", A, 43)
LOST = "lost"


def _stamp(clock):
    return clock if len(clock) > 8 else f"2041-03-15 {clock}"


def _ledger(own, moves, balances=False, first="2041-02-10 09:00:00", last="2041-04-20 09:00:00"):
    """The book's rows, one of its own business well before and one well after. A LOST move is in the balances only."""
    ends = [(first, OTHER, -1), (last, OTHER, -1)]
    balance, rows = 1000, []
    for clock, peer, amount, *rest in sorted([*moves, *ends], key=lambda move: _stamp(move[0])):
        balance += amount
        given = next((item for item in rest if isinstance(item, dict)), {})
        if LOST not in rest:
            rows.append([given.get("written", _stamp(clock)), own, NAMES[own], peer, given.get("name", NAMES.get(peer, "")),
                         "贷" if amount > 0 else "借", f"{abs(amount)}.00", f"{balance}.00" if balances else "",
                         given.get("currency", "CNY"), given.get("serial", ""), "转账", given.get("summary", "")])
    return rows


def _case(client, make_case, ours, theirs, whole=(A,), **options):
    cid = make_case("Synthetic mutual ledgers")
    for own, moves in ((A, ours), (B, theirs)):
        register(client, cid, book(f"{own}.csv", _ledger(own, moves, own in whole, **options), head=HEAD))
    return cid


def _rules(cid):
    """The rule of each folded pair."""
    return sorted(row["rule"] for row in db.q_raw(
        "select rule from mirror_pairs where case_id=? and flow_id<>kept_id", [cid]))


@pytest.mark.parametrize("ours,theirs,folded", [
    ([P], [R], 1),
    # Other amounts, and the same amount to somebody the books tell apart.
    ([("09:59:58", B, -12), P, ("10:00:20", C, -43)], [("09:59:59", A, 12), R, ("10:00:30", C, 43)], 2),
    # Two transfers ten minutes apart, each with its own receipt.
    ([P, ("10:10:00", B, -43)], [R, ("10:10:05", A, 43)], 2),
    # Sent back three days later, and booked so by both; the return is a transfer of its own.
    ([P, ("2041-03-18 10:00:00", B, 43)], [R, ("2041-03-18 10:00:03", A, -43)], 2),
    # A remark decides nothing, nor do two banks' own serials.
    ([("10:00:00", B, -43, {"summary": "退款 订单号 PY-1", "serial": "AB0001"})],
     [("10:00:05", A, 43, {"summary": "订单号 PY-2", "serial": "ZX0907"})], 1),
    # Two minutes apart, and the receipt's clock half a minute ahead.
    ([P], [("10:02:00", A, 43)], 1),
    ([P], [("09:59:30", A, 43)], 1),
])
@pytest.mark.parametrize("whole", [A, B])
def test_the_only_payment_and_receipt_are_one_transfer(client, make_case, ours, theirs, folded, whole):
    cid = _case(client, make_case, ours, theirs, whole=(whole,))
    assert _rules(cid) == [mirror_mutual.RULE] * folded


@pytest.mark.parametrize("ours,theirs", [
    # One more payment, or one more receipt, within the fifteen days.
    ([P, ("2041-03-29 10:00:00", B, -43)], [R]),
    ([P], [R, ("2041-03-02 10:00:00", A, 43)]),
    # As many of each, and one of them far from its own.
    ([P, ("2041-03-20 10:00:00", B, -43)], [R, ("2041-03-20 10:02:01", A, 43)]),
    # A row of the amount whose other end is blank, masked, or bears the peer's name under another number.
    ([P, ("2041-03-17 10:00:00", "", -43)], [R]),
    ([P], [R, ("2041-03-17 10:00:00", "", 43)]),
    ([P, ("2041-03-17 10:00:00", "SYN-**-0002", -43)], [R]),
    ([P, ("2041-03-17 10:00:00", OTHER, -43, {"name": NAMES[B]})], [R]),
    # What went back stands in one book only.
    ([P, ("2041-03-18 10:00:00", B, 43)], [R]),
    ([P], [R, ("2041-03-18 10:00:00", A, -43)]),
    # Over two minutes, a receipt well before its payment, a day without a clock.
    ([P], [("10:02:01", A, 43)]),
    ([P], [("09:59:29", A, 43)]),
    ([("2041-03-15", B, -43)], [("2041-03-15", A, 43)]),
    # Only one side writes the other.
    ([P], [("10:00:05", "", 43)]),
])
def test_anything_else_that_could_be_the_counterpart_keeps_both_waiting(client, make_case, ours, theirs):
    cid = _case(client, make_case, ours, theirs)
    assert _rules(cid) == []


@pytest.mark.parametrize("options", [
    # Neither book writes balances; the payer's begins two days before the pair; the payee's ends two days after it.
    {"whole": ()}, {"first": "2041-03-13 10:00:00"}, {"whole": (B,), "last": "2041-03-17 10:00:00"},
])
def test_two_books_neither_of_them_proved_whole_keep_the_pair_waiting(client, make_case, options):
    assert _rules(_case(client, make_case, [P], [R], **options)) == []


@pytest.mark.parametrize("own,lost,whole,folded", [
    # A row the payer's book lacks up to three days before the pair, or the payee's up to three days after, whatever
    # its amount, leaves that book unproved.
    (A, "10:00:01", (A,), 0), (A, "2041-03-13 12:00:00", (A,), 0),
    (B, "10:00:01", (B,), 0), (B, "2041-03-17 12:00:00", (B,), 0),
    # On the other side of the pair it could not be the missing payment, or receipt, of these two.
    (A, "2041-03-17 12:00:00", (A,), 1), (B, "2041-03-13 12:00:00", (B,), 1),
    # Further off; and missing from one book while the other is whole: two transfers would leave a row out of each.
    (A, "2041-03-10 10:00:00", (A,), 1), (A, "10:00:01", (A, B), 1), (B, "10:00:01", (A, B), 1),
])
def test_one_book_that_lacks_no_row_is_enough(client, make_case, own, lost, whole, folded):
    around = [("2041-03-11 09:00:00", C, 4), ("2041-03-14 09:00:00", C, -5), ("10:01:30", C, 6),
              ("2041-03-16 09:00:00", C, -8), ("2041-03-19 09:00:00", C, 4)]
    books = {A: [P], B: [R]}
    books[own] += [*around, (lost, C, -7, LOST)]
    assert _rules(_case(client, make_case, books[A], books[B], whole=whole)) == [mirror_mutual.RULE] * folded


@pytest.mark.parametrize("ours,theirs,folded", [
    # B's book lacks a row beside the pair, and A's is whole.
    ([P], [("10:00:03", C, -7, LOST), R], 1),
    # Each lacks one.
    ([("09:59:58", C, -7, LOST), P], [("10:00:03", C, -7, LOST), R], 0),
    # What B's lacks went back to A, as A's writes; or A's, whole, does not write what B's does.
    ([P, ("2041-03-16 10:00:00", B, 43)], [R, ("2041-03-16 10:00:00", A, -43, LOST)], 0),
    ([P], [("10:00:03", C, -7, LOST), R, ("2041-03-16 10:00:00", A, -43)], 0),
])
def test_a_gap_in_one_book_does_not_hide_a_pair_the_other_proves(client, make_case, ours, theirs, folded):
    assert _rules(_case(client, make_case, ours, theirs, whole=(A, B))) == [mirror_mutual.RULE] * folded


@pytest.mark.parametrize("day", ["2041-03-12", "2041-03-10"])
@pytest.mark.parametrize("lost,ties,folded", [(True, 0, 0), (False, 0, 1), (True, 7, 0), (False, 7, 1)])
def test_a_record_that_states_only_its_day_hides_no_gap(client, make_case, day, lost, ties, folded):
    """A record of 43 received at noon states only its day. The row that takes 43 out again the next day is missing."""
    ours = [(f"{day} 09:00:00", C, 2), (f"{day} 12:00:00", OTHER, 43, {"written": day}),
            ("2041-03-13 12:00:00", B, -43, LOST) if lost else ("2041-03-13 12:00:00", C, -43),
            *(("2041-03-14 09:00:00", OTHER, amount) for amount in (5, -3, 7, -2, 11, -4, 9)[:ties]),
            ("2041-03-14 11:00:00", C, 2), P]
    assert _rules(_case(client, make_case, ours, [R])) == [mirror_mutual.RULE] * folded


def _chain(client, make_case, count, gap, lag, whole, cut, blank=False):
    """Transfers ``gap`` seconds apart, each booked by B ``lag`` seconds after A paid it. Cut: there are count + 1, and
    each book lacks the one at its own end that leaves the payments beside the receipts of others. Blank: its outermost
    row there writes no balance."""
    from datetime import datetime, timedelta

    at = lambda seconds: str(datetime(2041, 3, 15, 10) + timedelta(seconds=seconds))  # noqa: E731
    cid = make_case("Synthetic chain of transfers")
    later = {A: int(lag >= gap), B: int(lag < gap)}  # the book that starts after the first transfer; the other ends early
    for own, peer, sign, late in ((A, B, -43, 0), (B, A, 43, lag)):
        moves = [(at(gap * (n + (cut and later[own])) + late), peer, sign) for n in range(count)]
        end = {"first": at(late + 1)} if cut and later[own] else {"last": at(gap * count + late - 1)} if cut else {}
        rows = _ledger(own, moves, own in whole, **end)
        if blank:
            rows[0 if later[own] else -1][7] = ""
        register(client, cid, book(f"{own}.csv", rows, head=HEAD))
    return cid


@pytest.mark.parametrize("count,gap,lag", [(4, 110, 5), (8, 110, 5), (8, 60, 5), (6, 86400, 86405), (4, 172800, 172805)])
@pytest.mark.parametrize("whole", [(A, B), (A,), (B,)])
def test_books_cut_at_either_end_of_a_chain_do_not_lose_a_transfer(client, make_case, count, gap, lag, whole):
    """Each payment stands beside the receipt of another. One book is whole around the first pairs, the other around
    the last."""
    assert _rules(_chain(client, make_case, count, gap, lag, whole, True)) == []


DAY = 86400


def _spaced(client, make_case, clocks, shifted, early=0, booked=None, minute=False, more=(), bare=()):
    """A paid 43 at each of ``clocks`` (hours). Shifted: B booked each at the time of the next; A's book begins after the
    first and B's ends before the last. Else B booked each at once, and each book covers only the hour before the first and
    after the last, so that neither is known to be whole. ``early``: seconds B's clock is ahead.
    ``booked``: the hours B writes instead; ``minute``: B writes no seconds; ``more``: moves of A's book and of B's;
    ``bare``: the book and the place in it of the one of these that states only its day."""
    from datetime import datetime, timedelta

    at = lambda hours, seconds=0: str(datetime(2041, 3, 15, 10) + timedelta(hours=hours, seconds=seconds))  # noqa: E731
    cid = make_case("Synthetic spaced transfers")
    shown = clocks[1:] if shifted else clocks
    ours, theirs = [(at(clock), B, -43) for clock in shown], [
        (at(clock, 0 if booked else 5 - early), A, 43) for clock in booked or shown]
    for moves, others in zip((ours, theirs), more):
        moves += others
    near = 22 if bare else 1 / 3  # a record that states only its day needs rows of the days beside it
    ends = {A: {"first": at(shown[0] - near)}, B: {"last": at(shown[-1] + near)}} if shifted else dict.fromkeys(
        (A, B), {"first": at(shown[0] - 1), "last": at(shown[-1] + 1)})
    for own, moves in ((A, ours), (B, theirs)):
        rows = _ledger(own, moves, True, **ends[own])
        if bare and own == bare[0]:
            row = [row for row in rows if row[6] == "43.00"][bare[1]]
            row[0] = row[0][:10]
        if minute and own == B:
            rows = [[row[0][:-3], *row[1:]] for row in rows]
        register(client, cid, book(f"{own}.csv", rows, head=HEAD))
    return cid


MINUTE = 1 / 60


@pytest.mark.parametrize("clocks,booked", [
    # Paid within two minutes ahead of a daily booking; one of a daily payment a minute off, over a weekend; booked on
    # Mondays, Wednesdays and Fridays.
    ([0, 24 - 2 * MINUTE, 48, 72 - 2 * MINUTE, 96, 120], [24, 48, 72, 96, 120]),
    ([0, 24, 48 + MINUTE, 120, 144], None), ([0, 48, 96, 168, 216], None)])
def test_payments_near_one_booking_time_may_each_hold_the_receipt_before(client, make_case, clocks, booked):
    assert _rules(_spaced(client, make_case, clocks, True, booked=booked)) == []


def _days(client, make_case, days, dated, whole=()):
    """Both books write 43 from A to B on each of ``days``. ``dated``: the books that write no time of day; ``whole``: those that reach
    far past both ends, not to the next day only."""
    cid = make_case("Synthetic daily transfers")
    for own, peer, sign in ((A, B, -43), (B, A, 43)):
        ends = {} if own in whole else {
            "first": f"2041-03-{days[0] - 1:02} 09:00:00", "last": f"2041-03-{days[-1] + 1:02} 09:00:00"}
        rows = _ledger(own, [(f"2041-03-{day:02} 10:00:00", peer, sign) for day in days], True, **ends)
        if own in dated:
            rows = [[row[0][:10], *row[1:]] for row in rows]
        register(client, cid, book(f"{own}.csv", rows, head=HEAD))
    return cid


@pytest.mark.parametrize("dated", [(B,), (A,), (A, B)])
@pytest.mark.parametrize("days,whole,folded", [
    ([12, 13, 14, 15], (), 0), ([12, 14], (), 0), ([12, 14, 16], (A,), 3), ([12, 14, 16], (B,), 3),
    ([12], (), 1), ([12, 17, 22], (), 3)])
def test_same_day_pairs_of_one_stretch_fold_where_one_book_is_whole(client, make_case, days, whole, folded, dated):
    """Booked a day late, with the first payment and the last receipt missing, the books would read just the same."""
    assert _rules(_days(client, make_case, days, dated, whole)) == ["same_day"] * folded


@pytest.mark.parametrize("days", [(0, 1, 2), (0, 2, 4, 7)])
def test_a_booking_time_written_to_the_minute_leaves_a_minute_more(client, make_case, days):
    """Paid 115 seconds before a booking at ten sharp and 50 seconds after the next, though booked as that very minute."""
    late = [day * 24 + (50 if number % 2 == 0 else -115) / 3600 for number, day in enumerate(days)]
    cid = _spaced(client, make_case, late, True, booked=[day * 24 + 50 / 3600 for day in days[1:]], minute=True)
    assert _rules(cid) == []


@pytest.mark.parametrize("clocks,own,place", [
    ([.3, 24.3, 48.3, 72.3], A, 1), ([0, 26.4, 52.8, 79.2], B, 2), ([0, 26.4, 52.8, 79.2], A, 0)])
def test_one_record_without_a_time_does_not_make_the_payments_irregular(client, make_case, clocks, own, place):
    """Each booked at the time of the next payment, a day or 26.4 hours later; one record states only its day."""
    assert _rules(_spaced(client, make_case, clocks, True, bare=(own, place))) == []


def test_a_receipt_written_to_the_minute_is_not_earlier_than_its_payment(client, make_case):
    assert _rules(_spaced(client, make_case, [30 / 3600, 4.62, 7.3], False, minute=True)) == ["120s"] * 3


def test_a_lone_payment_and_a_lone_receipt_in_the_stretch_change_no_count(client, make_case):
    """Two pairs 30 hours apart, a payment B's book lacks and a receipt A's lacks: four transfers either way."""
    more = [("2041-03-17 05:10:00", B, -43)], [("2041-03-17 13:30:00", A, 43)]
    assert _rules(_spaced(client, make_case, [0, 30.41], False, more=more)) == ["120s"] * 2


@pytest.mark.parametrize("clocks,early,folded", [
    # One interval; the shortest and its multiples, as over a weekend; two at whole hours, or within one.
    ([0, 24, 48, 72], 0, 0), ([0, 1, 2, 3], 0, 0), ([0, 24, 48, 120, 144], 0, 0), ([0, 24, 48], 0, 0), ([0, .7, 1.4], 0, 0),
    # Told by nothing but the clocks' order: a receipt a few seconds before its payment.
    ([0, 4.62, 9.24], 9, 0),
    # The known limit: two alone, as far apart as nothing but the lag explains.
    ([0, 4.62, 9.24], 0, 2)])
def test_payments_one_interval_apart_may_each_hold_the_receipt_before(client, make_case, clocks, early, folded):
    assert _rules(_spaced(client, make_case, clocks, True, early)) == ["120s"] * folded


@pytest.mark.parametrize("clocks,folded", [
    # No lag puts every receipt within seconds of the next payment.
    ([0, 4.62, 7.3], 3), ([0, 30.41], 2),
    # One lag does, and neither book is whole.
    ([0, 24, 48], 0), ([0, 24], 0),
    # Alone, or farther apart than one transfer is booked.
    ([0], 1), ([0, 96, 192], 3)])
def test_irregular_payments_with_their_receipts_fold_though_no_book_is_whole(client, make_case, clocks, folded):
    assert _rules(_spaced(client, make_case, clocks, False)) == ["120s"] * folded


def test_regular_payments_in_whole_books_fold(client, make_case):
    assert _rules(_chain(client, make_case, 6, DAY, 5, (A, B), False)) == ["120s"] * 6


@pytest.mark.parametrize("gap,lag,rule", [
    (130, 100, mirror_mutual.RULE), (170, 60, mirror_mutual.RULE), (86400, 5, mirror_mutual.RULE),
    (172800, 5, mirror_mutual.RULE), (110, 5, mirror_mutual.GROUP_RULE)])
@pytest.mark.parametrize("whole", [(A,), (B,)])
def test_a_chain_one_book_is_whole_around_folds(client, make_case, gap, lag, rule, whole):
    """As a group where the clocks let a payment exchange its receipt (110 seconds apart)."""
    assert _rules(_chain(client, make_case, 6, gap, lag, whole, False)) == [rule] * 6


EARLY = [("2041-03-12 09:00:00", OTHER, -43), ("2041-03-12 09:00:00", C, 43)]
LATE = [(stamp.replace("-12 ", "-19 "), peer, amount) for stamp, peer, amount in EARLY]
UNPAID, UNRECEIVED = ("09:44:00", B, -43, LOST), ("10:20:00", A, 43, LOST)


@pytest.mark.parametrize("ours,theirs,whole", [
    ([*EARLY, UNPAID, P], [R, UNRECEIVED], (A,)),
    ([*EARLY, ("2041-03-13 11:00:00", B, -43, LOST), P], [R, UNRECEIVED], (A,)),
    ([UNPAID, P], [R, UNRECEIVED, *LATE], (B,)),
    ([*EARLY, UNPAID, P], [R, UNRECEIVED, *LATE], (A, B))])
def test_the_same_amount_in_and_out_at_the_outer_time_hides_no_missing_row(client, make_case, ours, theirs, whole):
    """In either order the two come back to where they began: read alone, they make up for a missing 43."""
    assert _rules(_case(client, make_case, ours, theirs, whole=whole)) == []


@pytest.mark.parametrize("ours,theirs,whole", [([*EARLY, P], [R], (A,)), ([P], [R, *LATE], (B,))])
def test_the_same_amount_in_and_out_at_the_outer_time_of_a_whole_book_folds(client, make_case, ours, theirs, whole):
    assert _rules(_case(client, make_case, ours, theirs, whole=whole)) == [mirror_mutual.RULE]


def _answer(client, cid, group, ids, verdict):
    revision = client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": list(map(str, ids)), "verdict": verdict,
        "analysis_revision": revision, "scope": "pair"})
    assert response.status_code == 200, response.text


def test_a_pair_the_user_answered_stays_in_the_chain(client, make_case):
    """Payments two days apart: the first pair and the last could not have each other's receipts but for the middle."""
    cid = _chain(client, make_case, 3, 172800, 172805, (A, B), True, blank=True)
    ids = [row["id"] for row in db.q_raw(
        "select id from effective_flows where case_id=? and amount=43 order by trade_time", [cid])][2:4]
    _answer(client, cid, mirror_pairs.groups_for_rows(cid, ids)[0], ids, "same")
    assert _rules(cid) == ["decided_same"]


@pytest.mark.parametrize("written", ["2041-03-19 13:00:00", "2041-03-19"])
@pytest.mark.parametrize("third,folded", [(True, 0), (False, 1)])
def test_a_third_book_is_read_as_far_as_the_record_that_carries_the_balance(client, make_case, written, third, folded):
    """B lacks 43 received and 43 paid to C, which cancel out; C's book writes the second, beside B's next record."""
    theirs = [("2041-03-11 09:00:00", OTHER, 1), R, ("2041-03-17 12:00:00", A, 43, LOST), ("2041-03-19 12:00:00", C, -43, LOST),
              ("2041-03-19 13:00:00", OTHER, 2, {"written": written})]
    cid = _case(client, make_case, [P], theirs, whole=(B,))
    if third:
        register(client, cid, book("c.csv", _ledger(C, [("2041-03-19 12:00:00", B, 43)]), head=HEAD))
    assert _rules(cid) == [mirror_mutual.RULE] * folded


@pytest.mark.parametrize("lost", [True, False])
def test_a_row_whose_flag_is_blank_does_not_prove_its_ledger_whole(client, make_case, lost):
    """22 received with no flag: after a missing 44 paid out, the balances read it as 22 paid."""
    rows = _ledger(A, [("2041-03-14 08:00:00", C, -1), *([("2041-03-14 09:00:00", B, -44, LOST)] if lost else []),
                       ("2041-03-14 10:00:00", OTHER, 22), ("2041-03-14 12:00:00", C, 3), ("10:00:00", B, -44)], True)
    for row in rows:
        if row[0] == "2041-03-14 10:00:00":
            row[5] = ""
    cid = make_case("Synthetic blank flag")
    register(client, cid, book("a.csv", rows, head=HEAD))
    register(client, cid, book("b.csv", _ledger(B, [("10:00:05", A, 44)]), head=HEAD))
    assert _rules(cid) == []


@pytest.mark.parametrize("lost,inside,stated,folded", [
    # 44 paid out is missing and 22 came in from inside the account: together they read as 22 gone inside it.
    (True, (22,), False, 0), (True, (22, 5), False, 0), (True, (22,), True, 0), (True, (21,), False, 0),
    # Nothing is missing. Where the original states no way, the balances prove one only if no row is.
    (False, (22,), False, 0), (False, (22,), True, 1),
])
def test_a_way_read_from_the_balances_does_not_prove_them_whole(client, make_case, lost, inside, stated, folded):
    head = ["交易时间", "本方账号", "本方户名", "付款账号", "付款户名", "收款账号", "收款户名", "交易金额", "余额", "币种", "交易类型",
            *(["借贷标志"] if stated else [])]
    moves = [("2041-02-10 09:00:00", OTHER, -1), ("2041-03-14 08:00:00", C, -1), *([("2041-03-14 09:00:00", B, -44)] if lost else []),
             *(("2041-03-14 10:00:00", A, amount) for amount in inside), ("2041-03-14 12:00:00", C, 3), ("2041-03-15 10:00:00", B, -44),
             ("2041-04-20 09:00:00", OTHER, -1)]
    balance, rows = 1000, []
    for clock, peer, amount in moves:
        balance += amount
        if (clock, peer) == ("2041-03-14 09:00:00", B):
            continue
        ends = (A, NAMES[A], peer, NAMES[peer]) if amount < 0 else (peer, NAMES[peer], A, NAMES[A])
        rows.append([clock, A, NAMES[A], *ends, f"{abs(amount)}.00", f"{balance}.00", "CNY", "转账",
                     *(["贷" if amount > 0 else "借"] if stated else [])])
    cid = make_case("Synthetic moves inside an account")
    register(client, cid, book("a.csv", rows, head=head))
    register(client, cid, book("b.csv", _ledger(B, [("10:00:05", A, 44)]), head=HEAD))
    assert db.q_raw("select count(*) n from own_transfers where case_id=?", [cid])[0]["n"] == len(inside)
    assert _rules(cid) == [mirror_mutual.RULE] * folded


@pytest.mark.parametrize("minutes", [2, 16, 59])
def test_two_transfers_booked_late_each_missing_one_row_are_not_made_one(client, make_case, minutes):
    """Both reach B late. A lacks the first payment, B the second receipt, so the second payment meets the first receipt."""
    ours = [(f"09:{59 - minutes:02}:30", B, -43, LOST), P]
    theirs = [R, (f"10:{minutes:02}:30", A, 43, LOST)]
    assert _rules(_case(client, make_case, ours, theirs, whole=(A, B))) == []


def test_the_users_answer_stands_over_the_rule_and_back(client, make_case):
    cid = _case(client, make_case, [P], [R])
    ids = [row["id"] for row in db.q_raw("select id from effective_flows where case_id=? and amount=43 order by trade_time", [cid])]

    assert mirror_pairs.rule_pairs(cid, ids)[ids[0]]["statement"].startswith("已按双方互写规则")
    _answer(client, cid, mirror_pairs.rule_groups(cid, ids)[0], ids, "separate")
    assert _rules(cid) == []
    _answer(client, cid, mirror_pairs.groups_for_rows(cid, ids)[0], ids, "same")
    assert _rules(cid) == ["decided_same"]


def test_rows_are_counted_apart_again_when_a_later_import_competes(client, make_case):
    cid = _case(client, make_case, [P], [R])
    assert _rules(cid) == [mirror_mutual.RULE]
    register(client, cid, book("more.csv", _ledger(B, [("2041-03-16 11:00:00", A, 43)])[1:2], head=HEAD))
    assert _rules(cid) == []


def test_three_transfers_that_lose_a_row_on_either_side_are_never_matched_across(client, make_case):
    """Three payments of 43 and their receipts, at most one row missing from each book, in every place and at
    every rhythm: a receipt is never folded with another transfer's payment, even where as many of each are left."""
    truth, books = {}, {"A": [], "B": []}
    combos = [(gap, lag, lost, gone) for gap in (30, 60, 90, 118) for lag in (3, 40, 100)
              for lost in (None, 0, 1, 2) for gone in (None, 0, 1, 2)]
    for number, (gap, lag, lost, gone) in enumerate(combos):
        payer, payee = f"SYN-P-{number:04}", f"SYN-Q-{number:04}"
        NAMES.update({payer: f"合成付{number}", payee: f"合成收{number}"})
        clock = lambda seconds: f"10:{seconds // 60:02}:{seconds % 60:02}"  # noqa: E731
        paid = [(clock(gap * n), payee, -43, *([LOST] if n == lost else [])) for n in range(3)]
        got = [(clock(gap * n + lag), payer, 43, *([LOST] if n == gone else [])) for n in range(3)]
        books["A"] += _ledger(payer, paid, True)
        books["B"] += _ledger(payee, got, True)
        truth.update({(payer, _stamp(clock(gap * n))): _stamp(clock(gap * n + lag)) for n in range(3)})
    cid = make_case("Synthetic three transfers")
    for name, rows in books.items():
        register(client, cid, book(f"{name}.csv", rows, head=HEAD))
    folded = db.q_raw("""select p.self_account payer,strftime(p.trade_time,'%Y-%m-%d %H:%M:%S') paid,
            strftime(r.trade_time,'%Y-%m-%d %H:%M:%S') got from mirror_pairs m
        join effective_flows a on a.id=m.flow_id join effective_flows b on b.id=m.kept_id
        join effective_flows p on p.id in (a.id,b.id) and p.self_account=p.payer_account
        join effective_flows r on r.id in (a.id,b.id) and r.id<>p.id
        where m.case_id=? and m.flow_id<>m.kept_id""", [cid])
    assert folded and [row for row in folded if truth[row["payer"], row["paid"]] != row["got"]] == []


@pytest.mark.parametrize("name,serial,whole,folded", [
    ("张三丰", "", (A,), 0),
    ("张三丰", "", (B,), 0),
    # A bank named in a note does not make the name a bank's.
    ("张三丰（某某银行）", "", (A,), 0), ("合成乙（某某银行）", "", (A,), 1), ("（某某银行）", "", (A,), 1),
    # Told by a number both write, or by both books' balances.
    ("张三丰", "SYN-K7Q210", (A,), 1),
    ("张三丰", "", (A, B), 1),
    # One name written otherwise, cut short, masked, or in another script; and a bank's, which holds no account here.
    ("合成已", "", (A,), 1), ("合成", "", (A,), 1), ("合**", "", (A,), 1), ("HECHENG YI", "", (A,), 1),
    ("合成跨行清算", "", (A,), 1), ("某某银行", "", (A,), 1), ("", "", (A,), 1),
])
@pytest.mark.parametrize("side", ["payment", "receipt"])
def test_a_name_that_is_somebody_elses_leaves_the_pair_waiting(client, make_case, name, serial, whole, folded, side):
    paid = ("10:00:00", B, -43, {"serial": serial, **({"name": name} if side == "payment" else {})})
    got = ("10:00:05", A, 43, {"serial": serial, **({"name": name} if side == "receipt" else {})})
    cid = _case(client, make_case, [paid], [got], whole=whole)
    assert len(_rules(cid)) == folded
    waiting = db.q_raw("select flow_id from mirror_group_members where case_id=?", [cid])
    assert len(waiting) == (0 if folded else 2)


@pytest.mark.parametrize("book_of", [A, C])
def test_other_records_say_who_holds_an_account_whose_own_book_never_does(client, make_case, monkeypatch, book_of):
    # The very book that writes the strange name here may write the holder's everywhere else.
    monkeypatch.setitem(NAMES, B, "")
    paid = ("10:00:00", B, -43, {"name": "张三丰"})
    told = ("2041-03-10 10:00:00", B, -8, {"name": "合成乙"})
    cid = _case(client, make_case, [paid, *([told] if book_of == A else [])], [R])
    if book_of == C:
        assert _rules(cid) == ["mutual"]
        register(client, cid, book("c.csv", _ledger(C, [told]), head=HEAD))
    assert _rules(cid) == []


@pytest.mark.parametrize("serial,more", [
    ("20410315100000", None), ("20410315", None), ("SYN-USED-1", -9), ("SYN-USED-1", 9)])
def test_a_number_that_names_no_one_posting_does_not_outweigh_the_name(client, make_case, serial, more):
    paid = ("10:00:00", B, -43, {"name": "张三丰", "serial": serial})
    ours = [paid, *([("2041-03-12 10:00:00", OTHER, more, {"serial": serial})] if more else [])]
    assert _rules(_case(client, make_case, ours, [("10:00:05", A, 43, {"serial": serial})])) == []


@pytest.mark.parametrize("name,other,apart", [
    ("北京合成贸易有限公司", "北京虚构科技有限公司", True), ("张三", "李四", True), ("王小明", "李大明", True),
    # One slip cannot be told from another holder.
    ("王明", "王伟", False), ("王小明", "王小红", False), ("北京合成贸易有限公司", "北京虚构贸易有限公司", False),
])
def test_how_far_two_names_are_written_apart(name, other, apart):
    assert mirror_mutual._written_apart(name, other) is mirror_mutual._written_apart(other, name) is apart


def test_a_book_that_repeats_a_strange_name_does_not_vouch_for_it(client, make_case, monkeypatch):
    monkeypatch.setitem(NAMES, B, "")
    strange = {"name": "张三丰"}
    cid = _case(client, make_case, [("10:00:00", B, -43, strange), ("2041-03-12 10:00:00", B, -8, strange)], [R])
    assert "mutual" in _rules(cid)  # nobody says otherwise
    register(client, cid, book("c.csv", _ledger(C, [("2041-03-10 10:00:00", B, -5, {"name": "合成乙"})]), head=HEAD))
    assert _rules(cid) == []


def test_another_books_own_pair_still_says_who_holds_the_account(client, make_case, monkeypatch):
    # Two other books name B otherwise than each other; the one that agrees does so in a pair of its own.
    monkeypatch.setitem(NAMES, B, "")
    strange = {"name": "张三丰"}
    cid = _case(client, make_case, [("10:00:00", B, -43, strange)],
                [R, ("2041-03-11 10:00:05", C, 8), ("2041-03-12 10:00:05", OTHER, 5)])
    register(client, cid, book("d.csv", _ledger(OTHER, [("2041-03-12 10:00:00", B, -5, {"name": "合成乙"})]), head=HEAD))
    assert (B, A) not in _folded_books(cid)
    register(client, cid, book("c.csv", _ledger(C, [("2041-03-11 10:00:00", B, -8, strange)], True), head=HEAD))
    assert {(B, A), (B, C)} <= _folded_books(cid)


@pytest.mark.parametrize("blank", ["-", "不详"])
@pytest.mark.parametrize("where", ["other", "own"])
def test_a_name_that_says_nothing_does_not_hide_whom_the_account_belongs_to(client, make_case, monkeypatch, blank, where):
    # The placeholder stands in a third book, or in the account's own; D still names B.
    monkeypatch.setitem(NAMES, B, blank if where == "own" else "")
    cid = _case(client, make_case, [("10:00:00", B, -43, {"name": "张三丰"})], [R])
    register(client, cid, book("d.csv", _ledger(OTHER, [("2041-03-12 10:00:00", B, -5, {"name": "合成乙"})]), head=HEAD))
    if where == "other":
        register(client, cid, book("c.csv", _ledger(C, [("2041-03-11 10:00:00", B, -8, {"name": blank})]), head=HEAD))
    assert _rules(cid) == []


def test_two_books_that_agree_do_not_outweigh_the_accounts_own(client, make_case):
    strange = {"name": "张三丰"}
    cid = _case(client, make_case, [("10:00:00", B, -43, strange)], [R])
    register(client, cid, book("c.csv", _ledger(C, [("2041-03-11 10:00:00", B, -8, strange)]), head=HEAD))
    assert _rules(cid) == []


@pytest.mark.parametrize("named,again", [("张三丰", 43), ("张三丰", 8), ("合成乙", 43)])
def test_a_copy_of_a_payment_does_not_vouch_for_its_name(client, make_case, monkeypatch, named, again):
    # A table of payers and payees, with no book of its own, lists one of A's payments once more.
    monkeypatch.setitem(NAMES, B, "")
    strange = {"name": "张三丰", "serial": "SYN-P-1"}
    more = ("2041-03-12 10:00:00", B, -8, {"name": "张三丰", "serial": "SYN-P-2"})
    cid = _case(client, make_case, [("10:00:00", B, -43, strange), more], [R])
    register(client, cid, book("d.csv", _ledger(OTHER, [("2041-03-12 10:00:00", B, -5, {"name": "合成乙"})]), head=HEAD))
    assert _rules(cid) == []
    stamp, serial = ("2041-03-15 10:00:00", "SYN-P-1") if again == 43 else ("2041-03-12 10:00:00", "SYN-P-2")
    register(client, cid, ("list.csv", ("交易时间,付款账号,付款户名,收款账号,收款户名,交易金额,币种,交易流水号\n"
        f"{stamp},{A},合成甲,{B},{named},{again}.00,CNY,{serial}\n").encode()))
    assert mirror_pairs._Classes(cid).kept  # the list is read as a copy
    assert _rules(cid) == []


@pytest.mark.parametrize("currency,rules", [("USD", ["mutual"]), ("币种甲", [])])
def test_a_row_in_a_currency_nobody_knows_may_be_one_the_book_lacks(client, make_case, currency, rules):
    # A dollar row belongs to another ledger of A; one of a currency nobody knows may be a renminbi row A lacks.
    cid = _case(client, make_case, [P], [R])
    more = [["2041-03-15 10:00:20", A, NAMES[A], C, NAMES[C], "借", "7.00", "", currency, "SYN-M-1", "转账", ""]]
    register(client, cid, book("more.csv", more, head=HEAD))
    assert db.q_raw("select count(*) n from flows where case_id=? and amount=7", [cid])[0]["n"] == 1
    assert _rules(cid) == rules


def _folded_books(cid):
    rows = db.q_raw("""select distinct a.self_account one,b.self_account other from mirror_pairs m
        join flows a on a.id=m.flow_id join flows b on b.id=m.kept_id where m.case_id=? and m.flow_id<>m.kept_id""", [cid])
    return {pair for row in rows for pair in ((row["one"], row["other"]), (row["other"], row["one"]))}
