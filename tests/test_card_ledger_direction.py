"""F53 (2026-12-04): credit card ledgers and the booked amount of an event.

A credit card or other liability ledger turns the sign around: a purchase is
positive, a repayment negative. D4 step 2 ("a plus sign is income") applies
to deposit ledgers only; on a card ledger a row's direction is read where its
action word and its sign agree, then by the balance chain read the other way,
then 2+1. 还款 is neither a reversal nor evidence that a plus sign is income.
A table that states 入账金额 and 入账币种 beside its transaction amount counts
the booked amount and currency once; the transaction amount stays evidence.
All values are synthetic and worked by hand.
"""
import pytest

from test_signed_amount_direction import _csv, _import, _money_flows, _records, _stats, _totals

CARD, SHOP, DEBIT = "0000CARD1", "0000SHOP1", "0000DEBIT1"


def test_x28_a_signed_card_statement_reads_purchases_out_and_returns_in(client, make_case):
    """Review B1: the book is a card ledger by its pre-table marker only."""
    case_id = make_case("F53 X28")
    rows = [["贷记卡交易明细（合成）", "", "", "", "", "", ""],
            ["交易时间", "本方账号", "对方账号", "带符号交易金额", "币种", "摘要", "交易流水号"],
            ["2026-01-05 10:00:00", CARD, SHOP, "+75.00", "CNY", "消费", "SYN-SPENT"],
            ["2026-01-05 10:01:00", CARD, SHOP, "-15.00", "CNY", "退货退款", "SYN-RETURN"]]
    view, job = _import(client, case_id, "x28.csv", _csv(rows[0], rows[1:]))
    assert job["result"]["ok"] == 2
    assert _money_flows(client, case_id) == [(CARD, SHOP, "75.00"), (SHOP, CARD, "15.00")]
    records = [item for row, item in _records(client, case_id, view).items() if row in (3, 4)]
    assert {item["details"]["direction_basis"] for item in records} == {"source_card_action"}
    # The liability book is marked for the balance chain (deposit books only).
    assert {item["details"].get("source_book_kind") for item in records} == {"liability"}
    from test_mirror_pending_groups import export_import
    _, restored = export_import(client, case_id)
    assert _money_flows(client, restored) == _money_flows(client, case_id)


def test_a_marked_card_statement_reads_a_repayment_in_and_is_not_pending(client, make_case):
    case_id = make_case("F53 repayment")
    rows = [["信用卡账单（合成）", "", "", "", "", ""],
            ["交易时间", "本方账号", "对方账号", "交易金额", "币种", "摘要"],
            ["2026-01-05 10:00:00", CARD, SHOP, "75.00", "CNY", "消费"],
            ["2026-01-06 09:00:00", CARD, DEBIT, "-500.00", "CNY", "还款"]]
    view, job = _import(client, case_id, "card.csv", _csv(rows[0], rows[1:]))
    assert job["result"]["ok"] == 2
    assert _money_flows(client, case_id) == [(CARD, SHOP, "75.00"), (DEBIT, CARD, "500.00")]
    assert _stats(client, case_id)["import_coverage"]["unresolved_records"] == 0
    records = _records(client, case_id, view)
    assert {records[row]["details"].get("source_book_kind") for row in (3, 4)} == {"liability"}


def test_a_debit_ledger_without_card_markers_keeps_the_deposit_reading(client, make_case):
    """A debit account paying its card writes 信用卡还款 as a negative: an
    outflow. With nothing but signs a minus is paid and a plus received,
    whatever the summary says (2026-12-24); under an ordinary header, where
    every minus is a 还款, one question asks whether the ledger is a card's."""
    for index, (heading, questions) in enumerate((("带符号交易金额", 0), ("交易金额", 1))):
        case_id = make_case(f"F53 debit {index}")
        headers = ["交易时间", "本方账号", "对方账号", heading, "币种", "摘要"]
        view, job = _import(client, case_id, "debit.csv", _csv(headers, [
            ["2026-01-05 10:00:00", DEBIT, SHOP, "+3000.00", "CNY", "工资"],
            ["2026-01-06 09:00:00", DEBIT, CARD, "-500.00", "CNY", "信用卡还款"]]))
        assert _money_flows(client, case_id) == [(DEBIT, CARD, "500.00"), (SHOP, DEBIT, "3000.00")]
        details = [item["details"] for item in _records(client, case_id, view).values()]
        assert not any("source_book_kind" in item for item in details)
        assert sum("amount_sign_question" in item for item in details) == questions


