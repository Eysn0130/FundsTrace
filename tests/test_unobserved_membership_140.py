"""Canvas answers and qualified originals cannot cross an unobserved membership edit."""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import analysis_snapshot, db, main
from app.services import canvas_answer, canvas_flows, canvas_membership, canvas_sums, case_database, original_table, trace_review, tracing
from desktop_backend import DesktopBoundary
from test_canvas_carrier_click_119 import carriers, question, target, unavailable
from test_canvas_management import create_canvas, tracking
from test_canvas_membership_115 import _most, payers  # noqa: F401
from test_canvas_query import MAIN, TOKEN, binding, call, desktop, register, send  # noqa: F401
from test_canvas_sums import JIA
from test_cases import insert_flow
from test_cross_source_support import cold_reopen
from test_graph_history import restore
from test_trace_answer import _answer, open_step  # noqa: F401


def _track(client, case, ids, canvas=0):
    return client.post("/api/track", json={
        "case_id": case, "canvas_id": canvas, "flow_ids": ids}).raise_for_status().json()["added"]


def _round_trip(client, case, ids, canvas=0):
    revision = analysis_snapshot.revision(case)
    before = trace_review.canvas_membership(case, canvas)
    assert _track(client, case, ids, canvas) == len(ids)
    removed = client.request("DELETE", "/api/track", json={
        "case_id": case, "canvas_id": canvas, "flow_ids": ids})
    assert removed.status_code == 200 and removed.json() == {"ok": True}
    assert analysis_snapshot.revision(case) == revision
    assert trace_review.canvas_membership(case, canvas) == before


@pytest.mark.parametrize("use", ["verify", "answer"])
def test_old_ranking_after_two_unobserved_commits(client, desktop, payers, use):
    case, ids, owner = payers
    assert _track(client, case, ids[:2]) == 2
    grant = register(desktop, owner)
    assert "当前画布上付出最多的是 **合成甲，CNY 100.00**" in _most(desktop, grant)
    waiting = register(desktop, owner)
    queries = desktop.app.canvas_queries
    assert queries.tasks[waiting].facts.earlier.drawing is queries.tasks[grant].facts.drawing
    ticket = send(desktop, {"method": "inference", "grant": grant})["ticket"]
    _round_trip(client, case, ids[2:])
    assert queries.consume(ticket) is None
    if use == "verify":
        send(desktop, {"method": "verify", "grant": grant}, 409)
    else:
        call(desktop, grant, "answer", status=409, text="[[R1]]")
    send(desktop, {"method": "inference", "grant": waiting}, 409)
    fresh = register(desktop, owner)
    assert queries.tasks[fresh].facts.earlier is None
    assert "当前画布上付出最多的是 **合成甲，CNY 100.00**" in _most(desktop, fresh)


def test_unobserved_commits_before_publication(client, desktop, payers, monkeypatch):
    case, ids, owner = payers
    assert _track(client, case, ids[:2]) == 2
    grant = register(desktop, owner)
    task = desktop.app.canvas_queries.tasks[grant]
    remember = task.remembered

    def after_summing():
        saved = remember()
        _round_trip(client, case, ids[2:])
        return saved

    monkeypatch.setattr(task, "remembered", after_summing)
    _most(desktop, grant, status=409)
    assert not desktop.app.canvas_queries.read


def test_old_selection_returned_after_two_edits_cannot_be_bound_to_the_new_view(client, desktop, payers, monkeypatch):
    case, ids, owner = payers
    assert _track(client, case, ids[:2]) == 2
    grant = register(desktop, owner)
    selected, edits = canvas_sums.drawn, []

    def delayed(snap, canvas):
        rows = selected(snap, canvas)
        if not edits:
            assert rows == set(ids[:2])
            _round_trip(client, case, ids[2:])
            edits.append(True)
        return rows

    monkeypatch.setattr(canvas_sums, "drawn", delayed)
    _most(desktop, grant, status=409)
    assert edits and not desktop.app.canvas_queries.read


