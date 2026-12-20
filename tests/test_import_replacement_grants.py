"""Synthetic replacement requests paused across a verified change to their authority."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import threading

import pytest

from app.services import imports
from app.services.decisions import import_queue
from test_automatic_table_import import preview
from test_decisions_import_queue import COMPLETE, models, staged  # noqa: F401
from test_folder_evidence import complete
from test_import_column_apply import active_sources, finished, sessions
from test_import_column_decision import OPEN_DIRECTION, ready, repreview


def endpoint(case, view):
    return f"/api/v1/cases/{case}/imports/{view['import_id']}"


def manual(client, case, old):
    return client.post(endpoint(case, old) + "/column-decisions/apply", json={
        "ready_revision": old["ready_evidence"]["revision"], "manual_review": True,
        "preview_only": True}).raise_for_status().json()["preview"]


def change(path, data):
    # Change this path only, even if O and N started as hard links.
    other = path.with_suffix(".swap")
    other.write_bytes(data)
    other.replace(path)


@pytest.mark.parametrize("preview_only", [True, False])
@pytest.mark.parametrize("fault", ["changed", "missing"])
def test_late_confirmation_cannot_outlive_the_original_before_registration(
        client, make_case, models, monkeypatch, preview_only, fault):
    case = make_case()
    old, offer = ready(client, case, models[1])
    assert complete(client, case, old, ready=True)["result"]["ok"] == 0
    path = imports._path(old["import_id"], ".csv")
    url = endpoint(case, old)
    payload = {"ready_revision": old["ready_evidence"]["revision"], "preview_only": preview_only,
               "column_decisions": [{"receipt_id": offer["position"], "confirmed_by_user": True}]}
    entered, resume = threading.Event(), threading.Event()
    upload = imports._upload_sync

    def pause(*args, **kwargs):
        entered.set()
        assert resume.wait(15)
        return upload(*args, **kwargs)

    with monkeypatch.context() as patch, ThreadPoolExecutor(1) as pool:
        patch.setattr(imports, "_upload_sync", pause)
        result = pool.submit(client.post, url + "/column-decisions/apply", json=payload)
        try:
            assert entered.wait(10) and sessions(case) == 1
            if fault == "changed":
                change(path, OPEN_DIRECTION.replace(b"SYN-D", b"SYN-X"))
                assert staged(client, case, old).json()["source_issue"] == "source_changed"
            else:
                path.unlink()
                assert not client.get(url).json()["source_available"]
            change(path, OPEN_DIRECTION)
            assert staged(client, case, old).json()["read_only"]
        finally:
            resume.set()
        assert result.result().status_code == 409
    assert sessions(case) == 1 and active_sources(case) == [old["import_id"]]
    assert client.get("/api/v1/import-column-memory").json()["entries"] == []
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0

    new = manual(client, case, old)
    assert import_queue.settle(client.app, 10)
    [current] = staged(client, case, new).json()["decisions"]
    assert current["position"] != offer["position"]
    checked = repreview(client, case, new, column_decisions=[
        {"receipt_id": current["position"], "confirmed_by_user": True}]).raise_for_status().json()
    assert active_sources(case) == [old["import_id"]]
    assert complete(client, case, checked, ready=True)["result"]["ok"] == 3
    assert active_sources(case) == [new["import_id"]]


@pytest.mark.parametrize("target", ["original", "copy", "unchanged"])
@pytest.mark.parametrize("explicit", [True, False])
def test_accepted_replacement_binds_its_own_revision_without_extending_grants(
        client, make_case, database, monkeypatch, target, explicit):
    case = make_case()
    old = preview(client, case, COMPLETE)
    receipt = complete(client, case, old, ready=True)["result"]
    new = manual(client, case, old)
    url = endpoint(case, new)
    body = {"mode": new["mode"], "mapping": new["mapping"]}
    if explicit:
        body["ready_revision"] = new["ready_evidence"]["revision"]
    entered, resume = threading.Event(), threading.Event()
    run = imports._run

    def paused(iid):
        entered.set()
        assert resume.wait(15)
        run(iid)

    with monkeypatch.context() as patch:
        patch.setattr(imports, "_run", paused)
        try:
            assert client.post(url + "/commit", json=body).json()["started"] and entered.wait(10)
            if target == "original":
                path = imports._path(old["import_id"], ".csv")
                change(path, COMPLETE.replace(b"SYN-C", b"SYN-X"))
                assert staged(client, case, old).json()["error"]["code"] == "source_changed"
                change(path, COMPLETE)
            elif target == "copy":
                path = imports._path(new["import_id"], ".csv")
                path.unlink()
                assert not client.get(url).json()["source_available"]
                change(path, COMPLETE)
            assert not client.post(url + "/commit", json=body).json()["started"]
        finally:
            resume.set()
        job = finished(client, case, new["import_id"])
    assert database.q_raw("select currency,count(*) n,sum(amount) total from flows where case_id=? group by currency",
                          [case]) == [{"currency": "CNY", "n": 2, "total": Decimal("122.75")}]
    [record] = client.get(f"/api/v1/cases/{case}/imports", params={"import_id": new["import_id"]}).json()["items"]
    assert record["attempt"] == 1
    if target == "unchanged":
        assert job["stage"] == "done" and active_sources(case) == [new["import_id"]]
        assert staged(client, case, new).status_code == (200 if explicit else 409)
        assert not client.post(url + "/commit", json=body).json()["started"]
    else:
        assert job["stage"] == "error" and job["error_code"] == record["error_code"] == "ready_evidence_unavailable"
        assert "重新核对" in job["error"] and job["recoverable"]
        assert client.post(url + "/commit", json=body).status_code == 409
        assert active_sources(case) == [old["import_id"]]
        assert client.get(endpoint(case, old)).json()["result"]["batch_id"] == receipt["batch_id"]
        renewed = client.post(url + "/preview", json={"mode": new["mode"], "mapping": new["mapping"]})
        assert not renewed.raise_for_status().json()["automatic"]


@pytest.mark.parametrize("replacement", [False, True])
@pytest.mark.parametrize("fault", ["source_changed", "source_missing", "source_unreadable"])
def test_last_suggestion_read_reports_its_actual_failure(client, make_case, models, monkeypatch, replacement, fault):
    case = make_case()
    old, _ = ready(client, case, models[1])
    receipt = complete(client, case, old, ready=True)["result"]
    view = manual(client, case, old) if replacement else old
    assert import_queue.settle(client.app, 10)
    path = imports._path(view["import_id"], ".csv")
    real_open = imports.os.open
    count, fail_at = 0, None

    def controlled_open(file, *args, **kwargs):
        nonlocal count
        if file == path:
            count += 1
            if count == fail_at:
                if fault == "source_unreadable":
                    raise PermissionError("synthetic sharing violation")
                if fault == "source_missing":
                    path.unlink()
                else:
                    change(path, OPEN_DIRECTION.replace(b"SYN-D", b"SYN-X"))
        return real_open(file, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(imports.os, "open", controlled_open)
        before = staged(client, case, view).raise_for_status().json()
        assert count > 1 and before["decisions"][0]["status"] == "suggested"
        fail_at, count = count, 0
        result = staged(client, case, view)
    assert count == fail_at
    if fault == "source_unreadable":
        assert result.status_code == 503 and result.json()["error"]["code"] == fault
        assert staged(client, case, view).json() == before
    else:
        reply = result.raise_for_status().json()
        assert reply["source_issue"] == fault and reply["questions"] == []
        assert [item["status"] for item in reply["decisions"]] == ["superseded"]
        change(path, OPEN_DIRECTION)
        assert staged(client, case, view).json()["read_only"]
    assert client.get(endpoint(case, old)).json()["result"] == receipt


@pytest.mark.parametrize("updated", [False, True])
@pytest.mark.parametrize("retired", [False, True])
def test_restart_cannot_regrant_an_implicit_replacement(client, make_case, database, monkeypatch, updated, retired):
    from test_import_auto_resume import tamper_identity

    case = make_case()
    old = preview(client, case, COMPLETE)
    assert complete(client, case, old, ready=True)["result"]["ok"] == 2
    new = manual(client, case, old)
    iid = new["import_id"]
    url = endpoint(case, new)
    stopped = threading.Event()
    with monkeypatch.context() as patch:
        patch.setattr(imports, "_run", lambda _iid: stopped.set())
        assert client.post(url + "/commit", json={"mode": new["mode"], "mapping": new["mapping"]}).json()["started"]
        assert stopped.wait(10)
    if retired:
        path = imports._path(iid, ".csv")
        path.unlink()
        assert not client.get(url).json()["source_available"]
        change(path, COMPLETE)
    if updated:
        tamper_identity(database, iid)
    database.x("update import_sessions set owner_token='previous-process' where import_id=?", [iid])
    imports.recover_interrupted()
    imports.wait_resumed(15)
    job = finished(client, case, iid)
    if retired:
        assert job["stage"] == "error" and "重新核对" in job["error"]
        assert active_sources(case) == [old["import_id"]]
    else:
        assert job["stage"] == "done" and active_sources(case) == [iid]
        [saved] = client.get(f"/api/v1/cases/{case}/imports", params={"import_id": iid}).json()["items"]
        assert not saved["request"].get("ready_revision")
    assert sessions(case) == 2
