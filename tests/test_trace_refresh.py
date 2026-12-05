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


def canvas(client, database, cid):
    """The default canvas and its dots by original facts, not IDs."""
    names = {row["id"]: (row["payer_account"], row["payee_account"], row["amount"], row["clock"]) for row in database.q_raw(
        """select id,payer_account,payee_account,cast(amount as varchar) amount,cast(trade_time as varchar) clock
           from flows where case_id=?""", [cid])}
    value = graph(client, cid)
    return (sorted(names[int(flow)] for flow in value["tracked_ids"]),
            sorted((names[int(item["anchor_id"])], item["reason"]) for item in value["trace_pending"]))


def main_chain(client, make_case, name, before_c=None):
    """B and C are main accounts; C's import completes the step A→B→C between them."""
    from test_proven_destinations import C
    cid = make_case(name)
    imported(client, cid, statement(B, ("2026-06-12 09:00:00", A, "进", "100.00"),
                                    ("2026-06-12 10:00:00", C, "出", "100.00")), "b.csv", mark_own=True)
    if before_c:
        before_c(cid)
    imported(client, cid, statement(C, ("2026-06-12 10:00:00", B, "进", "100.00"),
                                    ("2026-06-12 11:00:00", D, "出", "30.00")), "c.csv", mark_own=True)
    return cid


def test_automatic_drawing_that_failed_is_completed_on_opening_as_if_it_had_not(client, database, make_case, monkeypatch):
    reference = main_chain(client, make_case, "SYN chain once")
    expected = canvas(client, database, reference)
    assert expected[0], "the step between main accounts is drawn on import"
    working = tracing.between_mains

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(tracing, "between_mains", broken)
    cid = main_chain(client, make_case, "SYN chain failed")
    monkeypatch.setattr(tracing, "between_mains", working)
    # The import stands; the drawing it owes is shown as waiting.
    assert (graph(client, cid)["trace_stale"], canvas(client, database, cid)) == (True, ([], []))
    tracing.refresh_all()                                  # the next start
    assert graph(client, cid)["trace_stale"] is False
    assert canvas(client, database, cid) == expected