def test_commit_between_last_database_check_and_answer_handoff(client, desktop, payers, monkeypatch):
    case, ids, owner = payers
    assert _track(client, case, ids[:2]) == 2
    grant = register(desktop, owner)
    assert "100.00" in _most(desktop, grant)
    queries = desktop.app.canvas_queries
    task = queries.tasks[grant]
    check, prior = task._still_current, queries.read[task.key]

    def after_check():
        check()
        _round_trip(client, case, ids[2:])

    monkeypatch.setattr(task, "_still_current", after_check)
    call(desktop, grant, "answer", status=409, text="[[R1]]")
    assert queries.read[task.key] is prior and prior.facts.drawing.retired.is_set()
    fresh = register(desktop, owner)
    assert queries.tasks[fresh].facts.earlier is None


def test_refusal_rollback_and_repeated_tracking_preserve_the_same_answer(client, desktop, payers, monkeypatch):
    case, ids, owner = payers
    assert _track(client, case, ids[:2]) == 2
    grant = register(desktop, owner)
    assert "100.00" in _most(desktop, grant)
    assert _track(client, case, [ids[0], ids[0]]) == 0
    assert restore(client, case, ids[:2], ids[:2][::-1]).json()["tracked_ids"] == sorted(ids[:2])
    assert restore(client, case, ids, []).status_code == 409
    assert restore(client, case, ids[:2], [None]).status_code == 422
    assert client.post("/api/track", json={"case_id": case, "flow_ids": [ids[2], 2**70]}).status_code == 404

    def fail_after_insert(*_):
        assert tracking(db, case, 0) == sorted(ids)
        raise HTTPException(409, "合成回滚")

    with monkeypatch.context() as patch:
        patch.setattr(tracing, "affirmed", fail_after_insert)
        response = client.post("/api/track", json={"case_id": case, "flow_ids": ids[2:]})
        assert response.status_code == 409 and response.json()["detail"] == "合成回滚"

    # The route can succeed but its outer owner can still roll back.
    with pytest.raises(RuntimeError, match="outer rollback"), db.transaction():
        assert main.track(main.TrackIn(case_id=case, flow_ids=ids[2:]))["added"] == 1
        assert tracking(db, case, 0) == sorted(ids)
        raise RuntimeError("outer rollback")
    assert tracking(db, case, 0) == sorted(ids[:2])
    # An intermediate set inside one atomic edit was never a committed drawing.
    with db.transaction():
        change = main.TrackIn(case_id=case, flow_ids=ids[2:])
        assert main.track(change)["added"] == 1
        assert main.untrack(change) == {"ok": True}
    assert tracking(db, case, 0) == sorted(ids[:2])
    assert send(desktop, {"method": "verify", "grant": grant}) == {"current": True}
    assert "当前画布上付出最多的是 **合成甲，CNY 100.00**" in call(desktop, grant, "answer", text="[[R1]]")


def test_equal_size_replacement_only_retires_the_dependent_view(client, desktop, payers):
    case, ids, owner = payers
    other = create_canvas(client, case, "Synthetic independent drawing")
    assert _track(client, case, ids[:2]) == _track(client, case, ids[:2], other) == 2
    here = register(desktop, owner)
    there = register(desktop, dict(owner, canvasId=str(other)))
    for grant in (here, there):
        assert "100.00" in _most(desktop, grant)
    whole = register(desktop, dict(owner, sessionId="synthetic-whole"))
    assert "100.00" in call(desktop, whole, "summary", payer=JIA[1])
    assert desktop.app.canvas_queries.tasks[whole].facts.drawing is None
    for before, after in ((ids[:2], ids[1:]), (ids[1:], ids[:2])):
        assert restore(client, case, before, after).raise_for_status().json()["tracked_ids"] == sorted(after)
    assert analysis_snapshot.revision(case) == owner["revision"]
    send(desktop, {"method": "verify", "grant": here}, 409)
    for grant in (there, whole):
        assert send(desktop, {"method": "verify", "grant": grant}) == {"current": True}
        assert "100.00" in call(desktop, grant, "answer", text="[[R1]]")


