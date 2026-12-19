"""One closed ledger proves which records are one transfer; the clocks run forward. Synthetic ledgers only."""
import csv
from datetime import timedelta
from decimal import Decimal
import io

import pytest

import adversarial_world as world
from adversarial_run import _import

AMOUNT = Decimal("300.00")
START = world.BASE


def _cell(number, transfers, *, hide=(), extra=(), ends=True, days=7):
    """A world of 甲 -> 乙 transfers [(paid seconds, received seconds)] with bookends on both ledgers.

    `hide` names rows not rendered: ("payer", index) or ("payee", index) of a transfer, or "A-HEAD" / "B-TAIL"
    style bookends. `extra` are further rows (ledger role, peer, sign, amount, seconds, shown-or-hidden)."""
    cell = world.Cell(number, {"split": "no", "balance": "yes"})
    a, b, z = cell.account("A"), cell.account("B"), cell.account("Z")
    for index, (paid, received) in enumerate(transfers):
        cell.rows.append(world.Row(a, b, "借", AMOUNT, "CNY", START + timedelta(seconds=paid), f"SYN-{number:05d}-P{index}",
                                   "转账", index, "payer", hidden=("payer", index) in hide))
        if received is None:
            continue  # returned before it arrived: the payee never booked it
        cell.rows.append(world.Row(b, a, "贷", AMOUNT, "CNY", START + timedelta(seconds=received), f"SYN-{number:05d}-R{index}",
                                   "转账", index, "payee", hidden=("payee", index) in hide))
    for own, tag in ((a, "A"), (b, "B")):
        for name, when, sign in (("FIRST", -(days + 1) * 86400, "借"), ("HEAD", -days * 86400, "借"),
                                 ("TAIL", days * 86400, "贷"), ("LAST", (days + 1) * 86400, "贷")):
            if ends or name in ("FIRST", "HEAD"):
                cell.rows.append(world.Row(own, z, sign, Decimal("1.00"), "CNY", START + timedelta(seconds=when),
                                           f"SYN-{number:05d}-{tag}-{name}", hidden=f"{tag}-{name}" in hide))
    for role, peer, sign, amount, seconds, hidden in extra:
        cell.rows.append(world.Row(cell.account(role), cell.account(peer) if peer else "", sign, Decimal(amount), "CNY",
                                   START + timedelta(seconds=seconds), f"SYN-{number:05d}-X{seconds}", hidden=hidden))
    world._balances(cell)
    for row in cell.rows:
        row.shown = world._stamp(row.instant, "sec", "bare")
    return cell


