"""D1 with F4 and F49 (2026-12-04): whether a row moved money.

A stated status or business action is read directly: success-like states
count; 交易关闭, 已撤销, 未支付 and their kind did not happen (not counted,
not pending); a receipt's 受理成功 is an instruction observation; holds (冻结,
解冻) change a limit, not the balance. A blank status is no record and says
nothing (user ruling of 2026-12-24): the row counts. So does a row whose
status cannot be read, with a question for 2+1, unless the balances show that
it moved nothing.
All values are synthetic and worked by hand.
"""
import json

from openpyxl import Workbook
import io

import pytest

from app import table_import, table_status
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
    # Neither is dropped in silence: each keeps why it is left out and its question for 2+1.
    for row in (2, 4):
        record = _records(client, case_id, view)[row]
        assert "预授权" in record["details"]["reason"] and _question(record)["field"] == "status"
        assert {cell["raw"] for cell in _question(record)["cells"]} >= {"预授权冻结" if row == 2 else "预授权解冻", "成功"}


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


def _question(record):
    return json.loads(record["details"]["amount_sign_question"])


def test_d1_an_unclear_status_without_a_balance_counts_with_a_question(client, make_case):
    case_id = make_case("D1 unclear")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易状态"]
    view, job = _import(client, case_id, "pending.csv", _csv(headers, [
        ["2030-04-01 09:00:00", OWN, PEER, "1.00", "出", "CNY", "处理中"],
        ["2030-04-01 09:01:00", OWN, PEER, "2.00", "出", "CNY", "S07"]]))
    records = _records(client, case_id, view)
    for row in (2, 3):
        assert records[row]["reason_code"] == "transaction_valid"
        assert (_question(records[row])["field"], _question(records[row])["candidates"]) == ("status", ["counted", "not_counted"])
    assert _money_flows(client, case_id) == [(OWN, PEER, "1.00"), (OWN, PEER, "2.00")]


def test_an_unclear_status_is_settled_by_the_balances_around_it(client, make_case):
    """Row 3 moved the balance by its amount; row 4 left it at 400.00, and row 5 goes on from there."""
    case_id = make_case("D1 unclear with balances")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易状态"]
    view, job = _import(client, case_id, "standing.csv", _csv(headers, [
        ["2026-01-05 09:00:00", OWN, PEER, "500.00", "进", "500.00", "CNY", "成功"],
        ["2026-01-05 10:00:00", OWN, PEER, "100.00", "出", "400.00", "CNY", "S07"],
        ["2026-01-05 11:00:00", OWN, PEER, "50.00", "出", "400.00", "CNY", "S07"],
        ["2026-01-05 12:00:00", OWN, PEER, "30.00", "出", "370.00", "CNY", "成功"]]))
    records = _records(client, case_id, view)
    assert [records[row]["reason_code"] for row in (2, 3, 4, 5)] == [
        "transaction_valid", "transaction_valid", "unknown_status", "transaction_valid"]
    assert "amount_sign_question" not in records[3]["details"] and _question(records[4])["field"] == "status"
    assert _money_flows(client, case_id) == [(OWN, PEER, "100.00"), (OWN, PEER, "30.00"), (PEER, OWN, "500.00")]


def test_a_recorded_failure_stands_whatever_else_the_row_says(client, make_case):
    """失败, 未成功 and 拒付 are records of a failure, also beside a second status cell that is blank."""
    case_id = make_case("Recorded failures")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易是否成功", "处理结果"]
    values = [("失败", ""), ("未成功", ""), ("已拒付", ""), ("", "交易失败"), ("", "支付失败"), ("否", ""), ("成功", ""), ("", ""), ("01", "")]
    view, job = _import(client, case_id, "failed.csv", _csv(headers, [
        [f"2030-04-01 09:0{number}:00", OWN, PEER, f"{number + 1}.00", "出", "CNY", *value]
        for number, value in enumerate(values)]))
    records = _records(client, case_id, view)
    assert [records[row]["reason_code"] for row in range(2, 11)] == ["failed_transaction"] * 6 + ["transaction_valid"] * 3
    assert _money_flows(client, case_id) == [(OWN, PEER, "7.00"), (OWN, PEER, "8.00"), (OWN, PEER, "9.00")]


@pytest.mark.parametrize("first,second", [("成功", "交易失败"), ("失败", "已入账"), ("交易未成功", "交易成功"), ("01", "支付失败"), ("已拒付", "交易成功")])
def test_a_success_and_a_failure_on_one_row_are_told_by_the_balances(client, make_case, first, second):
    """The balance moved: counted. It did not: no payment. It cannot tell: counted, with a question."""
    case_id = make_case("Two columns of the outcome")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易是否成功", "处理结果"]
    cells = [("5.00", "500.00", "成功", ""), ("30.00", "470.00", first, second), ("7.00", "470.00", first, second),
             ("20.00", "450.00", "成功", ""), ("11.00", "", first, second)]
    view, job = _import(client, case_id, "outcome.csv", _csv(headers, [
        [f"2030-04-01 09:0{number}:00", OWN, PEER, amount, "出", balance, "CNY", *said]
        for number, (amount, balance, *said) in enumerate(cells)]))
    records = _records(client, case_id, view)
    assert [records[row]["reason_code"] for row in range(2, 7)] == [
        "transaction_valid", "transaction_valid", "failed_transaction", "transaction_valid", "transaction_valid"]
    assert [row for row in range(2, 7) if "amount_sign_question" in records[row]["details"]] == [6]
    assert _question(records[6])["field"] == "status" and "一列写成功、一列写失败" in _question(records[6])["reason"]
    assert _totals(_stats(client, case_id)) == {"CNY": "66.00"}


