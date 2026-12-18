"""Case statistics are stored per analysis revision and computed after a write, off the request path.

A large case's statistics take half a minute under the write headroom; the first screen never waits
for them or for a writer. All data is synthetic.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

from app import analysis_snapshot, db, stats_cache
from test_cross_source_support import register
from test_mirror_second_review import book

OURS, THEIRS = "11110000222", "33330000444"
ROUTES = ("legacy", "v1")


def _line(clock, own, peer, sign, amount, balance):
    names = {OURS: "合成甲", THEIRS: "合成乙"}
    return [f"2041-03-02 {clock}", own, names[own], peer, names[peer], sign, f"{amount:.2f}", str(balance), "CNY",
            "", "转账", ""]


def _case(client, make_case, name):
    cid = make_case(name)
    register(client, cid, book("ours.csv", [_line("09:00:00", OURS, THEIRS, "贷", 100, 100),
                                            _line("10:00:00", OURS, THEIRS, "借", 40, 60)]))
    return cid


def _paths(cid):
    return {"legacy": f"/api/stats?case_id={cid}", "v1": f"/api/v1/cases/{cid}/stats"}


def _stored(cid):
    with db.read_snapshot():
        key = stats_cache._key(cid)
        return key, {row["kind"]: row["revision"] for row in db.q_raw(
            "select kind,revision from case_stats_cache where case_id=?", [cid])}


def _write(cid):
    """A synthetic write of the case: one amount changes and the revision moves with it."""
    with db.transaction():
        db.x("update flows set amount=amount+1 where case_id=? and id=(select min(id) from flows where case_id=?)",
             [cid, cid])
        analysis_snapshot.invalidate(cid)


def test_both_statistics_routes_answer_at_once_while_a_writer_holds_the_database(client, make_case, monkeypatch):
    stored, never = _case(client, make_case, "SYN stats stored"), _case(client, make_case, "SYN stats never")
    before = {kind: client.get(path).json() for kind, path in _paths(stored).items()}
    assert stats_cache.wait_idle(30)
    assert _stored(stored)[1] == dict.fromkeys(ROUTES, _stored(stored)[0])
    # A large case is never computed on the request path.
    monkeypatch.setattr(stats_cache, "_large", lambda case_id: True)
    held, release = threading.Event(), threading.Event()

    def writer():
        with db.transaction():
            held.set()
            release.wait(60)

    holding = threading.Thread(target=writer)
    holding.start()
    try:
        assert held.wait(10)
        requests = {(cid, kind): path for cid in (stored, never) for kind, path in _paths(cid).items()}
        with ThreadPoolExecutor(len(requests)) as pool:
            answers = {key: pool.submit(client.get, path) for key, path in requests.items()}
            got = {key: answer.result(timeout=10) for key, answer in answers.items()}  # the writer holds 60 s
    finally:
        release.set()
        holding.join()
    for kind in ROUTES:
        assert got[(stored, kind)].status_code == 200 and got[(stored, kind)].json() == before[kind]
    assert got[(never, "legacy")].status_code == 200
    assert got[(never, "legacy")].json() == {"case_id": never, "stats_status": "computing"}
    assert got[(never, "v1")].status_code == 503
    assert got[(never, "v1")].json()["error"]["code"] == "stats_computing"
    # The worker computes the case never read once the writer is gone.
    assert stats_cache.wait_idle(60)
    key, revisions = _stored(never)
    assert revisions == dict.fromkeys(ROUTES, key)
    assert "stats_status" not in client.get(_paths(never)["legacy"]).json()


def test_a_write_has_the_worker_store_the_new_revisions_statistics(client, make_case, monkeypatch):
    cid = _case(client, make_case, "SYN stats after write")
    old = {kind: client.get(path).json() for kind, path in _paths(cid).items()}
    assert stats_cache.wait_idle(30)
    monkeypatch.setattr(stats_cache, "_large", lambda case_id: True)
    asked = []
    schedule = stats_cache.schedule
    monkeypatch.setattr(stats_cache, "schedule", lambda case_id, kinds=None: asked.append((case_id, kinds)))
    _write(cid)
    assert asked == [(cid, None)]
    # Before the worker has run: the previous answer, marked.
    stale = {kind: client.get(path) for kind, path in _paths(cid).items()}
    for kind in ROUTES:
        assert stale[kind].status_code == 200 and stale[kind].json() == {**old[kind], "stats_status": "updating"}
    monkeypatch.setattr(stats_cache, "schedule", schedule)
    stats_cache.schedule(cid)
    assert stats_cache.wait_idle(60)
    key, revisions = _stored(cid)
    assert revisions == dict.fromkeys(ROUTES, key)
    new = {kind: client.get(path).json() for kind, path in _paths(cid).items()}
    for kind in ROUTES:
        assert "stats_status" not in new[kind]
        assert new[kind]["analysis_revision"] != old[kind]["analysis_revision"]
        assert new[kind]["funds"] != old[kind]["funds"]


def test_statistics_computed_under_a_revision_that_moved_on_are_dropped(client, make_case, monkeypatch):
    cid = _case(client, make_case, "SYN stats moved on")
    client.get(_paths(cid)["legacy"])
    assert stats_cache.wait_idle(30)
    monkeypatch.setattr(stats_cache, "_large", lambda case_id: True)
    compute, calls, stores = stats_cache._computers["legacy"], [], []

    def write_midway(case_id):
        answer = compute(case_id)
        if not calls:
            # Another thread's write commits while the worker computes.
            writer = threading.Thread(target=_write, args=(case_id,))
            writer.start()
            writer.join(30)
        calls.append(answer["analysis_revision"])
        return answer
    monkeypatch.setitem(stats_cache._computers, "legacy", write_midway)
    store = stats_cache._store

    def spy(case_id, key, answers):
        stored = store(case_id, key, answers)
        stores.append((stored, {kind: answer["analysis_revision"] for kind, answer in answers.items()}))
        return stored
    monkeypatch.setattr(stats_cache, "_store", spy)
    _write(cid)
    assert stats_cache.wait_idle(60)
    assert len(calls) == 2 and calls[0] != calls[1]
    assert stores == [(False, {"legacy": calls[0]}), (True, {"legacy": calls[1]})]
    key, revisions = _stored(cid)
    assert revisions == {"legacy": key}
    assert client.get(_paths(cid)["legacy"]).json()["analysis_revision"] == calls[1]
