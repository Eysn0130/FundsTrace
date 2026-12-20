"""A unique amount must not override a contradictory movement in the same book."""
import pytest

from app import ledger_navigation
from app.services import tracing
from app.services.decisions import registry
from test_proven_destinations import A, B, C, D, E, graph, imported, rows_by, statement, trace


def _row(database, cid, clock, peer, signed, balance):
    payer, payee = (peer, A) if signed > 0 else (A, peer)
    return database.q("""insert into flows(case_id,trade_time,self_account,payer_account,payee_account,
        amount,balance,currency) values (?,?,?,?,?,?,?,'CNY') returning *""",
        [cid, "2026-05-19 " + clock if clock else None, A, payer, payee, abs(signed), balance])[0]


@pytest.mark.parametrize("direction", ["target", "source"])
@pytest.mark.parametrize("balances,rule", [
    ((101, 51, 101), "direction_contradicted"),  # Both signs reversed.
    ((101, 51, 1), "direction_contradicted"),    # Only the receipt lowers the balance.
    ((1, 51, 101), "direction_contradicted"),    # Only the payment raises it.
    ((1, 51, 1), "exact_amount"),
    ((None, None, None), "exact_amount"),
    ((1, 51, "100.99"), "exact_amount"),         # An unexplained gap, not an exact opposite.
])
def test_each_leg_uses_its_immediately_preceding_balance(database, make_case, direction, balances, rule):
    cid = make_case()
    _row(database, cid, "09:00:00", E, -1, balances[0])
    credit = _row(database, cid, "09:01:00", B, 50, balances[1])
    debit = _row(database, cid, "09:02:00", D, -50, balances[2])
    anchor, candidate = (credit, debit) if direction == "target" else (debit, credit)
    result = ledger_navigation.proven(cid, A, anchor, direction)
    assert result["rule"] == rule
    assert [r["id"] for r in result["candidates"]] == [candidate["id"]]
    if rule == "exact_amount":
        assert result["status"] == "proven" and [r["id"] for r in result["rows"]] == [candidate["id"]]
    else:
        assert result["status"] == "pending" and not result["rows"]


@pytest.mark.parametrize("direction", ["target", "source"])
def test_the_whole_run_and_competition_are_kept(database, make_case, direction):
    cid = make_case()
    sign = -1 if direction == "target" else 1
    anchor = _row(database, cid, "09:05:00" if sign == 1 else "09:01:00", B, -50 * sign, 100)
    # Target: 100 -> 80 -> 110 instead of 50. Source: 100 -> 80 instead of 120 -> 110.
    if sign == 1:
        _row(database, cid, "09:01:00", E, -1, 100)
    first = _row(database, cid, "09:02:00", C, 20 * sign, 80)
    second = _row(database, cid, "09:03:00", D, 30 * sign, 110)
    result = ledger_navigation.proven(cid, A, anchor, direction)
    assert (result["status"], result["rule"], result["rows"]) == ("pending", "direction_contradicted", [])
    assert {r["id"] for r in result["candidates"]} == {first["id"], second["id"]}


def test_no_inference_from_an_unrelated_pair_or_an_ambiguous_clock(database, make_case):
    cid = make_case()
    _row(database, cid, "07:00:00", E, -1, 5)
    _row(database, cid, "07:05:00", E, -1, 6)  # Wrong, but outside the step.
    anchor = _row(database, cid, "09:01:00", B, 50, 56)
    _row(database, cid, "09:02:00", D, -50, 6)
    _row(database, cid, "09:02:00", C, -10, 16)  # Order within this second is unknown.
    assert ledger_navigation.proven(cid, A, anchor, "target")["rule"] == "exact_amount"


def _book(*rows):
    lines = statement(A, *((f"2026-05-19 {clock}", peer, side, amount) for clock, peer, side, amount, _ in rows))
    return "".join(f"{line},{value}\n" for line, value in zip(
        lines.decode().splitlines(), ["余额", *(row[-1] for row in rows)], strict=True)).encode()


_BOOK = [("09:00:00", E, "出", "1.00", "101.00"), ("09:01:00", B, "进", "50.00", "51.00"),
         ("09:02:00", D, "出", "50.00", "101.00")]


