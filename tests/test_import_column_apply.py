"""Using late 2+1 suggestions on an imported source: one click reads it again
with the confirmed columns, replacing the registration. Synthetic originals only."""
import json
import threading
import time

import pytest

from app import db
from app.services.decisions import import_queue
from test_automatic_table_import import preview
from test_decisions_import_queue import COUNTER_ACCOUNT, DIRECTION, by_field, models, staged, historical_identity_questions  # noqa: F401
from test_folder_evidence import complete
from test_import_column_decision import OPEN_ACCOUNTS, OPEN_DIRECTION, repreview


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
        if client.get(url, params=params).raise_for_status().json()["pending"] == 1:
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


def finished(client, case, import_id, timeout=60):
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


def test_lease_host_first_previews_a_replacement_then_commits_its_own_id(client, make_case, models):
    case = make_case()
    view, decision = imported_with_a_late_answer(client, case, models[1])
    old = view["import_id"]
    [reopened] = client.get(f"/api/v1/cases/{case}/imports", params={"import_id": old}).json()["items"]
    revision = reopened["request"]["ready_revision"]
    assert revision == view["ready_evidence"]["revision"]
    reread = client.get(f"/api/v1/cases/{case}/imports/{old}/column-decisions", params={"revision": revision})
    assert reread.raise_for_status().json()["decisions"] == [decision]
    url = f"/api/v1/cases/{case}/imports/{old}/column-decisions/apply"
    payload = {"column_decisions": [{"receipt_id": decision["position"], "confirmed_by_user": True}],
               "preview_only": True, "ready_revision": view["ready_evidence"]["revision"]}
    before = sessions(case)
    stale = client.post(url, json={**payload, "ready_revision": "0" * 32})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "ready_evidence_stale"
    assert sessions(case) == before
    body = client.post(url, json=payload).raise_for_status().json()
    assert body["committed"] is False and body["changed"] == []
    assert body["import_id"] == body["preview"]["import_id"] != old
    assert active_sources(case) == [old]
    [ready] = client.get(f"/api/v1/cases/{case}/imports", params={"import_id": body["import_id"]}).json()["items"]
    assert ready["stage"] == "ready" and ready["attempt"] == 0
    assert ready["replaces_source_id"] == old
    assert ready["request"]["ready_revision"] == body["preview"]["ready_evidence"]["revision"]
    refreshed = repreview(client, case, body["preview"]).raise_for_status().json()
    assert refreshed["ready_evidence"]["revision"] != ready["request"]["ready_revision"]
    assert repreview(client, case, body["preview"]).status_code == 409
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0
    job = complete(client, case, refreshed, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    assert active_sources(case) == [body["import_id"]]


def test_an_unconfirmed_or_unknown_suggestion_changes_nothing(client, make_case, models):
    case = make_case()
    view, decision = imported_with_a_late_answer(client, case, models[1])
    sessions = db.q_raw("select count(*) n from import_sessions where case_id=?", [case])[0]["n"]
    refused = apply(client, case, view, {"receipt_id": decision["position"]})
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_unproven"
    stale = apply(client, case, view, {"receipt_id": "0" * 12 + ":0:1:direction", "confirmed_by_user": True})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "column_apply_stale"
    assert refused.json()["error"]["message"] == "这项映射尚未核证，请在映射格确认后使用"
    assert stale.json()["error"]["message"] == "部分映射建议已失效，请刷新后再确认"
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


# Exercise the suggestion while 业务附言 is still open, before structure reading v28.
@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("version", [f"import-column-use-v{v}" for v in range(3, 13)])
@pytest.mark.parametrize("restored", [False, True])
def test_previous_summary_requires_current_physical_evidence_and_a_separate_commit(
        client, make_case, models, tmp_path, database, version, restored):
    from test_cross_source_support import cold_reopen
    from test_import_open_fields import _ledger

    case = make_case()
    models[1]["answer"] = lambda *_: ("summary", .97)
    original = _ledger("业务附言", ["SYN memo one", "SYN memo two"])
    view = preview(client, case, original)
    assert import_queue.settle(client.app, 15)
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    source = view["import_id"]
    path = tmp_path / "data" / "uploads" / (source + ".csv")
    assert path.read_bytes() == original
    revision = view["ready_evidence"]["revision"]
    api = f"/api/v1/cases/{case}"
    url = f"{api}/imports/{source}/column-decisions"
    [row] = db.q_raw("select position,decision_json from import_column_decisions where import_id=?", [source])
    # Fixture for the old manual-suggestion envelope, without any proof.
    prior = json.loads(row["decision_json"])
    assert prior["field"] == "summary" and prior["proof"] == {"kind": "none"}
    prior["gate"]["material_version"] = version

    def install(item):
        db.x("update import_column_decisions set decision_json=? where import_id=?", [json.dumps(item), source])

    def status():
        [item] = client.get(url, params={"revision": revision}).raise_for_status().json()["decisions"]
        assert item["gate"]["material_version"] == version
        return item["status"]

    choice = {"receipt_id": row["position"], "confirmed_by_user": True}
    payload = {"ready_revision": revision, "column_decisions": [choice], "preview_only": True}
    for change in ({"column": 6}, {"heading_sha256": "f" * 64}, {"header_sha256": "e" * 64},
                   {"scope": {**prior["scope"], "preview_revision": "a" * 32}},
                   {"scope": {**prior["scope"], "region_last_row": 2}}):
        install({**prior, **change})
        assert status() == "superseded"
        assert client.post(url + "/apply", json=payload).status_code == 409
    install(prior)
    if restored:
        path.write_bytes(original.replace(b"memo", b"note"))
        assert status() == "superseded"
        assert client.post(url + "/apply", json=payload).status_code == 409
        path.write_bytes(original)
        cold_reopen(database)
        assert status() == "suggested"
        assert client.get(url, params={"revision": revision}).raise_for_status().json()["read_only"]
        for selected in (choice, {"receipt_id": row["position"]}):
            refused = client.post(url + "/apply", json={**payload, "column_decisions": [selected]})
            assert refused.status_code == 409 and refused.json()["error"]["code"] == "ready_evidence_unavailable"
        assert sessions(case) == 1 and active_sources(case) == [source]
        assert client.get(api + "/flows").json()["total"] == 2
        fresh = client.post(url + "/apply", json={"ready_revision": revision, "manual_review": True,
                                                  "preview_only": True}).raise_for_status().json()
        assert not fresh["committed"] and fresh["preview"]["ready_evidence"]["revision"] != revision
        assert active_sources(case) == [source]
        return
    # Only a continuously valid source can still use the prior suggestion.
    assert status() == "suggested"
    assert client.post(url + "/apply", json={**payload, "ready_revision": "0" * 32}).status_code == 409
    if version == "import-column-use-v3":
        assert apply(client, case, view, choice).status_code == 409
    refused = client.post(url + "/apply", json={**payload, "column_decisions": [{"receipt_id": row["position"]}]})
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "column_decision_unproven"
    assert sessions(case) == 1
    # v3 forces preview even when not requested. Ask for the same preview on v4.
    request = {**payload, "preview_only": version == "import-column-use-v4"}
    replacement = client.post(url + "/apply", json=request).raise_for_status().json()
    assert not replacement["committed"] and replacement["preview"]["mapping"]["summary"] == "业务附言"
    assert active_sources(case) == [source] and client.get(api + "/flows").json()["total"] == 2
    [frozen] = staged(client, case, replacement["preview"]).raise_for_status().json()["decisions"]
    assert frozen["status"] == "frozen" and frozen["gate"]["material_version"] == version
    result = complete(client, case, replacement["preview"], ready=True)
    assert result["stage"] == "done" and result["result"]["ok"] == 2
    assert [d["basis"] for d in result["result"]["model_mapping"]] == ["manual_override"]
    cold_reopen(database)
    assert active_sources(case) == [replacement["import_id"]]
    assert sorted(r["summary"] for r in client.get(api + "/flows").json()["items"]) == ["SYN memo one", "SYN memo two"]
    assert client.post(url + "/apply", json=payload).status_code == 404
    client.delete(f"{api}/sources/{replacement['import_id']}/operation",
                  params={"expected_batch_id": result["result"]["batch_id"]}).raise_for_status()
    assert not active_sources(case) and client.get(api + "/flows").json()["total"] == 0


def sessions(case):
    return db.q_raw("select count(*) n from import_sessions where case_id=?", [case])[0]["n"]


def test_a_column_confirmed_in_the_import_is_kept_and_a_late_one_added(client, make_case, models, historical_identity_questions):
    case = make_case()
    models[1]["answer"] = by_field({DIRECTION: ("C3", 0.9), COUNTER_ACCOUNT: ("C5", 0.9)})
    view = preview(client, case, OPEN_ACCOUNTS)
    assert import_queue.settle(client.app, 10)
    found = {item["field"]: item for item in staged(client, case, view).json()["decisions"]}
    confirmed = repreview(client, case, view, column_decisions=[
        {"receipt_id": found["direction"]["position"], "confirmed_by_user": True}]).raise_for_status().json()
    # The counterparty account is asked again on the confirmed preview and answered.
    assert import_queue.settle(client.app, 10)
    late = [item for item in staged(client, case, confirmed).json()["decisions"]
            if item["field"] == "counter_account" and item["status"] == "suggested"]
    assert late, "the original must leave the counterparty column to the models"
    job = complete(client, case, confirmed, ready=True)
    assert job["stage"] == "done"
    result = apply(client, case, confirmed, {"receipt_id": late[0]["position"], "confirmed_by_user": True})
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["committed"] is True
    done = finished(client, case, body["import_id"])
    assert done["stage"] == "done"
    assert sorted((item["field"], item["basis"]) for item in done["result"]["model_mapping"]) == [
        ("counter_account", "manual_override"), ("direction", "manual_override")]


def test_a_user_decision_the_entry_cannot_replay_or_a_running_replacement_refuses(client, make_case, models):
    case = make_case()
    view, decision = imported_with_a_late_answer(client, case, models[1])
    before = sessions(case)
    row = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]
    request = json.loads(row["request_json"])
    db.x("update import_sessions set request_json=? where import_id=?",
         [json.dumps({**request, "_source_column_edits_v1": [{"column": 2, "use": "keep"}]}), view["import_id"]])
    refused = apply(client, case, view, {"receipt_id": decision["position"], "confirmed_by_user": True})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "column_apply_needs_review"
    assert sessions(case) == before and active_sources(case) == [view["import_id"]]
    db.x("update import_sessions set request_json=? where import_id=?", [row["request_json"], view["import_id"]])
    # A replacement of this source already running: a second click starts nothing.
    db.x("""insert into import_sessions(import_id,case_id,surface,filename,suffix,sha256,size_bytes,mode,mapping_json,
              columns_json,request_json,stage,created_at,updated_at,expires_at,source_state)
            select ?,case_id,surface,filename,suffix,sha256,size_bytes,mode,mapping_json,columns_json,?,'parsing',
              created_at,updated_at,expires_at,source_state from import_sessions where import_id=?""",
         ["f" * 32, json.dumps({"_reread_replaces": view["import_id"]}), view["import_id"]])
    busy = apply(client, case, view, {"receipt_id": decision["position"], "confirmed_by_user": True})
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "column_apply_in_progress"
    db.x("delete from import_sessions where import_id=?", ["f" * 32])


