"""Each first-screen request reads a committed view within the interactive budget.

A background write (reading a case's ledgers, an upgrade re-read, an interrupted import done again)
holds the database for as long as it runs; on a large case that is minutes, longer than the
workbench waits for its first screen. All data is synthetic.
"""
import threading
from concurrent.futures import ThreadPoolExecutor, wait

import pytest

from app import analysis_snapshot, db
from test_canvas_management import create_canvas
from test_cross_source_support import register
from test_funds_projection import flow
from test_mirror_second_review import book

OURS, THEIRS = "11110000222", "33330000444"
GRAPH_HEADERS = {"X-FundsTrace-Graph": "rows-v1", "Accept": "application/x-ndjson"}


def _line(clock, own, peer, sign, amount, balance):
    names = {OURS: "合成甲", THEIRS: "合成乙"}
    return [f"2041-03-02 {clock}", own, names[own], peer, names[peer], sign, f"{amount:.2f}", str(balance), "CNY",
            "", "转账", ""]


def test_first_open_of_default_case_does_not_queue_behind_background_write(client):
    [case] = client.get("/api/cases").json()
    cid = case["id"]
    with ThreadPoolExecutor(1) as pool:
        with db.transaction():
            db.x("update cases set name='SYN uncommitted' where id=?", [cid])
            stats = pool.submit(client.get, f"/api/stats?case_id={cid}").result(timeout=5)
            graph = pool.submit(client.get, f"/api/graph?case_id={cid}&canvas_id=0",
                                headers=GRAPH_HEADERS).result(timeout=5)
            flows = pool.submit(client.get, f"/api/flows?case_id={cid}&page=1&size=50&granularity=events").result(timeout=5)
    assert stats.status_code == graph.status_code == flows.status_code == 200
    assert stats.json()["flows"] == flows.json()["total"] == graph.json()["transaction_count"] == 0
    assert stats.json()["analysis_revision"] == graph.json()["analysis_revision"] == flows.json()["analysis_revision"]


def test_cold_workbench_reads_committed_canvases_and_facts_during_write(client, make_case):
    cid = make_case("SYN committed")
    register(client, cid, book("ours.csv", [_line("09:00:00", OURS, THEIRS, "贷", 100, 100),
                                            _line("10:00:00", OURS, THEIRS, "借", 40, 60)]))
    snapshot = {"nodes": [{"id": OURS, "x": 17, "y": 41}], "edges": []}
    named = create_canvas(client, cid, "SYN saved", snapshot)
    credit, debit = [row["id"] for row in db.q("select id from flows where case_id=? order by trade_time", [cid])]
    for canvas, ids in [(0, [credit, debit]), (named, [debit])]:
        tracked = client.post("/api/track", json={"case_id": cid, "canvas_id": canvas, "flow_ids": ids})
        assert tracked.status_code == 200 and tracked.json()["added"] == len(ids)

    cases, stats = "/api/cases", f"/api/stats?case_id={cid}"
    canvases, saved = f"/api/canvases?case_id={cid}", f"/api/canvases/{named}?case_id={cid}"
    default_graph, graph = (f"/api/graph?case_id={cid}&canvas_id={key}" for key in (0, named))
    flows = f"/api/flows?case_id={cid}&page=1&size=50&granularity=events"
    selected = f"{flows}&tracked=1&canvas_id={named}"
    paths = [cases, stats, canvases, saved, default_graph, graph, flows, selected]
    # No GET to prime a cache. Keep real, conflicting edits open until every response finishes.
    with ThreadPoolExecutor(len(paths)) as pool:
        with db.import_transaction(single_thread=True):
            db.x("update cases set name='SYN changed' where id=?", [cid])
            db.x("update canvases set name='SYN changed', snapshot='{}' where id=?", [named])
            db.x("delete from tracked_flows where case_id=?", [cid])
            db.x("update flows set amount=1.01 where case_id=?", [cid])
            analysis_snapshot.invalidate(cid)
            requests = {path: pool.submit(client.get, path, headers=GRAPH_HEADERS if path in (default_graph, graph)
                                          else {}) for path in paths}
            _, pending = wait(requests.values(), timeout=10)
            assert not pending, [path for path, future in requests.items() if future in pending]
            responses = {path: future.result() for path, future in requests.items()}
            assert all(response.status_code == 200 for response in responses.values())
            data = {path: response.json() for path, response in responses.items()}

    assert [(c["id"], c["name"]) for c in data[cases] if c["id"] == cid] == [(cid, "SYN committed")]
    assert [(c["id"], c["name"]) for c in data[canvases]] == [(named, "SYN saved")]
    assert data[saved] == {"id": named, "name": "SYN saved", "snapshot": snapshot}
    assert (data[stats]["flows"], data[stats]["accounts"], data[stats]["batches"]) == (2, 2, 1)
    assert data[stats]["funds"]["totals"][0]["upper"] == "140.00"
    assert sorted(data[default_graph]["tracked_ids"]) == sorted([credit, debit])
    assert sorted(edge["total"] for edge in data[default_graph]["edges"]) == ["100.00", "40.00"]
    assert data[graph]["tracked_ids"] == [debit] and data[graph]["edges"][0]["total"] == "40.00"
    assert {row["id"]: row["amount"] for row in data[flows]["rows"]} == {credit: "100.00", debit: "40.00"}
    assert [row["id"] for row in data[selected]["rows"]] == [debit]
    assert data[flows]["membership_digest"] == data[default_graph]["membership_digest"]
    assert data[selected]["membership_digest"] == data[graph]["membership_digest"]
    assert data[flows]["membership_digest"] != data[selected]["membership_digest"]
    assert len({data[path]["analysis_revision"] for path in (stats, graph, default_graph, flows, selected)}) == 1
    assert client.get(saved).json() == {"id": named, "name": "SYN changed", "snapshot": {}}
    assert client.get(graph, headers=GRAPH_HEADERS).json()["tracked_ids"] == []
    assert client.get(stats).json()["analysis_revision"] != data[stats]["analysis_revision"]


