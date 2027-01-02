"""Synthetic bank returns are booked movements. They can contradict a proposed destination."""
from decimal import Decimal

import pytest

from app import account_identity
from test_proven_destinations import A, B, C, D, E, NAMES, graph, imported, trace
from test_trace_review import review

SENT = "202509078691705804"
HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,币种,交易流水号,摘要,余额"


def posting(clock, peer, way, amount, balance, memo="转账", *, number=None, currency="CNY"):
    stamp = f"2026-05-25 {clock}:00" if " " not in clock else clock
    number = number or "20250907" + "".join(char for char in stamp if char.isdigit())[-10:]
    return stamp, A, NAMES[A], peer, NAMES[peer], way, amount, currency, number, memo, balance


START = (posting("07:00", E, "进", "3.00", "3.00"), posting("08:00", E, "出", "3.00", "0.00"),
         posting("09:00", B, "进", "100.00", "100.00", "投资款"))
SENT_OUT = posting("10:00", C, "出", "100.00", "0.00", number=SENT)
END = posting("13:00", E, "进", "5.00", "5.00")


def register(client, cid, rows, name="ledger.csv", *, cents=False):
    heading = HEAD
    if cents:
        heading = HEAD.replace("交易金额", "交易金额(分)")
        rows = [(*row[:6], str(int(Decimal(row[6]) * 100)), *row[7:]) for row in rows]
    data = ("\n".join([heading, *(",".join(row) for row in rows)]) + "\n").encode()
    result = imported(client, cid, data, name)["result"]
    assert account_identity.wait_idle(30)
    return result["batch_id"]


def ledger(client, cid, rows):
    """Every movement, including both halves of a return, with the direction printed on its row."""
    base = f"/api/v1/cases/{cid}"
    items = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
    expected, totals = [], {}
    for stamp, own, _, peer, _, way, amount, currency, number, memo, balance in rows:
        payer, payee = (own, peer) if way == "出" else (peer, own)
        expected.append((stamp, payer, payee, amount, currency, number, memo, balance))
        totals[currency] = totals.get(currency, Decimal(0)) + Decimal(amount)
    assert sorted((row["trade_time"], row["raw_payer_account"], row["raw_payee_account"], row["amount"],
                   row["currency"], row["trade_no"], row["summary"], row["balance"]) for row in items) == sorted(expected)
    stats = client.get(base + "/stats").raise_for_status().json()
    assert sorted((row["currency"], row["amount"]) for row in stats["amount_totals"]) == sorted(
        (currency, f"{amount:.2f}") for currency, amount in totals.items())
    return {row["trade_time"]: row["id"] for row in items}


def mark(client, cid):
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()


def check_canvas(client, cid, anchor, picked=(), reason=None):
    view = graph(client, cid)
    assert not view["trace_stale"]
    assert set(view["tracked_ids"]) == {int(anchor), *map(int, picked)}
    assert view["trace_pending"] == (
        [{"anchor_id": anchor, "direction": "target", "reason": reason}] if reason else [])
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    if reason:
        assert (step["status"], step["rule"]) == ("pending", reason)
        assert "proof" not in step and step["answer"]["open"]
    else:
        assert step["status"] == "proven" and step["row_ids"] == list(picked)
        assert step["proof"]["grade"] == "balance_proven"


def test_late_return_follows_its_own_batch_even_past_the_next_credit(client, database, make_case):
    from test_cross_source_support import cold_reopen
    from test_trace_refresh import settled

    cid = make_case("SYN later return")
    rows = (*START, SENT_OUT, END)
    register(client, cid, rows)
    mark(client, cid)
    ids = ledger(client, cid, rows)
    anchor, paid = ids[START[-1][0]], ids[SENT_OUT[0]]
    assert trace(client, cid, anchor, x=1)["picked_ids"] == [paid]
    check_canvas(client, cid, anchor, [paid])
    back = posting("2026-06-08 11:00:00", C, "进", "100.00", "105.00", "退汇 原交易流水号：" + SENT)
    batch = register(client, cid, [back], "return.csv")
    settled(client, cid)
    check_canvas(client, cid, anchor, reason="payment_returned")
    cold_reopen(database)
    assert ledger(client, cid, [*rows, back])[SENT_OUT[0]] == paid
    check_canvas(client, cid, anchor, reason="payment_returned")

    package = client.get(f"/api/cases/{cid}/export").raise_for_status().content
    restored = client.post("/api/cases/import", files={"file": ("returns.fundcase", package)}).raise_for_status().json()["case_id"]
    settled(client, restored)
    new = ledger(client, restored, [*rows, back])
    check_canvas(client, restored, new[START[-1][0]], reason="payment_returned")

    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert account_identity.wait_idle(30)
    settled(client, cid)
    assert ledger(client, cid, rows) == ids
    check_canvas(client, cid, anchor, [paid])
    check_canvas(client, restored, new[START[-1][0]], reason="payment_returned")
    register(client, cid, [back], "readded.csv")
    settled(client, cid)
    assert ledger(client, cid, [*rows, back])[SENT_OUT[0]] == paid
    check_canvas(client, cid, anchor, reason="payment_returned")


