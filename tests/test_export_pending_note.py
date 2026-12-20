"""Graph exports state the undecided same-pair basis for exactly what they deliver."""
import io
import json
import re
import subprocess
import threading

from PIL import Image
import pytest

from app import mirror_pairs
from test_cross_source_support import register
from test_graph_image_export import image_url, read_pdf_info, synthetic_image
from test_ledger_mirror_pairs import ledger, track_all
from test_mirror_pending_groups import decide

A, B = "SYN-A-0001", "SYN-B-0002"
NOTE = "1 组可能为同一笔的两侧记录尚未认定，暂按原始记录分别计"
LINE = "FundsTrace · 全部图谱 2/2 个账户 · 1/1 条关系"


def pending_case(client, make_case, name):
    cid = make_case(name)
    register(client, cid, ledger("payer.csv", [f"2026-01-02 10:00:00,{A},{B},借,100.00,900.00"]))
    # Five days on: past the three-day rule (F35), so the pair stays undecided.
    register(client, cid, ledger("payee.csv", [f"2026-01-07 10:10:00,{B},{A},贷,100.00,600.00"]))
    track_all(client, cid)
    return cid


def graph(client, cid):
    return client.get("/api/graph", params={"case_id": cid}).json()


def descriptions(client, cid, flow_ids, *, canvas_id=0, membership=None):
    body = {"image": image_url(synthetic_image()), "description": LINE, "case_id": cid, "canvas_id": canvas_id,
            "expected_revision": graph(client, cid)["analysis_revision"], "flow_ids": flow_ids}
    if membership is not None:
        body["membership_digest"] = membership
    png = client.post("/api/export/graph.png", json=body)
    pdf = client.post("/api/export/graph.pdf", json=body)
    assert png.status_code == 200 and pdf.status_code == 200, png.text + pdf.text
    with Image.open(io.BytesIO(png.content)) as exported:
        return exported.info["Description"], read_pdf_info(pdf.content)["Subject"]


def html_snapshot(cid, revision, ids, *, kind=None):
    edge = {"source": A, "target": B, "data": {"ids": ids, **({"kind": kind} if kind else {})}}
    return {"case_name": "Synthetic", "case_id": cid, "canvas_id": 0, "nodes": [], "edges": [edge],
            "view": {"scope": "visible", "mode": "filtered", "total_nodes": 2, "total_edges": 1, "visible_nodes": 0,
                     "visible_edges": 1, "label_mode": "auto", "analysis_revision": revision}}


def raw_graph_snapshot(cid, current, edges=None):
    """What a script gets by posting /api/graph as is: IDs on the edge itself."""
    edges = current["edges"] if edges is None else edges
    return {"case_name": "Synthetic", "case_id": cid, "canvas_id": 0, "nodes": current["nodes"], "edges": edges,
            "view": {"scope": "all", "mode": "overview", "total_nodes": len(current["nodes"]),
                     "total_edges": len(edges), "visible_nodes": len(current["nodes"]), "visible_edges": len(edges),
                     "label_mode": "auto", "analysis_revision": current["analysis_revision"]}}


def canvas_snapshot(cid, current):
    """The canvas's regular G6 models of the same two accounts and one relation."""
    nodes = [{"id": node["account"], "x": 120.0 + 320 * index, "y": 240.0, "label": f"{node['name'] or ''}\n{node['account']}",
              "size": 32, "data": {"in_cnt": node.get("in_cnt"), "out_cnt": node.get("out_cnt")}}
             for index, node in enumerate(current["nodes"])]
    edges = [{"source": edge["source"], "target": edge["target"], "type": "quadratic", "label": "2笔·¥200.00",
              "data": {key: edge[key] for key in ("cnt", "ids", "total", "amount_totals", "currencies")}}
             for edge in current["edges"]]
    return {**raw_graph_snapshot(cid, current), "nodes": nodes, "edges": edges}


def view_scope(html):
    return re.search(r'<div id="viewScope" role="note">(.*?)</div>', html, re.S).group(1)


