"""A canvas awaiting a trace refresh is readable for review, not an exportable decision."""
import io
from copy import deepcopy

import openpyxl
import pytest

from app import ledger_navigation
from app.services import tracing
from test_export_pending_note import image_url, models_handed_to_g6, raw_graph_snapshot, synthetic_image
from test_proven_destinations import A, B, D, graph, imported, judged_case, rows_by, trace
from test_trace_direction_contradicted import _BOOK, _book
from test_trace_review import review
from test_trace_route import _reopen


def test_legacy_relations_without_ids_must_still_match_the_current_canvas(client, make_case, tmp_path):
    from test_canvas_management import create_canvas
    from test_export_pending_note import NOTE, canvas_snapshot, pending_case

    cid = pending_case(client, make_case, "SYN legacy snapshot")
    current = graph(client, cid)
    view = canvas_snapshot(cid, current)
    [edge] = view["edges"]
    ids = edge["data"].pop("ids")

    def publish(body):
        return client.post("/api/export/graph.html", json=body)

    path = tmp_path / "current.html"
    path.write_bytes(publish(view).raise_for_status().content)
    html = path.read_text(encoding="utf-8")
    assert NOTE in html
    [drawn] = models_handed_to_g6(html)["edges"]
    assert (drawn["data"]["cnt"], drawn["data"]["total"]) == (2, "200.00")
    assert set(map(int, drawn["data"]["ids"])) == set(map(int, ids))
    other = create_canvas(client, cid, "SYN empty")
    assert publish({**view, "canvas_id": other}).status_code == 409
    mixed = deepcopy(view)
    mixed["edges"].append({**deepcopy(edge), "target": "SYN-outside"})
    mixed["edges"][0]["data"]["ids"] = ids
    mixed["view"].update(visible_edges=2, total_edges=2)
    assert publish(mixed).status_code == 409
    stale_amount = deepcopy(view)
    stale_amount["edges"][0]["data"]["total"] = "100.00"
    assert publish(stale_amount).status_code == 409
    client.request("DELETE", "/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": ids}).raise_for_status()
    after = graph(client, cid)
    assert after["analysis_revision"] == current["analysis_revision"] and not after["edges"]
    for update in ({}, {"membership_digest": after["membership_digest"]}, {"canvas_id": other}):
        assert publish({**view, **update}).status_code == 409


def _files(client, cid, current, *, bound):
    args = {"case_id": cid, "canvas_id": 0}
    if bound:
        args.update(expected_revision=current["analysis_revision"], membership_digest=current["membership_digest"])
    snapshot = raw_graph_snapshot(cid, current)
    if bound:
        snapshot["membership_digest"] = current["membership_digest"]
    else:
        del snapshot["view"]
    payload = dict(**args, flow_ids=current["tracked_ids"], image=image_url(synthetic_image()))
    return {
        "html": client.post("/api/export/graph.html", json=snapshot),
        "png": client.post("/api/export/graph.png", json=payload),
        "pdf": client.post("/api/export/graph.pdf", json=payload),
        "xlsx": client.get("/api/export/tracked.xlsx", params=args),
    }


def _usable(client, cid, current, count):
    result = _files(client, cid, current, bound=True)
    assert {kind: res.status_code for kind, res in result.items()} == dict.fromkeys(result, 200)
    assert result["pdf"].content.startswith(b"%PDF") and result["png"].content.startswith(b"\x89PNG")
    book = openpyxl.load_workbook(io.BytesIO(result["xlsx"].content), read_only=True)
    try:
        assert len(list(book["追踪流水"].values)) == count + 1
    finally:
        book.close()


