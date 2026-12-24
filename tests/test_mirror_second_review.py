"""Counterexamples of the external review's second pass of 2026-12-10 (on 2316cc8), synthetic, through the
ordinary import, same-side, graph and trace entries. Each expected count and amount is worked by hand from
the rows: a pair folds only on evidence the rows give; records whose counterpart the rows leave open count
each and wait with a dot; a trace step another imported ledger can contradict is not proven.
"""
import csv
import io

import pytest

from test_cross_source_support import register
from test_folder_evidence import accepted
from test_same_side_split_edges import _judge_rows, short

HEAD = "交易时间 本方账号 本方户名 对方账号 对方户名 借贷标志 交易金额 余额 币种 交易流水号 交易类型 摘要".split()
A, B, Z = "SYN-A-0001", "SYN-B-0002", "SYN-Z-0009"
NAMES = {A: "合成甲", B: "合成乙", Z: "", "SYN-C-0003": "合成丙"}
DAY = "2041-03-02"


def row(clock, own, peer, sign, amount, balance="", serial="", note="", kind="转账"):
    if len(clock) == 8:
        clock = f"{DAY} {clock}"
    return [clock, own, NAMES[own], peer, NAMES[peer], sign, f"{amount:.2f}", str(balance), "CNY", serial, kind, note]


def book(name, rows, head=HEAD):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(head)
    writer.writerows(rows)
    return name, buffer.getvalue().encode()


def flows(client, cid):
    return client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations", "page_size": 200}).json()["items"]


def state(client, cid):
    """(funds, CNY total, open same-pair groups) as the case shows them, every record on the canvas."""
    client.post("/api/track", json={"case_id": cid, "flow_ids": sorted({int(item["id"]) for item in flows(client, cid)})})
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    totals = {item["currency"]: item["amount"] for item in stats["amount_totals"]}
    return stats["funds"]["count"]["upper"], totals.get("CNY"), len(graph["mirror_pending"])


def peers(client, cid):
    """Each record's serial -> its two-ledger peer's serial (None: not folded)."""
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 200}).json()["items"]
    serial = {item["id"]: item["trade_no"] for item in items}
    return {item["trade_no"]: serial.get(item.get("mirror_peer_id")) for item in items}


def gap_books(payer_note, payee_note, payer_serial="SYN-P-001", payee_serial="SYN-R-002", payee_clock="2041-01-04 10:00:00"):
    """Two ledgers whose balances chain around one transfer of 100.00 posted on two days, between bookend
    rows of 1.00 to a third party (the three-day rule's own setting)."""
    a = [row("2041-01-01 09:00:00", A, Z, "借", 1, 999), row("2041-01-03 10:00:00", A, B, "借", 100, 899, payer_serial, payer_note),
         row("2041-01-06 09:00:00", A, Z, "借", 1, 898)]
    b = [row("2041-01-01 09:00:00", B, Z, "贷", 1, 501), row(payee_clock, B, A, "贷", 100, 601, payee_serial, payee_note),
         row("2041-01-06 09:00:00", B, Z, "贷", 1, 602)]
    return [book("a.csv", a), book("b.csv", b)]


@pytest.mark.parametrize("payer_note,payee_note,payer_serial,payee_serial", [
    # Item 3: the numbers run on past the slash; read up to it they would be one number.
    ("订单号 PAY-2026/0001", "订单号 PAY-2026/0002", "SYN-P-001", "SYN-R-002"),
    # The named serial runs on past the slash: SYN-P-0100/02 is not the payment's SYN-P-0100.
    ("", "付款行交易流水号 SYN-P-0100/02", "SYN-P-0100", "SYN-R-9898"),
    # Item 4: one order paid in two instalments; the ordinals tell the payments apart.
    ("订单号 PAY-204100；本次支付为第1期（共2期）", "订单号 PAY-204100；本次支付为第2期（共2期）", "SYN-P101", "SYN-R102"),
    # Item 5, across days: the original serial the receipt names is the payment's; this time's is not.
    ("", "原付款行交易流水号 SYN-P-0100；本次付款行交易流水号 SYN-P-9999", "SYN-P-0100", "SYN-R-9898"),
    # 原 a few characters before the label (advisor review of c017792).
    ("", "原交易付款行流水号 SYN-P-0100", "SYN-P-0100", "SYN-R-9898"),
    ("", "退款(原)付款行流水号 SYN-P-0100", "SYN-P-0100", "SYN-R-9898"),
    # Ordinals in Chinese digits, or written N期.
    ("订单号 PAY-204100；本次支付为第一期（共二期）", "订单号 PAY-204100；本次支付为第二期（共二期）", "SYN-P101", "SYN-R102"),
    ("订单号 PAY-204100 分1期", "订单号 PAY-204100 分2期", "SYN-P101", "SYN-R102"),
])
def test_a_number_read_short_or_beside_another_is_no_evidence_for_two_days(client, make_case, payer_note, payee_note,
                                                                         payer_serial, payee_serial):
    """Two transfers of 100.00 and four bookends of 1.00: 6, 204.00, one dot."""
    cid = make_case("SYN partial number")
    for name, data in gap_books(payer_note, payee_note, payer_serial, payee_serial):
        register(client, cid, (name, data))
    assert state(client, cid) == (6, "204.00", 1)


