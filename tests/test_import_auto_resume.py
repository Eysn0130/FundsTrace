"""An import interrupted mid-commit is redone once from its retained original on the next start.

Maintainer decision P6 (2026-12-04): after a restart, an import whose original
is retained, whose case still exists and which had not finished is committed
again from the frozen request, with no user action. The data, receipt and
provenance still commit in one transaction, so the interrupted attempt left
nothing behind and the redo books every row exactly once. A second
interruption is not redone again: it waits for the user as before.
Synthetic rows only.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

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


def interrupted_commit(database, monkeypatch, cid):
    """A frozen commit request whose worker never ran, as left by a stopped process."""
    preview = upload(cid)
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
    assert job["message"] == "上次中断的导入已在本次启动后按留存原件自动完成"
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
