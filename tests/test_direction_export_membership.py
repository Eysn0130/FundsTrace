"""A direction note and its drawing must use the same live source observations."""
from copy import deepcopy
from io import BytesIO

from PIL import Image

from test_export_pending_note import models_handed_to_g6, read_pdf_info, view_scope
from test_flag_inverted_dots import _export_inputs, _graph, _graph_edges, _import, _mixed_case, _records, create_canvas


def _export(client, inputs, *, count=None, status=200):
    html, image = inputs
    responses = {kind: client.post("/api/export/graph." + kind, json=body)
                 for kind, body in (("html", html), ("png", image), ("pdf", image))}
    assert {k: r.status_code for k, r in responses.items()} == dict.fromkeys(responses, status)
    if status != 200:
        return
    document = responses["html"].text
    with Image.open(BytesIO(responses["png"].content)) as png:
        notes = (view_scope(document), png.info.get("Description", ""),
                 read_pdf_info(responses["pdf"].content).get("Subject", ""))
    for note in notes:
        if count:
            assert f"另有 {count} 条记录收付方向未能认定" in note
        else:
            assert "收付方向未能认定" not in note
    return models_handed_to_g6(document)["edges"]


def _remove(client, case, linked):
    client.request("DELETE", "/api/track", json={"case_id": case, "flow_ids": [linked]}).raise_for_status()
    return _graph(client, case)


def _rebind(inputs, current):
    return [{**data, "membership_digest": current["membership_digest"]} for data in inputs]


def test_removed_direction_observation_cannot_be_exported_with_an_optional_digest(client, make_case):
    case = make_case()
    _import(client, case, "negative.csv", (
        "交易时间,本方账号,对方账号,交易金额,收付标志,交易币种\n"
        "2026-02-01 10:00:00,SYN-A,SYN-B,-7.00,收,CNY\n").encode())
    _graph_edges(client, case)
    graph = _graph(client, case)
    [linked] = graph["tracked_ids"]
    inputs = _export_inputs(case, graph)
    for body in inputs:
        del body["membership_digest"]
    [drawn] = _export(client, inputs, count=1)
    assert (drawn["source"], drawn["target"], drawn["data"]["ids"]) == ("SYN-B", "SYN-A", [linked])
    for invalid in (True, float(linked)):
        wrong = deepcopy(inputs)
        wrong[0]["edges"][0]["data"]["direction_question"]["ids"] = [invalid]
        wrong[1]["direction_edges"][0]["ids"] = [invalid]
        _export(client, wrong, status=422)
    wrong = deepcopy(inputs)
    for edge in (wrong[0]["edges"][0], wrong[1]["direction_edges"][0]):
        edge["source"], edge["target"] = edge["target"], edge["source"]
    _export(client, wrong, status=409)
    other = make_case("SYN-other")
    current = _graph(client, other)
    foreign = _rebind(deepcopy(inputs), current)
    for data in foreign:
        data["case_id"] = other
    foreign[0]["view"]["analysis_revision"] = foreign[1]["expected_revision"] = current["analysis_revision"]
    _export(client, foreign, status=409)
    stale = deepcopy(inputs)
    stale[0]["view"]["analysis_revision"] = stale[1]["expected_revision"] = "0" * 32
    _export(client, stale, status=409)
    legacy = _export_inputs(case, graph, legacy=True)
    _export(client, legacy, count=1)
    # A default-canvas client can omit both optional fields and the
    # dedicated direction list. Its selected source ID is still binding.
    implicit = [{k: v for k, v in body.items() if k not in ("canvas_id", "membership_digest")}
                for body in legacy]
    _export(client, implicit, count=1)
    changed = _remove(client, case, linked)
    assert not changed["edges"] and graph["analysis_revision"] == changed["analysis_revision"]
    _export(client, inputs, status=409)
    _export(client, _rebind(inputs, changed), status=409)
    _export(client, _rebind(legacy, changed), status=409)
    _export(client, implicit, status=409)
    assert not _export(client, _export_inputs(case, changed), count=0)


