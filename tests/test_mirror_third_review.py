"""Counterexamples of the external review's third pass of 2026-12-10 (on f6a0fb7), synthetic, through the
ordinary import, graph and trace entries. Expected counts are worked by hand: a pair folds, and a trace step
is proven, only on evidence the rows give; otherwise each record counts and waits with a dot."""
import pytest

from test_cross_source_support import register
from test_mirror_second_review import A, B, DAY, Z, book, gap_books, row, state, trace_step

C = "SYN-C-0003"


def gap(client, make_case, name, payer_note, payee_note, payer_serial="SYN-P-0100", payee_serial="SYN-R-9800"):
    cid = make_case(name)
    for item in gap_books(payer_note, payee_note, payer_serial, payee_serial, payee_clock="2041-01-04 10:00:30"):
        register(client, cid, item)
    return state(client, cid)


@pytest.mark.parametrize("payer_note,payee_note", [
    # Item 5: a number with brackets, a space or doubled joiners inside.
    ("订单号 PAY-2026(0001)", "订单号 PAY-2026(0002)"),
    ("订单号 PAY-2026 0001", "订单号 PAY-2026 0002"),
    ("订单号 PAY-2026--0001", "订单号 PAY-2026--0002"),
    # Item 6: instalment and part told apart only together.
    ("订单号 PAY-204100；第1期第2笔", "订单号 PAY-204100；第2期第1笔"),
    ("订单号 PAY-204100 分期1/2", "订单号 PAY-204100 分期2/2"),
    # Item 7: the original's number on a new line, or after its own label.
    ("", "原交易凭证（\n付款行流水号 SYN-P-0100）"),
    ("订单号 PAY-204100", "原交易订单号 PAY-204100。本次订单号 NEW-990011"),
    # Item 8: numbers differing only in letter case or width.
    ("订单号 PAY-Ab100", "订单号 PAY-AB100"),
])
def test_two_days_fold_only_on_one_whole_number(client, make_case, payer_note, payee_note):
    """Two transfers of 100.00 and four bookends of 1.00: 6, 204.00, one dot."""
    assert gap(client, make_case, "SYN third numbers", payer_note, payee_note) == (6, "204.00", 1)


def test_two_platform_orders_of_different_shapes_do_not_fold_in_a_window(client, make_case):
    """Item 2: PAY-0001 and PAY-001 are two orders: 2 records, 200.00, one dot."""
    cid = make_case("SYN third shapes")
    register(client, cid, book("a.csv", [row("09:00:00", A, B, "借", 100, 500, "SYN-P001", "平台订单号 PAY-0001")]))
    register(client, cid, book("b.csv", [row("09:00:30", B, A, "贷", 100, 300, "SYN-R002", "平台订单号 PAY-001")]))
    assert state(client, cid) == (2, "200.00", 1)


def test_a_window_held_for_unequal_counts_is_not_folded_by_the_day(client, make_case):
    """Item 3: one payment and two receipts may meet in the morning window; the evening payment evens the
    day. Four records of 20.00 and four bookends (1+1+2+2): 8, 86.00, one dot."""
    cid = make_case("SYN third day after window")
    register(client, cid, book("a.csv", [row("2041-03-01 07:00:00", A, Z, "借", 1, 1000),
                                         row("10:00:00", A, B, "借", 20, 980, "SYN-P001", "订单号 PAY-0100"),
                                         row("20:00:00", A, B, "借", 20, 960, "SYN-P002", "订单号 PAY-0200"),
                                         row("2041-03-04 07:00:00", A, Z, "借", 1, 959)]))
    register(client, cid, book("b.csv", [row("2041-03-01 07:00:00", B, Z, "贷", 2, 100),
                                         row("10:00:01", B, A, "贷", 20, 120, "SYN-R001", "订单号 PAY-0100"),
                                         row(DAY, B, A, "贷", 20, 140, "SYN-R002", "订单号 PAY-0100"),
                                         row("2041-03-04 07:00:00", B, Z, "贷", 2, 142)]))
    assert state(client, cid) == (8, "86.00", 1)


def test_a_date_only_record_competes_with_records_written_with_an_offset(client, make_case):
    """Item 4: the date-only receipt writes the payment's serial and may stand 15 seconds before it: 3, 60.00,
    one dot."""
    cid = make_case("SYN third offset")
    register(client, cid, book("a.csv", [row("2041-04-01 00:00:10+08:00", A, B, "借", 20, 100, "SYN-P100")]))
    register(client, cid, book("b.csv", [row("2041-04-01 00:00:15+08:00", B, A, "贷", 20, 120, "SYN-R100"),
                                         row("2041-03-31", B, A, "贷", 20, 140, "SYN-P100")]))
    assert state(client, cid) == (3, "60.00", 1)


def test_another_ledgers_equal_amount_after_the_last_record_leaves_the_step_unproven(client, make_case):
    """Item 1: 甲's ledger has no later inflow to close the window; 乙's ledger writes a second 100.00 from
    甲 two days on: the destination is not unique."""
    cid = make_case("SYN third open window")
    register(client, cid, book("a.csv", [row("09:00:00", A, C, "贷", 100, "", "SYN-IN"),
                                         row("11:00:00", A, C, "借", 100, "", "SYN-OUT")]))
    register(client, cid, book("b.csv", [row("2041-03-04 14:00:00", B, A, "贷", 100, "", "SYN-OTHER")]))
    found = trace_step(client, cid, "SYN-IN", "target")
    assert found["status"] == "pending" and not found.get("proof")


def test_serials_crossing_the_two_ledgers_time_order_fold_nothing(client, make_case):
    """Redesign: P1 (10:00:00) and P2 (10:00:30) write serials SYN-X1 and SYN-X2; the receipt at 10:00:05
    writes SYN-X2 and the one at 10:00:35 SYN-X1. The numbers pair across the time order of both ledgers:
    neither pairing is proven. Four records of 20.00: 4, 80.00, one dot."""
    cid = make_case("SYN crossing serials")
    register(client, cid, book("a.csv", [row("10:00:00", A, B, "借", 20, 980, "SYN-X1"),
                                         row("10:00:30", A, B, "借", 20, 960, "SYN-X2")]))
    register(client, cid, book("b.csv", [row("10:00:05", B, A, "贷", 20, 120, "SYN-X2"),
                                         row("10:00:35", B, A, "贷", 20, 140, "SYN-X1")]))
    assert state(client, cid) == (4, "80.00", 1)


def test_serials_along_the_two_ledgers_time_order_fold(client, make_case):
    """Control: the same serials in time order on both ledgers: two transfers, 40.00, no dot."""
    cid = make_case("SYN serials in order")
    register(client, cid, book("a.csv", [row("10:00:00", A, B, "借", 20, 980, "SYN-X1"),
                                         row("10:00:30", A, B, "借", 20, 960, "SYN-X2")]))
    register(client, cid, book("b.csv", [row("10:00:05", B, A, "贷", 20, 120, "SYN-X1"),
                                         row("10:00:35", B, A, "贷", 20, 140, "SYN-X2")]))
    assert state(client, cid) == (2, "40.00", 0)
