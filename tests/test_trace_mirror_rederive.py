"""Synthetic mirror decisions must agree from both books and on an already drawn canvas."""
from datetime import timedelta

import pytest

from app import ledger_navigation
from app.services import tracing
from test_cross_source_support import register, withdraw
from test_ledger_mirror_pairs import listing
from test_mirror_closed_side import START, _cell, _render
from test_mirror_closed_side_rule import _reopen
from test_mirror_pending_groups import confirm_local_pair, decide
from test_mirror_recheck_fixes import modal_groups
from test_proven_destinations import A, B, D, E, graph, imported, judge, statement, trace
from test_trace_direction_contradicted import _book
from test_trace_review import review


def _main(client, cid, account):
    client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()


def _mirrored_book(client, cid, balances, *, split=False, delayed=False):
    # Two distinct transfers B -> A -> D. Only A's postings can place them on A's ledger.
    postings = [("08:00:00", E, "出", "1.00", balances[0]),
                ("09:00:00", B, "进", "50.00", balances[1]),
                ("10:00:00", D, "出", "50.00", balances[2])]
    for n, rows in enumerate([[row] for row in postings] if split else [postings]):
        imported(client, cid, _book(*rows), f"a{n}.csv")
    for who, side, clock, shifted in ((B, "出", "09:00:03", "2026-05-24 09:00:00"),
                                      (D, "进", "10:00:03", "2026-05-14 10:00:00")):
        stamp = shifted if delayed else "2026-05-19 " + clock
        imported(client, cid, statement(who, (stamp, A, side, "50.00")), f"{side}.csv")
    ids = {(row["raw_self_account"], row["raw_payee_account"]): row["id"]
           for row in listing(client, cid)["items"] if row["amount"] == "50.00"}
    credit, debit = (ids[A, A], ids[B, A]), (ids[A, D], ids[D, D])
    for pair in (credit, debit):
        confirm_local_pair(client, cid, pair)
    _main(client, cid, A)
    return credit, debit


@pytest.mark.parametrize("balances,split,delayed,contradicted", [
    (("101", "51", "1"), False, False, True),    # Receipt alone lowers A's balance by 50.
    (("1", "51", "101"), False, False, True),    # Debit alone raises it by 50.
    (("1", "51", "1"), False, True, False),      # Other books place both entries outside A's window.
    (("101", "51", "101"), True, False, False),  # Three separate books cannot supply adjacent balances.
])
def test_each_original_uses_the_traced_books_posting(client, make_case, balances, split, delayed, contradicted):
    cid = make_case()
    credit, debit = _mirrored_book(client, cid, balances, split=split, delayed=delayed)
    for direction, anchors, counterpart in (("target", credit, debit[0]), ("source", debit, credit[0])):
        for anchor in anchors:
            detail = trace(client, cid, anchor, direction, x=1)
            assert detail["candidate_ids"] == [counterpart]
            assert detail["picked_ids"] == ([] if contradicted else [counterpart])
            assert detail["decision"] == ({"status": "pending", "rule": "direction_contradicted"} if contradicted
                                          else {"status": "proven", "rule": "exact_amount"})


def test_a_closed_payer_book_cannot_override_the_receivers_reversed_postings(client, make_case):
    cid = make_case()
    cell = _cell(85, [(0, 3)], extra=[("B", "Z", "借", "300.00", 3600, False)])
    # A closes. B's 300 receipt lowers its balance by 300 and the following debit raises it by 300.
    [receipt] = [row for row in cell.rows if row.side == "payee"]
    receipt.balance -= 600
    for item in _render([cell]).items():
        register(client, cid, item)
    b = cell.account("B")
    rows = [row for row in listing(client, cid)["items"] if row["amount"] == "300.00"]
    [credit] = [row for row in rows if row["raw_self_account"] == row["raw_payee_account"] == b]
    [debit] = [row["id"] for row in rows if row["raw_payer_account"] == b]
    [group] = modal_groups(client, cid, credit["id"])
    assert group["facts"]["rule"] == "closed_side"
    _main(client, cid, b)
    for anchor in (credit["id"], credit["mirror_peer_id"]):
        detail = trace(client, cid, anchor)
        assert detail["candidate_ids"] == [debit] and not detail["picked_ids"]
        assert detail["decision"] == {"status": "pending", "rule": "direction_contradicted"}
    assert int(debit) not in graph(client, cid)["tracked_ids"]


