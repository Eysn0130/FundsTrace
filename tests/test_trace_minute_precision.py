"""A minute-only clock is an interval. Its zero seconds are not a posting order."""
import pytest
from test_proven_destinations import A, B, C, D, imported, statement, rows_by, trace


@pytest.mark.parametrize("credit,debit,ordered", [
    ("10:00", "10:00:20", False),
    ("10:00:20", "10:00", False),
    ("10:00:00", "10:00:20", True),
    ("10:00", "10:01:20", True),
    ("10:00:07", "10:00:07.200", False),
    ("10:00:07.200", "10:00:07", False),
    ("10:00:07.100", "10:00:07.200", True),
    ("10:00:07", "10:00:08", True),
])
def test_minute_bounds_in_both_directions(client, make_case, credit, debit, ordered):
    cid = make_case("SYN minute precision")
    imported(client, cid, statement(A, ("2026-03-02 " + credit, B, "进", "100.00")), "in.csv")
    imported(client, cid, statement(A, ("2026-03-02 " + debit, C, "出", "100.00")), "out.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    incoming, outgoing = ids[B, A, "100.00"], ids[A, C, "100.00"]
    for direction, anchor in (("target", incoming), ("source", outgoing)):
        decision = trace(client, cid, anchor, direction)
        if ordered:
            # The order is known, and no balance says what paid for it.
            assert decision["picked_ids"] == []
            assert decision["decision"] == {"status": "pending", "rule": "equal_sum_alone"}
        else:
            assert decision["picked_ids"] == []
            assert decision["decision"]["status"] == "pending"
            assert decision["decision"]["rule"] == "order_unknown"


def test_minute_only_boundary_does_not_assign_an_outflow_to_the_earlier_inflow(client, make_case):
    cid = make_case("SYN overlapping boundary")
    imported(client, cid, statement(A, ("2026-03-02 09:50:00", B, "进", "100.00"),
                                    ("2026-03-02 10:00", C, "出", "100.00"),
                                    ("2026-03-02 10:00:20", D, "进", "50.00")), "book.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    decision = trace(client, cid, rows_by(client, cid)[B, A, "100.00"])
    assert decision["decision"]["rule"] == "order_unknown"
    assert decision["picked_ids"] == []


@pytest.mark.parametrize("stamp", ["20260302100000", "20260302 100000"])
def test_compact_zero_seconds_is_an_instant_in_both_directions(client, make_case, stamp):
    cid = make_case("SYN compact second before a later debit")
    imported(client, cid, statement(A, (stamp, B, "进", "100.00")), "SYN-in.csv")
    imported(client, cid, statement(A, ("2026-03-02 10:00:20", C, "出", "100.00")), "SYN-out.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    incoming, outgoing = ids[B, A, "100.00"], ids[A, C, "100.00"]
    for direction, anchor in (("target", incoming), ("source", outgoing)):
        result = trace(client, cid, anchor, direction)
        assert result["picked_ids"] == [] and result["decision"] == {"status": "pending", "rule": "equal_sum_alone"}


def test_old_minute_window_rechecks_after_reopen(client, make_case, monkeypatch):
    from app import time_precision
    from app.services import tracing
    from test_proven_destinations import graph
    from test_trace_route import _reopen

    original = time_precision.writes_seconds
    with monkeypatch.context() as old:
        old.setattr(tracing, "TRACE_POLICY", "trace-window-v9")
        old.setattr(time_precision, "writes_seconds", lambda locator, **kw: original(locator))
        cid = make_case("SYN refresh historical minute window")
        imported(client, cid, statement(A, ("20260302100000", B, "进", "100.00")), "SYN-in.csv")
        imported(client, cid, statement(A, ("2026-03-02 10:00:20", C, "出", "100.00")), "SYN-out.csv")
        client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
        ids = rows_by(client, cid)
        incoming, outgoing = ids[B, A, "100.00"], ids[A, C, "100.00"]
        assert trace(client, cid, incoming)["decision"]["rule"] == "order_unknown"
        assert graph(client, cid)["tracked_ids"] == [int(incoming)]
    _reopen()
    assert tracing.needs_refresh(cid)
    tracing.refresh_all()
    view = graph(client, cid)
    # The order is known now; no balance says what paid for the payment.
    assert not view["trace_stale"] and [dot["reason"] for dot in view["trace_pending"]] == ["equal_sum_alone"]
    assert view["tracked_ids"] == [int(incoming)]
    assert not tracing.needs_refresh(cid)
