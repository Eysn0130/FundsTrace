"""Same-pair rule counterexamples of the external review of 2026-12-10 (items 3 to 6), synthetic, through
the ordinary import entries. Each expected count and amount is worked by hand from the rows: a pair the
original rows evidence folds; records whose counterpart the rows leave open count each and wait with a dot.
"""
import csv
import io

import pytest

from test_cross_source_support import register
from test_folder_evidence import accepted
from test_same_side_split_edges import _judge_rows, short

HEAD = "交易时间 本方账号 本方户名 对方账号 对方户名 借贷标志 交易金额 余额 交易流水号 交易类型 摘要".split()
JHEAD = "交易时间 本方账号 本方户名 对方账号 对方户名 借贷标志 交易金额 支付唯一编号".split()
A, B, C = "SYN-A-0001", "SYN-B-0002", "SYN-C-0003"
DAY = "2041-03-02"


def line(clock, side, tail, amount="20.00", other=B):
    if " " not in clock and ":" in clock:
        clock = f"{DAY} {clock}"
    if side == "P":
        return [clock, A, "合成甲", other, "合成乙", "借", amount, *tail]
    return [clock, other, "合成乙", A, "合成甲", "贷", amount, *tail]


def book(name, head, rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(head)
    writer.writerows(rows)
    return name, buffer.getvalue().encode()


def track(client, cid):
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations", "page_size": 200}).json()["items"]
    client.post("/api/track", json={"case_id": cid, "flow_ids": sorted({int(item["id"]) for item in items})})


def state(client, cid):
    """(funds, CNY total, open same-pair groups) as the case shows them, every record on the canvas."""
    track(client, cid)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    totals = {item["currency"]: item["amount"] for item in stats["amount_totals"]}
    return stats["funds"]["count"]["upper"], totals.get("CNY"), len(graph["mirror_pending"])


def by_serial(client, cid):
    return {row["trade_no"]: row for row in client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]}


def test_a_date_only_payment_naming_a_receipts_order_takes_part_in_its_window(client, make_case):
    """Item 3: the date-only payment and the 08:00:10 receipt write PAY-0001; the 08:00:45 receipt names
    the 08:00:09 payment's serial. Neither summary proves a pair: four observations of 20.00 and four coverage rows (1+1+2+2)."""
    cid = make_case("SYN date-only order")
    register(client, cid, book("payer.csv", HEAD, [
        line("2041-03-01 08:00:00", "P", ["101.00", "SYN-LEFT1", "转账", ""], "1.00", C),
        line("08:00:09", "P", ["81.00", "SYN-P2", "转账", ""]),
        line(DAY, "P", ["61.00", "SYN-P1", "转账", "订单号 PAY-0001"]),
        line("2041-03-03 08:00:00", "P", ["60.00", "SYN-RIGHT1", "转账", ""], "1.00", C)]))
    register(client, cid, book("payee.csv", HEAD, [
        line("2041-03-01 08:00:00", "R", ["100.00", "SYN-START", "转账", ""], "2.00"),
        line("08:00:10", "R", ["120.00", "SYN-B1", "转账", "订单号 PAY-0001"]),
        line("08:00:45", "R", ["140.00", "SYN-B2", "转账", "订单号 PAY-0002；付款行交易流水号 SYN-P2"]),
        line("2041-03-03 08:00:00", "R", ["142.00", "SYN-END", "转账", ""], "2.00")]))
    assert state(client, cid) == (8, "86.00", 1)
    rows = by_serial(client, cid)
    assert all(rows[key]["mirror_peer_id"] is None for key in ("SYN-P1", "SYN-P2", "SYN-B1", "SYN-B2"))


@pytest.mark.parametrize("numbers,dots", [(short, 2), (tuple, 1)], ids=["short", "full"])
@pytest.mark.parametrize("stamp", ["10:00:40", DAY])
def test_a_judged_payment_against_two_receipts_on_its_two_relations_waits(client, make_case, stamp, numbers, dots):
    """Items 3 and 4: one payment, judged one across the folder ledger and payer.csv, and two candidate
    receipts on its two relations (one written with its date only): 3 records of 100.00 counted each, both
    relations with a dot. Full numbers are one account in every file: one relation, one dot, the same
    three records."""
    cid = make_case(f"SYN joint {stamp} {dots}")
    _two_receipts(client, cid, numbers, stamp, "转账")
    track(client, cid)
    _judge_rows(client, cid, {"ledger.csv#2", "payer.csv#2"})
    assert state(client, cid) == (3, "300.00", dots)


