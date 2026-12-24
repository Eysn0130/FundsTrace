"""Money taken back under the flag of the payment (2026-12-24): a reversal where the table names one, and the
balances find what it takes back; else both rows count, the second as the money moved."""

import random

import pytest

from app import table_import
from test_amount_direction_rules import A, B, C, _csv, _import, _money_flows, _records

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "摘要"]
D, LONG = "0000SYND", "SYN-LONG-"


def _row(clock, party, amount, flag, balance, number="", text="转账", own=A):
    return [clock if clock.startswith("2030") or not clock else f"2030-06-01 {clock}", own, party, amount, flag, balance, "CNY", number, text]


def _ledger(level, *rows, after=None):
    """Forty plain payments down to ``level``, the rows, and three payments from ``after`` on."""
    before = [_row(f"2030-05-{1 + n // 2:02d} {8 + n % 2:02d}:00:00", D, "1.00", "出", f"{level + 39 - n}.00", f"SYN-PAD-{n}")
              for n in range(40)]
    behind = [] if after is None else [
        _row(f"2030-06-1{n} 08:00:00", D, "1.00", "出", f"{after - 1 - n}.00", f"SYN-TAIL-{n}") for n in range(3)]
    return [*before, *rows, *behind]


def _parse(table, headers=HEADERS):
    """{source row: (reason, (payer, payee, amount) or None, details)}"""
    plan = table_import.parse(_csv(headers, table), suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: (row["payer_account"], row["payee_account"], str(row["amount"])) for row in plan["rows"]}
    return {record["source_row"]: (record["reason_code"], flows.get(record["record_no"]), record["details"])
            for record in plan["records"]}


def _read(level, *rows, after=None, headers=HEADERS):
    """({which of the rows are pairs: their partner}, the flows of the others, details), rows counted from one."""
    read = _parse(_ledger(level, *rows, after=after), headers)
    assert all(read[row][1] == (A, D, "1.00") for row in range(2, 42)), "the plain rows read otherwise"
    mine = {row - 41: value for row, value in read.items() if 41 < row <= 41 + len(rows)}
    return ({row: int(details["reversal_pair_row"]) - 41 for row, (reason, _, details) in mine.items() if reason == "reversal_pair"},
            {row: flow for row, (_, flow, _) in mine.items() if flow}, {row: details for row, (*_, details) in mine.items()})


PAID = _row("09:00:00", B, "20.00", "出", "80.00", LONG + "1")
OUT, BACK = (A, B, "20.00"), (B, A, "20.00")


def _back(clock="09:00:40", party=B, amount="20.00", flag="出", balance="100.00", number=LONG + "2", text="冲正"):
    return _row(clock, party, amount, flag, balance, number, text)


RETURNS = [
    ("seconds apart", {}),
    ("with a minus", {"amount": "-20.00"}),
    ("with a minus, an hour later", {"clock": "10:00:00", "amount": "-20.00"}),
    ("one long number, an hour later", {"clock": "10:00:00", "number": LONG + "1"}),
    ("the second row names no party", {"party": ""}),
]


@pytest.mark.parametrize("why,row", [*RETURNS, ("nothing but the word", {"clock": "10:00:00"}),
                                     ("another word beside it", {"text": "付款失败冲正"})])
def test_a_row_that_names_a_reversal_takes_back_the_payment_the_balances_find(why, row):
    pairs, flows, details = _read(100, PAID, _back(**row), after=100)
    assert pairs == {1: 2, 2: 1} and not flows, why
    assert [details[row]["reversal_role"] for row in (1, 2)] == ["reversed", "reversal"]


@pytest.mark.parametrize("why,row", RETURNS)
@pytest.mark.parametrize("text", ["转账", "退款"])
def test_a_row_that_names_none_is_no_reversal_and_counts_as_the_money_moved(why, row, text):
    pairs, flows, details = _read(100, PAID, _back(**row, text=text), after=100)
    assert not pairs and flows == {1: OUT, 2: BACK if row.get("party", B) else ("", A, "20.00")}, why
    assert details[2]["direction_basis"] == "source_running_balance"
    assert not {"possible_reversal_pair", "reversal_role", "reversal_note"} & (details[1].keys() | details[2].keys())


def test_money_received_and_taken_back():
    received = _row("09:00:00", B, "20.00", "进", "120.00")
    pairs, flows, _ = _read(100, received, _back(flag="进"), after=100)
    assert pairs == {1: 2, 2: 1} and not flows
    pairs, flows, _ = _read(100, received, _back(flag="进", text="转账"), after=100)
    assert not pairs and flows == {1: BACK, 2: OUT}


