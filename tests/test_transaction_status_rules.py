"""D1 with F4 and F49 (2026-12-04): whether a row moved money.

A stated status or business action is read directly: success-like states and
a blank status count; 交易关闭, 已撤销, 未支付 and their kind did not happen
(not counted, not pending); a receipt's 受理成功 is an instruction
observation; holds (冻结, 解冻) change a limit, not the balance. What states
nothing certain goes to the balance chain, then 2+1, then the yellow dot.
All values are synthetic and worked by hand.
"""
import json

from openpyxl import Workbook
import io

from test_signed_amount_direction import _csv, _import, _money_flows, _records, _stats, _totals

OWN, PEER = "0000WOWN", "0000WPEER"


def _summary(view):
    return view["table_summary"]


def test_d1_success_like_states_and_a_blank_status_count(client, make_case):
    case_id = make_case("D1 counted")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易状态"]
    view, job = _import(client, case_id, "status.csv", _csv(headers, [
        ["2030-04-01 09:00:00", OWN, PEER, "1.00", "出", "CNY", "支付成功"],
        ["2030-04-01 09:01:00", OWN, PEER, "2.00", "出", "CNY", "已入账"],
        ["2030-04-01 09:02:00", OWN, PEER, "3.00", "出", "CNY", "正常"],
        ["2030-04-01 09:03:00", OWN, PEER, "4.00", "出", "CNY", ""]]))
    assert job["result"]["ok"] == 4
    assert _totals(_stats(client, case_id)) == {"CNY": "10.00"}


def test_d1_closed_and_cancelled_did_not_happen_and_are_not_pending(client, make_case):
    case_id = make_case("D1 not happened")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易状态"]
    view, job = _import(client, case_id, "closed.csv", _csv(headers, [
        ["2030-04-01 09:00:00", OWN, PEER, "1.00", "出", "CNY", "交易关闭"],
        ["2030-04-01 09:01:00", OWN, PEER, "2.00", "出", "CNY", "已撤销"],
        ["2030-04-01 09:02:00", OWN, PEER, "3.00", "出", "CNY", "成功"]]))
    assert _summary(view)["unresolved"] == 0 and _summary(view)["non_transaction"] == 2
    assert _money_flows(client, case_id) == [(OWN, PEER, "3.00")]


def test_f4_a_wechat_bill_counts_its_payment_and_refund_but_not_a_closed_order(client, make_case):
    """WX-D shape: 当前状态 支付成功 30.50, 退款成功 8.25, 交易关闭 61.15."""
    case_id = make_case("F4 WeChat states")
    headers = ["交易时间", "交易类型", "交易对方", "商品", "收/支", "金额(元)", "支付方式", "当前状态", "交易单号",
               "商户单号", "备注", "本方账号", "对方账号"]
    rows = [["2032-01-15 10:01:00", "商户消费", "合成商店", "合成商品", "支出", "¥30.50", "零钱", "支付成功",
             "00999999000000000001", "WX-SYN-01", "/", OWN, PEER],
            ["2032-01-15 10:02:00", "商户消费-退款", "合成商店", "合成商品退款", "收入", "¥8.25", "零钱", "退款成功",
             "00999999000000000002", "WX-SYN-01", "/", OWN, PEER],
            ["2032-01-15 10:04:00", "商户消费", "合成商店", "未支付订单", "支出", "¥61.15", "零钱", "交易关闭",
             "00999999000000000004", "WX-SYN-04", "/", OWN, PEER]]
    book = Workbook()
    book.active.append(headers)
    for row in rows:
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    view, job = _import(client, case_id, "wechat.xlsx", stream.getvalue())
    assert _money_flows(client, case_id) == [(OWN, PEER, "30.50"), (PEER, OWN, "8.25")]
    assert _totals(_stats(client, case_id)) == {"CNY": "38.75"}
    records = _records(client, case_id, view)
    assert (records[4]["disposition"], records[4]["reason_code"]) == ("non_transaction", "failed_transaction")
    assert _stats(client, case_id)["import_coverage"]["unresolved_records"] == 0


def test_f4_a_refunded_payment_is_still_a_payment_and_makes_no_refund(client, make_case):
    case_id = make_case("F4 refunded payment")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "当前状态"]
    _import(client, case_id, "refunded.csv", _csv(headers, [
        ["2030-04-01 09:00:00", OWN, PEER, "12.00", "出", "CNY", "已全额退款"],
        ["2030-04-01 09:01:00", OWN, PEER, "5.00", "出", "CNY", "已退款(￥2.00)"]]))
    assert _money_flows(client, case_id) == [(OWN, PEER, "12.00"), (OWN, PEER, "5.00")]


