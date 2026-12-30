"""A receipt into an account that owed money covers the debt first: only the rest of it can go on.

Synthetic, account A. The debt counts only where the row before the receipt prints it."""
import pytest

from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, trace
from test_trace_retained_balance import _dated_book, _step

BEFORE = ("2026-05-25 07:00:00", E, "进", "10.00", "10.00")
OWED = ("2026-05-25 08:00:00", E, "出", "40.00", "-30.00")
CAME = ("2026-05-25 09:00:00", B, "进", "100.00", "70.00")
END = ("2026-05-26 09:00:00", E, "进", "5.00", "5.00")


def step(client, make_case, *rows):
    cid = make_case("SYN below zero")
    imported(client, cid, _dated_book(*rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    detail = trace(client, cid, anchor)
    return cid, detail, _step(client, cid, anchor)


@pytest.mark.parametrize("paid", [
    [("2026-05-25 10:00:00", C, "出", "70.00", "0.00")],
    [("2026-05-25 10:00:00", C, "出", "20.00", "50.00"), ("2026-05-25 11:00:00", D, "出", "50.00", "0.00")],
], ids=["one", "two"])
def test_what_stood_above_zero_is_followed(client, make_case, paid):
    cid, detail, shown = step(client, make_case, BEFORE, OWED, CAME, *paid, END)
    assert len(detail["picked_ids"]) == len(paid) and graph(client, cid)["trace_pending"] == []
    assert "欠 30.00" in shown["proof"]["sentence"] and "余下 70.00" in shown["proof"]["sentence"]
    assert [(share["lower"], share["upper"]) for share in shown["proof"]["allocations"]] == [(row[3], row[3]) for row in paid]


def test_a_part_of_it_is_still_there(client, make_case):
    cid, detail, shown = step(client, make_case, BEFORE, OWED, CAME, ("2026-05-25 10:00:00", C, "出", "20.00", "50.00"), END[:4] + ("55.00",))
    assert len(detail["picked_ids"]) == 1 and shown["proof"]["total"] == "20.00"


@pytest.mark.parametrize("rows", [
    # The book opens with the receipt: the debt is only worked out, no row prints it.
    [CAME, ("2026-05-25 10:00:00", C, "出", "70.00", "0.00"), END],
    # The row before prints another balance: a row is missing, or one of the two is misread.
    [BEFORE, OWED[:4] + ("-20.00",), CAME, ("2026-05-25 10:00:00", C, "出", "70.00", "0.00"), END],
    [BEFORE, ("2026-05-25 08:00:00", E, "出", "10.00", "0.00"), CAME, ("2026-05-25 10:00:00", C, "出", "70.00", "0.00"), END],
], ids=["opens_with_it", "another_debt", "no_debt_printed"])
def test_a_debt_no_row_prints_or_a_later_one_is_asked_about(client, make_case, rows):
    cid, detail, _ = step(client, make_case, *rows)
    assert detail["picked_ids"] == [] and detail["decision"]["status"] == "pending"
    assert graph(client, cid)["trace_pending"]


HELD = ("2026-05-25 07:00:00", E, "进", "10.00", "10.00")
FULL = ("2026-05-25 09:00:00", B, "进", "100.00", "110.00")
OVER = ("2026-05-25 10:00:00", C, "出", "150.00", "-40.00")


@pytest.mark.parametrize("rows, credit", [
    ([HELD, FULL, OVER, END[:4] + ("-35.00",)], "40.00"),
    # Later payments hold nothing of it: it is spent.
    ([HELD, FULL, OVER, ("2026-05-25 11:00:00", D, "出", "30.00", "-70.00"), END[:4] + ("-65.00",)], "40.00"),
    # The debt of 30 takes its part first, the rest goes into the payment whole. Both rows print it.
    ([BEFORE, OWED, CAME, ("2026-05-25 10:00:00", C, "出", "90.00", "-20.00"), END[:4] + ("-15.00",)], "20.00"),
    # The row before the receipt settles an older debt, which has nothing to do with it.
    ([("2026-05-25 06:00:00", E, "出", "40.00", "-40.00"), ("2026-05-25 07:00:00", E, "进", "50.00", "10.00"), FULL, OVER,
      END[:4] + ("-35.00",)], "40.00"),
], ids=["one", "more_after_it", "after_a_debt", "older_debt"])
def test_a_payment_below_zero_took_the_receipt_whole(client, make_case, rows, credit):
    cid, detail, shown = step(client, make_case, *rows)
    drawn = rows_by(client, cid)
    assert len(detail["picked_ids"]) == 1 and graph(client, cid)["trace_pending"] == []
    assert detail["picked_ids"] == [str(row) for key, row in drawn.items() if key[1] == C]
    assert f"其余 {credit} 为透支" in shown["proof"]["sentence"] and shown["used_up"] is True and "later" not in shown


def test_two_payments_down_below_zero_share_it_exactly(client, make_case):
    """Nothing else was there: 40 went into the first, 60 into the second, whose other 30 is credit. A part is no line."""
    cid, detail, shown = step(client, make_case, ("2026-05-25 07:00:00", E, "进", "10.00", "10.00"), ("2026-05-25 08:00:00", E, "出", "10.00", "0.00"),
                              ("2026-05-25 09:00:00", B, "进", "100.00", "100.00"), ("2026-05-25 10:00:00", D, "出", "40.00", "60.00"),
                              ("2026-05-25 11:00:00", C, "出", "90.00", "-30.00"), END[:4] + ("-25.00",))
    assert detail["picked_ids"] == [] and graph(client, cid)["trace_pending"] == []
    assert [(share["lower"], share["upper"]) for share in shown["proof"]["allocations"]] == [("40.00", "40.00"), ("60.00", "60.00")]
    assert shown["proof"]["total"] == "130.00" and "透支 30.00" in shown["proof"]["sentence"] and shown["used_up"] is True


@pytest.mark.parametrize("rows", [
    # 150 out of 110 would leave -40: a row is missing, or one is misread.
    [HELD, FULL, OVER[:4] + ("-60.00",), END[:4] + ("-55.00",)],
    # Two payments of one second, and nothing says which came first: 30 of the receipt may be in either.
    [HELD, FULL, OVER, (OVER[0], D, "出", "30.00", "-70.00"), END[:4] + ("-65.00",)],
], ids=["gap", "one_second"])
def test_below_zero_without_a_closed_ledger_is_asked_about(client, make_case, rows):
    cid, detail, _ = step(client, make_case, *rows)
    assert detail["picked_ids"] == [] and detail["decision"]["status"] == "pending"


@pytest.mark.parametrize("debt, after", [("250.00", "-150.00"), ("100.00", "0.00")])
def test_a_receipt_a_printed_debt_swallowed_leaves_nothing_to_follow(client, make_case, debt, after):
    cid, detail, shown = step(client, make_case, ("2026-05-25 08:00:00", E, "出", debt, "-" + debt), CAME[:4] + (after,),
                              ("2026-05-25 10:00:00", C, "出", "100.00", f"{float(after) - 100:.2f}"), END[:4] + (f"{float(after) - 95:.2f}",))
    assert detail["picked_ids"] == [] and detail["reason"] == "debt_covered" and graph(client, cid)["trace_pending"] == []
    assert shown["status"] == "none" and shown["basis"] == "debt_covered" and shown["debt"] == debt and "ledger_end" not in shown


@pytest.mark.parametrize("before", [
    [], [("2026-05-25 08:00:00", E, "出", "250.00", "-250.00"), ("2026-05-25 08:30:00", E, "进", "20.00", "-230.00")],
], ids=["opens_with_it", "another_debt"])
def test_a_swallowing_debt_no_row_before_it_prints_is_asked_about(client, make_case, before):
    cid, detail, _ = step(client, make_case, *before, CAME[:4] + ("-150.00",), ("2026-05-25 10:00:00", C, "出", "100.00", "-250.00"),
                          END[:4] + ("-245.00",))
    assert detail["picked_ids"] == [] and detail["decision"]["status"] == "pending"