def test_other_rows_than_the_import_wait_for_the_user(client, make_case, models):
    case = make_case()
    view, decision = imported_with_a_late_answer(client, case, models[1])
    row = db.q_raw("select result_json from import_sessions where import_id=?", [view["import_id"]])[0]
    result = json.loads(row["result_json"])
    result["table_summary"]["accepted"] = 99
    db.x("update import_sessions set result_json=? where import_id=?", [json.dumps(result), view["import_id"]])
    body = apply(client, case, view, {"receipt_id": decision["position"], "confirmed_by_user": True}).raise_for_status().json()
    assert body["committed"] is False and body["changed"] == ["rows_changed"]
    assert body["preview"]["automatic"] is False
    assert active_sources(case) == [view["import_id"]]


def test_the_import_s_own_accounts_carry_over(client, make_case, models):
    case = make_case()
    view, decision = imported_with_a_late_answer(client, case, models[1])
    row = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]
    request = json.loads(row["request_json"])
    db.x("update import_sessions set request_json=? where import_id=?",
         [json.dumps({**request, "self_accounts": ["SYN-A"], "mark_accounts": ["SYN-A"]}), view["import_id"]])
    body = apply(client, case, view, {"receipt_id": decision["position"], "confirmed_by_user": True}).raise_for_status().json()
    finished(client, case, body["import_id"])
    stored = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                 [body["import_id"]])[0]["request_json"])
    assert (stored["self_accounts"], stored["mark_accounts"]) == (["SYN-A"], ["SYN-A"])


