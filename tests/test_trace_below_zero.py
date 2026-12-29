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
    # It goes below zero again with the payment.
    [BEFORE, OWED, CAME, ("2026-05-25 10:00:00", C, "出", "90.00", "-20.00"), END[:4] + ("-15.00",)],
], ids=["opens_with_it", "another_debt", "no_debt_printed", "below_zero_again"])
def test_a_debt_no_row_prints_or_a_later_one_is_asked_about(client, make_case, rows):
    cid, detail, _ = step(client, make_case, *rows)
    assert detail["picked_ids"] == [] and detail["decision"]["status"] == "pending"
    assert graph(client, cid)["trace_pending"]