def models_handed_to_g6(html):
    """Run the exported page's own script against a G6 stub and read the models it renders."""
    embedded = [re.search(rf'<script id="{name}">(.*?)</script>', html, re.S).group(1)
                for name in ("graph-presentation", "graph-label-geometry", "graph-routing", "graph-route-quality")]
    runtime = "var DATA" + html.split("<script>\nvar DATA", 1)[1].split("</script>", 1)[0]
    harness = r"""
const vm=require('node:vm'),source=require('node:fs').readFileSync(0,'utf8');let graph;
class Graph{constructor(){graph=this}data(data){this.models=data}render(){}getNodes(){return []}getEdges(){return []}
  fitView(){}setAutoPaint(){}paint(){}on(){}}
const context={G6:{Graph},window:{innerWidth:1000,innerHeight:700,addEventListener(){}},
  document:{body:{appendChild(){}},getElementById(){return {style:{},getBoundingClientRect(){return {height:90}}}},
    createElement(){return {style:{},toDataURL(){return 'data:synthetic'},getContext(){return {translate(){},rotate(){},fillText(){}}}}}},
  setTimeout(){}};
vm.runInNewContext(source,context);
process.stdout.write(JSON.stringify({nodes:graph.models.nodes.map(n=>({id:n.id,label:n.label,x:n.x,y:n.y})),
  edges:graph.models.edges.map(e=>({source:e.source,target:e.target,label:e.label,data:e.data}))}));
"""
    completed = subprocess.run(["node", "-e", harness], input="\n".join(embedded) + "\n" + runtime,
                               text=True, capture_output=True, check=False)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


@pytest.mark.parametrize("with_view", [True, False], ids=["view", "no-view"])
@pytest.mark.parametrize("shape", ["raw-graph", "canvas-g6"])
def test_html_draws_and_notes_the_same_relation_whichever_shape_is_posted(client, make_case, shape, with_view):
    """/api/graph posted as is, or the canvas's G6 models; with or without the optional view.

    Every combination draws both accounts joined by the 2 笔 200.00 relation
    with its two record IDs, and states the undecided same-pair basis."""
    cid = pending_case(client, make_case, f"Synthetic HTML shape {shape} {with_view}")
    current = graph(client, cid)
    [edge] = current["edges"]
    ids = [str(value) for value in edge["ids"]]
    assert (edge["cnt"], edge["total"], len(ids)) == (2, "200.00", 2)
    body = raw_graph_snapshot(cid, current) if shape == "raw-graph" else canvas_snapshot(cid, current)
    if not with_view:
        del body["view"]
    response = client.post("/api/export/graph.html", json=body)
    assert response.status_code == 200, response.text
    assert NOTE in view_scope(response.text)
    data = json.loads(re.search(r"var DATA = (.*?);\nfunction buildWM", response.text, re.S).group(1))
    for exported in (data, models_handed_to_g6(response.text)):
        assert sorted(node["id"] for node in exported["nodes"]) == [A, B]
        assert all(isinstance(node["x"], (int, float)) and isinstance(node["y"], (int, float)) for node in exported["nodes"])
        assert all(node["id"] in node["label"] for node in exported["nodes"])
        [drawn] = exported["edges"]
        expected_label = "¥200.00\n2笔" if shape == "raw-graph" else "2笔·¥200.00"
        assert (drawn["source"], drawn["target"], drawn["label"]) == (A, B, expected_label)
        assert [str(value) for value in drawn["data"]["ids"]] == ids
        assert (drawn["data"]["cnt"], drawn["data"]["total"]) == (2, "200.00")
        assert drawn["data"]["amount_totals"] == [{"currency": "CNY", "amount": "200.00"}]


