"""Saving a canvas does not wait for an import or a withdrawal; every other write still does."""
import threading
import time

import pytest

from app import event_resolution
from test_case_database import ROWS, _import


@pytest.fixture
def rebuilding(client, make_case, database, monkeypatch):
    """A case whose next rebuild stops inside its transaction until ``finish`` is set."""
    cid = _import(client, make_case, ROWS, "syn-canvases")
    started, finish = threading.Event(), threading.Event()
    rebuild = event_resolution.rebuild

    def stopped(*args, **options):
        started.set()
        assert finish.wait(60)
        return rebuild(*args, **options)

    monkeypatch.setattr(event_resolution, "rebuild", stopped)
    yield cid, started, finish
    finish.set()


def _answer(call):
    """The thread that asks, and the list its answer goes to."""
    answers = []
    thread = threading.Thread(target=lambda: answers.append(call()), daemon=True)
    thread.start()
    return thread, answers


def _save(client, cid, **body):
    return client.post("/api/canvases/save", json={"case_id": cid, "snapshot": {"nodes": [], "edges": []}, **body})


def _canvases(client, cid):
    return {row["id"]: row["name"] for row in client.get("/api/canvases", params={"case_id": cid}).json()}


def _import_more(client, cid):
    text = ROWS.replace("SYN-", "SYN-MORE-").encode()
    preview = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("more.csv", text)})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    path = f"/api/v1/cases/{cid}/imports/{body['import_id']}"
    begun = client.post(path + "/commit", json={"mode": body["mode"], "mapping": body["mapping"], "mark_accounts": []})
    assert begun.status_code == 200, begun.text
    while (stage := client.get(path).json()["stage"]) not in ("done", "error"):
        time.sleep(0.02)
    return stage


def _withdraw(client, cid, database):
    [batch] = [row["id"] for row in database.q_raw("select id from batches where case_id=?", [cid])]
    return client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code


@pytest.mark.parametrize("write", ["import", "withdrawal"])
def test_a_canvas_is_saved_and_renamed_while_a_long_write_runs(client, database, rebuilding, write):
    cid, started, finish = rebuilding
    kept = _save(client, cid, name="原画布").json()["canvas_id"]
    doomed = _save(client, cid, name="待删").json()["canvas_id"]
    flows = database.q_raw("select count(*) n from effective_flows where case_id=?", [cid])
    writer, done = _answer((lambda: _import_more(client, cid)) if write == "import" else (lambda: _withdraw(client, cid, database)))
    assert started.wait(30)
    asked = [_answer(lambda: _save(client, cid, canvas_id=kept, name="改过", snapshot={"nodes": [{"id": "SYN-A"}], "edges": []})),
             _answer(lambda: _save(client, cid, name="新画布")),
             _answer(lambda: client.post("/api/canvases/rename", json={"case_id": cid, "canvas_id": doomed, "name": "改名"})),
             _answer(lambda: _save(client, cid, canvas_id=doomed + 1000, name="没有这张")),
             _answer(lambda: client.post("/api/canvases/draft", json={"case_id": cid, "draft": {"layout": "auto"}, "revision": "a" * 32}))]
    for thread, _ in asked:
        thread.join(30)
    assert [answers[0].status_code for _, answers in asked] == [200, 200, 200, 404, 200]
    created = asked[1][1][0].json()["canvas_id"]
    # A deletion belongs to the writers' turn, and comes after what was saved before it.
    deletion, deleted = _answer(lambda: client.delete(f"/api/canvases/{doomed}", params={"case_id": cid}).status_code)
    deletion.join(1)
    assert deletion.is_alive() and writer.is_alive()
    finish.set()
    writer.join(60)
    deletion.join(60)
    assert done == (["done"] if write == "import" else [200]) and deleted == [200]
    assert _canvases(client, cid) == {kept: "改过", created: "新画布"}
    assert client.get(f"/api/canvases/{kept}", params={"case_id": cid}).json()["snapshot"]["nodes"] == [{"id": "SYN-A"}]
    assert database.q_raw("select count(*) n from effective_flows where case_id=?", [cid]) != flows


