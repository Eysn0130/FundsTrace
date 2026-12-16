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
CELLS = {
    # Eleven equal payments 45 seconds apart, each received three seconds later; the payer's ledger does not close.
    "burst": _cell(1, BURST, extra=[("A", "Z", "借", "5.00", 20, True)]),
    "single": _cell(2, [(0, 2)], extra=[("A", "Z", "借", "5.00", 20, True)]),
    "two": _cell(3, [(0, 3), (60, 64)], extra=[("A", "Z", "借", "5.00", 20, True)]),
    # The only receipt is booked fifty seconds before the only payment.
    "early_receipt": _cell(4, [(50, 0)], extra=[("A", "Z", "借", "5.00", 20, True)]),
    # The second payment leaves before the first arrives: either order of receipts is possible.
    "overlap": _cell(5, [(0, 3), (1, 4)], extra=[("A", "Z", "借", "5.00", 20, True)]),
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
    "names_other": _cell(14, [(0, 3), (60, 64)], extra=[("A", "Z", "借", "5.00", 20, True)]),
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


def test_a_run_of_equal_payments_pairs_in_order_from_one_closed_ledger(proved):
    outcome, pairs = proved("burst")
    assert outcome.proved and outcome.closed_side == "payee"
    assert pairs == [(index, index) for index in range(11)]
    assert outcome.numbers["proved_count"] == 11 and outcome.numbers["payee_rivals"] == 0


@pytest.mark.parametrize("name,pairs", [("single", [(0, 0)]), ("two", [(0, 0), (1, 1)]), ("named_other", [(0, 0)])])
def test_separated_transfers_are_proved_pair_by_pair(proved, name, pairs):
    outcome, found = proved(name)
    assert outcome.proved and found == pairs


@pytest.mark.parametrize("name,reason", [
    ("early_receipt", "no_assignment"),         # money is not received before it is paid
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


def test_the_open_ledger_may_hold_fewer_records_when_the_clocks_leave_one_assignment(proved):
    outcome, pairs = proved("fewer_receipts")
    # The closed payer ledger shows two payments. The only receipt shown precedes the second payment.
    assert outcome.proved and outcome.closed_side == "payer" and pairs == [(0, 0)]
    assert outcome.numbers["proved_count"] == 2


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
    assert outcome.proved and pairs == [(0, 0)] and outcome.numbers["proved_count"] == 2
