"""Tracing that waits for a re-decision is kept, shown and done later (third review, ruling on L5).

A failed re-decision after an import leaves the import standing and marks
the case; a case decided by another rule version is marked too. The canvas
reports it, and the next start or opening of the case decides it again and
clears the mark. A restored case is current: a restore is no re-decision.
"""
import contextlib
import time

import pytest

from app import foreground
from app.services import tracing
from test_proven_destinations import A, B, C, D, E, closed, drawn_by_amount, graph, imported, rows_by, statement, trace


def traced_case(client, make_case, name):
    cid = make_case(name)
    imported(client, cid, closed(A, ("2026-06-10 09:00:00", B, "进", "100.00"),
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
    from test_proven_destinations import C, main_book
    cid = make_case(name)
    imported(client, cid, main_book(B, "2026-06-12"), "b.csv", mark_own=True)
    if before_c:
        before_c(cid)
    imported(client, cid, main_book(C, "2026-06-12"), "c.csv", mark_own=True)
    return cid


def test_automatic_drawing_that_failed_is_completed_on_opening_as_if_it_had_not(client, database, make_case, monkeypatch):
    reference = main_chain(client, make_case, "SYN chain once")
    expected = canvas(client, database, reference)
    assert expected[0], "the step between main accounts is drawn on import"
    working = tracing.between_mains

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(tracing, "between_mains", broken)
    # The next import has the background take up what the first owes; this process ends before it gets there.
    background = tracing.refresh_later
    monkeypatch.setattr(tracing, "refresh_later", lambda case_id: None)
    cid = main_chain(client, make_case, "SYN chain failed")
    monkeypatch.setattr(tracing, "between_mains", working)
    # The import stands; the drawing it owes is shown as waiting.
    assert (graph(client, cid)["trace_stale"], canvas(client, database, cid)) == (True, ([], []))
    monkeypatch.setattr(tracing, "refresh_later", background)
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
                                                       "basis": "no_record_after",
                                                       "ledger_end": {"state": "seen", "at": "2026-06-13 09:00:00"}}]


# Re-review of 7a1bee5 ---------------------------------------------------------

def broken(*args, **kwargs):
    raise RuntimeError("synthetic failure")


def restored_from(client, cid):
    response = client.post("/api/cases/import", files={"file": ("waiting.fundcase", client.get(f"/api/cases/{cid}/export").content)})
    assert response.status_code == 200, response.text
    return response.json()["case_id"]


def refreshed(client, cid):
    # An import says "done" shortly before its thread ends; until then a refresh answers that the case still waits.
    deadline = time.monotonic() + 30
    while foreground.importing():
        assert time.monotonic() < deadline, "the thread of an import did not end"
        time.sleep(.01)
    assert client.post("/api/track/refresh", json={"case_id": cid}).status_code == 200


@pytest.fixture()
def undecided(monkeypatch):
    """No background pass between an import and what the test reads: the reading of ledger identities ends with one."""
    monkeypatch.setattr(tracing, "refresh_later", lambda case_id: None)