def test_time_filtered_opening_reads_the_committed_canvas_without_waiting_for_a_writer(client, make_case):
    cid = make_case("SYN time-limited opening")
    register(client, cid, book("ledger.csv", [
        _line("09:00:00", OURS, THEIRS, "贷", 100, 100),
        _line("10:00:00", OURS, THEIRS, "借", 40, 60),
    ]))
    named = create_canvas(client, cid, "SYN filtered")
    ids = [row["id"] for row in db.q("select id from flows where case_id=? order by trade_time", [cid])]
    client.post("/api/track", json={"case_id": cid, "canvas_id": named, "flow_ids": ids}).raise_for_status()
    body = {"case_id": cid, "canvas_id": named, "start": "2041-03-02T09:30:00", "include_undated": False}
    url = "/api/canvas/investigation/time"
    old = analysis_snapshot.revision(cid)
    graph = f"/api/graph?case_id={cid}&canvas_id={named}"
    members = client.get(graph).raise_for_status().json()["membership_digest"]
    with ThreadPoolExecutor(1) as pool:
        with db.import_transaction(single_thread=True):
            db.x("delete from tracked_flows where case_id=? and canvas_id=?", [cid, named])
            analysis_snapshot.invalidate(cid)
            response = pool.submit(client.post, url, json=body).result(timeout=10).raise_for_status().json()
            assert response["analysis_revision"] == old
            assert response["membership_digest"] == members
            assert [(row["id"], row["amount"]) for row in response["flows"]] == [(str(ids[1]), "40.00")]
    current = client.post(url, json=body).raise_for_status().json()
    assert current["analysis_revision"] != old and current["flows"] == []
    assert current["membership_digest"] == client.get(graph).json()["membership_digest"] != members
    other = make_case("SYN unrelated window")
    assert client.post(url, json={**body, "case_id": other}).status_code == 404


def test_canvas_read_rejects_another_case_and_a_withdrawn_canvas(client, make_case):
    cid, other = make_case("SYN owner"), make_case("SYN other")
    named = create_canvas(client, cid, "SYN private")
    for case in (other, cid):
        if case == cid:
            assert client.delete(f"/api/canvases/{named}?case_id={cid}").status_code == 200
        assert client.get(f"/api/canvases?case_id={case}").raise_for_status().json() == []
        assert client.get(f"/api/canvases/{named}?case_id={case}").status_code == 404
        assert client.get(f"/api/graph?case_id={case}&canvas_id={named}", headers=GRAPH_HEADERS).status_code == 404
        for tracked in (0, 1):
            assert client.get(f"/api/flows?case_id={case}&canvas_id={named}&tracked={tracked}").status_code == 404