@pytest.mark.parametrize("payer_note,payee_note", [
    ("订单号 PAY-2026-0001", "订单号 PAY-2026-0001"),
    # A number read through its joiner is whole: the very same on both sides is one number.
    ("订单号 PAY-2026/0001", "订单号 PAY-2026/0001"),
    ("订单号 4200001234567890|合成商户", "订单号 4200001234567890|合成商户"),
    ("订单号 PAY-20260001/合成商户", "订单号 PAY-20260001/合成商户"),
    # Two numbers of one shape, the very same on both sides.
    ("支付订单号 20410302000001 商户订单号 20410302999999", "支付订单号 20410302000001 商户订单号 20410302999999"),
    ("订单号 PAY-204100；本次支付为第1期（共2期）", "订单号 PAY-204100；本次支付为第1期（共2期）"),
])
def test_whole_matching_summaries_do_not_prove_a_pair_across_two_days(client, make_case, payer_note, payee_note):
    """Even identical order text does not declare the same serial: two observations plus four bookends."""
    cid = make_case("SYN whole number")
    for name, data in gap_books(payer_note, payee_note):
        register(client, cid, (name, data))
    assert state(client, cid) == (6, "204.00", 1)


@pytest.mark.parametrize("payer_serial,payee_serial", [("SYN-abc", "SYN-ABC"), ("12", "12")])
def test_review_reports_balance_proof_when_serials_do_not_prove_the_pair(client, make_case, payer_serial, payee_serial):
    # Both statements close around the only 100.00 transfer. A case-folded match
    # or a short row counter supplies no W2 proof, even when W5 proves this pair.
    cid = make_case("SYN proof in review")
    for item in gap_books("", "", payer_serial, payee_serial, "2041-01-03 10:00:30"):
        register(client, cid, item)
    assert state(client, cid) == (5, "104.00", 0)
    records = [item for item in flows(client, cid) if item["amount"] == "100.00"]
    assert len(records) == 2
    for item in records:
        context = client.get(f"/api/context/{item['id']}", params={"case_id": cid, "review": True}).raise_for_status().json()
        rule = context["review"]["pair"]["two_ledger_rule"]
        assert rule["same_serial"] is False and "依 W5 按时刻序闭合" in rule["statement"]
        [group] = context["mirror_groups"]
        assert group["facts"]["rule"] == "120s" and not group["facts"].get("same_serial")


def cross_books(notes):
    a = [row("2041-03-01 07:00:00", A, Z, "借", 1, 1000), row("08:00:09", A, B, "借", 20, 980, "SYN-P001"),
         row("08:00:35", A, B, "借", 20, 960, "SYN-P002"), row("2041-03-04 07:00:00", A, Z, "借", 1, 959)]
    b = [row("2041-03-01 07:00:00", B, Z, "贷", 2, 100), row("08:00:10", B, A, "贷", 20, 120, "SYN-R001", notes[0]),
         row("08:00:36", B, A, "贷", 20, 140, "SYN-R002", notes[1]), row("2041-03-04 07:00:00", B, Z, "贷", 2, 142)]
    return [book("a.csv", a), book("b.csv", b)]


def test_the_serial_a_receipt_names_for_this_time_pairs_not_the_original(client, make_case):
    """Item 5: each receipt names the original payment and, for this time, the other one. Since v20 the
    summaries are no positive evidence and the coded receipts' notes, unlike the payments' empty ones, are
    no proof of one transfer (text gate): four records of 20.00 and four bookends: 8, 86.00, one dot."""
    cid = make_case("SYN original and this time")
    for item in cross_books(["原付款行交易流水号 SYN-P001；本次付款行交易流水号 SYN-P002",
                             "原付款行交易流水号 SYN-P002；本次付款行交易流水号 SYN-P001"]):
        register(client, cid, item)
    assert state(client, cid) == (8, "86.00", 1)


