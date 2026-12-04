"""An import interrupted mid-commit is redone once from its retained original on the next start.

Maintainer decision P6 (2026-12-04): after a restart, an import whose original
is retained, whose case still exists and which had not finished is committed
again from the frozen request, with no user action. The data, receipt and
provenance still commit in one transaction, so the interrupted attempt left
nothing behind and the redo books every row exactly once. A second
interruption is not redone again: it waits for the user as before.
Synthetic rows only.
"""
import asyncio
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from fastapi import UploadFile
import pytest

from app import diagnostics
from app.services import imports
from test_import_tasks import body, poll, upload

CSV_ROWS = ("交易时间,付款账号,收款账号,交易金额,本方账号\n"
            "2026-01-01 10:00:00,000SYN-A,000SYN-B,123.45,000SYN-A\n"
            "2026-01-01 11:00:00,000SYN-A,000SYN-C,0.67,000SYN-A\n"
            "2026-01-02 09:30:00,000SYN-D,000SYN-A,88.00,000SYN-A\n")

IMPORT = r'''
import asyncio,io,json,os,time
from fastapi import UploadFile
from app import db
from app.api.models import CommitRequest
from app.services import imports
db._start_ckpt=lambda:None
cid=db.q("insert into cases(name) values ('Synthetic resumed import') returning id")[0]['id']
preview=asyncio.run(imports.upload(str(cid),UploadFile(file=io.BytesIO(os.environ['CSV_ROWS'].encode()),filename='合成 中断.csv')))
(db.DATA_DIR/'control.json').write_text(json.dumps({'case_id':str(cid),'import_id':preview['import_id']}))
if os.environ['CRASH']=='1':
    real_insert=db.insert_dataframe
    def crash_insert(*args):
        real_insert(*args)
        os._exit(79)
    db.insert_dataframe=crash_insert
imports.commit(str(cid),preview['import_id'],CommitRequest(mode=preview['mode'],mapping=preview['mapping'],mark_accounts=[]))
for _ in range(2000):
    job=imports.progress(str(cid),preview['import_id'])
    if job['stage'] in ('done','error'):
        break
    time.sleep(.005)
print(json.dumps({'stage':job['stage'],'ok':job['result']['ok'] if job['result'] else None}))
db._con.close()
db._con=None
'''

# A restart with no user action: the application starts and the import record is only read.
RESTART = r'''
import json,os,time
from fastapi.testclient import TestClient
from app import db,license as licensing
db._start_ckpt=lambda:None
state=json.loads((db.DATA_DIR/'control.json').read_text())
cid,iid=state['case_id'],state['import_id']
if os.environ['CRASH']=='1':
    real_insert=db.insert_dataframe
    def crash_insert(*args):
        real_insert(*args)
        os._exit(78)
    db.insert_dataframe=crash_insert
licensing.machine_code=lambda:'SYNTHETIC-RESUME-TEST'
licensing.save_key(licensing.issue(licensing.machine_code()))
from app.main import app
with TestClient(app) as client:
    for _ in range(2000):
        job=client.get(f'/api/v1/cases/{cid}/imports/{iid}').json()
        if job['stage'] in ('done','error'):
            break
        time.sleep(.005)
    [item]=[row for row in client.get(f'/api/v1/cases/{cid}/imports').json()['items'] if row['import_id']==iid]
counts={table:db.q(f'select count(*) n from {table}')[0]['n'] for table in ('flows','batches','flow_sources','import_sources')}
amounts=sorted(row['amount'] for row in db.q_raw('select cast(amount as varchar) amount from flows'))
print(json.dumps({'stage':job['stage'],'error_code':job.get('error_code'),'ok':job['result']['ok'] if job.get('result') else None,
                  'attempt':item['attempt'],'resumed':item.get('resumed_after_restart'),'counts':counts,'amounts':amounts}))
db._con.close()
db._con=None
'''