BURST = [(i * 45, i * 45 + 3) for i in range(11)]
OPEN_PAYER = [("A", "Z", "借", "5.00", 20, True)]   # a hidden row inside the run: the payer's ledger breaks there
GAP_BEFORE = [("A", "Z", "贷", "5000.00", -3600, True)]   # a hidden row an hour before: open before the run only
FEES = [("A", "", "借", "1.50", index * 45, False) for index in range(11)]   # a fee beside each payment
CELLS = {
    # Eleven equal payments 45 seconds apart, each received three seconds later; both ledgers close.
    "burst": _cell(1, BURST),
    # The same run with a break inside it on the payer's ledger: the count is proved, the order is not usable.
    "burst_payer_open": _cell(17, BURST, extra=OPEN_PAYER),
    # The run as real ledgers show it: a fee in the second of each payment, and the payer's ledger missing
    # what it booked before the run. Across the run it chains row by row.
    "burst_gap_before": _cell(22, BURST, extra=GAP_BEFORE + FEES),
    # Open before the run only, receipts ten seconds early: inside C.
    "gap_before_early10": _cell(23, [(i * 45, i * 45 - 10) for i in range(3)], extra=GAP_BEFORE),
    # The same, 45 seconds early: C is broken, and breaking it leaves no assignment.
    "gap_before_early45": _cell(24, [(i * 45, i * 45 - 45) for i in range(3)], extra=GAP_BEFORE),
    # Outside the axioms: the second payment was returned and never arrived, and the payer's ledger misses a
    # fourth payment booked after the run, so both ledgers show three records by coincidence.
    "returned_and_missing": _cell(25, [(0, 3), (45, None), (90, 93), (135, 138)], hide={("payer", 3)}),
    "single": _cell(2, [(0, 2)], extra=OPEN_PAYER),
    "two": _cell(3, [(0, 3), (60, 64)]),
    "two_payer_open": _cell(18, [(0, 3), (60, 64)], extra=OPEN_PAYER),
    # The only receipt is booked fifty seconds before the only payment.
    "early_receipt": _cell(4, [(50, 0)]),
    # The same with the payer's ledger open: the clocks exclude nothing, the closed ledger proves the pair.
    "early_receipt_payer_open": _cell(19, [(50, 0)], extra=OPEN_PAYER),
    # Both ledgers close, the clocks run erratically: one receipt fifty seconds late, the other 45 early.
    "erratic_clocks": _cell(20, [(0, 50), (40, -5)]),
    # Two separated transfers, and a third of another amount whose receipt is booked a minute early
    # under one shared serial: these two ledgers' clocks do not run as C assumes.
    "order_refuted": _cell(21, [(0, 3), (60, 64)]),
    # The second payment leaves before the first arrives: either order of receipts is possible.
    "overlap": _cell(5, [(0, 3), (1, 4)]),
    # The closed ledger books another equal receipt two days later with no counterparty written.
    "blank_rival": _cell(6, [(0, 2)], extra=[("A", "Z", "借", "5.00", 20, True), ("B", None, "贷", "300.00", 2 * 86400, False)]),
    # The same, but that receipt names another account in full: it is someone else's payment.
    "named_other": _cell(7, [(0, 2)], extra=[("A", "Z", "借", "5.00", 20, True), ("B", "Z", "贷", "300.00", 2 * 86400, False)]),
    # Neither ledger closes.
    "both_open": _cell(8, [(0, 2)], extra=[("A", "Z", "借", "5.00", 20, True), ("B", "Z", "借", "5.00", 30, True)]),
    # The closed-looking ledger ends inside the horizon: nothing is booked after the transfer.
    "export_ends": _cell(9, [(0, 2)], ends=False, extra=[("A", "Z", "借", "5.00", 20, True)]),
    # Each side shows a different one of two transfers 130 seconds apart; the payee's ledger hides a row and breaks.
    "excerpt_swap": _cell(10, [(0, 3), (130, 133)], hide={("payer", 1), ("payee", 0)}),
    # Two payments shown, one receipt hidden: the open payee ledger holds fewer rows than the closed payer ledger.
    "fewer_receipts": _cell(11, [(0, 3), (60, 63)], hide={("payee", 1)}),
    # The payee's ledger closes and holds two receipts; the payer's shows one payment.
    "fewer_payments": _cell(12, [(0, 3), (60, 63)], hide={("payer", 1)}),
    # Each receipt's summary names the other payment's serial: a text may mislead, it never chooses.
    "names_other": _cell(14, [(0, 3), (60, 64)]),
    # The same serial, amount and ends on both records, booked thirty days apart: too far to be one transfer.
    "same_serial_far": _cell(15, [(0, 30 * 86400)], days=40, extra=[("A", "Z", "借", "5.00", 20, True)]),
    # A pair three seconds apart, and the payer's serial written again on a receipt thirty days later.
    "serial_again": _cell(16, [(0, 3)], days=40,
                          extra=[("A", "Z", "借", "5.00", 20, True), ("B", "A", "贷", "300.00", 30 * 86400, False)]),
    # Both bookings 121 seconds apart, twice: beyond the rules' tolerance, inside the horizon.
    "late_twice": _cell(13, [(0, 121), (8, 129)], extra=[("A", "Z", "借", "5.00", 20, True)]),
}


_payees = {row.transfer: row for row in CELLS["names_other"].rows if row.side == "payee"}
_payers = {row.transfer: row for row in CELLS["names_other"].rows if row.side == "payer"}
for _index, _row in _payees.items():
    _row.summary = f"本次付款行交易流水号 {_payers[1 - _index].serial}"


