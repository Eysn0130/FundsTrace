"""Progress remains responsive without showing an in-flight import's rows."""
from concurrent.futures import ThreadPoolExecutor
import threading
import time

import pytest


@pytest.mark.parametrize('surface', ['v1', 'legacy'])
def test_progress_reads_committed_state_while_import_writer_is_blocked(client, make_case, monkeypatch, surface):
    from app.services import imports
    from test_archive_auxiliary_rows import source

    cid = make_case('Synthetic responsive import progress')
    other = make_case('Synthetic foreign progress')
    entered, release = threading.Event(), threading.Event()
    write = imports._write_feedback_journal

    def paused(*args):
        result = write(*args)
        entered.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(imports, '_write_feedback_journal', paused)
    prefix = f'/api/v1/cases/{cid}/imports' if surface == 'v1' else '/api/import'
    preview = client.post(prefix + '/preview', params={} if surface == 'v1' else {'case_id': cid},
                          files={'file': ('synthetic.zip', source('evidence', malformed=False))})
    assert preview.status_code == 200
    view = preview.json()
    body = {'mode': view['mode'], 'mapping': view['mapping'], 'mark_accounts': [] if surface == 'v1' else ''}
    if surface == 'legacy':
        body.update(case_id=int(cid), import_id=view['import_id'])
    base = prefix + '/' + view['import_id'] if surface == 'v1' else prefix
    assert client.post(base + '/commit', json=body).status_code == 200
    assert entered.wait(5)
    route = base if surface == 'v1' else prefix + '/progress'
    params = {} if surface == 'v1' else {'case_id': cid, 'import_id': view['import_id']}
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            result = pool.submit(client.get, route, params=params).result(timeout=1)
            assert result.status_code == 200
            value = result.json()
            assert value['stage'] == 'importing' and value['done'] == 0 and value['result'] is None
            assert value.get('member_results', []) == []
            assert value['message'] == '核对原件'
            wrong_route = f"/api/v1/cases/{other}/imports/{view['import_id']}" if surface == 'v1' else route
            wrong_params = {} if surface == 'v1' else {**params, 'case_id': other}
            assert pool.submit(client.get, wrong_route, params=wrong_params).result(timeout=1).status_code == 404
        finally:
            release.set()
    until = time.monotonic() + 10
    while time.monotonic() < until:
        final = client.get(route, params=params).json()
        if final['stage'] in {'done', 'error'}:
            break
        time.sleep(.01)
    assert final['stage'] == 'done' and final['done'] > 0 and final['member_results']
    assert final['message'] != '核对原件'


def test_write_phase_is_private_to_one_attempt_and_drops_on_failure():
    from app import import_progress
    session = dict(case_id=1, import_id="a" * 32, owner_token="first", attempt=1, surface="v1")
    with pytest.raises(ValueError, match="synthetic"):
        with import_progress.writing(session) as phase:
            phase("核对账户")
            assert import_progress.write_message(session) == "核对账户"
            for key, value in (("case_id", 2), ("import_id", "b" * 32), ("owner_token", "other"),
                               ("attempt", 2), ("surface", "legacy")):
                assert import_progress.write_message({**session, key: value}) is None
            raise ValueError("synthetic")
    assert import_progress.write_message(session) is None


@pytest.mark.parametrize("endpoint", ["decisions/status", "column-decisions"])
def test_decision_poll_reads_one_committed_revision_while_rebuilding(
        client, database, make_case, endpoint):
    from app import analysis_snapshot
    from test_automatic_table_import import preview
    from test_decisions_import_queue import NO_DIRECTION

    cid = make_case("SYN polling during replacement")
    other = make_case("SYN other case")
    view = preview(client, cid, NO_DIRECTION)
    revision = analysis_snapshot.revision(int(cid))
    params = {}
    if endpoint == "column-decisions":
        endpoint = f"imports/{view['import_id']}/column-decisions"
        params = {"revision": view["ready_evidence"]["revision"]}
    path = f"/api/v1/cases/{cid}/{endpoint}"
    before = client.get(path, params=params).raise_for_status().json()
    entered, release = threading.Event(), threading.Event()

    def write():
        with database.import_transaction(single_thread=True):
            database.x("update analysis_state set revision='SYN-pending' where case_id=?", [cid])
            database.x("update import_sessions set stage='error' where case_id=? and import_id=?",
                       [cid, view["import_id"]])
            entered.set()
            assert release.wait(10)

    with ThreadPoolExecutor(max_workers=2) as pool:
        writer = pool.submit(write)
        try:
            assert entered.wait(5)
            read = pool.submit(client.get, path, params=params).result(timeout=2)
            assert read.status_code == 200 and read.json() == before
            for absent in ("999999", "9999999999999999999"):
                missing = pool.submit(client.get, f"/api/v1/cases/{absent}/{endpoint}", params=params).result(timeout=2)
                assert missing.status_code == 404 and missing.json()["error"]["code"] == "case_not_found"
            if params:
                wrong = f"/api/v1/cases/{other}/{endpoint}"
                assert pool.submit(client.get, wrong, params=params).result(timeout=2).status_code == 404
            else:
                assert read.json()["analysis_revision"] == revision
        finally:
            release.set()
            writer.result(timeout=5)
    later = client.get(path, params=params)
    if params:
        assert later.status_code == 409
    else:
        assert later.raise_for_status().json()["analysis_revision"] != revision


def test_postcommit_ledger_check_is_visible_and_readable_before_receipt(client, make_case, monkeypatch):
    from app import account_identity
    from benchmarks import upgrade_books

    case, other = make_case('SYN checking'), make_case('SYN separate')
    here, release = threading.Event(), threading.Event()
    read = account_identity.read_now

    def paused(cid):
        if int(cid) == int(case):
            here.set()
            assert release.wait(5)
        return read(cid)

    monkeypatch.setattr(account_identity, "read_now", paused)
    url = f"/api/v1/cases/{case}/imports"
    [sample, *_] = upgrade_books._exports(upgrade_books._statement())
    view = client.post(url+"/preview", files={"file": sample}).raise_for_status().json()
    body = dict(mode=view["mode"], mapping=view["mapping"], mark_accounts=[])
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    link = url + "/" + view["import_id"]
    client.post(link+"/commit", json=body).raise_for_status()
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            assert here.wait(30)
            visible = pool.submit(client.get, link).result(timeout=1).raise_for_status().json()
            assert visible["stage"] == "importing" and visible["message"] == "核对同一本账"
            assert visible["done"] == visible["total"] == 88 and visible["result"] is None
            assert not visible.get("member_results")
            path = f"/api/v1/cases/{other}/imports/{view['import_id']}"
            assert pool.submit(client.get, path).result(timeout=1).status_code == 404
        finally:
            release.set()
    until = time.monotonic()+30
    while time.monotonic() < until:
        job = client.get(link).raise_for_status().json()
        if job["stage"] in ("done", "error"):
            break
        time.sleep(.01)
    assert job["stage"] == "done"
    assert job["result"]["source_id"] == view["import_id"]
    assert client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()["flows"] == 44
