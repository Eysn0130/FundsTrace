"""What the case's other rows say against a payment and a receipt of one amount being one transfer (v39).

A pays B 43 at 10:00:00 and B books 43 from A five seconds later. Each case adds rows that show the two may be of
different transfers, and the pair waits; the last ones add business that shows nothing of the kind, and it folds.
"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import balance_chain, db, mirror_doubts, mirror_mutual, mirror_pairs
from test_cross_source_support import register
from test_mirror_mutual import A, B, C, HEAD, LOST, NAMES, OTHER, P, R, _case, _ledger, _rules, _stamp
from test_mirror_second_review import book

BOTH, ONE = (A, B), (A,)
SETTLING = "SYN-CLEARING-01"
NAMES[SETTLING] = "合成待清算款项"


def _three(client, make_case, ours, theirs, third, whole=BOTH):
    cid = _case(client, make_case, ours, theirs, whole=whole)
    register(client, cid, book("c.csv", _ledger(C, third), head=HEAD))
    return cid


@pytest.mark.parametrize("whole", [BOTH, ONE, ()])
@pytest.mark.parametrize("third", [
    # A really paid C, who paid B. C's book writes both ends, or lacks either one, or names B or nobody.
    [("10:00:01", A, 43), ("10:00:04", A, -43)], [("10:00:01", A, 43)], [("10:00:04", A, -43)],
    [("10:00:01", A, 43), ("10:00:04", B, -43)], [("10:00:01", A, 43), ("10:00:04", "", -43)],
])
def test_a_third_book_between_the_two_keeps_them_apart(client, make_case, third, whole):
    assert _rules(_three(client, make_case, [P], [R], third, whole)) == []


@pytest.mark.parametrize("whole", [BOTH, ONE, ()])
@pytest.mark.parametrize("ours,theirs", [
    # B paid A earlier, whether the payment A has just made is booked by B later on, or came back, or neither.
    ([P], [("2041-03-09 10:00:00", A, -43), R, ("10:40:00", A, 43)]),
    ([P, ("16:50:00", B, 43)], [("2041-03-09 10:00:00", A, -43), R]),
    ([P], [("2041-03-09 10:00:00", A, -43), R]), ([P], [("2041-02-20 10:00:00", A, -43), R]),
    # The payment came back at once and was made again, whoever the return and the second payment name.
    ([P, ("10:00:02", SETTLING, 43), ("10:00:04", B, -43)], [R]),
    ([P, ("10:00:02", "", 43), ("10:00:04", B, -43)], [R]),
    ([P, ("10:00:02", SETTLING, 43), ("10:00:04", SETTLING, -43)], [R]),
    # Each book writes one out and one in, in different orders, seconds or a day apart.
    ([P, ("10:00:15", B, 43)], [("10:00:03", A, -43), R]),
    ([P, ("2041-03-14 10:00:00", B, 43)], [R, ("2041-03-16 10:00:00", A, -43)]),
    # A paid another number of B's holder as well.
    ([P, ("10:01:30", OTHER, -43, {"name": NAMES[B]})], [R]),
])
def test_rows_that_may_be_the_other_half_keep_the_pair_waiting(client, make_case, ours, theirs, whole):
    assert _rules(_case(client, make_case, ours, theirs, whole=whole)) == []


@pytest.mark.parametrize("ours,theirs,third", [
    # A also pays C, B also gets from C, and each has it; or C's business is with others.
    ([P, ("10:01:00", C, -43)], [R], [("10:01:04", A, 43)]),
    ([P], [R, ("10:01:04", C, 43)], [("10:01:00", B, -43)]),
    ([P], [R], [("10:00:03", OTHER, 43), ("10:00:30", OTHER, -43)]),
    # An older transfer back that both books have, and one more than a month before.
    ([("2041-03-08 10:00:00", B, 43), P], [("2041-03-08 09:59:50", A, -43), R], []),
    ([P], [("2041-02-11 10:00:00", A, -43), R], []),
    # Either goes on with others for the amount, right after it or right before.
    ([P, ("10:00:30", C, 43), ("10:00:50", OTHER, -43)], [R], [("10:00:29", A, -43)]),
    ([P], [("09:59:00", C, 43), ("09:59:30", OTHER, -43), R], [("09:58:59", B, -43)]),
])
def test_other_business_of_the_amount_leaves_the_pair_folded(client, make_case, ours, theirs, third):
    cid = _three(client, make_case, ours, theirs, third)
    [pair] = db.q_raw("""select m.rule from mirror_pairs m join effective_flows f on f.id=m.flow_id join effective_flows k
        on k.id=m.kept_id where m.case_id=? and m.flow_id<>m.kept_id and f.payer_account=? and f.payee_account=?""", [cid, A, B])
    assert pair["rule"] == "120s"


@pytest.mark.parametrize("theirs,rules", [
    ([("10:05:04", A, 43)], ["120s", "120s"]), ([], []), ([("10:05:04", A, 43), ("10:05:09", A, 43)], [])])
def test_a_payment_to_the_payees_other_card_counts_unless_that_cards_book_has_it(client, make_case, monkeypatch, theirs, rules):
    monkeypatch.setitem(NAMES, OTHER, NAMES[B])
    cid = make_case("Synthetic payments to two cards")
    for own, moves in ((A, [P, ("10:05:00", OTHER, -43)]), (B, [R]), (OTHER, theirs)):
        ends = [[*row[:3], C, NAMES[C], *row[5:]] if row[6] == "1.00" else row for row in _ledger(own, moves, True)]
        register(client, cid, book(f"{own}.csv", ends, head=HEAD))
    assert _rules(cid) == rules


def test_one_transfer_a_day_folds_every_day(client, make_case):
    """A pair may stand on the edge of another's three days, its payment within them and its receipt just past."""
    days = [datetime(2041, 3, 1, 10) + timedelta(days=day, seconds=day * 7 % 20) for day in range(12)]
    ours, theirs = [(str(day), B, -43) for day in days], [(str(day + timedelta(seconds=6)), A, 43) for day in days]
    assert _rules(_case(client, make_case, ours, theirs, whole=BOTH)) == ["120s"] * 12