BILL = ["客户名称", "卡号", "交易日期", "入账日期", "交易描述", "交易币种", "交易金额", "商户名称", "交易类型", "对手账户"]


def _bill(rows, headers=BILL):
    return _csv(headers, [["合成客户", CARD, day, day, words, "人民币元", amount, "合成商户", kind, ""]
                          for day, words, amount, kind in rows])


def _read(client, make_case, name, raw):
    case_id = make_case(name)
    view, _ = _import(client, case_id, "bill.csv", raw)
    records = _records(client, case_id, view)
    return [(payer == CARD, amount) for payer, _, amount in _money_flows(client, case_id)], records


def test_an_untitled_card_bill_is_told_by_its_whole_table(client, make_case):
    """No title, flag or balance: every purchase of the bank's own column has a plus and every return a minus, under
    a card number. What was spent went out and what was returned came in, a row without wording by its sign."""
    flows, records = _read(client, make_case, "card bill untitled", _bill([
        ("20260105", "合成甲", "75.00", "消费"), ("20260106", "合成乙", "30.00", "消费"),
        ("20260107", "合成丙", "12.00", ""), ("20260108", "合成甲", "-15.00", "退货退税")]))
    assert sorted(flows) == [(False, "15.00"), (True, "12.00"), (True, "30.00"), (True, "75.00")]
    assert {item["details"]["direction_basis"] for item in records.values()} == {"source_posting_kind_sign"}
    assert {item["details"].get("source_book_kind") for item in records.values()} == {"liability"}


def test_a_row_worded_against_its_sign_in_a_card_bill_is_asked_about_alone(client, make_case):
    flows, records = _read(client, make_case, "card bill odd row", _bill([
        *(("20260105", "合成甲", f"{amount}.00", "消费") for amount in range(20, 31)),
        ("20260108", "合成甲", "-15.00", "退货"), ("20260109", "合成乙", "9.00", "退货")]))
    assert len(flows) == 13 and (False, "15.00") in flows
    assert [row for row, item in records.items() if "amount_sign_question" in item["details"]] == [14]


def test_the_same_signs_under_an_account_number_wait(client, make_case):
    """A merchant's takings read the same: without a card number or a balance neither way is booked."""
    headers = [{"卡号": "账号"}.get(name, name) for name in BILL]
    flows, records = _read(client, make_case, "takings", _bill([
        ("20260105", "合成甲", "75.00", "消费"), ("20260106", "合成乙", "30.00", "消费"),
        ("20260108", "合成甲", "-15.00", "退货退税")], headers))
    assert flows == []
    assert [item["reason_code"] for item in records.values()] == ["missing_direction", "missing_direction", "negative_amount"]
    assert all("amount_sign_question" in item["details"] for item in records.values())


def test_a_card_that_spends_with_either_sign_waits(client, make_case):
    """消费 with a minus twice and a plus once under a card number, and no balance: what a plus means is asked."""
    flows, records = _read(client, make_case, "debit card", _bill([
        ("20260105", "合成甲", "-75.00", "消费"), ("20260106", "合成乙", "-30.00", "消费"),
        ("20260107", "合成乙", "30.00", "消费"), ("20260108", "合成", "500.00", "转入")]))
    assert flows == [] and any("amount_sign_question" in item["details"] for item in records.values())


