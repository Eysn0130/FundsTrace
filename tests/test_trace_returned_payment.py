"""A payment the bank sent back is not where the money went: the trace goes on from the return.

Synthetic. Both rows stay and count. The return's text only says which payment came back, never an amount."""
import pytest

from test_proven_destinations import A, B, C, D, E, NAMES, imported, rows_by, trace

HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,币种,交易流水号,摘要,余额"
SENT, OTHER = "202509078691705804", "202509078691705999"


def book(*rows):
    return ("\n".join([HEADER, *(",".join((clock if " " in clock else f"2026-05-25 {clock}", A, NAMES[A], party, NAMES.get(party, ""), way, amount, "CNY", number, text, balance))
                                 for clock, party, way, amount, number, text, balance in rows)]) + "\n").encode()


START = ("08:00:00", E, "进", "3.00", "202509070000000001", "转账", "3.00"), ("08:30:00", E, "出", "3.00", "202509070000000002", "转账", "0.00")
CAME = ("09:00:00", B, "进", "100.00", "202509070000000003", "投资款", "100.00")
PAID = ("10:00:00", C, "出", "100.00", SENT, "转账", "0.00")
END = ("13:00:00", E, "进", "5.00", "202509070000000009", "转账", "5.00")


def back(text, party=C, amount="100.00", balance="100.00"):
    return "11:00:00", party, "进", amount, "202509070000000005", text, balance


def on(amount="100.00", balance="0.00", clock="12:00:00"):
    return clock, D, "出", amount, "202509070000000006", "", balance


def step(client, make_case, *rows):
    cid = make_case("SYN returned")
    imported(client, cid, book(*rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    found = rows_by(client, cid)
    return cid, found, trace(client, cid, found[B, A, "100.00"])


def test_the_trace_goes_on_from_a_return_that_names_the_payment(client, make_case):
    cid, found, detail = step(client, make_case, *START, CAME, PAID, back("退汇 原流水" + SENT), on(), END)
    assert detail["decision"]["status"] == "proven"
    assert detail["picked_ids"] == [found[A, D, "100.00"]]
    from app import db
    assert db.q_raw("select count(*) n from effective_flows where case_id=?", [cid])[0]["n"] == 7


@pytest.mark.parametrize("sent_back", [
    back("退汇"),                                                       # it fits, and names no payment
    back("退汇 原流水" + SENT, party=E),                                # another party sends it
    back("退汇 原流水" + SENT, amount="60.00", balance="60.00"),        # a part comes back
], ids=["no_number", "another_party", "a_part"])
def test_a_return_that_does_not_settle_it_is_asked_about(client, make_case, sent_back):
    left = sent_back[-1]
    _, found, detail = step(client, make_case, *START, CAME, PAID, sent_back, on(left), END)
    assert detail["decision"] == {"status": "pending", "rule": "payment_returned"} and detail["picked_ids"] == []


@pytest.mark.parametrize("text", ["退汇 原流水" + OTHER, "转账", "原流水" + SENT + "7 退汇"], ids=["another_number", "no_return", "longer_number"])
def test_a_receipt_that_speaks_of_no_such_return_changes_nothing(client, make_case, text):
    _, found, detail = step(client, make_case, *START, CAME, PAID, back(text), on(), END)
    assert detail["decision"] == {"status": "proven", "rule": "exact_amount"} and detail["picked_ids"] == [found[A, C, "100.00"]]


def test_money_that_came_back_and_stayed_goes_nowhere(client, make_case):
    _, found, detail = step(client, make_case, *START, CAME, PAID, back("退汇 原流水" + SENT), ("12:00:00", E, "进", "7.00", "202509070000000007", "转账", "107.00"))
    assert detail["picked_ids"] == [] and detail["decision"]["status"] != "proven"


def test_a_payment_imported_later_past_the_return_is_followed(client, make_case):
    from test_trace_refresh import settled
    from test_proven_destinations import graph
    cid = make_case("SYN returned then on")
    # Sent back two days later: a round printed twice within half a day may be one, and is given no order (ledger_sequences).
    imported(client, cid, book(*START, CAME, PAID, ("2026-05-27 11:00:00", *back("退汇 原流水" + SENT)[1:])), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    imported(client, cid, book(on(clock="2026-05-27 12:00:00"), ("2026-05-27 13:00:00", *END[1:])), "b.csv")
    settled(client, cid)
    found = rows_by(client, cid)
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), int(found[A, D, "100.00"])}
