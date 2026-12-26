"""退款 in a summary or a remark decides no direction (ruling of 2026-12-24, after the maintainer's that they never
change an amount): the balance does, else the flag."""
import pytest

from test_amount_direction_rules import A, B, C
from test_reversal_needs_evidence import _read

HEADERS = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "余额", "交易币种", "交易流水号", "交易类型", "摘要"]


def _table(*rows):
    return [[f"2030-06-01 {hour:02d}:00:00", A, other, amount, flag, balance, "CNY", f"SYN-LONG-{hour}", kind, text]
            for hour, (other, amount, flag, balance, kind, text) in enumerate(rows, 1)]


OPEN = [(C, "100.00", "进", "100.00", "", "转账"), (B, "20.00", "出", "80.00", "", "转账"), (B, "5.00", "出", "75.00", "", "转账")]


def _last(client, make_case, name, *rows):
    _, _, records = _read(client, make_case, _table(*OPEN, *rows), HEADERS, name)
    record = records[max(records)]
    return record["reason_code"], record["details"].get("resolved_direction")


@pytest.mark.parametrize("rows", [
    [(B, "-7.00", "出", "", "", "{}")],
    [(B, "-7.00", "出", "82.00", "", "{}"), (B, "-8.00", "出", "", "", "{}")],
    [(B, "-7.00", "出", "82.00", "", "退款"), (B, "-8.00", "出", "90.00", "", "退款"), (B, "-9.00", "出", "", "", "{}")],
    [(B, "-20.00", "出", "", "", "{}")],
    [(B, "7.00", "出", "", "", "{}")],
])
def test_a_row_no_balance_proves_reads_alike_with_the_word_and_without(client, make_case, rows):
    read = [_last(client, make_case, word, *([(*row[:5], row[5].format(word)) for row in rows])) for word in ("转账", "退款")]
    assert read[0] == read[1]


def test_without_a_balance_the_flag_stands(client, make_case):
    rows = [[*row[:5], "", *row[6:]] for row in _table(*OPEN, (B, "-7.00", "出", "", "", "退款"))]
    _, flows, records = _read(client, make_case, rows, HEADERS)
    assert records[5]["disposition"] == "imported" and len(flows) == 4
    assert (A, B, "7.00") in flows


@pytest.mark.parametrize("word", ["转账", "退款"])
@pytest.mark.parametrize("why,others", [("every 出 bears a minus", "-"), ("this one alone does", "")])
def test_a_minus_beside_out_is_a_payment_whichever_way_the_table_writes_the_others(client, make_case, why, others, word):
    """The sign and the flag agree (maintainer, 2026-12-04), and no payment of the amount stands before it."""
    rows = [[*row[:3], others + row[3] if row[4] == "出" else row[3], row[4], "", *row[6:]] for row in _table(*OPEN)]
    rows += [[*row[:5], "", *row[6:]] for row in _table(*OPEN, (B, "-7.00", "出", "", "", word))[-1:]]
    _, flows, records = _read(client, make_case, rows, HEADERS)
    assert records[5]["disposition"] == "imported" and (A, B, "7.00") in flows, why


@pytest.mark.parametrize("word", ["转账", "退款"])
def test_a_minus_no_balance_reaches_follows_those_of_its_ledger_the_balances_prove(client, make_case, word):
    """Two other 出 with a minus were money back by their balances, and none was paid out: the word is not asked."""
    rows = _table(*OPEN, (B, "-7.00", "出", "82.00", "", "退款"), (C, "3.00", "出", "79.00", "", "转账"), (B, "-8.00", "出", "87.00", "", "退款"),
                  (C, "1.00", "出", "86.00", "", "转账"), (B, "-9.00", "出", "", "", word))
    _, flows, records = _read(client, make_case, rows, HEADERS)
    assert (B, A, "9.00") in flows and records[9]["details"]["direction_basis"] == "source_flagged_negative_balance_chain"


def test_the_balance_reads_a_refund_as_received(client, make_case):
    _, flows, _ = _read(client, make_case, _table(*OPEN, (B, "-7.00", "出", "82.00", "", "退款"), (C, "1.00", "出", "81.00", "", "转账")), HEADERS)
    assert (B, A, "7.00") in flows


def test_in_the_banks_own_kind_of_posting_the_word_decides_nothing_either(client, make_case):
    """A refund is a payment of its own: its flag says which way (ruling of 2026-12-24)."""
    rows = [[*row[:5], "", *row[6:]] for row in _table(*OPEN, (B, "-7.00", "出", "", "退款", ""))]
    _, flows, records = _read(client, make_case, rows, HEADERS)
    assert records[5]["disposition"] == "imported" and (A, B, "7.00") in flows