def test_another_case_cannot_apply(client, make_case, models):
    case = make_case()
    view, decision = imported_with_a_late_answer(client, case, models[1])
    other = make_case("Synthetic other")
    refused = client.post(f"/api/v1/cases/{other}/imports/{view['import_id']}/column-decisions/apply",
                          json={"column_decisions": [{"receipt_id": decision["position"], "confirmed_by_user": True}]})
    assert refused.status_code == 404


def test_user_rechecks_a_completed_query_without_fabricating_a_model_suggestion(client, make_case, database):
    from test_ordinary_role_headers import _commit, _query_ledger, lines
    from test_cross_source_support import cold_reopen

    cid = make_case("SYN manual account review")
    head, rows = _query_ledger("姓名(查询条件)")
    view = preview(client, cid, lines(head, *rows))
    assert view["automatic"] and _commit(client, cid, view)["result"]["ok"] == 2
    old = view["import_id"]
    base = f"/api/v1/cases/{cid}"
    url = f"{base}/imports/{old}/column-decisions/apply"
    body = {"manual_review": True, "preview_only": True, "ready_revision": view["ready_evidence"]["revision"]}
    before = sessions(cid)
    assert client.post(url, json={**body, "preview_only": False}).status_code == 422
    assert client.post(url, json={**body, "column_decisions": []}).status_code == 422
    assert client.post(url, json={**body, "ready_revision": "0"*32}).status_code == 409
    assert sessions(cid) == before
    reply = client.post(url, json=body).raise_for_status().json()
    fresh = reply["preview"]
    assert not reply["committed"] and not fresh["automatic"]
    assert fresh["import_id"] != old and active_sources(cid) == [old]
    assert "self_name" not in fresh["mapping"]
    path = f"{base}/imports/{fresh['import_id']}/preview"
    edit = {"mode": "B", "mapping": {**fresh["mapping"], "self_name": head[0]},
            "ready_revision": fresh["ready_evidence"]["revision"]}
    changed = client.post(path, json=edit).raise_for_status().json()
    assert active_sources(cid) == [old]
    assert client.post(path, json=edit).status_code == 409
    result = _commit(client, cid, changed)["result"]
    assert result["ok"] == 2 and not result.get("model_mapping")
    cold_reopen(database)
    assert active_sources(cid) == [fresh["import_id"]]
    facts = client.get(f"{base}/flows?granularity=observations").json()["items"]
    assert sorted((r["amount"], r["payer_name"], r["payee_name"]) for r in facts) == [
        ("10.01", "合成甲", "合成乙"), ("17.39", "合成乙", "合成甲")]
    assert client.post(url, json=body).status_code == 404


def test_commit_before_question_planning_preserves_only_the_frozen_preview(client, make_case, models, monkeypatch):
    seen, rule = models
    rule["answer"] = by_field({DIRECTION: ("C3", .97)})
    started, proceed = threading.Event(), threading.Event()
    plan = import_queue.plan

    def delayed(*args, **kwargs):
        started.set()
        assert proceed.wait(20)
        return plan(*args, **kwargs)

    monkeypatch.setattr(import_queue, "plan", delayed)
    case = make_case()
    view = preview(client, case, OPEN_DIRECTION)
    try:
        assert started.wait(5)
        # 对方 writes no digit anywhere, so its cells are names by rule and the name is no question any more.
        assert view["mapping"]["counter_name"] == "对方" and view["column_questions"] == 2
        assert complete(client, case, view, ready=True)["stage"] == "done"
        early = staged(client, case, view).raise_for_status().json()
        assert not early["planned"] and not early["questions"] and not early["decisions"]
    finally:
        proceed.set()
    assert import_queue.settle(client.app, 20)
    progress = staged(client, case, view).raise_for_status().json()
    assert progress["planned"] and progress["pending"] == 0
    assert len(progress["questions"]) == 2 and len(seen) == 2
    [answer] = progress["decisions"]
    assert answer["column"] == 3 and answer["status"] == "suggested"
    assert answer["admission"] == "confirm_required"


