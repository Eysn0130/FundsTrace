"""Workbench reads spanning a synthetic P5 commit, its revert and canvas-only edits."""
import json
from pathlib import Path
import subprocess
import uuid

import pytest

from app import evidence_resolution

from app.services import upgrade_reread
from test_canvas_management import create_canvas
from test_export_integrity import imported, records, workbook
from test_upgrade_reread import revert_current, counted, old_case, upgrade


def named_swap(client, make_case):
    """The same 100 remains visible. Two different 20s outside the window trade places."""
    cid = make_case("SYN hidden membership")
    imported(client, cid, ["交易时间", "交易流水号", "付款方账号", "收款方账号", "金额", "币种"], [
        [f"2026-03-01 {hour}:00:00", f"{name}1", "SYN-A", name, value, "CNY"]
        for hour, name, value in [(10, "SYN-B", "100.00"), (11, "SYN-C", "20.00"), (12, "SYN-D", "20.00")]])
    end = "2026-03-01T10:30:00"
    canvas = create_canvas(client, cid, "Existing", {
        "nodes": [], "edges": [], "presentation": {"timeWindow": {"end": end, "includeUndated": True}}})
    binding = dict(case_id=cid, canvas_id=canvas)
    default = client.get("/api/flows", params={"case_id": cid}).raise_for_status().json()
    rows = default["rows"]
    b, c, d = [next(row["id"] for row in rows if row["trade_no"] == f"SYN-{name}1") for name in "BCD"]

    def read(expected, desired):
        client.put("/api/track/state", json=dict(binding, expected_ids=expected, desired_ids=desired)).raise_for_status()
        graph = client.get("/api/graph", params=binding).raise_for_status().json()
        assert sorted(graph["tracked_ids"]) == sorted(desired)
        flows = client.get("/api/flows", params=binding).raise_for_status().json()
        time = client.post("/api/canvas/investigation/time", json=dict(binding, end=end)).raise_for_status().json()
        assert [row["id"] for row in time["flows"]] == [str(b)]
        assert flows["membership_digest"] == time["membership_digest"] == graph["membership_digest"]
        assert flows["analysis_revision"] == time["analysis_revision"] == graph["analysis_revision"]
        full = client.post("/api/canvas/investigation/time", json=binding).raise_for_status().json()
        assert sorted(row["id"] for row in full["flows"]) == sorted(map(str, desired))
        return dict(graph=graph, flows=flows, time=time, full=full)

    old = read([], [b, c])
    assert sorted((row["流水ID"], row["交易金额"], row["币种"]) for row in records(
        workbook(client, cid, canvas)["追踪流水"])) == sorted([(str(b), "100.00", "CNY"), (str(c), "20.00", "CNY")])
    edge = dict(binding, source="SYN-A", target="SYN-B", forward_ids=[str(b)], reverse_ids=[],
                analysis_revision=old["graph"]["analysis_revision"], membership_digest=old["graph"]["membership_digest"])
    opened = client.post("/api/context/edge", json=edge).raise_for_status().json()
    headers = {"X-FundsTrace-Review": opened["review"]["token"]}

    def row_card(flow_id):
        return client.get(f"/api/context/{flow_id}", params=dict(binding, review=True, x=5)).raise_for_status().json()

    def record(anchor, flow_id, ticket):
        return client.get(f"/api/context/{anchor}/record/{flow_id}", params=binding, headers=ticket)

    single = row_card(b)
    single_headers = {"X-FundsTrace-Review": single["review"]["token"]}
    original = record(0, b, headers).raise_for_status().json()
    assert original["originals"][0]["source_row"] == 2
    untracked = row_card(d)
    assert d not in old["graph"]["tracked_ids"]
    original_d = record(d, d, {"X-FundsTrace-Review": untracked["review"]["token"]}).raise_for_status().json()
    assert original_d["originals"][0]["source_row"] == 4
    other = create_canvas(client, cid, "Independent")
    client.put("/api/track/state", json=dict(case_id=cid, canvas_id=other, expected_ids=[], desired_ids=[d])).raise_for_status()
    assert record(b, b, single_headers).raise_for_status().json()["originals"]
    fresh = read([b, c], [b, d])
    date_ids = list(map(str, (b, c, d)))
    # Retain the single-ID check as well as the datetime-local control's full selection.
    for ticket in (headers, single_headers):
        stale = client.post("/api/context/summary", json=dict(binding, flow_ids=[str(b)]), headers=ticket)
        assert stale.status_code == 409 and stale.json()["detail"] == "图谱上的关系成员已更新，请重新打开核对"
    replies = {}
    for key, response in [
        ("date", client.post("/api/context/summary", json=dict(binding, flow_ids=date_ids), headers=single_headers)),
        ("detail", record(b, b, single_headers)),
    ]:
        replies[key] = dict(status=response.status_code, body=response.json())
    updated = row_card(b)
    for flow_id, card, source_row in [(b, updated, 2), (c, row_card(c), 3)]:
        original_row = record(flow_id, flow_id, {"X-FundsTrace-Review": card["review"]["token"]}).raise_for_status().json()
        assert original_row["originals"][0]["source_row"] == source_row and card["anchor"]["id"] == str(flow_id)
    assert single["membership_digest"] == old["graph"]["membership_digest"]
    assert updated["membership_digest"] == fresh["graph"]["membership_digest"]
    assert all(reply["status"] == 409 and reply["body"]["detail"] == "图谱上的关系成员已更新，请重新打开核对"
               for reply in replies.values())
    errors = {}
    for key, response in [
        ("date", client.post("/api/context/summary", json=dict(binding, flow_ids=date_ids), headers=headers)),
        ("detail", client.get(f"/api/context/0/record/{b}", params=binding, headers=headers)),
    ]:
        assert response.status_code == 409
        assert response.json()["detail"] == "图谱上的关系成员已更新，请重新打开核对"
        errors[key] = response.json()["detail"]
    path = client.post("/api/canvas/investigation/paths", json=dict(
        binding, end=end, start_account="SYN-A", end_account="SYN-B", max_paths=30)).raise_for_status().json()
    assert [row["id"] for row in path["flows"]] == [str(b)]
    assert path["membership_digest"] == fresh["graph"]["membership_digest"]
    visible = client.post("/api/canvas/investigation/paths", json=dict(
        binding, scope="visible", visible_accounts=["SYN-A", "SYN-B"], visible_edges=[{"source": "SYN-A", "target": "SYN-B"}],
        start_account="SYN-A", end_account="SYN-D")).raise_for_status().json()
    assert not visible["paths"] and visible["membership_digest"] == path["membership_digest"]
    assert old["graph"]["analysis_revision"] == fresh["graph"]["analysis_revision"]
    assert old["graph"]["membership_digest"] != fresh["graph"]["membership_digest"]
    assert old["graph"]["funds"] == fresh["graph"]["funds"]
    assert old["flows"]["rows"] == fresh["flows"]["rows"]
    assert old["time"]["edges"] == fresh["time"]["edges"]
    # A prefix, an empty filter and the other canvas all keep their own scope.
    assert client.get("/api/flows", params={"case_id": cid}).json() == default
    for query, count in [({"tracked": 1, "size": 1}, 1), ({"kw": "not-present"}, 0)]:
        page = client.get("/api/flows", params={**binding, **query}).raise_for_status().json()
        assert len(page["rows"]) == count
        assert page["membership_digest"] == fresh["graph"]["membership_digest"]
    detail = client.post("/api/flows/by-ids", json=dict(binding, flow_ids=[str(d)])).raise_for_status().json()
    assert "membership_digest" not in detail and [row["id"] for row in detail["rows"]] == [str(d)]
    # The table sends a newly added observation ID as text; the legacy
    # mutation compares the whole current set before accepting that command.
    stale = dict(binding, expected_ids=[b, c], desired_ids=[b])
    conflict = client.put("/api/track/state", json=stale)
    assert conflict.status_code == 409 and conflict.headers["X-FundsTrace-Canvas-Error"] == "membership"
    assert conflict.json()["detail"] == "画布追踪已变更，请刷新后重试"
    denied = client.get("/api/export/tracked.xlsx", params=dict(binding, membership_digest=old["graph"]["membership_digest"]))
    assert denied.status_code == 409 and denied.headers["X-FundsTrace-Canvas-Error"] == "membership"
    assert denied.json()["detail"] == "画布上的流水已在其他窗口变化，请刷新画布后再导出"
    # An Excel export still uses the entire verified tracking set, even
    # when the saved time window draws only the first of those members.
    exported = records(workbook(client, cid, canvas)["追踪流水"])
    assert sorted((row["流水ID"], row["交易金额"], row["币种"]) for row in exported) == sorted([
        (str(b), "100.00", "CNY"), (str(d), "20.00", "CNY")])
    for desired in ([b, str(c), d], [b]):
        command = dict(binding, expected_ids=[b, d], desired_ids=desired)
        client.put("/api/track/state", json=command).raise_for_status()
        current = client.get("/api/graph", params=binding).raise_for_status().json()
        assert sorted(current["tracked_ids"]) == sorted(map(int, desired))
        restore = dict(binding, expected_ids=current["tracked_ids"], desired_ids=[b, d])
        client.put("/api/track/state", json=restore).raise_for_status()
    assert client.get("/api/flows", params=binding).json()["membership_digest"] == fresh["graph"]["membership_digest"]
    removed = create_canvas(client, cid, "Expired")
    client.delete(f"/api/canvases/{removed}?case_id={cid}").raise_for_status()
    for missing in (client.put("/api/track/state", json={**stale, "canvas_id": removed}),
                    client.delete(f"/api/canvases/{removed}?case_id={cid}")):
        assert missing.status_code == 404 and missing.headers["X-FundsTrace-Canvas-Error"] == "missing"
    assert client.get("/api/flows", params={"case_id": cid}).json() == default
    missing = client.get("/api/flows", params=dict(binding, canvas_id=removed))
    assert missing.status_code == 404 and missing.json()["detail"] == "画布不存在"
    errors["canvas"] = missing.json()["detail"]
    return dict(cid=cid, canvas=canvas, old=old, fresh=fresh, edge=edge, opened=opened, errors=errors, path=path,
                date_ids=date_ids, single=single, updated=updated, original=original, replies=replies,
                stats=client.get(f"/api/stats?case_id={cid}").raise_for_status().json(),
                canvases=client.get(f"/api/canvases?case_id={cid}").raise_for_status().json(),
                saved=client.get(f"/api/canvases/{canvas}?case_id={cid}").raise_for_status().json())


