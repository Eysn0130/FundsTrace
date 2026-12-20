"""Workbench reads spanning a synthetic P5 commit, its revert and canvas-only edits."""
import json
from pathlib import Path
import subprocess

from app.services import upgrade_reread
from test_canvas_management import create_canvas
from test_export_integrity import imported, records, workbook
from test_upgrade_reread import revert_current, counted, old_case, upgrade


def named_swap(client, make_case):
    """The same 100 remains visible. Two different 20s outside the window trade places."""
    cid = make_case("SYN hidden membership")
    imported(client, cid, ["交易时间", "交易流水号", "付款方账号", "收款方账号", "金额", "币种"], [
        [f"2026-03-01 {hour}:00:00", name, "SYN-A", name, value, "CNY"]
        for hour, name, value in [(10, "SYN-B", "100.00"), (11, "SYN-C", "20.00"), (12, "SYN-D", "20.00")]])
    end = "2026-03-01T10:30:00"
    canvas = create_canvas(client, cid, "Existing", {
        "nodes": [], "edges": [], "presentation": {"timeWindow": {"end": end, "includeUndated": True}}})
    binding = dict(case_id=cid, canvas_id=canvas)
    default = client.get("/api/flows", params={"case_id": cid}).raise_for_status().json()
    rows = default["rows"]
    b, c, d = [next(row["id"] for row in rows if row["trade_no"] == f"SYN-{name}") for name in "BCD"]

    def read(expected, desired):
        client.put("/api/track/state", json=dict(binding, expected_ids=expected, desired_ids=desired)).raise_for_status()
        graph = client.get("/api/graph", params=binding).raise_for_status().json()
        assert sorted(graph["tracked_ids"]) == sorted(desired)
        flows = client.get("/api/flows", params=binding).raise_for_status().json()
        time = client.post("/api/canvas/investigation/time", json=dict(binding, end=end)).raise_for_status().json()
        assert [row["id"] for row in time["flows"]] == [str(b)]
        assert flows["membership_digest"] == time["membership_digest"] == graph["membership_digest"]
        assert flows["analysis_revision"] == time["analysis_revision"] == graph["analysis_revision"]
        return dict(graph=graph, flows=flows, time=time)

    old = read([], [b, c])
    fresh = read([b, c], [b, d])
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
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "画布追踪已变更，请刷新后重试"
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
    return dict(cid=cid, canvas=canvas, old=old, fresh=fresh,
                stats=client.get(f"/api/stats?case_id={cid}").raise_for_status().json(),
                canvases=client.get(f"/api/canvases?case_id={cid}").raise_for_status().json(),
                saved=client.get(f"/api/canvases/{canvas}?case_id={cid}").raise_for_status().json())


def batch_screens(client, make_case):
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
    client.delete(f"/api/batches/{first['batch_id']}?case_id={cid}").raise_for_status()
    after = read()
    assert [str(row["id"]) for row in after["batches"]] == [keep["batch_id"]]
    assert [row["amount"] for row in after["flows"]["rows"]] == ["31.00"]
    assert [edge["total"] for edge in after["graph"]["edges"]] == ["31.00"]
    assert after["stats"]["analysis_revision"] != before["stats"]["analysis_revision"]
    return dict(cid=cid, batchId=first["batch_id"], before=before, after=after)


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
    batches = batch_screens(client, make_case)
    data = dict(cid=cid, cases=client.get("/api/cases").json(), swap=swap, batches=batches, before=before, after=after,
                reverted=reverted, edited=edited)
    program = harness[:harness.index("const data = (ids")] + "const wire = " + json.dumps(data) + ";\n" + driver
    result = subprocess.run(["node", "--input-type=module"], cwd=here, input=program, capture_output=True,
                            encoding="utf-8", timeout=25)
    assert result.returncode == 0, result.stdout + result.stderr
