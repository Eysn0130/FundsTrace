"""The scoped desktop verifies its active book in the exact view returned to the first screen."""
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
import json
import threading

from fastapi.testclient import TestClient
import pytest

from app import analysis_snapshot, db
from app.main import app
from app.services import book_scope
from app.services.book_scope import BookScope, digest
from desktop_backend import DesktopBoundary
from test_canvas_management import create_canvas
from test_cross_source_support import register
from test_desktop_backend import HEADER, TOKEN
from test_folder_evidence import archive, table, transaction


@pytest.fixture
def scoped(client, make_case, tmp_path, monkeypatch):
    cid = make_case("SYN scoped")
    canvas = create_canvas(client, cid, "SYN scoped canvas")
    rows = [transaction(), transaction(**{"交易卡号": "SYN-C2", "交易账号": "SYN-B", "交易对手账卡号": "SYN-A",
                                         "交易流水号": "SYN-T2", "交易时间": "2026-01-01 11:00:00", "交易金额": "5.00"})]
    member = table("transaction", rows)
    blob = archive([("transaction.csv", member)])
    binding = dict(schema="p229-two-books-v1", anchor="M1/R2", account_count=2, member_ordinal=1,
                   archive_sha256=digest(blob), member_sha256=digest(member), nonce_hex="f" * 32)
    proof = [binding[k] for k in ("schema", "nonce_hex", "archive_sha256", "member_sha256")] + [["SYN-A", "SYN-B"]]
    binding["account_set_commitment_sha256"] = digest(json.dumps(proof, separators=(",", ":")).encode())
    scope = BookScope(binding, tmp_path, cid, canvas)
    monkeypatch.setattr(book_scope, "active", scope)
    source = register(client, cid, ("synthetic.zip", blob))
    anchor = db.q_raw("select id from flows where case_id=? order by trade_time", [cid])[0]["id"]
    scope.seal_revision(source["source_id"], anchor)
    reader = TestClient(DesktopBoundary(app, TOKEN, 14321), base_url="http://127.0.0.1:14321", headers=HEADER)
    paths = [f"/api/stats?case_id={cid}", f"/api/canvases?case_id={cid}",
             f"/api/canvases/{canvas}?case_id={cid}", f"/api/flows?case_id={cid}&page=1&size=50&granularity=events"]
    try:
        yield reader, cid, canvas, paths, source
    finally:
        reader.close()


def test_scoped_book_reads_a_single_committed_view_while_writing(scoped):
    client, cid, canvas, paths, _ = scoped
    anchor = db.q_raw("select id from flows where case_id=? order by trade_time", [cid])[0]["id"]
    binding = {"case_id": cid, "canvas_id": canvas}
    client.post("/api/track", json={**binding, "flow_ids": [anchor]}).raise_for_status()
    graph = client.get("/api/graph", params=binding).raise_for_status().json()
    assert graph["tracked_ids"] == [anchor]
    assert client.get("/api/stats?case_id=1").status_code == 403
    assert client.get(paths[-1] + "&canvas_id=0").status_code == 403
    assert client.get(paths[-1] + "&tracked=1").status_code == 403
    assert client.post("/api/canvas/investigation/time", json=binding).status_code == 403
    bound = paths[-1] + f"&canvas_id={canvas}"
    paths = [*paths, bound, bound + "&tracked=1"]
    assert client.get(paths[0]).json()["flows"] == 2
    with ThreadPoolExecutor(len(paths)) as pool:
        with db.import_transaction(single_thread=True):
            db.x("update canvases set name='SYN changed' where case_id=?", [cid])
            db.x("delete from tracked_flows where case_id=?", [cid])
            analysis_snapshot.invalidate(cid)
            jobs = [pool.submit(client.get, path) for path in paths]
            assert not wait(jobs, timeout=6).not_done
            assert all(job.result().status_code == 200 for job in jobs)
            stats, canvases, saved, flows, explicit, tracked = (job.result().json() for job in jobs)
    assert stats["flows"] == flows["total"] == explicit["total"] == 2
    assert [row["id"] for row in tracked["rows"]] == [anchor]
    for response in (flows, explicit, tracked):
        assert response["canvas_id"] == canvas
        assert response["membership_digest"] == graph["membership_digest"]
    assert stats["analysis_revision"] == flows["analysis_revision"]
    assert [item["id"] for item in canvases] == [canvas]
    assert canvases[0]["name"] == saved["name"] == "SYN scoped canvas"
    for path in paths:
        assert client.get(path).status_code == 403


@pytest.mark.parametrize("read", ["stats", "flows"])
def test_queued_scoped_read_rechecks_the_original_after_withdrawal(scoped, monkeypatch, read):
    client, cid, canvas, paths, source = scoped
    path = paths[0] if read == "stats" else paths[-1] + f"&canvas_id={canvas}"
    assert client.get(paths[0]).json()["flows"] == 2
    entered = threading.Event()
    snapshot = db.read_snapshot

    @contextmanager
    def queued(admission=None):
        entered.set()
        with snapshot() as active:
            yield active

    monkeypatch.setattr(db, "read_snapshot", queued)
    with ThreadPoolExecutor(2) as pool:
        with snapshot():
            req = pool.submit(client.get, path)
            assert entered.wait(3) and not req.done()
            undo = pool.submit(client.delete, f"/api/v1/cases/{cid}/sources/{source['source_id']}/operation",
                               params={"expected_batch_id": source["batch_id"]})
            # Done while the page is still open. A busy machine needs its time; waiting for the page would never end.
            assert undo.result(60).status_code == 200
        assert req.result(30).status_code == 403
    for path in paths:
        assert client.get(path).status_code == 403


def test_scoped_stats_recheck_the_grant_on_memory_fallback(scoped, monkeypatch):
    from app import funds_projection

    client, cid, _, paths, _ = scoped
    read, exhausted = funds_projection.summaries, threading.Event()

    def limited(*args, **kwargs):
        if db.in_read_snapshot():
            exhausted.set()
            raise db.duckdb.OutOfMemoryException("SYN interactive reader")
        return read(*args, **kwargs)

    monkeypatch.setattr(funds_projection, "summaries", limited)
    assert client.get(paths[0]).json()["flows"] == 2
    exhausted.clear()
    with ThreadPoolExecutor(1) as pool:
        with db.transaction():
            analysis_snapshot.invalidate(cid)
            request = pool.submit(client.get, paths[0])
            assert exhausted.wait(5) and not request.done()
        assert request.result(5).status_code == 403
    assert db._active_headroom is None


def test_deleted_scoped_canvas_retires_the_whole_binding(scoped):
    client, cid, canvas, paths, _ = scoped
    assert all(client.get(path).status_code == 200 for path in paths)
    with db.transaction():
        db.x("delete from canvases where case_id=? and id=?", [cid, canvas])
    for path in [*paths, f"/api/graph?case_id={cid}&canvas_id={canvas}"]:
        assert client.get(path).status_code == 403