@pytest.mark.parametrize("numbers", [short, tuple], ids=["short", "full"])
def test_a_receipt_a_reversal_of_another_file_takes_back_is_no_candidate(client, make_case, numbers):
    """The second receipt is marked a reversal: it takes back the first, though that stands in another file, as
    it does in one file. Neither is counted or drawn; the payment's two records are left, and no relation."""
    cid = make_case("SYN joint reversal")
    _two_receipts(client, cid, numbers, "10:00:40", "转账冲正")
    assert state(client, cid) == (2, "200.00", 0)


def _two_receipts(client, cid, numbers, stamp, kind):
    head = [*JHEAD, "交易类型"]
    accepted(client, cid, [numbers(book("ledger.csv", head, [line("10:00:00", "P", ["SYN-1-23", "转账"], "100.00"),
                                                             line("10:00:10", "R", ["SYN-R2", "转账"], "100.00")]))],
             scope_bank=None)
    register(client, cid, numbers(book("payer.csv", head, [line("10:00:00", "P", ["SYN123", "转账"], "100.00")])))
    register(client, cid, numbers(book("payee.csv", head, [line(stamp, "R", ["SYN-R1", kind], "100.00")])))


@pytest.mark.parametrize("stamp,expected", [("08:00:49", (3, "60.00", 1)), (DAY, (3, "60.00", 1))])
def test_a_date_only_reversal_competes_in_the_window_of_its_day(client, make_case, stamp, expected):
    """Item 4: a reversal stated with its date only may lie in the 120-second window: nothing folds."""
    cid = make_case(f"SYN reversal {stamp}")
    register(client, cid, book("a.csv", HEAD, [line("08:00:09", "P", ["100.00", "SYN-A1", "转账", ""])]))
    register(client, cid, book("b.csv", HEAD, [line("08:00:39", "R", ["120.00", "SYN-A1", "转账", ""]),
                                               line(stamp, "R", ["140.00", "SYN-B2", "转账冲正", ""])]))
    assert state(client, cid) == expected


def test_a_window_withheld_for_unequal_counts_is_not_folded_three_days_on(client, make_case):
    """Item 5: one payment against two receipts in one 120-second window waits; the three-day rule, which
    would see the first receipt as its only candidate once the second names another order (and the first
    names the payment's own order, so the three-day number requirement holds), folds nothing:
    3 records of 20.00 and four coverage rows (1+2+3+4), one dot."""
    cid = make_case("SYN unequal then three-day")
    register(client, cid, book("a.csv", HEAD, [
        line("2041-03-01 08:00:00", "P", ["100.00", "SYN-A0", "转账", ""], "1.00", C),
        line("08:00:09", "P", ["80.00", "SYN-A1", "转账", "订单号 PAY-0001"]),
        line("2041-03-03 08:00:00", "P", ["78.00", "SYN-A3", "转账", ""], "2.00", C)]))
    register(client, cid, book("b.csv", HEAD, [
        line("2041-03-01 08:00:00", "R", ["100.00", "SYN-B0", "转账", ""], "3.00"),
        line("08:00:10", "R", ["120.00", "SYN-B1", "转账", "订单号 PAY-0001"]),
        line("08:00:20", "R", ["140.00", "SYN-B2", "转账", "订单号 PAY-0002"]),
        line("2041-03-03 08:00:00", "R", ["144.00", "SYN-B3", "转账", ""], "4.00")]))
    assert state(client, cid) == (7, "70.00", 1)