def run(script, runtime, tmp_path, *, crash):
    env = {**os.environ, "FUND_DATA_DIR": str(runtime), "MPLCONFIGDIR": str(tmp_path / "mpl"),
           "FUNDS_TRACE_LICENSE_SECRET": "synthetic-resume-key-not-for-use", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONUTF8": "1", "CSV_ROWS": CSV_ROWS, "CRASH": "1" if crash else "0"}
    root = Path(__file__).resolve().parents[1]
    return subprocess.run([sys.executable, "-c", script], cwd=root, env=env, capture_output=True, text=True,
                          encoding="utf-8", timeout=60)


def test_a_commit_killed_mid_write_completes_on_the_next_start_exactly_once(tmp_path):
    single = run(IMPORT, tmp_path / "单次", tmp_path, crash=False)
    assert single.returncode == 0, single.stdout + single.stderr
    assert json.loads(single.stdout) == {"stage": "done", "ok": 3}

    runtime = tmp_path / "中断 重启"
    crashed = run(IMPORT, runtime, tmp_path, crash=True)
    assert crashed.returncode == 79, crashed.stdout + crashed.stderr
    restarted = run(RESTART, runtime, tmp_path, crash=False)
    assert restarted.returncode == 0, restarted.stdout + restarted.stderr
    assert json.loads(restarted.stdout) == {
        "stage": "done", "error_code": None, "ok": 3, "attempt": 2, "resumed": True,
        "counts": {"flows": 3, "batches": 1, "flow_sources": 3, "import_sources": 1},
        "amounts": ["0.67", "123.45", "88.00"]}
    # A further start finds nothing to redo and books nothing twice.
    again = run(RESTART, runtime, tmp_path, crash=False)
    assert again.returncode == 0, again.stdout + again.stderr
    assert json.loads(again.stdout)["counts"] == {"flows": 3, "batches": 1, "flow_sources": 3, "import_sources": 1}


def test_an_interrupted_redo_is_not_redone_again(tmp_path):
    runtime = tmp_path / "两次中断"
    assert run(IMPORT, runtime, tmp_path, crash=True).returncode == 79
    resumed = run(RESTART, runtime, tmp_path, crash=True)
    assert resumed.returncode == 78, resumed.stdout + resumed.stderr
    waiting = run(RESTART, runtime, tmp_path, crash=False)
    assert waiting.returncode == 0, waiting.stdout + waiting.stderr
    assert json.loads(waiting.stdout) == {
        "stage": "error", "error_code": "import_interrupted", "ok": None, "attempt": 2, "resumed": True,
        "counts": {"flows": 0, "batches": 0, "flow_sources": 0, "import_sources": 0}, "amounts": []}


@pytest.fixture(autouse=True)
def no_workbench(monkeypatch):
    """No workbench page has been requested in this process unless a test says so."""
    monkeypatch.setattr(imports, "_activity", {"page": None, "last": 0.0, "expected": False})


RESUMED_LINE = "该导入曾因程序关闭中断，重启后已用保存的原文件自动完成，未重复入账"


def interrupted_commit(database, monkeypatch, cid, content=None):
    """A frozen commit request whose worker never ran, as left by a stopped process."""
    if content is None:
        preview = upload(cid)
    else:
        preview = asyncio.run(imports.upload(str(cid), UploadFile(filename="synthetic.csv", file=io.BytesIO(content))))
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", lambda **kwargs: type("Idle", (), {"start": lambda self: None})())
        assert imports.commit(str(cid), preview["import_id"], body(preview))["started"]
    database.x("update import_sessions set owner_token='previous-process' where import_id=?", [preview["import_id"]])
    return preview["import_id"]


def test_startup_redoes_an_interrupted_commit_in_process(database, make_case, monkeypatch):
    cid = make_case()
    iid = interrupted_commit(database, monkeypatch, cid)
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 1}
    job = poll(cid, iid)
    assert (job["stage"], job["result"]["ok"], job["resumed_after_restart"]) == ("done", 2, True)
    # The line is added to the normal completion message, never replacing it.
    assert job["message"].endswith("；" + RESUMED_LINE) and len(job["message"]) > len(RESUMED_LINE) + 1
    [item] = imports.list_sessions(str(cid))["items"]
    assert (item["attempt"], item["resumed_after_restart"], item["result"]["ok"]) == (2, True, 2)
    assert database.q("select count(*) n from flows where case_id=?", [cid])[0]["n"] == 2


@pytest.mark.parametrize("gone", ["original", "case"])
def test_startup_does_not_redo_without_its_original_or_case(database, make_case, monkeypatch, gone):
    cid = make_case()
    iid = interrupted_commit(database, monkeypatch, cid)
    if gone == "original":
        imports._path(iid, ".csv").unlink()
    else:
        database.x("delete from cases where id=?", [cid])
    assert imports.recover_interrupted() == {"recovered": 1, "resumed": 0}
    session = database.q_raw("select stage,error_code from import_sessions where import_id=?", [iid])[0]
    assert (session["stage"], session["error_code"]) == ("error", "import_interrupted")
    assert database.q("select count(*) n from flows")[0]["n"] == 0


def frozen(database, iid):
    return json.loads(database.q_raw("select request_json from import_sessions where import_id=?", [iid])[0]["request_json"])


def tamper_identity(database, iid):
    """The interrupted commit was frozen by another version of the program."""
    request = {**frozen(database, iid), "_code_identity": "synthetic-earlier-version"}
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), iid])


def test_a_commit_frozen_by_this_version_records_its_code_identity(database, make_case, monkeypatch):
    iid = interrupted_commit(database, monkeypatch, make_case())
    request = frozen(database, iid)
    assert request["_code_identity"] == imports.code_identity() and request["_committed_at"]


