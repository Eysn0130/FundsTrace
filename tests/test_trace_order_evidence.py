"""Trace decisions whose order evidence is incomplete stay undecided (external review of 2026-12-10, items 1, 7, 8).

Synthetic counterexamples, each run through the ordinary import and trace entries:
a ledger mixing clocks with a stated offset and bare ones (no common clock places a
zoned record among the bare ones, so a net-zero pair written +10:00 may fall between
the anchor and its "unique" destination); a same-second group the balances order,
in a file exported newest first (its import order is not its posting order); a
date-only record of another currency on the day of an 整进散出 run (it may stand
between the run's records). Each control varies the one fact in question."""
import pytest

from test_proven_destinations import A, B, NAMES, imported, rows_by

HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要"


def statement(rows):
    lines = [HEADER] + [",".join([clock, A, NAMES[A], B, NAMES[B], side, amount, currency, balance, "转账"])
                        for clock, side, amount, currency, balance in rows]
    return ("\n".join(lines) + "\n").encode()


def step(client, make_case, name, rows, amount, direction="target"):
    cid = make_case(f"SYN order {name}")
    imported(client, cid, statement(rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    anchor = rows_by(client, cid)[(B, A, amount) if direction == "target" else (A, B, amount)]
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor)], "direction": direction, "x": 5})
    assert response.status_code == 200, response.text
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"}).json()
    [found] = [item for item in review["review"]["trace_steps"] if item["direction"] == direction]
    return found


PRIOR = ("2041-03-01 08:00:00", "出", "1.00", "CNY", "0.00")


@pytest.mark.parametrize("name,rows,expected", [
    # The +10:00 pair may stand at 10:00 and 10:05 local: the 500.00 out can spend all of the anchor.
    ("mixed", [PRIOR, ("2041-03-02 09:00:00", "进", "100.00", "CNY", "100.00"),
               ("2041-03-02 11:00:00", "出", "100.00", "CNY", "0.00"),
               ("2041-03-02 12:00:00+10:00", "进", "500.00", "CNY", "600.00"),
               ("2041-03-02 12:05:00+10:00", "出", "500.00", "CNY", "100.00")], ("pending", "order_unknown")),
    # A rival equal debit with an offset: 02:00 UTC, which may be before or after the 11:00 one.
    ("rival", [("2041-03-01 08:00:00", "出", "1.00", "CNY", "100.00"),
               ("2041-03-02 09:00:00", "进", "100.00", "CNY", "200.00"),
               ("2041-03-02 10:00:00+08:00", "出", "100.00", "CNY", "100.00"),
               ("2041-03-02 11:00:00", "出", "100.00", "CNY", "0.00")], ("pending", "order_unknown")),
    # A next inflow with an offset may come before the chosen debit.
    ("boundary", [PRIOR, ("2041-03-02 09:00:00", "进", "100.00", "CNY", "100.00"),
                  ("2041-03-02 10:00:00+08:00", "进", "500.00", "CNY", "600.00"),
                  ("2041-03-02 11:00:00", "出", "100.00", "CNY", "500.00")], ("pending", "order_unknown")),
    # Two days on, an offset record cannot fall in the window under any zone.
    ("far", [PRIOR, ("2041-03-02 09:00:00", "进", "100.00", "CNY", "100.00"),
             ("2041-03-02 11:00:00", "出", "100.00", "CNY", "0.00"),
             ("2041-03-02 12:00:00", "进", "500.00", "CNY", "500.00"),
             ("2041-03-04 12:05:00+10:00", "出", "500.00", "CNY", "0.00")], ("proven", "exact_amount")),
    ("bare", [PRIOR, ("2041-03-02 09:00:00", "进", "100.00", "CNY", "100.00"),
              ("2041-03-02 11:00:00", "出", "100.00", "CNY", "0.00"),
              ("2041-03-02 12:00:00", "进", "500.00", "CNY", "600.00"),
              ("2041-03-02 12:05:00", "出", "500.00", "CNY", "100.00")], ("proven", "exact_amount")),
])
def test_a_ledger_mixing_clock_bases_proves_no_destination(client, make_case, name, rows, expected):
    found = step(client, make_case, name, rows, "100.00")
    assert (found["status"], found["rule"]) == expected
    assert ("proof" in found) == (expected[0] == "proven")


# Balances 210 → 170 → 110 → 40: the 11:00 debits post 60 then 70; 40 and 70 are not consecutive.
ORDERED = [("2041-03-01 08:00:00", "出", "1.00", "CNY", "100.00"),
           ("2041-03-02 09:00:00", "进", "110.00", "CNY", "210.00"),
           ("2041-03-02 10:00:00", "出", "40.00", "CNY", "170.00"),
           ("2041-03-02 11:00:00", "出", "60.00", "CNY", "110.00"),
           ("2041-03-02 11:00:00", "出", "70.00", "CNY", "40.00")]


@pytest.mark.parametrize("name,rows", [("oldest first", ORDERED), ("newest first", ORDERED[::-1])])
def test_a_run_follows_the_posting_order_not_the_file_order(client, make_case, name, rows):
    found = step(client, make_case, name, rows, "110.00")
    assert (found["status"], found["rule"]) == ("pending", "no_exact_amount")


@pytest.mark.parametrize("name,foreign,expected", [
    ("date only", ("2041-03-02", "出", "1.00", "USD", "0.00"), "pending"),
    ("after the run", ("2041-03-02 12:00:00", "出", "1.00", "USD", "0.00"), "proven"),
])
@pytest.mark.parametrize("direction", ["target", "source"])
def test_a_date_only_record_of_another_currency_may_break_a_run(client, make_case, name, foreign, expected, direction):
    if direction == "target":
        rows = [PRIOR, ("2041-03-02 09:00:00", "进", "100.00", "CNY", "100.00"),
                ("2041-03-02 10:00:00", "出", "40.00", "CNY", "60.00"), foreign,
                ("2041-03-02 11:00:00", "出", "60.00", "CNY", "0.00")]
    else:
        rows = [("2041-03-02 08:00:00", "进", "40.00", "CNY", "40.00"), foreign,
                ("2041-03-02 10:00:00", "进", "60.00", "CNY", "100.00"),
                ("2041-03-02 11:00:00", "出", "100.00", "CNY", "0.00")]
        if expected == "proven":
            rows[1] = ("2041-03-02 07:00:00", *foreign[1:])
    found = step(client, make_case, f"{name} {direction}", rows, "100.00", direction)
    assert found["status"] == expected
    if expected == "proven":
        assert found["rule"] == "exact_sum"