def test_a_receipt_naming_two_payments_pairs_with_neither_by_its_numbers(client, make_case):
    """Item 5: a receipt naming both payments' serials says nothing of which one it is: its candidates wait."""
    cid = make_case("SYN two named serials")
    for item in cross_books(["付款行交易流水号 SYN-P001；付款行交易流水号 SYN-P002", ""]):
        register(client, cid, item)
    found = peers(client, cid)
    assert found["SYN-R001"] is None
    count, total, dots = state(client, cid)
    assert dots >= 1 and total in {"66.00", "86.00"}


def referenced_book(name, rows, reference_by_serial):
    head = [*HEAD, "参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号"]
    return book(name, [entry + (["SYN-BANK", "SYN-CLEAR", "SYN-PAY", reference_by_serial[entry[9]]]
                                if entry[9] in reference_by_serial else [""] * 4) for entry in rows], head)


@pytest.mark.parametrize("scoped", [False, True])
def test_a_date_only_payment_writing_a_receipts_serial_keeps_that_receipt_from_another_payment(client, make_case, scoped):
    """A date-only debit competes even with a receipt one second from a different debit."""
    cid = make_case("SYN serial of a date-only payment")
    refs = {"SYN-P002": "SYN-SETTLED-042"} if scoped else {}
    register(client, cid, referenced_book("a.csv", [row("08:00:09", A, B, "借", 20, 980, "SYN-P001"),
                                                    row(DAY, A, B, "借", 20, 960, "SYN-P002")], refs))
    register(client, cid, referenced_book("b.csv", [row("08:00:10", B, A, "贷", 20, 120, "SYN-P002"),
                                                    row("08:00:36", B, A, "贷", 20, 140, "SYN-R998")], refs))
    if not scoped:
        assert state(client, cid) == (4, "80.00", 1)
        assert not any(peers(client, cid).values())
        return
    found = peers(client, cid)
    assert found["SYN-P001"] is found["SYN-R998"] is None and found["SYN-P002"] == "SYN-P002"
    assert state(client, cid) == (3, "60.00", 1)


@pytest.mark.parametrize("kind", ["转账冲正", "转账"])
def test_a_date_only_record_of_the_day_before_competes_in_a_window_past_midnight(client, make_case, kind):
    """Item 8: a receipt (or reversal) written 2 March only may stand at 23:59:55, 15 seconds before the
    00:00:10 payment: nothing folds, 3 records of 20.00, one dot."""
    cid = make_case(f"SYN midnight {kind}")
    register(client, cid, book("a.csv", [row("2041-03-03 00:00:10", A, B, "借", 20, 100, "SYN-P100")]))
    register(client, cid, book("b.csv", [row("2041-03-03 00:00:15", B, A, "贷", 20, 120, "SYN-R100"),
                                         row(DAY, B, A, "贷", 20, 140, "SYN-R101", kind=kind)]))
    assert state(client, cid) == (3, "60.00", 1)


@pytest.mark.parametrize("scoped", [False, True])
def test_a_date_only_record_of_the_day_before_is_outside_a_later_window(client, make_case, scoped):
    """After 00:02:05 the previous day's reversal cannot veto a proven pair."""
    cid = make_case("SYN midnight outside")
    refs = {"SYN-P100": "SYN-SETTLED-145"} if scoped else {}
    register(client, cid, referenced_book("a.csv", [row("2041-03-03 00:02:05", A, B, "借", 20, 100, "SYN-P100")], refs))
    register(client, cid, referenced_book("b.csv", [row("2041-03-03 00:02:10", B, A, "贷", 20, 120, "SYN-P100"),
                                                    row(DAY, B, A, "贷", 20, 140, "SYN-R101", kind="转账冲正")], refs))
    assert state(client, cid) == ((2, "40.00", 0) if scoped else (3, "60.00", 1))


JHEAD = [*HEAD, "支付唯一编号"]