def test_old_peer_match_is_rechecked_under_the_original_request(client, make_case, database, monkeypatch):
    cid = make_case()
    credit, debit = _mirrored_book(client, cid, ("101", "51", "1"))
    with monkeypatch.context() as old:
        old.setattr(tracing, "TRACE_POLICY", "trace-window-v12")
        old.setattr(ledger_navigation, "trace_anchor", lambda case, account, anchor, direction: anchor)
        assert trace(client, cid, credit[1])["picked_ids"] == [debit[0]]
    _reopen(database)
    assert graph(client, cid)["trace_stale"]
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    value = graph(client, cid)
    assert not value["trace_stale"] and value["tracked_ids"] == [int(credit[1])]
    assert value["trace_pending"] == [
        {"anchor_id": credit[1], "direction": "target", "reason": "direction_contradicted"}]
    judge(client, cid, credit[1], debit[0])
    [group] = modal_groups(client, cid, credit[1])
    decide(client, cid, group, "separate").raise_for_status()
    [step] = review(client, cid, credit[1])["review"]["trace_steps"]
    assert step["rule"] == "user_judgment"
    assert set(graph(client, cid)["tracked_ids"]) == {int(credit[1]), int(debit[0])}


def test_late_peer_clock_does_not_hide_a_competitor_on_the_local_day(client, make_case):
    cid = make_case()
    credit, debit = _mirrored_book(client, cid, ("1", "51", "1"), delayed=True)
    # The payer dated the same transfer five days later. These two intervening
    # rows put the true competition outside a window cut from that later date.
    imported(client, cid, statement(A, ("2026-05-20 08:00:00", E, "进", "7.00"),
                                    ("2026-05-21 08:00:00", E, "出", "7.00")), "later.csv")
    assert trace(client, cid, credit[1])["picked_ids"] == [debit[0]]
    rival = register(client, cid, ("rival.csv", statement(A, ("2026-05-19 09:30:00", E, "出", "50.00"))))
    value = graph(client, cid)
    assert value["tracked_ids"] == [int(credit[1])]
    assert value["trace_pending"] == [
        {"anchor_id": credit[1], "direction": "target", "reason": "several_exact_amounts"}]
    assert withdraw(client, cid, rival) == 200
    _check_step(client, cid, credit[1], debit[0], pending=False)


@pytest.mark.parametrize("clock,competes", [
    ("23:59:59", True), ("23:55:00", False), ("15:00:00+00:00", True),
])
def test_a_new_other_book_can_reach_a_mirrored_step_across_midnight(client, make_case, clock, competes):
    cid = make_case()
    imported(client, cid, statement(A, ("2026-05-19 00:00:05", E, "出", "1.00"),
                                    ("2026-05-19 00:00:20", B, "进", "50.00"),
                                    ("2026-05-19 00:00:50", D, "出", "50.00")), "own.csv")
    imported(client, cid, statement(B, ("2026-05-19 00:00:19", A, "出", "50.00")), "payer.csv")
    rows = listing(client, cid)["items"]
    ids = {row["raw_self_account"]: row["id"] for row in rows if row["raw_payee_account"] == A}
    [debit] = [row["id"] for row in rows if row["raw_payee_account"] == D]
    confirm_local_pair(client, cid, [ids[A], ids[B]])
    _main(client, cid, A)
    assert trace(client, cid, ids[B])["picked_ids"] == [debit]
    # A bare 23:55 is too early even with 120 s skew. 15:00 UTC may be midnight locally.
    rival = register(client, cid, ("other.csv", statement(E, ("2026-05-18 " + clock, A, "出", "2.00"))))
    _check_step(client, cid, ids[B], debit, pending=competes)
    assert withdraw(client, cid, rival) == 200
    _check_step(client, cid, ids[B], debit, pending=False)


