"""A drawing's revision can stand while a workbook supporting one of its payments goes away."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from threading import Event
from time import monotonic

import pytest
from fastapi.testclient import TestClient

from app import account_identity, analysis_snapshot, confirmed_totals, foreground, graph_transfer, main, pages_beside
from app.services import cases, imports, trace_review, upgrade_reread
from test_canvas_management import create_canvas
from test_cross_source_support import base_rows, cold_reopen, pair, register, workbook_carrier
from test_graph_transfer import HEADER, _canonical, _expand
from test_reread_money_effects import _original_warning, _warnings
from test_reuse_dependencies_92 import DISPUTED, SUPPORTED, _split, _warned


def _admit(client, make_case):
    cid, csv, _, path = _warned(client, make_case)
    return _track(client, cid, csv, path)


def _track(client, cid, csv, path):
    ids = [int(csv["rows"][row]["flow_id"]) for row in (2, 3, 4, 5)]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).json()["added"] == 4
    revision = analysis_snapshot.revision(cid)
    digest = trace_review.canvas_membership(cid, 0)
    return cid, ids, path, revision, digest


@pytest.fixture
def drawing(client, make_case, monkeypatch):
    monkeypatch.setattr(graph_transfer, "_frames", OrderedDict())
    try:
        yield _admit(client, make_case)
    finally:
        pages_beside.drop()


def _check(graph, drawing, expected):
    cid, ids, _, revision, digest = drawing
    assert {"support", "drawing", "index", "kept", "_carrier_stamps"}.isdisjoint(graph)
    if "_frame" in graph:
        frame = graph["_frame"]
        assert (frame["case_id"], frame["canvas_id"]) == (cid, 0)
        assert (frame["node_count"], frame["edge_count"]) == (len(graph["nodes"]), len(graph["edges"]))
    assert (graph["analysis_revision"], graph["membership_digest"]) == (revision, digest)
    assert graph["transaction_count"] == graph["funds"]["observation_count"] == 4
    assert sorted(graph["tracked_ids"]) == sorted(ids)
    assert sorted(i for edge in graph["edges"] for i in edge["ids"]) == sorted(ids)
    nodes = {n["account"]: n for n in graph["nodes"]}
    own = nodes["000810"]
    assert own["in_cnt"] == 1 and own["out_cnt"] == 3
    assert own["in_totals"] == [{"currency": "CNY", "amount": "40.21"}]
    assert own["out_totals"] == [{"currency": "CNY", "amount": "24.60"}, {"currency": "USD", "amount": "9.36"}]
    if expected == "pending":
        assert graph["ledgers_unread"] == "pending"
        assert all({"in_certainty", "out_certainty", "questions_elsewhere"}.isdisjoint(n) for n in graph["nodes"])
        return
    assert graph["ledgers_unread"] is None
    assert "out_certainty" not in own
    for node, direction in ((own, "in"), (nodes["10002"], "out")):
        if expected == SUPPORTED:
            assert direction + "_certainty" not in node
        else:
            assert expected == DISPUTED
            assert node[direction + "_certainty"] == {
                "state": "settled",
                "confirmed": {"cnt": 0, "amount_totals": [{"currency": "CNY", "amount": "0.00"}]},
                "open": {"cnt": 1, "amount_totals": [{"currency": "CNY", "amount": "40.21", "count": 1}]},
            }


def _get(client, cid, prior=None, *, framed=False):
    headers = {}
    if prior or framed:
        headers[HEADER] = "rows-v1" + (":" + prior["_frame"]["id"] if prior else "")
    answer = client.get("/api/graph", params={"case_id": cid}, headers=headers).raise_for_status()
    assert answer.headers["cache-control"] == "no-store"
    graph = answer.json()
    assert b"carrier_stamps" not in answer.content and b"support.stamps" not in answer.content
    if graph.get("_frame", {}).get("base"):
        return _expand(graph, prior)
    return graph


def _large_picture(monkeypatch):
    """Only the number of display identities varies. Keep all four real test rows and both transfer limits."""
    project, partial = main._graph, []

    def draw(*args, **kwargs):
        graph = project(*args, **kwargs)
        partial.append(kwargs.get("delta") is not None)
        if not partial[-1]:
            graph["nodes"].extend({"account": f"SYN-UNRELATED-{i}"} for i in range(8000))
        return graph

    monkeypatch.setattr(main, "_graph", draw)
    return partial


def _uncached(client, database, drawing, expected):
    cid = drawing[0]
    for cache in (cases._COUNTS, confirmed_totals._HELD):
        cache.pop((str(database.DB_PATH), cid), None)
    graph = _get(client, cid)
    _check(graph, drawing, expected)
    stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    assert stats["analysis_revision"] == drawing[3] and _split(stats) == expected
    return graph


@contextmanager
def _beside_writer(client, database, cid, monkeypatch, *, large):
    other = int(client.post("/api/v1/cases", json={"name": "Synthetic writer"}).raise_for_status().json()["id"])
    count = upgrade_reread._record_count
    if large:
        monkeypatch.setattr(upgrade_reread, "_record_count", lambda case: 430000 if int(case) == cid else count(case))
    assert upgrade_reread.large_write(cid) == large

    def timed(*args, **kwargs):
        start = monotonic()
        result = reader.submit(_get, client, cid, *args, **kwargs).result(timeout=10)
        print(f"{'large' if large else 'ordinary'} gate, writer held, {monotonic() - start:.3f} s")
        return result

    with ThreadPoolExecutor(1) as reader, pages_beside.prepared(other, whole=True), \
            database.memory_headroom("synthetic"), database.transaction():
        database.x("update cases set name='Synthetic uncommitted change' where id=?", [other])
        yield timed


def test_held_drawing_is_useful_but_cannot_certify_a_changed_workbook(client, database, drawing, monkeypatch):
    cid, _, path, _, _ = drawing
    original = path.read_bytes()
    before = _get(client, cid)
    _check(before, drawing, SUPPORTED)
    with _beside_writer(client, database, cid, monkeypatch, large=True) as read:
        with monkeypatch.context() as busy:
            busy.setattr(main, "_graph", lambda *args, **kwargs: pytest.fail("a kept canvas was redrawn"))
            busy.setattr(imports, "_source", lambda *args, **kwargs: pytest.fail("a kept canvas read an original"))
            assert _canonical(read()) == _canonical(before)
            path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
            _check(read(), drawing, "pending")
            away = path.rename(path.with_suffix(".away"))
            _check(read(framed=True), drawing, "pending")
            away.rename(path)
            path.write_bytes(original)
            _check(read(), drawing, "pending")
    assert _canonical(_uncached(client, database, drawing, SUPPORTED)) == _canonical(before)


def test_conditional_read_uses_the_same_proof_as_the_whole_graph(client, database, drawing, monkeypatch):
    cid, _, path, _, _ = drawing
    partial = _large_picture(monkeypatch)
    original = path.read_bytes()
    first = _get(client, cid, framed=True)
    _check(first, drawing, SUPPORTED)
    assert first["_frame"]["base"] is None
    with monkeypatch.context() as warm:
        warm.setattr(imports, "_source", lambda *args, **kwargs: pytest.fail("warm read rehashed a file"))
        current = _get(client, cid, first)
    assert partial == [False, True]
    assert current["_frame"]["base"] == first["_frame"]["id"]
    for content, expected in ((bytes([original[0] ^ 1]) + original[1:], DISPUTED),
                              (original, SUPPORTED), (None, DISPUTED), (original, SUPPORTED)):
        if content is None:
            path.unlink()
        else:
            path.write_bytes(content)
        current = _get(client, cid, current)
        _check(current, drawing, expected)
        assert not partial[-1] and current["_frame"]["base"] is None
        current = _get(client, cid, current)
        assert partial[-1]
        fresh = _uncached(client, database, drawing, expected)
        assert _canonical({k: v for k, v in current.items() if k != "_frame"}) == _canonical(fresh)
    cold_reopen(database)
    path.rename(path.with_suffix(".away"))
    _uncached(client, database, drawing, DISPUTED)
    _check(_get(client, cid, current), drawing, DISPUTED)


def test_a_live_projection_does_not_require_cache_retention(client, drawing, monkeypatch):
    """Keep the full verification, retaining none of its questions between requests."""
    class NoCache(dict):
        def __setitem__(self, key, value):
            pass

    cid, _, path, _, _ = drawing
    partial = _large_picture(monkeypatch)
    warmed = _get(client, cid, framed=True)
    monkeypatch.setattr(confirmed_totals, "_HELD", NoCache())
    for expected in (SUPPORTED, DISPUTED):
        fresh = _get(client, cid)
        _check(fresh, drawing, expected)
        conditional = _get(client, cid, warmed)
        _check(conditional, drawing, expected)
        assert not partial[-1] and not confirmed_totals._HELD
        assert _canonical({k: v for k, v in conditional.items() if k != "_frame"}) == _canonical(fresh)
        if expected == SUPPORTED:
            path.rename(path.with_suffix(".away"))


def test_damaged_original_never_makes_a_small_graph_wait_for_the_writer(client, database, drawing, monkeypatch):
    cid, _, path, _, _ = drawing
    _check(_get(client, cid), drawing, SUPPORTED)
    with _beside_writer(client, database, cid, monkeypatch, large=False) as read:
        original = path.read_bytes()
        path.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        _check(read(), drawing, "pending")
    _check(_get(client, cid), drawing, DISPUTED)
    path.write_bytes(original)
    _check(_get(client, cid), drawing, SUPPORTED)


def test_returning_workbook_cannot_leave_an_explicit_split_on_a_pending_canvas(client, database, drawing, monkeypatch):
    cid, _, path, _, _ = drawing
    partial = _large_picture(monkeypatch)
    away = path.rename(path.with_suffix(".away"))
    disputed = _get(client, cid, framed=True)
    _check(disputed, drawing, DISPUTED)
    with _beside_writer(client, database, cid, monkeypatch, large=True) as read:
        draws = list(partial)
        _check(read(disputed), drawing, DISPUTED)
        draw = main._canvas_drawn
        with monkeypatch.context() as change:
            def lost_after_copy(*args, **kwargs):
                answer = draw(*args, **kwargs)
                if kwargs.get("kept"):
                    change.delitem(confirmed_totals._HELD, (str(database.DB_PATH), cid))
                return answer

            change.setattr(main, "_canvas_drawn", lost_after_copy)
            _check(read(framed=True), drawing, "pending")
        away.rename(path)
        pending = read(disputed)
        assert "_frame" not in pending and partial == draws
        _check(pending, drawing, "pending")
    _check(_get(client, cid, disputed), drawing, SUPPORTED)


def test_proof_is_captured_from_the_calculation_and_checked_at_handoff(client, drawing, monkeypatch):
    cid, _, path, _, _ = drawing
    of_nodes = confirmed_totals.of_nodes
    calls = []

    def after_split(reading, *args, **kwargs):
        of_nodes(reading, *args, **kwargs)
        calls.append(path.rename(path.with_suffix(".away")))

    with monkeypatch.context() as change:
        change.setattr(confirmed_totals, "of_nodes", after_split)
        _check(_get(client, cid), drawing, "pending")
    [away] = calls
    _check(_get(client, cid), drawing, DISPUTED)

    def returns_after_split(reading, *args, **kwargs):
        of_nodes(reading, *args, **kwargs)
        away.rename(path)

    with monkeypatch.context() as change:
        change.setattr(confirmed_totals, "of_nodes", returns_after_split)
        _check(_get(client, cid), drawing, "pending")
    _check(_get(client, cid), drawing, SUPPORTED)
    partial = _large_picture(monkeypatch)
    first = _get(client, cid, framed=True)
    before = list(graph_transfer._frames)
    encode = graph_transfer.encode

    def after_encoding(*args, **kwargs):
        result = encode(*args, **kwargs)
        assert list(graph_transfer._frames) == before
        path.rename(away)
        return result

    with monkeypatch.context() as change:
        change.setattr(graph_transfer, "encode", after_encoding)
        response = client.get(f"/api/graph?case_id={cid}", headers={HEADER: "rows-v1:" + first["_frame"]["id"]})
    assert partial == [False, True]
    assert response.status_code == 409 and "nodes" not in response.json()
    assert list(graph_transfer._frames) == before
    _check(_get(client, cid, first), drawing, DISPUTED)


def test_no_complete_stream_after_support_changes_during_transfer(client, drawing, monkeypatch):
    cid, _, path, _, _ = drawing
    _large_picture(monkeypatch)
    stream = graph_transfer.stream_rows

    def during_delivery(graph):
        rows = stream(graph)
        yield next(rows)
        assert graph["_frame"]["id"] not in graph_transfer._frames
        path.rename(path.with_suffix(".away"))
        yield from rows

    monkeypatch.setattr(graph_transfer, "stream_rows", during_delivery)
    answer = client.get(f"/api/graph?case_id={cid}", headers={HEADER: "rows-v1", "Accept": graph_transfer.STREAM_TYPE})
    assert answer.status_code == 200 and answer.headers["content-type"] == graph_transfer.STREAM_TYPE
    header, *parts = map(json.loads, answer.iter_lines())
    assert header[0] == "graph-v1" and ["complete"] not in parts
    assert header[3]["_frame"]["id"] not in graph_transfer._frames
    _check(_get(client, cid), drawing, DISPUTED)


def test_writer_finishes_while_a_saved_answer_is_returning(client, database, drawing, monkeypatch):
    cid = drawing[0]
    ready, resume = Event(), Event()
    draw = main._canvas_drawn

    def stop_after_snapshot(*args, **kwargs):
        answer = draw(*args, **kwargs)
        if kwargs.get("kept"):
            ready.set()
            assert resume.wait(30)
        return answer

    monkeypatch.setattr(main, "_canvas_drawn", stop_after_snapshot)
    with ThreadPoolExecutor(1) as reader:
        try:
            with _beside_writer(client, database, cid, monkeypatch, large=True):
                response = reader.submit(client.get, f"/api/graph?case_id={cid}")
                assert ready.wait(10)
        finally:
            resume.set()
        answer = response.result(timeout=10)
    assert answer.status_code == 409 and "nodes" not in answer.json()
    _check(_get(client, cid), drawing, SUPPORTED)


def test_either_of_two_missing_witnesses_can_return(client, database, make_case, monkeypatch):
    monkeypatch.setattr(graph_transfer, "_frames", OrderedDict())
    cid = make_case("Synthetic competing witnesses")
    csv, one = pair(client, cid, True)
    two = register(client, cid, workbook_carrier(base_rows(), "another.xlsx", padded=True))
    assert account_identity.wait_idle(60)
    assert one["rows"][2]["flow_id"] == two["rows"][2]["flow_id"] == csv["rows"][2]["flow_id"]
    paths = [imports._path(source["source_id"], ".xlsx") for source in (one, two)]
    assert paths[0].read_bytes() != paths[1].read_bytes()
    _warnings(cid, _original_warning(cid, csv, 2))
    drawing = _track(client, cid, csv, paths[0])
    partial = _large_picture(monkeypatch)
    frame = _get(client, cid, framed=True)
    _check(frame, drawing, SUPPORTED)
    away = [p.rename(p.with_suffix(".away")) for p in paths]
    for path, saved in zip(paths, away):
        frame = _get(client, cid, frame)
        assert not partial[-1]
        _check(frame, drawing, DISPUTED)
        frame = _get(client, cid, frame)
        assert partial[-1]
        saved.rename(path)
        frame = _get(client, cid, frame)
        assert not partial[-1]
        _check(frame, drawing, SUPPORTED)
        path.rename(saved)
    _uncached(client, database, drawing, DISPUTED)


def test_drawing_lifetime_and_off_canvas_support(client, database, drawing, monkeypatch):
    cid, ids, path, revision, digest = drawing
    partial = _large_picture(monkeypatch)
    other = create_canvas(client, cid, "Synthetic other drawing")
    first = _get(client, cid, framed=True)
    pages_beside._keep([cid], True)
    assert client.post("/api/track", json={"case_id": cid, "canvas_id": other, "flow_ids": ids}).json()["added"] == 4
    _get(client, cid, first)
    assert partial[-1]
    # Renew at the new case-wide prefetch state before changing the observed drawing twice.
    pages_beside._keep([cid], True)
    _check(pages_beside.found("canvas", cid, 0), drawing, SUPPORTED)

    def replace(before, after):
        result = client.put("/api/track/state", json={"case_id": cid, "expected_ids": before, "desired_ids": after})
        assert sorted(result.raise_for_status().json()["tracked_ids"]) == sorted(after)

    replace(ids, ids[1:])
    replace(ids[1:], ids)
    assert analysis_snapshot.revision(cid) == revision and trace_review.canvas_membership(cid, 0) == digest
    with pytest.raises(foreground.KeptWaiting):
        pages_beside.found("canvas", cid, 0)
    renewed = _get(client, cid, first)
    assert not partial[-1] and renewed["_frame"]["base"] is None
    _check(renewed, drawing, SUPPORTED)
    replace(ids, ids[1:])
    off = _get(client, cid, renewed)
    assert partial[-1] and sorted(off["tracked_ids"]) == sorted(ids[1:])
    path.rename(path.with_suffix(".away"))
    again = _get(client, cid, off)
    assert not partial[-1] and again["_frame"]["base"] is None
    assert sorted(again["tracked_ids"]) == sorted(ids[1:]) and again["transaction_count"] == 3
    replace(ids[1:], ids)
    back = _get(client, cid, again)
    _check(back, drawing, DISPUTED)
    assert _canonical({k: v for k, v in back.items() if k != "_frame"}) == _canonical(_uncached(client, database, drawing, DISPUTED))


def test_restart_with_unreadable_bytes_at_the_same_stamp(database, make_case, monkeypatch):
    """A failed cold verification cannot inherit a successful frame, even with identical stat values."""
    monkeypatch.setattr(graph_transfer, "_frames", OrderedDict())
    partial = _large_picture(monkeypatch)
    with TestClient(main.app) as client:
        upgrade_reread.wait_idle(30)
        drawing = _admit(client, make_case)
        cid, _, path, _, _ = drawing
        first = _get(client, cid, framed=True)
        _check(first, drawing, SUPPORTED)
    cold_reopen(database)
    confirmed_totals._HELD.pop((str(database.DB_PATH), cid), None)
    read, tried = imports._source, []

    def failed(session, **kwargs):
        if session["import_id"] == path.stem:
            tried.append(True)
            raise OSError("synthetic unreadable original")
        return read(session, **kwargs)

    with TestClient(main.app) as restarted:
        upgrade_reread.wait_idle(30)
        assert upgrade_reread._running is None and account_identity.wait_idle(30)
        with monkeypatch.context() as failure:
            failure.setattr(imports, "_source", failed)
            after = _get(restarted, cid, first)
        assert tried and not partial[-1] and after["_frame"]["base"] is None
        _check(after, drawing, DISPUTED)
        _uncached(restarted, database, drawing, SUPPORTED)
        _check(_get(restarted, cid, after), drawing, SUPPORTED)
