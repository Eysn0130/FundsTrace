"""What the user makes on a canvas is kept with the case without a named save (static/canvas-drafts.js)."""
import json
import subprocess
import uuid
from pathlib import Path

WORK = {"annotations": [{"id": "n1", "account": "SYN-A", "text": "SYN 标注"}], "groups": [{"id": "g", "name": "SYN 组", "members": ["SYN-A"]}]}
DRAFT = {"layout": "auto", "direction": "TB", "positions": {"SYN-A": [1.5, 2]}, "lines": {}, "work": WORK}


def _keep(client, case, draft=DRAFT, canvas=0, known=()):
    revision = uuid.uuid4().hex
    answer = client.post("/api/canvases/draft", json={"case_id": case, "canvas_id": canvas, "draft": draft, "revision": revision, "known": list(known)})
    return answer.status_code, revision


def _kept(client, case, canvas=0):
    path, query = (f"/api/canvases/{canvas}", {"case_id": case}) if canvas else ("/api/graph", {"case_id": case, "canvas_id": 0})
    return client.get(path, params=query).raise_for_status().json().get("canvas_draft") or {}


def _named(client, case, name="SYN", **values):
    return client.post("/api/canvases/save", json={"case_id": case, "name": name, "snapshot": {"nodes": [], "edges": []}, **values})


def test_the_page_writes_the_work_and_takes_it_over_on_opening():
    harness = Path(__file__).with_name("canvas_drafts_harness.mjs")
    result = subprocess.run(["node", str(harness)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_draft_belongs_to_one_canvas_of_one_case_and_goes_with_it(client, database, make_case):
    case, other = make_case("SYN one"), make_case("SYN two")
    assert _kept(client, case) == {}
    status, revision = _keep(client, case)
    assert status == 200 and _kept(client, case) == {"draft": DRAFT, "revision": revision} and _kept(client, other) == {}
    named, foreign = (_named(client, owner).json()["canvas_id"] for owner in (case, other))
    assert _kept(client, case, named) == {}
    # A canvas of another case, a missing one, a missing case, an outsized or an impossible text: refused.
    assert [_keep(client, *target)[0] for target in ((case, DRAFT, foreign), (case, DRAFT, 999999), (999999,))] == [404] * 3
    assert _keep(client, case, {"work": "9" * (4 * 1024 ** 2 + 1)}, known=[revision])[0] == 413
    assert client.post("/api/canvases/draft", headers={"Content-Type": "application/json"},
                       content=f'{{"case_id":{case},"revision":"{"a" * 32}","draft":{{"x":NaN}}}}').status_code == 422
    assert _kept(client, case)["revision"] == revision
    assert _keep(client, case, canvas=named)[0] == 200 and _kept(client, case, named)["draft"] == DRAFT
    assert client.delete(f"/api/canvases/{named}", params={"case_id": case}).status_code == 200
    assert [row["canvas_id"] for row in database.q_raw("select canvas_id from canvas_drafts")] == [0]
    assert client.delete(f"/api/cases/{case}").status_code == 200
    assert database.q_raw("select count(*) n from canvas_drafts")[0]["n"] == 0


def test_a_page_that_has_not_seen_the_newest_writes_nothing(client, make_case):
    case = make_case()
    _, first = _keep(client, case)
    later = {"work": {"annotations": []}}
    _, second = _keep(client, case, later, known=[first])
    for known in ([], [first]):
        refused = client.post("/api/canvases/draft", json={"case_id": case, "draft": DRAFT, "revision": "b" * 32, "known": known})
        assert refused.status_code == 409 and refused.headers["X-FundsTrace-Canvas-Error"] == "draft"
    assert _kept(client, case) == {"draft": later, "revision": second}
    # A write that overtook an earlier one of the same page is not undone by it: the earlier one does not know it.
    assert _keep(client, case, known=[first, second])[0] == 200


def test_a_named_save_takes_the_place_of_the_draft(client, make_case):
    case = make_case()
    canvas = _named(client, case).json()["canvas_id"]
    _, mine = _keep(client, case, canvas=canvas)
    stale = _named(client, case, canvas_id=canvas, draft_known=[], draft_revision="c" * 32)
    assert stale.status_code == 409 and stale.headers["X-FundsTrace-Canvas-Error"] == "draft"
    assert _kept(client, case, canvas)["draft"] == DRAFT
    assert _named(client, case, canvas_id=canvas, draft_known=[mine], draft_revision="d" * 32).status_code == 200
    assert _kept(client, case, canvas) == {"draft": None, "revision": "d" * 32}
    # A window that opened the canvas before that save writes nothing over it, and the page that made it goes on.
    assert _keep(client, case, canvas=canvas, known=[mine])[0] == 409
    assert _keep(client, case, canvas=canvas, known=["d" * 32])[0] == 200


def test_drafts_are_there_after_a_restart_and_in_the_package(client, database, make_case):
    from test_ordinary_role_headers import cold_reopen

    case = make_case()
    for name in ("SYN 甲", "SYN 乙"):
        canvas = _named(client, case, name).json()["canvas_id"]
    _keep(client, case), _keep(client, case, {"work": {"groups": WORK["groups"]}}, canvas=canvas)
    cold_reopen(database)
    assert _kept(client, case)["draft"] == DRAFT
    package = client.get(f"/api/cases/{case}/export").content
    restored = client.post("/api/cases/import", files={"file": ("SYN.fundcase", package)}).raise_for_status().json()["case_id"]
    assert _kept(client, restored)["draft"] == DRAFT
    copies = {row["name"]: _kept(client, restored, row["id"]).get("draft") for row in client.get("/api/canvases", params={"case_id": restored}).json()}
    assert copies == {"SYN 甲": None, "SYN 乙": {"work": {"groups": WORK["groups"]}}}
    assert _kept(client, restored)["revision"] != _kept(client, case)["revision"]


def test_the_arrangement_of_an_earlier_version_is_taken_over(client, database, make_case):
    from test_ordinary_role_headers import cold_reopen

    case = make_case()
    with database.transaction() as connection:
        connection.execute("create table default_canvas_layouts (case_id integer primary key, layout varchar, updated_at timestamp default current_timestamp)")
        connection.execute("insert into default_canvas_layouts(case_id,layout) values (?,?)", [case, json.dumps({"positions": {"SYN-A": [1, 2]}})])
    cold_reopen(database)
    kept = _kept(client, case)
    assert kept["draft"] == {"positions": {"SYN-A": [1, 2]}}
    assert _keep(client, case, known=[kept["revision"]])[0] == 200
    cold_reopen(database)
    assert _kept(client, case)["draft"] == DRAFT


def test_a_reread_and_its_revert_leave_the_drafts_alone(client, database):
    from app.services import upgrade_reread

    assert "canvas_drafts" not in upgrade_reread._case_tables()