@pytest.mark.parametrize("serial", ["SYNSERIAL0001", ""])
def test_a_ledger_written_out_again_under_another_card_tells_nothing(client, make_case, serial):
    """B's holder's file holds B's ledger twice, the second time under another card: same time, amount, balance and serial."""
    ours, theirs = [("10:00:00", B, -43)], [("10:00:05", A, 43, {"serial": serial})]
    cid = make_case("Synthetic ledger under two cards")
    register(client, cid, book("a.csv", _ledger(A, ours, True), head=HEAD))
    rows = _ledger(B, theirs, True)
    register(client, cid, book("b.csv", [*rows, *([row[0], C, NAMES[C], *row[3:]] for row in rows)], head=HEAD))
    assert mirror_mutual.RULE in _rules(cid)


FEE = ("2041-03-13 09:00:00", C, 5), ("2041-03-13 10:00:00", C, -6)
AFTER = ("2041-03-16 09:00:00", C, 5), ("2041-03-16 10:00:00", C, -6)
NEAR = ("2041-03-14 09:00:00", C, 1), ("2041-03-14 10:00:00", C, 1), ("12:00:00", C, 1), ("2041-03-17 10:00:00", C, 1)


def _pair_case(client, make_case, change=lambda rows: rows, more=lambda rows: []):
    """Both books whole; ``change`` rewrites each book's rows, ``more`` gives a second export of it."""
    cid = make_case("Synthetic whole ledgers")
    for own, moves in ((A, [*FEE, *NEAR, P]), (B, [*AFTER, *NEAR, R])):
        rows = _ledger(own, moves, True)
        register(client, cid, book(f"{own}.csv", change(rows), head=HEAD))
        if again := more(rows):
            register(client, cid, book(f"{own}-2.csv", again, head=HEAD))
    return cid


def _written_late(rows):
    """The 5.00 is posted before the 6.00 but written ten minutes after it."""
    return [[row[0].replace("09:00:00", "10:10:00"), *row[1:]] if row[6] == "5.00" else row for row in rows]


def _unread(rows):
    """The 6.00 cannot be entered: no currency the import knows."""
    return [[*row[:8], "未知币", *row[9:]] if row[6] == "6.00" else row for row in rows]


@pytest.mark.parametrize("change,more", [
    (_written_late, lambda rows: []),
    # A second export writes one row again, to the minute.
    (lambda rows: rows, lambda rows: [[row[0][:16], *row[1:]] for row in rows if row[6] == "5.00"]),
])
def test_books_that_lack_nothing_are_not_read_as_broken(client, make_case, change, more):
    assert _rules(_pair_case(client, make_case, change, more)) == ["120s"]


