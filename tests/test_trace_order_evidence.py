"""Trace decisions whose order evidence is incomplete stay undecided (external review of 2026-12-10, items 1, 7, 8).

Synthetic counterexamples, each run through the ordinary import and trace entries:
a ledger mixing clocks with a stated offset and bare ones (no common clock places a
zoned record among the bare ones, so a net-zero pair written +10:00 may fall between
the anchor and its "unique" destination); a same-second group the balances order,
in a file exported newest first (its import order is not its posting order); a
date-only record of another currency on the day of an 整进散出 run (it may stand
between the run's records). Each control varies the one fact in question."""
import pytest

from test_proven_destinations import A, B, NAMES, imported

HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要"


def statement(rows):
    lines = [HEADER] + [",".join([clock, A, NAMES[A], B, NAMES[B], side, amount, currency, balance, "转账"])
                        for clock, side, amount, currency, balance in rows]
    return ("\n".join(lines) + "\n").encode()


def step(client, make_case, name, rows, amount, direction="target"):
    cid = make_case(f"SYN order {name}")
    imported(client, cid, statement(rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations", "page_size": 100}).json()["items"]
    [anchor] = [item["id"] for item in items if item["amount"] == amount and str(item["trade_time"]).startswith("2041-03-02")
                and item["raw_payee_account" if direction == "target" else "raw_payer_account"] == A]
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
    # A zoned anchor and bare records after it: the mirror case.
    ("zoned anchor", [("2041-03-01 08:00:00+00:00", "出", "1.00", "CNY", "0.00"),
                      ("2041-03-02 09:00:00+00:00", "进", "100.00", "CNY", "100.00"),
                      ("2041-03-02 11:00:00+00:00", "出", "100.00", "CNY", "0.00"),
                      ("2041-03-02 12:00:00", "进", "500.00", "CNY", "500.00"),
                      ("2041-03-02 12:05:00", "出", "500.00", "CNY", "0.00")], ("pending", "order_unknown")),
    ("all zoned", [("2041-03-01 08:00:00+00:00", "出", "1.00", "CNY", "0.00"),
                   ("2041-03-02 09:00:00+00:00", "进", "100.00", "CNY", "100.00"),
                   ("2041-03-02 11:00:00+00:00", "出", "100.00", "CNY", "0.00"),
                   ("2041-03-02 12:00:00+00:00", "进", "500.00", "CNY", "500.00"),
                   ("2041-03-02 12:05:00+00:00", "出", "500.00", "CNY", "0.00")], ("proven", "exact_amount")),
    # An equal inflow with an offset two days before, written before the last outflow before the anchor
    # but possibly after it: a reverse competitor (written bare and before, it is none).
    ("zoned rival", [("2041-02-28 08:00:00+00:00", "进", "100.00", "CNY", "101.00"),
                     ("2041-02-28 10:00:00", "出", "1.00", "CNY", "100.00"),
                     ("2041-03-02 09:00:00", "进", "100.00", "CNY", "200.00"),
                     ("2041-03-02 11:00:00", "出", "100.00", "CNY", "100.00")], ("pending", "order_unknown")),
    ("bare rival", [("2041-02-28 08:00:00", "进", "100.00", "CNY", "101.00"),
                    ("2041-02-28 10:00:00", "出", "1.00", "CNY", "100.00"),
                    ("2041-03-02 09:00:00", "进", "100.00", "CNY", "200.00"),
                    ("2041-03-02 11:00:00", "出", "100.00", "CNY", "100.00")], ("pending", "balance_share")),
    ("bare", [PRIOR, ("2041-03-02 09:00:00", "进", "100.00", "CNY", "100.00"),
              ("2041-03-02 11:00:00", "出", "100.00", "CNY", "0.00"),
              ("2041-03-02 12:00:00", "进", "500.00", "CNY", "500.00"),
              ("2041-03-02 12:05:00", "出", "500.00", "CNY", "0.00")], ("proven", "exact_amount")),
    # The balance printed at 12:00 doesn't follow from the rows: 100.00 is missing, nobody knows since when.
    ("a printed balance off", [PRIOR, ("2041-03-02 09:00:00", "进", "100.00", "CNY", "100.00"),
                               ("2041-03-02 11:00:00", "出", "100.00", "CNY", "0.00"),
                               ("2041-03-02 12:00:00", "进", "500.00", "CNY", "600.00"),
                               ("2041-03-02 12:05:00", "出", "500.00", "CNY", "100.00")], ("pending", "equal_sum_alone")),
])
def test_a_ledger_mixing_clock_bases_proves_no_destination(client, make_case, name, rows, expected):
    found = step(client, make_case, name, rows, "100.00")
    assert (found["status"], found["rule"]) == expected
    assert ("proof" in found) == (expected[1] in ("exact_amount", "balance_share"))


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