def test_mixed_direction_checks_the_posted_id_even_when_the_original_and_money_remain(client, make_case):
    case = make_case()
    peer, _ = _mixed_case(client, case)
    linked = int(_records(client, case, peer)[2]["flow_id"])
    full = _graph(client, case)
    pair = dict(source="SYN-A", target="SYN-P2")
    visible = dict(scope="visible", visible_accounts=list(pair.values()), visible_edges=[pair])
    selected = _graph(client, case, **visible)
    inputs = _export_inputs(case, selected)
    [drawn] = _export(client, inputs, count=2)
    assert drawn["data"]["total"] == "3.00" and linked in drawn["data"]["ids"]
    [source] = drawn["data"]["source_ledger"]["records"]
    assert (source["id"], source["source_id"]) == (str(linked), peer["import_id"])
    # Simply substituting the transaction ID for the direction observation
    # cannot make that transaction a pending source row.
    [payment] = [i for i in drawn["data"]["ids"] if i != linked]
    wrong = deepcopy(inputs)
    wrong[0]["edges"][0]["data"]["direction_question"]["ids"] = [linked, payment]
    wrong[1]["direction_edges"][0]["ids"] = [linked, payment]
    _export(client, wrong, status=409)
    # The workbench places the direction selection alongside the G6 model.
    nested = deepcopy(inputs)
    edge = nested[0]["edges"][0]
    edge["direction_question"] = edge["data"].pop("direction_question")
    edge["direction_question"]["ids"] *= 2
    nested[1]["direction_edges"][0]["ids"] *= 2
    _export(client, nested, count=2)
    stale = deepcopy(inputs[0])
    stale["edges"][0]["data"]["source_ledger"]["records"][0]["source_row"] += 1
    assert client.post("/api/export/graph.html", json=stale).status_code == 409
    # January still contains the transfer and the unposted original. Only
    # the direction observation from February lies outside this window.
    window = {"end": "2026-01-31T15:59:59Z"}
    _export(client, _export_inputs(case, selected, window=window), status=409)
    january = _graph(client, case, **visible, **window)
    [valid] = _export(client, _export_inputs(case, january, window=window), count=1)
    assert valid["data"]["total"] == "3.00" and linked not in valid["data"]["ids"]
    canvas = create_canvas(client, case, "SYN-other")
    ids = [i for i in full["tracked_ids"] if i != linked]
    client.post("/api/track", json={"case_id": case, "canvas_id": canvas, "flow_ids": ids}).raise_for_status()
    alternate = _graph(client, case, canvas, **visible)
    _export(client, _rebind(_export_inputs(case, selected, canvas=canvas), alternate), status=409)
    _export(client, _export_inputs(case, alternate, canvas=canvas), count=1)
    changed = _remove(client, case, linked)
    assert full["analysis_revision"] == changed["analysis_revision"]
    _export(client, inputs, status=409)
    _export(client, _rebind(inputs, changed), status=409)
    _export(client, [{k: v for k, v in data.items() if k != "membership_digest"} for data in inputs], status=409)
    [fresh] = _export(client, _export_inputs(case, _graph(client, case, **visible)), count=1)
    assert fresh["data"]["total"] == "3.00" and "source_ledger" not in fresh["data"]


def test_a_surviving_direction_id_cannot_cover_a_removed_one_on_the_same_pair(client, make_case):
    case = make_case()
    _import(client, case, "two.csv", (
        "交易时间,本方账号,对方账号,交易金额,收付标志,交易币种\n"
        "2026-02-01 10:00:00,SYN-A,SYN-B,-7.00,收,CNY\n"
        "2026-02-01 11:00:00,SYN-A,SYN-B,-8.00,收,CNY\n").encode())
    _graph_edges(client, case)
    graph = _graph(client, case)
    [edge] = graph["edges"]
    first, second = edge["ids"]
    inputs = _export_inputs(case, graph)
    _export(client, inputs, count=2)
    changed = _remove(client, case, first)
    _export(client, _rebind(inputs, changed), status=409)
    # Removing the marker alone leaves the same obsolete observation drawn.
    old, image = _rebind(_export_inputs(case, graph, legacy=True), changed)
    del old["edges"][0]["direction_question"]
    _export(client, (old, image), status=409)
    [current] = _export(client, _export_inputs(case, changed), count=1)
    assert current["data"]["ids"] == [second]
