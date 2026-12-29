"""A registered statement can invalidate the balance proof of a saved trace."""
import pytest

from app import balance_chain, db
from app.services import tracing
from test_proven_destinations import A, B, C, graph, imported, judge, rows_by, trace
from test_trace_proof_grades import ledger
from test_trace_review import review
from test_trace_route import _case, _reopen
from test_trial_trace_decision import AVAILABLE, BALANCE, declaration, intake_note


def _register(client, cid, monkeypatch, **changes):
    raw = declaration(**{"account": A, "issuer": "SYN-bank", "day": "2026-05-01", "balance": AVAILABLE, **changes})
    # Only registration uses the description intake fixture. A plain text
    # upload can instead be an unknown table, which would test a journal gap.
    with monkeypatch.context() as intake:
        intake.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
        note = intake_note(client, cid, raw)
    [row] = db.q_raw("""select disposition,json_extract_string(details_json,'$.balance_statement') statement_json
                        from import_records where case_id=? and source_id=?""", [cid, note["source_id"]])
    assert row["disposition"] == "auxiliary" and balance_chain.read_statement(row["statement_json"])
    return note


def _withdraw(client, cid, note):
    client.delete(f"/api/v1/cases/{cid}/sources/{note['source_id']}/operation",
                  params={"expected_batch_id": note["batch_id"]}).raise_for_status()


def _route(client, cid, anchor, out, *, blocked):
    view = graph(client, cid)
    assert not view["trace_stale"]
    assert set(view["tracked_ids"]) == ({int(anchor)} if blocked else set(map(int, [anchor, *out])))
    assert view["trace_pending"] == ([{"anchor_id": anchor, "direction": "target", "reason": "no_exact_amount"}]
                                      if blocked else [])
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    if blocked:
        assert step["status"] == "pending" and "route_result" not in step and "conditional_range" not in step
        assert not db.q_raw("select 1 from trace_requests where case_id=? and route_receipt_json is not null", [cid])
    else:
        assert step["route_actor"] == "rule" and step["route_result"] == "destination" and step["row_ids"] == out
        assert step["proof"]["lower"] == step["proof"]["upper"] == "50.03"


def test_balance_note_retracts_the_drawn_route_and_withdrawal_restores_it(client, make_case, monkeypatch):
    cid, anchor, out, _ = _case(client, make_case)
    assert trace(client, cid, anchor)["picked_ids"] == out
    note = _register(client, cid, monkeypatch)
    _route(client, cid, anchor, out, blocked=True)
    _reopen()
    _route(client, cid, anchor, out, blocked=True)
    # A second statement only covers the preceding posting, in the same
    # closed segment. The first withdrawal cannot clear that veto.
    previous = _register(client, cid, monkeypatch, day="2026-04-30")
    _withdraw(client, cid, note)
    _route(client, cid, anchor, out, blocked=True)
    _withdraw(client, cid, previous)
    _route(client, cid, anchor, out, blocked=False)
    _reopen()
    _route(client, cid, anchor, out, blocked=False)


def test_other_scope_or_book_balance_does_not_retract_the_route(client, make_case, monkeypatch):
    cid, anchor, out, _ = _case(client, make_case)
    assert trace(client, cid, anchor)["picked_ids"] == out
    for changes in ({"account": B}, {"currency": "USD"}, {"day": "2026-05-20"}, {"balance": BALANCE}):
        _register(client, cid, monkeypatch, **changes)
        _route(client, cid, anchor, out, blocked=False)


@pytest.mark.parametrize("automatic", [True, False], ids=["between-mains", "reverse-trace"])
def test_same_second_order_lost_with_the_balance_proof(client, make_case, monkeypatch, automatic):
    cid = make_case("SYN main accounts and a tied posting")
    raw = ledger(-100, ("2026-05-01 09:00:00", B, "进", "100.00"),
                 ("2026-05-01 09:00:00", C, "出", "100.00"))
    imported(client, cid, raw, "main.csv")
    for account in ((A, C) if automatic else (A,)):
        client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
    ids = rows_by(client, cid)
    anchor, debit = ids[B, A, "100.00"], ids[A, C, "100.00"]
    if not automatic:
        assert trace(client, cid, debit, direction="source")["picked_ids"] == [anchor]
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), int(debit)}
    note = _register(client, cid, monkeypatch)
    if automatic:
        assert note["trace_withdrawn"] == {"steps": 1}
        assert graph(client, cid)["tracked_ids"] == []
    else:
        assert graph(client, cid)["tracked_ids"] == [int(debit)]
        assert graph(client, cid)["trace_pending"] == [
            {"anchor_id": debit, "direction": "source", "reason": "order_unknown"}]
    _reopen()
    [step] = review(client, cid, anchor if automatic else debit)["review"]["trace_steps"]
    assert step["status"] == "pending" and step["rule"] == "order_unknown"
    if automatic:
        assert step["origin"] == "auto" and step["withdrawn"] == "order_unknown"
    client.delete(f"/api/batches/{note['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), int(debit)}


def test_withdrawing_the_statement_and_refreshing_v7_keep_the_users_judgment(client, make_case, monkeypatch):
    cid, anchor, out, _ = _case(client, make_case)
    note = _register(client, cid, monkeypatch)
    assert trace(client, cid, anchor)["picked_ids"] == []
    judge(client, cid, anchor, out[0])
    _withdraw(client, cid, note)
    db.x("update trace_status set policy='trace-window-v7' where case_id=?", [cid])
    _reopen()
    tracing.refresh_all()
    view = graph(client, cid)
    assert not view["trace_stale"] and not view["trace_pending"]
    assert set(view["tracked_ids"]) == {int(anchor), int(out[0])}
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert step["rule"] == "user_judgment" and step["status"] == "judged"


@pytest.mark.parametrize("blocked", [False, True])
def test_start_rechecks_both_v7_outcomes_after_an_auxiliary_only_change(client, make_case, monkeypatch, blocked):
    cid, anchor, out, _ = _case(client, make_case)
    # v7 missed a description-only operation, in either direction.
    with monkeypatch.context() as old:
        old.setattr(tracing, "TRACE_POLICY", "trace-window-v7")
        old.setattr(tracing, "_journal_changes", lambda *_: set())
        if blocked:
            assert trace(client, cid, anchor)["picked_ids"] == out
            _register(client, cid, monkeypatch)
        else:
            note = _register(client, cid, monkeypatch)
            assert trace(client, cid, anchor)["picked_ids"] == []
            _withdraw(client, cid, note)
    _reopen()
    assert graph(client, cid)["trace_stale"]
    tracing.refresh_all()
    _route(client, cid, anchor, out, blocked=blocked)