def test_f49_x20_only_the_captured_part_of_a_pre_authorisation_is_paid(client, make_case):
    case_id = make_case("F49 X20")
    headers = ["交易时间", "付款人账号", "收款人账号", "交易金额", "交易币种", "交易流水号", "交易类型", "交易状态", "授权号"]
    view, job = _import(client, case_id, "x20.csv", _csv(headers, [
        ["2026-01-05 10:00:00", "SYN-SRC", "000123", "100.00", "CNY", "SYN-HOLD", "预授权冻结", "成功", "SYN-AUTH01"],
        ["2026-01-05 10:05:00", "SYN-SRC", "000123", "61.00", "CNY", "SYN-CAP", "解冻转支付", "成功", "SYN-AUTH01"],
        ["2026-01-05 10:06:00", "000123", "SYN-SRC", "39.00", "CNY", "SYN-REL", "预授权解冻", "成功", "SYN-AUTH01"]]))
    assert _money_flows(client, case_id) == [("SYN-SRC", "000123", "61.00")]
    assert _totals(_stats(client, case_id)) == {"CNY": "61.00"}
    assert [item["reason_code"] for item in _records(client, case_id, view).values()] == [
        "limit_change", "transaction_valid", "limit_change"]


def test_f49_x21_a_hold_alone_is_neither_money_nor_pending(client, make_case):
    case_id = make_case("F49 X21")
    headers = ["交易时间", "付款人账号", "收款人账号", "交易金额", "交易币种", "交易流水号", "交易类型", "交易状态", "授权号"]
    view, job = _import(client, case_id, "x21.csv", _csv(headers, [
        ["2026-01-05 10:00:00", "SYN-SRC", "000123", "100.00", "CNY", "SYN-HOLD", "预授权冻结", "成功", "SYN-AUTH01"]]))
    assert (_summary(view)["accepted"], _summary(view)["unresolved"], _summary(view)["non_transaction"]) == (0, 0, 1)
    assert _money_flows(client, case_id) == []


def test_f49_x19_an_accepted_receipt_is_an_instruction_observation(client, make_case):
    case_id = make_case("F49 X19")
    headers = ["交易时间", "付款人账号", "收款人账号", "交易金额", "交易币种", "交易流水号", "受理结果", "重要提示"]
    view, job = _import(client, case_id, "x19.csv", _csv(headers, [
        ["2026-01-05 10:00:00", "SYN-SRC", "000123", "122.35", "CNY", "SYN-ACC01", "银行受理成功", "本回执不作为款项最终到账依据"]]))
    record = _records(client, case_id, view)[2]
    assert (record["disposition"], record["reason_code"]) == ("non_transaction", "instruction_receipt")
    assert _money_flows(client, case_id) == [] and _summary(view)["unresolved"] == 0


def test_f49_a_hold_whose_balance_fell_by_its_amount_is_counted(client, make_case):
    case_id = make_case("F49 hold with balance")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易类型"]
    view, job = _import(client, case_id, "hold.csv", _csv(headers, [
        ["2026-01-05 09:00:00", OWN, PEER, "500.00", "进", "500.00", "CNY", "转账"],
        ["2026-01-05 10:00:00", OWN, PEER, "100.00", "出", "400.00", "CNY", "冻结"],
        ["2026-01-05 11:00:00", OWN, PEER, "50.00", "出", "400.00", "CNY", "冻结"]]))
    records = _records(client, case_id, view)
    assert [records[row]["reason_code"] for row in (2, 3, 4)] == ["transaction_valid", "transaction_valid", "limit_change"]
    assert _money_flows(client, case_id) == [(OWN, PEER, "100.00"), (PEER, OWN, "500.00")]


def test_d1_an_unclear_status_without_a_balance_goes_to_the_decision_channel(client, make_case):
    case_id = make_case("D1 unclear")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易状态"]
    view, job = _import(client, case_id, "pending.csv", _csv(headers, [
        ["2030-04-01 09:00:00", OWN, PEER, "1.00", "出", "CNY", "处理中"]]))
    record = _records(client, case_id, view)[2]
    assert (record["disposition"], record["reason_code"]) == ("unresolved", "unknown_status")
    question = json.loads(record["details"]["amount_sign_question"])
    assert (question["field"], question["candidates"]) == ("status", ["counted", "not_counted"])
    assert _money_flows(client, case_id) == []
