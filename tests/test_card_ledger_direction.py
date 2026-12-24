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
    assert {item["details"]["direction_basis"] for item in records} == {"source_card_sign"}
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
    outflow. The signed header keeps "positive is income" there; under an
    ordinary header 还款 never supports that, so the plus sign is not written
    and the decision channel has the row."""
    for index, (heading, booked) in enumerate((("带符号交易金额", [(DEBIT, CARD, "500.00"), (SHOP, DEBIT, "3000.00")]),
                                               ("交易金额", [(DEBIT, CARD, "500.00")]))):
        case_id = make_case(f"F53 debit {index}")
        headers = ["交易时间", "本方账号", "对方账号", heading, "币种", "摘要"]
        view, job = _import(client, case_id, "debit.csv", _csv(headers, [
            ["2026-01-05 10:00:00", DEBIT, SHOP, "+3000.00", "CNY", "工资"],
            ["2026-01-06 09:00:00", DEBIT, CARD, "-500.00", "CNY", "信用卡还款"]]))
        assert _money_flows(client, case_id) == booked
        assert "source_book_kind" not in {key for item in _records(client, case_id, view).values()
                                          for key in item["details"]}


def _statement(client, make_case, name, rows, balance=False):
    case_id = make_case(name)
    headers = ["交易时间", "本方账号", "对方账号", "交易金额", "币种", "摘要", *(["余额"] if balance else [])]
    body = [["信用卡账单（合成）", *[""] * (len(headers) - 1)], headers,
            *([f"2026-01-{day:02} 10:00:00", CARD, SHOP, row[0], "CNY", *row[1:]] for day, row in enumerate(rows, 5))]
    view, _ = _import(client, case_id, "card.csv", _csv(body[0], body[1:]))
    return _money_flows(client, case_id), _records(client, case_id, view)


def test_a_summary_never_turns_a_card_sign(client, make_case):
    """User ruling of 2026-12-24: the parties write the summary, so the sign stands against 消费.

    The balance owed fell by 20 beside -20.00, which proves what a minus is in
    this book: money received. The last row has no balance and reads the same.
    """
    flows, records = _statement(client, make_case, "F53 card conflict", [
        ("75.00", "消费", "75.00"), ("-20.00", "消费", "55.00"), ("-5.00", "消费", "")], balance=True)
    assert flows == [(CARD, SHOP, "75.00"), (SHOP, CARD, "20.00"), (SHOP, CARD, "5.00")]
    assert records[5]["details"]["direction_basis"] == "source_card_sign"


def test_a_summary_alone_states_no_direction(client, make_case):
    """No flag and no minus anywhere: 消费 and 还款 are only words, and every row waits for a decision."""
    flows, records = _statement(client, make_case, "F53 words alone", [("75.00", "消费"), ("40.00", "还款"), ("6.00", "消费")])
    assert flows == []
    assert all(records[row]["disposition"] == "unresolved" and "amount_sign_question" in records[row]["details"]
               for row in (3, 4, 5))


def test_a_card_that_writes_payments_minus_waits_or_follows_its_balances(client, make_case):
    """Payments minus and repayments plus, against the usual notation: undecided on the words, decided by the balances."""
    rows = [("-75.00", "消费"), ("-30.00", "消费"), ("100.00", "还款"), ("-12.00", "消费")]
    flows, records = _statement(client, make_case, "F53 deposit signs", rows)
    assert flows == []
    assert all("amount_sign_question" in records[row]["details"] for row in (3, 4, 5, 6))
    owed = ["75.00", "105.00", "5.00", "17.00"]
    for name, balances in (("owed", owed), ("below zero", [f"-{value}" for value in owed])):
        flows, _ = _statement(client, make_case, f"F53 {name}", [(*row, value) for row, value in zip(rows, balances)], balance=True)
        # The first row has no balance before it: the notation the other three prove reads it too.
        assert flows == sorted([(CARD, SHOP, "75.00"), (CARD, SHOP, "30.00"), (SHOP, CARD, "100.00"), (CARD, SHOP, "12.00")])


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