def test_a_late_account_shape_is_proved_only_for_the_active_committed_revision(client, make_case, models, historical_identity_questions):
    from app.services.decisions import evidence_import

    started, release = threading.Event(), threading.Event()
    answer = by_field({COUNTER_ACCOUNT: ("C5", .99)})

    def late(role, text):
        started.set()
        assert release.wait(20)
        return answer(role, text)

    models[1]["answer"] = late
    case = make_case()
    view = preview(client, case, OPEN_ACCOUNTS)
    try:
        assert started.wait(5)
        job = complete(client, case, view, ready=True)
        assert job["stage"] == "done"
    finally:
        release.set()
    assert import_queue.settle(client.app, 20)
    [row] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (row["column"], row["field"], row["admission"]) == (5, "counter_account", "confirm_required")
    from app.services import imports
    source = imports._path(view["import_id"], ".csv")
    raw = source.read_bytes()
    source.write_bytes(raw[:-2] + b"X!")
    stale = staged(client, case, view).raise_for_status().json()
    assert not stale["questions"] and [x["status"] for x in stale["decisions"]] == ["superseded"]
    assert stale["source_issue"] == "source_changed"
    source.write_bytes(raw)
    binding = import_queue._region_binding(case, view["import_id"], row["scope"])
    with pytest.raises(evidence_import.Unavailable, match="stale"):
        evidence_import._read(binding)
    assert import_queue._whole_column(case, view["import_id"], row["scope"], 5)
    client.delete(f"/api/v1/cases/{case}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert import_queue._whole_column(case, view["import_id"], row["scope"], 5) is None


@pytest.mark.parametrize("entry", ["ready", "done"])
@pytest.mark.parametrize("version", [f"import-column-use-v{v}" for v in range(3, 13)])
def test_prior_identity_suggestion_cannot_be_confirmed_or_replace_a_source(
        client, make_case, models, database, monkeypatch, entry, version):
    from app.services.decisions import import_columns
    from test_cross_source_support import cold_reopen
    from test_import_open_fields import _ledger

    case = make_case()
    models[1]["answer"] = lambda *_: ("summary", .97)
    heading = "收款人全称备注"
    # Generate an old manual proposal with the earlier identity policy.
    # The current rules must recheck it at both confirmation entries.
    private = import_queue._private_identity
    with monkeypatch.context() as prior:
        prior.setattr(import_columns, "COLUMN_VERSION", version)
        prior.setattr(import_queue, "_private_identity",
                      lambda label, roles=(): label != heading and private(label, roles))
        view = preview(client, case, _ledger(heading, ["SYN one", "SYN two"]))
        assert import_queue.settle(client.app, 15)
        [item] = staged(client, case, view).raise_for_status().json()["decisions"]
        assert item["gate"]["material_version"] == version
        assert item["field"] == "summary" and item["status"] == "suggested"
    choice = {"receipt_id": item["position"], "confirmed_by_user": True}
    source = view["import_id"]
    revision = view["ready_evidence"]["revision"]
    url = f"/api/v1/cases/{case}/imports/{source}/column-decisions"
    if entry == "ready":
        [before] = staged(client, case, view).raise_for_status().json()["decisions"]
        refused = repreview(client, case, view, column_decisions=[choice])
        assert (before["status"], refused.status_code) == ("superseded", 422)
        return
    assert complete(client, case, view, ready=True)["result"]["ok"] == 2
    cold_reopen(database)
    [old] = client.get(url, params={"revision": revision}).raise_for_status().json()["decisions"]
    late = client.post(url + "/apply", json={"ready_revision": revision, "preview_only": True,
                                            "column_decisions": [choice]})
    assert (old["status"], late.status_code) == ("superseded", 409)
    assert active_sources(case) == [source] and sessions(case) == 1
    manual = client.post(url + "/apply", json={"manual_review": True, "preview_only": True,
                                              "ready_revision": revision}).raise_for_status().json()
    assert not manual["committed"] and active_sources(case) == [source]


@pytest.mark.parametrize("heading", ["汇款人全称", "收款人（单位）全称", "Beneficiary Name",
                                     "收款人（单位或个人）全称", "Name of Beneficiary",
                                     pytest.param("收款人（单位或个人 不含产品）法定全称", id="holder-spaced"),
                                     pytest.param("收款人（单位或个人不涉及产品）法定全称", id="holder-exclusion-joined")])
def test_old_direction_hint_cannot_assign_a_now_private_name_column(client, make_case, models, monkeypatch, heading):
    from test_decisions_import_queue import NO_DIRECTION

    case = make_case()
    models[1]["answer"] = lambda *_: ("direction", .97)
    private = import_queue._private_identity
    with monkeypatch.context() as prior:
        prior.setattr(import_queue, "_private_identity",
                      lambda label, roles=(): label != heading and private(label, roles))
        view = preview(client, case, NO_DIRECTION.replace("标记".encode(), heading.encode()))
        assert import_queue.settle(client.app, 15)
        [item] = staged(client, case, view).raise_for_status().json()["decisions"]
        assert item["field"] == "direction" and item["status"] == "suggested"
    choice = {"receipt_id": item["position"], "confirmed_by_user": True}
    [old] = staged(client, case, view).raise_for_status().json()["decisions"]
    refused = repreview(client, case, view, column_decisions=[choice])
    assert (old["status"], refused.status_code) == ("superseded", 422)
    assert not db.q_raw("select 1 from import_column_memory")


def test_committed_unresolved_cells_survive_another_plan_without_reopening_the_queue(
        client, database, make_case, models, monkeypatch):
    from test_cross_source_support import cold_reopen
    from test_decisions_import_queue import NO_DIRECTION

    case = make_case()
    view = preview(client, case, NO_DIRECTION)
    assert import_queue.settle(client.app, 10)
    result = complete(client, case, view, ready=True)["result"]
    assert result["ok"] == 0 and result["table_summary"]["unresolved"] == 4
    before = staged(client, case, view).raise_for_status().json()
    assert {(q["field"], q["state"]) for q in before["questions"]} == {
        ("C3", "undecided"), ("counter_account", "undecided")}
    # The rule reads 对方 as the name: SYN-B, SYN-C and SYN-D hold no digit and can be no account.
    assert view["mapping"]["counter_name"] == "对方"
    preview(client, case, OPEN_DIRECTION)
    assert import_queue.settle(client.app, 10)
    calls = len(models[0])
    base = f"/api/v1/cases/{case}/imports/{view['import_id']}/column-decisions"
    revision = view["ready_evidence"]["revision"]

    def check():
        response = client.get(base, params={"revision": revision}).raise_for_status().json()
        assert response["questions"] == before["questions"]
        assert response["planned"] and not response["pending"] and not response["decisions"]
        assert len(models[0]) == calls
        assert client.get(base, params={"revision": revision[:12] + "f" * 20}).status_code == 409
        assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0

    check()
    monkeypatch.setattr(import_queue, "_plans", {})
    monkeypatch.setattr(import_queue, "_skipped", {})
    cold_reopen(database)
    check()
    assert client.post(base, json={"revision": revision, "member_path": "table.csv",
                                   "header_row": 1, "field": "C3"}).status_code == 404
    assert len(models[0]) == calls
    client.delete(f"/api/v1/cases/{case}/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": result["batch_id"]}).raise_for_status()
    assert client.get(base, params={"revision": revision}).status_code == 409