def joint_books(dense=0, split=False, payee_clock=DAY):
    """Item 6 (and, with ``dense`` more transfers, item 2): a folder ledger and two single ledgers. The
    folder's second payment row and payer.csv's first are one payment (judged so through the same-side
    entry); three orders of 20.00 each have one counterpart; eight bookends of 1+2+3+4 twice: 20.00."""
    def tx(clock, own, peer, sign, order, ident, serial=""):
        return row(clock, own, peer, sign, 20, serial=serial, note=f"订单号 {order}") + [ident]

    def cover(base):
        return [row(f"2041-03-0{4 if after else 1} 07:00:00", own, Z, "借" if own == A else "贷", base + index, "") + [""]
                for index, own in enumerate((A, B)) for after in (False, True)]
    ledger = [tx("10:00:00", A, B, "借", "PAY-0100", "SYN-1-23"), tx("10:00:08", B, A, "贷", "PAY-0102", "SYN-ER-1102"),
              tx(DAY, A, B, "借", "PAY-0102", "SYN-EP-1102"), *cover(1)]
    payer = [tx("10:00:00", A, B, "借", "PAY-0100", "SYN123"), tx("10:00:19", A, B, "借", "PAY-0101", "SYN-AP-1101")]
    payee = [tx("10:00:20", B, A, "贷", "PAY-0101", "SYN-AR-1101"), tx(payee_clock, B, A, "贷", "PAY-0100", "SYN-AR-1100")]
    for index in range(dense):
        order = f"PAY-{8000 + index}"
        clock = f"10:00:{index + 21:02d}"
        payer.append(tx(clock, A, B, "借", order + ("/01" if split and index == 0 else ""), f"SYN-HP-{8000 + index}",
                        f"SYN-H-P{8000 + index}"))
        payee.append(tx(clock, B, A, "贷", order + ("/02" if split and index == 0 else ""), f"SYN-HR-{8000 + index}",
                        f"SYN-H-R{8000 + index}"))
    for item in cover(3):
        (payer if item[1] == A else payee).append(item)
    return book("ledger.csv", ledger, JHEAD), book("payer.csv", payer, JHEAD), book("payee.csv", payee, JHEAD)


def joint_case(client, make_case, name, books):
    cid = make_case(name)
    ledger, payer, payee = books
    accepted(client, cid, [ledger], scope_bank=None)
    register(client, cid, payer)
    register(client, cid, payee)
    state(client, cid)
    _judge_rows(client, cid, {"ledger.csv#2", "payer.csv#2"})
    return cid


@pytest.mark.parametrize("numbers,dots", [(short, 2), (tuple, 1)], ids=["short", "full"])
@pytest.mark.parametrize("payee_clock", [DAY, "10:00:25"])
def test_a_judged_payment_across_two_relations_pairs_each_order_once(client, make_case, payee_clock, numbers, dots):
    """Item 6: three orders, each with one counterpart, on two relations linked by the judged payment (with
    a date-only row on one relation only, or on both). Since v20 a window holding a payment judged one
    across relations waits whole (no rule folds a joint component): 15 rows less the judged copy, nothing
    folded: 14 transfers, 140.00, a dot on each relation. Full numbers are one account in every file:
    one relation, one dot, the same 14 (an order number in a summary folds nothing without a balance)."""
    books = [numbers(item) for item in joint_books(payee_clock=payee_clock)]
    cid = joint_case(client, make_case, f"SYN joint {payee_clock} {dots}", books)
    assert state(client, cid) == (14, "140.00", dots)


def test_a_judged_payment_across_two_relations_does_not_bypass_the_day_limit(client, make_case):
    """Item 2: 31 more transfers on payer.csv and payee.csv make 66 rows of one relation's day, left to the
    same-day rule with the joint window: the whole day waits. The first new pair's orders differ past the
    slash (PAY-8000/01, PAY-8000/02), so the two never fold as one. 77 rows less the judged copy, nothing
    folded: 76 records, 20 x 68 + 20.00 bookends = 1,380.00, with a dot on each relation."""
    cid = joint_case(client, make_case, "SYN joint dense", [short(item) for item in joint_books(dense=31, split=True)])
    assert state(client, cid) == (76, "1380.00", 2)
    found = peers(client, cid)
    assert found["SYN-H-P8000"] is None


def trace_step(client, cid, serial, direction):
    [anchor] = [item["id"] for item in flows(client, cid) if item["trade_no"] == serial]
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor)], "direction": direction, "x": 5})
    assert response.status_code == 200, response.text
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"}).json()
    [found] = [item for item in review["review"]["trace_steps"] if item["direction"] == direction]
    return found