_refuting = CELLS["order_refuted"]
for _account, _peer, _sign, _seconds in ((_refuting.account("A"), _refuting.account("B"), "借", 600),
                                         (_refuting.account("B"), _refuting.account("A"), "贷", 540)):
    _refuting.rows.append(world.Row(_account, _peer, _sign, Decimal("77.00"), "CNY", START + timedelta(seconds=_seconds),
                                    f"SYN-{_refuting.number:05d}-SHARED", "转账"))
world._balances(_refuting)
for _row in _refuting.rows:
    _row.shown = world._stamp(_row.instant, "sec", "bare")

for _name in ("same_serial_far", "serial_again"):
    # One serial on every record of the relation in these two worlds.
    for _row in CELLS[_name].rows:
        if AMOUNT == _row.amount and {_row.account[-1], (_row.peer or " ")[-1]} == {"A", "B"}:
            _row.serial = f"SYN-{CELLS[_name].number:05d}-SAME"


def _render(cells):
    """One CSV per ledger role in the generator's layout; a row may leave its counterparty blank."""
    files = {}
    for role in ("A", "B"):
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(world.HEAD)
        for cell in cells:
            own = cell.account(role)
            for row in sorted((r for r in cell.rows if r.account == own and not r.hidden), key=lambda r: (r.instant, r.sign != "贷")):
                peer = row.peer or ""
                writer.writerow([row.shown, row.account, "合成甲" if role == "A" else "合成乙", peer,
                                 {"A": "合成甲", "B": "合成乙"}.get(peer[-1:], ""), row.sign, f"{row.amount:.2f}",
                                 f"{row.balance:.2f}", row.currency, row.serial, "转账", row.summary])
        files[f"{role}-closed-side.csv"] = buffer.getvalue().encode()
    return files


@pytest.fixture
def proved(client, database, make_case):
    from app import mirror_closed_side, mirror_pairs
    cid = make_case("SYN closed side")
    files = _render(list(CELLS.values()))
    for name, blob in files.items():
        _import(client, cid, name, blob)

    def run(name, near=False, **options):
        cell = CELLS[name]
        a, b = cell.account("A"), cell.account("B")
        rows = database.q("""select id, self_account, cast(trade_time as varchar) stamp from effective_flows
            where case_id=? and payer_account=? and payee_account=? and amount=? order by trade_time, id""",
                          [cid, a, b, str(AMOUNT)])
        if near:
            # Only the records the rules' own window would group: those of the first day.
            rows = [row for row in rows if row["stamp"] < str(START + timedelta(days=1))]
        sides = {row["id"]: "payer" if row["self_account"] == a else "payee" for row in rows}
        group = mirror_pairs._GroupPairs(cid, sides)
        outcome = mirror_closed_side.prove(cid, group, **options)
        order = {row["id"]: index for index, row in enumerate(group.payers)}
        receipts = {row["id"]: index for index, row in enumerate(group.payees)}
        return outcome, [(order[payer], receipts[payee]) for payer, payee in outcome.pairs]
    return run


def test_a_run_of_equal_payments_pairs_in_order_when_both_ledgers_close(proved):
    outcome, pairs = proved("burst")
    assert outcome.proved and outcome.numbers["both_closed"] == 1
    assert pairs == [(index, index) for index in range(11)]
    assert outcome.numbers["closed_side_records"] == 11 and outcome.numbers["payee_rivals"] == 0


def test_a_ledger_open_only_before_the_run_still_gives_the_order_of_the_clocks(proved):
    """The shape of the real group this proof was written for: eleven payments with a fee each, the payee's
    ledger closed, the payer's ledger missing what came before the run and chaining row by row across it."""
    outcome, pairs = proved("burst_gap_before")
    assert outcome.proved and pairs == [(index, index) for index in range(11)] and outcome.count == 11
    assert outcome.closed_side == "payee" and outcome.numbers["both_closed"] == 0
    assert outcome.numbers["open_side_run_closed"] == 1
    # Receipts ten seconds early are inside C and pair in order; 45 seconds early leave no assignment.
    outcome, pairs = proved("gap_before_early10")
    assert outcome.proved and pairs == [(0, 0), (1, 1), (2, 2)]
    outcome, pairs = proved("gap_before_early45")
    assert not outcome.proved and outcome.reason == "no_assignment" and outcome.count == 3


