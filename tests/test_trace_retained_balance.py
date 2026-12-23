"""An inflow followed by another inflow before any payment: the closed ledger says until when it was all still there.
The next debit is only named as the time limit, never as where the money went."""
from app import db
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, statement, trace
from test_trace_review import review
from test_trace_route import _reopen

import pytest

_ROWS = [("08:00:00", E, "出", "1.00", "99.00"),
         ("09:00:00", B, "进", "100.00", "199.00"),
         ("10:00:00", C, "进", "50.00", "249.00"),
         ("11:00:00", D, "出", "120.00", "129.00"),
         ("12:00:00", E, "出", "1.00", "128.00")]
_UNTIL = {"status": "none", "direction": "target", "rule": "retained_until",
          "basis": "retained_until", "until": "2026-05-19 11:00:00"}


def _book(*rows):
    lines = statement(A, *((f"2026-05-19 {clock}", peer, side, amount) for clock, peer, side, amount, _ in rows))
    return "".join(f"{line},{value}\n" for line, value in zip(
        lines.decode().splitlines(), ["余额", *(row[-1] for row in rows)], strict=True)).encode()


def _start(client, cid, rows=_ROWS):
    imported(client, cid, _book(*rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    return rows_by(client, cid)[B, A, "100.00"]


def _waiting(*rows, own=A):
    """Rows the import cannot post, for their direction is unreadable, beside one posted row far away."""
    lines = statement(own, ("2025-01-02 09:00:00", E, "出", "9.00"),
                      *((clock, E, "?", amount) for clock, amount, _ in rows)).decode().splitlines()
    lines = [f"{line},{'余额' if not index else ''}" for index, line in enumerate(lines)]
    for index, (_, _, currency) in enumerate(rows, 2):
        lines[index] = lines[index].replace(",CNY,", f",{currency},")
    return ("\n".join(lines) + "\n").encode()


def _step(client, cid, anchor):
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    return step


def test_it_names_the_next_debit_and_follows_imports_and_withdrawals(client, make_case):
    cid = make_case("SYN retained")
    anchor = _start(client, cid)
    detail = trace(client, cid, anchor)
    assert detail["picked_ids"] == []

    def retained():
        assert graph(client, cid)["trace_pending"] == []
        assert graph(client, cid)["tracked_ids"] == [int(anchor)]
        assert _step(client, cid, anchor) == _UNTIL
    retained()
    _reopen()
    retained()
    dot = [{"anchor_id": anchor, "direction": "target", "reason": "window_empty"}]
    # Another ledger shows a payment this one does not have.
    batch = imported(client, cid, statement(E, ("2026-05-19 10:30:00", A, "进", "2.00")), "other.csv")
    assert graph(client, cid)["trace_pending"] == dot
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    retained()
    # The balances no longer close once a payment nobody accounted for appears.
    batch = imported(client, cid, statement(A, ("", E, "出", "3.00"), ("2026-06-02 09:00:00", E, "进", "4.00")), "gap.csv")
    assert graph(client, cid)["trace_pending"] == dot
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    retained()


def test_the_record_after_the_next_debit_is_part_of_the_proof(client, make_case):
    cid = make_case("SYN retained witness")
    imported(client, cid, _book(*_ROWS).replace(b"2026-05-19 12:", b"2026-05-24 12:"), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    anchor = rows_by(client, cid)[B, A, "100.00"]
    trace(client, cid, anchor)
    assert _step(client, cid, anchor) == _UNTIL
    batch = imported(client, cid, statement(A, ("2026-05-22 12:00:00", E, "出", "2.00")), "late.csv")
    assert _step(client, cid, anchor)["rule"] == "window_empty"
    assert [item["reason"] for item in graph(client, cid)["trace_pending"]] == ["window_empty"]
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _step(client, cid, anchor) == _UNTIL
    assert not graph(client, cid)["trace_pending"]


@pytest.mark.parametrize("change", ["gap", "tie", "no_later_record", "no_opening", "overdraft", "no_balance", "day_only"])
def test_an_open_ledger_stays_undecided(client, make_case, change):
    cid = make_case("SYN not retained")
    rows = list(_ROWS)
    if change == "gap":
        rows[2] = (*rows[2][:4], "249.01")
    elif change == "tie":
        rows[-1] = ("11:00:00", *rows[-1][1:])
    elif change == "no_later_record":
        rows.pop()
    elif change == "no_opening":
        rows.pop(0)
    elif change == "overdraft":
        rows = [(*row[:4], balance) for row, balance in zip(rows, ("-1.00", "99.00", "149.00", "29.00", "28.00"), strict=True)]
    elif change == "no_balance":
        rows[2] = (*rows[2][:4], "")
    elif change == "day_only":
        rows[3] = ("", *rows[3][1:])
    anchor = _start(client, cid, rows)
    trace(client, cid, anchor)
    [step] = [item for item in review(client, cid, anchor)["review"]["trace_steps"]]
    assert "until" not in step and step["rule"] != "retained_until"


NEAR = "2026-05-19 10:30:00"


@pytest.mark.parametrize("rows,own,blocked", [
    ([(NEAR, "3.00", "CNY")], A, False),                                      # alone, it would move the balance
    ([(NEAR, "3.00", "CNY"), (NEAR, "3.00", "CNY")], A, True),                # one in, one out: no balance shows it
    ([(NEAR, "3.00", "CNY"), (NEAR, "4.00", "CNY")], A, False),
    ([(NEAR, "3.00", "CNY"), (NEAR, "4.00", "CNY"), (NEAR, "7.00", "CNY")], A, True),
    ([(NEAR, "3.00", "CNY"), (NEAR, "4.00", "CNY"), (NEAR, "8.00", "CNY")], A, False),
    ([(NEAR, "3.00", "CNY"), (NEAR, "", "CNY")], A, True),                    # an amount nobody can read
    ([(NEAR, "3.00", "CNY"), ("2026-07-01 10:30:00", "3.00", "CNY")], A, False),
    ([(NEAR, "3.00", "CNY"), (NEAR, "3.00", "USD")], A, False),
])
def test_waiting_rows_block_only_when_they_could_cancel_out(client, make_case, rows, own, blocked):
    cid = make_case("SYN waiting rows")
    anchor = _start(client, cid)
    trace(client, cid, anchor)
    assert _step(client, cid, anchor) == _UNTIL
    batch = imported(client, cid, _waiting(*rows, own=own), "waiting.csv")
    assert db.q_raw("""select count(*) n from import_records where case_id=? and disposition in ('unresolved','review')""",
                    [cid]) == [{"n": len(rows)}]
    assert (_step(client, cid, anchor)["rule"] == "window_empty") is blocked
    assert bool(graph(client, cid)["trace_pending"]) is blocked
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _step(client, cid, anchor) == _UNTIL