def trace_books(other=True):
    """甲's ledger: 100.00 in at 09:00, 100.00 out at 11:00, balances closed. 乙's ledger also writes a
    payment of 500.00 to 甲 at 10:00 and one of 500.00 back from 甲 at 10:05, net zero to 甲's balance:
    甲 may have spent the 100.00 in part of those 500.00, so none of it need reach the 11:00 debit."""
    a = [row("2041-03-01 08:00:00", A, B, "借", 1, 0, "SYN-P001"), row("09:00:00", A, B, "贷", 100, 100, "SYN-A100"),
         row("11:00:00", A, B, "借", 100, 0, "SYN-A999")]
    b = [row("2041-03-01 08:00:00", B, A, "贷", 1, 1000, "SYN-R001")]
    if other:
        b += [row("10:00:00", B, A, "借", 500, 500, "SYN-B501"), row("10:05:00", B, A, "贷", 500, 1000, "SYN-B502")]
    return [book("a.csv", a), book("b.csv", b)]


@pytest.mark.parametrize("serial,direction", [("SYN-A100", "target"), ("SYN-A999", "source")])
def test_another_ledgers_records_between_leave_the_trace_step_unproven(client, make_case, serial, direction):
    """Item 1: the step is not proven, scored or drawn while 乙's ledger shows 甲's money moving between."""
    cid = make_case(f"SYN unseen between {direction}")
    for item in trace_books():
        register(client, cid, item)
    found = trace_step(client, cid, serial, direction)
    assert found["status"] == "pending" and not found.get("proof")


@pytest.mark.parametrize("serial,direction", [("SYN-A100", "target"), ("SYN-A999", "source")])
def test_without_other_records_between_the_balance_proves_the_step(client, make_case, serial, direction):
    """Control: only the 1.00 pair outside the window: the balances prove the 100.00 step."""
    cid = make_case(f"SYN nothing between {direction}")
    for item in trace_books(other=False):
        register(client, cid, item)
    found = trace_step(client, cid, serial, direction)
    assert found["status"] == "proven" and found["proof"]["score"] == 100


@pytest.mark.parametrize("other,direction", [
    (row("2041-03-04 10:00:00", B, A, "贷", 100, "", "SYN-B100"), "target"),
    (row("2041-03-01 20:00:00", B, A, "借", 100, "", "SYN-B100"), "target"),
    (row("2041-03-04 10:00:00", B, A, "贷", 100, "", "SYN-B100"), "source"),
    (row("2041-03-01 20:00:00", B, A, "借", 100, "", "SYN-B100"), "source"),
])
def test_another_ledgers_equal_amount_outside_the_interval_leaves_a_match_unproven(client, make_case, other, direction):
    """Advisor review of c017792: 甲's ledger has no balances; 乙's ledger writes a transfer of 100.00 with 甲
    after the debit (before the next inflow) or before the inflow: in 甲's ledger it would be a second equal
    amount or a reverse competitor, so the match is not unique."""
    cid = make_case(f"SYN equal elsewhere {direction} {other[0]}")
    register(client, cid, book("a.csv", [row("2041-02-20 08:00:00", A, Z, "借", 1), row("09:00:00", A, B, "贷", 100, "", "SYN-A100"),
                                         row("11:00:00", A, B, "借", 100, "", "SYN-A999"),
                                         row("2041-03-06 09:00:00", A, Z, "贷", 7)]))
    register(client, cid, book("b.csv", [row("2041-02-20 08:00:00", B, Z, "借", 3), other]))
    found = trace_step(client, cid, "SYN-A100" if direction == "target" else "SYN-A999", direction)
    assert found["status"] == "pending" and not found.get("proof")


@pytest.mark.parametrize("direction", ["target", "source"])
def test_without_another_ledgers_equal_amount_the_match_holds(client, make_case, direction):
    """Control: 乙's ledger writes only a transfer of 3.00 with a third party: the 95 match stands."""
    cid = make_case(f"SYN equal nowhere {direction}")
    register(client, cid, book("a.csv", [row("2041-02-20 08:00:00", A, Z, "借", 1), row("09:00:00", A, B, "贷", 100, "", "SYN-A100"),
                                         row("11:00:00", A, B, "借", 100, "", "SYN-A999"),
                                         row("2041-03-06 09:00:00", A, Z, "贷", 7)]))
    register(client, cid, book("b.csv", [row("2041-02-20 08:00:00", B, Z, "借", 3)]))
    found = trace_step(client, cid, "SYN-A100" if direction == "target" else "SYN-A999", direction)
    assert found["status"] == "proven" and found["proof"]["score"] == 95