def test_a_titled_card_bill_reads_a_row_without_wording_by_its_sign(client, make_case):
    """A bill titled so needs no word on every row where it writes both signs and one row bears them out. Without
    such a row, or a minus, it asks, as does an account that only pays a card."""
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "币种", "摘要"]
    rows = [["2026-01-05 10:00:00", CARD, SHOP, "75.00", "CNY", "合成超市"], ["2026-01-06 09:00:00", CARD, DEBIT, "-500.00", "CNY", "合成"],
            ["2026-01-07 09:00:00", CARD, SHOP, "8.00", "CNY", "消费"]]
    booked = [(CARD, SHOP, "8.00"), (CARD, SHOP, "75.00"), (DEBIT, CARD, "500.00")]
    for index, (title, kept, expected) in enumerate((
            ("信用卡账单（合成）", rows, booked), ("合成银行信用卡交易明细", rows, booked), ("信用卡账单（合成）", rows[:2], []),
            ("信用卡账单（合成）", rows[:1], []), ("信用卡还款明细（合成）", rows, [(CARD, SHOP, "8.00")]))):
        case_id = make_case(f"titled bill {index}")
        _import(client, case_id, "bill.csv", _csv([title, "", "", "", "", ""], [headers, *kept]))
        assert sorted(_money_flows(client, case_id)) == sorted(expected), title


WAGES = [["2026-01-05 10:00:00", DEBIT, SHOP, "3000.00", "CNY", "工资"], ["2026-01-06 09:00:00", DEBIT, SHOP, "-500.00", "CNY", "转账"],
         ["2026-01-07 09:00:00", DEBIT, SHOP, "-20.00", "CNY", "超市"]]


@pytest.mark.parametrize("titles,extra", [
    (["贷款账户交易明细（合成）"], "本期应还"), ([], "对方信用卡号"), ([], "是否信用卡交易"),
    (["开户机构：合成银行信用卡中心代发专户"], None), (["账户明细（合成）", "信用卡关联账户"], None)])
def test_a_word_of_a_card_that_titles_no_bill_turns_no_sign(client, make_case, titles, extra):
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "币种", "摘要", *([extra] if extra else [])]
    case_id = make_case("no bill")
    _import(client, case_id, "table.csv", _csv([*(titles or [""]), *[""] * 6][:len(headers)], [
        headers, *([*row, "否" if extra == "是否信用卡交易" else ""][:len(headers)] for row in WAGES)]))
    assert not {(DEBIT, SHOP, "3000.00"), (SHOP, DEBIT, "500.00"), (SHOP, DEBIT, "20.00")} & set(_money_flows(client, case_id))


def test_a_bill_titles_its_own_part_of_a_sheet(client, make_case):
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "币种", "摘要"]
    bill = [["2026-01-05 10:00:00", CARD, SHOP, "75.00", "CNY", "消费"], ["2026-01-06 09:00:00", CARD, SHOP, "-15.00", "CNY", "合成"]]
    pad = [""] * 5
    case_id = make_case("two parts")
    _import(client, case_id, "parts.csv", _csv(["信用卡账单（合成）", *pad], [headers, *bill, ["储蓄卡交易明细（合成）", *pad], headers, *WAGES]))
    assert not {(DEBIT, SHOP, "3000.00"), (SHOP, DEBIT, "500.00"), (SHOP, DEBIT, "20.00")} & set(_money_flows(client, case_id))


def _way(client, make_case, name, headers, rows, title=None):
    """(money in?, amount) of every booked row, and the records."""
    case_id = make_case(name)
    raw = _csv([title, *[""] * (len(headers) - 1)], [headers, *rows]) if title else _csv(headers, rows)
    view, _ = _import(client, case_id, "table.csv", raw)
    own = {row[headers.index(next(name for name in headers if name in {"本方账号", "卡号"}))] for row in rows}
    return [(payee in own, amount) for payer, payee, amount in _money_flows(client, case_id)], _records(client, case_id, view)


def test_a_bill_worded_in_its_description_alone_is_never_turned_round(client, make_case):
    headers = [name for name in BILL if name != "交易类型"]
    flows, records = _way(client, make_case, "r1", headers, [
        ["合成客户", CARD, day, day, words, "人民币元", amount, "合成商户", ""]
        for day, words, amount in (("20260105", "消费", "75.00"), ("20260106", "消费", "30.00"), ("20260108", "退货", "-15.00"))])
    assert flows == []