def test_a_failure_beside_a_reason_or_a_code_is_still_a_failure():
    for values in ([("交易状态", "失败", "state"), ("失败原因", "余额不足", "reason")], [("交易状态", "失败", "state"), ("失败原因", "0", "reason")],
                   [("交易状态", "失败", "state"), ("过账状态", "3", "posting")], [("交易状态", "失败", "state"), ("处理结果", "处理中", "state")]):
        assert table_status.status(values) == "not_happened", values


@pytest.mark.parametrize("heading,value,succeeded", [
    ("是否拒付", "否", False), ("处理状态", "已处理", False), ("处理状态", "处理完成", False), ("处理结果", "有效", False),
    ("处理结果", "退款成功", False), ("处理结果", "受理成功", False), ("响应信息", "短信发送成功", False), ("响应信息", "上一笔交易成功", False),
    ("到账标志", "是", True), ("入账标志", "Y", True), ("交易结果", "交易成功(00)", True), ("交易结果", "成功[0000]", True),
    ("响应信息", "交易成功，已入账", True), ("交易结果", "0000-交易成功", True), ("处理结果", "处理成功", True), ("交易结果", "交易处理成功", True), ("交易结果", "正常", True),
    ("交易结果", "0000交易成功", True), ("响应信息", "款项已到账", True), ("交易结果", "交易处理完成", False), ("处理结果", "退款:成功", False),
    ("响应信息", "受理:成功", False), ("响应信息", "冲正成功，已记账", False),
    ("响应信息", "交易成功，短信已发送", True), ("交易结果", "已受理，交易成功", True), ("响应信息", "交易成功，请勿重复提交", True),
    ("交易结果", "交易成功，未冲正", True), ("交易结果", "成功，是否冲正：否", True), ("交易结果", "成功：否", False),
    ("响应信息", "通讯:正常", False),
    ("响应信息", "审核通过，已入账", True), ("交易结果", "审批通过，支付完成", True), ("交易结果", "已受理，已支付", True), ("交易结果", "未冲正，成功", True),
    ("交易结果", "0000:正常", True), ("交易结果", "退款成功，已入账", False), ("交易结果", "已受理，处理成功", False), ("交易结果", "审核:成功", False), ("是否失败", "否", True),
    ("是否成功", "是", True), ("交易结果", "已完成", True)])
def test_what_beside_a_failure_says_that_the_payment_went_through(heading, value, succeeded):
    """Without a balance: counted with a question beside a success, no payment beside anything else."""
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易状态", heading]
    for order in (1, -1):
        rows = [headers, *([f"2030-04-01 09:0{number}:00", OWN, PEER, f"{number + 5}.00", "出", "CNY", state, value]
                           for number, state in enumerate(("成功", "交易失败:余额不足", "成功")))]
        plan = table_import.parse(_csv(*(lambda head, *body: (head, body))(*(row[::order] for row in rows))), suffix=".csv",
                                  _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
        [record] = [record for record in plan["records"] if record["source_row"] == 3]
        assert record["reason_code"] == ("transaction_valid" if succeeded else "failed_transaction")
        assert ("amount_sign_question" in record["details"]) == succeeded


# A blank cell is no record (user ruling of 2026-12-24).

def test_a_status_column_blank_throughout_is_not_provided(client, make_case):
    """No row states a status, so the column is not provided and every row
    counts as usual, the one without a serial number too."""
    case_id = make_case("Blank status column")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易流水号", "交易状态"]
    view, job = _import(client, case_id, "blank.csv", _csv(headers, [
        ["2030-04-01 09:00:00", OWN, PEER, "1.00", "出", "CNY", "SYN-B1", ""],
        ["2030-04-01 09:01:00", OWN, PEER, "2.00", "出", "CNY", "", ""]]))
    assert job["result"]["ok"] == 2
    assert _totals(_stats(client, case_id)) == {"CNY": "3.00"}


def test_a_blank_cell_in_a_status_column_with_values_counts(client, make_case):
    """Also on a row that lacks its serial number and its balance."""
    case_id = make_case("Blank status cell")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "交易状态"]
    view, job = _import(client, case_id, "cells.csv", _csv(headers, [
        ["2030-04-01 09:00:00", OWN, PEER, "1.00", "出", "9.00", "CNY", "SYN-C1", "成功"],
        ["2030-04-01 09:01:00", OWN, PEER, "2.00", "出", "7.00", "CNY", "SYN-C2", ""],
        ["2030-04-01 09:02:00", OWN, PEER, "4.00", "出", "", "CNY", "", ""]]))
    assert job["result"]["ok"] == 3
    assert _totals(_stats(client, case_id)) == {"CNY": "7.00"}
    assert all("amount_sign_question" not in record["details"] for record in _records(client, case_id, view).values())


