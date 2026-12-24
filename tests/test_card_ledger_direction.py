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
    assert (records[5]["disposition"], "amount_sign_question" in records[5]["details"]) == ("unresolved", True)
    assert _money_flows(client, case_id) == [(CARD, SHOP, "75.00"), (SHOP, CARD, "20.00")]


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
