"""Recheck retained evidence for a queued trace even without a review token."""
from app import account_identity, statement_support
from app.services.decisions import queue, trace_route
from test_candidate_pair_support import _witness
from test_ledger_witness import _absent
from test_product_card_queue import local
from test_proven_destinations import graph, trace
from test_trace_route import _case


def test_bulk_trace_without_a_review_token_rechecks_live_support(client, database, make_case, local, monkeypatch):
    cid, anchor, _, _ = _case(client, make_case)
    case = int(cid)
    source, _ = _witness(case, client)
    anchor = int(anchor)
    runtime = local()
    # Hold a real queue item without requesting a verdict. Only the
    # synthetic stand-in is configured, even if admission regresses.
    pending = []
    monkeypatch.setattr(trace_route, "rule_result", lambda *args: None)
    monkeypatch.setattr(trace_route, "MODEL_PATH", True)

    def hold(item, *, front):
        assert front and item.domain == "trace"
        pending.append(item)
        return True

    monkeypatch.setattr(queue.for_app(client.app), "submit", hold)
    detail = trace(client, case, anchor, x=1)
    assert detail["decision"]["status"] == "pending" and detail["model_check"]["state"] == "pending"
    item, = pending
    assert isinstance(item.evidence(), queue.Evidence)
    before = graph(client, case)
    assert before["tracked_ids"] == [anchor]
    seen = []
    with _absent(case, source), monkeypatch.context() as stale:
        stale.setattr(account_identity, "verify_later", seen.append)
        assert any(statement_support.changed(case))
        assert item.evidence() == "stale"
        assert trace_route.schedule(client.app, case, 0, anchor) is None
        assert len(pending) == 1 and set(seen) == {case}
        assert not runtime.seen
    after = graph(client, case)
    for key in ("tracked_ids", "analysis_revision", "trace_pending", "membership_digest"):
        assert after[key] == before[key]