def field_review(client, make_case):
    from test_direction_recheck import HEADER, row

    cid = make_case("SYN field ticket")
    canvas = create_canvas(client, cid, "SYN field")
    binding = dict(case_id=cid, canvas_id=canvas)
    imported(client, cid, HEADER, [row("X2", "405")])
    anchor = client.get("/api/flows", params=binding).json()["rows"][0]["id"]

    def read(expected, desired):
        client.put("/api/track/state", json=dict(binding, expected_ids=expected, desired_ids=desired)).raise_for_status()
        return {key: client.get("/api/" + key, params=binding).raise_for_status().json()
                for key in ("graph", "flows")}

    old = read([], [anchor])
    assert [r["交易金额"] for r in records(workbook(client, cid, canvas)["追踪流水"])] == ["4.05"]
    path = f"/api/context/{anchor}"
    card = client.get(path, params=dict(binding, review=True, x=5)).raise_for_status().json()
    headers = {"X-FundsTrace-Review": card["review"]["token"]}
    path += f"/record/{anchor}"
    record = client.get(path, params=binding, headers=headers).raise_for_status().json()
    original = record["originals"][0]
    assert original["citation_scope"] and not record.get("verification")
    body = dict(binding, analysis_revision=card["analysis_revision"], candidate="account",
                citation=dict(original["citation_scope"], column=3))
    data = dict(cid=cid, canvas=canvas, old=old, card=card, record=record, body=body,
                canvases=client.get("/api/canvases", params={"case_id": cid}).json(),
                saved=client.get(f"/api/canvases/{canvas}", params={"case_id": cid}).json(),
                stats=client.get("/api/stats", params={"case_id": cid}).json(),
                cases=client.get("/api/cases").json())
    data["fresh"] = read([anchor], [])
    assert data["fresh"]["graph"]["tracked_ids"] == []
    assert [r["amount"] for r in data["fresh"]["flows"]["rows"]] == ["4.05"]
    for key, status, reason in [("members", 409, "图谱上的关系成员已更新，请重新打开核对"), ("deleted", 404, "案件不存在")]:
        if key == "deleted":
            client.delete(f"/api/cases/{cid}").raise_for_status()
        refusal = client.post(path + "/verify", json=body, headers=headers)
        assert (refusal.status_code, refusal.json()["detail"]) == (status, reason)
        data[key] = [status, reason]
    return data