def test_a_restored_case_still_waits_when_its_source_waited_for_a_re_decision(client, database, make_case, monkeypatch, undecided):
    """High 1 (a): the re-decision after an import failed; the package keeps that, and both cases end alike."""
    from test_proven_destinations import C
    cid = make_case("SYN waiting decision")
    imported(client, cid, closed(A, ("2026-06-14 09:00:00", B, "进", "100.00"), ("2026-06-14 10:00:00", D, "出", "100.00"),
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


def test_a_restored_case_still_owes_the_drawing_its_source_owed(client, database, make_case, monkeypatch, undecided):
    """High 1 (b): the drawing between main accounts failed; the package carries the batch it owes."""
    from test_proven_destinations import C
    cid = make_case("SYN owed drawing")
    seed_c(client, cid)
    working = tracing.between_mains
    monkeypatch.setattr(tracing, "between_mains", broken)
    imported(client, cid, closed(B, ("2026-06-15 09:00:00", A, "进", "100.00"),
                                    ("2026-06-15 10:00:00", C, "出", "100.00")), "b.csv", mark_own=True)
    monkeypatch.setattr(tracing, "between_mains", working)
    restored = restored_from(client, cid)
    assert graph(client, restored)["trace_stale"] is True
    refreshed(client, cid)
    refreshed(client, restored)
    assert canvas(client, database, restored) == canvas(client, database, cid)
    assert {row[:3] for row in canvas(client, database, cid)[0]} == {(A, B, "100.00"), (B, C, "100.00")}


def test_a_package_with_no_tracing_rule_version_waits(client, make_case, undecided):
    """High 1: a package that does not say which rule decided its tracing state is decided again."""
    import duckdb
    from test_destination_verification import rewrite
    cid = make_case("SYN unknown version")
    imported(client, cid, closed(A, ("2026-06-16 09:00:00", B, "进", "100.00"), ("2026-06-16 10:00:00", D, "出", "100.00")), "a.csv")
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
    imported(client, cid, closed(B, ("2026-06-17 09:00:00", A, "进", "100.00"),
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


# Review of 2a9c0a7 ------------------------------------------------------------

COMPETITOR = statement(B, ("2026-06-17 09:30:00", E, "进", "100.00"))


def withdrawn(client, cid, batch):
    assert client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code == 200


def chain_rows(client, database, cid):
    return {row[:3] for row in canvas(client, database, cid)[0]}


def test_the_automatic_canvas_does_not_depend_on_the_order_of_the_files(client, database, make_case):
    """High 1: B's competing inflow at 09:30 comes before or after the chain; withdrawn, the chain is drawn either way."""
    from test_proven_destinations import C
    chain = {(A, B, "100.00"), (B, C, "100.00")}
    first = make_case("SYN chain then competitor")
    seed_c(client, first)
    chain_import(client, first)
    batch = imported(client, first, COMPETITOR, "b2.csv", mark_own=True)["result"]["batch_id"]
    second = make_case("SYN competitor then chain")
    seed_c(client, second)
    other = imported(client, second, COMPETITOR, "b2.csv", mark_own=True)["result"]["batch_id"]
    chain_import(client, second)
    assert canvas(client, database, first) == canvas(client, database, second) == ([], [])
    withdrawn(client, first, batch)
    withdrawn(client, second, other)
    assert canvas(client, database, first) == canvas(client, database, second)
    assert chain_rows(client, database, second) == chain


def test_owed_drawing_completed_while_the_competitor_stands_is_drawn_once_it_goes(client, database, make_case, monkeypatch):
    """High 1: the chain's drawing failed; it is completed with the competitor present, then the competitor is withdrawn."""
    from test_proven_destinations import C
    cid = make_case("SYN owed then withdrawn")
    seed_c(client, cid)
    working = tracing.between_mains
    chain_import(client, cid, monkeypatch)
    monkeypatch.setattr(tracing, "between_mains", working)
    batch = imported(client, cid, COMPETITOR, "b2.csv", mark_own=True)["result"]["batch_id"]
    refreshed(client, cid)
    assert (graph(client, cid)["trace_stale"], canvas(client, database, cid)) == (False, ([], []))
    withdrawn(client, cid, batch)
    assert chain_rows(client, database, cid) == {(A, B, "100.00"), (B, C, "100.00")}


def settled(client, cid, seconds=120):
    """The canvas once the background refresh is done; nobody asks for it."""
    deadline = time.monotonic() + seconds
    while graph(client, cid)["trace_stale"]:
        assert time.monotonic() < deadline, "the background refresh did not finish"
        time.sleep(.2)


def test_a_batch_past_the_step_limit_is_drawn_in_the_background_as_small_imports_would(client, database, make_case, monkeypatch):
    """Ruling on 88545dc: eleven steps exceed the import's limit of ten; the receipt says so, and without
    any refresh asked for, the background draws the canvas that the same rows imported a few at a time draw.
    By the amount, as before v38: what the balances prove across several files is another question."""
    pairs = [(f"2026-06-23 {9 + index // 2:02d}:{30 * (index % 2):02d}:00", f"2026-06-23 {9 + index // 2:02d}:{30 * (index % 2) + 10:02d}:00",
              f"{100 + index}.00") for index in range(11)]
    rows = [row for paid, sent, amount in pairs for row in ((paid, A, "进", amount), (sent, C, "出", amount))]
    with drawn_by_amount(monkeypatch):
        small = make_case("SYN a few at a time")
        seed_c(client, small)
        for start in range(0, len(rows), 6):
            job = imported(client, small, statement(B, *rows[start:start + 6]), f"b{start}.csv", mark_own=True)
            assert "trace_skipped" not in job["result"]
        large = make_case("SYN all at once")
        seed_c(client, large)
        job = imported(client, large, statement(B, *rows), "b.csv", mark_own=True)
        assert job["result"]["trace_skipped"] == {"steps": 11, "limit": tracing.BATCH_STEP_LIMIT} == {"steps": 11, "limit": 10}
        settled(client, large)
        assert canvas(client, database, large) == canvas(client, database, small)
        assert len(canvas(client, database, large)[0]) == 22


def test_an_automatic_step_taken_off_by_new_data_is_reported_and_keeps_why(client, database, make_case):
    """Mid 2: the receipt counts it; the anchor's review keeps its status, basis and why it went; no dot."""
    cid = make_case("SYN auto withdrawn")
    seed_c(client, cid)
    chain_import(client, cid)
    job = imported(client, cid, COMPETITOR, "b2.csv", mark_own=True)
    assert job["result"]["trace_withdrawn"] == {"steps": 1}
    assert graph(client, cid)["trace_pending"] == []
    anchor = rows_by(client, cid)[(A, B, "100.00")]
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"})
    assert review.status_code == 200, review.text
    assert review.json()["review"]["trace_steps"] == [{"direction": "target", "status": "pending", "rule": "window_empty",
                                                       "origin": "auto", "withdrawn": "window_empty"}]


def two_waiting_cases(client, database, make_case, name):
    """A case with traced, undecided and automatic steps, decided by another rule version."""
    cid = make_case(name)
    seed_c(client, cid)
    chain_import(client, cid)
    imported(client, cid, closed(A, ("2026-06-20 09:00:00", B, "进", "100.00"), ("2026-06-20 10:00:00", D, "出", "100.00"),
                                    ("2026-06-20 11:00:00", E, "出", "100.00"), ("2026-06-21 09:00:00", D, "进", "40.00"),
                                    ("2026-06-21 10:00:00", E, "出", "40.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    trace(client, cid, ids[(B, A, "100.00")])
    trace(client, cid, ids[(D, A, "40.00")])
    database.x("update trace_status set policy='trace-window-v1' where case_id=?", [cid])
    return cid


def test_a_refresh_in_chunks_equals_one_complete_pass_and_survives_interruption(client, database, make_case, monkeypatch):
    """Mid 1: chunks of one step, a change between chunks and an interruption all end as one complete pass."""
    from app import analysis_snapshot
    whole = two_waiting_cases(client, database, make_case, "SYN whole pass")
    monkeypatch.setattr(tracing, "REFRESH_CHUNK", 10_000)
    refreshed(client, whole)
    expected = canvas(client, database, whole)
    assert expected[0] and expected[1]

    chunked = two_waiting_cases(client, database, make_case, "SYN chunked pass")
    monkeypatch.setattr(tracing, "REFRESH_CHUNK", 1)
    working, calls = tracing.rederive, []

    def interrupted(*args, **kwargs):
        calls.append(args)
        if len(calls) == 2:
            raise RuntimeError("synthetic interruption")
        return working(*args, **kwargs)
    monkeypatch.setattr(tracing, "rederive", interrupted)
    try:
        tracing.refresh(chunked)
    except RuntimeError:
        pass
    assert graph(client, chunked)["trace_stale"] is True

    monkeypatch.setattr(tracing, "rederive", lambda *args, **kwargs: calls.append(args) or working(*args, **kwargs))
    reading, epochs = tracing._epoch, []

    def changing(case_id):
        epochs.append(case_id)
        if len(epochs) == 4:                               # another writer, between the first and second chunk
            analysis_snapshot.invalidate(chunked)
        return reading(case_id)
    monkeypatch.setattr(tracing, "_epoch", changing)
    deciding, attempts = tracing._decided_by_another, []
    monkeypatch.setattr(tracing, "_decided_by_another", lambda case_id: attempts.append(case_id) or deciding(case_id))
    assert tracing.refresh(chunked) is True
    assert len(attempts) == 2, "the change between chunks started the pass over"
    assert graph(client, chunked)["trace_stale"] is False
    assert canvas(client, database, chunked) == expected


def test_a_case_with_only_removals_is_current_when_restored(client, make_case):
    """Low 1: the user only took a record off the canvas; the package says the tracing state is current."""
    cid = make_case("SYN removal only")
    imported(client, cid, statement(A, ("2026-06-22 09:00:00", B, "进", "100.00")), "a.csv")
    flow = int(rows_by(client, cid)[(B, A, "100.00")])
    assert client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [flow]}).status_code == 200
    assert client.request("DELETE", "/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [flow]}).status_code == 200
    restored = restored_from(client, cid)
    assert graph(client, restored)["trace_stale"] is False


def test_an_empty_window_is_reached_only_up_to_the_first_record_of_the_other_kind(client, make_case, monkeypatch):
    """Low 2: past the day of the first outflow after the anchor, a change cannot alter 'window_empty'."""
    cid = make_case("SYN empty window reach")
    imported(client, cid, statement(A, ("2026-08-01 09:00:00", B, "进", "100.00"), ("2026-08-01 10:00:00", C, "进", "5.00"),
                                    ("2026-08-03 10:00:00", D, "出", "50.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    anchor = int(rows_by(client, cid)[(B, A, "100.00")])
    assert trace(client, cid, anchor)["decision"]["rule"] == "window_empty"
    working, decided = tracing.decide, []

    def counted(case_id, account, row, direction, **kwargs):
        decided.append(int(row["id"]))
        return working(case_id, account, row, direction, **kwargs)
    monkeypatch.setattr(tracing, "decide", counted)
    imported(client, cid, statement(A, ("2026-08-05 10:00:00", E, "出", "7.00")), "late.csv")
    assert anchor not in decided
    imported(client, cid, statement(A, ("2026-08-02 10:00:00", E, "出", "8.00")), "between.csv")
    assert anchor in decided


# Review of 88545dc ------------------------------------------------------------

def test_a_withdrawal_that_takes_an_automatic_step_off_says_so(client, database, make_case):
    """Mid 1 (the reviewer's case): withdrawing the payment takes the drawn chain off; the answer says so,
    and the anchor's review names why, not the bare status."""
    cid = make_case("SYN withdrawal notice")
    seed_c(client, cid)
    came = ("2026-06-24 09:00:00", A, "进", "100.00")
    imported(client, cid, closed(B, came), "b1.csv", mark_own=True)
    batch = imported(client, cid, closed(B, came, ("2026-06-24 10:00:00", C, "出", "100.00")), "b2.csv", mark_own=True)["result"]["batch_id"]
    assert chain_rows(client, database, cid) == {(A, B, "100.00"), (B, C, "100.00")}
    answer = client.delete(f"/api/batches/{batch}", params={"case_id": cid})
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"ok": True, "trace_withdrawn": {"steps": 1}}
    assert canvas(client, database, cid) == ([], [])
    anchor = rows_by(client, cid)[(A, B, "100.00")]
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"}).json()
    assert review["review"]["trace_steps"] == [{"direction": "target", "status": "none", "rule": None, "basis": "no_record_after",
                                                "ledger_end": {"state": "seen", "at": "2026-06-24 09:00:00"},
                                                "origin": "auto", "withdrawn": "destination_withdrawn"}]


def test_a_refresh_that_takes_an_automatic_step_off_says_so(client, database, make_case):
    """Mid 1: a competitor the case never weighed (another rule decided it) takes the chain off on refresh."""
    cid = make_case("SYN refresh notice")
    seed_c(client, cid)
    chain_import(client, cid)
    database.x("insert into flows(case_id,trade_no,trade_time,payer_account,payer_name,payee_account,payee_name,"
               "self_account,self_name,amount,currency,summary) values (?,?,?,?,?,?,?,?,?,?,?,?)",
               [cid, "SYN-COMPETITOR1", "2026-06-17 09:30:00", E, "戊", B, "乙", B, "乙", 100, "CNY", "转账"])
    database.x("update trace_status set policy='trace-window-v1' where case_id=?", [cid])
    answer = client.post("/api/track/refresh", json={"case_id": cid})
    assert answer.json() == {"ok": True, "trace_stale": False, "trace_withdrawn": {"steps": 1}}
    assert client.post("/api/track/refresh", json={"case_id": cid}).json() == {"ok": True, "trace_stale": False}


def test_only_inflows_whose_window_holds_a_payment_to_a_main_account_are_registered(client, database, make_case):
    """Mid 2: 205 unrelated inflows and a payment to C at the end register the one step whose window holds it."""
    cid = make_case("SYN many inflows")
    seed_c(client, cid)
    rows = [(f"2026-06-{1 + index // 20:02d} {8 + index % 20 // 2:02d}:{30 * (index % 2):02d}:00", E, "进", f"{1 + index}.00")
            for index in range(205)]
    imported(client, cid, statement(B, *rows, ("2026-06-30 10:00:00", C, "出", "7.00")), "b.csv", mark_own=True)
    assert database.q_raw("select count(*) n from trace_requests where case_id=? and origin='auto'", [cid])[0]["n"] == 1


def test_a_refresh_stops_when_its_case_is_deleted(client, database, make_case, monkeypatch):
    """Low 1: the case goes between chunks; the refresh stops and leaves no tracing status behind."""
    from app.case_packages import delete_package_case
    cid = two_waiting_cases(client, database, make_case, "SYN deleted while refreshing")
    monkeypatch.setattr(tracing, "REFRESH_CHUNK", 1)
    working, calls = tracing.rederive, []

    def deleting(*args, **kwargs):
        calls.append(args)
        result = working(*args, **kwargs)
        if len(calls) == 1:
            delete_package_case(cid)
        return result
    monkeypatch.setattr(tracing, "rederive", deleting)
    assert tracing.refresh(cid) is False
    assert len(calls) == 1
    assert database.q_raw("select count(*) n from trace_status where case_id=?", [cid])[0]["n"] == 0


# Review of d1151cd ------------------------------------------------------------

def test_a_package_exported_while_a_withdrawal_owes_drawing_restores_and_ends_alike(client, database, make_case, monkeypatch):
    """High: withdrawing the inflows between makes eleven steps possible, past the limit; the drawing it owes
    names accounts only, so the package exported meanwhile restores, and both cases end with the same canvas."""
    monkeypatch.setattr(tracing, "refresh_later", lambda case_id: None)      # the background waits, held
    cid = make_case("SYN owed by a withdrawal")
    seed_c(client, cid)
    groups = [(f"2026-06-27 {8 + index:02d}:00:00", f"2026-06-27 {8 + index:02d}:10:00", f"2026-06-27 {8 + index:02d}:20:00",
               f"{200 + index}.00") for index in range(11)]
    between = imported(client, cid, statement(B, *[(middle, E, "进", "1.00") for _, middle, _, _ in groups]), "between.csv",
                       mark_own=True)["result"]["batch_id"]
    imported(client, cid, closed(B, *[row for paid, _, sent, amount in groups
                                      for row in ((paid, A, "进", amount), (sent, C, "出", amount))]), "main.csv", mark_own=True)
    withdrawn(client, cid, between)
    owed = database.q_raw("select batch_id from trace_unfinished where case_id=?", [cid])
    assert 0 in {row["batch_id"] for row in owed}
    restored = restored_from(client, cid)
    assert graph(client, restored)["trace_stale"] is True
    refreshed(client, cid)
    refreshed(client, restored)
    assert canvas(client, database, restored) == canvas(client, database, cid)
    assert len(canvas(client, database, cid)[0]) == 22


def test_marking_a_main_account_before_or_after_the_ledger_draws_alike(client, database, make_case):
    """Mid: C marked after B's ledger, or before it, draws the same chain; unmarked, the chain goes and the
    answer says so; marked again, it returns."""
    chain = {(A, B, "100.00"), (B, C, "100.00")}
    before = make_case("SYN marked before")
    seed_c(client, before)
    chain_import(client, before)
    after = make_case("SYN marked after")
    imported(client, after, statement(C, ("2026-06-01 08:00:00", E, "进", "1.00")), "c0.csv")
    chain_import(client, after)
    assert canvas(client, database, after) == ([], [])
    marked = client.post("/api/main-accounts", json={"case_id": after, "account": C})
    assert marked.status_code == 200, marked.text
    assert canvas(client, database, after) == canvas(client, database, before)
    assert chain_rows(client, database, after) == chain
    unmarked = client.request("DELETE", "/api/main-accounts", json={"case_id": after, "account": C})
    assert unmarked.status_code == 200, unmarked.text
    assert unmarked.json()["trace_withdrawn"] == {"steps": 1}
    assert canvas(client, database, after) == ([], [])
    assert client.post("/api/main-accounts", json={"case_id": after, "account": C}).status_code == 200
    assert chain_rows(client, database, after) == chain


def test_an_asked_for_refresh_waits_for_one_under_way_only_so_long(client, make_case, monkeypatch):
    """Low 2: a refresh under way holds the case; the asked-for one answers that the case still waits."""
    cid = traced_case(client, make_case, "SYN refresh under way")
    tracing.mark_stale(cid)
    monkeypatch.setattr(tracing, "REFRESH_WAIT", 0.2)
    lock = tracing._case_lock(cid)
    assert lock.acquire()
    try:
        assert client.post("/api/track/refresh", json={"case_id": cid}).json() == {"ok": True, "trace_stale": True}
    finally:
        lock.release()
    assert client.post("/api/track/refresh", json={"case_id": cid}).json()["trace_stale"] is False


@pytest.mark.parametrize("limit", [10, 0])
@pytest.mark.parametrize("removed", [False, True])
def test_an_account_an_import_marks_main_again_gets_its_chain_back(client, database, make_case, monkeypatch, limit, removed):
    """Unmarked, C loses the chain; a later ledger of C that touches none of its records marks it again,
    and the canvas is what it would be had C been marked by hand, less what the user removed."""
    from test_proven_destinations import C
    chain = {(A, B, "100.00"), (B, C, "100.00")}
    cid = make_case("SYN marked again by an import")
    seed_c(client, cid)
    chain_import(client, cid)
    assert chain_rows(client, database, cid) == chain
    if removed:
        [payment] = database.q_raw("select id from flows where case_id=? and payer_account=? and payee_account=?", [cid, B, C])
        assert client.request("DELETE", "/api/track", json={"case_id": cid, "flow_ids": [payment["id"]]}).status_code == 200
        chain = chain_rows(client, database, cid)
        assert (B, C, "100.00") not in chain
    assert client.request("DELETE", "/api/main-accounts", json={"case_id": cid, "account": C}).status_code == 200
    assert (B, C, "100.00") not in chain_rows(client, database, cid)
    monkeypatch.setattr(tracing, "BATCH_STEP_LIMIT", limit)
    imported(client, cid, statement(C, ("2026-07-01 08:00:00", E, "进", "2.00")), "c1.csv", mark_own=True)
    if not limit:
        refreshed(client, cid)
        settled(client, cid)
    assert chain_rows(client, database, cid) == chain


def test_an_account_marked_main_again_in_another_spelling_gets_its_chain_back(client, database, make_case):
    from test_proven_destinations import C
    chain = {(A, B, "100.00"), (B, C, "100.00")}
    cid = make_case("SYN marked again spelled otherwise")
    seed_c(client, cid)
    chain_import(client, cid)
    assert client.request("DELETE", "/api/main-accounts", json={"case_id": cid, "account": C}).status_code == 200
    spelled = "-".join(C[at:at + 4] for at in range(0, len(C), 4)).encode()
    later = statement(C, ("2026-07-01 08:00:00", E, "进", "2.00")).replace(C.encode(), spelled)
    assert spelled in later
    imported(client, cid, later, "c1.csv", mark_own=True)
    assert (graph(client, cid)["trace_stale"], chain_rows(client, database, cid)) == (False, chain)


def test_steps_marked_again_keep_what_they_draw_when_a_later_step_goes(client, database, make_case):
    """B→C is drawn by the step of B; C→D by the step of C, new with this import: only C→D goes with D."""
    from test_proven_destinations import C
    cid, day = make_case("SYN marked again then another unmarked"), "2026-06-17 "

    def marks(method, *accounts):
        for account in accounts:
            assert client.request(method, "/api/main-accounts", json={"case_id": cid, "account": account}).status_code == 200

    imported(client, cid, statement(D, ("2026-05-01 10:00:00", E, "进", "7.00")), "d.csv")
    imported(client, cid, closed(B, (day + "09:00:00", A, "进", "100.00"), (day + "10:00:00", C, "出", "100.00"),
                                 ("2026-06-19 10:00:00", E, "进", "9.00")), "b.csv")
    marks("DELETE", *tracing.main_accounts(cid))
    marks("POST", B, D, C)
    marks("DELETE", C)
    imported(client, cid, closed(C, (day + "10:00:00", B, "进", "100.00"), (day + "11:00:00", D, "出", "100.00"),
                                 ("2026-06-20 10:00:00", E, "进", "9.00")), "c1.csv", mark_own=True)
    chain = {(A, B, "100.00"), (B, C, "100.00")}
    assert chain < chain_rows(client, database, cid)
    marks("DELETE", D)
    assert chain_rows(client, database, cid) == chain


def test_a_payment_two_steps_draw_stays_when_the_one_that_drew_it_first_goes(client, database, make_case):
    """The step of C draws its inflow B→C and C→D; B, main later, draws B→C too: with D unmarked only C→D goes."""
    from test_proven_destinations import C
    cid, day = make_case("SYN drawn by two steps"), "2026-06-17 "

    def marks(method, *accounts):
        for account in accounts:
            assert client.request(method, "/api/main-accounts", json={"case_id": cid, "account": account}).status_code == 200

    imported(client, cid, statement(D, ("2026-05-01 10:00:00", E, "进", "7.00")), "d.csv")
    imported(client, cid, closed(B, (day + "09:00:00", A, "进", "100.00"), (day + "10:00:00", C, "出", "100.00"),
                                 ("2026-06-19 10:00:00", E, "进", "9.00")), "b.csv")
    imported(client, cid, closed(C, (day + "10:00:00", B, "进", "100.00"), (day + "11:00:00", D, "出", "100.00"),
                                 ("2026-06-19 10:00:00", E, "进", "9.00")), "c.csv")
    marks("DELETE", *tracing.main_accounts(cid))
    marks("POST", D, C, B)
    chain = {(A, B, "100.00"), (B, C, "100.00")}
    assert chain < chain_rows(client, database, cid)
    marks("DELETE", D)
    assert (graph(client, cid)["trace_stale"], chain_rows(client, database, cid)) == (False, chain)


def test_drawing_that_failed_is_completed_for_an_account_spelled_otherwise(client, database, make_case, monkeypatch):
    from test_proven_destinations import C
    cid, day = make_case("SYN failed and spelled otherwise"), "2026-06-17 "
    imported(client, cid, statement(D, ("2026-05-01 08:00:00", E, "进", "3.00")), "d0.csv", mark_own=True)
    imported(client, cid, closed(C, (day + "10:00:00", B, "进", "100.00"), (day + "11:00:00", D, "出", "100.00")), "c0.csv")
    assert C not in tracing.main_accounts(cid)
    spelled = "-".join(C[at:at + 4] for at in range(0, len(C), 4)).encode()
    with monkeypatch.context() as failing:
        failing.setattr(tracing, "refresh_later", lambda case_id: None)
        failing.setattr(tracing, "between_mains", broken)
        imported(client, cid, statement(C, ("2026-07-01 08:00:00", E, "进", "2.00")).replace(C.encode(), spelled), "c1.csv", mark_own=True)
    refreshed(client, cid)
    assert (graph(client, cid)["trace_stale"], chain_rows(client, database, cid)) == (False, {(B, C, "100.00"), (C, D, "100.00")})


# The program ends while a refresh is under way --------------------------------

def refreshes_over():
    """What the imports asked for in the background is over."""
    import threading
    for thread in threading.enumerate():
        if thread.name.startswith("trace-refresh"):
            thread.join(60)
            assert not thread.is_alive()


def test_a_refresh_ends_between_two_chunks_when_the_program_does(client, database, make_case, monkeypatch):
    """Nothing is read or written after ``stop``, though it gave up waiting; the next start ends as a complete pass."""
    import threading
    whole = two_waiting_cases(client, database, make_case, "SYN whole before the end")
    refreshed(client, whole)
    expected = canvas(client, database, whole)
    cid, other = (two_waiting_cases(client, database, make_case, name) for name in ("SYN ended under way", "SYN not begun"))
    refreshes_over()
    monkeypatch.setattr(tracing, "REFRESH_CHUNK", 1)
    deciding, go_on, working, calls = threading.Event(), threading.Event(), tracing.rederive, []

    def held(*args, **kwargs):
        calls.append(args)
        deciding.set()
        assert go_on.wait(60)
        return working(*args, **kwargs)
    monkeypatch.setattr(tracing, "rederive", held)
    start = threading.Thread(target=tracing.refresh_all, args=(tracing.begin(),))
    start.start()
    assert deciding.wait(60)
    began = time.monotonic()
    assert tracing.stop(0.2) is False and time.monotonic() - began < 30
    go_on.set()
    start.join(60)
    assert not start.is_alive() and tracing.stop(0) is True
    assert len(calls) == 1 and all(graph(client, case_id)["trace_stale"] for case_id in (cid, other))

    monkeypatch.setattr(tracing, "rederive", working)
    tracing.begin()
    tracing.refresh_all()
    for case_id in (cid, other):
        assert graph(client, case_id)["trace_stale"] is False and canvas(client, database, case_id) == expected


def test_a_refresh_asked_for_before_the_program_ends_does_not_begin_after_it(client, database, make_case, monkeypatch):
    import threading
    cid = two_waiting_cases(client, database, make_case, "SYN asked for, not begun")
    refreshes_over()
    database.x("update trace_status set policy='trace-window-v1' where case_id=?", [cid])
    begun, reads = [], []
    end = tracing.begin()

    def asked():
        with monkeypatch.context() as held:
            held.setattr(threading.Thread, "start", lambda thread: begun.append(thread))
            tracing.refresh_later(cid)
    asked()
    assert tracing.stop(60) is True
    with monkeypatch.context() as closed:
        for name in ("transaction", "q", "q_raw"):
            closed.setattr(database, name, lambda *args, **kwargs: reads.append(args))
        begun[0].run()
        # A step under way when the program ended may ask for another refresh.
        asked()
        begun[1].run()
        tracing.refresh_all(end)
        tracing.refresh_all()
        assert tracing.refresh(cid) is False
    assert reads == [] and graph(client, cid)["trace_stale"] is True
    tracing.begin()
    assert tracing.refresh(cid) is True


def test_a_refresh_waiting_for_another_writer_opens_nothing_once_the_program_ends(client, database, make_case, monkeypatch):
    import contextlib
    import threading
    from app import ledger_navigation
    from app.services import upgrade_reread
    cid = two_waiting_cases(client, database, make_case, "SYN waits to write")
    refreshes_over()
    waiting, opened, read_unread = threading.Event(), [], ledger_navigation.read_unread_tables

    def seen(*args, **kwargs):
        # The first thing a refresh asks of the case, and so the first to wait for the writer.
        waiting.set()
        return read_unread(*args, **kwargs)
    under_way = threading.Thread(target=tracing.refresh, args=(cid,))
    with monkeypatch.context() as held:
        held.setattr(ledger_navigation, "read_unread_tables", seen)
        held.setattr(ledger_navigation, "_silent_tables", lambda case_id, tables: opened.append(tables))
        # Entered inside the transaction.
        held.setattr(upgrade_reread, "redrawing", lambda case_id: contextlib.nullcontext(opened.append(case_id)))
        with database._lock:
            under_way.start()
            assert waiting.wait(60) and tracing.stop(.2) is False
        under_way.join(60)
    assert not under_way.is_alive() and opened == [] and tracing.stop(0) is True


def test_the_service_ends_its_refreshes_before_it_releases_what_they_read(client, monkeypatch):
    import asyncio
    from app import main
    from app.services import case_database
    ended = []
    monkeypatch.setattr(tracing, "refresh_all", lambda end: None)
    monkeypatch.setattr(tracing, "stop", lambda limit: ended.append(limit))
    monkeypatch.setattr(case_database, "release", lambda: ended.append("released"))

    async def served():
        async with main.application_lifespan(main.app):
            pass
    asyncio.run(served())
    assert ended == [3, "released"]


def test_a_refresh_leaves_the_memory_to_an_import(client, database, make_case, monkeypatch):
    """Beside an import nothing is decided: the background waits for its end, and a request says that the case waits."""
    import threading
    cid = traced_case(client, make_case, "SYN beside an import")
    database.x("update trace_status set policy='trace-window-v1' where case_id=?", [cid])
    passes, written = [], threading.Event()
    catch_up = tracing._catch_up
    monkeypatch.setattr(tracing, "_catch_up", lambda *args, **kwargs: passes.append(threading.current_thread().name) or catch_up(*args, **kwargs))
    owed = tracing._owed_drawing
    decided = []
    monkeypatch.setattr(tracing, "_owed_drawing", lambda case_id: decided.append(case_id) or owed(case_id))
    writer = threading.Thread(target=written.wait, args=(60,), name="import-0123abcd")
    writer.start()
    try:
        assert client.post("/api/track/refresh", json={"case_id": cid}).json()["trace_stale"] is True
        tracing.refresh_later(cid)
        for _ in range(200):
            if f"trace-refresh-{cid}" in passes:
                break
            written.wait(.05)
        assert f"trace-refresh-{cid}" in passes
        written.wait(.5)
        assert decided == [] and graph(client, cid)["trace_stale"] is True
    finally:
        written.set()
        writer.join()
    assert tracing.refresh(cid, wait=60) is True
    assert decided and graph(client, cid)["trace_stale"] is False


def eleven_steps(client, make_case, name, *, proven=True):
    """A case whose import owes more steps than it draws itself: the background draws them. The canvas is not settled."""
    cid = make_case(name)
    seed_c(client, cid)
    rows = [row for index in range(11) for row in (
        (f"2026-06-23 {8 + index:02d}:00:00", A, "进", f"{100 + index}.00"), (f"2026-06-23 {8 + index:02d}:10:00", C, "出", f"{100 + index}.00"))]
    # Equal amounts by themselves do not show what paid for a debit.
    book = closed(B, *rows) if proven else statement(B, *rows)
    job = imported(client, cid, book, "b.csv", mark_own=True)
    assert job["result"]["trace_skipped"]["steps"] == 11
    return cid


@contextlib.contextmanager
def importing_request():
    """The user's file is being read: the request that sent it, a thread of its own, is not answered yet."""
    import threading
    sent, answered = threading.Event(), threading.Event()

    def read():
        with foreground.request("POST", "/api/v1/cases/1/imports/preview"):
            sent.set()
            answered.wait(300)
    thread = threading.Thread(target=read)
    thread.start()
    assert sent.wait(60)
    try:
        yield
    finally:
        answered.set()
        thread.join()


def paused(client, make_case, monkeypatch, name):
    """The case of ``eleven_steps`` with one chunk drawn, and a file being read since: (case, the drawing's log, end the reading)."""
    drawn, sent, reading = [], [], importing_request()
    chunk = tracing._owed_drawing

    def first(case_id):
        drawn.append(case_id)
        value = chunk(case_id)
        if len(drawn) == 1:
            reading.__enter__()  # the next file is sent while the first steps are drawn
            sent.append(True)
        return value
    monkeypatch.setattr(tracing, "_owed_drawing", first)
    cid = eleven_steps(client, make_case, name)
    for _ in range(1200):
        if sent:
            break
        time.sleep(.05)
    time.sleep(3 * tracing.GIVE_WAY_EVERY)
    assert drawn == [cid], "no further chunk begins while a file is read"
    return cid, drawn, lambda: reading.__exit__(None, None, None)


def test_a_drawing_that_lets_a_file_be_read_first_ends_as_one_that_did_not(client, database, make_case, monkeypatch):
    """Also after a file is withdrawn. Meanwhile the case says that it waits."""
    whole = eleven_steps(client, make_case, "SYN not interrupted")
    settled(client, whole)
    expected = canvas(client, database, whole)
    assert len(expected[0]) == 22
    cid, drawn, read = paused(client, make_case, monkeypatch, "SYN let a file go first")
    try:
        assert graph(client, cid)["trace_stale"] is True
        assert 0 < len(canvas(client, database, cid)[0]) < 22
    finally:
        read()
    settled(client, cid)
    assert len(drawn) > 1 and canvas(client, database, cid) == expected
    for case_id in (whole, cid):
        [batch] = database.q_raw("select id from batches where case_id=? and filename='b.csv'", [case_id])
        assert client.delete(f"/api/batches/{batch['id']}", params={"case_id": case_id}).status_code == 200
        settled(client, case_id)
    assert canvas(client, database, cid) == canvas(client, database, whole) != expected


def test_the_canvas_asking_for_the_drawing_does_not_hold_it_back(client, database, make_case, monkeypatch):
    """The page asks again and again while a case waits, each time with a request that waits for the drawing. Only
    imports hold it back, and only until a moment after the last."""
    import threading
    monkeypatch.setattr(foreground, "AFTER_WRITE", 1.0)
    cid, drawn, read = paused(client, make_case, monkeypatch, "SYN asked for meanwhile")
    try:
        began = time.monotonic()
        assert client.post("/api/track/refresh", json={"case_id": cid}).json()["trace_stale"] is True
        assert time.monotonic() - began < tracing.REFRESH_WAIT / 2, "the page is told at once that the case waits"
        assert drawn == [cid]
    finally:
        read()
    over = threading.Event()

    def page():
        while not over.is_set():
            with foreground.request("POST", "/api/track/refresh"):
                over.wait(.3)
    asking = threading.Thread(target=page)
    asking.start()
    try:
        assert foreground.imports() is True, "the next file may follow at once"
        settled(client, cid)
    finally:
        over.set()
        asking.join()
    assert len(canvas(client, database, cid)[0]) == 22


def test_the_drawing_is_completed_when_nobody_asks_and_the_import_ended_without_owing(client, database, make_case, monkeypatch):
    """A request that finds an import under way leaves the case to the background, which does it after the import."""
    cid = traced_case(client, make_case, "SYN left to the background")
    database.x("update trace_status set policy='trace-window-v1' where case_id=?", [cid])
    with importing_request():
        assert client.post("/api/track/refresh", json={"case_id": cid}).json()["trace_stale"] is True
        time.sleep(3 * tracing.GIVE_WAY_EVERY)
        assert tracing.needs_refresh(cid) is True
    settled(client, cid)


@pytest.mark.parametrize("how", ["closed", "crashed"])
def test_a_drawing_that_waited_for_an_import_goes_on_after_a_restart(client, database, make_case, monkeypatch, how):
    """What is owed is written down before the drawing waits: neither a proper end nor a crash in the pause loses a step."""
    whole = eleven_steps(client, make_case, "SYN without a restart")
    settled(client, whole)
    expected = canvas(client, database, whole)
    cid, _, read = paused(client, make_case, monkeypatch, "SYN restarted in the pause")
    try:
        if how == "closed":
            assert tracing.stop(10) is True
        else:  # nothing of the process is left to end it: only what the database holds counts
            tracing._ending.set()
            refreshes_over()
        assert database.q_raw("select 1 from trace_unfinished where case_id=?", [cid]) and graph(client, cid)["trace_stale"] is True
    finally:
        read()
    for memory in (tracing._reach, tracing._found, tracing._asked):
        memory.clear()
    tracing.refresh_all(tracing.begin())  # the next start
    assert graph(client, cid)["trace_stale"] is False and canvas(client, database, cid) == expected


def test_unreported_balances_cannot_become_proven_steps_after_refresh(client, make_case):
    cid = eleven_steps(client, make_case, "SYN equal only", proven=False)
    settled(client, cid)
    observed = graph(client, cid)
    assert not observed["tracked_ids"] and not observed["trace_pending"]
    # A dot appears only on an anchor actually on the canvas.
    anchor = rows_by(client, cid)[(A, B, "100.00")]
    detail = trace(client, cid, anchor)
    assert detail["decision"]["status"] == "pending" and detail["decision"]["rule"] == "equal_sum_alone"
    visible = graph(client, cid)
    assert set(map(int, visible["tracked_ids"])) == {int(anchor)}
    assert [(int(item["anchor_id"]), item["reason"]) for item in visible["trace_pending"]] == [(int(anchor), "equal_sum_alone")]


def test_nothing_handed_out_passes_an_unfinished_drawing_for_a_finished_one(client, database, make_case, monkeypatch):
    """While steps are owed no picture, PDF, page or workbook leaves, and the paths, which the page saves as a file, say
    in the canvas's words that the tracing waits. Once it is done they leave, and say nothing."""
    from test_trace_follows_ledger import refusals

    def paths(canvas_id):
        answer = client.post("/api/canvas/investigation/paths", json={
            "case_id": cid, "canvas_id": canvas_id, "start_account": B, "end_account": C})
        assert answer.status_code == 200, answer.text
        assert answer.json()["paths"], "the first steps are drawn"
        return answer.json().get("trace_status")
    cid, _, read = paused(client, make_case, monkeypatch, "SYN handed out unfinished")
    try:
        drawn = [int(flow) for flow in graph(client, cid)["tracked_ids"]]
        assert drawn
        result = client.post("/api/canvases/from-flows", json={"case_id": cid, "name": "SYN plain", "snapshot": {}, "flow_ids": drawn})
        assert result.status_code == 200, result.text
        plain = result.json()["canvas_id"]
        assert refusals(client, cid) == [(409, "revision")] * 4
        assert paths(0) == "追踪结果待更新"
        assert paths(plain) is None, "a canvas without a traced step rests on nothing that waits"
    finally:
        read()
    settled(client, cid)
    assert refusals(client, cid) == [(200, None)] * 4 and paths(0) is None


def test_an_answer_of_the_background_never_waits_for_an_import_with_the_lock_in_hand(client, database, make_case, monkeypatch):
    """An import wants the writers' lock while the decision queue writes an answer: the steps are decided with the answer,
    and the import goes on."""
    import threading
    from app import analysis_snapshot, diagnostics, mirror_pairs
    from test_trace_follows_ledger import B as OWN, C as OTHER, flow, trace_all, two_books
    cid = two_books(client, make_case, "SYN answer beside an import")
    trace_all(client, cid)
    [group] = client.get(f"/api/context/{flow(client, cid, OWN, OTHER, OWN)}", params={
        "case_id": cid, "canvas_id": 0, "review": "true"}).json()["mirror_groups"]
    revision = analysis_snapshot.revision(cid)
    failed, inside, wrote = [], threading.Event(), threading.Event()
    monkeypatch.setattr(diagnostics, "record", lambda code, **_: failed.append(code))

    def importer():
        inside.wait(30)
        with database.transaction():
            wrote.set()

    def answer():
        with tracing.following(cid), database.transaction():
            inside.set()
            mirror_pairs.decide(cid, group["group_key"], group["member_ids"], "same", revision)
    threads = [threading.Thread(target=importer, name="import-0123abcd", daemon=True),
               threading.Thread(target=answer, name="decision-queue", daemon=True)]
    try:
        for thread in threads:
            thread.start()
        for thread in reversed(threads):
            thread.join(30)
        assert wrote.is_set() and not any(thread.is_alive() for thread in threads)
    finally:
        tracing._ending.set()  # as the end of the program: a refresh still waiting lets go of the lock
        for thread in threads:
            thread.join(20)
        tracing.begin()
    assert tracing.refresh(cid, wait=60) is True
    assert "trace_refresh_failed" not in failed and graph(client, cid)["trace_stale"] is False


@pytest.mark.parametrize("then", ["import", "restart"])
def test_answers_beside_an_import_still_draw_the_first_steps_of_a_large_case(client, database, make_case, monkeypatch, then):
    """Each answer ties an unknown card to a main account and so makes a step possible, the first of the case. A large
    case leaves both to the background, which draws them after the import beside them, also where between the two that
    import writes this case, or the program ended."""
    import threading
    from app.services import upgrade_reread
    from app import analysis_snapshot, mirror_pairs
    from test_folder_evidence import accepted
    from test_mirror_cards import A as PAYER, B as PAYEE, D as THIRD, E as PAYER_2, SHOP, _book
    PAYEE_2 = "7000000000000505"
    # The books have no balances: drawn by the amount, as before v38.
    with drawn_by_amount(monkeypatch):
        cid = make_case("SYN answers beside an import")
        accepted(client, cid, [member for payer, payee, card, amount in (
            (PAYER, PAYEE, "6222000077770005", "300.00"), (PAYER_2, PAYEE_2, "6222000077770112", "500.00")) for member in (
            _book(payer, "", ("09:00:00", "进", SHOP, amount), ("10:00:00", "出", card, amount)),
            _book(payee, "", ("10:00:02", "进", payer, amount)))], scope_bank=None)
        for account in (PAYER, PAYEE, PAYER_2, PAYEE_2):
            client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
        assert not tracing._traced(cid) and not tracing.needs_refresh(cid)

        def answer(amount):
            [key] = {row["group_key"] for row in database.q_raw("""select m.group_key from mirror_group_members m
                join flows f on f.case_id=m.case_id and f.id=m.flow_id where m.case_id=? and f.amount=?""", [cid, amount])}
            members = [row["flow_id"] for row in database.q_raw(
                "select flow_id from mirror_group_members where case_id=? and group_key=?", [cid, key])]
            mirror_pairs.decide(cid, key, members, "same", analysis_snapshot.revision(cid))
        written = threading.Event()
        writer = threading.Thread(target=written.wait, args=(90,), name="import-0123abcd", daemon=True)
        writer.start()
        monkeypatch.setattr(upgrade_reread, "large_write", lambda _case_id, **_: True)
        try:
            answer(300)
            assert graph(client, cid)["trace_stale"] is True
            if then == "import":
                accepted(client, cid, [_book(THIRD, "")], scope_bank=None)
            else:
                assert tracing.stop(5)
                tracing._reach.clear()
                tracing.begin()
            answer(500)
        finally:
            written.set()
            writer.join()
        assert tracing.refresh(cid, wait=60) is True
        assert len(canvas(client, database, cid)[0]) == 4 and graph(client, cid)["trace_stale"] is False


@pytest.mark.parametrize("kept", [2000, 6])
def test_owed_steps_are_found_once_for_all_chunks_until_the_case_changes(client, database, make_case, monkeypatch, kept):
    """The canvas is the one of a drawing that finds its steps anew for every chunk, also where the ledger changes between two.
    By the amount, as before v38: the payment that comes later stands in a file of its own."""
    rows = [row for index in range(17) for row in (
        (f"2026-06-23 {8 + index // 2:02d}:{30 * (index % 2):02d}:00", A, "进", f"{100 + index}.00"),
        (f"2026-06-23 {8 + index // 2:02d}:{30 * (index % 2) + 10:02d}:00", C, "出", f"{100 + index}.00"))]
    monkeypatch.setattr(tracing, "refresh_later", lambda _case_id: None)
    monkeypatch.setattr(tracing, "FOUND_STEPS", kept)
    found, new_steps = [], tracing._new_steps
    monkeypatch.setattr(tracing, "_new_steps", lambda case_id, *args: found.append(case_id) or new_steps(case_id, *args))

    def drawn(title, *, anew):
        cid = make_case(title)
        seed_c(client, cid)
        imported(client, cid, statement(B, *rows), "b.csv", mark_own=True)
        found.clear()
        chunks = 0
        while True:
            if anew:
                tracing._found.clear()
            with database.transaction():
                if not tracing._owed_drawing(cid):
                    break
            chunks += 1
            if chunks == 2:
                searches = len(found)
                # A payment that makes a drawn step ambiguous arrives, and brings a step of its own.
                imported(client, cid, statement(B, ("2026-06-23 20:00:00", A, "进", "900.00"), ("2026-06-23 20:10:00", C, "出", "900.00")),
                         "later.csv", mark_own=True)
        assert chunks >= 3 and cid not in tracing._found
        return canvas(client, database, cid), searches

    with drawn_by_amount(monkeypatch):
        once, early = drawn("SYN found once", anew=False)
        anew, early_anew = drawn("SYN found anew", anew=True)
    assert once == anew and len(once[0]) == 36
    assert early == 1 and early_anew == 2


# An equal amount alone is no proof (trace-window-v38) ---------------------------

@pytest.mark.parametrize("held, dots_after", [("0.00", []), ("100.00", []), (None, ["equal_sum_alone"])],
                         ids=["proved", "older money", "no balance"])
def test_a_step_an_equal_amount_drew_is_decided_again_and_said(client, database, make_case, monkeypatch, held, dots_after):
    """A case traced by the rule before: what the balances prove stays, the rest leaves the canvas with one notice.
    What the user put there stays."""
    from app import ledger_navigation
    rows = [row for day in ("10", "11") for row in (
        (f"2026-07-{day} 09:00:00", B, "进", f"{day}0.00"), (f"2026-07-{day} 10:00:00", D, "出", f"{day}0.00"))]
    if held == "100.00":
        held = "200.00"  # more than either receipt
    cid = make_case("SYN traced by an equal amount")
    imported(client, cid, closed(A, *rows, held=held) if held else statement(A, *rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = {key: int(value) for key, value in rows_by(client, cid).items()}
    came, paid = ([ids[pair[0], pair[1], f"{day}0.00"] for day in ("10", "11")] for pair in ((B, A), (A, D)))
    client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [paid[1]]}).raise_for_status()
    with monkeypatch.context() as former:
        former.setattr(tracing, "TRACE_POLICY", "trace-window-v37")
        former.setattr(ledger_navigation, "_by_balances", lambda case_id, account, anchor, decision, direction: decision)
        for anchor in came:
            assert trace(client, cid, anchor)["decision"] == {"status": "proven", "rule": "exact_amount"}
        assert set(graph(client, cid)["tracked_ids"]) == {*came, *paid}
    assert graph(client, cid)["trace_stale"] is True
    answer = client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status().json()
    proved = held == "0.00"
    assert answer.get("trace_withdrawn") == (None if proved else {"steps": 1})
    value = graph(client, cid)
    assert set(value["tracked_ids"]) == {*came, *paid} - (set() if proved else {paid[0]})
    assert [dot["reason"] for dot in value["trace_pending"]] == dots_after * 2
    assert client.post("/api/track/refresh", json={"case_id": cid}).json().get("trace_withdrawn") is None