def test_f49_a_freeze_deduction_is_a_payment_and_a_plain_freeze_is_not(client, make_case):
    """Balance 500: 冻结 100 leaves it at 500 (a limit change); 冻结扣划 100,
    司法扣划 50 and 划转 20 lower it (payments)."""
    case_id = make_case("F49 freeze and deduction")
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易类型"]
    view, job = _import(client, case_id, "freeze.csv", _csv(headers, [
        ["2026-01-05 09:00:00", OWN, PEER, "500.00", "进", "500.00", "CNY", "转账"],
        ["2026-01-05 10:00:00", OWN, PEER, "100.00", "出", "500.00", "CNY", "冻结"],
        ["2026-01-05 11:00:00", OWN, PEER, "100.00", "出", "400.00", "CNY", "冻结扣划"],
        ["2026-01-05 12:00:00", OWN, PEER, "50.00", "出", "350.00", "CNY", "司法扣划"],
        ["2026-01-05 13:00:00", OWN, PEER, "20.00", "出", "330.00", "CNY", "划转"]]))
    records = _records(client, case_id, view)
    assert records[3]["reason_code"] == "limit_change"
    assert _money_flows(client, case_id) == [(OWN, PEER, "100.00"), (OWN, PEER, "20.00"), (OWN, PEER, "50.00"),
                                             (PEER, OWN, "500.00")]


def test_f49_an_unclear_status_in_a_two_ended_table_counts_with_a_question(client, make_case):
    case_id = make_case("F49 two-ended unclear")
    headers = ["交易时间", "付款人账号", "收款人账号", "交易金额", "交易币种", "交易流水号", "交易状态"]
    view, job = _import(client, case_id, "two-ended.csv", _csv(headers, [
        ["2026-01-05 10:00:00", "SYN-SRC", "000123", "30.00", "CNY", "SYN-PEND", "处理中"],
        ["2026-01-05 10:01:00", "SYN-SRC", "000123", "12.00", "CNY", "SYN-DONE", "成功"]]))
    record = _records(client, case_id, view)[2]
    assert record["reason_code"] == "transaction_valid" and _question(record)["field"] == "status"
    assert {cell["role"] for cell in _question(record)["cells"]} >= {"status", "amount"}
    assert _money_flows(client, case_id) == [("SYN-SRC", "000123", "12.00"), ("SYN-SRC", "000123", "30.00")]


def test_a_hold_word_is_settled_by_the_balances_in_whatever_column_it_stands(client, make_case):
    """Row 3 moved the balance, row 4 did not; the word is the same. Row 2 has no row before it: it counts with a question."""
    for heading in ("交易类型", "摘要", "交易渠道"):
        case_id = make_case(f"Hold word {heading}")
        headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", heading]
        view, job = _import(client, case_id, "hold.csv", _csv(headers, [
            ["2026-01-05 09:00:00", OWN, PEER, "500.00", "进", "500.00", "CNY", "冻结"],
            ["2026-01-05 10:00:00", OWN, PEER, "100.00", "出", "400.00", "CNY", "冻结"],
            ["2026-01-05 11:00:00", OWN, PEER, "50.00", "出", "400.00", "CNY", "冻结"],
            ["2026-01-05 12:00:00", OWN, PEER, "30.00", "出", "370.00", "CNY", "冻结"]]))
        records = _records(client, case_id, view)
        assert [records[row]["reason_code"] for row in (2, 3, 4, 5)] == [
            "transaction_valid", "transaction_valid", "limit_change", "transaction_valid"], heading
        assert [row for row in records if "amount_sign_question" in records[row]["details"]] == [2], heading


def test_without_balances_a_flagged_row_counts_and_only_the_banks_type_asks(client, make_case):
    """The flag and the sum say that money moved. A type cell that is nothing but 冻结 asks 2+1; the
    same word in the summary, or in a longer type, says nothing of it (rulings of 2026-12-24)."""
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易类型", "摘要"]
    for number, (kind, summary, reason, asked) in enumerate((
            ("冻结", "货款", "transaction_valid", True), ("转账", "冻结", "transaction_valid", False),
            ("并未冻结", "货款", "transaction_valid", False), ("转账", "无冻结措施", "transaction_valid", False),
            ("冻结手续费", "", "transaction_valid", False), ("转账", "司法扣划", "transaction_valid", False))):
        case_id = make_case(f"Hold without balance {number}")
        view, job = _import(client, case_id, "hold.csv", _csv(headers, [
            ["2026-01-05 09:00:00", OWN, PEER, "5.00", "出", "CNY", kind, summary]]))
        record = _records(client, case_id, view)[2]
        assert (record["reason_code"], "amount_sign_question" in record["details"]) == (reason, asked), (kind, summary)