def test_with_a_break_inside_the_run_the_count_is_proved_and_the_order_of_the_clocks_excludes_nothing(proved):
    outcome, pairs = proved("burst_payer_open")
    # Eleven transfers, by the closed ledger; which is which waits, with its own reason.
    assert not outcome.proved and pairs == [] and outcome.reason == "clock_order_needs_closed_run"
    assert outcome.closed_side == "payee" and outcome.numbers["closed_side_records"] == 11
    assert outcome.numbers["both_closed"] == 0 and outcome.numbers["open_side_run_closed"] == 0
    assert outcome.count == 11 and outcome.scope_digest
    assert proved("two_payer_open")[0].reason == "clock_order_needs_closed_run"


def test_a_returned_payment_beside_a_missing_one_is_not_paired_by_the_order(proved):
    """Outside the axioms: a payment that never arrived stands where a missing one should, and the counts
    agree by coincidence. With these clocks the order leaves two assignments, so no pair is written. The
    count says three, the transfers that arrived; a fourth, returned, also has a record in the group. That
    is the known limit of the count where a payment has no receipt at all."""
    outcome, pairs = proved("returned_and_missing")
    assert not outcome.proved and pairs == [] and outcome.reason == "assignment_open" and outcome.count == 3


def test_an_established_pair_with_an_early_receipt_refutes_the_order_for_these_two_ledgers(proved, database):
    # The 77.00 transfer's receipt is booked a minute early. Since mirror pairs v31 its shared serial proves
    # nothing (number_ahead); the user's "same" still establishes it, stored as the pair below.
    cell = CELLS["order_refuted"]
    found = database.q("""select case_id, id, self_account from effective_flows where amount=77 and self_account in (?, ?)""",
                       [cell.account("A"), cell.account("B")])
    assert len(found) == 2 and not database.q("select 1 from mirror_pairs where flow_id in (?, ?)", [found[0]["id"], found[1]["id"]])
    payer, payee = sorted(found, key=lambda row: row["self_account"] != cell.account("A"))
    database.x("""insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule) values (?,?,?,?,'decided_same'),(?,?,?,?,'decided_same')""",
               [payer["case_id"], payee["id"], payer["id"], payer["id"], payer["case_id"], payer["id"], payer["id"], payee["id"]])
    outcome, pairs = proved("order_refuted")
    assert not outcome.proved and outcome.reason == "clock_order_refuted" and outcome.numbers["both_closed"] == 1
    # Without such a pair the same two transfers are proved.
    assert proved("two")[0].proved


def test_a_rebuild_passes_the_pairs_it_has_established_so_far_instead_of_the_stored_ones(proved, database):
    from app import mirror_closed_side

    cell = CELLS["order_refuted"]
    found = database.q("""select case_id, id, self_account from effective_flows where amount=77 and self_account in (?, ?)""",
                       [cell.account("A"), cell.account("B")])
    case = found[0]["case_id"]
    payer, payee = sorted(found, key=lambda row: row["self_account"] != cell.account("A"))
    # Nothing is stored yet (a first import): the stored pairs refute nothing, the pairs passed in do.
    assert proved("order_refuted")[0].proved
    known = mirror_closed_side.established(case, [(payee["id"], payer["id"])])
    outcome, _ = proved("order_refuted", established=known)
    assert not outcome.proved and outcome.reason == "clock_order_refuted"
    # Passed in, the pairs replace the stored ones: an empty index refutes nothing even where a pair is stored.
    database.x("""insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule) values (?,?,?,?,'decided_same'),(?,?,?,?,'decided_same')""",
               [case, payee["id"], payer["id"], payer["id"], case, payer["id"], payer["id"], payee["id"]])
    assert not proved("order_refuted")[0].proved
    assert proved("order_refuted", established=mirror_closed_side.established(case, []))[0].proved
    # A foreign empty index must not suppress this case's stored counterexample.
    foreign = mirror_closed_side.established(int(case) + 1, [(payer["id"], payee["id"])])
    assert not foreign.between(cell.account("A"), cell.account("B"))
    with pytest.raises(ValueError, match="another case"):
        proved("order_refuted", established=foreign)
    assert proved("order_refuted")[0].reason == "clock_order_refuted"
    # Only pairs of these two ledgers count, and a pair that is no payment and its receipt is left out.
    other = CELLS["two"]
    elsewhere = database.q("select id from effective_flows where case_id=? and self_account=? limit 2",
                           [case, other.account("A")])
    assert proved("order_refuted", established=mirror_closed_side.established(
        case, [(row["id"], payer["id"]) for row in elsewhere] + [(payer["id"], payer["id"])]))[0].proved