def test_a_summary_word_does_not_outweigh_the_banks_own_type(client, make_case):
    for words in ("收款", "入账", "薪", "转入"):
        flows, _ = _read(client, make_case, f"r2 {words}", _bill([
            ("20260105", f"合成{words}", "75.00", "消费"), ("20260106", "合成乙", "30.00", "消费"), ("20260108", "合成甲", "-15.00", "退货退税")]))
        assert sorted(flows) == [(False, "15.00"), (True, "30.00"), (True, "75.00")], words


LEDGER = ["交易时间", "本方账号", "对方账号", "交易金额", "币种", "交易类型"]


def test_an_ordinary_ledger_keeps_its_signs(client, make_case):
    for name, rows, booked in (
            ("wages", (("3000.00", "工资"), ("-200.00", "转账"), ("-50.00", "转账"), ("12.00", "消费")),
             [(False, "200.00"), (False, "50.00"), (True, "12.00"), (True, "3000.00")]),
            ("named", (("500.00", "转账 付款人:李四"), ("-200.00", "转账 收款人:张三")), [(False, "200.00"), (True, "500.00")])):
        flows, _ = _way(client, make_case, f"r3 {name}", LEDGER, [
            [f"2026-01-0{day} 10:00:00", DEBIT, SHOP, amount, "CNY", kind] for day, (amount, kind) in enumerate(rows, 1)])
        assert sorted(flows) == booked, name


def test_the_balance_of_a_contract_account_says_what_the_signs_mean(client, make_case):
    """合约账户余额 is the balance of the account: with it a table under a card number needs no other word."""
    headers = ["合约编号", "卡号", "客户名称", "交易日期", "交易时间", "交易金额", "合约账户余额", "对手账号", "对手方客户名称"]
    flows, records = _way(client, make_case, "contract balance", headers, [
        ["SYN-1", DEBIT, "合成客户", "20260105", "100000", "500.00", "500.00", SHOP, "合成甲"], ["SYN-1", DEBIT, "合成客户", "20260106", "100000", "-120.00", "380.00", SHOP, "合成乙"],
        ["SYN-1", DEBIT, "合成客户", "20260107", "100000", "-80.00", "300.00", SHOP, "合成丙"]])
    assert sorted(flows) == [(False, "120.00"), (False, "80.00"), (True, "500.00")]
    assert not any("amount_sign_question" in item["details"] for item in records.values())


def test_a_contract_balance_beside_the_accounts_own_gives_way(client, make_case):
    headers = ["卡号", "客户名称", "交易日期", "交易时间", "交易金额", "账户余额", "合约账户余额", "对手账号"]
    flows, _ = _way(client, make_case, "two balances", headers, [
        [DEBIT, "合成客户", "20260105", "100000", "500.00", "500.00", "9500.00", SHOP], [DEBIT, "合成客户", "20260106", "100000", "-120.00", "380.00", "9380.00", SHOP],
        [DEBIT, "合成客户", "20260107", "100000", "-80.00", "300.00", "9300.00", SHOP]])
    assert sorted(flows) == [(False, "120.00"), (False, "80.00"), (True, "500.00")]


def test_a_reversal_without_its_original_in_a_bill_counts_by_its_sign(client, make_case):
    flows, records = _read(client, make_case, "r4", _bill([
        ("20260105", "合成甲", "75.00", "消费"), ("20260106", "合成乙", "30.00", "消费"), ("20260107", "合成丙", "-99.00", "消费撤销"),
        ("20260108", "合成甲", "-15.00", "退货退税"), ("20260109", "合成丁", "9.00", "退货撤销")]))
    assert sorted(flows) == [(False, "15.00"), (False, "99.00"), (True, "30.00"), (True, "75.00"), (True, "9.00")]


def test_a_header_printed_again_over_purchases_alone(client, make_case):
    first = _bill([("20260105", "合成甲", "75.00", "消费"), ("20260108", "合成甲", "-15.00", "退货退税")])
    second = _bill([("20260109", "合成乙", "30.00", "消费"), ("20260110", "合成丙", "20.00", "消费")])
    if second.startswith(b"\xef\xbb\xbf"):
        second = second[3:]
    flows, _ = _read(client, make_case, "r5", first + second)
    assert sorted(flows) == [(False, "15.00"), (True, "20.00"), (True, "30.00"), (True, "75.00")]