def test_legacy_feedback_v9_reads_statuses_as_tables_do():
    """失败 did not happen; a blank cell and a row without its serial number count. This reader asks no question, so
    a code without a codebook waits instead of counting unmarked."""
    from app import feedback_import
    from test_feedback_import_api import archive, transaction
    plan = feedback_import.parse(io.BytesIO(archive([
        transaction(**{"交易流水号": "SYN-V1", "交易是否成功": "交易失败"}),
        transaction(**{"交易流水号": "SYN-V2", "交易是否成功": "77"}),
        transaction(**{"交易流水号": "SYN-V3", "交易是否成功": "01"}),
        transaction(**{"交易流水号": "SYN-V4", "交易是否成功": ""}),
        transaction(**{"交易流水号": "", "交易是否成功": ""})], account=False)), profile=feedback_import.PROFILE)
    assert [record["reason_code"] for record in plan["records"]] == [
        "failed_transaction", "unknown_status", *["transaction_valid"] * 3]


# The heading says what a column holds (user rulings of 2026-12-24): each heading below asks whether the row's
# transaction went through, so a failure written there is one, and a cell that names none withholds nothing.

FAILED, COUNTED, ASKED, WAITS = "failed", "counted", "asked", "unknown_status"
STATES = ("交易状态", "状态", "入账状态", "业务状态", "支付状态", "订单状态", "记账结果", "处理结果", "是否成功", "交易成功标志",
          "成败", "交易成败", "交易状态(成功/失败)", "是否成功（是/否）", "是否付款成功", "状态码", "交易状态代码", "交易狀態", "是否已入账", "明细状态", "提现状态", "还款状态")


def _read(heading, value, *, beside=("成功",), balances=()):
    """How a row whose ``heading`` cell is ``value`` is read among rows that say ``beside``."""
    names = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", *(("余额",) if balances else ()), "备注", heading]
    rows = [[f"2030-04-01 09:0{number}:00", OWN, PEER, f"{number + 1}.00", "出", *balances[number:number + 1], "货款", said]
            for number, said in enumerate((value, *beside))]
    plan = table_import.parse(_csv(names, rows), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True,
                              _structure_reading=True)
    record = next(record for record in plan["records"] if record["source_row"] == 2)
    if record["disposition"] == "accepted":
        return ASKED if "amount_sign_question" in record["details"] else COUNTED
    return FAILED if record["reason_code"] == "failed_transaction" else record["reason_code"]


@pytest.mark.parametrize("heading", STATES)
def test_a_failure_in_any_column_that_names_the_outcome_is_one(heading):
    for value in ("失败", "交易失败", "支付失败", "未成功", "已拒付", "已撤销", "交易作废", "未入账", "尚未记账", "失敗", "Failed", "fail", "closed",
                  "失败(0)", "失败（00）", "交易失败：-", "未入账。", "本次交易失败"):
        assert _read(heading, value) == FAILED, value
    for value in ("", "-", "--", "/", "无", "成功", "交易成功", "已入账", "已支付", "处理完成", "正常", "未失败", "失败：无", "0000-交易成功"):
        assert _read(heading, value) == COUNTED, value
    for value in ("处理中", "待核实", "余额不足", "9"):
        assert _read(heading, value) == ASKED, value
    # A failure and a movement after it: neither left out as failed nor counted unmarked.
    for value in ("付款失败，款项退回", "交易失败，次日已入账", "付款失败，款项已到账户", "失败重发成功"):
        assert _read(heading, value) == ASKED, value
    for value in ("上一笔已拒付", "上次付款失败，本次正常"):
        assert _read(heading, value) in {ASKED, WAITS}, value


def test_yes_and_no_answer_the_heading():
    for heading in ("是否成功", "交易是否成功", "是否交易成功", "是否入账", "是否到账", "成功标志"):
        assert (_read(heading, "是"), _read(heading, "否"), _read(heading, "N")) == (COUNTED, FAILED, FAILED), heading
    for heading in ("是否失败", "是否拒付", "交易是否失败", "失败标志"):
        assert (_read(heading, "是", beside=("否",)), _read(heading, "否", beside=("否",))) == (FAILED, COUNTED), heading
        # One answer on every row is still an answer.
        assert (_read(heading, "1", beside=("1", "1")), _read(heading, "0", beside=("0", "0"))) == (FAILED, COUNTED), heading
    for heading in ("入账标志", "记账标志", "到账标志"):  # They may hold 借 or 贷.
        assert [_read(heading, value) for value in ("否", "未入账", "失败", "是", "借", "1")] == [FAILED] * 3 + [COUNTED] * 3, heading


