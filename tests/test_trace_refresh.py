"""Tracing that waits for a re-decision is kept, shown and done later (third review, ruling on L5).

A failed re-decision after an import leaves the import standing and marks
the case; a case decided by another rule version is marked too. The canvas
reports it, and the next start or opening of the case decides it again and
clears the mark. A restored case is current: a restore is no re-decision.
"""
from app.services import tracing
from test_proven_destinations import A, B, D, E, graph, imported, rows_by, statement, trace


def traced_case(client, make_case, name):
    cid = make_case(name)
    imported(client, cid, statement(A, ("2026-06-10 09:00:00", B, "进", "100.00"),
                                    ("2026-06-10 10:00:00", D, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    assert trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])["decision"]["status"] == "proven"
    return cid


def dots(client, cid):
    return [item["reason"] for item in graph(client, cid)["trace_pending"]]


def test_a_failed_re_decision_is_kept_shown_and_done_on_opening(client, make_case, monkeypatch):
    cid = traced_case(client, make_case, "SYN failed re-decision")
    assert graph(client, cid)["trace_stale"] is False

    def broken(case_id, batch_id):
        raise RuntimeError("synthetic failure")
    working = tracing.after_import
    monkeypatch.setattr(tracing, "after_import", broken)
    job = imported(client, cid, statement(A, ("2026-06-10 11:00:00", E, "出", "100.00")), "e.csv")
    assert job["stage"] == "done"
    # The import stands; the competitor it brought is not yet weighed, and the canvas says so.
    value = graph(client, cid)
    assert (value["trace_stale"], dots(client, cid)) == (True, [])
    monkeypatch.setattr(tracing, "after_import", working)
    refreshed = client.post("/api/track/refresh", json={"case_id": cid})
    assert refreshed.status_code == 200, refreshed.text
    assert (graph(client, cid)["trace_stale"], dots(client, cid)) == (False, ["several_exact_amounts"])


def test_a_case_decided_by_another_rule_version_is_decided_again_on_start(client, database, make_case):
    cid = traced_case(client, make_case, "SYN old rule")
    database.x("update trace_status set policy='trace-window-v1' where case_id=?", [cid])
    database.x("insert into flows(case_id,trade_no,trade_time,payer_account,payer_name,payee_account,payee_name,"
               "self_account,self_name,amount,currency,summary) values (?,?,?,?,?,?,?,?,?,?,?,?)",
               [cid, "SYN-LATE", "2026-06-10 11:00:00", A, "甲", E, "戊", A, "甲", 100, "CNY", "转账"])
    assert graph(client, cid)["trace_stale"] is True
    tracing.refresh_all()
    assert (graph(client, cid)["trace_stale"], dots(client, cid)) == (False, ["several_exact_amounts"])


def test_a_restored_case_is_current(client, make_case):
    cid = traced_case(client, make_case, "SYN restored current")
    restored = client.post("/api/cases/import", files={"file": ("current.fundcase", client.get(f"/api/cases/{cid}/export").content)})
    assert restored.status_code == 200, restored.text
    assert graph(client, restored.json()["case_id"])["trace_stale"] is False