@pytest.mark.parametrize("registered", [False, True], ids=["ready", "done"])
def test_cold_history_keeps_the_direction_offer_and_unserved_question_separate(
        client, database, make_case, models, monkeypatch, registered):
    from test_cross_source_support import cold_reopen

    case = make_case()
    models[1]["answer"] = by_field({DIRECTION: ("C3", .98)})
    first = preview(client, case, OPEN_DIRECTION, "offered.csv")
    assert import_queue.settle(client.app, 10)
    if registered:
        assert complete(client, case, first, ready=True)["result"]["ok"] == 0
    with monkeypatch.context() as stub:
        stub.setattr(import_queue.import_columns, "answer", lambda *a, **kw: "investigation_unserved")
        second = preview(client, case, OPEN_DIRECTION, "unserved.csv")
        assert import_queue.settle(client.app, 10)
        if registered:
            assert complete(client, case, second, ready=True)["result"]["ok"] == 0

    def receipts():
        return db.q_raw("select * from model_attempts where case_id=? order by position, binding_sha256", [case])

    original, calls = receipts(), len(models[0])
    monkeypatch.setattr(import_queue, "_plans", {})
    monkeypatch.setattr(import_queue, "_skipped", {})
    cold_reopen(database)
    for view in (first, second):
        reply = staged(client, case, view).raise_for_status().json()
        [question] = [cell for cell in reply["questions"] if cell.get("column") == 3]
        assert reply["pending"] == 0 and reply["planned"]
        assert reply["revision"] == view["ready_evidence"]["revision"]
        if view is first:
            [offer] = reply["decisions"]
            assert (offer["field"], offer["status"], offer["admission"]) == ("direction", "suggested", "confirm_required")
            assert question["state"] == "decided" and question["position"] == offer["position"]
        else:
            assert not reply["decisions"]
            assert (question["state"], question["reason"], question["reason_class"]) == (
                "undecided", "investigation_unserved", "unfinished")
    assert import_queue.settle(client.app, 10)
    assert receipts() == original and len(models[0]) == calls and not import_queue._plans
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0


def test_history_never_attaches_an_ambiguous_short_location_to_a_different_revision(
        client, make_case, models, monkeypatch):
    from app.services import import_ready_evidence

    case = make_case()
    first = preview(client, case, OPEN_DIRECTION)
    assert import_queue.settle(client.app, 10)
    assert complete(client, case, first, ready=True)["stage"] == "done"
    assert staged(client, case, first).json()["questions"]
    other = preview(client, case, OPEN_DIRECTION)
    assert import_queue.settle(client.app, 10)
    # Simulate legacy location codes sharing a prefix. No full revision has changed on the first source.
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                  [other["import_id"]])[0]["request_json"])
    request[import_ready_evidence._KEY]["revision"] = first["ready_evidence"]["revision"][:12] + "0" * 20
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), other["import_id"]])
    monkeypatch.setattr(import_queue, "_plans", {})
    monkeypatch.setattr(import_queue, "_skipped", {})
    reply = staged(client, case, first).raise_for_status().json()
    assert reply["planned"] and not reply["questions"] and not reply["pending"]


@pytest.mark.parametrize("committed", [False, True])
def test_cold_unanswered_location_does_not_outlive_the_original(
        client, database, make_case, models, monkeypatch, tmp_path, committed):
    from test_cross_source_support import cold_reopen

    case = make_case()
    with monkeypatch.context() as stub:
        stub.setattr(import_queue.import_columns, "answer", lambda *a, **kw: "investigation_unserved")
        view = preview(client, case, OPEN_DIRECTION)
        assert import_queue.settle(client.app, 15)
        if committed:
            assert complete(client, case, view, ready=True)["result"]["ok"] == 0
    monkeypatch.setattr(import_queue, "_plans", {})
    monkeypatch.setattr(import_queue, "_skipped", {})
    cold_reopen(database)
    file = tmp_path / "data" / "uploads" / (view["import_id"] + ".csv")
    raw = file.read_bytes()
    history = db.q_raw("select * from model_attempts where case_id=? order by position", [case])
    for damaged in (True, False):
        if damaged:
            file.write_bytes(raw[:-2] + b"X!")
            assert file.read_bytes() != raw and file.stat().st_size == len(raw)
        else:
            file.unlink()
        response = staged(client, case, view)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == ("source_changed" if damaged else "source_missing")
        file.write_bytes(raw)
        reply = staged(client, case, view).raise_for_status().json()
        assert any(q.get("column") == 3 and q["reason"] == "investigation_unserved" for q in reply["questions"])
    assert db.q_raw("select * from model_attempts where case_id=? order by position", [case]) == history


@pytest.mark.usefixtures("remark_headings_left_open")
def test_ready_cold_wider_second_header_keeps_its_own_question(client, database, make_case, models, monkeypatch):
    from test_cross_source_support import cold_reopen

    case = make_case()
    raw = ("交易日期,交易金额,借贷标志,本方账号,对方账号,对方户名\n"
           "2026-01-01,100.25,借,SYN-A,SYN-B,合成乙\n"
           "2026-01-02,100.25,借,SYN-A,SYN-B,合成乙\n"
           "交易日期,交易金额,借贷标志,本方账号,对方账号,对方户名,业务附言\n"
           "2026-01-03,100.25,借,SYN-A,SYN-B,合成乙,合成说明一\n"
           "2026-01-04,100.25,借,SYN-A,SYN-B,合成乙,合成说明二\n")
    view = preview(client, case, raw.encode())
    assert import_queue.settle(client.app, 15)
    before = staged(client, case, view).raise_for_status().json()
    assert any(q["header_row"] == 4 and q.get("column") == 7 and q["state"] == "undecided"
               for q in before["questions"])
    count = len(models[0])
    monkeypatch.setattr(import_queue, "_plans", {})
    monkeypatch.setattr(import_queue, "_skipped", {})
    cold_reopen(database)
    assert staged(client, case, view).raise_for_status().json() == before
    assert len(models[0]) == count