def test_the_first_screen_answers_while_a_writer_holds_the_database(client, make_case):
    cid = make_case("SYN first screen")
    register(client, cid, book("ours.csv", [_line("09:00:00", OURS, THEIRS, "贷", 100, 100),
                                            _line("10:00:00", OURS, THEIRS, "借", 40, 60)]))
    first_screen = ["/api/cases", f"/api/stats?case_id={cid}", f"/api/graph?case_id={cid}",
                    f"/api/flows?case_id={cid}&page=1&page_size=50"]
    before = {path: client.get(path) for path in first_screen}  # the case's analysis is set up once
    assert all(response.status_code == 200 for response in before.values())

    held, release = threading.Event(), threading.Event()

    def writer():
        with db.transaction():
            held.set()
            release.wait(60)

    holding = threading.Thread(target=writer)
    holding.start()
    try:
        assert held.wait(10)
        with ThreadPoolExecutor(len(first_screen)) as pool:
            answers = {path: pool.submit(client.get, path) for path in first_screen}
            for path, answer in answers.items():
                response = answer.result(timeout=30)  # waiting for the writer would wait 60 seconds
                assert response.status_code == 200, (path, response.text)
                assert response.json() == before[path].json(), path
    finally:
        release.set()
        holding.join()


def test_statistics_short_of_the_interactive_budget_borrow_the_write_headroom(client, make_case, monkeypatch):
    """A case whose projections outgrow the snapshot's interactive budget is read under the lock with
    the write headroom, as before: the statistics are the same, never an error."""
    from app import funds_projection
    cid = make_case("SYN first screen short")
    register(client, cid, book("ours.csv", [_line("09:00:00", OURS, THEIRS, "贷", 100, 100)]))
    expected = client.get(f"/api/stats?case_id={cid}").json()
    summaries, borrowed = funds_projection.summaries, []

    def short(*args, **kwargs):
        if db.in_read_snapshot():
            raise db.duckdb.OutOfMemoryException("Out of Memory Error: synthetic")
        borrowed.append(db._active_headroom is not None)
        return summaries(*args, **kwargs)
    monkeypatch.setattr(funds_projection, "summaries", short)
    response = client.get(f"/api/stats?case_id={cid}")
    assert response.status_code == 200 and response.json() == expected and borrowed == [True]
    assert db._active_headroom is None


def test_stats_loan_restarts_the_whole_read_after_a_writer_commits(client, make_case, monkeypatch):
    from app import funds_projection
    cid = make_case("SYN concurrent loan")
    flow(db, cid, 1, "100.01")
    analysis_snapshot.invalidate(cid)
    failed, summaries = threading.Event(), funds_projection.summaries

    def short(*args, **kwargs):
        if db.in_read_snapshot():
            failed.set()  # The first attempt has already counted the old rows.
            raise db.duckdb.OutOfMemoryException("synthetic exhausted reader")
        return summaries(*args, **kwargs)

    with monkeypatch.context() as patch, ThreadPoolExecutor(2) as pool:
        patch.setattr(funds_projection, "summaries", short)
        with db.transaction():
            flow(db, cid, 2, "2.03")
            analysis_snapshot.invalidate(cid)
            pending = pool.submit(client.get, f"/api/stats?case_id={cid}")
            assert failed.wait(5)
            # Waiting for the loan must not keep other committed readers out.
            assert pool.submit(client.get, "/api/cases").result(5).status_code == 200
            assert not pending.done()
        stats = pending.result(5).raise_for_status().json()
    assert stats["flows"] == 2 and stats["funds"]["totals"][0]["upper"] == "102.04"
    assert stats["analysis_revision"] == client.get(f"/api/flows?case_id={cid}").json()["analysis_revision"]


def test_stats_loan_failure_rolls_back_initialization_and_releases_the_reader(client, make_case, monkeypatch):
    from app import source_ledger
    cid = make_case("SYN new case without a generation")
    flow(db, cid, 1, "100.01")
    query = db.q_raw
    path = f"/api/stats?case_id={cid}"

    def short(sql, params=None):
        if db.in_read_snapshot():
            raise db.duckdb.OutOfMemoryException("synthetic exhausted reader")
        return query(sql, params)

    def interrupted(*args, **kwargs):
        assert db._active_headroom is not None and db._lock._is_owned() and not db.in_read_snapshot()
        db.x("update flows set amount=2.03 where case_id=?", [cid])
        raise db.duckdb.OutOfMemoryException("synthetic exhausted loan")

    with monkeypatch.context() as patch:
        patch.setattr(db, "q_raw", short)
        patch.setattr(source_ledger, "refresh_index", interrupted)
        with pytest.raises(db.duckdb.OutOfMemoryException, match="synthetic exhausted loan"):
            client.get(path)
    assert db._active_headroom is None
    assert db.q_raw("select revision from analysis_state where case_id=?", [cid]) == []
    result = client.get(path).raise_for_status().json()
    assert result["funds"]["totals"][0]["upper"] == "100.01"
    assert result["analysis_revision"] == client.get(f"/api/flows?case_id={cid}").json()["analysis_revision"]


