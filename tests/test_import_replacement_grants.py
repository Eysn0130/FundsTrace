"""Synthetic replacement requests paused across a verified change to their authority."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
import threading

import pytest

from app.services import imports
from app.services.decisions import import_queue
from test_automatic_table_import import preview
from test_import_auto_resume import frozen, tamper_identity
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


def assert_registration(client, database, case, view, receipt):
    iid = view["import_id"]
    assert active_sources(case) == [iid]
    assert client.get(endpoint(case, view)).raise_for_status().json()["result"] == receipt
    assert database.q_raw("""select f.batch_id, f.currency, f.amount, s.source_id, s.source_row
        from flows f left join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
        where f.case_id=? order by s.source_row""", [case]) == [
        {"batch_id": int(receipt["batch_id"]), "currency": "CNY", "amount": Decimal(amount),
         "source_id": iid, "source_row": row}
        for row, amount in enumerate(("100.25", "22.50"), 1)]


@pytest.mark.parametrize("when", ["before_retry", "changed", "after_retry", "unchanged"])
def test_retry_holds_first_acceptance_through_a_temporary_read_error(
        client, make_case, database, monkeypatch, when):
    case = make_case()
    old = preview(client, case, COMPLETE)
    receipt = complete(client, case, old, ready=True)["result"]
    new = manual(client, case, old)
    iid = new["import_id"]
    path = imports._path(iid, ".csv")
    url = endpoint(case, new)
    body = {"mode": new["mode"], "mapping": new["mapping"]}
    real_open = imports.os.open
    failed = threading.Event()

    def fail_once(file, *args, **kwargs):
        if file == path and threading.current_thread().name == f"import-{iid[:8]}" and not failed.is_set():
            failed.set()
            raise PermissionError("temporary synthetic sharing violation")
        return real_open(file, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(imports.os, "open", fail_once)
        assert client.post(url + "/commit", json=body).raise_for_status().json()["started"]
        job = finished(client, case, iid)
    assert failed.is_set() and job["stage"] == "error" and job["recoverable"]
    first = frozen(database, iid)
    assert first[imports._ACCEPTED_REVISION] == new["ready_evidence"]["revision"]
    assert_registration(client, database, case, old, receipt)

    def retire_copy():
        path.unlink()
        assert not client.get(url).raise_for_status().json()["source_available"]
        change(path, COMPLETE)

    if when == "before_retry":
        retire_copy()
    elif when == "changed":
        change(path, COMPLETE.replace(b"SYN-C", b"SYN-X"))
        conflict = client.post(url + "/commit", json=body)
        assert (conflict.status_code, conflict.json()["error"]["code"]) == (409, "source_changed")
        change(path, COMPLETE)
    else:
        entered, resume = threading.Event(), threading.Event()
        run = imports._run

        def paused(import_id):
            entered.set()
            assert resume.wait(15)
            run(import_id)

        with monkeypatch.context() as patch:
            patch.setattr(imports, "_run", paused)
            try:
                assert client.post(url + "/commit", json=body).raise_for_status().json()["started"]
                assert entered.wait(10)
                retry = frozen(database, iid)
                if when == "after_retry":
                    retire_copy()
                assert not client.post(url + "/commit", json=body).raise_for_status().json()["started"]
            finally:
                resume.set()
            job = finished(client, case, iid)
        for key in (imports._ACCEPTED_REVISION, imports._REPLACEMENT_BINDING):
            assert retry.get(key) == first[key]
        if when == "unchanged":
            assert job["stage"] == "done" and staged(client, case, new).status_code == 409
            assert_registration(client, database, case, new, job["result"])
            assert not client.post(url + "/commit", json=body).json()["started"]
            return
        assert job["stage"] == "error" and job["error_code"] == "ready_evidence_unavailable"
    assert client.post(url + "/commit", json=body).status_code == 409
    assert_registration(client, database, case, old, receipt)
    fresh = client.post(url + "/preview", json=body).raise_for_status().json()
    assert not fresh["automatic"] and fresh["ready_evidence"]["revision"] != new["ready_evidence"]["revision"]
    assert client.post(url + "/commit", json=body).status_code == 409
    assert_registration(client, database, case, old, receipt)
    assert complete(client, case, fresh, ready=True)["stage"] == "done"
    assert active_sources(case) == [iid]


@pytest.mark.parametrize("explicit", [False, True])
@pytest.mark.parametrize("retired", [False, True])
def test_pre_binding_recovery_never_acquires_the_probes_column_grant(
        client, make_case, database, monkeypatch, explicit, retired):
    case = make_case()
    old = preview(client, case, COMPLETE)
    receipt = complete(client, case, old, ready=True)["result"]
    new = manual(client, case, old)
    iid = new["import_id"]
    url = endpoint(case, new)
    revision = new["ready_evidence"]["revision"]
    body = {"mode": new["mode"], "mapping": new["mapping"]}
    submit = {**body, "ready_revision": revision} if explicit else body
    stopped = threading.Event()
    with monkeypatch.context() as patch:
        patch.setattr(imports, "_run", lambda _iid: stopped.set())
        assert client.post(url + "/commit", json=submit).json()["started"] and stopped.wait(10)
    # The former frozen format retained only an explicitly submitted column revision.
    saved = frozen(database, iid)
    saved.pop(imports._REPLACEMENT_BINDING)
    saved.pop(imports._ACCEPTED_REVISION, None)
    saved["_code_identity"] = "synthetic-earlier-version"
    database.x("update import_sessions set request_json=?,owner_token='previous-process' where import_id=?",
               [json.dumps(saved), iid])
    if retired:
        path = imports._path(old["import_id"], ".csv")
        change(path, COMPLETE.replace(b"SYN-C", b"SYN-X"))
        assert staged(client, case, old).json()["error"]["code"] == "source_changed"
        change(path, COMPLETE)
        # At the old acceptance only O could record the loss for an
        # implicit request. Reproduce that exact persisted state.
        if not explicit:
            database.x("update import_sessions set revoked_revision=null where import_id=?", [iid])
    imports.recover_interrupted()
    imports.wait_resumed(15)
    job = finished(client, case, iid)
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
    [record] = client.get(f"/api/v1/cases/{case}/imports", params={"import_id": iid}).json()["items"]
    assert sessions(case) == 2
    if retired:
        assert job["stage"] == "error" and job["recoverable"] and "重新核对" in job["error"]
        assert job["error_code"] == "ready_evidence_unavailable" and record["attempt"] == 1
        assert not record["request"].get("ready_revision")
        assert client.post(url + "/commit", json=body).status_code == 409
        assert_registration(client, database, case, old, receipt)
        fresh = client.post(url + "/preview", json=body).raise_for_status().json()
        assert not fresh["automatic"] and fresh["ready_evidence"]["revision"] != revision
        assert client.post(url + "/commit", json=body).status_code == 409
        assert_registration(client, database, case, old, receipt)
        # A real confirmation after that loss, interrupted again, can
        # recover under the new binding without borrowing the probe's revision.
        stopped.clear()
        confirmed = {**body, "ready_revision": fresh["ready_evidence"]["revision"]}
        with monkeypatch.context() as patch:
            patch.setattr(imports, "_run", lambda _iid: stopped.set())
            assert client.post(url + "/commit", json=confirmed).json()["started"] and stopped.wait(10)
        tamper_identity(database, iid)
        database.x("update import_sessions set owner_token='previous-process' where import_id=?", [iid])
        imports.recover_interrupted()
        imports.wait_resumed(15)
        job = finished(client, case, iid)
        assert job["stage"] == "done" and job["resumed_after_restart"]
        assert staged(client, case, fresh).status_code == 200
        assert staged(client, case, new).status_code == 409
        assert_registration(client, database, case, fresh, job["result"])
    else:
        assert job["stage"] == "done" and record["attempt"] == 2 and job["resumed_after_restart"]
        assert record["request"].get("ready_revision") == (revision if explicit else None)
        assert staged(client, case, new).status_code == (200 if explicit else 409)
        assert_registration(client, database, case, new, job["result"])
    assert active_sources(case) == [iid]


@pytest.mark.parametrize("stage,target,fault", [
    ("startup", "copy", "source_missing"),
    ("parsing", "copy", "source_changed"),
    ("probe", "probe", "source_missing"),
    ("probe", "original", "source_missing"),
    ("probe", "probe", "source_changed"),
    ("probe", "probe", "source_unreadable"),
    ("ready", "copy", "source_changed"),
    ("ready", "copy", "source_missing"),
    ("ready", "original", "source_changed"),
    ("importing", "copy", "source_changed"),
    ("ready", "copy", "source_unreadable"),
])
def test_recovery_keeps_the_accepted_replacement_across_probe_rollback(
        client, make_case, database, monkeypatch, stage, target, fault):
    case = make_case()
    old = preview(client, case, COMPLETE)
    receipt = complete(client, case, old, ready=True)["result"]
    new = manual(client, case, old)
    iid = new["import_id"]
    url = endpoint(case, new)
    body = {"mode": new["mode"], "mapping": new["mapping"]}
    revision = new["ready_evidence"]["revision"]
    stopped = threading.Event()
    with monkeypatch.context() as patch:
        patch.setattr(imports, "_run", lambda _iid: stopped.set())
        assert client.post(url + "/commit", json=body).json()["started"] and stopped.wait(10)
    tamper_identity(database, iid)
    database.x("update import_sessions set owner_token='previous-process' where import_id=?", [iid])

    # Vary only the file at the real check, before or after taking the
    # probe's manifest. Let the actual verification and rollback run.
    path = imports._path((old if target == "original" else new)["import_id"], ".csv")
    check = imports.require_replacement
    real_open = imports.os.open
    observed = []

    def busy(file, *args, **kwargs):
        if file == path:
            raise PermissionError("temporary synthetic sharing violation")
        return real_open(file, *args, **kwargs)

    def at_check(session, request, **kwargs):
        nonlocal path
        if stage == "probe":
            matches = request.get(imports._REDO_PROBE_OF) == iid
        else:
            matches = session["import_id"] == iid and session.get("stage") == stage
        if not matches or observed:
            return check(session, request, **kwargs)
        if target == "probe":
            assert session["import_id"] not in (iid, old["import_id"])
            path = imports._path(session["import_id"], ".csv")
        with monkeypatch.context() as patch:
            if fault == "source_missing":
                path.unlink()
            elif fault == "source_changed":
                change(path, COMPLETE.replace(b"SYN-C", b"SYN-X"))
            else:
                patch.setattr(imports.os, "open", busy)
            try:
                return check(session, request, **kwargs)
            except imports.ServiceError as error:
                observed.append(error.code)
                raise

    with monkeypatch.context() as patch:
        if stage == "startup":
            path.unlink()
            assert imports.recover_interrupted() == {"recovered": 1, "resumed": 0}
        else:
            patch.setattr(imports, "require_replacement", at_check)
            imports.recover_interrupted()
            imports.wait_resumed(15)
            assert observed == [fault]
    # Restore before even the first GET: polling a missing file would
    # otherwise make a second observation and mask a lost revocation.
    retryable = target == "probe" or fault == "source_unreadable"
    if not retryable:
        change(path, COMPLETE)
    [saved] = database.q_raw("select revoked_revision, error_code from import_sessions where import_id=?", [iid])
    assert saved["revoked_revision"] == (None if retryable else revision)
    if target == "probe":
        assert not path.exists()
        assert not database.q_raw("select 1 from import_sessions where case_id=? and revoked_revision is not null", [case])
        expected, hint = "import_interrupted", "确认后重试"
    elif retryable:
        expected, hint = "source_unreadable", "稍后重试"
    else:
        expected, hint = "ready_evidence_unavailable", "重新核对"
    job = client.get(url).raise_for_status().json()
    [record] = client.get(f"/api/v1/cases/{case}/imports", params={"import_id": iid}).json()["items"]
    assert job["stage"] == "error" and job["recoverable"]
    assert record["attempt"] == (2 if stage == "importing" else 1)
    assert saved["error_code"] == job["error_code"] == record["error_code"] == expected
    assert hint in job["error"]
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
    assert_registration(client, database, case, old, receipt)
    if retryable:
        assert client.post(url + "/commit", json=body).raise_for_status().json()["started"]
    else:
        assert client.post(url + "/commit", json=body).status_code == 409
        fresh = client.post(url + "/preview", json=body).raise_for_status().json()
        assert not fresh["automatic"] and fresh["ready_evidence"]["revision"] != revision
        assert client.post(url + "/commit", json=body).status_code == 409
        assert client.post(url + "/commit", json={**body, "ready_revision": revision}).status_code == 409
        assert_registration(client, database, case, old, receipt)
        body["ready_revision"] = fresh["ready_evidence"]["revision"]
        assert client.post(url + "/commit", json=body).raise_for_status().json()["started"]
    result = finished(client, case, iid)
    assert result["stage"] == "done" and not client.post(url + "/commit", json=body).json()["started"]
    assert_registration(client, database, case, new, result["result"])