def test_a_reason_for_failure_and_a_reply_count_only_by_the_failure_they_write():
    for heading in ("失败原因", "拒付原因", "交易失败原因", "错误信息", "错误原因", "失败原因描述"):
        assert [_read(heading, value, beside=("",)) for value in (
            "交易失败", "未入账", "余额不足", "E001", "", "无", "0000", "交易成功", "无错误", "OK", "失败:0")] == [
                FAILED, FAILED, ASKED, ASKED, *[COUNTED] * 7], heading
        assert _read(heading, "E001", beside=("E001", "E001")) == ASKED, heading
    for heading in ("响应信息", "返回结果", "处理说明", "返回信息", "返回码描述", "付款情况", "银行回复"):
        assert [_read(heading, value, beside=("",)) for value in (
            "交易失败", "未入账", "交易失败:余额不足", "交易失败:账户已冻结", "E001:交易失败", "失败(0)", "交易失败，次日已入账", "失败，已改用柜面办理",
            "付款失败，款项退回", "转账失败，已全额退回", "代付失败-退款", "付款失败，次日重新入账", "交易失败：-", "交易已撤销", "已撤销",
            "交易失败，重发成功", "付款失败，次日退款成功", "失败：无", "不成功:否", "代付失败退回", "柜面办理", "E07")] == [
                *[FAILED] * 6, *[ASKED] * 11, *[COUNTED] * 5], heading
        assert _read(heading, "银行已拒绝", beside=("",)) == WAITS, heading


def _status(heading, value):
    kind = table_status.outcome_heading(heading)
    return table_status.status([(heading, value, kind)]) if kind else (
        "unknown" if table_status.told_failure(heading, value) else "counted")


FAILURES = ("失败", "交易失败", "付款失败", "本次交易失败", "转账未成功", "E01:交易失败")
JOINTS = ("", "，", ",", "：", "-", "（", " ", "。", "；", "！", "/")
REASONS = """余额不足 账户余额不足 户名不符 户名与账号不符 收款人户名不符 对方账户已销户 收款账户不存在 无此账户 没有该账户 没有足够余额 空号 网络超时 系统异常 密码错误 账户已冻结
超过单笔支付限额 超出当日累计转账限额 付款金额超限 该卡不允许支付 不支持此类交易 未开通此功能 未入账 未扣款 尚未到账 无法入账 收款账户不能入账 重复入账 重复提交 用户取消 用户退出 对方拒收 请重新支付 请重新提交 请联系客服
请改用网银 请稍后再试 待核实 E05 0015 返回码51 原因上送不成功 账户只收不付 银行拒绝 被拒 涉嫌可疑交易 未实名认证 对方行无应答 未知原因 转入账号有误 入账账户不存在 系统异常，未扣款""".split()
MOVEMENTS = """款项退回 款项已退回 已退款 冲正 已冲正 款项已返还 原路返回 资金返还 已重付 已重汇 次日入账 次日已付 已付 已汇出 挂账 已转入待处理户 资金已划回 款项转回 回款 另行支付 已扣手续费
退汇成功 冲回成功 短信发送成功 核实后付款 柜面现金支付 对方收到款 卡被扣款 实际扣款 款项转入行内过渡户 未退款 尚未退回 款项未退 无法退回 未冲正 请退回 请联系客服款项已退回 请联系客服退款 人工放行 已抹账
改用柜面办理 更正后汇出 网络超时，对方收到款 户名不符，核实后付款 系统异常，实际扣款 账户异常，资金划回 余额不足，次日又付 户名不符，转入过渡科目 已补付 重新入账 款已回原账户
款项在途 款项已到达对方账户 已人工调账 户名不符资金暂挂 资金滞留过渡户""".split()


@pytest.mark.parametrize("heading", ["返回信息", "处理说明", "失败原因", "交易状态", "处理进度"])
def test_a_failure_and_what_is_written_behind_it_however_joined(heading):
    """Why nothing moved leaves the row out; a word of money that moved after it never does."""
    for failure in FAILURES:
        for joint in JOINTS:
            def cell(words):
                return failure + joint + words + ("）" if joint == "（" else "")

            wrong = [cell(words) for words in REASONS if _status(heading, cell(words)) != (
                "unknown" if heading == "处理进度" else "not_happened")]
            wrong += [cell(words) for words in MOVEMENTS if _status(heading, cell(words)) != "unknown"]
            assert not wrong, wrong


@pytest.mark.parametrize("heading", ["返回信息", "交易状态", "处理进度"])
def test_a_failure_beside_money_said_to_have_moved_is_always_asked_about(heading):
    """付款失败，款项已到账户 is no reason why nothing moved, whatever noun stands behind the movement."""
    wrong = [cell for joint in ("，", "", "，网络超时，") for subject in ("", "款项", "资金", "实际", "对方")
             for moved in ("已到账", "已入账", "已扣款", "已付款", "已转入", "已汇出", "已退款", "已冲正", "已还款", "已清算", "已出账", "次日入账", "随后退回", "又支付")
             for tail in ("", "账户", "人民币100元", "金额100", "单位账户", "成功")
             if _status(heading, cell := "付款失败" + joint + subject + moved + tail) != "unknown"]
    assert not wrong, wrong


