"""What a page shows is read beside a running write, and never lags one that has been committed."""
from contextlib import contextmanager
import threading

import pytest

from app import analysis_snapshot
from test_case_database import ROWS, _import

FIRST = ROWS + "2026-01-04 09:00:00,SYN-A,SYN-B,5.00,,补货,SYN-A\n"


@pytest.fixture
def shown(client, make_case, database):
    """The reads of the case list, the two flow panels, the account pages and the import list, by name."""
    cid = _import(client, make_case, FIRST, "syn-shown")
    case, legacy = f"/api/v1/cases/{cid}", {"case_id": cid}
    [source] = [row["source_id"] for row in database.q_raw("select source_id from import_sources where case_id=?", [cid])]
    [flow, *_] = [row["id"] for row in database.q_raw("select id from flows where case_id=? order by id", [cid])]
    reads = {
        "cases": ("/api/v1/cases", {"with_counts": True}), "stats": (case + "/stats", {}), "flows": (case + "/flows", {}),
        "sources": (f"{case}/flows/{flow}/sources", {}), "resolution": (case + "/resolution", {}),
        "imports": (case + "/imports", {}), "records": (f"{case}/imports/{source}/records", {}),
        "registry": ("/api/account-registry", {**legacy, "with_activity": True}),
        "ranked": ("/api/account-registry", {**legacy, "sort": "out_amount"}),
        "suggestions": ("/api/account-suggestions", {**legacy, "q": "SYN"}),
        "registry profile": ("/api/account-registry/profile", {**legacy, "account": "SYN-A"}),
        "profile": ("/api/accounts/SYN-A/profile", legacy), "batches": ("/api/batches", legacy),
        "identities": ("/api/account-ids/list", legacy),
        "legacy stats": ("/api/stats", legacy), "legacy flows": ("/api/flows", legacy), "graph": ("/api/graph", legacy),
    }

    def read(name):
        path, params = reads[name]
        response = client.get(path, params=params)
        assert response.status_code == 200, (name, response.text)
        return response.json()

    def selected():
        response = client.post("/api/flows/by-ids", json={"case_id": cid, "canvas_id": 0, "flow_ids": [str(flow)], "page": 1, "size": 10})
        assert response.status_code == 200, response.text
        return response.json()

    return cid, {**{name: lambda name=name: read(name) for name in reads}, "selected": selected}


def test_pages_open_while_a_write_is_running_and_show_what_was_committed(shown, database):
    cid, reads = shown
    before = {name: read() for name, read in reads.items()}
    writing, written = threading.Event(), threading.Event()

    def write():
        with database.transaction():
            database.x("update flows set amount=amount+1 where case_id=?", [cid])
            analysis_snapshot.invalidate(cid)
            writing.set()
            assert written.wait(120)

    writer = threading.Thread(target=write)
    writer.start()
    results = {}
    readers = threading.Thread(target=lambda: results.update((name, read()) for name, read in reads.items()), daemon=True)
    try:
        assert writing.wait(30)
        readers.start()
        readers.join(60)
        waiting = readers.is_alive()
    finally:
        written.set()
        writer.join()
        readers.join(60)
    assert not waiting, f"waited for the writer: {[name for name in reads if name not in results][:1]}"
    assert results == before
    after = {name: read() for name, read in reads.items()}
    for name in ("stats", "flows", "registry", "registry profile", "profile", "selected"):
        assert after[name] != before[name], name  # The committed write is seen at once.
    assert after["stats"]["analysis_revision"] == after["flows"]["analysis_revision"] == analysis_snapshot.revision(cid)
    assert after["stats"]["amount_totals"] == after["flows"]["amount_totals"] != before["stats"]["amount_totals"]


def test_every_page_shows_an_operation_as_soon_as_it_is_answered(client, database, make_case, monkeypatch):
    """An import, a verdict, a withdrawal and an import under other columns: the next read is the locked one."""
    from test_same_side_pending import A2, C2, REVIEW_FILES, _decide, _numbered, _upload, _withdraw
    cid = make_case("syn-operations")
    paths = [(f"/api/v1/cases/{cid}/stats", {}), (f"/api/v1/cases/{cid}/flows", {}), (f"/api/v1/cases/{cid}/imports", {}),
             ("/api/account-registry", {"case_id": cid, "with_activity": True}), ("/api/batches", {"case_id": cid}),
             ("/api/v1/cases", {"with_counts": True})]

    @contextmanager
    def locked():
        with database._lock:
            yield False

    def shown():
        bodies = []
        for path, params in paths:
            response = client.get(path, params=params)
            assert response.status_code == 200, (path, response.text)
            bodies.append(response.json())
        return bodies

    def operate(operation, rows, payments, total):
        result = operation()
        now = shown()
        with monkeypatch.context() as patch:
            patch.setattr(database, "read_snapshot", locked)
            assert now == shown()
        stats, page, listed = now[0], now[1], now[-1]["items"]
        assert stats["amount_totals"] == page["amount_totals"]
        assert stats["analysis_revision"] == page["analysis_revision"]
        assert (page["total"], [row["amount"] for row in stats["amount_totals"]]) == (rows, total)
        assert next(item for item in listed if item["id"] == str(cid))["flow_count"] == payments
        return result

    first = operate(lambda: _upload(client, cid, "A.csv", _numbered(REVIEW_FILES["A.csv"])), 1, 1, ["100.00"])
    second = operate(lambda: _upload(client, cid, "C.csv", _numbered(REVIEW_FILES["C.csv"])), 3, 3, ["300.00"])

    def judge(verdict):
        answered = _decide(client, cid, [A2[0], C2[0]], verdict)
        assert answered.status_code == 200, answered.text

    operate(lambda: judge("same"), 3, 2, ["200.00"])
    operate(lambda: judge("separate"), 3, 3, ["300.00"])
    operate(lambda: _withdraw(client, cid, second), 1, 1, ["100.00"])
    operate(lambda: _withdraw(client, cid, first), 0, 0, [])
