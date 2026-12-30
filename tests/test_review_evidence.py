"""A change to another supporting book invalidates the same analysis revision."""
import pytest
from fastapi import HTTPException

from app import account_identity, analysis_snapshot, db, statement_support
from app.services import trace_review
from app.services.decisions import pair_group, queue
from test_candidate_pair_support import _answers, _witness
from test_dual_statement_proof import _settled
from test_ledger_witness import _absent
from test_pair_assessed import _books, _runtime
from test_product_card_queue import local
from test_trace_review import review


def test_review_and_background_proof_expire_together(client, database, make_case, local, monkeypatch):
    cid, anchor, _ = _books(client, make_case)
    case = int(cid)
    source, _ = _witness(case, client)
    before = _answers(case)
    revision = analysis_snapshot.revision(case)
    card = review(client, case, anchor)
    query = {"case_id": case, "x": 1, "review": True}
    headers = {"X-FundsTrace-Review": card["review"]["token"]}
    selection = {"case_id": case, "flow_ids": [anchor]}
    assert client.post("/api/context/summary", json=selection, headers=headers).status_code == 200
    assert client.get(f"/api/context/{anchor}", params={**query, "review": False}).status_code == 200
    # Hold both requests before the worker can borrow a model.
    pending = []
    runtime, _ = _runtime(local, monkeypatch)
    monkeypatch.setattr(pair_group, "MODEL_PATH", True)
    service = queue.for_app(client.app)

    def hold(item, *, front):
        assert front
        pending.append(item)
        return True

    monkeypatch.setattr(service, "submit", hold)
    position, = pair_group.feed(case)
    assert pair_group.ask(client.app, case, position)["state"] == "pending"
    assert pair_group.schedule(client.app, case, 0, anchor, card)["state"] == "pending"
    assert len(pending) == 2 and all(isinstance(item.evidence(), queue.Evidence) for item in pending)
    deferred = []
    with _absent(case, source), monkeypatch.context() as changed:
        changed.setattr(account_identity, "verify_later", deferred.append)
        assert any(statement_support.changed(case))
        live = [isinstance(item.evidence(), queue.Evidence) for item in pending]
        states = [client.get(f"/api/context/{anchor}", params={**query, "review": False}).status_code,
                  client.get(f"/api/context/{anchor}", params=query).status_code,
                  client.get(f"/api/context/{anchor}", params=query, headers=headers).status_code,
                  client.post("/api/context/summary", json=selection, headers=headers).status_code,
                  client.get(f"/api/context/{anchor}/record/{anchor}",
                             params={"case_id": case}, headers=headers).status_code]
        assert (live, states) == ([False, False], [409] * 5)
        with db._lock, pytest.raises(HTTPException) as error:
            trace_review.verify_selection(card["review"]["token"], case, 0, [], [anchor])
        assert error.value.status_code == 409
        assert pair_group.ask(client.app, case, position) is None
        assert len(pending) == 2 and not runtime.seen and set(deferred) == {case}
        assert analysis_snapshot.revision(case) == revision and _answers(case) == before
    account_identity.verify_later(case)
    _settled(case)
    assert analysis_snapshot.revision(case) == revision and _answers(case) == before
    assert client.post("/api/context/summary", json=selection, headers=headers).status_code == 200


def test_source_loss_in_a_review_rolls_back_the_selection(client, database, make_case, monkeypatch):
    from contextlib import ExitStack
    from app.services import tracing
    from test_mirror_pending_groups import payee, payer, LATER
    from test_cross_source_support import register

    case = int(make_case("SYN changed during selection"))
    source, _ = _witness(case, client)
    register(client, case, payer("2026-01-02 10:00:00"))
    register(client, case, payee(LATER))
    _settled(case)
    row, = db.q_raw("""select m.flow_id from mirror_group_members m
                       where m.case_id=? and m.side='payer'""", [case])
    anchor = row["flow_id"]
    card = review(client, case, anchor)
    data = {"case_id": case, "expected_ids": [], "desired_ids": [anchor], "review_token": card["review"]["token"]}
    revision = analysis_snapshot.revision(case)
    tracked = "select flow_id from tracked_flows where case_id=? and canvas_id=0"
    assert not db.q_raw(tracked, [case])
    changes = []
    with ExitStack() as missing, monkeypatch.context() as altered:
        judge = tracing.judged
        altered.setattr(account_identity, "verify_later", changes.append)

        def lose(*args, **kwargs):
            result = judge(*args, **kwargs)
            assert db.q_raw(tracked, [case]) == [{"flow_id": anchor}]
            missing.enter_context(_absent(case, source))
            assert any(statement_support.changed(case))
            return result

        altered.setattr(tracing, "judged", lose)
        assert client.put("/api/track/state", json=data).status_code == 409
        assert not db.q_raw(tracked, [case])
        assert changes and set(changes) == {case}
        assert analysis_snapshot.revision(case) == revision
    assert client.put("/api/track/state", json=data).status_code == 200
    assert db.q_raw(tracked, [case]) == [{"flow_id": anchor}]


def test_no_publication_if_support_disappears_while_reading(client, database, make_case, monkeypatch):
    from contextlib import ExitStack
    from app import main
    case = int(make_case("SYN support expires during read"))
    source, _ = _witness(case, client)
    flow = db.q_raw("select min(id) anchor from effective_flows where case_id=?", [case])[0]["anchor"]
    query = {"case_id": case, "x": 1, "side": "payer"}
    path = f"/api/context/{flow}"
    original = client.get(path, params=query).raise_for_status().json()
    changes = []
    with ExitStack() as missing, monkeypatch.context() as altered:
        read = main._context
        altered.setattr(account_identity, "verify_later", changes.append)

        def lose(*args, **kwargs):
            result = read(*args, **kwargs)
            missing.enter_context(_absent(case, source))
            assert any(statement_support.changed(case))
            return result

        altered.setattr(main, "_context", lose)
        assert client.get(path, params=query).status_code == 409
        assert changes == [case]
    assert client.get(path, params=query).raise_for_status().json() == original