def test_empty_drawing_retired_by_bulk_then_clear(client, desktop, payers):
    case, ids, owner = payers
    empty = register(desktop, owner)
    assert "当前画布上没有流水" in _most(desktop, empty)
    result = client.post("/api/track/bulk", json={"case_id": case, "flow_ids": ids[:1],
                         "expected_ids": [], "direction": "source"}).raise_for_status().json()
    assert result["tracked_ids"] == ids[:1]
    client.delete("/api/graph", params={"case_id": case}).raise_for_status()
    assert not tracking(db, case, 0)
    send(desktop, {"method": "verify", "grant": empty}, 409)


def test_deleting_an_empty_canvas_after_the_last_check_also_ends_its_ownership(client, desktop, payers, monkeypatch):
    case, _, owner = payers
    canvas = create_canvas(client, case, "Synthetic empty drawing")
    grant = register(desktop, dict(owner, canvasId=str(canvas)))
    task = desktop.app.canvas_queries.tasks[grant]
    check = task._still_current

    def after_check():
        check()
        client.delete(f"/api/canvases/{canvas}", params={"case_id": case}).raise_for_status()

    monkeypatch.setattr(task, "_still_current", after_check)
    _most(desktop, grant, status=409)
    assert not desktop.app.canvas_queries.read


def test_qualified_click_after_two_unobserved_commits(client, make_case, desktop):
    case = make_case("Synthetic citation lifetime")
    source = carriers(client, case)["equivalent.xlsx"][0]
    owner, key, _, href = question(client, desktop, case, "equivalent.xlsx")
    send(desktop, {"method": "revoke", "grant": key})
    path, body = target(client, case, owner, href)
    for change in ({"generation": True}, {"reference": "a" * 31}, {"session_id": ""}):
        malformed = body | {"citation": body["citation"] | change}
        assert client.post(path, json=malformed).status_code == 422
    unavailable(client.post(path, json=body | {"membership_digest": "0" * 64}))
    other = create_canvas(client, case, "Independent source view")
    _round_trip(client, case, [source["rows"][2]["flow_id"]], other)
    first = client.post(path, json=body).raise_for_status().json()
    assert first["original"]["verified"] and first["original"]["source_id"] == source["source_id"]
    _round_trip(client, case, [source["rows"][2]["flow_id"]])
    response = client.post(path, json=body)
    assert response.status_code == 409
    unavailable(response)
    unavailable(client.post(path, json=body | {"key": first["original"]["table"]["key"], "query": "PUBLIC-3"}))


@pytest.mark.parametrize("change", ["round_trip", "different_at_handoff"])
def test_unshown_source_reference_cannot_survive_until_answer_after_edits(client, make_case, desktop, change):
    case = make_case("Synthetic unpublished reference")
    source = carriers(client, case)["equivalent.xlsx"][0]
    owner = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})
    grant = register(desktop, owner)
    text = call(desktop, grant, "summary", file="equivalent.xlsx", trade_no="PUBLIC-2", original=True)
    assert "ftrow:" not in text and "40.21" in text
    row = source["rows"][2]["flow_id"]
    if change == "round_trip":
        _round_trip(client, case, [row])
    else:
        # A different writer's new rows must be detected by the live check too.
        db.x("insert into tracked_flows(case_id,flow_id,canvas_id) values (?,?,0)", [case, row])
    call(desktop, grant, "answer", status=409, text="[[R1]]")
    assert all(not read.facts.cited for read in desktop.app.canvas_queries.read.values())