def test_withdrawn_original_invalidates_open_replacement(client, make_case, models):
    from test_ordinary_role_headers import _commit, _query_ledger, lines

    cid = make_case()
    head, rows = _query_ledger("姓名(查询条件)")
    view = preview(client, cid, lines(head, *rows))
    old = view["import_id"]
    result = _commit(client, cid, view)["result"]
    assert result["ok"] == 2
    base = f"/api/v1/cases/{cid}"
    fresh = client.post(f"{base}/imports/{old}/column-decisions/apply", json={
        "manual_review": True, "preview_only": True, "ready_revision": view["ready_evidence"]["revision"]
    }).raise_for_status().json()["preview"]
    assert import_queue.settle(client.app, 10)
    assert staged(client, cid, fresh).status_code == 200
    url = f"{base}/imports/{fresh['import_id']}"
    revision = fresh["ready_evidence"]["revision"]
    client.delete(f"{base}/sources/{old}/operation",
                  params={"expected_batch_id": result["batch_id"]}).raise_for_status()
    before = len(models[0])
    read = staged(client, cid, fresh)
    ask = client.post(url + "/column-decisions", json={
        "revision": revision, "member_path": "table.csv", "header_row": 1, "field": "C1"})
    changed = repreview(client, cid, fresh, mapping={**fresh["mapping"], "self_name": head[0]})
    assert import_queue.settle(client.app, 10)
    assert (read.status_code, ask.status_code, changed.status_code, len(models[0]) - before) == (409, 409, 409, 0)
    assert client.get(f"{base}/imports/{old}").json()["withdrawn"]
    assert not active_sources(cid) and client.get(base + "/flows").json()["total"] == 0


def test_withdrawal_revokes_the_original_retryable_cell_and_commit(client, make_case, models, monkeypatch):
    from app.services.decisions import import_columns
    case = make_case()
    old, _ = imported_with_a_late_answer(client, case, models[1])
    base = f"/api/v1/cases/{case}"
    original = f"{base}/imports/{old['import_id']}"
    batch = client.get(original).json()["result"]["batch_id"]

    def fail(*args, **kwargs):
        raise RuntimeError("synthetic column failure")

    with monkeypatch.context() as patch:
        patch.setattr(import_columns, "answer", fail)
        fresh = client.post(original + "/column-decisions/apply", json={
            "manual_review": True, "preview_only": True, "ready_revision": old["ready_evidence"]["revision"]
        }).raise_for_status().json()["preview"]
        assert import_queue.settle(client.app, 10)
    [cell] = [q for q in staged(client, case, fresh).json()["questions"] if q["field"] == "C3"]
    assert cell["state"] == "undecided" and cell["reason"] == "decision_error"
    untouched = preview(client, case, OPEN_DIRECTION, "independent.csv")
    assert import_queue.settle(client.app, 10)
    client.delete(f"{base}/sources/{old['import_id']}/operation", params={"expected_batch_id": batch}).raise_for_status()
    before = len(models[0])
    url = f"{base}/imports/{fresh['import_id']}"
    revision = fresh["ready_evidence"]["revision"]
    ask = client.post(url + "/column-decisions", json={"revision": revision, "member_path": cell["member_path"],
                                                        "header_row": cell["header_row"], "field": cell["field"]})
    assert ask.status_code == 409
    body = {"mode": fresh["mode"], "mapping": fresh["mapping"]}
    assert client.post(url + "/preview", json=body).status_code == 409
    assert client.post(url + "/commit", json={**body, "ready_revision": revision}).status_code == 409
    assert import_queue.settle(client.app, 10) and len(models[0]) == before
    assert staged(client, case, untouched).status_code == 200
    assert client.get(base + "/flows").json()["total"] == 0


@pytest.mark.usefixtures("remark_headings_left_open")
@pytest.mark.parametrize("width", [13, 14])
def test_repeated_header_marker_is_not_a_column_count(client, database, make_case, models, monkeypatch, width):
    from test_cross_source_support import cold_reopen

    case = make_case()
    filler = ["附加" + str(n) for n in range(width - 7)]
    header = ",".join(["交易日期", "交易金额", "借贷标志", "本方账号", "对方账号", "对方户名", *filler, "业务附言"])
    def line(i):
        return ",".join([f"2026-01-0{i}", "100.25", "借", "SYN-A", "SYN-B", "合成乙", *[""] * len(filler), "合成附言"])
    raw = "\n".join([header, line(1), line(2), header, line(3), line(4)]) + "\n"
    view = preview(client, case, raw.encode())
    assert import_queue.settle(client.app, 15)
    [doc] = view["table_summary"]["documents"]
    assert doc["region_columns"] == {"4": "same_as_first"}
    before = staged(client, case, view).raise_for_status().json()
    assert any(q["header_row"] == 4 and q.get("column") == width and q["state"] == "undecided"
               for q in before["questions"])
    monkeypatch.setattr(import_queue, "_plans", {})
    monkeypatch.setattr(import_queue, "_skipped", {})
    cold_reopen(database)
    for _ in range(2):
        assert staged(client, case, view).raise_for_status().json() == before
    assert not import_queue._plans


@pytest.mark.parametrize("target", ["original", "replacement"])
@pytest.mark.parametrize("fault", ["same_size", "missing", "before_write"])
def test_replacement_requires_both_actual_files(client, make_case, models, database, monkeypatch, target, fault):
    from app.services import import_column_decision

    case = make_case()
    old, _ = imported_with_a_late_answer(client, case, models[1])
    base = f"/api/v1/cases/{case}/imports"
    original = f"{base}/{old['import_id']}"
    fresh = client.post(original + "/column-decisions/apply", json={
        "manual_review": True, "preview_only": True, "ready_revision": old["ready_evidence"]["revision"]
    }).raise_for_status().json()["preview"]
    assert import_queue.settle(client.app, 10)
    [cell] = [q for q in staged(client, case, fresh).json()["questions"] if q["field"] == "C3"]
    files = [database.DATA_DIR / "uploads" / (v["import_id"] + ".csv") for v in (old, fresh)]
    if target == "replacement":
        files.reverse()
    path, other = files

    def change():
        if fault == "missing":
            path.unlink()
        else:
            copy = path.with_suffix(".new")
            copy.write_bytes(OPEN_DIRECTION.replace(b"SYN-D", b"SYN-X"))
            copy.replace(path)
        assert other.read_bytes() == OPEN_DIRECTION

    before = len(models[0])
    url = f"{base}/{fresh['import_id']}"
    revision = fresh["ready_evidence"]["revision"]
    body = {"mode": fresh["mode"], "mapping": fresh["mapping"], "ready_revision": revision}
    if fault == "before_write":
        check = import_column_decision.check_qualified

        def after_parse(*args):
            check(*args)
            change()

        monkeypatch.setattr(import_column_decision, "check_qualified", after_parse)
        client.post(url + "/commit", json=body).raise_for_status()
        result = finished(client, case, fresh["import_id"])
        assert result["stage"] == "error"
        assert path.read_bytes() != OPEN_DIRECTION
    else:
        change()
        read = staged(client, case, fresh)
        assert read.json()["error"]["code"] == ("source_missing" if fault == "missing" else "source_changed")
        ask = client.post(url + "/column-decisions", json={"revision": revision, "member_path": cell["member_path"],
                                                            "header_row": cell["header_row"], "field": cell["field"]})
        commit = client.post(url + "/commit", json=body)
        again = client.post(url + "/preview", json=body)
        assert (read.status_code, ask.status_code, commit.status_code, again.status_code) == (409, 409, 409, 409)
    assert import_queue.settle(client.app, 10) and len(models[0]) == before
    assert active_sources(case) == [old["import_id"]]
    assert client.get(original).raise_for_status().json()["result"]["source_id"] == old["import_id"]


