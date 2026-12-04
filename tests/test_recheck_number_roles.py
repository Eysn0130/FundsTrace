"""F47 (coordinator ruling 2026-12-04): the roles of issued numbers.

Every issued-number heading has one of three roles: the record's own number
(退款单号, 资金流水单号, 交易订单号 ...), a parent number (原订单号 ...) or a
related number (业务单号, 业务凭证号, 原交易号 ...). A generic "交易单号"
takes the role of the column of its row stating the same number. Ruling D3's
"one number, one payment" and the multiset of two files compare the row's
numbers of its own role; a shared parent number never makes two rows one.
A row whose related number is another row's own number, with both ends,
direction, currency and amount equal and the times at most 120 seconds
apart, is a second observation of that payment: counted once. A partial
match is counted apart and left to the user (the small yellow dot). A fee
is a payment of its own.

All rows are synthetic: SYN- accounts, numbers of zeros and small digits.
"""
from decimal import Decimal

import pytest

from test_identity_dedup_p0 import _commit, _flows, _send, _sources, _table
from test_mirror_pending_groups import export_import
from test_recheck_carriers import _paid
from test_same_side_pending import _decide, _upload

MERCHANT, CUSTOMER, PLATFORM = "SYN-MERCHANT", "SYN-CUSTOMER", "SYN-PLATFORM"
WHEN = "2032-04-03 14:22:10"
ORDER = "00000000000000000701"
REFUNDS = ("00000000000000000711", "00000000000000000712")
REQUESTS = ("SYN-REQ-0001", "SYN-REQ-0002")
FUNDS = ("00000000000000000721", "00000000000000000722")

# A business refund list: the generic 交易单号 states the original order
# (the minimal counterexample ①) or the refund number (R-state).
REFUND_HEAD = ["本方账号", "对方账号", "收付标志", "交易金额", "交易时间", "币种",
               "交易单号", "微信退款单号", "商户退款单号", "微信订单号"]
# A fund list: its own number, and the refund it settles as related numbers.
FUND_HEAD = ["本方账号", "对方账号", "收付标志", "交易金额", "交易时间", "币种",
             "交易单号", "资金流水单号", "业务凭证号", "微信支付业务单号", "业务名称"]


def _refund(index, trade=ORDER, amount="12.34", when=WHEN):
    return [MERCHANT, CUSTOMER, "支出", amount, when, "CNY", trade, REFUNDS[index], REQUESTS[index], ORDER]


def _fund(index, trade=None, amount="12.34", when=WHEN, payee=CUSTOMER, refund=None, request=None):
    trade = FUNDS[index] if trade is None else trade
    return [MERCHANT, payee, "支出", amount, when, "CNY", trade, FUNDS[index],
            REQUESTS[index] if request is None else request, REFUNDS[index] if refund is None else refund, "退款"]


def _csv(head, *rows):
    return _table([head, *rows], "csv")


def _amounts(client, case_id):
    """(stats CNY total, funds upper bound, observations): what /stats and the observation list state."""
    stats = client.get(f"/api/v1/cases/{case_id}/stats").json()
    observed = client.get(f"/api/v1/cases/{case_id}/flows", params={"granularity": "observations"}).json()
    [funds] = [item for item in stats["funds"]["totals"] if item["currency"] == "CNY"]
    return ([(item["currency"], item["amount"]) for item in stats["amount_totals"]], funds["upper"], observed["total"])


def _trade_numbers(client, case_id):
    return sorted(item["trade_no"] or "" for item in _flows(client, case_id))