def test_original_opened_across_commits_cannot_return_a_cached_sheet(client, make_case, desktop, monkeypatch):
    case = make_case("Synthetic original page")
    source = carriers(client, case)["equivalent.xlsx"][0]
    owner, _, _, href = question(client, desktop, case, "equivalent.xlsx")
    path, body = target(client, case, owner, href)
    lookup = original_table._lookup

    def while_open(*args):
        sheet = lookup(*args)
        _round_trip(client, case, [source["rows"][2]["flow_id"]])
        return sheet

    with monkeypatch.context() as patch:
        patch.setattr(original_table, "_lookup", while_open)
        unavailable(client.post(path, json=body))
    unavailable(client.post(path, json=body))


def test_fallback_has_no_old_generation_actions(client, make_case, desktop):
    case = make_case("Synthetic generation handoff")
    source = carriers(client, case)["equivalent.xlsx"][0]
    owner, key, _, href = question(client, desktop, case, "equivalent.xlsx")
    send(desktop, {"method": "revoke", "grant": key})
    current = dict(owner, generation=2)
    grant = register(desktop, current)
    args = {"text": "再说一遍"}
    retry = send(desktop, {"method": "tools/call", "grant": grant, "params": {
        "name": "case_db_answer", "arguments": args}})
    assert retry["again"]
    shown = call(desktop, grant, "answer", **args)
    assert "上一次查到的结果" in shown and "equivalent.xlsx" in shown and "40.21" in shown
    assert "原件位置仅作历史记录" in shown
    path, stale = target(client, case, current, href)
    denied = client.post(path, json=stale)
    assert denied.status_code == 409
    unavailable(denied)
    assert "ftrow:" not in shown and href.split(":")[-1] not in shown
    _, _, _, fresh = question(client, desktop, case, "equivalent.xlsx", owner=current)
    assert fresh != href
    unavailable(client.post(path, json=stale))
    opened = client.post(path, json=target(client, case, current, fresh)[1]).raise_for_status().json()
    assert opened["original"]["verified"] and opened["original"]["source_id"] == source["source_id"]


def test_historical_source_label_keeps_markdown_escapes():
    prior = canvas_flows.Facts(used=True, generation=1, blocks=[
        r"[合成\[甲\]\_\*\*.xlsx 第 2 行](ftrow:1:0123456789abcdef0123456789abcdef)"])
    history = canvas_answer.answer(canvas_flows.Facts(earlier=prior, generation=2), "再说一遍")
    assert "上一次查到的结果" in history and "ftrow:" not in history
    assert r"合成\[甲\]\_\*\*.xlsx 第 2 行" in history


def test_superseded_answer_cannot_hand_off_a_link_or_displace_the_new_owner(client, make_case, desktop):
    case = make_case("Synthetic outstanding windows")
    source = carriers(client, case)["parallel.csv"][0]
    owner = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})
    old = register(desktop, owner)
    assert "PUBLIC-2" in call(desktop, old, "summary", file="equivalent.xlsx", trade_no="PUBLIC-2")
    latest, _, _, href = question(client, desktop, case, "parallel.csv", owner=dict(owner, generation=2))
    call(desktop, old, "answer", status=409, text="[[R1]]")
    path, body = target(client, case, latest, href)
    assert client.post(path, json=body).raise_for_status().json()["original"]["source_id"] == source["source_id"]


def test_restarted_registry_cannot_reuse_the_old_grant_or_the_old_link(client, make_case, desktop):
    case = make_case("Synthetic service restart")
    source = carriers(client, case)["equivalent.xlsx"][0]
    owner, key, _, href = question(client, desktop, case, "equivalent.xlsx")
    path, body = target(client, case, owner, href)
    assert client.post(path, json=body).status_code == 200
    case_database.release(case)
    cold_reopen(db)
    cold = TestClient(DesktopBoundary(client.app, TOKEN, 14321), base_url=str(desktop.base_url), headers=MAIN)
    send(cold, {"method": "verify", "grant": key}, 409)
    unavailable(client.post(path, json=body))
    again = register(cold, dict(owner, grant=key))
    assert again == key and cold.app.canvas_queries.tasks[again].facts.earlier is None
    unavailable(client.post(path, json=body))
    _, _, _, new = question(client, cold, case, "equivalent.xlsx", owner=owner)
    assert new != href
    opened = client.post(path, json=target(client, case, owner, new)[1]).raise_for_status().json()
    assert opened["original"]["source_id"] == source["source_id"]
    unavailable(client.post(path, json=body))