def test_a_receipt_naming_the_payer_banks_serial_proves_no_pair(client, make_case):
    """Item 6: each receipt names the other payment's serial: they cross, and a canvas of one payment and
    one receipt of different transfers shows both (2 records, 40.00), not one. v20: a summary naming
    another record's serial on the other side is no proof of any pairing: all four wait."""
    cid = make_case("SYN named payer serial")
    payer = register(client, cid, book("a.csv", HEAD, [line("08:00:09", "P", ["100.00", "SYN-P001", "转账", ""]),
                                                       line("08:00:35", "P", ["80.00", "SYN-P002", "转账", ""])]))
    payee = register(client, cid, book("b.csv", HEAD, [
        line("08:00:10", "R", ["120.00", "SYN-R001", "转账", "付款行交易流水号 SYN-P002"]),
        line("08:00:36", "R", ["140.00", "SYN-R002", "转账", "付款行交易流水号 SYN-P001"])]))
    assert state(client, cid) == (4, "80.00", 1)
    chosen = [payer["rows"][2]["flow_id"], payee["rows"][2]["flow_id"]]
    canvas = client.post("/api/canvases/from-flows", json={"case_id": cid, "name": "SYN partial",
                                                           "flow_ids": list(map(int, chosen)), "snapshot": {}}).json()
    graph = client.get("/api/graph", params={"case_id": cid, "canvas_id": canvas["canvas_id"]}).json()
    assert graph["transaction_count"] == 2
    [edge] = graph["edges"]
    assert edge["amount_totals"] == [{"currency": "CNY", "amount": "40.00"}]


@pytest.mark.parametrize("stamp", ["2041-03-03", "2041-03-02 08:05:00"])
@pytest.mark.parametrize("scoped", [False, True])
def test_a_reversal_outside_the_window_does_not_hold_back_a_fold(client, make_case, stamp, scoped):
    """The reversal cannot veto an independently proved pair or corroborate a local number."""
    cid = make_case(f"SYN reversal outside {stamp}")
    head = HEAD + (["参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号"] if scoped else [])
    ref = ["SYN-BANK", "SYN-CLEAR", "SYN-PAY", "SYN-ORDER-571"] if scoped else []
    register(client, cid, book("a.csv", head, [line("08:00:09", "P", ["100.00", "SYN-A1", "转账", ""]) + ref]))
    register(client, cid, book("b.csv", head, [line("08:00:39", "R", ["120.00", "SYN-A1", "转账", ""]) + ref,
                                               line(stamp, "R", ["140.00", "SYN-B2", "转账冲正", ""]) + [""] * len(ref)]))
    assert state(client, cid) == ((2, "40.00", 0) if scoped else (3, "60.00", 1))


def test_a_named_serial_no_record_writes_is_no_evidence(client, make_case):
    """Item 6's control: the receipts name payer serials neither payment writes: timing alone leaves both pairs open."""
    cid = make_case("SYN named serial unknown")
    register(client, cid, book("a.csv", HEAD, [line("08:00:09", "P", ["100.00", "SYN-P001", "转账", ""]),
                                               line("08:00:35", "P", ["80.00", "SYN-P002", "转账", ""])]))
    register(client, cid, book("b.csv", HEAD, [
        line("08:00:10", "R", ["120.00", "SYN-R001", "转账", "付款行交易流水号 SYN-Q902"]),
        line("08:00:36", "R", ["140.00", "SYN-R002", "转账", "付款行交易流水号 SYN-Q901"])]))
    assert state(client, cid) == (4, "80.00", 1)
    rows = by_serial(client, cid)
    assert all(rows[key]["mirror_peer_id"] is None for key in ("SYN-P001", "SYN-P002", "SYN-R001", "SYN-R002"))


def test_a_payment_naming_the_payee_banks_serial_proves_no_pair(client, make_case):
    """Item 6, the other direction: each payment names the payee bank's serial of the later receipt. v20: no
    pairing is proven by a summary: all four wait."""
    cid = make_case("SYN named payee serial")
    register(client, cid, book("a.csv", HEAD, [
        line("08:00:09", "P", ["100.00", "SYN-P001", "转账", "收款行交易流水号 SYN-R002"]),
        line("08:00:35", "P", ["80.00", "SYN-P002", "转账", "收款行交易流水号 SYN-R001"])]))
    register(client, cid, book("b.csv", HEAD, [line("08:00:10", "R", ["120.00", "SYN-R001", "转账", ""]),
                                               line("08:00:36", "R", ["140.00", "SYN-R002", "转账", ""])]))
    assert state(client, cid) == (4, "80.00", 1)
