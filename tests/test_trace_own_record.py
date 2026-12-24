"""One payment booked by both ledgers: the step is read from the account's own record, whichever the canvas keeps."""
from app import db, ledger_navigation
from app.services import tracing
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, statement, trace
from test_trace_group_folds import _fold
from test_trace_refresh import settled

import pytest

SPLIT = f"{A[:4]}-{A[4:8]}-{A[8:12]}-{A[12:]}"


def _balanced(*rows):
    lines = statement(A, *(row[:4] for row in rows)).decode().splitlines()
    return "".join(f"{line},{value}\n" for line, value in zip(lines, ["余额", *(row[4] for row in rows)], strict=True)).encode()


def _case(client, make_case, *own, paid="2026-05-19 10:00:01", written=A):
    """B's ledger pays A 100 at ``paid``; A's own ledger holds the rows given."""
    cid = make_case("SYN both ledgers")
    imported(client, cid, statement(B, (paid, A, "出", "100.00")), "b.csv")
    imported(client, cid, _balanced(*own).replace(A.encode(), written.encode()), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    settled(client, cid)
    rows = db.q("select *,cast(trade_time as varchar) clock from effective_flows where case_id=? order by trade_time,id", [cid])
    rows = [{**row, "trade_time": row["clock"]} for row in rows if row["payer_account"] == B]
    return cid, *([row for row in rows if row["self_account"] == own] for own in (B, A))


LATE = [("2026-05-19 08:00:00", E, "出", "1.00", "100.00"), ("2026-05-19 10:20:00", D, "出", "100.00", "0.00"),
        ("2026-05-19 10:30:11", B, "进", "100.00", "100.00"), ("2026-05-19 10:40:00", C, "出", "100.00", "0.00"),
        ("2026-05-19 11:00:00", E, "进", "7.00", "7.00")]


@pytest.mark.parametrize("written", [A, SPLIT], ids=["one spelling", "two spellings"])
@pytest.mark.parametrize("folded", [True, False])
def test_money_paid_out_before_it_arrived_is_never_its_destination(client, make_case, folded, written):
    """B paid at 10:00 and A received at 10:30: the equal payment A made at 10:20 is not of this money."""
    cid, [theirs], [ours] = _case(client, make_case, *LATE, written=written)
    db.x("delete from mirror_pairs where case_id=?", [cid])
    if folded:
        _fold(cid, [theirs], [ours], "three_day")
    decision = ledger_navigation.proven(cid, A, theirs, "target")
    paid = [row["payee_account"] for row in decision["rows"]]
    assert (decision["status"], decision["rule"], paid) == (
        ("proven", "exact_amount", [C]) if folded else ("pending", "order_unknown", []))
    if folded:
        assert ledger_navigation.proof(cid, A, theirs, decision, "target") == ledger_navigation.proof(cid, A, ours, decision, "target")


def test_the_kept_one_of_a_repeated_own_record_is_read(client, make_case):
    cid, [theirs], own = _case(client, make_case, LATE[0], *([LATE[2]] * 1), ("2026-05-19 10:30:11", B, "进", "100.00", "200.00"), *LATE[3:])
    assert len(own) == 2
    for flow in own:
        db.x("insert or replace into same_side_folds(case_id,flow_id,kept_id) values (?,?,?)", [cid, flow["id"], own[1]["id"]])
    _fold(cid, [theirs], own[1:], "120s")
    assert ledger_navigation.own_record(cid, A, theirs)[0]["id"] == own[1]["id"]


def test_the_balances_of_the_own_ledger_answer_a_step_started_from_the_other(client, make_case):
    """Mixed money: the range is the same from either record, and later records that change it are followed."""
    rows = [("2026-05-19 08:00:00", E, "出", "1.00", "50.00"), ("2026-05-21 09:00:00", B, "进", "100.00", "150.00"),
            ("2026-05-21 10:00:00", D, "出", "120.00", "30.00"), ("2026-05-21 11:00:00", E, "进", "5.00", "35.00")]
    cid, [theirs], [ours] = _case(client, make_case, *rows)
    db.x("delete from mirror_pairs where case_id=?", [cid])
    _fold(cid, [theirs], [ours], "three_day")

    def step(flow):
        with db.transaction():
            row = db.q("select *,cast(trade_time as varchar) _precise_time from effective_flows where case_id=? and id=?", [cid, flow["id"]])
            answer = tracing.decide(cid, A, tracing._anchor(row[0]), "target", canvas_id=0)
        return answer["status"], answer["rule"], (answer.get("_route") or {}).get("proof")
    assert step(theirs) == step(ours)
    assert step(theirs)[2]
    trace(client, cid, str(theirs["id"]))
    # Two days after the payment, within the own record's window only.
    anchor = {**theirs, "trade_time": theirs["clock"]}
    change = {"accounts": {A}, "clock": ledger_navigation.transaction_time.clock({**ours, "trade_time": "2026-05-21 10:30:00"}),
              "own": A, "zoned": False}
    request = {"canvas_id": 0, "anchor_id": theirs["id"], "direction": "target", "drawn_ids": "[]"}
    assert tracing._reachable(cid, [(request, anchor, A)], [change], set())[0]
