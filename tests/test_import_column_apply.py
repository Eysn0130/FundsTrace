"""Using late 2+1 suggestions on an imported source: one click reads it again
with the confirmed columns, replacing the registration. Synthetic originals only."""
import threading
import time

from app import db
from app.services.decisions import import_queue
from test_automatic_table_import import preview
from test_decisions_import_queue import DIRECTION, by_field, models  # noqa: F401
from test_folder_evidence import complete
from test_import_column_decision import OPEN_DIRECTION


def imported_with_a_late_answer(client, case, rule):
    gate = threading.Event()
    answer = by_field({DIRECTION: ("C3", 0.9)})

    def late(role, text):
        gate.wait(10)
        return answer(role, text)

    rule["answer"] = late
    view = preview(client, case, OPEN_DIRECTION)
    url = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    params = {"revision": view["ready_evidence"]["revision"]}
    for _ in range(1000):
        if client.get(url, params=params).raise_for_status().json()["pending"] == 3:
            break
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 0
    gate.set()
    assert import_queue.settle(client.app, 10)
    after = client.get(url, params=params).raise_for_status().json()
    [decision] = after["decisions"]
    assert (decision["field"], decision["status"]) == ("direction", "suggested")
    return view, decision


def apply(client, case, view, *choices):
    return client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions/apply",
                       json={"column_decisions": list(choices)})


def finished(client, case, import_id, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/v1/cases/{case}/imports/{import_id}").raise_for_status().json()
        if job["stage"] in {"done", "error"}:
            return job
        time.sleep(.01)
    raise AssertionError("synthetic task timed out")


def active_sources(case):
    return [row["source_id"] for row in db.q_raw(
        "select source_id from import_source_operations where case_id=? and active order by source_id", [case])]


def test_one_click_reads_the_source_again_with_the_confirmed_column(client, make_case, models):
    case = make_case()
    view, decision = imported_with_a_late_answer(client, case, models[1])
    assert active_sources(case) == [view["import_id"]]
    result = apply(client, case, view, {"receipt_id": decision["position"], "confirmed_by_user": True})
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["committed"] is True and body["changed"] == []
    job = finished(client, case, body["import_id"])
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    # The new reading replaced the old registration in the import's own write.
    assert active_sources(case) == [body["import_id"]]
    [used] = job["result"]["model_mapping"]
    assert (used["field"], used["column"], used["basis"], used["model_suggested"]) == (
        "direction", 3, "manual_override", True)
    flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert len(flows) == 3
    # The replaced source takes and shows no more late answers.
    gone = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions",
                      params={"revision": view["ready_evidence"]["revision"]})
    assert gone.status_code == 409


def test_an_unconfirmed_or_unknown_suggestion_changes_nothing(client, make_case, models):
    case = make_case()
    view, decision = imported_with_a_late_answer(client, case, models[1])
    sessions = db.q_raw("select count(*) n from import_sessions where case_id=?", [case])[0]["n"]
    refused = apply(client, case, view, {"receipt_id": decision["position"]})
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_unproven"
    stale = apply(client, case, view, {"receipt_id": "0" * 12 + ":0:1:direction", "confirmed_by_user": True})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "column_apply_stale"
    # Nothing written, no session left behind.
    assert active_sources(case) == [view["import_id"]]
    assert db.q_raw("select count(*) n from import_sessions where case_id=?", [case])[0]["n"] == sessions


def test_a_withdrawn_source_cannot_take_late_suggestions(client, make_case, models):
    case = make_case()
    view, decision = imported_with_a_late_answer(client, case, models[1])
    batch = db.q_raw("select batch_id from import_source_operations where case_id=? and source_id=? and active",
                     [case, view["import_id"]])[0]["batch_id"]
    client.delete(f"/api/v1/cases/{case}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": str(batch)}).raise_for_status()
    refused = apply(client, case, view, {"receipt_id": decision["position"], "confirmed_by_user": True})
    assert refused.status_code == 404 and refused.json()["error"]["code"] == "column_apply_source_missing"
