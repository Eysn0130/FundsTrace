"""Rows that write only their day are read in the printed order, unless the balances printed beside them contradict it.

Synthetic: the payments are listed above the receipt they were paid from."""
import pytest

from test_proven_destinations import A, B, C, D, E, HEADER, NAMES, graph, imported, rows_by, trace


def book(*rows):
    return ("\n".join([HEADER.replace("交易时间", "交易日期") + ",余额", *(",".join((day, A, NAMES[A], party, NAMES.get(party, ""), way, amount, "CNY", "转账", balance))
                                                              for day, party, way, amount, balance in rows)]) + "\n").encode()


BEFORE = ("2026-05-20", E, "进", "3.00", "3.00")
CAME = ("2026-05-25", B, "进", "100.00", "103.00")
AFTER = ("2026-05-29", E, "进", "5.00", "5.00")


def traced(client, make_case, *rows):
    cid = make_case("SYN printed upside down")
    imported(client, cid, book(*rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    return cid, anchor, trace(client, cid, anchor)


OUT = ("2026-05-25", C, "出", "40.00", "63.00"), ("2026-05-25", D, "出", "63.00", "0.00")


def test_payments_printed_above_their_receipt_are_placed_after_it_by_the_balances(client, make_case):
    from test_trace_retained_balance import _step
    cid, anchor, detail = traced(client, make_case, BEFORE, *OUT, CAME, AFTER)
    assert detail["decision"] == {"status": "pending", "rule": "no_exact_amount"} and graph(client, cid)["trace_pending"] == []
    # 3.00 was there before: at least the rest of each payment is the receipt's.
    shares = [(share["lower"], share["upper"]) for share in _step(client, cid, anchor)["proof"]["allocations"]]
    assert shares == [("37.00", "40.00"), ("60.00", "63.00")]


def test_a_print_that_runs_on_upside_down_is_asked_about_where_nothing_follows(client, make_case):
    """Out 40 to 60, out 60 to 0, in 100 to 100 runs on as printed, but 0 was there before. With nothing after the day
    a lost receipt would look the same, so the balances place nothing. What must not be said is that nothing left."""
    empty = ("2026-05-20", E, "进", "3.00", "3.00"), ("2026-05-21", E, "出", "3.00", "0.00")
    _, _, detail = traced(client, make_case, *empty, ("2026-05-25", C, "出", "40.00", "60.00"), ("2026-05-25", D, "出", "60.00", "0.00"),
                          ("2026-05-25", B, "进", "100.00", "100.00"))
    assert detail["decision"] == {"status": "pending", "rule": "order_unknown"}


def test_a_payment_printed_above_a_receipt_that_the_balances_put_after_it_is_no_destination(client, make_case):
    """Printed and paid before the money came: the balances agree with the print, and nothing leaves afterwards."""
    cid, anchor, detail = traced(client, make_case, BEFORE, ("2026-05-25", C, "出", "2.00", "1.00"),
                                 ("2026-05-25", B, "进", "100.00", "101.00"))
    assert detail["decision"]["status"] == "none" and graph(client, cid)["trace_pending"] == []