# Balances 210 → 170 → 100 → 40: the 11:00 debits post 70 then 60; 40 and 70 run on from the anchor.
RUN = [("2041-03-01 08:00:00", "出", "1.00", "CNY", "100.00"),
       ("2041-03-02 09:00:00", "进", "110.00", "CNY", "210.00"),
       ("2041-03-02 10:00:00", "出", "40.00", "CNY", "170.00"),
       ("2041-03-02 11:00:00", "出", "70.00", "CNY", "100.00"),
       ("2041-03-02 11:00:00", "出", "60.00", "CNY", "40.00")]


@pytest.mark.parametrize("name,rows", [("oldest first", RUN), ("newest first", RUN[::-1])])
def test_a_run_the_posting_order_makes_holds_in_either_file_order(client, make_case, name, rows):
    """The balances post 70 before 60: 40 and 70 run on from the anchor and make 110.00 in both files."""
    found = step(client, make_case, name, rows, "110.00")
    # 100.00 was there before: a range, not a destination.
    assert (found["status"], found["rule"], found["proof"]["lower"]) == ("pending", "balance_share", "10.00")


# Read backwards for a source: balances 0 → 70 → 110 → 210 then out 110: the 11:00 receipts post 30 then 40
# (not consecutive with 70 before the 30).
SOURCES = [("2041-03-02 08:00:00", "进", "70.00", "CNY", "70.00"),
           ("2041-03-02 09:00:00", "进", "30.00", "CNY", "100.00"),
           ("2041-03-02 09:00:00", "进", "40.00", "CNY", "140.00"),
           ("2041-03-02 12:00:00", "出", "110.00", "CNY", "30.00")]


@pytest.mark.parametrize("name,rows", [("oldest first", SOURCES), ("newest first", SOURCES[::-1])])
def test_a_source_run_follows_the_posting_order_not_the_file_order(client, make_case, name, rows):
    """Before the 110.00 debit: 40 (posted last), then 30, then 70; 40 and 70 are not consecutive."""
    found = step(client, make_case, name, rows, "110.00", "source")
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
        rows = [PRIOR, ("2041-03-02 08:00:00", "进", "40.00", "CNY", "40.00"), foreign,
                ("2041-03-02 10:00:00", "进", "60.00", "CNY", "100.00"),
                ("2041-03-02 11:00:00", "出", "100.00", "CNY", "0.00")]
        if expected == "proven":
            rows[2] = ("2041-03-02 07:00:00", *foreign[1:])
    found = step(client, make_case, f"{name} {direction}", rows, "100.00", direction)
    assert found["status"] == expected
    if expected == "proven":
        assert found["rule"] == "exact_sum"


@pytest.mark.parametrize("extra,zoned,expected", [(True, "2041-02-27", ("pending", "order_unknown")),
                                                  (False, "2041-02-27", ("pending", "order_unknown")),
                                                  (True, "2041-02-25", ("pending", "balance_share"))])
def test_the_clock_guard_reads_the_reverse_bound_the_competitors_read(client, make_case, extra, zoned, expected):
    """Advisor re-review of 341345e: a date-only outflow on the anchor's day moves the reverse bound to the
    day before (_reverse_bound); a zoned equal inflow beyond the old bound but within the moved one may
    stand after it, so the step waits with or without that outflow; two days earlier it cannot."""
    rows = [(f"{zoned} 23:00:00+00:00", "进", "100.00", "CNY", "101.00"),
            ("2041-02-28", "出", "1.00", "CNY", "100.00"),
            *([("2041-03-02", "出", "5.00", "CNY", "95.00")] if extra else []),
            ("2041-03-02 09:00:00", "进", "100.00", "CNY", "195.00" if extra else "200.00"),
            ("2041-03-02 11:00:00", "出", "100.00", "CNY", "95.00" if extra else "100.00")]
    found = step(client, make_case, f"guard bound {extra} {zoned}", rows, "100.00")
    assert (found["status"], found["rule"]) == expected


def test_the_clock_guard_reads_the_reverse_bound_for_a_source_too(client, make_case):
    """The same for a source: a date-only debit anchor, the next inflow certainly after it is on the 4th
    (date only), and a zoned equal debit on the 5th may stand before that bound."""
    rows = [("2041-03-02 09:00:00", "进", "100.00", "CNY", "100.00"),
            ("2041-03-02", "出", "100.00", "CNY", "0.00"),
            ("2041-03-04", "进", "3.00", "CNY", "3.00"),
            ("2041-03-05 08:00:00+00:00", "出", "100.00", "CNY", "0.00")]
    found = step(client, make_case, "guard bound source", rows, "100.00", "source")
    assert (found["status"], found["rule"]) == ("pending", "order_unknown")