@pytest.mark.parametrize("peer,amount,memo", [
    (C, "100.00", "退汇 原流水" + SENT),
    (C, "60.00", "退汇 原流水" + SENT),
    (E, "100.00", "退汇 原流水" + SENT),
    (C, "100.00", "退汇"),
    (E, "60.00", "退汇 原流水" + SENT + "7；原流水" + SENT),
], ids=["whole", "partial", "other-party", "unnumbered", "competing-references"])
def test_return_contradicts_a_destination(client, make_case, peer, amount, memo):
    back = posting("11:00", peer, "进", amount, amount, memo)
    onward = posting("12:00", D, "出", amount, "0.00")
    rows = (*START, SENT_OUT, back, onward, END)
    cid = make_case("SYN bank return")
    register(client, cid, rows)
    mark(client, cid)
    ids = ledger(client, cid, rows)
    anchor = ids[START[-1][0]]
    detail = trace(client, cid, anchor)
    assert detail["picked_ids"] == [], detail
    assert detail["decision"] == {"status": "pending", "rule": "payment_returned"}
    check_canvas(client, cid, anchor, reason="payment_returned")
    if peer == C and amount == "100.00" and SENT in memo:
        # Two independent steps. The payment really was funded, and a new credit funded the later payment.
        assert trace(client, cid, ids[back[0]], x=1)["picked_ids"] == [ids[onward[0]]]
        assert trace(client, cid, ids[SENT_OUT[0]], direction="source")["picked_ids"] == [anchor]
        assert graph(client, cid)["trace_pending"] == [{"anchor_id": anchor, "direction": "target",
                                                        "reason": "payment_returned"}]


def test_unrelated_receipts_leave_a_funded_destination_intact(client, make_case):
    rows = (posting("07:00", C, "进", "3.00", "3.00", "退汇 原流水" + SENT), *START[1:], SENT_OUT,
            posting("11:00", C, "进", "100.00", "100.00", "原流水" + SENT + "7 退汇"),
            posting("12:00", C, "进", "100.00", "200.00", "未退汇 原流水" + SENT),
            posting("13:00", C, "进", "100.00", "300.00", "转账"),
            posting("14:00", C, "进", "100.00", "100.00", "退汇 原流水" + SENT, currency="USD"),
            posting("15:00", C, "出", "100.00", "200.00", "退汇 原流水" + SENT),
            posting("16:00", C, "进", "100.00", "300.00", "退汇失败 原流水" + SENT),
            posting("17:00", C, "进", "100.00", "400.00", "退汇手续费 原流水" + SENT),
            posting("18:00", C, "进", "100.00", "500.00", "退税"))
    cid = make_case("SYN separate receipts")
    register(client, cid, rows)
    mark(client, cid)
    ids = ledger(client, cid, rows)
    anchor, paid = ids[START[-1][0]], ids[SENT_OUT[0]]
    assert trace(client, cid, anchor)["picked_ids"] == [paid]
    check_canvas(client, cid, anchor, [paid])


@pytest.mark.parametrize("memo", ["转账", "退货"], ids=["ordinary", "returned"])
def test_balance_route_cannot_redraw_a_returned_partial_spend(client, make_case, memo):
    spend = posting("10:00", C, "出", "60.00", "40.00", number=SENT)
    rows = (*START, spend, posting("11:00", C, "进", "60.00", "100.00", memo),
            posting("13:00", E, "进", "5.00", "105.00"))
    cid = make_case("SYN share")
    register(client, cid, rows)
    mark(client, cid)
    ids = ledger(client, cid, rows)
    anchor = ids[START[-1][0]]
    detail = trace(client, cid, anchor, x=1)
    if memo == "转账":
        assert detail["decision"] == {"status": "proven", "rule": "verified_balance_route"}
        check_canvas(client, cid, anchor, [ids[spend[0]]])
    else:
        assert detail["picked_ids"] == []
        check_canvas(client, cid, anchor, reason="payment_returned")