@pytest.mark.parametrize("why,rows", [
    ("one day without clocks", [("2030-06-01", "56.00", "出", "944.00", "转账"), ("2030-06-01", "-5.00", "出", "949.00", "退款"),
                                ("2030-06-01", "22.00", "出", "", "转账"), ("2030-06-02", "60.00", "出", "", "转账"), ("2030-06-02", "43.00", "出", "824.00", "转账")]),
    ("the next balance says so", [("2030-06-01 09:00:00", "20.00", "进", "5020.00", "转账"), ("2030-06-01 10:00:00", "44.00", "出", "4976.00", "转账"),
                                  ("2030-06-01 11:00:00", "-8.00", "出", "", "退款"), ("2030-06-01 12:00:00", "55.00", "进", "5039.00", "转账")]),
    ("its own balance says so past one left blank", [
        ("2030-06-01 09:00:00", "20.00", "进", "5020.00", "转账"), ("2030-06-01 10:00:00", "44.00", "出", "", "转账"),
        ("2030-06-01 11:00:00", "-8.00", "出", "4984.00", "退款"), ("2030-06-01 12:00:00", "55.00", "进", "5039.00", "转账")]),
])
def test_a_refund_the_balances_about_it_say_came_in_is_not_paid_out(client, make_case, why, rows):
    table = [[clock, A, B, amount, flag, balance, "CNY", f"SYN-LONG-{at}", "", text] for at, (clock, amount, flag, balance, text) in enumerate(rows)]
    _, flows, _ = _read(client, make_case, table, HEADERS)
    refund = next(row[1].lstrip("-") for row in rows if row[-1] == "退款")
    assert (A, B, refund) not in flows, why


@pytest.mark.parametrize("word", ["转账", "退款"])
def test_a_remark_that_the_signs_are_the_other_sides_leaves_both_alike(client, make_case, word):
    """Only a line outside the postings states it for the table (ruling of 2026-12-24)."""
    headers = [*HEADERS, "备注"]
    rows = [[*row[:5], "", *row[6:], "正负号按对方视角" if at == 0 else ""] for at, row in enumerate(_table(*OPEN, (B, "-7.00", "出", "", "", word)))]
    _, flows, records = _read(client, make_case, rows, headers)
    assert records[5]["disposition"] == "imported" and (A, B, "7.00") in flows


BACK = [(B, "-7.00", "出", "82.00", "", "退款"), (C, "3.00", "出", "79.00", "", "转账"), (B, "-8.00", "出", "87.00", "", "退款")]


@pytest.mark.parametrize("why,rows,paid", [
    ("most of its payments bear a minus", [(B, f"-1{at}.00", "出", "", "", "转账") for at in range(1, 6)], "11.00"),
    ("the last balance says that all were paid", [
        *((B, f"-1{at}.00", "出", "", "", "货款") for at in range(1, 5)), (C, "1.00", "出", "36.00", "", "转账")], "11.00"),
    ("its own balance says so past one left blank", [(C, "2.00", "出", "", "", "转账"), (B, "-9.00", "出", "76.00", "", "货款")], "9.00"),
    ("the next balance says so", [(B, "-9.00", "出", "", "", "货款"), (C, "1.00", "出", "77.00", "", "转账")], "9.00"),
])
def test_a_payment_is_not_read_as_those_that_came_back(client, make_case, why, rows, paid):
    _, flows, _ = _read(client, make_case, _table(*OPEN, *BACK, *rows), HEADERS)
    assert (B, A, paid) not in flows, why


@pytest.mark.parametrize("word", ["转账", "退款"])
@pytest.mark.parametrize("why,rows", [
    ("its own balance past one left blank", [(C, "2.00", "出", "", "", "转账"), (B, "-9.00", "出", "76.00", "", "{}")]),
    ("the next balance", [(B, "-9.00", "出", "", "", "{}"), (C, "1.00", "出", "77.00", "", "转账")]),
])
def test_where_the_balances_close_with_it_paid_it_was(client, make_case, why, rows, word):
    _, flows, _ = _read(client, make_case, _table(*OPEN, *BACK, *((*row[:5], row[5].format(word)) for row in rows)), HEADERS)
    assert (A, B, "9.00") in flows, why


@pytest.mark.parametrize("words", [("退款", "退款"), ("转账", "转账"), ("转账", "退款"), ("退款", "转账")])
def test_two_open_rows_one_paid_and_one_received_count_by_their_flag_and_ask(client, make_case, words):
    """Of two alike the balances say that one was paid and one came back, not which (2026-12-25: neither is left out)."""
    open_rows = [(B, "-9.00", "出", "", "", word) for word in words]
    _, flows, records = _read(client, make_case, _table(*OPEN, *BACK, *open_rows, (C, "1.00", "出", "86.00", "", "转账"),
                                                          (C, "1.00", "出", "85.00", "", "转账")), HEADERS)
    assert flows.count((A, B, "9.00")) == 2 and (B, A, "9.00") not in flows
    assert [record["details"]["source_signed_amount"] for record in records.values()
            if "amount_sign_question" in record["details"]] == ["-9.00", "-9.00"]