def path_addition(client, make_case):
    from test_core_trace_review_10 import seeded, track, export, exported_amounts

    cid, ids = seeded(client, make_case)
    binding = dict(case_id=cid, canvas_id=0)

    def read(key, amounts):
        track(client, cid, [ids[key]])
        graph = client.get("/api/graph", params=binding).raise_for_status().json()
        flows = client.get("/api/flows", params=binding).raise_for_status().json()
        book = export(client, cid, graph["analysis_revision"], graph["membership_digest"]).raise_for_status()
        assert exported_amounts(book) == amounts
        return dict(graph=graph, flows=flows, stats=client.get("/api/stats", params={"case_id": cid}).json(), canvases=[])

    old = read("SYN-R10-1", ["10.00"])
    fresh = read("SYN-R10-2", ["10.00", "90.00"])
    path = client.post("/api/canvas/investigation/paths", json=dict(
        binding, start_account="SYN-A", end_account="SYN-C", max_paths=30)).raise_for_status().json()
    assert [row["id"] for row in path["flows"]] == [str(ids["SYN-R10-2"])]
    assert path["membership_digest"] == fresh["graph"]["membership_digest"] != old["graph"]["membership_digest"]
    assert path["analysis_revision"] == old["graph"]["analysis_revision"] == fresh["graph"]["analysis_revision"]
    return dict(cid=cid, old=old, fresh=fresh, path=path)