# Minimal counterexample ①, split over two files: two refunds of 12.34 of one
# order share the original order number in 交易单号; their refund numbers
# differ. On 7ed1b2a the second file was a duplicate: 1 payment, 12.34.
@pytest.mark.parametrize("first", [0, 1], ids=["r1-first", "r2-first"])
def test_two_refunds_of_one_order_in_two_files_are_two_payments(client, make_case, first):
    case_id = make_case(f"Synthetic F47 split {first}")
    for index in (first, 1 - first):
        _, receipt = _upload(client, case_id, f"SYN-R{index + 1}.csv", _csv(REFUND_HEAD, _refund(index)))
        assert (receipt["ok"], receipt["rows_dup"]) == (1, 0)
    assert _paid(client, case_id) == (2, "24.68", [])
    assert _amounts(client, case_id) == ([("CNY", "24.68")], "24.68", 2)
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == (2, "24.68", [])


# The same two rows in one file: on 7ed1b2a both rows were held
# (conflicting_field, not automatic): 0 payments.
def test_two_refunds_of_one_order_in_one_file_are_two_payments_without_review(client, make_case):
    case_id = make_case("Synthetic F47 same file")
    view = _send(client, case_id, "SYN-R.csv", _csv(REFUND_HEAD, _refund(0), _refund(1)))
    assert view["automatic"] is True
    assert (view["stats"]["accepted"], view["stats"]["currency_totals"]) == (2, {"CNY": "24.68"})
    receipt = _commit(client, case_id, view)
    assert (receipt["ok"], receipt["rows_dup"]) == (2, 0)
    assert _paid(client, case_id) == (2, "24.68", [])
    # Regression guard: the same file again is a duplicate row for row.
    _, again = _upload(client, case_id, "SYN-R.csv", _csv(REFUND_HEAD, _refund(0), _refund(1)))
    assert (again["ok"], again["rows_dup"]) == (0, 2)
    assert _paid(client, case_id) == (2, "24.68", [])


# Rule 3: only a parent number shared (the generic 交易单号 states the
# original order, as 原订单号 does), no number of the rows' own: two physical
# rows of one file are two payments without a dot. On 7ed1b2a: one payment.
PARENT_HEAD = ["本方账号", "对方账号", "收付标志", "交易金额", "交易时间", "币种", "交易单号", "原订单号"]


def test_rows_sharing_only_a_parent_number_are_two_payments_without_a_dot(client, make_case):
    case_id = make_case("Synthetic F47 parent only")
    row = [MERCHANT, CUSTOMER, "支出", "12.34", WHEN, "CNY", ORDER, ORDER]
    _, receipt = _upload(client, case_id, "SYN-P.csv", _csv(PARENT_HEAD, row, row))
    assert (receipt["ok"], receipt["rows_dup"]) == (2, 0)
    assert _paid(client, case_id) == (2, "24.68", [])


# Regression guard (D3): two rows of one file with the same own numbers and
# the same content are one payment; the file again adds nothing.
def test_two_rows_of_one_refund_number_and_equal_content_are_one_payment(client, make_case):
    case_id = make_case("Synthetic F47 one refund twice")
    blob = _csv(REFUND_HEAD, _refund(0), _refund(0))
    _, receipt = _upload(client, case_id, "SYN-R.csv", blob)
    assert (receipt["ok"], receipt["rows_dup"]) == (1, 1)
    _, again = _upload(client, case_id, "SYN-R.csv", blob)
    assert (again["ok"], again["rows_dup"]) == (0, 2)
    assert _paid(client, case_id) == (1, "12.34", [])


def _business():
    return _csv([*REFUND_HEAD, "退款状态"], [*_refund(0, trade=REFUNDS[0]), "SUCCESS"],
                [*_refund(1, trade=REFUNDS[1]), "SUCCESS"])


def _funds(*rows):
    return _csv(FUND_HEAD, *rows)


