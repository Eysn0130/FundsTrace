"""A payment the bank may have sent back is not drawn as where the money went, whoever sends it back and however it says so.

Synthetic. Both rows stay and count. The return's text only says that a payment came back, never an amount."""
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
    back("户名账号不符", party=""), back("退款", party=BANK), back("退款", party=""), back("汇出退回", party=""), back("未知原因退票", party=BANK),
    back("退汇 " + SENT, party=E, amount="60.00", balance="60.00"),
    back("退 汇"), back("Returned payment"), back("交易未成功 资金返回"), back("收款账户已销户")],
    ids=["unknown_number", "longer_number", "no_sender", "the_bank", "date", "date_and_time", "its_account", "batch", "given_back",
         "name_differs", "failed", "failed_from_the_bank", "name_differs_no_sender", "refund_through_another",
         "refund_no_sender", "sent_out_and_back", "returned_note", "a_part_by_its_bare_number",
         "set_apart", "in_english", "money_back", "account_closed"])
def test_whatever_may_be_the_return_is_asked_about(client, make_case, sent_back):
    cid, _, detail = step(client, make_case, *START, CAME, PAID, sent_back, on(sent_back[-1]), END)
    assert len(rows_by(client, cid)) >= 6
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
    ((), back("货款", party=E)), ((), back("未退汇")), ((), back("退汇手续费", party="")),
    ((), back("Not returned")), ((), back("NON-REFUNDABLE deposit")), ((), back("Tax refund")), ((), back("Refund fee", party=""))],
    ids=["no_return", "another_payments_number", "another_payments_number_same_party", "the_other_party_was_paid", "failed_another_sum",
         "differs_another_sum", "another_party_no_word", "denied", "a_charge",
         "denied_in_english", "non_refundable", "tax", "a_charge_in_english"])
def test_a_receipt_that_speaks_of_no_such_return_changes_nothing(client, make_case, earlier, received):
    left = received[-1]
    _, found, detail = step(client, make_case, *earlier, *START, CAME, PAID, received, on(left), END)
    assert detail["decision"] == {"status": "proven", "rule": "exact_amount"} and detail["picked_ids"] == [found[A, C, "100.00"]]


@pytest.mark.parametrize("text", ["退汇", "转账失败入账", "户名账号不符"])
def test_a_return_before_the_payment_is_none_of_it(client, make_case, text):
    before = ("08:45:00", C, "进", "100.00", "202509070000000005", text, "100.00"), ("08:50:00", E, "出", "100.00", "202509070000000008", "转账", "0.00")
    _, found, detail = step(client, make_case, *START, *before, CAME, PAID, END)
    assert detail["decision"] == {"status": "proven", "rule": "exact_amount"} and detail["picked_ids"] == [found[A, C, "100.00"]]


def test_no_line_is_drawn_by_the_balances_to_a_payment_that_may_have_come_back(client, make_case):
    """The part paid is wholly the receipt's, which would draw it."""
    rows = [*START, CAME, ("10:00:00", C, "出", "60.00", SENT, "转账", "40.00")]
    _, _, drawn = step(client, make_case, *rows, back("转账", amount="60.00"), END[:-1] + ("105.00",))
    assert len(drawn["picked_ids"]) == 1
    _, _, asked = step(client, make_case, *rows, back("退货", amount="60.00"), END[:-1] + ("105.00",))
    assert asked["picked_ids"] == [] and asked["decision"]["status"] == "pending"


def shown(client, cid, picked):
    """The canvas as its refreshes leave it: the step's drawn rows, or the one question."""
    from test_proven_destinations import graph
    from test_trace_refresh import settled
    settled(client, cid)
    found = rows_by(client, cid)
    anchor, view = found[B, A, "100.00"], graph(client, cid)
    assert set(view["tracked_ids"]) == {int(anchor), *([int(found[A, C, "100.00"])] if picked else [])}
    assert [row["reason"] for row in view["trace_pending"]] == ([] if picked else ["payment_returned"])


@pytest.mark.parametrize("sent_back", [back("退汇", party=""), back("退汇", party=BANK), back("退汇 原流水" + OTHER)],
                         ids=["no_sender", "the_bank", "unknown_number"])
@pytest.mark.parametrize("order", [(0, 1), (1, 0)], ids=["payment_first", "return_first"])
def test_the_files_may_come_in_either_order(client, make_case, sent_back, order):
    files = book(*START, CAME, PAID, ("2026-05-28 13:00:00", *END[1:])), book(("2026-05-27 11:00:00", *sent_back[1:]))
    cid = make_case("SYN returned in two files")
    for place in order:
        imported(client, cid, files[place], f"{place}.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    found = rows_by(client, cid)
    assert trace(client, cid, found[B, A, "100.00"])["decision"] == {"status": "pending", "rule": "payment_returned"}
    shown(client, cid, False)


@pytest.mark.parametrize("sent_back", [back("退汇 原流水" + OTHER, party=""), back("退款", party=E)], ids=["its_number", "its_party"])
def test_the_payment_that_explains_a_return_may_come_later_and_go_again(client, make_case, sent_back):
    """It lies before the traced receipt, outside what that step reads."""
    from app import account_identity
    cid = make_case("SYN explained later")
    imported(client, cid, book(*START, CAME, PAID, sent_back, on(), END), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    trace(client, cid, rows_by(client, cid)[B, A, "100.00"])
    shown(client, cid, False)
    batch = imported(client, cid, book(*EARLIER), "b.csv")["result"]["batch_id"]
    shown(client, cid, True)
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert account_identity.wait_idle(30)
    shown(client, cid, False)