def batch_screens(client, make_case, monkeypatch):
    cid = make_case("SYN batch withdrawal")
    headers = ["交易时间", "交易流水号", "付款方账号", "收款方账号", "金额", "币种"]
    first = imported(client, cid, headers, [
        ["2026-03-01 10:00:00", "SYN-1", "SYN-A", "SYN-B", "10.00", "CNY"],
        ["2026-03-01 11:00:00", "SYN-2", "SYN-A", "SYN-C", "15.00", "CNY"]])
    keep = imported(client, cid, headers, [
        ["2026-03-01 12:00:00", "SYN-3", "SYN-A", "SYN-D", "31.00", "CNY"]])

    def read():
        def get(path):
            return client.get(f"/api/{path}", params={"case_id": cid}).raise_for_status().json()

        return dict(stats=get("stats"), graph=get("graph"), batches=get("batches"), flows=get("flows"), canvases=[],
                    confirmed=client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json())

    ids = [row["id"] for row in client.get(f"/api/flows?case_id={cid}").json()["rows"]]
    client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).raise_for_status()
    before = read()
    assert sorted(row["amount"] for row in before["flows"]["rows"]) == ["10.00", "15.00", "31.00"]
    target = f"/api/batches/{first['batch_id']}"
    operation = str(uuid.uuid4())

    def fail(*args, **kwargs):
        raise RuntimeError("synthetic rebuild failure")

    with monkeypatch.context() as patch:
        patch.setattr(evidence_resolution, "rebuild", fail)
        with pytest.raises(RuntimeError, match="synthetic rebuild failure"):
            client.delete(target, params={"case_id": cid}, headers={"X-FundsTrace-Withdrawal": operation})
    rollback = client.get(target + "/withdrawal", params={"case_id": cid, "operation_id": operation}).raise_for_status().json()
    assert rollback["state"] == "not_applied" and rollback["analysis_revision"] == before["confirmed"]["analysis_revision"]

    def comparable(screen):
        # The graph endpoint groups nodes and edges without an ordering
        # guarantee. Compare every field and preserve multiplicity.
        graph = screen["graph"]
        return {**screen, "graph": {**graph, "nodes": sorted(graph["nodes"], key=lambda node: node["account"]),
                                    "edges": sorted(graph["edges"], key=lambda edge: (edge["source"], edge["target"])),
                                    "tracked_ids": sorted(graph["tracked_ids"])}}

    assert comparable(read()) == comparable(before)
    second = str(uuid.uuid4())
    client.delete(target, params={"case_id": cid}, headers={"X-FundsTrace-Withdrawal": second}).raise_for_status()
    committed = client.get(target + "/withdrawal", params={"case_id": cid, "operation_id": second}).raise_for_status().json()
    assert committed["state"] == "withdrawn" and committed["batch_active"] is False
    after = read()
    assert [str(row["id"]) for row in after["batches"]] == [keep["batch_id"]]
    assert [row["amount"] for row in after["flows"]["rows"]] == ["31.00"]
    assert [edge["total"] for edge in after["graph"]["edges"]] == ["31.00"]
    assert after["stats"]["analysis_revision"] != before["stats"]["analysis_revision"]
    return dict(cid=cid, batchId=first["batch_id"], before=before, after=after, rollback=rollback, committed=committed)