@pytest.mark.parametrize("word", ["转账", "退款"])
def test_rows_that_must_all_be_paid_are(client, make_case, word):
    open_rows = [(B, f"-1{at}.00", "出", "", "", word) for at in range(1, 5)]
    _, flows, _ = _read(client, make_case, _table(*OPEN, *BACK, *open_rows, (C, "1.00", "出", "36.00", "", "转账")), HEADERS)
    assert {(A, B, f"1{at}.00") for at in range(1, 5)} <= set(flows)


@pytest.mark.parametrize("word", ["转账", "退款"])
@pytest.mark.parametrize("rows,after,paid", [(2, "74.00", 0), (3, "65.00", 0), (2, "56.00", 2)])
def test_with_no_like_row_proved_the_balances_still_speak(client, make_case, word, rows, after, paid):
    """75.00 before and 1.00 paid after: 74.00 is one 9.00 paid and one received, 65.00 two and one, 56.00 both paid.
    Which one came back nothing tells: they count by their flag, and ask (2026-12-25)."""
    table = [(C, "80.00", "进", "80.00", "", "转账"), (C, "5.00", "出", "75.00", "", "转账"),
             *[(B, "-9.00", "出", "", "", word)] * rows, (C, "1.00", "出", after, "", "转账")]
    _, flows, records = _read(client, make_case, _table(*table), HEADERS)
    assert flows.count((A, B, "9.00")) == rows and (B, A, "9.00") not in flows
    assert sum("amount_sign_question" in record["details"] for record in records.values()) == rows - paid


@pytest.mark.parametrize("word", ["转账", "退款"])
@pytest.mark.parametrize("missing", [-5000, 5000])
@pytest.mark.parametrize("every", [10, 30])
def test_a_row_left_out_leaves_the_payments_of_many_as_they_are(word, missing, every):
    """Every row is paid and each stretch between two balances lacks one posting: that is no sign of money back."""
    from decimal import Decimal
    from app import table_import
    from test_amount_direction_rules import _csv
    balance, rows = Decimal(900000), [["2030-06-01 08:00:00", A, C, "900000.00", "进", "900000.00", "CNY", "", "", "转账"]]
    for at in range(120):
        amount = Decimal(at * 37 % 101 + 1) + Decimal(at % 97) / 100
        balance -= amount - (missing if at % every == 5 else 0)
        rows.append([f"2030-06-{2 + at // 60:02d} 09:{at % 60:02d}:00", A, B, f"-{amount:.2f}", "出",
                     f"{balance:.2f}" if at % every == every - 1 else "", "CNY", "", "", word])
    plan = table_import.parse(_csv(HEADERS, rows), suffix=".csv", _amount_sign=True)
    assert len(plan["rows"]) == 121 and sum(row["payer_account"] == A for row in plan["rows"]) == 120


@pytest.mark.parametrize("word", ["转账", "退款"])
def test_balances_that_stand_before_each_posting_say_nothing_of_a_minus(client, make_case, word):
    """100.00, then each balance is the one its own posting starts from: the last, -9.00 out of 86.00, was paid."""
    rows = [(C, "50.00", "进", "50.00", "", "转账"), (B, "20.00", "出", "100.00", "", "转账"), (C, "10.00", "进", "80.00", "", "转账"),
            (B, "4.00", "出", "90.00", "", "转账"), (B, "-9.00", "出", "86.00", "", word), (C, "3.00", "进", "77.00", "", "转账")]
    _, flows, _ = _read(client, make_case, _table(*rows), HEADERS)
    assert (A, B, "9.00") in flows


def test_the_rows_between_two_balances_are_weighed_once(monkeypatch):
    from app import table_amount_sign, table_import
    from test_amount_direction_rules import _csv
    weigh, seen = table_amount_sign._Ledgers.span, []
    monkeypatch.setattr(table_amount_sign._Ledgers, "span", lambda self, rows, moved: seen.append(len(rows)) or weigh(self, rows, moved))
    rows = [["2030-06-01 08:00:00", A, C, "900000.00", "进", "900000.00", "CNY", "", "", "转账"]]
    rows += [[f"2030-06-{2 + at // 60:02d} 09:{at % 60:02d}:00", A, B, f"-{at + 1}.00", "出", "500000.00" if at % 60 == 59 else "",
              "CNY", "", "", "退款"] for at in range(600)]
    table_import.parse(_csv(HEADERS, rows), suffix=".csv", _amount_sign=True)
    assert seen == [60] * 10