def _closed_step(client, cid, *, automatic=False):
    # A receives 300, pays B 300, then receives 1.50. B's delayed receipt
    # would be a second possible payment unless it is folded with A's debit.
    cell = _cell(84, [(0, 3)], extra=[("A", "Z", "贷", "300.00", -3600, False),
                                     ("A", "Z", "贷", "1.50", 3600, False),
                                     ("B", "Z", "贷", "50.00", -1800, True)])
    files = _render([cell])
    for item in files.items():
        register(client, cid, item)
    a, b = cell.account("A"), cell.account("B")
    rows = [row for row in listing(client, cid)["items"] if row["amount"] == "300.00"]
    [anchor] = [r["id"] for r in rows if r["raw_payee_account"] == a]
    [debit] = [r for r in rows if r["raw_self_account"] == a and r["raw_payee_account"] == b]
    assert debit["mirror_peer_id"]
    [group] = modal_groups(client, cid, debit["id"])
    assert group["facts"]["rule"] == "closed_side"
    _main(client, cid, a)
    if automatic:
        _main(client, cid, b)
        assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), int(debit["id"])}
    else:
        assert trace(client, cid, anchor)["picked_ids"] == [debit["id"]]
    header = files["B-closed-side.csv"].splitlines()[0].decode()
    rival = f"{header}\n{START + timedelta(days=2)},{b},合成乙,,,贷,300.00,,CNY,SYN-RIVAL,转账,转账\n"
    return anchor, debit["id"], group, ("rival.csv", rival.encode())


def _check_step(client, cid, anchor, debit, *, pending, manual=False):
    value = graph(client, cid)
    assert not value["trace_stale"]
    assert set(value["tracked_ids"]) == ({int(anchor)} if pending and not manual else {int(anchor), int(debit)})
    dots = [{"anchor_id": anchor, "direction": "target", "reason": "order_unknown"}]
    assert value["trace_pending"] == (dots if pending else [])
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert (step["status"], step["rule"]) == (("pending", "order_unknown") if pending else ("proven", "exact_amount"))


def test_rival_on_the_other_book_retracts_and_withdrawal_restores_the_step(client, make_case, database):
    cid = make_case()
    anchor, debit, _, rival = _closed_step(client, cid)
    source = register(client, cid, rival)
    _check_step(client, cid, anchor, debit, pending=True)
    _reopen(database)
    _check_step(client, cid, anchor, debit, pending=True)
    assert withdraw(client, cid, source) == 200
    _check_step(client, cid, anchor, debit, pending=False)


def test_interrupted_import_rechecks_the_fold_after_cold_open(client, make_case, database, monkeypatch):
    cid = make_case()
    anchor, debit, _, rival = _closed_step(client, cid)
    # Simulate losing the post-commit pass entirely, including its error handler.
    with monkeypatch.context() as skipped:
        skipped.setattr(tracing, "after_import", lambda case, batch: 0)
        register(client, cid, rival)
    _reopen(database)
    assert graph(client, cid)["trace_stale"]
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    _check_step(client, cid, anchor, debit, pending=True)


def test_split_withdraws_only_automatic_members_and_reports_once(client, make_case):
    cid = make_case()
    anchor, debit, group, _ = _closed_step(client, cid, automatic=True)
    client.post("/api/track", json={"case_id": cid, "flow_ids": [int(anchor)]}).raise_for_status()
    decide(client, cid, group, "separate").raise_for_status()
    _check_step(client, cid, anchor, debit, pending=True)
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert (step["origin"], step["withdrawn"]) == ("auto", "order_unknown")
    for expected in ({"steps": 1}, None):
        refreshed = client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status().json()
        assert refreshed.get("trace_withdrawn") == expected


@pytest.mark.parametrize("manual", [False, True])
def test_separating_a_rule_pair_respects_manual_additions(client, make_case, database, manual):
    cid = make_case()
    anchor, debit, group, _ = _closed_step(client, cid)
    if manual:
        client.post("/api/track", json={"case_id": cid, "flow_ids": [int(debit)]}).raise_for_status()
    decide(client, cid, group, "separate").raise_for_status()
    _check_step(client, cid, anchor, debit, pending=True, manual=manual)
    _reopen(database)
    _check_step(client, cid, anchor, debit, pending=True, manual=manual)
    decide(client, cid, group, "same").raise_for_status()
    _check_step(client, cid, anchor, debit, pending=False)