def test_withdrawal_with_a_shared_credit_stays_open_until_new_evidence(client, database, make_case):
    from test_cross_source_support import cold_reopen, supports
    from test_trace_refresh import settled

    cid = make_case("SYN shared credit")
    register(client, cid, START, "short.csv")
    longer = (*START, SENT_OUT, END)
    batch = register(client, cid, longer, "long.csv")
    mark(client, cid)
    ids = ledger(client, cid, longer)
    anchor, paid = ids[START[-1][0]], ids[SENT_OUT[0]]
    assert supports(client, cid, anchor) == 2
    assert trace(client, cid, anchor)["picked_ids"] == [paid]
    check_canvas(client, cid, anchor, [paid])

    def withdraw(number):
        client.delete(f"/api/batches/{number}", params={"case_id": cid}).raise_for_status()
        assert account_identity.wait_idle(30)
        settled(client, cid)

    def withdrawn():
        assert ledger(client, cid, START)[START[-1][0]] == anchor
        assert supports(client, cid, anchor) == 1
        check_canvas(client, cid, anchor, reason="destination_withdrawn")

    withdraw(batch)
    withdrawn()
    cold_reopen(database)
    withdrawn()
    assert trace(client, cid, anchor)["decision"] == {"status": "pending", "rule": "destination_withdrawn"}
    extra = register(client, cid, [posting("14:00", E, "进", "1.00", "1.00", currency="USD")], "other.csv")
    withdraw(extra)
    withdrawn()

    again = register(client, cid, longer, "back.csv")
    settled(client, cid)
    restored = ledger(client, cid, longer)
    assert restored[START[-1][0]] == anchor and supports(client, cid, anchor) == 2
    check_canvas(client, cid, anchor, [restored[SENT_OUT[0]]])
    withdraw(again)
    withdrawn()

    # Same amount and time, different original number and payee. Derive from this support alone.
    new_spend = posting("10:00", D, "出", "100.00", "0.00")
    replacement = (*START, new_spend, END)
    register(client, cid, replacement, "different.csv")
    settled(client, cid)
    new = ledger(client, cid, replacement)
    assert new[START[-1][0]] == anchor
    check_canvas(client, cid, anchor, [new[new_spend[0]]])


@pytest.mark.parametrize("returned", [False, True])
def test_one_return_disputes_the_whole_run_in_cents(client, make_case, returned):
    # Original amount column is in cents, the balance column is in yuan.
    first = posting("10:00", C, "出", "30.05", "69.95", number=SENT)
    second = posting("10:20", D, "出", "69.95", "0.00")
    memo = "退汇 原流水" + SENT if returned else "转账"
    rows = (*START, first, second, posting("11:00", C, "进", "30.05", "30.05", memo),
            posting("12:00", E, "进", "5.00", "35.05"))
    cid = make_case("SYN run with mixed units")
    register(client, cid, rows, cents=True)
    mark(client, cid)
    ids = ledger(client, cid, rows)
    anchor = ids[START[-1][0]]
    detail = trace(client, cid, anchor, x=1)
    if returned:
        assert detail["picked_ids"] == []
        check_canvas(client, cid, anchor, reason="payment_returned")
    else:
        assert detail["decision"] == {"status": "proven", "rule": "exact_sum"}
        check_canvas(client, cid, anchor, [ids[first[0]], ids[second[0]]])


def test_negative_opening_does_not_prove_the_remainder(client, make_case):
    rows = (posting("07:00", E, "进", "10.00", "10.00"), posting("08:00", E, "出", "40.00", "-30.00"),
            posting("09:00", B, "进", "100.00", "70.00"), posting("10:00", C, "出", "70.00", "0.00"), END)
    cid = make_case("SYN overdraft")
    register(client, cid, rows, cents=True)
    mark(client, cid)
    ids = ledger(client, cid, rows)
    anchor = ids[rows[2][0]]
    assert trace(client, cid, anchor)["picked_ids"] == []
    check_canvas(client, cid, anchor, reason="no_exact_amount")


def test_a_real_mixed_share_still_has_its_bounds(client, make_case):
    rows = (START[0], posting("09:00", B, "进", "100.00", "103.00"),
            posting("10:00", C, "出", "60.00", "43.00", number=SENT),
            posting("11:00", C, "进", "60.00", "103.00", "退货"), posting("13:00", E, "进", "5.00", "108.00"))
    cid = make_case("SYN bounded payment")
    register(client, cid, rows)
    mark(client, cid)
    ids = ledger(client, cid, rows)
    anchor = ids[rows[1][0]]
    detail = trace(client, cid, anchor)
    assert detail["picked_ids"] == [] and detail["reason"] == "range"
    view = graph(client, cid)
    assert view["tracked_ids"] == [int(anchor)] and view["trace_pending"] == []
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["route_result"] == "range" and step["row_ids"] == [ids[rows[2][0]]]
    [part] = step["proof"]["allocations"]
    assert (part["source_row"], part["lower"], part["upper"]) == (4, "57.00", "60.00")