def test_stats_keeps_the_case_selected_before_a_concurrent_commit(client, make_case, monkeypatch):
    cid = make_case("SYN stats selection")
    flow(db, cid, 1, "100.01")
    with db.transaction():
        analysis_snapshot.invalidate(cid)
    selected, release = threading.Event(), threading.Event()
    query = db.q_raw

    def pause_after_selection(sql, params=None):
        result = query(sql, params)
        if db.in_read_snapshot() and not selected.is_set():
            selected.set()
            assert release.wait(10)
        return result

    monkeypatch.setattr(db, "q_raw", pause_after_selection)
    path = f"/api/stats?case_id={cid}"
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(client.get, path)
        try:
            assert selected.wait(5)
            with db.transaction():
                db.x("update flows set amount=2.03 where case_id=?", [cid])
                analysis_snapshot.invalidate(cid)
        finally:
            release.set()
        before = pending.result(5).raise_for_status().json()
    after = client.get(path).raise_for_status().json()
    assert before["funds"]["totals"][0]["upper"] == "100.01"
    assert after["funds"]["totals"][0]["upper"] == "2.03"
    assert before["analysis_revision"] != after["analysis_revision"]


OPENING = {"X-FundsTrace-Opening": "table-v1"}


@pytest.mark.parametrize("versioned", [False, True])
def test_declared_opening_table_precedes_identity_budget(database, monkeypatch, versioned):
    """Real lifespan, middleware and reads. Only the ledger queue is a probe."""
    from fastapi.testclient import TestClient
    from app import account_identity, main
    from app.services import imports

    started = threading.Event()
    monkeypatch.setattr(account_identity, "ensure_all", started.set)
    imports.expect_first_screen()
    with TestClient(main.app) as client:
        client.get("/").raise_for_status()
        cid = client.get("/api/cases", headers=OPENING).raise_for_status().json()[0]["id"]
        params = {"case_id": cid}
        stats = client.get("/api/stats", params=params).raise_for_status().json()
        # Loading the graph may take longer than the old polling interval.
        client.get("/api/canvases", params=params).raise_for_status()
        graph = client.get("/api/graph", params=params).raise_for_status().json()
        assert graph["analysis_revision"] == stats["analysis_revision"]
        client.get("/api/flows", params=params).raise_for_status()
        client.get("/api/graph/ledgers-unread", params=params, headers=OPENING).raise_for_status()
        assert not started.wait(0.2)
        path = f"/api/v1/cases/{cid}/flows" if versioned else "/api/flows"
        result = client.get(path, params=params, headers=OPENING).raise_for_status().json()
        assert stats["flows"] == result["total"] == 0
        assert started.wait(2)
        # A later opening cannot delay a subsequent worker.
        client.get("/api/cases", headers=OPENING).raise_for_status()
        assert not imports._activity["table"]


def test_startup_without_a_table_is_bounded_and_honours_shutdown(monkeypatch):
    from app.services import imports

    monkeypatch.setattr(imports, "_activity", {"page": None, "expected": False, "done": set()})
    stopping = threading.Event()
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(imports.before_startup_identity, stopping).result(1)
        imports.expect_first_screen()
        for path in ("/", "/api/cases", "/api/stats"):
            imports.note_request(path, opening=True)
            imports.note_response(path, opening=True)
        assert imports._activity["table"]
        monkeypatch.setattr(imports, "_FIRST_SCREEN_LIMIT", 0.2)
        assert pool.submit(imports.before_startup_identity, stopping).result(1)
        monkeypatch.setattr(imports, "_FIRST_SCREEN_LIMIT", 10)
        # The next P5 or P6 worker shares the expired clock.
        pool.submit(imports._await_first_screen).result(1)
        monkeypatch.setattr(imports, "_activity", {"page": None, "expected": False, "done": set()})
        imports.expect_first_screen()
        ready = threading.Event()
        wait = imports._screen_changed.wait

        def seen(*args):
            ready.set()
            return wait(*args)

        monkeypatch.setattr(imports._screen_changed, "wait", seen)
        waiting = pool.submit(imports.before_startup_identity, stopping)
        assert ready.wait(1)
        stopping.set()
        assert not waiting.result(1)