@pytest.mark.parametrize("direction", ["target", "source"])
def test_old_match_cannot_be_exported_before_or_after_its_removal(client, make_case, monkeypatch, direction):
    cid = make_case("SYN old exact match")
    imported(client, cid, _book(*_BOOK), "original.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    ids = rows_by(client, cid)
    anchor, chosen = ids[B, A, "50.00"], ids[A, D, "50.00"]
    if direction == "source":
        anchor, chosen = chosen, anchor
    with monkeypatch.context() as old:
        old.setattr(tracing, "TRACE_POLICY", "trace-window-v12")
        old.setattr(ledger_navigation, "_direction_contradicted", lambda *args: False)
        assert trace(client, cid, anchor, direction)["picked_ids"] == [chosen]
    _reopen()
    initial = graph(client, cid)
    assert initial["trace_stale"] and set(initial["tracked_ids"]) == {int(anchor), int(chosen)}
    [step] = review(client, cid, anchor)["review"]["trace_steps"]
    assert (step["rule"], step["status"]) == ("direction_contradicted", "pending")
    for bound in (True, False):
        result = _files(client, cid, initial, bound=bound)
        assert {k: r.status_code for k, r in result.items()} == dict.fromkeys(result, 409)
        assert all("追踪" in r.json()["detail"] for r in result.values())
    assert graph(client, cid)["trace_stale"]
    assert not client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status().json()["trace_stale"]
    current = graph(client, cid)
    assert current["tracked_ids"] == [int(anchor)]
    assert current["trace_pending"] == [{"anchor_id": anchor, "direction": direction, "reason": "direction_contradicted"}]
    assert all(r.status_code == 409 for r in _files(client, cid, initial, bound=True).values())
    # Older clients sent the original cash-flow IDs without a membership
    # digest. A current revision alone does not say what was on the canvas.
    legacy = _files(client, cid, initial, bound=False)
    assert {key: r.status_code for key, r in legacy.items()} == {
        "png": 409, "pdf": 409, "html": 409, "xlsx": 200}
    book = openpyxl.load_workbook(io.BytesIO(legacy["xlsx"].content), read_only=True)
    try:
        labels, only = list(book["追踪流水"].values)
        assert only[labels.index("流水ID")] == str(anchor)
    finally:
        book.close()
    old = raw_graph_snapshot(cid, initial)
    assert client.post("/api/export/graph.html", json=old).status_code == 409
    old["membership_digest"] = current["membership_digest"]
    assert client.post("/api/export/graph.html", json=old).status_code == 409
    restored = _files(client, cid, current, bound=False)
    # The server can re-read legacy HTML and produce a fresh workbook.
    # A bitmap without a revision cannot show which money decision it depicts.
    assert {k: r.status_code for k, r in restored.items()} == {"html": 200, "xlsx": 200, "png": 409, "pdf": 409}
    [edge] = models_handed_to_g6(restored["html"].text)["edges"]
    assert [str(value) for value in edge["data"]["ids"]] == [str(anchor)]
    _usable(client, cid, current, 1)


def test_a_stale_case_cannot_block_the_current_case_or_erase_a_judgment(client, make_case):
    cid, _ = judged_case(client, make_case, "SYN stale adjudication")
    other, _ = judged_case(client, make_case, "SYN current adjudication")
    before = graph(client, cid)
    tracing.mark_stale(cid)
    assert graph(client, cid)["trace_stale"]
    _usable(client, other, graph(client, other), 2)
    assert all(r.status_code == 409 for r in _files(client, cid, before, bound=True).values())
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    after = graph(client, cid)
    assert not after["trace_stale"] and after["tracked_ids"] == before["tracked_ids"]
    _usable(client, cid, after, 2)


@pytest.mark.parametrize("shape", ["raw", "g6"])
@pytest.mark.usefixtures("former_amount_sign_reading")
def test_a_source_only_edge_must_belong_to_this_live_canvas(client, make_case, shape):
    from test_source_ledger import imported as ledger
    from test_canvas_management import create_canvas

    cid, _, _ = ledger(client, make_case)
    items = client.get("/api/flows", params={"case_id": cid}).raise_for_status().json()["rows"]
    [negative] = [int(row["id"]) for row in items if row["amount"] == "-5.00"]
    client.post("/api/track", json={"case_id": cid, "flow_ids": [negative]}).raise_for_status()
    current = graph(client, cid)
    [edge] = current["edges"]
    assert edge["kind"] == "source_ledger" and list(map(int, edge["ids"])) == [negative]
    if shape == "g6":
        edge = {"source": edge["source"], "target": edge["target"],
                "data": {key: edge[key] for key in ("kind", "ids", "source_ledger", "source_ledger_label")}}

    def export(case, canvas, view, relation=edge):
        body = raw_graph_snapshot(case, {**view, "nodes": current["nodes"]}, [relation])
        if canvas is None:
            del body["canvas_id"]
        else:
            body["canvas_id"] = canvas
        return client.post("/api/export/graph.html", json=body)

    live = export(cid, 0, current).raise_for_status()
    [shown] = models_handed_to_g6(live.text)["edges"]
    assert shown["data"]["source_ledger"]["records"][0]["amount"] == "-5.00"
    assert export(cid, None, current).status_code == 200
    assert export(cid, 0, current, {**edge, "source": edge["target"], "target": edge["source"]}).status_code == 409
    empty = create_canvas(client, cid, "SYN empty")
    other = make_case("SYN another")
    assert export(cid, empty, current).status_code == 409
    assert export(other, 0, graph(client, other)).status_code == 409
    client.request("DELETE", "/api/track", json={"case_id": cid, "flow_ids": [negative]}).raise_for_status()
    assert graph(client, cid)["analysis_revision"] == current["analysis_revision"]
    assert export(cid, 0, current).status_code == 409
    assert export(cid, None, current).status_code == 409
    edge.get("data", edge)["ids"] = []
    assert export(cid, 0, current).status_code == 409  # the source record itself remains visible


@pytest.mark.parametrize("shape", ["raw", "g6"])
def test_unversioned_amounts_are_rechecked_even_when_every_member_is_unchanged(client, make_case, shape):
    from test_export_pending_note import canvas_snapshot, pending_case
    from test_mirror_pending_groups import decide

    cid = pending_case(client, make_case, "SYN membership unchanged")
    initial = graph(client, cid)
    build = raw_graph_snapshot if shape == "raw" else canvas_snapshot
    snapshot = build(cid, initial)
    del snapshot["view"]
    snapshot["membership_digest"] = initial["membership_digest"]
    assert client.post("/api/export/graph.html", json=snapshot).status_code == 200
    assert decide(client, cid, initial["mirror_pending"][0], "same").status_code == 200
    current = graph(client, cid)
    assert current["analysis_revision"] != initial["analysis_revision"]
    assert current["membership_digest"] == initial["membership_digest"]
    assert client.post("/api/export/graph.html", json=snapshot).status_code == 409
    del snapshot["membership_digest"]
    assert client.post("/api/export/graph.html", json=snapshot).status_code == 409
    fresh = raw_graph_snapshot(cid, current)
    del fresh["view"]
    file = client.post("/api/export/graph.html", json=fresh).raise_for_status()
    [edge] = models_handed_to_g6(file.text)["edges"]
    assert (edge["data"]["cnt"], edge["data"]["total"]) == (1, "100.00")


@pytest.mark.usefixtures("former_amount_sign_reading")
def test_image_scope_requires_the_visually_present_source_observation(client, make_case):
    from test_source_ledger import imported as ledger
    from test_graph_image_export import read_pdf_info
    from PIL import Image

    cid, _, _ = ledger(client, make_case)
    flows = client.get("/api/flows", params={"case_id": cid}).raise_for_status().json()["rows"]
    [negative] = [int(row["id"]) for row in flows if row["amount"] == "-5.00"]
    client.post("/api/track", json={"case_id": cid, "flow_ids": [negative]}).raise_for_status()
    initial = graph(client, cid)
    body = {"case_id": cid, "canvas_id": 0, "flow_ids": [str(negative)], "image": image_url(synthetic_image()),
            "description": "SYN source row", "expected_revision": initial["analysis_revision"]}
    png = client.post("/api/export/graph.png", json=body).raise_for_status()
    with Image.open(io.BytesIO(png.content)) as picture:
        assert picture.info["Description"] == body["description"]
    pdf = client.post("/api/export/graph.pdf", json=body).raise_for_status()
    assert read_pdf_info(pdf.content)["Subject"] == body["description"]
    client.request("DELETE", "/api/track", json={"case_id": cid, "flow_ids": [negative]}).raise_for_status()
    assert graph(client, cid)["analysis_revision"] == initial["analysis_revision"]
    for ext in ("png", "pdf"):
        for ids in ([], [negative]):
            assert client.post(f"/api/export/graph.{ext}", json={**body, "flow_ids": ids}).status_code == 409