def test_the_second_row_may_end_the_ledger_and_the_table_may_run_backwards():
    assert _read(100, PAID, _back())[0] == {1: 2, 2: 1}
    read = _parse(_ledger(100, PAID, _back(), after=100)[::-1])
    assert [row for row, (reason, *_) in read.items() if reason == "reversal_pair"] == [5, 6]


def test_payments_tried_again_until_one_holds():
    def rows(text):
        return [_row(f"09:00:{5 * n:02d}", B, "20.00", "出", *(("80.00",) if n % 2 == 0 else ("100.00", "", text))) for n in range(7)]
    pairs, flows, _ = _read(100, *rows("冲正"), after=80)
    assert len(pairs) == 6 and list(flows.values()) == [OUT]
    pairs, flows, _ = _read(100, *rows("转账"), after=80)
    assert not pairs and [flows[row] for row in range(1, 8)] == [OUT, BACK, OUT, BACK, OUT, BACK, OUT]


def test_a_failed_payment_tried_again_on_one_date():
    """No clock tells which of the two like payments failed; one of them counts either way."""
    rows = [_row("2030-06-01", B, amount, "出", balance, "SYN-BATCH-1", text) for amount, balance, text in (
        ("20.00", "80.00", "转账"), ("-20.00", "100.00", "冲正"), ("20.00", "80.00", "转账"))]
    pairs, flows, _ = _read(100, *rows, after=80)
    assert len(pairs) == 2 and list(flows.values()) == [OUT]


def test_a_transfer_and_its_fee_returned_together():
    pairs, flows, _ = _read(100, PAID, _row("09:00:00", "", "2.00", "出", "78.00", "", "手续费"),
                            _row("09:00:20", "", "2.00", "出", "80.00", "", "冲正手续费"), _back("09:00:20"), after=100)
    assert pairs == {1: 4, 4: 1, 2: 3, 3: 2} and not flows


LI = _row("09:00:20", C, "20.00", "出", "60.00", LONG + "4")


@pytest.mark.parametrize("why,level,rows,after,flows", [
    ("the ledger as written closes", 100, [PAID, _back(balance="60.00")], 60, {1: OUT, 2: OUT}),
    ("what came between stands in the table", 100, [PAID, _row("09:00:20", C, "40.00", "进", "120.00"), _back()], 100,
     {1: OUT, 2: (C, A, "40.00"), 3: OUT}),
    ("its balance is blank", 100, [PAID, _row("09:00:20", C, "40.00", "进", ""), _back()], 100,
     {1: OUT, 2: (C, A, "40.00"), 3: OUT}),
    ("two rows of no known account stand between by the clock", 100, [
        PAID, _back("09:01:30"), _row("09:00:20", C, "20.00", "进", "", own=""), _row("09:00:50", C, "20.00", "进", "", own="")],
     100, {1: OUT, 2: OUT}),
    ("another party", 100, [PAID, _back(party=C)], 100, {1: OUT, 2: (C, A, "20.00")}),
    ("nothing but the balances", 100, [PAID, _back("10:00:00", text="转账")], 100, {1: OUT, 2: OUT}),
    ("a counter for a number", 100, [[*PAID[:7], "000123", "转账"], _back("10:00:00", number="000123", text="转账")], 100,
     {1: OUT, 2: OUT}),
    ("rows left out elsewhere", 100, [_row("08:00:00", C, "7.00", "出", "93.00"), _row("08:10:00", C, "7.00", "出", "60.00"),
                                      _row("09:00:00", B, "20.00", "出", "40.00"), _back(balance="60.00", text="转账")], 60,
     {1: (A, C, "7.00"), 2: (A, C, "7.00"), 3: OUT, 4: OUT}),
])
def test_what_the_balances_do_not_show_stands_as_written(why, level, rows, after, flows):
    pairs, booked, _ = _read(level, *rows, after=after)
    assert not pairs and booked == flows, why


def test_a_minus_with_no_payment_before_it_counts_as_received():
    """Whatever its summary says, nothing in the table was taken back."""
    pairs, flows, _ = _read(100, _back(amount="-20.00", balance="120.00", text="退款"), after=120)
    assert not pairs and flows == {1: BACK}