# R-state-both: the business refund list and the fund list of one merchant
# record the same two refunds. Each fund row names the refund it settles
# (微信支付业务单号, 业务凭证号): four observations of two payments. On
# 7ed1b2a: 4 payments, 49.36.
@pytest.mark.parametrize("business_first", [True, False], ids=["business-first", "funds-first"])
def test_a_business_list_and_a_fund_list_of_the_same_refunds_count_each_refund_once(client, make_case, business_first):
    case_id = make_case(f"Synthetic F47 R-state-both {business_first}")
    files = [("SYN-BIZ.csv", _business()), ("SYN-FUND.csv", _funds(_fund(0), _fund(1)))]
    for name, blob in files if business_first else files[::-1]:
        _, receipt = _upload(client, case_id, name, blob)
        assert (receipt["ok"], receipt["rows_dup"]) == (2, 0)
    assert _paid(client, case_id) == (2, "24.68", [])
    assert _amounts(client, case_id) == ([("CNY", "24.68")], "24.68", 4)
    # Every original row stays reachable from its own observation.
    rows = sorted((source["filename"], source["member_row"]) for item in _flows(client, case_id)
                  for source in _sources(client, case_id, item["id"]))
    assert rows == [("SYN-BIZ.csv", 2), ("SYN-BIZ.csv", 3), ("SYN-FUND.csv", 2), ("SYN-FUND.csv", 3)]
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == (2, "24.68", [])
    assert _amounts(client, restored) == ([("CNY", "24.68")], "24.68", 4)


# R-fundsplit-parent: two fund lists whose 交易单号 states the original order
# and whose own fund numbers differ: two payments, no dot.
def test_fund_rows_sharing_only_the_order_number_stay_two_payments(client, make_case):
    case_id = make_case("Synthetic F47 R-fundsplit-parent")
    for index in (0, 1):
        _, receipt = _upload(client, case_id, f"SYN-F{index + 1}.csv", _funds(_fund(index, trade=ORDER)))
        assert (receipt["ok"], receipt["rows_dup"]) == (1, 0)
    assert _paid(client, case_id) == (2, "24.68", [])


# An Alipay personal bill: 交易订单号 is the record's own number and its
# transaction number; leading zeros are kept (AL-ID). On 7ed1b2a trade_no was
# empty on both rows.
ALIPAY_HEAD = ["交易时间", "交易分类", "交易对方", "对方账号", "商品说明", "收/支", "金额", "收/付款方式",
               "交易状态", "交易订单号", "商家订单号", "备注", "本方账号"]
ALIPAY_NUMBERS = (("00000000000000000011", "AL-SYN-11"), ("00000000000000000019", "AL-SYN-19"))


def _alipay(index):
    order, merchant = ALIPAY_NUMBERS[index]
    return ["2032-01-15 10:01:00", "日用百货", "虚构商店", "SYN-SHOP", "虚构商品", "支出", "35.54", "余额",
            "交易成功", order, merchant, "", "SYN-OWN"]


def test_two_alipay_orders_of_one_file_are_two_payments(client, make_case):
    case_id = make_case("Synthetic F47 AL-ID count")
    _, receipt = _upload(client, case_id, "SYN-AL.csv", _csv(ALIPAY_HEAD, _alipay(0), _alipay(1)))
    assert (receipt["ok"], receipt["rows_dup"]) == (2, 0)
    assert _paid(client, case_id) == (2, "71.08", [])


# Mapping 交易订单号 to the transaction number is a heading synonym of the
# table parser (checklist F21); it changes which facts the same bytes give,
# so it needs a table profile of its own and a decision on files already
# imported without it. Left to the coordinator; the expectation stands.
@pytest.mark.xfail(strict=True, reason="F21: 交易订单号 is not yet a transaction-number heading of the table parser")
def test_an_alipay_order_number_is_the_transaction_number_with_its_leading_zeros(client, make_case):
    case_id = make_case("Synthetic F47 AL-ID")
    view = _send(client, case_id, "SYN-AL.csv", _csv(ALIPAY_HEAD, _alipay(0), _alipay(1)))
    assert view["mapping"].get("trade_no") == "交易订单号"
    _commit(client, case_id, view)
    assert _trade_numbers(client, case_id) == [ALIPAY_NUMBERS[0][0], ALIPAY_NUMBERS[1][0]]
    assert _paid(client, case_id) == (2, "71.08", [])