@pytest.mark.parametrize("balance", [None, "", "5000.00"])
def test_a_row_of_no_known_currency_hides_no_gap(client, make_case, balance):
    """A lacks this receipt's payment, B this payment's receipt. The 6.00 closes the gap it stands in, or by its balance none."""
    cid = make_case("Synthetic gaps beside a currency nobody knows")
    for own, moves in ((A, [*FEE, ("2041-03-14 10:00:00", C, 1), ("09:44:00", B, -43, LOST), ("09:50:00", C, 1), P]),
                       (B, [R, ("10:09:00", C, 1), ("10:20:00", A, 43, LOST), ("10:30:00", C, 1), *AFTER])):
        rows = _unread(_ledger(own, moves, True))
        register(client, cid, book(f"{own}.csv", rows if balance is None else [
            [*row[:7], balance, *row[8:]] if row[8] == "未知币" else row for row in rows], head=HEAD))
    assert _rules(cid) == [] and mirror_pairs.unproven_reasons(cid)["both_ledgers_broken"] == 1


SAME = {"serial": "SYNSERIAL0001"}


@pytest.mark.parametrize("serial", [False, True])
@pytest.mark.parametrize("near", [True, False])
@pytest.mark.parametrize("amounts", [(20, 23), (43,)])
def test_a_row_of_no_known_currency_away_from_the_gap_does_not_close_it(client, make_case, serial, near, amounts):
    """Both books go to and fro between two balances. Elsewhere stand rows that make the very step the gap lacks."""
    cid, more = make_case("Synthetic steps away from the gap"), SAME if serial else {}
    ours = [("2041-03-13 07:00:00", C, -43), ("2041-03-14 10:00:00", C, 43), ("09:44:00", B, -43, LOST), ("09:50:00", C, 43), (*P, more)]
    theirs = [("10:00:00", A, 43, more) if serial else R, ("10:09:00", C, -43), ("10:20:00", A, 43, LOST), ("10:30:00", C, -43), ("2041-03-17 11:00:00", C, 43)]
    for own, moves, day, sign in ((A, ours, "03-13" if near else "03-01", -1), (B, theirs, "03-17" if near else "04-01", 1)):
        rows, balance = _ledger(own, moves, True), 999
        for hour, amount in enumerate(amounts, 12):
            balance += sign * amount
            rows.append([f"2041-{day} {hour}:00:00", own, NAMES[own], C, NAMES[C], "贷" if sign > 0 else "借",
                         f"{amount}.00", f"{balance}.00", "未知币", "", "转账", ""])
        register(client, cid, book(f"{own}.csv", rows, head=HEAD))
    assert _rules(cid) == []


@pytest.mark.parametrize("serial", [False, True])
@pytest.mark.parametrize("cell", [None, 1, 7])
def test_a_row_of_no_known_currency_that_shows_a_gap_is_not_left_out(client, make_case, serial, cell):
    """Each book lacks a 43 that a 20 and a 23 beside it make up for; its 6 closes the gap it stands in.
    The two may also leave their account (1) or their balance (7) empty."""
    cid, more, unread = make_case("Synthetic gap shown by other rows"), SAME if serial else {}, {"currency": "未知币"}
    ours = [("2041-03-14 09:00:00", C, 1), ("2041-03-14 10:00:00", C, -6, unread), ("2041-03-14 11:00:00", C, 1), ("09:30:00", C, 20, unread),
            ("09:32:00", C, 23, unread), ("09:44:00", B, -43, LOST), ("09:50:00", C, 1), (*P, more)]
    theirs = [("10:00:00", A, 43, more) if serial else R, ("10:10:00", C, 1), ("10:20:00", A, 43, LOST), ("10:30:00", C, -20, unread),
              ("10:32:00", C, -23, unread), ("10:40:00", C, 1), ("2041-03-16 10:00:00", C, -6, unread), ("2041-03-16 11:00:00", C, 1)]
    for own, moves in ((A, ours), (B, theirs)):
        register(client, cid, book(f"{own}.csv", [
            [*row[:cell], "", *row[cell + 1:]] if cell and row[6] in ("20.00", "23.00") else row for row in _ledger(own, moves, True)], head=HEAD))
    assert _rules(cid) == [] and mirror_pairs.unproven_reasons(cid)["both_ledgers_broken"] == 1