def test_opening_joins_current_graph_table_and_projections(
        client, former_amount_sign_reading, old_case, monkeypatch, make_case):
    cid = old_case

    def read():
        def get(path):
            return client.get(f"/api/{path}?case_id={cid}").raise_for_status().json()

        window = {"case_id": cid, "canvas_id": 0, "end": "2026-03-01T15:00:00", "include_undated": True}
        subset = dict(window, scope="visible", visible_accounts=["000101", "000202"],
                      visible_edges=[{"source": "000202", "target": "000101"}])
        return dict(stats=get("stats"), graph=get("graph"), canvases=get("canvases"),
                    flows=client.get(f"/api/flows?case_id={cid}&granularity=events").raise_for_status().json(),
                    time=client.post("/api/canvas/investigation/time", json=window).raise_for_status().json(),
                    view=client.post("/api/graph/view", json=subset).raise_for_status().json())

    before = read()
    assert counted(client, cid) == (2, "130.00")
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending()["reread"] == 1
    after = read()
    assert counted(client, cid) == (3, "150.00")
    assert len(after["graph"]["tracked_ids"]) == len(after["flows"]["rows"]) == 3
    assert set(before["graph"]["tracked_ids"]).isdisjoint(after["graph"]["tracked_ids"])
    assert revert_current(client, cid).raise_for_status().json()["state"] == "reverted"
    reverted = read()
    assert counted(client, cid) == (2, "130.00")
    removed = next(row["id"] for row in reverted["flows"]["rows"] if row["amount"] == "30.00")
    client.request("DELETE", "/api/track", json={"case_id": cid, "flow_ids": [removed]}).raise_for_status()
    edited = read()
    assert reverted["graph"]["analysis_revision"] == edited["graph"]["analysis_revision"]
    assert reverted["graph"]["membership_digest"] != edited["graph"]["membership_digest"]

    # Reuse the real script loading order, switch, session and DOM fixture.
    here = Path(__file__).parent
    harness = (here / "workspace_session_harness.mjs").read_text(encoding="utf-8")
    driver = (here / "first_screen_refresh_harness.mjs").read_text(encoding="utf-8")
    swap = named_swap(client, make_case)
    batches = batch_screens(client, make_case, monkeypatch)
    added = path_addition(client, make_case)
    field = field_review(client, make_case)
    data = dict(cid=cid, field=field, cases=client.get("/api/cases").json(), swap=swap, batches=batches, added=added,
                before=before, after=after, reverted=reverted, edited=edited)
    binding = dict(case_id=swap["cid"], canvas_id=swap["canvas"])
    headers = {"X-FundsTrace-Review": swap["opened"]["review"]["token"]}
    client.delete(f"/api/cases/{swap['cid']}").raise_for_status()
    deleted = {}
    for key, response in [
        ("flows", client.get("/api/flows", params=binding)),
        ("date", client.post("/api/context/summary", json=dict(binding, flow_ids=swap["date_ids"]), headers=headers)),
        ("detail", client.get(f"/api/context/0/record/{swap['edge']['forward_ids'][0]}", params=binding, headers=headers)),
        ("path", client.post("/api/canvas/investigation/paths", json=dict(
            binding, start_account="SYN-A", end_account="SYN-B", end="2026-03-01T10:30:00", max_paths=30))),
    ]:
        assert response.status_code == 404 and response.json()["detail"] == "案件不存在"
        deleted[key] = response.json()["detail"]
    swap["deleted"] = deleted
    surviving = client.get("/api/graph", params={"case_id": added["cid"]}).raise_for_status().json()
    assert sorted(surviving["tracked_ids"]) == sorted(added["fresh"]["graph"]["tracked_ids"])
    program = harness[:harness.index("const data = (ids")] + "const wire = " + json.dumps(data) + ";\n" + driver
    result = subprocess.run(["node", "--input-type=module"], cwd=here, input=program, capture_output=True,
                            encoding="utf-8", timeout=25)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("remove", [False, True])