def test_a_save_waits_for_any_other_write_and_when_memory_is_short_beside_an_import(client, database, make_case, monkeypatch):
    cid = make_case("syn-waits")
    held, release = threading.Event(), threading.Event()

    def hold(beside):
        with database.transaction():
            if beside:
                with database.canvases_beside():
                    held.set()
                    assert release.wait(60)
            else:
                held.set()
                assert release.wait(60)

    connect, short = database._connect, []

    class Short:
        def __init__(self, connection):
            self.connection = connection

        def execute(self, sql, *args):
            if sql.startswith("insert"):
                short.append(True)
                raise database.duckdb.OutOfMemoryException("synthetic")
            return self.connection.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self.connection, name)

    monkeypatch.setattr(database, "_connect", lambda path: Short(connect(path)))
    for beside in (False, True):
        held.clear()
        release.clear()
        writer = threading.Thread(target=hold, args=(beside,))
        writer.start()
        assert held.wait(30)
        asked, answers = _answer(lambda: _save(client, cid, name=f"画布{beside}"))
        asked.join(1.5)
        assert asked.is_alive() and short == ([True] if beside else [])
        release.set()
        writer.join(30)
        asked.join(30)
        assert answers[0].status_code == 200, answers[0].text
    assert sorted(_canvases(client, cid).values()) == ["画布False", "画布True"]


def test_a_new_reading_of_an_original_keeps_canvases_to_itself(client, database, make_case, monkeypatch):
    """It rewrites the canvases that show the replaced rows, so nothing is saved beside it."""
    import test_upgrade_reread as reread
    from app.services import upgrade_reread
    allowed = []
    rebuild = event_resolution.rebuild
    monkeypatch.setattr(event_resolution, "rebuild", lambda *args, **options: (
        allowed.append(database._canvases_beside > 0), rebuild(*args, **options))[1])
    cid = make_case("syn-new-reading")
    reread.load(client, cid, reread.HEADER + reread.ROWS,
                mapping=lambda mapping: {k: v for k, v in mapping.items() if k != "currency"})
    assert allowed == [True] and database._canvases_beside == 0
    reread.upgrade(monkeypatch)
    upgrade_reread.run_pending()
    [item] = reread.status(client, cid)["needs_review"]
    view = client.post(f"/api/v1/cases/{cid}/reread/sources/{item['source_id']}/preview").raise_for_status().json()
    submission = {"mode": view["mode"], "mapping": view["mapping"]}
    if review := view.get("ready_evidence") or view.get("layout_review"):
        submission["ready_revision"] = review["revision"]
    allowed.clear()
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    client.post(base + "/commit", json=submission).raise_for_status()
    assert reread.poll(client, cid, view["import_id"])["stage"] == "done"
    assert allowed and not any(allowed)


def test_saves_beside_one_import_are_bounded_and_outlive_its_failure(client, database, rebuilding, monkeypatch):
    cid, started, finish = rebuilding
    monkeypatch.setattr(database, "CANVASES_BESIDE", 1000)
    paused = event_resolution.rebuild

    def failing(*args, **options):
        paused(*args, **options)
        raise RuntimeError("synthetic")

    monkeypatch.setattr(event_resolution, "rebuild", failing)
    writer, done = _answer(lambda: _import_more(client, cid))
    assert started.wait(30)
    first, saved = _answer(lambda: _save(client, cid, name="一", snapshot={"n": "x" * 600}))
    first.join(30)
    assert saved[0].status_code == 200
    second, later = _answer(lambda: _save(client, cid, name="二", snapshot={"n": "x" * 600}))
    second.join(1)
    assert second.is_alive()
    finish.set()
    writer.join(60)
    second.join(60)
    assert done == ["error"] and later[0].status_code == 200 and database._canvases_beside == 0
    assert sorted(_canvases(client, cid).values()) == ["一", "二"]
