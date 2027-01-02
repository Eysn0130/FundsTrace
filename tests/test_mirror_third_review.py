"""Counterexamples of the external review's third pass of 2026-12-10 (on f6a0fb7), synthetic, through the
ordinary import, graph and trace entries. Expected counts are worked by hand: a pair folds, and a trace step
is proven, only on evidence the rows give; otherwise each record counts and waits with a dot."""
import pytest

from test_cross_source_support import register
from test_folder_evidence import accepted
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
    register(client, cid, book("a.csv", [row("09:00:00", A, C, "贷", 100, "", "SYN-IN1"),
                                         row("11:00:00", A, C, "借", 100, "", "SYN-OUT1")]))
    register(client, cid, book("b.csv", [row("2041-03-04 14:00:00", B, A, "贷", 100, "", "SYN-OTHER1")]))
    found = trace_step(client, cid, "SYN-IN1", "target")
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


@pytest.mark.parametrize("scoped", [False, True])
def test_serials_along_the_two_ledgers_time_order_fold(client, make_case, scoped):
    """Same sequence on both sides. Distinct cross-ledger references prove the assignment."""
    from test_mirror_second_review import referenced_book
    cid = make_case("SYN serials in order")
    refs = {"SYN-X1": "SYN-ORDER-401", "SYN-X2": "SYN-ORDER-402"} if scoped else {}
    register(client, cid, referenced_book("a.csv", [row("10:00:00", A, B, "借", 20, 980, "SYN-X1"),
                                                    row("10:00:30", A, B, "借", 20, 960, "SYN-X2")], refs))
    register(client, cid, referenced_book("b.csv", [row("10:00:05", B, A, "贷", 20, 120, "SYN-X1"),
                                                    row("10:00:35", B, A, "贷", 20, 140, "SYN-X2")], refs))
    assert state(client, cid) == ((2, "40.00", 0) if scoped else (4, "80.00", 1))


def scoped_gap(client, make_case, payer_reference, payee_reference, payee_day="2026-01-04"):
    """Two ledgers whose balances chain around 100.00 posted on two days between bookends of 1.00, both rows
    of 100.00 writing the very same serial and a declared reference of one scope."""
    from test_core_trace_review_15 import SCOPE
    from test_event_import import csv_rows, transaction
    blank = {"参考号机构": "", "参考号渠道": "", "参考号业务域": "", "跨账簿事件参考号": ""}

    def posting(own, stamp, payer, payee, amount, balance, order, serial, reference=None):
        return transaction(own, **{"交易时间": stamp, "付款账号": payer, "收款账号": payee, "交易金额": amount,
                                   "本笔交易后账面余额": balance, "记账顺序号": order, "交易流水号": serial,
                                   **({**SCOPE, "跨账簿事件参考号": reference} if reference else blank)})
    payer = [posting("SYN-A", "2026-01-01 09:00:00", "SYN-A", "SYN-Z", "1.00", "999.00", "1", "SYN-A-001"),
             posting("SYN-A", "2026-01-03 10:00:00", "SYN-A", "SYN-B", "100.00", "899.00", "2", "SYN-SAME-0001", payer_reference),
             posting("SYN-A", "2026-01-06 09:00:00", "SYN-A", "SYN-Z", "1.00", "898.00", "3", "SYN-A-003")]
    payee = [posting("SYN-B", "2026-01-01 09:00:00", "SYN-Z", "SYN-B", "1.00", "501.00", "1", "SYN-B-001"),
             posting("SYN-B", f"{payee_day} 10:00:00", "SYN-A", "SYN-B", "100.00", "601.00", "2", "SYN-SAME-0001", payee_reference),
             posting("SYN-B", "2026-01-06 09:00:00", "SYN-Z", "SYN-B", "1.00", "602.00", "3", "SYN-B-003")]
    cid = make_case("SYN scoped three days")
    accepted(client, cid, [("payer.csv", csv_rows(payer)), ("payee.csv", csv_rows(payee))], scope_bank=None)
    return state(client, cid)


@pytest.mark.parametrize("payee_day", ["2026-01-03", "2026-01-04"])
def test_differing_scoped_references_keep_a_cross_day_pair_apart(client, make_case, payee_day):
    """Advisor's closing review of ad1c6e3, item 1: one issuer's references PAY-0001 and PAY-0002 are two
    documents, whatever serial both rows write: six records, 204.00, one dot."""
    assert scoped_gap(client, make_case, "PAY-0001", "PAY-0002", payee_day) == (6, "204.00", 1)


def test_the_same_serial_without_references_folds_a_cross_day_pair(client, make_case):
    """Control: no declared reference, the very same serial written once on each side, balances closed:
    one transfer of 100.00 and four bookends, 104.00, no dot."""
    assert scoped_gap(client, make_case, None, None) == (5, "104.00", 0)


@pytest.mark.parametrize("serial,direction", [("SYN-A100", "target"), ("SYN-A999", "source")])
def test_a_date_only_end_spans_its_day_against_other_ledgers(client, make_case, serial, direction):
    """Advisor's closing review of ad1c6e3, item 2: 甲 receives 100.00 on 2 March at 09:00 and pays 100.00
    on 3 March, date only; 乙's ledger has 甲 receive and return 500.00 at 10:00 and 10:05 on 3 March. The
    debit may stand at 23:59: the net-zero pair may lie between, so the step is not proven."""
    a = [row("2041-03-01 08:00:00", A, B, "借", 1, 0, "SYN-P001"), row("09:00:00", A, B, "贷", 100, 100, "SYN-A100"),
         row("2041-03-03", A, B, "借", 100, 0, "SYN-A999")]
    b = [row("2041-03-01 08:00:00", B, A, "贷", 1, 1000, "SYN-R001"),
         row("2041-03-03 10:00:00", B, A, "借", 500, 500, "SYN-B501"), row("2041-03-03 10:05:00", B, A, "贷", 500, 1000, "SYN-B502")]
    cid = make_case("SYN date-only trace end")
    for item in (book("a.csv", a), book("b.csv", b)):
        register(client, cid, item)
    found = trace_step(client, cid, serial, direction)
    assert (found["status"], found["rule"]) == ("pending", "order_unknown")