def test_erratic_clocks_cannot_settle_competing_assignments(proved):
    """The actual receipts in booking order belong to transfers 1 and 0 respectively.
    Matching by clock order would swap them, even though the total is correct."""
    outcome, pairs = proved("erratic_clocks")
    assert not outcome.proved and not pairs and outcome.reason == "clock_order_inconsistent"
    assert outcome.count == 2 and outcome.numbers["closed_side_records"] == 2


@pytest.mark.parametrize("name,pairs", [("single", [(0, 0)]), ("two", [(0, 0), (1, 1)]), ("named_other", [(0, 0)])])
def test_separated_transfers_are_proved_pair_by_pair(proved, name, pairs):
    outcome, found = proved(name)
    assert outcome.proved and found == pairs


@pytest.mark.parametrize("name,reason", [
    ("early_receipt", "no_assignment"),         # both ledgers close: money is not received before it is paid
    ("overlap", "assignment_open"),            # two assignments obey the clocks
    # Bookings 121 seconds apart: the closure check itself finds no possible booking within the tolerance.
    ("late_twice", "no_closed_side_alone"),
    # One payment shown, two receipts on the closed ledger: either could be its own.
    ("fewer_payments", "assignment_open"),
    ("names_other", "number_conflict"),         # the clocks leave one assignment and the text contradicts it
    # Thirty days apart: the same serial proves nothing. The payment has no possible booking on the
    # payee's ledger within the tolerance, so that ledger does not count as closed around it.
    ("same_serial_far", "no_closed_side_alone"),
    ("blank_rival", "no_closed_side_alone"),   # a record that could be the counterpart
    ("both_open", "no_closed_side_alone"),
    ("export_ends", "no_closed_side_alone"),   # an export that stops inside the horizon is not closed
    ("excerpt_swap", "no_closed_side_alone"),
])
def test_what_one_closed_ledger_cannot_settle_stays_open(proved, name, reason):
    outcome, found = proved(name)
    assert not outcome.proved and found == [] and outcome.reason == reason


def test_fewer_records_on_the_open_ledger_wait_for_the_order_of_the_clocks(proved):
    outcome, pairs = proved("fewer_receipts")
    # The closed payer ledger shows two payments; the one receipt shown could be either's by the horizon alone.
    assert not outcome.proved and outcome.reason == "clock_order_needs_equal_counts"
    assert outcome.closed_side == "payer" and outcome.numbers["closed_side_records"] == 2


def test_a_wider_skew_only_refuses_more(proved):
    assert proved("two", skew=timedelta(seconds=50))[0].proved
    # With two minutes of skew the second payment could be the first receipt's.
    outcome, _ = proved("two", skew=timedelta(seconds=120))
    assert not outcome.proved and outcome.reason == "assignment_open"


