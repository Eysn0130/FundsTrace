"""The default canvas opens again as it was left (static/default-canvas-layout.js)."""
import subprocess
from pathlib import Path

LAYOUT = {"layout": "auto", "direction": "TB", "positions": {"SYN-A": [1.5, 2]}, "lines": {}}


def _keep(client, case, layout=LAYOUT):
    return client.post("/api/canvases/default-layout", json={"case_id": case, "layout": layout}).status_code


def _kept(client, case, canvas=0):
    return client.get("/api/graph", params={"case_id": case, "canvas_id": canvas}).raise_for_status().json().get("default_layout")


def test_the_page_writes_the_arrangement_and_takes_it_over_on_opening():
    harness = Path(__file__).with_name("default_canvas_layout_harness.mjs")
    result = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_arrangement_belongs_to_one_case_and_its_default_canvas_and_goes_with_the_case(client, database, make_case):
    case, other = make_case("SYN one"), make_case("SYN two")
    assert _kept(client, case) is None
    assert _keep(client, case, {**LAYOUT, "direction": "LR"}) == _keep(client, case) == 200
    assert _kept(client, case) == LAYOUT and _kept(client, other) is None
    named = client.post("/api/canvases/save", json={"case_id": case, "name": "SYN", "snapshot": {"nodes": [], "edges": []}}).json()
    assert _kept(client, case, named["canvas_id"]) is None
    # It is no canvas of the list, and a missing case or an outsized text is refused.
    assert [row["id"] for row in client.get("/api/canvases", params={"case_id": case}).json()] == [named["canvas_id"]]
    assert _keep(client, 999999) == 404 and _keep(client, case, {"positions": "9" * (4 * 1024 ** 2 + 1)}) == 413
    assert client.post("/api/canvases/default-layout", headers={"Content-Type": "application/json"},
                       content=f'{{"case_id":{case},"layout":{{"x":NaN}}}}').status_code == 422
    assert _kept(client, case) == LAYOUT
    assert _keep(client, case, {}) == 200 and _kept(client, case) is None and _keep(client, case) == 200
    assert client.delete(f"/api/cases/{case}").status_code == 200
    assert database.q_raw("select count(*) n from default_canvas_layouts")[0]["n"] == 0


def test_the_arrangement_is_there_after_a_restart(client, database, make_case):
    from test_ordinary_role_headers import cold_reopen

    case = make_case()
    assert _keep(client, case) == 200
    cold_reopen(database)
    assert _kept(client, case) == LAYOUT


def test_a_reread_and_its_revert_leave_the_arrangement_alone(client, database):
    from app.services import upgrade_reread

    assert "default_canvas_layouts" not in upgrade_reread._case_tables()