@pytest.mark.parametrize("target", ["original", "replacement"])
@pytest.mark.parametrize("first", ["poll", "commit"])
def test_observed_change_retires_the_held_confirmation(client, make_case, database, models, monkeypatch, target, first):
    from test_cross_source_support import cold_reopen
    from test_import_column_decision import ready

    case = make_case()
    old, offer = ready(client, case, models[1])
    assert complete(client, case, old, ready=True)["result"]["ok"] == 0
    base = f"/api/v1/cases/{case}/imports"
    new = client.post(f"{base}/{old['import_id']}/column-decisions/apply", json={
        "column_decisions": [{"receipt_id": offer["position"], "confirmed_by_user": True}],
        "preview_only": True, "ready_revision": old["ready_evidence"]["revision"]
    }).raise_for_status().json()["preview"]
    assert import_queue.settle(client.app, 10)
    url = f"{base}/{new['import_id']}"
    body = {"mode": new["mode"], "mapping": new["mapping"], "ready_revision": new["ready_evidence"]["revision"]}
    held = client.build_request("POST", url + "/commit", json=body)
    file = database.DATA_DIR / "uploads" / ((old if target == "original" else new)["import_id"] + ".csv")
    copy = file.with_suffix(".new")
    copy.write_bytes(OPEN_DIRECTION.replace(b"SYN-D", b"SYN-X"))
    copy.replace(file)
    conflict = staged(client, case, new) if first == "poll" else client.post(url + "/commit", json=body)
    assert conflict.status_code == 409
    file.write_bytes(OPEN_DIRECTION)
    monkeypatch.setattr(import_queue, "_plans", {})
    cold_reopen(database)
    reply = client.send(held)
    if reply.status_code == 200:
        assert finished(client, case, new["import_id"])["stage"] == "done"
    assert (reply.status_code, active_sources(case), client.get(f"/api/v1/cases/{case}/flows").json()["total"]) == (
        409, [old["import_id"]], 0)
    assert client.post(url + "/commit", json={"mode": new["mode"], "mapping": new["mapping"]}).status_code == 409
    memory = client.get("/api/v1/import-column-memory").raise_for_status().json()
    assert repreview(client, case, new, mapping={}).status_code == 409
    assert client.get("/api/v1/import-column-memory").raise_for_status().json() == memory
    fresh = repreview(client, case, new).raise_for_status().json()
    assert fresh["ready_evidence"]["revision"] != body["ready_revision"]
    assert fresh["automatic"] is False
    assert active_sources(case) == [old["import_id"]]
    assert client.post(url + "/commit", json=body).status_code == 409
    confirmed = {**body, "ready_revision": fresh["ready_evidence"]["revision"]}
    assert client.post(url + "/commit", json=confirmed).raise_for_status().json()["started"]
    assert finished(client, case, new["import_id"])["result"]["ok"] == 3
    assert not client.post(url + "/commit", json=confirmed).raise_for_status().json()["started"]
    assert active_sources(case) == [new["import_id"]]
    assert database.q_raw("select currency,cast(amount as varchar) amount from flows where case_id=? order by flows.amount",
                          [case]) == [{"currency": "CNY", "amount": n} for n in ("3.00", "22.50", "100.25")]


@pytest.mark.parametrize("target", ["original", "replacement"])
def test_unrelated_preview_preserves_read_only_offer(client, make_case, database, models, monkeypatch, target):
    from test_cross_source_support import cold_reopen
    from test_decisions_import_queue import COMPLETE

    case = make_case()
    old, _ = imported_with_a_late_answer(client, case, models[1])
    base = f"/api/v1/cases/{case}/imports"
    new = client.post(f"{base}/{old['import_id']}/column-decisions/apply", json={
        "manual_review": True, "preview_only": True, "ready_revision": old["ready_evidence"]["revision"]
    }).raise_for_status().json()["preview"]
    assert import_queue.settle(client.app, 10)
    [offer] = staged(client, case, new).raise_for_status().json()["decisions"]
    layout = f"{base}/{new['import_id']}/layout-review"
    lookup = {"revision": new["ready_evidence"]["revision"], "member_path": offer["scope"]["member_path"]}
    assert client.post(layout, json=lookup).status_code == 200
    # The column profile is desktop-only. Establish both the normal 404
    # and the enabled synthetic fixture's 200 before testing revocation.
    profile = {**lookup, "header_row": 1}
    assert client.post(layout + "/column-evidence", json=profile).json()["error"]["code"] == "model_trial_disabled"
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    assert client.post(layout + "/column-evidence", json=profile).status_code == 200
    before = len(models[0])
    file = database.DATA_DIR / "uploads" / ((old if target == "original" else new)["import_id"] + ".csv")
    file.unlink()
    preview(client, case, COMPLETE, "independent.csv")
    assert import_queue.settle(client.app, 10)
    changed = staged(client, case, new)
    assert changed.status_code == 409 and changed.json()["error"]["code"] == "source_missing"
    file.write_bytes(OPEN_DIRECTION)
    monkeypatch.setattr(import_queue, "_plans", {})
    cold_reopen(database)
    result = staged(client, case, new).raise_for_status().json()
    assert [(r["position"], r["scope"], r["field"]) for r in result["decisions"]] == [
        (offer["position"], offer["scope"], "direction")]
    assert result["read_only"] and result["decisions"][0]["status"] == "suggested"
    assert result["pending"] == 0
    assert result["questions"][0]["state"] == "decided"
    assert client.post(layout, json=lookup).status_code == 409
    assert client.post(layout + "/column-evidence", json=profile).status_code == 409
    assert client.post(f"{base}/{new['import_id']}/column-decisions", json={
        "revision": new["ready_evidence"]["revision"], "member_path": offer["scope"]["member_path"],
        "header_row": 1, "field": "C3"}).status_code == 409
    assert repreview(client, case, new, column_decisions=[
        {"receipt_id": offer["position"], "confirmed_by_user": True}]).status_code == 409
    assert len(models[0]) == before
    assert active_sources(case) == [old["import_id"]]