@pytest.mark.parametrize("direction", ["target", "source"])
@pytest.mark.parametrize("previous", ["trace-window-v12", "trace-window-v15", "trace-window-v16"])
def test_import_trace_and_reopen_do_not_promote_a_reversed_match(client, make_case, database, direction, previous):
    cid = make_case("SYN reverse balance")
    imported(client, cid, _book(*_BOOK), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor = ids[(B, A, "50.00") if direction == "target" else (A, D, "50.00")]
    detail = trace(client, cid, anchor, direction)
    assert detail["decision"] == {"status": "pending", "rule": "direction_contradicted"}
    assert detail["picked_ids"] == []
    assert registry.classes()["direction_contradicted"] == "improvable"
    database.x("update trace_status set policy=? where case_id=?", [previous, cid])
    assert graph(client, cid)["trace_stale"]
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    value = graph(client, cid)
    assert not value["trace_stale"] and value["tracked_ids"] == [int(anchor)]
    assert value["trace_pending"] == [{"anchor_id": anchor, "direction": direction, "reason": "direction_contradicted"}]
    assert database.q("select policy from trace_status where case_id=?", [cid]) == [{"policy": "trace-window-v19"}]
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": True})
    assert review.json()["review"]["trace_steps"] == [{"direction": direction, **detail["decision"]}]


def test_no_balance_link_across_files(client, make_case):
    cid = make_case("SYN two books")
    for i, row in enumerate(_BOOK):
        imported(client, cid, _book(row), f"book{i}.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    result = trace(client, cid, ids[B, A, "50.00"])
    assert result["decision"] == {"status": "proven", "rule": "exact_amount"}
    assert result["picked_ids"] == [ids[A, D, "50.00"]]


def test_a_contradicted_competitor_is_not_dropped_to_get_a_unique_match(database, make_case):
    cid = make_case()
    anchor = _row(database, cid, "09:00:00", B, 50, 150)
    chosen = _row(database, cid, "09:01:00", D, -50, 100)
    rival = _row(database, cid, "09:02:00", C, -20, 120)
    result = ledger_navigation.proven(cid, A, anchor, "target")
    assert (result["status"], result["rule"], result["rows"]) == ("pending", "direction_contradicted", [])
    assert [r["id"] for r in result["candidates"]] == [chosen["id"], rival["id"]]


def test_the_previous_day_can_witness_the_anchor_but_not_across_an_unknown_time(database, make_case):
    cid = make_case()
    prior = _row(database, cid, "09:00:00", E, -1, 101)
    database.x("update flows set trade_time=trade_time - interval '1 day' where id=?", [prior["id"]])
    anchor = _row(database, cid, "09:01:00", B, 50, 51)
    _row(database, cid, "09:02:00", D, -50, 1)
    assert ledger_navigation.proven(cid, A, anchor, "target")["rule"] == "direction_contradicted"
    _row(database, cid, None, C, -100, 1)
    assert ledger_navigation.proven(cid, A, anchor, "target")["rule"] == "order_unknown"


def test_an_old_amount_match_is_retracted_but_a_user_judgment_survives(client, make_case, database, monkeypatch):
    from test_proven_destinations import judge
    from test_trace_review import review
    from test_trace_route import _reopen

    cid = make_case("SYN stale step")
    imported(client, cid, _book(*_BOOK), "original.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor, chosen = ids[B, A, "50.00"], ids[A, D, "50.00"]
    # Construct the old drawn state through the same public trace entry.
    with monkeypatch.context() as old:
        old.setattr(tracing, "TRACE_POLICY", "trace-window-v12")
        old.setattr(ledger_navigation, "_direction_contradicted", lambda *args: False)
        assert trace(client, cid, anchor)["picked_ids"] == [chosen]
    _reopen()
    tracing.refresh_all()
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert graph(client, cid)["trace_pending"][0]["reason"] == "direction_contradicted"
    judge(client, cid, anchor, chosen)
    database.x("update trace_status set policy='trace-window-v12' where case_id=?", [cid])
    _reopen()
    tracing.refresh_all()
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), int(chosen)}
    assert not graph(client, cid)["trace_pending"]
    assert review(client, cid, anchor)["review"]["trace_steps"][0]["rule"] == "user_judgment"


def test_an_automatic_step_keeps_the_conflict_on_the_visible_credit(client, make_case):
    cid = make_case("SYN automatic contradiction")
    imported(client, cid, _book(*_BOOK), "auto.csv")
    ids = rows_by(client, cid)
    anchor = ids[B, A, "50.00"]
    client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [int(anchor)]}).raise_for_status()
    for account in (A, D):
        client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
    value = graph(client, cid)
    assert value["tracked_ids"] == [int(anchor)]
    assert value["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "direction_contradicted"}]


@pytest.mark.parametrize("direction", ["target", "source"])
def test_an_untimed_competitor_in_a_later_import_cannot_leave_an_old_match_on_the_graph(client, make_case, direction):
    cid = make_case("SYN untimed competitor")
    imported(client, cid, _book(("09:00:00", E, "出", "1.00", "1.00"),
                                ("09:01:00", B, "进", "50.00", "51.00"),
                                ("09:02:00", D, "出", "50.00", "1.00"),
                                ("09:03:00", E, "进", "3.00", "4.00")), "matched.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    credit, debit = ids[B, A, "50.00"], ids[A, D, "50.00"]
    anchor, selected = (credit, debit) if direction == "target" else (debit, credit)
    assert trace(client, cid, anchor, direction)["picked_ids"] == [selected]
    # The dated entry is outside both ends of the window. Its untimed peer is not.
    date = "2026-04-01" if direction == "target" else "2026-06-01"
    side = "出" if direction == "target" else "进"
    batch = imported(client, cid, statement(A, ("", C, side, "50.00"),
                                           (date + " 10:00:00", C, side, "7.00")), "gap.csv")
    value = graph(client, cid)
    assert value["tracked_ids"] == [int(anchor)]
    assert value["trace_pending"] == [{"anchor_id": anchor, "direction": direction, "reason": "order_unknown"}]
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), int(selected)}