def test_completing_the_automatic_drawing_never_draws_back_what_the_user_removed(client, database, make_case, monkeypatch):
    """The user took the automatically drawn B→C off; a later import of C whose drawing failed
    and is completed on opening leaves it off, as the same import would have."""
    from test_proven_destinations import C
    later = statement(C, ("2026-06-12 12:00:00", E, "进", "7.00"))

    def chain_then_removal(name):
        cid = main_chain(client, make_case, name)
        payment = int(rows_by(client, cid)[(B, C, "100.00")])
        assert payment in graph(client, cid)["tracked_ids"]
        assert client.request("DELETE", "/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [payment]}).status_code == 200
        return cid
    reference = chain_then_removal("SYN removed once")
    imported(client, reference, later, "c2.csv", mark_own=True)
    expected = canvas(client, database, reference)
    working = tracing.between_mains

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic failure")
    cid = chain_then_removal("SYN removed failed")
    monkeypatch.setattr(tracing, "between_mains", broken)
    imported(client, cid, later, "c2.csv", mark_own=True)
    monkeypatch.setattr(tracing, "between_mains", working)
    assert graph(client, cid)["trace_stale"] is True
    assert client.post("/api/track/refresh", json={"case_id": cid}).status_code == 200    # opening the case
    assert canvas(client, database, cid) == expected
    assert not any(row[:3] == (B, C, "100.00") for row in canvas(client, database, cid)[0])


def test_a_step_with_nothing_after_it_says_so_in_its_review(client, make_case):
    """(a): no record of either kind after the anchor: nothing to decide and no dot, but the review names why."""
    cid = make_case("SYN nothing after")
    imported(client, cid, statement(A, ("2026-06-13 08:00:00", D, "出", "5.00"),
                                    ("2026-06-13 09:00:00", B, "进", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    detail = trace(client, cid, anchor)
    assert (detail["decision"], detail["reason"]) == ({"status": "none", "rule": None}, "no_candidates")
    assert graph(client, cid)["trace_pending"] == []
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"})
    assert review.status_code == 200, review.text
    assert review.json()["review"]["trace_steps"] == [{"direction": "target", "status": "none", "rule": None,
                                                       "basis": "no_record_after"}]


# Re-review of 7a1bee5 ---------------------------------------------------------

def broken(*args, **kwargs):
    raise RuntimeError("synthetic failure")


def restored_from(client, cid):
    response = client.post("/api/cases/import", files={"file": ("waiting.fundcase", client.get(f"/api/cases/{cid}/export").content)})
    assert response.status_code == 200, response.text
    return response.json()["case_id"]


def refreshed(client, cid):
    assert client.post("/api/track/refresh", json={"case_id": cid}).status_code == 200


def test_a_restored_case_still_waits_when_its_source_waited_for_a_re_decision(client, database, make_case, monkeypatch):
    """High 1 (a): the re-decision after an import failed; the package keeps that, and both cases end alike."""
    from test_proven_destinations import C
    cid = make_case("SYN waiting decision")
    imported(client, cid, statement(A, ("2026-06-14 09:00:00", B, "进", "100.00"), ("2026-06-14 10:00:00", D, "出", "100.00"),
                                    ("2026-06-14 12:00:00", E, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    assert trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])["decision"]["rule"] == "several_exact_amounts"
    working = tracing.after_import
    monkeypatch.setattr(tracing, "after_import", broken)
    imported(client, cid, statement(A, ("2026-06-14 11:00:00", C, "进", "5.00")), "c.csv")
    monkeypatch.setattr(tracing, "after_import", working)
    assert graph(client, cid)["trace_stale"] is True
    restored = restored_from(client, cid)
    assert graph(client, restored)["trace_stale"] is True
    refreshed(client, cid)
    refreshed(client, restored)
    assert canvas(client, database, restored) == canvas(client, database, cid)
    assert any(row[:3] == (A, D, "100.00") for row in canvas(client, database, cid)[0])


def test_a_restored_case_still_owes_the_drawing_its_source_owed(client, database, make_case, monkeypatch):
    """High 1 (b): the drawing between main accounts failed; the package carries the batch it owes."""
    from test_proven_destinations import C
    cid = make_case("SYN owed drawing")
    seed_c(client, cid)
    working = tracing.between_mains
    monkeypatch.setattr(tracing, "between_mains", broken)
    imported(client, cid, statement(B, ("2026-06-15 09:00:00", A, "进", "100.00"),
                                    ("2026-06-15 10:00:00", C, "出", "100.00")), "b.csv", mark_own=True)
    monkeypatch.setattr(tracing, "between_mains", working)
    restored = restored_from(client, cid)
    assert graph(client, restored)["trace_stale"] is True
    refreshed(client, cid)
    refreshed(client, restored)
    assert canvas(client, database, restored) == canvas(client, database, cid)
    assert {row[:3] for row in canvas(client, database, cid)[0]} == {(A, B, "100.00"), (B, C, "100.00")}


def test_a_package_with_no_tracing_rule_version_waits(client, make_case):
    """High 1: a package that does not say which rule decided its tracing state is decided again."""
    import duckdb
    from test_destination_verification import rewrite
    cid = make_case("SYN unknown version")
    imported(client, cid, statement(A, ("2026-06-16 09:00:00", B, "进", "100.00"), ("2026-06-16 10:00:00", D, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    package = rewrite(client.get(f"/api/cases/{cid}/export").content,
                      lambda name, data: None if name in {"trace_status.parquet", "trace_unfinished.parquet"} else data)
    response = client.post("/api/cases/import", files={"file": ("unknown.fundcase", package)})
    assert response.status_code == 200, response.text
    assert graph(client, response.json()["case_id"])["trace_stale"] is True


def seed_c(client, cid):
    """C is a main account: its own statement, with a record unrelated to the chain."""
    from test_proven_destinations import C
    imported(client, cid, statement(C, ("2026-06-01 08:00:00", E, "进", "1.00")), "c0.csv", mark_own=True)


def chain_import(client, cid, monkeypatch=None):
    from test_proven_destinations import C
    if monkeypatch is not None:
        monkeypatch.setattr(tracing, "between_mains", broken)
    imported(client, cid, statement(B, ("2026-06-17 09:00:00", A, "进", "100.00"),
                                    ("2026-06-17 10:00:00", C, "出", "100.00")), "b.csv", mark_own=True)


def test_an_automatically_drawn_step_is_decided_again_like_a_traced_one(client, database, make_case, monkeypatch):
    """High 2: an inflow of B at 09:30 empties the window of A→B; the drawn chain goes, as the
    completed drawing would never have drawn it; withdrawn and imported again, it returns and goes."""
    from test_proven_destinations import C
    later = statement(B, ("2026-06-17 09:30:00", E, "进", "100.00"))
    once = make_case("SYN auto once")
    seed_c(client, once)
    chain_import(client, once)
    chain = {(A, B, "100.00"), (B, C, "100.00")}
    assert {row[:3] for row in canvas(client, database, once)[0]} == chain
    batch = imported(client, once, later, "b2.csv", mark_own=True)["result"]["batch_id"]
    assert canvas(client, database, once) == ([], [])
    late = make_case("SYN auto late")
    seed_c(client, late)
    working = tracing.between_mains
    chain_import(client, late, monkeypatch)
    monkeypatch.setattr(tracing, "between_mains", working)
    imported(client, late, later, "b2.csv", mark_own=True)
    refreshed(client, late)
    assert canvas(client, database, late) == canvas(client, database, once) == ([], [])
    assert client.delete(f"/api/batches/{batch}", params={"case_id": once}).status_code == 200
    assert {row[:3] for row in canvas(client, database, once)[0]} == chain
    imported(client, once, later, "b2.csv", mark_own=True)
    assert canvas(client, database, once) == ([], [])


def test_a_judgment_answers_the_step_on_every_canvas_that_traced_it(client, database, make_case):
    """Low 2: the step was traced on the default canvas and on another; the judgment draws its choice on both."""
    from test_proven_destinations import judge
    cid = make_case("SYN judged everywhere")
    imported(client, cid, statement(A, ("2026-06-18 09:00:00", B, "进", "100.00"), ("2026-06-18 10:00:00", D, "出", "100.00"),
                                    ("2026-06-18 11:00:00", E, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    other = client.post("/api/canvases/save", json={"case_id": cid, "name": "第二画布", "snapshot": {}}).json()["canvas_id"]
    ids = rows_by(client, cid)
    anchor, chosen = int(ids[(B, A, "100.00")]), int(ids[(A, E, "100.00")])
    for canvas_id in (0, other):
        response = client.post("/api/track/bulk", json={"case_id": cid, "canvas_id": canvas_id, "flow_ids": [anchor],
                                                         "direction": "target", "x": 5})
        assert response.status_code == 200, response.text
    judge(client, cid, anchor, chosen)
    second = client.get("/api/graph", params={"case_id": cid, "canvas_id": other}).json()
    assert (sorted(second["tracked_ids"]), second["trace_pending"]) == (sorted([anchor, chosen]), [])
