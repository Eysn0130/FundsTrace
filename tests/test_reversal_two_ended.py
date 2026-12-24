"""冲正 in a table that writes the payer and the payee of every row (2026-12-24)."""
import pytest

from test_amount_direction_rules import A, B, C
from test_reversal_needs_evidence import _read

HEADERS = ["交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种", "交易流水号", "摘要"]


def _rows(*rows):
    return [[clock if clock.startswith("20") else f"2030-06-01 {clock}", payer, payee, amount, "CNY", number, text]
            for clock, payer, payee, amount, number, text in (
                ("08:00:00", C, A, "5.00", "SYN-LONG-1", "转账"), *rows, ("2030-06-09 09:00:00", A, C, "1.00", "SYN-LONG-9", "转账"))]


PAID = ("09:00:00", A, B, "20.00", "SYN-LONG-7", "转账")


@pytest.mark.parametrize("why,rows,pair", [
    ("the ends copied", [PAID, ("09:00:40", A, B, "20.00", "SYN-LONG-7", "冲正")], {3, 4}),
    ("the ends turned", [PAID, ("09:00:40", B, A, "20.00", "", "冲正")], {3, 4}),
    ("a minus", [PAID, ("09:00:40", A, B, "-20.00", "", "冲正")], {3, 4}),
    ("the nearest of the day", [PAID, ("09:10:00", A, B, "20.00", "SYN-LONG-8", "转账"), ("09:20:00", B, A, "20.00", "", "冲正")], {4, 5}),
    ("the number before the nearest", [PAID, ("09:10:00", A, B, "20.00", "SYN-LONG-8", "转账"),
                                       ("09:20:00", B, A, "20.00", "SYN-LONG-7", "冲正")], {3, 5}),
    ("the number the text names", [PAID, ("09:10:00", A, B, "20.00", "SYN-LONG-8", "转账"),
                                   ("09:20:00", B, A, "20.00", "", "冲正 原交易流水号：SYN-LONG-7")], {3, 5}),
    ("the only one, days before", [PAID, ("2030-06-05 09:00:00", B, A, "20.00", "", "冲正")], {3, 4}),
    ("a minus past a payment back", [PAID, ("09:10:00", B, A, "20.00", "", "转账"), ("09:20:00", A, B, "-20.00", "", "冲正")], {3, 5}),
])
def test_a_reversal_takes_its_original_out_with_it(client, make_case, why, rows, pair):
    paired, flows, records = _read(client, make_case, _rows(*rows), HEADERS)
    assert paired == pair and len(flows) == len(rows), why
    first, last = sorted(pair)
    assert [records[row]["details"]["reversal_role"] for row in (first, last)] == ["reversed", "reversal"], why
    assert [records[row]["details"]["reversal_pair_row"] for row in (first, last)] == [str(last), str(first)], why


@pytest.mark.parametrize("why,rows", [
    ("nothing before it", [("09:00:40", B, A, "20.00", "", "冲正")]),
    ("other ends", [PAID, ("09:00:40", C, A, "20.00", "", "冲正")]),
    ("another amount", [PAID, ("09:00:40", B, A, "21.00", "", "冲正")]),
    ("rows of both ways", [PAID, ("09:10:00", B, A, "20.00", "", "转账"), ("09:20:00", A, B, "20.00", "", "冲正")]),
    ("two of earlier days", [PAID, ("09:10:00", A, B, "20.00", "", "转账"), ("2030-06-05 09:00:00", B, A, "20.00", "", "冲正")]),
    ("before the payment", [("08:30:00", B, A, "20.00", "", "冲正"), PAID]),
])
def test_an_unproven_one_counts_and_is_marked(client, make_case, why, rows):
    paired, flows, records = _read(client, make_case, _rows(*rows), HEADERS)
    assert not paired and len(flows) == len(rows) + 2, why
    [marked] = [row for row, record in records.items() if "reversal_role" in record["details"]]
    assert "possible_reversal_pair" in records[marked]["details"], why


def test_without_the_word_both_rows_count(client, make_case):
    paired, flows, records = _read(client, make_case, _rows(PAID, ("09:00:40", B, A, "20.00", "SYN-LONG-7", "退款")), HEADERS)
    assert not paired and len(flows) == 4 and not any("reversal_role" in record["details"] for record in records.values())