def test_html_reads_record_ids_from_raw_graph_edges_as_well(client, make_case):
    cid = pending_case(client, make_case, "Synthetic raw graph HTML export")
    current = graph(client, cid)
    [edge] = current["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "200.00") and "data" not in edge
    post = lambda edges: client.post("/api/export/graph.html", json=raw_graph_snapshot(cid, current, edges))
    # The 2 笔 200.00 edge exactly as /api/graph returned it (IDs at the top level, canvas 0).
    response = post([edge])
    assert response.status_code == 200, response.text
    assert NOTE in response.text
    # The same scope narrowing as the nested form: one side only, or a source-ledger relation.
    assert NOTE not in post([{**edge, "ids": edge["ids"][1:]}]).text
    assert NOTE not in post([{**edge, "kind": "source_ledger"}]).text
    # Both forms in one snapshot (a G6 model keeps both): either location names the records.
    assert NOTE in post([{**edge, "ids": edge["ids"][:1], "data": {"ids": edge["ids"][1:]}}]).text
    # Another window decides "same": the old 2 笔 200.00 snapshot is refused, never paired with the new basis.
    [group] = current["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert post([edge]).status_code == 409
    fresh = graph(client, cid)
    assert (fresh["edges"][0]["cnt"], fresh["edges"][0]["total"]) == (1, "100.00")
    response = client.post("/api/export/graph.html", json=raw_graph_snapshot(cid, fresh))
    assert response.status_code == 200 and NOTE not in response.text


def test_html_states_the_basis_of_the_records_in_its_snapshot(client, make_case):
    cid = pending_case(client, make_case, "Synthetic HTML export note scope")
    current = graph(client, cid)
    revision, [edge] = current["analysis_revision"], current["edges"]
    post = lambda body: client.post("/api/export/graph.html", json=body)
    assert NOTE in post(html_snapshot(cid, revision, edge["ids"])).text
    assert NOTE in post(html_snapshot(cid, revision, [str(value) for value in edge["ids"]])).text  # projection IDs are strings
    # A window snapshot holding the incoming record only, a source-ledger relation, or unreadable IDs: nothing undecided in it.
    assert NOTE not in post(html_snapshot(cid, revision, edge["ids"][1:])).text
    assert NOTE not in post(html_snapshot(cid, revision, edge["ids"], kind="source_ledger")).text
    assert NOTE not in post(html_snapshot(cid, revision, [True, 1.5, "x", -1, 2**63, None])).text
    # A request that names no canvas keeps the case-wide note.
    body = html_snapshot(cid, revision, [])
    del body["canvas_id"]
    assert NOTE in post(body).text


@pytest.mark.parametrize("flow_ids", [[0], [-5], [2**63], ["x"], [1.5]])
def test_image_exports_refuse_record_ids_outside_the_id_range(client, make_case, flow_ids):
    cid = pending_case(client, make_case, "Synthetic image export id range")
    body = {"image": image_url(synthetic_image()), "description": LINE, "case_id": cid, "canvas_id": 0,
            "expected_revision": graph(client, cid)["analysis_revision"], "flow_ids": flow_ids}
    assert client.post("/api/export/graph.png", json=body).status_code == 422
    assert client.post("/api/export/graph.pdf", json=body).status_code == 422


def test_png_and_pdf_keep_the_undecided_basis_of_the_exported_records(client, make_case):
    cid = pending_case(client, make_case, "Synthetic image export note")
    current = graph(client, cid)
    [edge] = current["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "200.00")
    # Both records are in the picture: its 2 笔 200.00 needs the basis.
    assert descriptions(client, cid, edge["ids"]) == (LINE + "\n" + NOTE,) * 2

    # A window that leaves only the incoming record: 1 笔 100.00, nothing undecided in it.
    window = client.post("/api/canvas/investigation/time", json={
        "case_id": cid, "start": "2026-01-07T10:05:00", "end": "2026-01-07T10:15:00", "include_undated": False}).json()
    [narrow] = window["edges"]
    assert (narrow["cnt"], narrow["total"], len(narrow["ids"])) == (1, "100.00", 1)
    assert descriptions(client, cid, narrow["ids"]) == (LINE, LINE)
    # A snapshot naming a different canvas cannot borrow the current
    # canvas's records, even if the client did not send a member digest.
    canvas = client.post("/api/canvases/save", json={"case_id": cid, "name": "SYN empty",
                                                     "snapshot": {"nodes": [], "edges": []}}).raise_for_status().json()
    other = canvas["canvas_id"]
    empty = client.get("/api/graph", params={"case_id": cid, "canvas_id": other}).raise_for_status().json()
    assert descriptions(client, cid, [], canvas_id=other, membership=empty["membership_digest"]) == (LINE, LINE)
    image = {"case_id": cid, "canvas_id": other, "image": image_url(synthetic_image()), "flow_ids": edge["ids"]}
    for ext in ("png", "pdf"):
        assert client.post("/api/export/graph." + ext, json=image).status_code == 409
        unidentified = {**image, "flow_ids": [], "expected_revision": current["analysis_revision"]}
        assert client.post("/api/export/graph." + ext, json=unidentified).status_code == 409
    other_body = {**raw_graph_snapshot(cid, current), "canvas_id": other}
    assert client.post("/api/export/graph.html", json=other_body).status_code == 409

    [group] = current["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    assert descriptions(client, cid, edge["ids"]) == (LINE, LINE)


def test_an_image_export_without_a_description_still_states_the_basis(client, make_case):
    cid = pending_case(client, make_case, "Synthetic image export note only")
    current = graph(client, cid)
    body = {"image": image_url(synthetic_image()), "case_id": cid, "canvas_id": 0,
            "expected_revision": current["analysis_revision"], "flow_ids": current["edges"][0]["ids"]}
    with Image.open(io.BytesIO(client.post("/api/export/graph.png", json=body).content)) as exported:
        assert exported.info["Description"] == NOTE
    assert read_pdf_info(client.post("/api/export/graph.pdf", json=body).content)["Subject"] == NOTE


@pytest.mark.parametrize("endpoint", ["html", "raw-html", "png", "pdf"])
def test_a_verdict_arriving_during_an_export_never_yields_a_mixed_file(client, make_case, monkeypatch, endpoint):
    cid = pending_case(client, make_case, "Synthetic export race")
    current = graph(client, cid)
    [group] = current["mirror_pending"]
    revision = current["analysis_revision"]
    counted, verdict = mirror_pairs.undecided_count, {}

    def decide_now():
        verdict["response"] = decide(client, cid, group, "same", revision)

    def count_after_a_concurrent_verdict(*args, **kwargs):
        # The other window's verdict arrives after the export checked its
        # revision. An export that reads one view simply keeps it waiting.
        if "thread" not in verdict:
            verdict["thread"] = threading.Thread(target=decide_now)
            verdict["thread"].start()
            verdict["thread"].join(2)
        return counted(*args, **kwargs)

    monkeypatch.setattr(mirror_pairs, "undecided_count", count_after_a_concurrent_verdict)
    if endpoint == "html":
        response = client.post("/api/export/graph.html", json=html_snapshot(cid, revision, current["edges"][0]["ids"]))
        delivered = response.text
    elif endpoint == "raw-html":
        # The original script's form: /api/graph edges posted as is, canvas 0.
        response = client.post("/api/export/graph.html", json=raw_graph_snapshot(cid, current))
        delivered = response.text
    else:
        response = client.post(f"/api/export/graph.{endpoint}", json={
            "image": image_url(synthetic_image()), "description": LINE, "case_id": cid, "canvas_id": 0,
            "expected_revision": revision, "flow_ids": current["edges"][0]["ids"]})
        if endpoint == "png" and response.status_code == 200:
            with Image.open(io.BytesIO(response.content)) as exported:
                delivered = exported.info["Description"]
        elif response.status_code == 200:
            delivered = read_pdf_info(response.content)["Subject"]
    verdict["thread"].join(30)
    assert verdict["response"].status_code == 200, verdict["response"].text
    # The request carried the 2 笔 200.00 snapshot of the old revision: either
    # it is refused, or the file states that snapshot's undecided basis.
    assert response.status_code == 409 or (response.status_code == 200 and NOTE in delivered)
    [edge] = graph(client, cid)["edges"]
    assert (edge["cnt"], edge["total"]) == (1, "100.00")
