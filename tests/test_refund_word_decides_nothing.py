"""退款 in a summary or a remark decides no direction (maintainer, 2026-12-24): the balance does, else the flag."""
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


def test_the_balance_reads_a_refund_as_received(client, make_case):
    _, flows, _ = _read(client, make_case, _table(*OPEN, (B, "-7.00", "出", "82.00", "", "退款"), (C, "1.00", "出", "81.00", "", "转账")), HEADERS)
    assert (B, A, "7.00") in flows


def test_in_the_banks_own_kind_of_posting_the_word_stands(client, make_case):
    rows = [[*row[:5], "", *row[6:]] for row in _table(*OPEN, (B, "-7.00", "出", "", "退款", ""))]
    _, _, records = _read(client, make_case, rows, HEADERS)
    assert records[5]["reason_code"] == "negative_amount"
