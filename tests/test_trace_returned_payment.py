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
    cid = make_case(f"SYN returned {len(rows)} {rows[-2]}")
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


BANK = "6222000099990009"


@pytest.mark.parametrize("sent_back", [
    # A number the account knows no other payment by speaks against nothing (ruling of 2026-12-30).
    back("退汇 原流水" + OTHER), back("原流水" + SENT + "7 退汇"),
    back("退汇", party=""), back("退汇", party=BANK), back("退汇 20260525"), back("退汇 2026-05-25 10:00:00"), back("退汇 账号" + C),
    back("退汇 业务编号8801234567"), back("退还款项"), back("户名账号不符"), back("转账失败入账"), back("转账失败入账", party=BANK),
    back("户名账号不符", party=""), back("退款", party=BANK), back("退款", party="")],
    ids=["unknown_number", "longer_number", "no_sender", "the_bank", "date", "date_and_time", "its_account", "batch", "given_back",
         "name_differs", "failed", "failed_from_the_bank", "name_differs_no_sender", "refund_through_another",
         "refund_no_sender"])
def test_whatever_may_be_the_return_is_asked_about(client, make_case, sent_back):
    _, _, detail = step(client, make_case, *START, CAME, PAID, sent_back, on(), END)
    assert detail["decision"] == {"status": "pending", "rule": "payment_returned"} and detail["picked_ids"] == []


@pytest.mark.parametrize("word", ["冲正", "撤销", "抹账"])
def test_a_written_reversal_takes_the_payment_away_and_the_trace_goes_past_it(client, make_case, word):
    cid, found, detail = step(client, make_case, *START, CAME, PAID, back(word, party=BANK), on(), END)
    from app import db
    counted = {str(row["id"]) for row in db.q_raw("select id from effective_flows where case_id=?", [cid])}
    assert found[A, C, "100.00"] not in counted and len(counted) == 5 and detail["picked_ids"] == [found[A, D, "100.00"]]


# E was paid 100.00 the day before, by a number of its own: what E sends back, or what names that number, is that payment's.
EARLIER = (("2026-05-24 08:00:00", D, "进", "100.00", "202509070000000021", "转账", "100.00"),
           ("2026-05-24 09:00:00", E, "出", "100.00", OTHER, "转账", "0.00"))


@pytest.mark.parametrize("earlier, received", [
    ((), back("转账")), (EARLIER, back("退汇 原流水" + OTHER, party=E)), (EARLIER, back("退汇 原流水" + OTHER)), (EARLIER, back("退款", party=E)),
    ((), back("上笔转账失败 补款", amount="90.00", balance="90.00")), ((), back("户名不符 补款", party=E, amount="110.00", balance="110.00")),
    ((), back("货款", party=E))],
    ids=["no_return", "another_payments_number", "another_payments_number_same_party", "the_other_party_was_paid", "failed_another_sum",
         "differs_another_sum", "another_party_no_word"])
def test_a_receipt_that_speaks_of_no_such_return_changes_nothing(client, make_case, earlier, received):
    left = received[-1]
    _, found, detail = step(client, make_case, *earlier, *START, CAME, PAID, received, on(left), END)
    assert detail["decision"] == {"status": "proven", "rule": "exact_amount"} and detail["picked_ids"] == [found[A, C, "100.00"]]


@pytest.mark.parametrize("text", ["退汇", "转账失败入账", "户名账号不符"])
def test_a_return_before_the_payment_is_none_of_it(client, make_case, text):
    before = ("08:45:00", C, "进", "100.00", "202509070000000005", text, "100.00"), ("08:50:00", E, "出", "100.00", "202509070000000008", "转账", "0.00")
    _, found, detail = step(client, make_case, *START, *before, CAME, PAID, END)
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


def test_a_return_that_only_may_fit_does_not_hide_what_the_balances_prove(client, make_case):
    """Older money lay there too: a range, no line. The payment left the account whatever came back later."""
    from test_proven_destinations import graph
    from test_trace_retained_balance import _step
    cid, found, detail = step(client, make_case, START[0], ("09:00:00", B, "进", "100.00", "202509070000000003", "投资款", "103.00"),
                              ("10:00:00", C, "出", "60.00", SENT, "转账", "43.00"), back("退货", amount="60.00", balance="103.00"), END[:-1] + ("108.00",))
    assert detail["picked_ids"] == [] and graph(client, cid)["trace_pending"] == []
    shown = _step(client, cid, found[B, A, "100.00"])
    assert [(share["lower"], share["upper"]) for share in shown["proof"]["allocations"]] == [("57.00", "60.00")]
    assert "可能是退回" in shown["proof"]["sentence"]


@pytest.mark.parametrize("rows", [
    # Another party sends as much back.
    [("10:00:00", C, "出", "60.00", SENT, "转账", "43.00"), back("退货", party=D, amount="60.00", balance="103.00"), END[:-1] + ("108.00",)],
    # It may as well belong to the other payment of that amount.
    [("10:00:00", C, "出", "60.00", SENT, "转账", "43.00"), ("10:30:00", E, "进", "60.00", "202509070000000007", "转账", "103.00"),
     ("10:40:00", C, "出", "60.00", OTHER, "转账", "43.00"), back("退货", amount="60.00", balance="103.00"), END[:-1] + ("108.00",)],
], ids=["another_party", "two_payments"])
def test_the_range_says_nothing_of_a_return_that_fits_no_single_payment(client, make_case, rows):
    from test_trace_retained_balance import _step
    cid, found, _ = step(client, make_case, START[0], ("09:00:00", B, "进", "100.00", "202509070000000003", "投资款", "103.00"), *rows)
    shown = _step(client, cid, found[B, A, "100.00"])
    assert [(share["lower"], share["upper"]) for share in shown["proof"]["allocations"]] == [("57.00", "60.00")]
    assert "退回" not in shown["proof"]["sentence"]


def test_money_that_came_back_is_a_new_receipt_and_not_the_old_one_still_there(client, make_case):
    from test_trace_retained_balance import _step
    cid, found, _ = step(client, make_case, *START, CAME, ("09:30:00", E, "进", "0.21", "202509070000000007", "转账", "100.21"),
                         ("10:00:00", C, "出", "100.00", SENT, "转账", "0.21"), back("退货", balance="100.21"), on("100.21"), END)
    shown = _step(client, cid, found[B, A, "100.00"])
    assert shown["rule"] == "retained_until"
    assert [(share["lower"], share["upper"]) for share in shown["proof"]["allocations"]] == [("99.79", "100.00"), ("0.00", "0.21")]
    assert "可能是退回" in shown["proof"]["sentence"]


def test_no_line_is_drawn_by_the_balances_to_a_payment_that_may_have_come_back(client, make_case):
    """The part paid is wholly the receipt's, which would draw it."""
    rows = [*START, CAME, ("10:00:00", C, "出", "60.00", SENT, "转账", "40.00")]
    _, _, drawn = step(client, make_case, *rows, back("转账", amount="60.00"), END[:-1] + ("105.00",))
    assert len(drawn["picked_ids"]) == 1
    _, _, asked = step(client, make_case, *rows, back("退货", amount="60.00"), END[:-1] + ("105.00",))
    assert asked["picked_ids"] == [] and asked["decision"]["status"] == "pending"