def run_books(others):
    """甲: 100.00 in at 09:00, out 60.00 and 40.00 right after (a run), out 25.00 the next day, an inflow on
    3-06; no balances. 乙's ledger writes ``others`` (甲 → 乙)."""
    a = [row("2041-02-20 08:00:00", A, Z, "借", 1), row("09:00:00", A, B, "贷", 100, "", "SYN-A100"),
         row("10:00:00", A, B, "借", 60, "", "SYN-A060"), row("10:30:00", A, B, "借", 40, "", "SYN-A040"),
         row("2041-03-03 10:00:00", A, Z, "借", 25, "", "SYN-A025"), row("2041-03-06 09:00:00", A, Z, "贷", 7)]
    b = [row("2041-02-20 08:00:00", B, Z, "借", 3), *others]
    return [book("a.csv", a), book("b.csv", b)]


@pytest.mark.parametrize("others,proven", [
    # In 甲's ledger, 75.00 after the 25.00 would be another run of 100.00 (advisor review of 11ffce8).
    ([row("2041-03-03 13:00:00", B, A, "贷", 75, "", "SYN-B075")], False),
    ([row("2041-03-03 13:00:00", B, A, "贷", 30, "", "SYN-B030"), row("2041-03-03 14:00:00", B, A, "贷", 70, "", "SYN-B070")], False),
    # Controls: nothing else; or the record after the window's far end (the 3-06 inflow).
    ([], True),
    ([row("2041-03-07 13:00:00", B, A, "贷", 75, "", "SYN-B075")], True),
])
def test_another_ledgers_record_in_the_window_leaves_a_run_unproven(client, make_case, others, proven):
    cid = make_case(f"SYN run elsewhere {len(others)} {proven}")
    for item in run_books(others):
        register(client, cid, item)
    found = trace_step(client, cid, "SYN-A100", "target")
    assert (found["status"], found["rule"]) == (("proven", "exact_sum") if proven else ("pending", "order_unknown"))


@pytest.mark.parametrize("payer_note,payee_note", [
    ("订单号 PAY-0001 第三方支付 第1期", "订单号 PAY-0001 第1期"),
    ("合成第一医院 订单号 PAY-0001 第2期", "订单号 PAY-0001 第2期"),
    ("订单号 PAY-0001 共 2 期", "订单号 PAY-0001"),
])
def test_words_after_di_are_no_ordinals(client, make_case, payer_note, payee_note):
    """第三方, 第一医院 and 共 2 期 name no instalment, but since v20 two coded summaries that differ in any
    character are no proof of one transfer (text gate): two records of 20.00, one dot."""
    cid = make_case("SYN no ordinal")
    register(client, cid, book("a.csv", [row("10:00:00", A, B, "借", 20, "", "SYN-P1", payer_note)]))
    register(client, cid, book("b.csv", [row("10:00:05", B, A, "贷", 20, "", "SYN-R1", payee_note)]))
    assert state(client, cid) == (2, "40.00", 1)


@pytest.mark.parametrize("missing", [False, True])
def test_a_payment_among_many_of_one_second_folds_only_where_the_ledger_is_whole(client, make_case, missing):
    """The payer posts the 100.00 and eight payments to a third party in one second; its receipt is 30 seconds later."""
    balance, day = 1000, "2041-01-03 10:00:00"
    a = [row("2041-01-01 09:00:00", A, Z, "借", 1, balance)]
    for amount in (1, 2, 3, 4, 100, 5, 6, 7, 8):
        balance -= amount
        a.append(row(day, A, B if amount == 100 else Z, "借", amount, balance))
    a.append(row("2041-01-06 09:00:00", A, Z, "借", 9, balance - 9))
    if missing:
        a.pop(3)
    cid = make_case("SYN payments of one second")
    for item in (book("a.csv", a), gap_books("", "", payee_clock="2041-01-03 10:00:30")[1]):
        register(client, cid, item)
    records = [item for item in flows(client, cid) if item["amount"] == "100.00"]
    assert len(records) == 2
    funds, _, dots = state(client, cid)
    assert (funds, dots) == ((13, 1) if missing else (13, 0))