def test_a_serial_written_again_far_away_neither_joins_nor_blocks_the_pair(proved, database):
    from app import mirror_closed_side, mirror_pairs
    cell = CELLS["serial_again"]
    # The receipt thirty days later is no candidate (it is booked beyond the horizon), and it does not
    # stand in the way of the pair inside the horizon although it writes the same serial.
    outcome, pairs = proved("serial_again", near=True)
    assert outcome.proved and pairs == [(0, 0)] and outcome.numbers["payee_rivals"] == 0
    # Asked with that far receipt in the group, the clocks leave the near one as the only assignment.
    outcome, pairs = proved("serial_again")
    assert outcome.proved and pairs == [(0, 0)] and outcome.numbers["closed_side_records"] == 2


@pytest.mark.parametrize("name,count", [
    ("burst", 11), ("burst_payer_open", 11), ("burst_gap_before", 11), ("single", 1), ("two", 2), ("two_payer_open", 2),
    # Two payments on the closed ledger, one receipt shown on the open one: two transfers.
    ("fewer_receipts", 2), ("fewer_payments", 2),
    # Two transfers whose receipts the clocks cannot tell apart are still two.
    ("overlap", 2), ("erratic_clocks", 2), ("order_refuted", 2),
    # One payment and one receipt booked before it, one ledger closed: one transfer.
    ("early_receipt_payer_open", 1),
    # The texts contradict the assignment the clocks leave, not the other one: two transfers all the same.
    ("names_other", 2),
])
def test_the_count_is_the_closed_ledgers_records_whatever_the_order_of_the_clocks(proved, name, count):
    outcome, _ = proved(name)
    assert outcome.count == count and outcome.numbers["count_proved"] == 1


@pytest.mark.parametrize("name", [
    "blank_rival",      # a record that could be another transfer of the relation
    "both_open", "export_ends", "excerpt_swap", "late_twice", "same_serial_far",
])
def test_nothing_is_counted_where_the_closed_side_or_the_texts_do_not_hold(proved, name):
    outcome, _ = proved(name)
    assert outcome.count is None and not outcome.proved


def test_snapshot_covers_shifted_windows_and_rejects_the_wrong_scope(database, make_case):
    """The exact window is on the ledger clock, even for a conflicting offset of three days."""
    from app import mirror_closed_side, mirror_pairs
    cid = make_case("SYN closed side stray zone")
    at = START + timedelta(seconds=1)

    def add(own, payer, payee, stamp, zoned=None, currency="CNY"):
        return database.q("""insert into flows(case_id,trade_time,trade_time_utc,payer_account,payee_account,
            self_account,amount,currency) values (?,?,?,?,?,?,100,?) returning id""",
                          [cid, stamp, zoned, payer, payee, own, currency])[0]["id"]

    paid = add("SYN-A", "SYN-A", "SYN-B", at, at)
    received = add("SYN-B", "SYN-A", "SYN-B", at, at + timedelta(days=3))
    scan = mirror_closed_side.SCAN
    # Past scan + 2 days from local time, at the first reachable instant of the shifted window.
    start = at - scan - timedelta(days=3)
    rival = add("SYN-B", "", "SYN-B", start)
    add("SYN-B", "", "SYN-B", start - timedelta(microseconds=1))
    add("SYN-B", "", "SYN-B", start, currency="USD")
    add("SYN-B", "SYN-B", "", start)
    group = mirror_pairs._GroupPairs(cid, {paid: "payer", received: "payee"})
    sample = group.rows[received]
    _, _, low, high = mirror_closed_side.closure_spans(group, scan)["payee"]
    assert low == start
    args = (cid, "SYN-B", "SYN-A", sample, low, high, set())
    snap = mirror_closed_side.snapshot(cid, [group])
    assert mirror_closed_side._competitors(*args) == {received, rival}
    assert mirror_closed_side._competitors(*args, snap) == {received, rival}
    with pytest.raises(ValueError, match="another case"):
        mirror_closed_side.snapshot(int(cid) + 1, [group])
    with pytest.raises(ValueError, match="Snapshot"):
        mirror_closed_side.prove(cid, group, snapshot=mirror_closed_side.snapshot(cid, []))
    with pytest.raises(ValueError, match="Snapshot"):
        mirror_closed_side.prove(cid, group, snapshot=snap, scan=scan + timedelta(seconds=1))
