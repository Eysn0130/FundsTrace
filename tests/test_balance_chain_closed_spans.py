"""closed_spans reads each ledger once yet answers every span as closed_rows does on its own (P0-M review):
a span at the start or end of its ledger, a neighbouring time with more than NEIGHBOUR_TIES records, and
several currencies of one account are each judged per span, never for the whole merged read."""
from datetime import datetime

from app import balance_chain
from test_proven_destinations import A, B, C, NAMES, imported

HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要"


def statement():
    """A's CNY and USD rows with chaining balances; 65 CNY receipts share 11:00."""
    lines, balances = [HEADER], {"CNY": 0, "USD": 0}
    rows = [("08:00:00", "进", 100, "CNY"), ("09:00:00", "进", 200, "CNY"), ("10:00:00", "出", 100, "CNY"),
            *[("11:00:00", "进", 1 + k, "CNY") for k in range(balance_chain.NEIGHBOUR_TIES + 1)],
            ("12:00:00", "出", 300, "CNY"), ("13:00:00", "进", 500, "CNY"),
            ("09:00:00", "进", 1000, "USD"), ("10:00:00", "出", 400, "USD"), ("11:00:00", "进", 600, "USD")]
    for clock, direction, cents, currency in rows:
        balances[currency] += cents if direction == "进" else -cents
        counter = B if direction == "进" else C
        lines.append(",".join([f"2026-05-01 {clock}", A, NAMES[A], counter, NAMES[counter], direction,
                               f"{cents // 100}.{cents % 100:02d}", currency,
                               f"{balances[currency] // 100}.{balances[currency] % 100:02d}", "转账"]))
    return ("\n".join(lines) + "\n").encode()


def test_closed_spans_answers_each_span_as_closed_rows_does(client, make_case):
    cid = make_case("SYN closed spans")
    imported(client, cid, statement(), "a.csv")
    def day(clock):
        return datetime.fromisoformat(f"2026-05-01 {clock}")

    spans = [(A, "CNY", day("08:00:00"), day("08:00:00")),   # nothing earlier
             (A, "CNY", day("09:00:00"), day("09:00:00")),   # 08:00 and 10:00 around it
             (A, "CNY", day("09:00:00"), day("10:00:00")),   # 65 records at the later time
             (A, "CNY", day("12:00:00"), day("12:00:00")),   # 65 records at the earlier time
             (A, "CNY", day("13:00:00"), day("13:00:00")),   # nothing later
             (A, "USD", day("10:00:00"), day("10:00:00"))]
    alone = [balance_chain.closed_rows(cid, *span) is not None for span in spans]
    assert balance_chain.closed_spans(cid, spans) == alone
    assert alone == [False, True, False, False, False, True]