def test_an_owed_balance_beside_a_minus_without_words(client, make_case):
    headers = ["交易时间", "卡号", "对方账号", "交易金额", "币种", "交易类型", "余额"]
    flows, _ = _way(client, make_case, "r6", headers, [
        ["2026-01-05 10:00:00", CARD, SHOP, "75.00", "CNY", "消费", "75.00"], ["2026-01-06 10:00:00", CARD, SHOP, "30.00", "CNY", "消费", "105.00"],
        ["2026-01-07 10:00:00", CARD, SHOP, "20.00", "CNY", "消费", "125.00"], ["2026-01-08 10:00:00", CARD, SHOP, "10.00", "CNY", "消费", "135.00"],
        ["2026-01-09 10:00:00", CARD, SHOP, "-15.00", "CNY", "", "120.00"]])
    assert sorted(flows) == [(False, "10.00"), (False, "20.00"), (False, "30.00"), (False, "75.00"), (True, "15.00")]


def test_a_card_action_against_its_sign_follows_the_reversed_chain_or_the_channel(client, make_case):
    case_id = make_case("F53 card conflict")
    rows = [["信用卡账单（合成）", "", "", "", "", "", ""],
            ["交易时间", "本方账号", "对方账号", "交易金额", "币种", "摘要", "余额"],
            ["2026-01-05 10:00:00", CARD, SHOP, "75.00", "CNY", "消费", "75.00"],
            # 消费 written negative: the action and the sign disagree. The card
            # balance (owed) fell by 20, so the card account received 20.
            ["2026-01-05 11:00:00", CARD, SHOP, "-20.00", "CNY", "消费", "55.00"],
            ["2026-01-05 12:00:00", CARD, SHOP, "-5.00", "CNY", "消费", ""]]
    view, job = _import(client, case_id, "card-conflict.csv", _csv(rows[0], rows[1:]))
    records = _records(client, case_id, view)
    assert records[4]["details"]["direction_basis"] == "source_running_balance"
    # Nothing but the word tells how the last row moved: it counts so, and the bill asks one question.
    assert records[5]["disposition"] == "imported" and records[5]["details"]["direction_basis"] == "source_card_action"
    assert sum("amount_sign_question" in record["details"] for record in records.values()) >= 1
    assert sorted(_money_flows(client, case_id)) == [(CARD, SHOP, "5.00"), (CARD, SHOP, "75.00"), (SHOP, CARD, "20.00")]


def test_x06_a_usd_purchase_booked_in_cny_counts_once_in_cny(client, make_case):
    case_id = make_case("F53 X06")
    headers = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "交易流水号", "入账金额", "入账币种"]
    view, job = _import(client, case_id, "x06.csv", _csv(headers, [
        ["2026-01-05 10:00:00", "SYN-SRC", "000123", "出", "10.00", "USD", "SYN-X", "71.20", "CNY"]]))
    assert job["result"]["ok"] == 1
    assert _money_flows(client, case_id) == [("SYN-SRC", "000123", "71.20")]
    assert _totals(_stats(client, case_id)) == {"CNY": "71.20"}
    details = _records(client, case_id, view)[2]["details"]
    assert (details["source_transaction_amount"], details["source_transaction_currency"]) == ("10.00", "USD")
    from test_mirror_pending_groups import export_import
    _, restored = export_import(client, case_id)
    assert _totals(_stats(client, restored)) == {"CNY": "71.20"}


def test_a_single_amount_and_currency_pair_is_unchanged(client, make_case):
    case_id = make_case("F53 single pair")
    headers = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "交易流水号"]
    _import(client, case_id, "single.csv", _csv(headers, [
        ["2026-01-05 10:00:00", "SYN-SRC", "000123", "出", "10.00", "USD", "SYN-X"]]))
    assert _money_flows(client, case_id) == [("SYN-SRC", "000123", "10.00")]
    assert _totals(_stats(client, case_id)) == {"USD": "10.00"}
