"""Only entire, strictly timed blocks of the same book may restore a broken posting chain."""
import pytest

from app import balance_chain
from app.services import tracing
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, trace
from test_trace_direction_contradicted import _book
from test_trace_review import review
from test_trace_route import _reopen

# A later period interrupts the printed rows. The displayed opening and closing
# balances are independent expectations, in yuan, for the two debit amounts.
_LATER = [("15:00:00", E, "进", "9.00", "60.00"), ("16:00:00", E, "出", "10.00", "50.00")]
_EARLIER = [("06:00:00", E, "进", "10.00", "10.00"), ("07:00:00", E, "出", "10.00", "0.00")]
_MIXED = [("08:00:00", E, "进", "1.00", "1.00"), ("09:00:00", B, "进", "100.03", "101.03"),
          ("10:00:00", C, "出", "20.01", "81.02"), ("11:00:00", D, "出", "30.02", "51.00")]
_FORCED = [("08:00:00", E, "出", "1.00", "0.00"), ("09:00:00", B, "进", "100.03", "100.03"),
           ("10:00:00", C, "出", "20.01", "80.02"), ("11:00:00", D, "出", "30.02", "50.00")]


def _start(client, make_case, *parts):
    cid = make_case("SYN split book")
    for index, rows in enumerate(parts):
        imported(client, cid, _book(*rows), f"a{index}.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    return cid, rows_by(client, cid)


def _step(client, cid, anchor):
    [step] = review(client, cid, anchor, x=5)["review"]["trace_steps"]
    return step


@pytest.mark.parametrize("between", [[], _LATER, _EARLIER])
def test_joint_bounds_are_not_drawn_or_summed_from_individual_extremes(client, make_case, between):
    cid, ids = _start(client, make_case, [*_MIXED[:3], *between, _MIXED[-1]])
    anchor = ids[B, A, "100.03"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    step = _step(client, cid, anchor)
    assert step.get("conditional_range") and step["status"] == "pending", step
    proof = step["proof"]
    assert proof.get("chain") == ("time" if between else None)
    assert (proof["lower"], proof["upper"], proof["total"]) == ("49.03", "50.03", "50.03")
    assert [(item["lower"], item["upper"]) for item in proof["allocations"]] == [("19.01", "20.01"), ("29.02", "30.02")]
    assert graph(client, cid)["trace_pending"]
    assert tracing.route_receipt(cid, 0, anchor) is None


def test_forced_debits_reopen_with_the_rule_receipt_and_retract_on_new_competition(client, make_case):
    cid, ids = _start(client, make_case, [*_FORCED[:3], *_LATER, _FORCED[-1]])
    anchor = ids[B, A, "100.03"]
    out = [ids[A, C, "20.01"], ids[A, D, "30.02"]]
    assert trace(client, cid, anchor, x=1)["picked_ids"] == out
    _reopen()
    step = _step(client, cid, anchor)
    assert step["route_actor"] == "rule" and step["row_ids"] == out
    proof = step["proof"]
    assert (proof["chain"], proof["lower"], proof["upper"]) == ("time", "50.03", "50.03")
    assert tracing.route_receipt(cid, 0, anchor, reread=True)["proof"] == proof
    job = imported(client, cid, _book(("10:30:00", E, "出", "1.00", "79.02")), "competition.csv")
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert tracing.route_receipt(cid, 0, anchor) is None
    client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert _step(client, cid, anchor)["proof"] == proof


@pytest.mark.parametrize("direction", ["target", "source"])
def test_equal_amount_grade_uses_the_same_split_chain(client, make_case, direction):
    cid, ids = _start(client, make_case, [*_FORCED[:2], *_LATER, ("10:00:00", D, "出", "100.03", "0.00")])
    anchor = ids[B, A, "100.03"] if direction == "target" else ids[A, D, "100.03"]
    assert trace(client, cid, anchor, direction)["decision"]["rule"] == "exact_amount"
    proof = _step(client, cid, anchor)["proof"]
    assert proof.get("chain") == "time" and proof["grade"] == "balance_proven", proof
    assert proof["lower"] == proof["upper"] == "100.03"


@pytest.mark.parametrize("defect", ["interleaved", "same_second", "one_cent", "minute", "pending", "two_files"])
def test_no_route_or_range_across_an_unproved_seam(client, make_case, defect):
    rows = [*_FORCED[:3], *_LATER, _FORCED[-1]]
    if defect == "interleaved":
        rows[2], rows[-1] = rows[-1], rows[2]
    elif defect == "same_second":
        rows[-1] = ("10:00:00", *rows[-1][1:])
    elif defect == "one_cent":
        rows[-1] = (*rows[-1][:4], "50.01")
    elif defect == "minute":
        rows[-1] = ("11:00", *rows[-1][1:])
    elif defect == "pending":
        rows.insert(3, ("13:00:00", E, "进", "abc", "50.00"))
    parts = [rows[:3], rows[3:]] if defect == "two_files" else [rows]
    cid, ids = _start(client, make_case, *parts)
    anchor = ids[B, A, "100.03"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    step = _step(client, cid, anchor)
    assert step["status"] == "pending" and "proof" not in step
    assert tracing.route_receipt(cid, 0, anchor) is None
    assert graph(client, cid)["trace_pending"]


def test_distinct_closing_printed_and_time_sequences_give_no_route(client, make_case):
    # Time: 0 -> 100.03 -> 80.02 -> 50. Printed: 80.02 -> 50 -> 59 -> 50 -> 0 -> 100.03.
    # The two whole blocks would also meet in their printed order, even without the intervening pair.
    first = ("08:00:00", E, "出", "50.00", "0.00")
    later = [_LATER[0][:-1] + ("59.00",), ("16:00:00", E, "出", "9.00", "50.00")]
    cid, ids = _start(client, make_case, [*_FORCED[2:], *later, first, _FORCED[1]])
    anchor = ids[B, A, "100.03"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    assert "proof" not in _step(client, cid, anchor)
    assert graph(client, cid)["trace_pending"]


def test_two_closed_orders_do_not_fall_back_to_either_reading(monkeypatch):
    from datetime import datetime
    a, b = ({"id": i, "trade_time": datetime(2026, 5, 19, i)} for i in (1, 2))
    monkeypatch.setattr(balance_chain, "closed_rows", lambda *args, **kwargs: [b, a])
    monkeypatch.setattr(balance_chain, "closed_rows_by_time", lambda *args, **kwargs: [a, b])
    assert balance_chain.closed_rows_read(1, A, "CNY", a["trade_time"], b["trade_time"]) == (None, "readings_disagree")


@pytest.mark.parametrize("reverse", [False, True])
def test_another_exact_closing_sequence_in_either_print_direction_blocks_the_time_proof(
        client, make_case, reverse):
    from decimal import Decimal

    # Between 08:00 and 11:00, 0 -> 100.03 -> 80.02 -> 50.00 reconciles.
    # The complete printed order also closes with an alternative opening:
    # 80.02 -> 89.02 -> 80.02 -> 50 -> 59 -> 50 -> 0 -> 1 -> 0 -> 100.03.
    prior = ("08:00:00", E, "出", "50.00", "0.00")
    credit, first, second = _FORCED[1:]
    printed = [first, ("12:00:00", E, "进", "9.00", "89.02"), ("13:00:00", E, "出", "9.00", "80.02"),
               second, ("14:00:00", E, "进", "9.00", "59.00"), ("15:00:00", E, "出", "9.00", "50.00"),
               prior, ("16:00:00", E, "进", "1.00", "1.00"), ("17:00:00", E, "出", "1.00", "0.00"), credit]
    for sequence in (printed, [prior, credit, first, second]):
        for previous, row in zip(sequence, sequence[1:]):
            assert Decimal(previous[-1]) + (1 if row[2] == "进" else -1) * Decimal(row[3]) == Decimal(row[-1])
    cid, ids = _start(client, make_case, printed[::-1] if reverse else printed)
    anchor = ids[B, A, "100.03"]
    assert trace(client, cid, anchor)["picked_ids"] == []
    assert "proof" not in _step(client, cid, anchor)
    assert tracing.route_receipt(cid, 0, anchor) is None
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]


@pytest.mark.parametrize("owner", [A, E])
def test_a_statement_about_balance_meaning_only_vetoes_its_own_ledger(client, make_case, monkeypatch, owner):
    from test_trial_trace_decision import AVAILABLE, declaration, intake_note

    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    cid, ids = _start(client, make_case, [*_FORCED[:3], *_LATER, _FORCED[-1]])
    anchor = ids[B, A, "100.03"]
    intake_note(client, cid, declaration(account=owner, day="2026-05-19", balance=AVAILABLE))
    assert len(balance_chain._statements(cid)) == 1
    expected = [] if owner == A else [ids[A, C, "20.01"], ids[A, D, "30.02"]]
    assert trace(client, cid, anchor)["picked_ids"] == expected
    assert bool(tracing.route_receipt(cid, 0, anchor)) is bool(expected)