def test_a_number_of_a_batch_is_no_witness():
    """Many exports write one number on every row of a batch: without a word the flag stands."""
    batch = LONG + "7"
    def rows(text):
        return [[*PAID[:7], batch, "转账"], _row("09:30:00", C, "2.00", "出", "78.00", batch),
                _row("09:40:00", C, "2.00", "进", "80.00"), _back("10:00:00", number=batch, text=text)]
    pairs, flows, details = _read(100, *rows("转账"), after=100)
    assert not pairs and flows == {1: OUT, 2: (A, C, "2.00"), 3: (C, A, "2.00"), 4: OUT}
    assert not {"possible_reversal_pair", "reversal_role", "reversal_note"} & details[4].keys()
    assert _read(100, *rows("冲正"), after=100)[0] == {1: 4, 4: 1}


def test_a_reversal_without_a_party_takes_back_the_nearest_payment_the_balances_allow():
    assert _read(100, PAID, LI, _back(party="", balance="80.00"), after=80)[0] == {2: 3, 3: 2}
    # Two payments of one moment are as likely: 2+1 is asked.
    pairs, flows, details = _read(100, PAID, [PAID[0], *LI[1:]], _back(party="", balance="80.00"), after=80)
    assert not pairs and flows == {1: OUT, 2: (A, C, "20.00"), 3: ("", A, "20.00")}
    assert details[3]["reversal_role"] == "reversal" and "possible_reversal_pair" in details[3]
    # Once it names the payment, only that one fits, and the balance does not say so.
    pairs, *_ = _read(100, PAID, LI, _back(party="", balance="80.00", text=f"冲正，原交易流水号：{LONG}1"), after=80)
    assert 2 not in pairs


@pytest.mark.parametrize("clock", ["2030-06-04", "2030-06-04 09:00:00"])
def test_a_payment_taken_back_first_and_another_paid_anew(clock):
    """One date or second: the balances say the money came back first, so the later payment stands."""
    pairs, flows, _ = _read(100, [clock[:8] + "01" + clock[10:], *PAID[1:]], _row(clock, "", "-20.00", "出", "100.00", LONG + "3", "冲正"),
                            _row(clock, C, "20.00", "出", "80.00", LONG + "4"), after=80)
    assert 3 not in pairs and flows[3] == (A, C, "20.00")


def test_the_balance_a_row_states_before_itself_speaks_against_a_return():
    headers = [*HEADERS[:5], "交易前余额", *HEADERS[5:]]
    rows = [[*row[:5], before, *row[5:]] for row, before in zip(
        _ledger(100, PAID, _back(text="转账"), after=100), [*(f"{140 - n}.00" for n in range(40)), "100.00", "120.00", "100.00", "99.00", "98.00"])]
    read = _parse(rows, headers)
    assert [read[row][1] for row in (42, 43)] == [OUT, OUT]


def test_a_run_of_rows_printed_again_reads_as_its_first():
    body = _ledger(100, PAID, _back(), after=100)
    read = _parse(body * 3)
    size = len(body)
    assert [row for row, (reason, *_) in read.items() if reason == "reversal_pair"] == [
        row + size * n for n in range(3) for row in (42, 43)]
    assert [int(read[row][2]["reversal_pair_row"]) - row for row in (42, 43, 42 + size, 43 + size)] == [1, -1, 1, -1]


def test_a_reversal_in_an_expense_column_takes_back_its_payment():
    headers = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "余额", "交易币种", "交易流水号", "摘要"]
    read = _parse([[*row[:3], "", row[3], *row[5:]] for row in _ledger(100, PAID, _back(), after=100)], headers)
    assert [row for row, (reason, *_) in read.items() if reason == "reversal_pair"] == [42, 43]


def test_two_payments_out_and_in_again_within_a_minute_are_no_print():
    rows = [_row("09:00:00", B, "20.00", flag, balance, "SYN-BATCH-1") for flag, balance in (("出", "80.00"), ("进", "100.00")) * 2]
    pairs, flows, _ = _read(100, *rows, after=100)
    assert not pairs and len(flows) == 4


def test_two_subaccounts_keep_two_balances():
    """A demand deposit moved whole into a time deposit of the account: nothing is taken back."""
    headers, card = [*HEADERS[:2], "本方卡号", *HEADERS[2:]], "6200000000000000019"
    rows = [[*row[:2], card + "_1", *row[2:]] for row in _ledger(100, _row("09:00:00", B, "100.00", "出", "0.00", LONG + "1"))]
    rows.append([*rows[-1][:2], card + "_2", *_row("09:00:00", B, "100.00", "出", "100.00", LONG + "1")[2:]])
    read = _parse(rows, headers)
    assert all(read[row][0] != "reversal_pair" for row in (42, 43))