def test_case_judgment_retires_only_drawings_it_actually_changes(client, desktop, open_step):
    case, anchor, chosen, _, _ = open_step
    copy = client.post("/api/canvases/clone", json={"case_id": case, "name": "Synthetic traced copy",
                       "from_canvas": 0, "snapshot": {}}).raise_for_status().json()["canvas_id"]
    separate = create_canvas(client, case, "Synthetic manual view")
    assert _track(client, case, [anchor], separate) == 1
    owner = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})
    grants = {canvas: register(desktop, dict(owner, canvasId=str(canvas))) for canvas in (0, copy, separate)}
    for grant in grants.values():
        assert "当前画布上显示 1 笔" in call(desktop, grant, "summary")
    _answer(client, case, anchor, "chosen", [chosen])
    for canvas in (0, copy):
        assert tracking(db, case, canvas) == sorted(map(int, (anchor, chosen)))
    _answer(client, case, anchor, "open")
    assert analysis_snapshot.revision(case) == owner["revision"]
    for canvas, grant in grants.items():
        assert tracking(db, case, canvas) == [int(anchor)]
        send(desktop, {"method": "verify", "grant": grant}, 200 if canvas == separate else 409)


def test_only_one_digest_for_the_edited_view_and_none_for_unwatched_edits(client, make_case, flow_row, monkeypatch):
    case = make_case("Synthetic observed scope")
    row = insert_flow(db, case, flow_row)
    other = create_canvas(client, case, "Synthetic unwatched canvas")
    digest = trace_review.canvas_membership
    before = digest(case, 0)
    drawings = [canvas_membership.Drawing(case, 0).selected(before) for _ in range(8)]
    unrelated = [canvas_membership.Drawing(case + i, 0).selected(before) for i in range(1, 101)]
    calls = []

    def counted(cid, canvas):
        calls.append((cid, canvas))
        return digest(cid, canvas)

    monkeypatch.setattr(trace_review, "canvas_membership", counted)
    assert _track(client, case, [row], other) == 1 and not calls
    assert _track(client, case, [row]) == 1 and calls == [(case, 0)]
    assert all(view.retired.is_set() for view in drawings)
    assert all(not view.retired.is_set() for view in unrelated)


def test_settlement_check_failure_retires_the_view_without_repeating_the_commit(client, make_case, flow_row, monkeypatch):
    case = make_case("Synthetic failed membership check")
    row = insert_flow(db, case, flow_row)
    view = canvas_membership.Drawing(case, 0).selected(trace_review.canvas_membership(case, 0))
    attempts = []

    def fail(*_):
        attempts.append(True)
        raise main.duckdb.OutOfMemoryException("synthetic check")

    monkeypatch.setattr(trace_review, "canvas_membership", fail)
    assert _track(client, case, [row]) == 1
    assert attempts == [True] and view.retired.is_set()
    assert tracking(db, case, 0) == [row]


def test_registration_generation_must_fit_the_original_click_contract(client, desktop, make_case):
    case = make_case("Synthetic generation bounds")
    owner = binding(client, {"case_id": case, "analysis_revision": analysis_snapshot.revision(case)})
    for generation in (False, True, 0, -1, "1", 1.5, 2**53):
        send(desktop, {"method": "tools/list", **owner, "generation": generation}, 400)
    assert not desktop.app.canvas_queries.tasks and not desktop.app.canvas_queries.pending
    grant = register(desktop, dict(owner, generation=2**53 - 1))
    assert send(desktop, {"method": "verify", "grant": grant}) == {"current": True}
