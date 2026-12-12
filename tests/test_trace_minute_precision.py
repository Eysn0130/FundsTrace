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
    for direction, anchor, peer in (("target", incoming, outgoing), ("source", outgoing, incoming)):
        decision = trace(client, cid, anchor, direction)
        if ordered:
            assert decision["picked_ids"] == [peer]
            assert decision["decision"]["status"] == "proven"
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
