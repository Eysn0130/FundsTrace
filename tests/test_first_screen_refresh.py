"""Workbench reads spanning a synthetic P5 commit, its revert and canvas-only edits."""
import json
from pathlib import Path
import subprocess

from app.services import upgrade_reread
from test_upgrade_reread import counted, old_case, upgrade


def test_opening_joins_current_graph_table_and_projections(
        client, former_amount_sign_reading, old_case, monkeypatch):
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
    assert client.post(f"/api/v1/cases/{cid}/reread/revert").raise_for_status().json()["state"] == "reverted"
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
    data = dict(cid=cid, cases=client.get("/api/cases").json(), before=before, after=after,
                reverted=reverted, edited=edited)
    program = harness[:harness.index("const data = (ids")] + "const wire = " + json.dumps(data) + ";\n" + driver
    result = subprocess.run(["node", "--input-type=module"], cwd=here, input=program, capture_output=True,
                            encoding="utf-8", timeout=25)
    assert result.returncode == 0, result.stdout + result.stderr