def test_only_a_failure_alone_or_with_a_known_reason_leaves_its_row_out():
    """Whatever else follows the word may tell of money that moved: the row counts and asks."""
    for heading in ("处理说明", "返回信息", "失败原因"):
        for value in ("失败", "交易失败！", "失败[E01]", "交易失败，户名不符", "付款失败，对方账户已销户", "交易失败，未入账", "交易失败，请重新提交", "交易失败：入账账户不存在", "交易失败，转入账号有误"):
            assert _read(heading, value, beside=("",)) == FAILED, (heading, value)
        for value in ("付款失败冲正", "付款失败，已冲正", "转账失败冲回", "代付失败款项转回", "付款失败，已重付", "付款失败，款项已返还", "付款失败，原路返回", "付款失败，次日已付",
                      "付款失败，已汇出", "付款失败，挂账", "转账失败，资金已划回", "付款失败，账户异常，资金划回", "付款失败，余额不足，次日又付", "付款失败，退款成功", "付款失败，请退回", "付款失败，客户到柜台办理"):
            assert _read(heading, value, beside=("",)) == ASKED, (heading, value)
        for value in ("失败标志：否", "失败=否", "失败(否)", "失败笔数0", "失败0笔", "未发生失败"):
            assert _read(heading, value, beside=("",)) == COUNTED, (heading, value)
    # The state of the transaction is a failure whatever its reason, unless money moved after it.
    for value in ("交易失败，户名不符", "交易失败，请联系客服", "交易失败，未入账", "失败，原因详见回单"):
        assert _read("交易状态", value) == FAILED, value
    for value in ("付款失败，款项已返还", "付款失败冲正", "ATM取款失败冲正", "付款失败，退款成功"):
        assert _read("交易状态", value) == ASKED, value


def test_a_column_that_names_something_else_reports_no_outcome():
    """The parties' words, the state of an account and the outcome of a query are not the transaction's."""
    for heading in ("备注说明", "交易说明", "付款说明", "用途", "账户状态", "查询反馈结果", "核对状态", "退款状态"):
        for value in ("失败", "否", "处理中"):
            assert _read(heading, value) == COUNTED, (heading, value)


def test_a_heading_is_read_whole():
    """是否到账短信通知 asks whether a message was sent, 状态(账户) tells of the account."""
    for heading in ("是否到账短信通知", "是否到账提醒", "是否成功打印回单", "是否付款成功通知", "是否记账户", "是否记账凭证", "是否已完成对账",
                    "是否入账本行", "是否代付", "状态(账户)", "是否到账(短信提醒)", "是否成功（短信）", "返回码(短信)", "交易状态(冲正)"):
        for value in ("否", "是", "0"):
            assert _read(heading, value) == COUNTED, (heading, value)
    for heading in ("状态(账户)", "交易状态(冲正)"):
        assert _read(heading, "已关闭") == COUNTED, heading
    # A bracket that leaves open whether the heading tells of the transaction: what is no success is asked about.
    for heading in ("是否到账(实时)", "是否入账(当日)", "是否记账(手工)", "是否成功(回单)"):
        assert [_read(heading, value, beside=("是",)) for value in ("否", "2", "是", "")] == [ASKED, ASKED, COUNTED, COUNTED], heading
    for heading in ("状态(凭证)", "订单状态(物流)", "处理结果(投诉)", "交易状态(核心)", "状态(冲正成功/冲正失败)", "状态(账户正常/账户关闭)", "状态(正常/冻结/销户)", "处理结果(退款成功/退款失败)"):
        assert [_read(heading, value) for value in ("已作废", "失败", "处理中", "成功")] == [ASKED] * 3 + [COUNTED], heading
    assert _read("是否到账(微信提醒)", "否", beside=("否",)) == COUNTED
    # The values it may hold, their codes and remarks on its form leave the heading as it is.
    for heading in ("交易状态(中文)", "状态(成功/失败/处理中)", "交易状态(S-成功;F-失败)", "交易状态【必填】", "交易状态(成功/失败/已撤销)", "交易状态(0成功1失败2冲正)",
                    "状态(成功/失败/冲正/退款)", "处理结果(成功/失败/待审核)", "交易状态(0表示成功，1表示失败)", "交易状态(1-成功)",
                    "交易状态(1-成功;2-失败;3-可疑)", "交易状态(成功/失败/已退汇)", "交易状态(见附注)", "状态(有效/无效)", "交易状态<成功/失败>", "交易状态(成功/失败/冻结)"):
        assert [_read(heading, value) for value in ("失败", "已撤销", "处理中", "F")] == [
            FAILED, FAILED, ASKED, FAILED if "F-失败" in heading else ASKED], heading  # A heading that explains F says what F means.
    for heading in ("状态(账户)", "返回码(短信)", "交易状态(冲正)"):
        assert _read(heading, "失败") == COUNTED, heading


