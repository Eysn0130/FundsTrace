"""The cutoff is the next debit, never an assignment to that debit."""
from decimal import Decimal

import pytest

from app import ledger_navigation
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, statement, trace
from test_trace_direction_contradicted import _book, _row
from test_trace_review import review
from test_trace_route import _reopen

_ROWS = [("08:00:00", E, "出", "1.00", "99.00"),
         ("09:00:00", B, "进", "100.00", "199.00"),
         ("10:00:00", C, "进", "50.00", "249.00"),
         ("11:00:00", D, "出", "120.00", "129.00"),
         ("12:00:00", E, "出", "1.00", "128.00")]


def _start(client, cid, rows):
    imported(client, cid, _book(*rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    return rows_by(client, cid)[B, A, "100.00"]


def test_cutoff_reopens_and_is_lost_only_while_an_opposing_movement_competes(client, make_case):
    cid = make_case("SYN retained")
    anchor = _start(client, cid, _ROWS)
    detail = trace(client, cid, anchor)
    assert detail["picked_ids"] == []
    assert detail["decision"] == {"status": "none", "rule": "retained_until"}

    def retained():
        assert graph(client, cid)["trace_pending"] == []
        assert graph(client, cid)["tracked_ids"] == [int(anchor)]
        assert review(client, cid, anchor)["review"]["trace_steps"] == [
            {"status": "none", "direction": "target", "rule": "retained_until",
             "basis": "retained_until", "until": "2026-05-19 11:00:00"}]

    _reopen()
    retained()
    batch = imported(client, cid, statement(E, ("2026-05-19 10:30:00", A, "进", "2.00")), "other.csv")
    assert graph(client, cid)["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "window_empty"}]
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    retained()


@pytest.mark.parametrize("change", ["gap", "tie", "minute", "no_later_witness", "no_opening", "different_file",
                                     "overdraft", "missing_time"])
def test_open_cutoff_remains_pending(client, make_case, change):
    cid = make_case("SYN open cutoff")
    rows = list(_ROWS)
    if change == "gap":
        rows[2] = (*rows[2][:4], "249.01")
    elif change == "tie":
        rows[-1] = ("11:00:00", *rows[-1][1:])
    elif change == "minute":
        rows[-2] = ("11:00", *rows[-2][1:])
    elif change == "no_later_witness":
        rows.pop()
    elif change == "no_opening":
        rows.pop(0)
    elif change == "different_file":
        imported(client, cid, _book(rows.pop()), "b.csv")
    elif change == "overdraft":
        rows = [(*row[:4], bal) for row, bal in zip(rows, ("-1.00", "99.00", "149.00", "29.00", "28.00"), strict=True)]
    elif change == "missing_time":
        imported(client, cid, statement(A, ("", E, "出", "3.00"), ("2026-06-02 09:00:00", E, "进", "4.00")), "gap.csv")
    anchor = _start(client, cid, rows)
    assert trace(client, cid, anchor)["decision"] == {"status": "pending", "rule": "window_empty"}


def test_legacy_book_needs_each_link_and_only_settles_a_target(database, make_case):
    cid = make_case()
    rows = [_row(database, cid, clock, peer, Decimal(value) * (1 if side == "进" else -1), balance)
            for clock, peer, side, value, balance in _ROWS]
    result = ledger_navigation.proven(cid, A, rows[1], "target")
    assert (result["rule"], result["until"], result["rows"]) == ("retained_until", "2026-05-19 11:00:00", [])
    assert ledger_navigation.proven(cid, A, rows[3], "source")["rule"] != "retained_until"
    database.x("update flows set balance=null where case_id=?", [cid])
    assert ledger_navigation.proven(cid, A, rows[1], "target")["rule"] == "window_empty"


def test_recheck_reaches_the_first_entry_after_the_cutoff(client, make_case):
    cid = make_case("SYN delayed closing witness")
    content = _book(*_ROWS).replace(b"2026-05-19 12:", b"2026-05-24 12:")
    imported(client, cid, content, "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    assert trace(client, cid, anchor)["decision"]["rule"] == "retained_until"
    change = imported(client, cid, statement(A, ("2026-05-22 12:00:00", E, "出", "2.00")), "late.csv")
    assert graph(client, cid)["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "window_empty"}]
    client.delete(f"/api/batches/{change['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert not graph(client, cid)["trace_pending"]
    assert review(client, cid, anchor)["review"]["trace_steps"][0]["basis"] == "retained_until"


def test_missing_time_in_a_later_batch_reopens_the_dot_and_withdrawal_settles_it(client, make_case):
    cid = make_case("SYN incomplete posting")
    anchor = _start(client, cid, _ROWS)
    assert trace(client, cid, anchor)["decision"]["rule"] == "retained_until"
    change = imported(client, cid, statement(A, ("", E, "出", "3.00"),
                                             ("2026-06-02 09:00:00", E, "进", "4.00")), "gap.csv")
    assert review(client, cid, anchor)["review"]["trace_steps"][0]["rule"] == "window_empty"
    assert graph(client, cid)["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "window_empty"}]
    client.delete(f"/api/batches/{change['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert not graph(client, cid)["trace_pending"]
    assert review(client, cid, anchor)["review"]["trace_steps"][0]["basis"] == "retained_until"