@pytest.mark.parametrize("serial", [False, True])
def test_a_currency_nobody_knows_never_makes_a_book_whole(client, make_case, serial):
    """The contract: such a row may be the very one a ledger of some currency lacks. Its balance may close the gap, but
    a row beside it, without a balance or an account, may show another to be missing, so the pair waits."""
    cid, more = make_case("Synthetic whole ledgers but for a currency"), SAME if serial else {}
    for own, moves in ((A, [*FEE, *NEAR, (*P, more)]), (B, [*AFTER, *NEAR, ("10:00:00", A, 43, more) if serial else R])):
        register(client, cid, book(f"{own}.csv", _unread(_ledger(own, moves, True)), head=HEAD))
    assert _rules(cid) == [] and mirror_pairs.unproven_reasons(cid)["both_ledgers_broken"] == 1


@pytest.mark.parametrize("extra", [(), (("2041-03-13 09:00:00", C, 2, {"twice": True}),), (("2041-03-13 09:00:00", C, 2, {"blank": True}),)])
def test_a_gap_in_both_books_is_seen_past_rows_that_prove_nothing(client, make_case, extra):
    """A lacks this receipt's payment, B this payment's receipt; elsewhere A writes a row twice, or without its balance."""
    around = ("2041-03-14 10:00:00", C, 1), ("09:50:00", C, 1), ("2041-03-14 11:00:00", C, 1)
    rows = _ledger(A, [*extra, *around, ("09:44:00", B, -43, LOST), P], True)
    if extra:
        [at] = [n for n, row in enumerate(rows) if row[6] == "2.00"]
        rows = [*rows[:at + 1], *rows[at:]] if "twice" in extra[0][3] else [
            *rows[:at], [*rows[at][:7], "", *rows[at][8:]], *rows[at + 1:]]
    cid = make_case("Synthetic gaps in both")
    register(client, cid, book("a.csv", rows, head=HEAD))
    register(client, cid, book("b.csv", _ledger(B, [R, ("10:09:00", C, 1), ("10:10:00", C, 1), ("10:20:00", A, 43, LOST)], True), head=HEAD))
    assert _rules(cid) == []
    assert mirror_pairs.unproven_reasons(cid)["both_ledgers_broken"] == 1


@pytest.mark.parametrize("own,currency,amount", [(None, "未知币", "43.00"), ("", "CNY", "43.00"), (None, "CNY", "不详")])
def test_the_other_halves_the_import_could_not_enter_keep_the_pair_waiting(client, make_case, own, currency, amount):
    """A's file has this receipt's payment and B's this payment's receipt, both left out of the ledger."""
    cid = make_case("Synthetic halves left out")
    for name, moves, at in ((A, [("2041-03-14 09:00:00", C, 1), ("09:44:00", B, -43), ("09:50:00", C, 1), P], "09:44:00"),
                            (B, [R, ("10:09:00", C, 1), ("10:20:00", A, 43), ("10:30:00", C, 1)], "10:20:00")):
        rows = [[row[0], name if own is None else own, *row[2:6], amount, row[7], currency, *row[9:]]
                if row[0].endswith(at) else row for row in _ledger(name, moves, True)]
        register(client, cid, book(f"{name}.csv", rows, head=HEAD))
    assert _rules(cid) == []


def test_a_gap_is_seen_where_the_balance_goes_to_and_fro(client, make_case):
    """Money in, money out, nothing left: the balances still follow one another, but from the wrong end to the wrong end."""
    around = [("2041-03-10 08:00:00", C, 43), ("2041-03-10 09:00:00", OTHER, -43),
              ("2041-03-19 08:00:00", C, 43), ("2041-03-19 09:00:00", OTHER, -43)]
    ours = [*around, ("09:43:00", C, 43), ("09:44:00", B, -43, LOST), ("09:57:00", C, 43), P]
    theirs = [*around, R, ("10:03:00", OTHER, -43), ("10:20:00", A, 43, LOST), ("10:21:00", OTHER, -43)]
    cid = _case(client, make_case, ours, theirs, whole=BOTH)
    assert _rules(cid) == [] and mirror_pairs.unproven_reasons(cid)["both_ledgers_broken"] == 1