def test_after_an_update_an_automatic_equivalent_preview_is_committed_like_a_fresh_import(database, make_case, monkeypatch):
    fresh_case = make_case("Synthetic fresh import")
    fresh = upload(fresh_case)
    imports.commit(str(fresh_case), fresh["import_id"], body(fresh))
    expected = poll(fresh_case, fresh["import_id"])["result"]
    cid = make_case("Synthetic import interrupted before an update")
    iid = interrupted_commit(database, monkeypatch, cid)
    tamper_identity(database, iid)
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 1}
    job = poll(cid, iid)
    assert job["stage"] == "done" and job["resumed_after_restart"] is True, job
    assert {key: job["result"][key] for key in ("ok", "rows_dup", "skipped", "total")} == {
        key: expected[key] for key in ("ok", "rows_dup", "skipped", "total")}
    flows = "select cast(amount as varchar) a,payer_account,payee_account from flows where case_id=? order by all"
    assert database.q_raw(flows, [cid]) == database.q_raw(flows, [fresh_case])
    assert frozen(database, iid)["_code_identity"] == imports.code_identity()


def test_after_an_update_a_preview_needing_confirmation_waits_for_the_user(database, make_case, monkeypatch):
    cid = make_case("Synthetic import the new version must confirm")
    iid = interrupted_commit(database, monkeypatch, cid)
    tamper_identity(database, iid)
    monkeypatch.setattr(imports, "_preview_needs_confirmation", lambda *args, **kwargs: True)
    imports.recover_interrupted()
    job = poll(cid, iid)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", "import_interrupted", True)
    for table in ("flows", "batches", "flow_sources", "import_sources"):
        assert database.q(f"select count(*) n from {table} where case_id=?", [cid])[0]["n"] == 0, table


def test_interrupted_commits_are_redone_one_after_another_in_commit_order(database, make_case, monkeypatch):
    first = ("交易时间,付款人账号,收款人账号,交易金额,本方账号\n"
             "2026-01-01 10:00:00,000SYN-A,000SYN-B,5.00,000SYN-A\n"
             "2026-01-01 11:00:00,000SYN-A,000SYN-C,0.01,000SYN-A\n").encode()
    second = ("交易时间,付款人账号,收款人账号,交易金额,本方账号\n"
              "2026-01-01 11:00:00,000SYN-A,000SYN-C,0.01,000SYN-A\n"
              "2026-01-01 12:00:00,000SYN-A,000SYN-D,3.00,000SYN-A\n").encode()
    cid = make_case("Synthetic two interrupted commits")
    earlier = interrupted_commit(database, monkeypatch, cid, first)
    later = interrupted_commit(database, monkeypatch, cid, second)
    started = []
    real = imports.threading.Thread

    def counted(*args, **kwargs):
        started.append(kwargs.get("name"))
        return real(*args, **kwargs)

    monkeypatch.setattr(imports.threading, "Thread", counted)
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 2}
    assert len(started) == 1  # one worker, serial
    results = [poll(cid, iid)["result"] for iid in (earlier, later)]
    # As uninterrupted: the shared row belongs to the first commit, the second sees it as a duplicate.
    assert [(item["ok"], item["rows_dup"]) for item in results] == [(2, 0), (1, 1)]


def test_resumed_and_interrupted_imports_have_their_own_diagnostic_codes(database, make_case, monkeypatch):
    cid = make_case()
    redone = interrupted_commit(database, monkeypatch, cid)
    waiting = upload(cid)["import_id"]
    database.x("update import_sessions set stage='parsing',owner_token='previous-process' where import_id=?", [waiting])
    imports.recover_interrupted()
    poll(cid, redone)
    recorded = [json.loads(line) for line in diagnostics.path().read_text(encoding="utf-8").splitlines()]
    events = {(entry["event"], entry.get("import_id")) for entry in recorded}
    assert ("import_resumed", redone) in events and ("import_interrupted", waiting) in events
    assert ("import_interrupted", redone) not in events


def test_on_the_desktop_a_redo_writes_only_after_the_workbench_first_screen(database, make_case, monkeypatch):
    monkeypatch.setattr(imports, "_FIRST_SCREEN_QUIET", 0.3)
    cid = make_case()
    iid = interrupted_commit(database, monkeypatch, cid)
    imports.expect_first_screen()  # the desktop host loads the workbench after the backend starts
    imports.recover_interrupted()
    time.sleep(1.0)
    # The window has not asked for its first screen yet: nothing takes the write lock.
    assert imports.progress(str(cid), iid)["stage"] in ("parsing", "importing")
    assert database.q("select count(*) n from flows where case_id=?", [cid])[0]["n"] == 0
    imports.note_request("/")
    for _ in range(3):
        time.sleep(0.15)
        imports.note_request("/api/v1/cases")  # the first screen's requests keep the redo waiting
    assert database.q("select count(*) n from flows where case_id=?", [cid])[0]["n"] == 0
    job = poll(cid, iid)
    assert (job["stage"], job["result"]["ok"]) == ("done", 2)
