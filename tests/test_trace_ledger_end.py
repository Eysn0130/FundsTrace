"""A step with no record past the anchor says how far the account's own ledger goes. Synthetic rows."""
import pytest

from app.services import export_limits
from test_proven_destinations import A, B, D, E, imported, rows_by, statement, trace


def _case(client, make_case, *rows):
    cid = make_case("SYN ledger end")
    imported(client, cid, statement(A, *rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    return cid


def _step(client, cid, anchor, direction="target"):
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"})
    assert review.status_code == 200, review.text
    [step] = [step for step in review.json()["review"]["trace_steps"] if step["direction"] == direction]
    return step


def test_the_last_record_of_the_ledger_is_named_a_later_inflow_included(client, make_case):
    cid = _case(client, make_case, ("2026-05-04 09:00:00", B, "进", "100.00"), ("2026-05-04 10:00:00", E, "进", "50.00"))
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    trace(client, cid, anchor)
    step = _step(client, cid, anchor)
    assert (step["status"], step["basis"]) == ("none", "no_record_after")
    assert step["ledger_end"] == {"at": "2026-05-04 10:00:00", "reaches": True, "open": False}


def test_a_ledger_that_stops_before_the_anchor_does_not_cover_it(client, make_case):
    """The payment is of the payer's ledger alone; the receiver's own stops a month earlier."""
    cid = _case(client, make_case, ("2026-04-01 09:00:00", D, "进", "7.00"))
    imported(client, cid, statement(B, ("2026-05-04 09:00:00", A, "出", "100.00")), "b.csv")
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    trace(client, cid, anchor)
    step = _step(client, cid, anchor)
    assert step["status"] == "none"
    assert step["ledger_end"] == {"at": "2026-04-01 09:00:00", "reaches": False, "open": False}


def test_both_ledgers_of_one_payment_reach_it(client, make_case):
    """The receiver's own copy is folded into the payer's: its ledger still lists the payment."""
    cid = _case(client, make_case, ("2026-04-01 09:00:00", D, "进", "7.00"), ("2026-05-04 09:00:00", B, "进", "100.00"))
    imported(client, cid, statement(B, ("2026-05-04 09:00:00", A, "出", "100.00")), "b.csv")
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    trace(client, cid, anchor)
    assert _step(client, cid, anchor)["ledger_end"] == {"at": "2026-05-04 09:00:00", "reaches": True, "open": False}


def test_a_date_without_a_time_is_written_as_a_date(client, make_case):
    cid = _case(client, make_case, ("2026-05-04", B, "进", "100.00"))
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    trace(client, cid, anchor)
    assert _step(client, cid, anchor)["ledger_end"] == {"at": "2026-05-04", "reaches": True, "open": False}


@pytest.mark.parametrize("stop", [20, 21])
def test_a_ledger_that_may_be_cut_after_its_last_row_concludes_nothing(client, make_case, monkeypatch, stop):
    monkeypatch.setattr(export_limits, "STEP", 10)
    monkeypatch.setattr(export_limits, "LEAST", 20)
    rows = [(f"2026-05-04 {8 + i // 60:02d}:{i % 60:02d}:00", D, "进", f"{i + 1}.00") for i in range(stop - 1)]
    cid = _case(client, make_case, *rows, ("2026-05-04 12:00:00", B, "进", "100.50"))
    anchor = rows_by(client, cid)[(B, A, "100.50")]
    trace(client, cid, anchor)
    end = _step(client, cid, anchor)["ledger_end"]
    assert end == {"at": "2026-05-04 12:00:00", "reaches": True, "open": stop == 20}