@pytest.mark.parametrize("own,currency", [("", "CNY"), ("SYN A 0001", "未知币"), (A, "未知币")])
def test_rows_the_import_could_not_enter_leave_the_book_open(client, make_case, own, currency):
    """A's file writes an earlier payment and what came in before it, but names no own account, or spells it
    otherwise in a currency nobody knows. Its balances close without them."""
    rows = _ledger(A, [("08:00:00", C, 43), ("09:44:00", B, -43), P], True)
    for row in rows:
        if row[0].endswith(("08:00:00", "09:44:00")):
            row[1], row[8] = own, currency
    cid = make_case("Synthetic rows left out")
    register(client, cid, book("a.csv", rows, head=HEAD))
    register(client, cid, book("b.csv", _ledger(B, [R]), head=HEAD))
    assert _rules(cid) == []


@pytest.mark.parametrize("ours,sent", [
    ([P, ("10:00:03", B, -43, LOST), ("10:30:00", C, 43, LOST)], "10:30:00"),
    ([("2041-03-11 08:00:00", C, 43, LOST), ("09:44:00", B, -43, LOST), P], "2041-03-11 08:00:00"),
    ([("08:00:00", C, 43, LOST), ("09:44:00", B, -43, LOST), P], "08:00:00"),
])
def test_what_a_third_book_shows_missing_counts_as_far_as_the_balances_reach(client, make_case, ours, sent):
    """A lacks one 43 in and one out, so its balances close; C's book writes the one that came in."""
    assert _rules(_three(client, make_case, ours, [R], [(sent, A, -43)], ONE)) == []


@pytest.mark.parametrize("begins,ends,folded", [
    ("09:52:00", "10:08:00", False), ("09:40:00", "10:08:00", True), ("09:52:00", "10:40:00", True)])
def test_two_files_cut_right_beside_the_pair_do_not_prove_it(client, make_case, begins, ends, folded):
    cid = make_case("Synthetic files cut beside the pair")
    register(client, cid, book("a.csv", _ledger(A, [P], True, first=_stamp(begins)), head=HEAD))
    register(client, cid, book("b.csv", _ledger(B, [R], True, last=_stamp(ends)), head=HEAD))
    assert _rules(cid) == ["120s"] * folded


@pytest.mark.parametrize("direction,broken", [(True, True), (False, False)])
def test_a_move_inside_the_account_that_states_no_direction_proves_no_gap(direction, broken):
    """1000, 990, then 10 of a move inside the account: written as paid out it does not follow."""
    rows = [{"id": n, "self_account": A, "payer_account": payer, "payee_account": payee, "amount": Decimal(amount),
             "balance": Decimal(balance), "trade_time": datetime(2041, 3, 15, 9 + n)}
            for n, (payer, payee, amount, balance) in enumerate([
                (A, C, 1, 1000), (A, C, 10, 990), (A if direction else None, None, 10, 1000), (A, C, 1, 999)])]
    index = {(A, "CNY"): ([row["trade_time"] for row in rows], rows)}, {}, set(), set(), lambda row: (row["trade_time"],) * 2
    spans = [(A, "CNY", rows[1]["trade_time"], rows[2]["trade_time"])]
    assert balance_chain.broken_by_time(spans, index, lambda *_: False, owed=frozenset()) == [broken]


@pytest.mark.parametrize("theirs,doubted", [([("2041-03-14 09:00:05", A, 43), R], False), ([R], True)])
def test_another_payment_judged_one_is_read_once_through_the_record_that_names_the_payee(client, make_case, theirs, doubted):
    """A's book writes the day before's payment twice, naming B or nobody; the user keeps the one that names nobody.
    B has its receipt, or lacks it."""
    cid = _case(client, make_case, [("2041-03-14 09:00:00", B, -43), ("2041-03-14 09:00:00", "", -43), P], theirs, whole=BOTH)
    rows = db.q_raw("""select *,'unqualified' basis from effective_flows where case_id=? and amount=43 order by trade_time""", [cid])
    ours = [row for row in rows if row["self_account"] == A]
    named, blank = sorted(ours[:2], key=lambda row: row["payee_account"] != B)
    assert (named["payee_account"], blank["payee_account"] or "") == (B, "")
    payer, payee = ours[2], [row for row in rows if row["self_account"] == B][-1]
    classes = mirror_pairs._Classes(cid)
    classes.kept, classes.members = {named["id"]: blank["id"]}, {blank["id"]: {named["id"], blank["id"]}}
    assert mirror_doubts.doubted(cid, [[(payer, payee)]], classes) == ({payer["id"]} if doubted else set())