@pytest.mark.parametrize("action", ["edit", "commit"])
def test_expired_manifest_cannot_be_omitted(client, make_case, database, action):
    from test_decisions_import_queue import COMPLETE
    from test_import_tasks import expire

    case = make_case()
    view = preview(client, case, OPEN_DIRECTION if action == "edit" else COMPLETE)
    base = f"/api/v1/cases/{case}/imports"
    iid = view["import_id"]
    expire(database, iid)
    body = {"mode": view["mode"], "mapping": view["mapping"]}
    if action == "edit":
        body["mapping"] = {**body["mapping"], "direction": "标记"}
    result = client.post(f"{base}/{iid}/" + ("preview" if action == "edit" else "commit"), json=body)
    if result.status_code == 200 and action == "commit":
        assert finished(client, case, iid)["stage"] == "done"
    assert (result.status_code, client.get(f"/api/v1/cases/{case}/flows").json()["total"]) == (409, 0)
    [saved] = client.get(base).raise_for_status().json()["items"]
    assert saved["request"]["ready_revision"] == view["ready_evidence"]["revision"]
    assert saved["request"]["mapping"] == view["mapping"]
    echo = {key: saved["request"][key] for key in ("ready_revision", "mode", "mapping")}
    assert client.post(f"{base}/{iid}/preview", json={**echo, "reference_policy": None}).status_code == 409
    renewed = client.post(f"{base}/{iid}/preview", json=echo).raise_for_status().json()
    assert renewed["automatic"] is False
    assert client.post(f"{base}/{iid}/commit", json=body).status_code == 409
    assert client.post(f"{base}/{iid}/commit", json=echo).status_code == 409
    if action == "commit":
        assert complete(client, case, renewed, ready=True)["result"]["ok"] == 2
        assert active_sources(case) == [iid]


@pytest.mark.parametrize("target", ["original", "replacement"])
def test_temporary_file_failure_does_not_retire_the_revision(client, make_case, database, models, monkeypatch, target):
    from app.services import imports

    case = make_case()
    old, _ = imported_with_a_late_answer(client, case, models[1])
    base = f"/api/v1/cases/{case}/imports"
    new = client.post(f"{base}/{old['import_id']}/column-decisions/apply", json={
        "manual_review": True, "preview_only": True, "ready_revision": old["ready_evidence"]["revision"]
    }).raise_for_status().json()["preview"]
    assert import_queue.settle(client.app, 10)
    before = staged(client, case, new).raise_for_status().json()
    file = database.DATA_DIR / "uploads" / ((old if target == "original" else new)["import_id"] + ".csv")
    real_open = imports.os.open

    def busy(path, *args, **kwargs):
        nonlocal skip
        if path == file:
            if not skip:
                raise PermissionError("Synthetic sharing violation")
            skip -= 1
        return real_open(path, *args, **kwargs)

    with monkeypatch.context() as stub:
        stub.setattr(imports.os, "open", busy)
        for skip in (0, 1):
            failed = staged(client, case, new)
            assert (failed.status_code, failed.json()["error"]["code"]) == (503, "source_unreadable")
    assert staged(client, case, new).raise_for_status().json() == before
    [offer] = before["decisions"]
    assert repreview(client, case, new, column_decisions=[
        {"receipt_id": offer["position"], "confirmed_by_user": True}]).status_code == 200
    assert active_sources(case) == [old["import_id"]]


def test_unversioned_old_form_can_still_renew_without_a_manifest(client, make_case, database):
    from app.services import import_ready_evidence
    from test_import_tasks import expire

    case = make_case()
    view = preview(client, case, OPEN_DIRECTION)
    iid = view["import_id"]
    [row] = database.q_raw("select request_json from import_sessions where import_id=?", [iid])
    request = json.loads(row["request_json"])
    request.pop(import_ready_evidence._KEY)
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), iid])
    expire(database, iid)
    url = f"/api/v1/cases/{case}/imports/{iid}"
    renewed = client.post(url + "/preview", json={"mode": view["mode"], "mapping": view["mapping"]})
    assert renewed.raise_for_status().json()["ready_evidence"]["revision"] != view["ready_evidence"]["revision"]
    assert not active_sources(case)


def test_registered_source_recovers_only_through_manual_review(client, make_case, database, models):
    from test_cross_source_support import cold_reopen

    case = make_case()
    old, offer = imported_with_a_late_answer(client, case, models[1])
    iid = old["import_id"]
    # Existing sessions predate the revocation column.
    database.x("alter table import_sessions drop column revoked_revision")
    cold_reopen(database)
    path = database.DATA_DIR / "uploads" / (iid + ".csv")
    path.unlink()
    url = f"/api/v1/cases/{case}/imports/{iid}"
    job = client.get(url).raise_for_status().json()
    assert job["stage"] == "done" and not job["source_available"]
    path.write_bytes(OPEN_DIRECTION)
    cold_reopen(database)
    assert client.get(url).raise_for_status().json()["result"] == job["result"]
    history = staged(client, case, old).raise_for_status().json()
    assert history["read_only"] and history["decisions"] == [offer]
    assert apply(client, case, old, {"receipt_id": offer["position"], "confirmed_by_user": True}).status_code == 409
    reviewed = client.post(url + "/column-decisions/apply", json={
        "manual_review": True, "preview_only": True, "ready_revision": history["revision"]
    }).raise_for_status().json()
    assert not reviewed["committed"] and reviewed["preview"]["ready_evidence"]["revision"] != history["revision"]
    assert active_sources(case) == [iid]
    assert import_queue.settle(client.app, 10)