def test_a_failure_written_in_any_column_of_the_source_counts_and_is_asked_about():
    """Whatever the heading: only what the parties write (摘要, 备注, 说明, a name) asks nothing."""
    for heading in ("账户状态", "查询反馈结果", "核对状态", "冲正标志", "现金标志", "处理进度", "系统提示", "resp_msg", "处理码", "交易类型", "交易渠道"):
        assert [_read(heading, value) for value in ("交易失败", "支付失败：余额不足", "正常", "E001")] == [
            ASKED, ASKED, COUNTED, COUNTED], heading
    for heading in ("处理进度", "付款进度", "系统提示", "errmsg", "回應信息", "交易类型", "业务类型", "交易渠道"):
        assert (_read(heading, "未入账"), _read(heading, "失败：无")) in {(ASKED, COUNTED), (FAILED, COUNTED)}, heading
    for heading in ("备注说明", "交易说明", "用途", "对方户名"):
        assert _read(heading, "交易失败") == COUNTED, heading


@pytest.mark.parametrize("heading", ["处理进度", "系统提示", "交易渠道", "业务种类", "交易网点", "凭证号", "核算栏"])
def test_whatever_is_written_against_the_transaction_there_is_asked_about(heading):
    for value in ("失败", "失败(0)", "交易失败 余额不足", "9999-交易失败", "付款失败，款项退回", "拒付", "已拒付", "银行已拒绝", "本次交易失败", "本笔款项未到账", "未入账。",
                  "本笔已作废", "本笔无效", "本笔已撤销", "本次交易已撤销", "本行未入账", "交易被拒绝", "已退票", "仅为申请", "交易异常", "余额不足", "Failed",
                  "付款被拒", "REJECT", "DECLINE", "TradeClosed", "交易失败无此账户", "失败笔数05"):
        assert _read(heading, value) == ASKED, value
    for value in ("失败：无", "未失败", "未拒付", "无异常", "撤销失败", "代付失败退回", "退款", "柜面办理", "9001", "成功"):
        assert _read(heading, value) == COUNTED, value


def test_answers_listed_beside_a_question_are_its_answers():
    for heading in ("是否成功(T/F)", "是否成功(S/F)", "是否成功(*必填)", "是否成功(1是0否)", "交易是否成功(必填项)"):
        assert [_read(heading, value) for value in ("否", "F", "是")] == [FAILED, ASKED, COUNTED], heading


def test_a_type_of_transaction_that_names_a_failure_is_not_one():
    """支票退票 and 退票费 are business of their own: only a whole cell says how this transaction went."""
    for heading in ("交易类型", "业务种类", "交易渠道"):
        for value in ("支票退票", "退票", "退票费", "信用卡拒付", "超时退款", "作废发票退款", "余额不足手续费", "Close Account", "DISCLOSURE"):
            assert _read(heading, value) == COUNTED, (heading, value)
        for value in ("交易失败", "交易已拒付", "本笔已作废", "余额不足", "closed", "跨行转账失败", "跨行汇款被拒绝", "超时未到账", "交易被拒", "TransactionFailed"):
            assert _read(heading, value) == ASKED, (heading, value)


def test_an_answer_that_the_row_does_not_stand_is_asked_about():
    for heading, against, stands in (("是否有效", "否", "是"), ("有效标志", "无效", "有效"), ("是否已支付", "否", "是"), ("是否作废", "是", "否"),
                                     ("是否退票", "是", "否"), ("拒绝标志", "是", "否"), ("是否异常", "是", "否"), ("是否未入账", "是", "否")):
        assert (_read(heading, against), _read(heading, stands)) == (ASKED, COUNTED), heading


def test_one_code_on_every_row_asks_once_and_a_different_one_on_each():
    def asked(*codes, balances=(), first=None):
        names = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", *(("余额",) if balances else ()), heading]
        plan = table_import.parse(_csv(names, [
            [*first, code] if first and not number else
            [f"2030-04-01 09:0{number}:00", OWN, PEER, f"{number + 1}.00", "出", *balances[number:number + 1], code]
            for number, code in enumerate(codes)]), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True,
            _structure_reading=True)
        assert plan["stats"]["ok"] == len(codes) - bool(first)
        return ["amount_sign_question" in record["details"] for record in plan["records"] if record["disposition"] == "accepted"]

    for heading in ("交易状态", "入账状态"):
        assert asked("0", "0", "0") == [True, False, False]
        assert asked("0", "0", "9") == [True, True, True]
        assert asked("0", "0", "0", balances=("9.00", "7.00", "4.00")) == [True, False, False]
        # A first row that does not count asks nothing: the next one does.
        for bad in (["2030-04-01 09:00:00", OWN, PEER, "坏", "出"], ["2030-04-01 09:00:00", OWN, PEER, "", "出"],
                    ["2030-04-01 09:00:00", OWN, PEER, "0.00", "出"], ["坏", OWN, PEER, "1.00", "出"],
                    ["2030-04-01 09:00:00", OWN, PEER, "1.00", "坏"], ["2030-04-01 09:00:00", "", PEER, "1.00", "出"]):
            assert asked("9", "9", "9", first=bad) == [True, False], bad