@pytest.mark.parametrize("text,paired,counted", [("冲正", 8, [(C, A, "3.00")]), ("转账", 0, [OUT, BACK, (C, A, "3.00")])])
def test_several_returns_leave_the_flags_of_a_small_ledger_standing(text, paired, counted):
    """Each return stands against its flag; without them nothing does."""
    rows, level = [], 100
    for n in range(4):
        rows += [_row(f"0{n + 1}:00:00", B, "20.00", "出", f"{level - 20}.00"),
                 _row(f"0{n + 1}:00:30", B, "20.00", "出", f"{level}.00", "", text),
                 _row(f"0{n + 1}:30:00", C, "3.00", "进", f"{level + 3}.00")]
        level += 3
    pairs, flows, _ = _read(100, *rows, after=level)
    assert len(pairs) == paired and [flows[row] for row in sorted(flows)] == counted * 4


def test_the_import_keeps_both_rows_and_books_neither(client, make_case):
    case_id = make_case("Restorations")
    view, _ = _import(client, case_id, "book.csv", _csv(HEADERS, _ledger(100, PAID, _back(), after=100)))
    records = _records(client, case_id, view)
    assert {row for row, record in records.items() if record["reason_code"] == "reversal_pair"} == {42, 43}
    assert set(_money_flows(client, case_id)) == {(A, D, "1.00")}


def test_random_ledgers_without_a_return_lose_no_payment():
    """Rows left out at random, small amounts, one number on many rows: no two payments are ever one taken back
    under a flag alone."""
    for seed in range(12):
        chance, level, table, moment = random.Random(seed), 5000, [], 0
        for n in range(150):
            moment += chance.choice((5, 20, 45, 400))
            amount, flag = chance.choice((10, 20, 20, 40)), chance.choice("出出进")
            level += amount if flag == "进" else -amount
            if chance.random() < .97:
                table.append(_row(f"2030-06-01 {moment // 3600:02d}:{moment % 3600 // 60:02d}:{moment % 60:02d}", chance.choice((B, C, "")),
                                  f"{amount}.00", flag, f"{level}.00", "" if chance.random() < .4 else f"SYN-{n:07d}"))
        read = _parse(table)
        assert all(reason == "transaction_valid" for reason, *_ in read.values()), seed
        assert all((flow[0] == A) == (table[row - 2][4] == "出") for row, (_, flow, _) in read.items()), seed


@pytest.mark.parametrize("carrier", ["csv", "zip"])
@pytest.mark.parametrize("words,paired", [("代付失败冲正", True), ("冲正退款", True), ("代付", False), ("退款", False)])
def test_a_complete_32_column_table_reads_its_words_alike(client, make_case, carrier, words, paired):
    """The strict pairing refuses a row for another word before it reads the original: that proves nothing."""
    from test_review_direction_fixes import _raw_flows, _strict_import, _strict_pair_rows
    from test_table_cancellations import source
    body, package = source(_strict_pair_rows(**{"摘要说明": words, "交易流水号": "SYN-BACK"}), path="table.csv")
    case_id = make_case(f"Restorations {carrier}")
    view, _ = _strict_import(client, case_id, carrier, body, package)
    records = _records(client, case_id, view)
    assert ({records[row]["reason_code"] for row in (3, 4)} == {"reversal_pair"}) is paired
    assert _raw_flows(client, case_id) == [*(() if paired else [("SYN-COUNTER", "SYN-OWN", "10.00")]), ("SYN-OWN", "SYN-COUNTER", "1.00"),
                                           *(() if paired else [("SYN-OWN", "SYN-COUNTER", "10.00")])]


def test_a_complete_32_column_table_keeps_what_the_strict_pairing_found_against_a_pair(client, make_case):
    from test_review_direction_fixes import _raw_flows, _strict_import, _strict_pair_rows
    from test_table_cancellations import source
    body, package = source(_strict_pair_rows(**{"交易对手账卡号": "SYN-ELSE"}), path="table.csv")
    case_id = make_case("Restorations strict refusal")
    view, _ = _strict_import(client, case_id, "csv", body, package)
    assert "reversal_pair" not in {record["reason_code"] for record in _records(client, case_id, view).values()}
    assert len(_raw_flows(client, case_id)) == 3
