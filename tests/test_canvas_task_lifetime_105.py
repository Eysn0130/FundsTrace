"""Desktop registration and follow-up races, using the public synthetic ledger."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import time
from uuid import uuid4

import httpx
import pytest

from app import analysis_snapshot
from app.services import canvas_query, case_database, case_database_review, imports
from test_canvas_management import create_canvas
from test_canvas_query import MAIN, PATH, _previous, _read_original, binding, books, call, desktop, register, send
from test_cross_source_support import cold_reopen


def _request(owner):
    return {"method": "tools/list", **owner, "grant": str(uuid4()), "deadline": int(time() * 1000) + 20_000}


def _revoke(desktop, grant):
    assert send(desktop, {"method": "revoke", "grant": grant}) == {}


def _unavailable(desktop, grant):
    for method in ("verify", "inference"):
        assert send(desktop, {"method": method, "grant": grant}, 409) == {}
    call(desktop, grant, "schema", 409)


def test_cancel_before_the_registration_reaches_the_sidecar(books, desktop, client):
    # Main knows the UUID before sending. Its independent revoke can arrive first.
    owner = binding(client, books[0])
    request = _request(owner)
    _revoke(desktop, request["grant"])
    fresh = register(desktop, dict(owner, generation=2))
    delayed = desktop.post(PATH, json=request)
    queries = desktop.app.canvas_queries
    assert (delayed.status_code, delayed.json() == {}, request["grant"] in queries.tasks) == (409, True, False)
    _unavailable(desktop, request["grant"])
    assert send(desktop, {"method": "verify", "grant": fresh}) == {"current": True}


def test_cancel_while_checking_a_retained_original(books, desktop, client, database, monkeypatch):
    scope, _ = books
    owner, original = _read_original(desktop, client, database, scope)
    case_database.release(scope["case_id"])
    cold_reopen(database)
    request = _request(dict(owner, generation=2))
    grant = request["grant"]
    checked = []
    source = imports._source

    def cancel(session, **options):
        result = source(session, **options)
        if session["import_id"] == original.stem and not checked:
            _unavailable(desktop, grant)
            _revoke(desktop, grant)
            checked.append(True)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(imports, "_source", cancel)
        late = desktop.post(PATH, json=request)
    assert checked == [True]
    assert (late.status_code, late.json() == {}, grant in desktop.app.canvas_queries.tasks) == (409, True, False)
    _unavailable(desktop, grant)
    # Cancellation did not erase the earlier good read or change the ledger.
    shown = _previous(desktop, register(desktop, dict(owner, generation=3)))
    assert "other.csv 第 3 行原格" in shown and "交易金额 = 100.01" in shown and "交易币种 = USD" in shown


def test_live_old_answer_after_newer_answer_was_evicted(books, desktop, client, monkeypatch):
    owner = binding(client, books[0])
    old = register(desktop, owner)
    queries = desktop.app.canvas_queries
    task = queries.tasks[old]
    current = task._current
    evicted = []

    def newer_then_other_sessions():
        result = current()
        newer = register(desktop, dict(owner, generation=2))
        text = call(desktop, newer, "summary", trade_no="SYN-R1", original=True)
        assert "other.csv 第 2 行原格" in text and "交易金额 = 100.01" in text and "交易币种 = CNY" in text
        _revoke(desktop, newer)
        assert task.key in queries.read
        for index in range(64):
            other = register(desktop, dict(owner, sessionId=f"other-{index}"))
            assert "SYN-D2" in call(desktop, other, "summary", trade_no="SYN-D2")
            _revoke(desktop, other)
        assert len(queries.read) == 64 and task.key not in queries.read
        evicted.append(True)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(task, "_current", newer_then_other_sessions)
        late = send(desktop, {"method": "tools/call", "grant": old, "params": {
            "name": "case_db_summary", "arguments": {"trade_no": "SYN-D1", "original": True},
            "question": "金额是多少？"}})["content"][0]["text"]
    assert evicted == [True]
    assert "other.csv 第 3 行原格" in late and "交易金额 = 100.01" in late and "交易币种 = USD" in late
    assert send(desktop, {"method": "verify", "grant": old}) == {"current": True}
    following = register(desktop, dict(owner, generation=3))
    shown = _previous(desktop, following)
    assert ("不能当作查账结果" in shown, "SYN-D1" in shown, queries.tasks[following].facts.spoken) == (True, False, False)
    assert "SYN-D2" in _previous(desktop, register(desktop, dict(owner, sessionId="other-0")))
    assert set(queries.published) == {task.key} and len(queries.read) == 64
    _revoke(desktop, following)
    _revoke(desktop, old)
    assert not queries.published


@pytest.fixture
def empty(client, make_case):
    cid = make_case("Synthetic registration")
    return binding(client, {"case_id": cid, "analysis_revision": analysis_snapshot.revision(cid)})


def test_early_cancellation_pressure_cannot_revive_a_delayed_request(empty, desktop, monkeypatch):
    now = 2_000_000_000
    monkeypatch.setattr(canvas_query, "time", lambda: now)
    first = dict(_request(empty), deadline=now * 1000 + 20_000)
    _revoke(desktop, first["grant"])
    _revoke(desktop, "x" * 2000)
    queries = desktop.app.canvas_queries
    assert len(queries.cancelled) == 1
    for _ in range(128):
        last = str(uuid4())
        _revoke(desktop, last)
    assert len(queries.cancelled) <= 128 and not queries.pending and not queries.tasks
    assert send(desktop, first, 409) == {}
    assert send(desktop, dict(first, grant=last), 409) == {}
    assert send(desktop, dict(_request(empty), deadline=now * 1000 + 20_001), 409) == {}
    # A new Main request with a later deadline is still admitted.
    now += 1
    fresh = register(desktop, dict(empty, deadline=now * 1000 + 20_000))
    assert send(desktop, {"method": "verify", "grant": fresh}) == {"current": True}
    now += 19
    assert send(desktop, first, 409) == {}
    assert not queries.cancelled and not queries.cancelled_through
    assert register(desktop, dict(first, deadline=now * 1000 + 4000)) == first["grant"]


def test_duplicate_grant_cannot_take_a_reservation(empty, desktop, monkeypatch):
    request = _request(empty)
    nested = []
    build = case_database_review.for_canvas

    def duplicate(*args):
        # Only the first worker may construct a registration for this grant.
        monkeypatch.setattr(case_database_review, "for_canvas", build)
        nested.append(desktop.post(PATH, json=dict(request, sessionId="another")).status_code)
        return build(*args)

    monkeypatch.setattr(case_database_review, "for_canvas", duplicate)
    first = desktop.post(PATH, json=request)
    assert (first.status_code, nested) == (200, [409])
    assert first.json()["grant"] == request["grant"]
    assert send(desktop, request, 409) == {}
    grant = request["grant"]
    assert send(desktop, {"method": "verify", "grant": grant}) == {"current": True}
    queries = desktop.app.canvas_queries
    once = send(desktop, {"method": "inference", "grant": grant})["ticket"]
    assert queries.consume(once) is queries.tasks[grant]
    assert queries.consume(once) is None
    retired = send(desktop, {"method": "inference", "grant": grant})["ticket"]
    _revoke(desktop, grant)
    assert register(desktop, dict(empty, grant=grant, generation=2)) == grant
    assert queries.consume(retired) is None


@pytest.mark.parametrize("change", ["session", "a-b-a"])
def test_rebind_before_registration_completes(empty, desktop, client, monkeypatch, change):
    request = _request(empty)
    grant = request["grant"]
    b = create_canvas(client, int(empty["caseKey"].split("-")[0]), "Synthetic B")
    build = case_database_review.for_canvas
    replacements = []

    def replace(*args):
        monkeypatch.setattr(case_database_review, "for_canvas", build)
        _revoke(desktop, grant)
        if change == "session":
            fresh = register(desktop, dict(empty, sessionId="replacement", generation=2))
        else:
            other = register(desktop, dict(empty, canvasId=str(b), generation=2))
            _revoke(desktop, other)
            # The string can recur. It must not transfer ownership to the old worker.
            fresh = register(desktop, dict(empty, generation=3, grant=grant))
        replacements.append(desktop.app.canvas_queries.tasks[fresh])
        return build(*args)

    monkeypatch.setattr(case_database_review, "for_canvas", replace)
    late = desktop.post(PATH, json=request)
    assert (late.status_code, late.json() == {}) == (409, True)
    [fresh] = desktop.app.canvas_queries.tasks
    assert desktop.app.canvas_queries.tasks[fresh] is replacements[0]
    assert send(desktop, {"method": "verify", "grant": fresh}) == {"current": True}
    if change == "session":
        _unavailable(desktop, grant)
    else:
        assert fresh == grant


@pytest.mark.parametrize("fail", [False, True])
def test_old_worker_exits_while_same_grant_has_a_new_reservation(empty, desktop, client, monkeypatch, fail):
    """Two real ASGI workers. Let the first finish while the second A is still constructing."""
    b = create_canvas(client, int(empty["caseKey"].split("-")[0]), "Synthetic B")
    request = _request(empty)
    grant = request["grant"]
    build = case_database_review.for_canvas

    async def overlap():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=2))
        entered = {1: asyncio.Event(), 3: asyncio.Event()}
        release = {1: Event(), 3: Event()}

        def hold(scope, *args):
            generation = scope["generation"]
            if generation in entered:
                loop.call_soon_threadsafe(entered[generation].set)
                assert release[generation].wait(20)
                if generation == 1 and fail:
                    raise RuntimeError("synthetic")
            return build(scope, *args)

        monkeypatch.setattr(case_database_review, "for_canvas", hold)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=desktop.app),
                                     base_url=desktop.base_url, headers=MAIN) as http, asyncio.TaskGroup() as workers:
            first = workers.create_task(http.post(PATH, json=request))
            try:
                await asyncio.wait_for(entered[1].wait(), 10)
                assert (await http.post(PATH, json={"method": "revoke", "grant": grant})).status_code == 200
                middle = _request(dict(empty, canvasId=str(b), generation=2))
                assert (await http.post(PATH, json=middle)).status_code == 200
                assert (await http.post(PATH, json={"method": "revoke", "grant": middle["grant"]})).status_code == 200
                back = workers.create_task(http.post(PATH, json=dict(request, generation=3)))
                await asyncio.wait_for(entered[3].wait(), 10)
                # Both database workers are occupied. A third window's cancellation
                # must be processed before either worker is released.
                delayed = _request(dict(empty, sessionId="delayed"))
                cancel = http.post(PATH, json={"method": "revoke", "grant": delayed["grant"]})
                assert (await asyncio.wait_for(cancel, 5)).status_code == 200
                release[1].set()
                stale = await first
                assert stale.status_code == (503 if fail else 409) and stale.json() == {}
                assert (await http.post(PATH, json=delayed)).status_code == 409
                assert (await http.post(PATH, json={"method": "verify", "grant": grant})).status_code == 409
            finally:
                for event in release.values():
                    event.set()
        assert back.result().status_code == 200 and back.result().json()["grant"] == grant

    asyncio.run(overlap())
    assert not desktop.app.canvas_queries.pending
    assert send(desktop, {"method": "verify", "grant": grant}) == {"current": True}
    _revoke(desktop, grant)
    _unavailable(desktop, grant)


@pytest.mark.parametrize("outcome", ["deadline", "busy", "exception"])
def test_construction_releases_the_slot_on_every_exit(empty, desktop, monkeypatch, outcome):
    request = _request(empty)
    grant = request["grant"]
    give_way = case_database.give_way
    reached = []

    def during_read(cid):
        give_way(cid)
        queries = desktop.app.canvas_queries
        reached.append(grant in queries.pending and grant not in queries.tasks)
        if outcome == "deadline":
            patch.setattr(canvas_query, "time", lambda: request["deadline"] / 1000)
        elif outcome == "busy":
            raise case_database.SnapshotError("busy", "synthetic")
        else:
            raise RuntimeError("synthetic")

    with monkeypatch.context() as patch:
        patch.setattr(case_database, "give_way", during_read)
        response = desktop.post(PATH, json=request)
    assert reached and all(reached)
    assert response.status_code == (409 if outcome == "deadline" else 503)
    queries = desktop.app.canvas_queries
    assert response.json() == {} and not queries.tasks and not queries.pending and not queries.published
    _unavailable(desktop, grant)
    assert register(desktop, dict(empty, grant=grant, generation=2)) == grant


@pytest.mark.parametrize("reason", ["revoke", "timeout"])
def test_last_slot_is_reserved_before_reading_and_freed_while_stalled(empty, desktop, monkeypatch, reason):
    for index in range(127):
        register(desktop, dict(empty, sessionId=f"live-{index}"))
    owner = _request(empty)
    build = case_database_review.for_canvas
    during = []

    def compete(*args):
        monkeypatch.setattr(case_database_review, "for_canvas", build)
        during.append(desktop.post(PATH, json=_request(dict(empty, sessionId="overflow"))).status_code)
        if reason == "revoke":
            _revoke(desktop, owner["grant"])
        else:
            monkeypatch.setattr(canvas_query, "time", lambda: owner["deadline"] / 1000)
        replacement = dict(_request(empty), sessionId="next", deadline=int(canvas_query.time() * 1000) + 4000)
        during.append(desktop.post(PATH, json=replacement).status_code)
        return build(*args)

    monkeypatch.setattr(case_database_review, "for_canvas", compete)
    refused = desktop.post(PATH, json=owner)
    assert (during, refused.status_code) == ([503, 200], 409)
    queries = desktop.app.canvas_queries
    assert len(queries.tasks) == 128 and not queries.pending
    _unavailable(desktop, owner["grant"])
    expired = canvas_query.monotonic() + 1801
    monkeypatch.setattr(canvas_query, "monotonic", lambda: expired)
    fresh = register(desktop, dict(empty, deadline=int(canvas_query.time() * 1000) + 4000))
    assert list(queries.tasks) == [fresh]


def test_a_newer_prompt_that_read_nothing_does_not_hide_a_useful_read(books, client, desktop):
    owner = binding(client, books[0])
    old = register(desktop, owner)
    newer = register(desktop, dict(owner, generation=2))
    assert "不能当作查账结果" in _previous(desktop, newer)
    _revoke(desktop, newer)
    assert "SYN-D1" in call(desktop, old, "summary", trade_no="SYN-D1", original=True)
    _revoke(desktop, old)
    result = _previous(desktop, register(desktop, dict(owner, generation=3)))
    assert "other.csv 第 3 行原格" in result and "交易金额 = 100.01" in result and "交易币种 = USD" in result


def test_newer_answer_during_construction_keeps_its_turn(books, client, desktop, monkeypatch):
    owner = binding(client, books[0])
    build = case_database_review.for_canvas
    newer = []

    def finish_newer(*args):
        monkeypatch.setattr(case_database_review, "for_canvas", build)
        grant = register(desktop, dict(owner, generation=2))
        newer.append(call(desktop, grant, "summary", trade_no="SYN-R1", original=True))
        _revoke(desktop, grant)  # Only the older reservation now needs the turn.
        return build(*args)

    monkeypatch.setattr(case_database_review, "for_canvas", finish_newer)
    old = register(desktop, _request(owner))
    assert len(newer) == 1 and "SYN-R1" in newer[0]
    assert "SYN-D1" in call(desktop, old, "summary", trade_no="SYN-D1")
    _revoke(desktop, old)
    queries = desktop.app.canvas_queries
    assert not queries.tasks and not queries.pending and not queries.published
    shown = _previous(desktop, register(desktop, dict(owner, generation=3)))
    assert "other.csv 第 2 行原格" in shown and "交易金额 = 100.01" in shown and "交易币种 = CNY" in shown
    assert "SYN-D1" not in shown