# AL-CROSS: two files, one row each, every mapped field equal; their order
# numbers differ: two payments of 35.54, never one (F7 multiset on whole rows).
@pytest.mark.parametrize("first", [0, 1], ids=["a-first", "b-first"])
def test_two_alipay_rows_of_different_order_numbers_in_two_files_are_two_payments(client, make_case, first):
    case_id = make_case(f"Synthetic F47 AL-CROSS {first}")
    for index in (first, 1 - first):
        _, receipt = _upload(client, case_id, f"SYN-AL{index}.csv", _csv(ALIPAY_HEAD, _alipay(index)))
        assert (receipt["ok"], receipt["rows_dup"]) == (1, 0)
    assert _paid(client, case_id) == (2, "71.08", [])


# Ruling item 4: a fund row naming a business refund by its related number,
# both ends, direction, currency and amount equal, within 120 seconds: one
# payment of two observations, in either order and after a package.
@pytest.mark.parametrize("business_first", [True, False], ids=["business-first", "funds-first"])
@pytest.mark.parametrize("seconds", ["14:22:10", "14:24:10"], ids=["same-second", "120-seconds"])
def test_a_related_number_naming_another_rows_own_number_is_a_second_observation(client, make_case, business_first, seconds):
    case_id = make_case(f"Synthetic F47 related {business_first} {seconds}")
    files = [("SYN-BIZ.csv", _csv(REFUND_HEAD, _refund(0, trade=REFUNDS[0]))),
             ("SYN-FUND.csv", _funds(_fund(0, when="2032-04-03 " + seconds)))]
    for name, blob in files if business_first else files[::-1]:
        _upload(client, case_id, name, blob)
    assert _paid(client, case_id) == (1, "12.34", [])
    assert _amounts(client, case_id) == ([("CNY", "12.34")], "12.34", 2)
    _, restored = export_import(client, case_id)
    assert _paid(client, restored) == (1, "12.34", [])


# Partial matches: the related number names the refund, but the amount, or
# the time (beyond 120 seconds), differs. Counted apart with a dot; the user
# may judge them one payment.
@pytest.mark.parametrize("amount,when,total", [("12.30", WHEN, "24.64"), ("12.34", "2032-04-03 14:24:11", "24.68")],
                         ids=["amount-differs", "121-seconds"])
def test_a_related_number_with_other_facts_differing_is_counted_apart_and_pending(client, make_case, amount, when, total):
    case_id = make_case(f"Synthetic F47 related partial {amount} {when}")
    _upload(client, case_id, "SYN-BIZ.csv", _csv(REFUND_HEAD, _refund(0, trade=REFUNDS[0])))
    _upload(client, case_id, "SYN-FUND.csv", _funds(_fund(0, amount=amount, when=when)))
    assert _paid(client, case_id) == (2, total, [1])
    if amount == "12.34":
        response = _decide(client, case_id, [("SYN-BIZ.csv", 2), ("SYN-FUND.csv", 2)], "same")
        assert response.status_code == 200, response.text
        assert _paid(client, case_id) == (1, "12.34", [])


# A related number alone proves nothing: a fund row of the same refund
# number to another account (a fee to the platform) is a payment of its own,
# without a dot; so is a business row naming no refund the fund list states.
def test_a_fee_naming_the_refund_is_a_payment_of_its_own_without_a_dot(client, make_case):
    case_id = make_case("Synthetic F47 fee")
    _upload(client, case_id, "SYN-BIZ.csv", _csv(REFUND_HEAD, _refund(0, trade=REFUNDS[0])))
    fee = _fund(1, amount="0.07", payee=PLATFORM, refund=REFUNDS[0], request=REQUESTS[0])
    _upload(client, case_id, "SYN-FUND.csv", _funds(_fund(0), fee))
    count, total, pending = _paid(client, case_id)
    assert (count, Decimal(total), pending) == (2, Decimal("12.41"), [])