def test_withdrawing_untracked_batch_preserves_the_last_row_edit(client, make_case, database, remove):
    cid = make_case("SYN independent batch")
    headers = ["交易时间", "交易流水号", "付款方账号", "收款方账号", "金额", "币种"]
    imported(client, cid, headers, [
        ["2026-03-01 10:00:00", "SYN-1", "SYN-A", "SYN-B", "10.00", "CNY"],
        ["2026-03-01 11:00:00", "SYN-2", "SYN-A", "SYN-C", "15.00", "CNY"]])
    other = imported(client, cid, headers, [
        ["2026-03-01 12:00:00", "SYN-3", "SYN-A", "SYN-D", "31.00", "CNY"]])
    ids = {row["amount"]: row["id"] for row in client.get(f"/api/flows?case_id={cid}").json()["rows"]}
    a, b = ids["10.00"], ids["15.00"]

    def change(expected, desired):
        body = dict(case_id=cid, canvas_id=0, expected_ids=expected, desired_ids=desired)
        result = client.put("/api/track/state", json=body).raise_for_status()
        assert sorted(result.json()["tracked_ids"]) == sorted(desired)

    change([], [a, b])
    if not remove:
        change([a, b], [b])
    desired = [b] if remove else [a, b]
    change([a, b] if remove else [b], desired)
    client.delete(f"/api/batches/{other['batch_id']}?case_id={cid}").raise_for_status()
    graph = client.get(f"/api/graph?case_id={cid}").raise_for_status().json()
    assert sorted(graph["tracked_ids"]) == sorted(desired)
    assert sorted(edge["total"] for edge in graph["edges"]) == (["15.00"] if remove else ["10.00", "15.00"])
    manual = database.q("select flow_id from untracked_flows where case_id=? and canvas_id=0", [cid])
    assert manual == ([{"flow_id": a}] if remove else [])


def test_delete_rechecks_confirmation_in_the_canvas_transaction(client, make_case):
    # The other window can also commit after the final client-side check.
    swap = named_swap(client, make_case)
    binding = dict(case_id=swap["cid"], canvas_id=swap["canvas"])
    url = f"/api/canvases/{swap['canvas']}"
    fresh, old = swap["fresh"]["graph"], swap["old"]["graph"]
    params = dict(case_id=swap["cid"], expected_revision=fresh["analysis_revision"],
                  membership_digest=fresh["membership_digest"])
    for reason, stale in [("membership", dict(params, membership_digest=old["membership_digest"])),
                          ("revision", dict(params, expected_revision="0" * 32))]:
        denied = client.delete(url, params=stale)
        assert denied.status_code == 409, denied.text
        assert denied.headers["X-FundsTrace-Canvas-Error"] == reason
        current = client.get("/api/graph", params=binding).raise_for_status().json()
        assert current["tracked_ids"] == fresh["tracked_ids"]
        assert sorted((e["target"], e["total"]) for e in current["edges"]) == [("SYN-B", "100.00"), ("SYN-D", "20.00")]
    client.delete(url, params=params).raise_for_status()
    assert client.get(url, params={"case_id": swap["cid"]}).status_code == 404