def test_each_column_of_one_code_asks_and_a_withheld_row_passes_its_question_on():
    def marks(*tables):
        plan = table_import.parse(_csv(*tables), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
        return "".join("?" if "amount_sign_question" in record["details"] else "A" if record["disposition"] == "accepted" else "-"
                       for record in plan["records"])

    def head(heading):
        return ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", heading]

    def rows(day, code):
        return [[f"2030-04-0{day} 09:0{number}:00", OWN, PEER, "5.00", "出", code] for number in range(3)]

    assert marks(head("交易状态"), [*rows(1, "9"), head("入账状态"), *rows(2, "9")]) == "?AA-?AA"
    assert marks(head("交易状态"), [*rows(1, "9"), head("交易状态"), *rows(2, "9")]) == "?AA-AAA"  # The next page.
    assert marks(head("交易状态"), [*rows(1, "9"), head("交易状态"), *rows(2, "8")]) == "?AA-?AA"
    assert marks(head("交易状态"), [*rows(1, "9"), ["以上第2行交易失败", *[""] * 5]]) == "-??-"


def _reversed(client, make_case, name, rows):
    headers = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额", "交易币种", "交易状态", "摘要"]
    case_id = make_case(name)
    _import(client, case_id, "book.csv", _csv(headers, [
        [f"2030-04-01 {clock}:00", OWN, PEER, flag, amount, balance, "CNY", state, words] for clock, flag, amount, balance, state, words in rows]))
    return sorted(amount for *_, amount in _money_flows(client, case_id))


def test_rows_under_way_are_no_witness_that_a_book_stands_still(client, make_case):
    """The balance fell by the payment and nothing gave it back. Two rows 处理中 that moved nothing do not make the book
    one whose balance never moves: the payment and the reversal both count."""
    booked = _reversed(client, make_case, "under way", [
        ("09:00", "进", "1000.00", "1000.00", "成功", ""), ("10:00", "出", "100.00", "900.00", "成功", ""), ("10:10", "出", "50.00", "900.00", "处理中", ""),
        ("10:20", "出", "60.00", "900.00", "处理中", ""), ("10:30", "进", "100.00", "900.00", "成功", "冲正"), ("11:00", "出", "10.00", "890.00", "成功", "")])
    assert booked.count("100.00") == 2


def test_one_code_on_every_row_leaves_a_standing_book_its_pairs(client, make_case):
    booked = _reversed(client, make_case, "zero book", [
        ("09:00", "进", "1000.00", "0.00", "00", ""), ("10:00", "出", "100.00", "0.00", "00", ""), ("10:10", "出", "50.00", "0.00", "00", ""),
        ("10:20", "出", "60.00", "0.00", "00", ""), ("10:30", "进", "100.00", "0.00", "00", "冲正"), ("11:00", "出", "10.00", "0.00", "00", "")])
    assert booked == ["10.00", "1000.00", "50.00", "60.00"]  # A balance of 0 on every row shows of none that it did not move.


def _coded(client, make_case, name, rows):
    headers = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额", "交易币种", "交易状态"]
    case_id = make_case(name)
    _import(client, case_id, "coded.csv", _csv(headers, [
        [f"2030-04-01 09:{at:02d}:00", own, PEER, flag, amount, balance, "CNY", state] for at, (own, flag, amount, balance, state) in enumerate(rows)]))
    return sorted(amount for *_, amount in _money_flows(client, case_id))


def test_a_table_of_zero_balances_and_one_code_counts_every_account_of_it(client, make_case):
    """Three accounts of two rows each: no one of them is long, the table is."""
    booked = _coded(client, make_case, "zero table", [
        (f"SYN-OWN-{own}", "出", f"{own}{at}.00", "0.00", "00") for own in (1, 2, 3) for at in (1, 2)])
    assert booked == ["11.00", "12.00", "21.00", "22.00", "31.00", "32.00"]


@pytest.mark.parametrize("state", ["成功", "0", "9"])
def test_a_balance_that_stands_still_beside_books_that_move_leaves_its_rows_out(client, make_case, state):
    """The other account's balances follow its rows, so the table prints true ones."""
    booked = _coded(client, make_case, f"beside {state}", [
        *(("SYN-OWN-B", flag, amount, balance, state) for flag, amount, balance in (
            ("进", "1000.00", "1000.00"), ("出", "100.00", "900.00"), ("出", "50.00", "850.00"), ("出", "51.00", "799.00"))),
        *(("SYN-OWN-A", "出", amount, "1000.00", "9") for amount in ("310.00", "320.00", "330.00"))])
    assert booked == ["100.00", "1000.00", "310.00", "50.00", "51.00"]


def test_one_code_beside_one_balance_that_is_not_zero_shows_nothing_moved(client, make_case):
    booked = _coded(client, make_case, "still", [("SYN-OWN-A", "出", amount, "1000.00", "9") for amount in ("310.00", "320.00", "330.00")])
    assert booked == ["310.00"]
