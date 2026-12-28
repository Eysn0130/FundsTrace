"""Abrupt process exits exercise DuckDB/WAL and durable import receipts."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


PREPARE = r'''
import asyncio,io,json,os,time
from pathlib import Path
from fastapi import UploadFile
from app import db
from app.api.models import CommitRequest
from app.services import imports
db._start_ckpt=lambda:None
if os.environ['LEGACY_SCHEMA']=='1':
    from app import duckdb_engine
    with duckdb_engine.connect(str(db.DB_PATH)) as old:
        old.execute('create table account_photos(case_id integer,account varchar,fname varchar,updated_at timestamp default current_timestamp,primary key(case_id,account))')
        old.execute('create table focus_nodes(case_id integer,account varchar,primary key(case_id,account))')
        old.execute("insert into focus_nodes values (0,'SYNTHETIC-LEGACY')")
cid=db.q("insert into cases(name) values ('Synthetic crash recovery') returning id")[0]['id']
csv='交易时间,付款账号,收款账号,交易金额,本方账号\n2026-01-01 10:00:00,000SYN-A,000SYN-B,123.45,000SYN-A\n'.encode()
preview=asyncio.run(imports.upload(str(cid),UploadFile(file=io.BytesIO(csv),filename='合成 流水.csv')))
state={'case_id':str(cid),'import_id':preview['import_id'],'mode':preview['mode'],'mapping':preview['mapping'],'mark_accounts':[]}
(db.DATA_DIR/'control.json').write_text(json.dumps(state))
if os.environ['CRASH_PHASE']=='during_write':
    real_insert=db.insert_dataframe
    def crash_insert(*args):
        real_insert(*args)
        os._exit(79)
    db.insert_dataframe=crash_insert
if os.environ['CRASH_PHASE']=='after_data_commit':
    # The import's own data transaction must not already say done: DuckDB can
    # show a large commit to other connections before it is durable. Exit as
    # soon as that commit returns, before completion is reported.
    from contextlib import contextmanager
    # Make even this small import take DuckDB's commit-time checkpoint path.
    db.con().execute("set checkpoint_threshold='1KB'")
    real_transaction=db.import_transaction
    @contextmanager
    def exit_after_commit(*, single_thread=False):
        outermost=not getattr(db._transaction_state,'depth',0)
        with real_transaction(single_thread=single_thread) as c:
            yield c
            if outermost:
                stage=c.execute('select stage from import_sessions where import_id=?',[preview['import_id']]).fetchone()[0]
                if stage=='done':
                    os._exit(83)
        if outermost:
            os._exit(82)
    db.import_transaction=exit_after_commit
imports.commit(str(cid),preview['import_id'],CommitRequest(mode=preview['mode'],mapping=preview['mapping'],mark_accounts=[]))
# By the clock: this import alone needs about 900 looks on an idle machine.
deadline=time.monotonic()+60
while time.monotonic()<deadline:
    job=imports.progress(str(cid),preview['import_id'])
    if job['stage']=='done':
        os._exit(80)
    if job['stage']=='error':
        raise AssertionError(job)
    time.sleep(.005)
raise AssertionError('Synthetic crash did not occur')
'''

RECOVER = r'''
import json,os,time
from fastapi.testclient import TestClient
from app import db,license as licensing
from app.api.models import CommitRequest
from app.services import imports
db._start_ckpt=lambda:None
state=json.loads((db.DATA_DIR/'control.json').read_text())
cid,iid=state['case_id'],state['import_id']
# Exercise the real application's startup recovery and case-bound HTTP view.
licensing.machine_code=lambda:'SYNTHETIC-CRASH-TEST'
licensing.save_key(licensing.issue(licensing.machine_code()))
from app.main import app
with TestClient(app) as client:
    # No user action: an interrupted commit is redone once from its retained original.
    deadline=time.monotonic()+60
    while time.monotonic()<deadline:
        response=client.get(f'/api/v1/cases/{cid}/imports/{iid}')
        assert response.status_code==200,response.text
        job=response.json()
        if job['stage'] in ('done','error'):
            break
        time.sleep(.005)
    assert client.get(f'/api/v1/cases/1/imports/{iid}').status_code==404
assert imports.recover_interrupted()=={'recovered':0,'resumed':0}
assert imports.list_sessions(cid)['items'][0]['filename']=='合成 流水.csv'
initial_stage=job['stage']
assert initial_stage=='done' and job['result']['ok']==1
request=imports.list_sessions(cid)['items'][0]['request']
assert request['mark_accounts']==[]
started=imports.commit(cid,iid,CommitRequest(**request))['started']
assert started is False
for _ in range(1000):
    job=imports.progress(cid,iid)
    if job['stage'] in ('done','error'): break
    time.sleep(.005)
assert job['stage']=='done',job
assert db.q('select count(*) n from flows')[0]['n']==1
assert db.q('select count(*) n from batches')[0]['n']==1
assert db.q('select count(*) n from flow_sources')[0]['n']==1
assert db.q('select count(*) n from main_accounts')[0]['n']==0
assert db.q_raw('select cast(amount as varchar) amount from flows')[0]['amount']=='123.45'
if os.environ['LEGACY_SCHEMA']=='1':
    assert db.q('select scale from focus_nodes where case_id=0')[0]['scale']==1.6
    assert {'crop_cx','crop_cy','crop_r'} <= {r['name'] for r in db.q("pragma table_info('account_photos')")}
print(json.dumps({'initial_stage':initial_stage,'resumed':job['resumed_after_restart'],'started':started,'final_stage':job['stage']}))
db.close()
'''

PREVIEW_CRASH = r'''
import asyncio,io,os
from fastapi import UploadFile
from app import db
from app.services import imports
db._start_ckpt=lambda:None
cid=db.q("insert into cases(name) values ('Synthetic preview interruption') returning id")[0]['id']
def interrupted_parse(*args,**kwargs):
    os._exit(81)
imports._parse=interrupted_parse
file=UploadFile(file=io.BytesIO(b'synthetic in-memory upload'),filename='synthetic.csv')
asyncio.run(imports.legacy_upload(file,cid) if os.environ['UPLOAD_SURFACE']=='legacy' else imports.upload(str(cid),file))
raise AssertionError('Synthetic parser interruption did not occur')
'''

REOPEN_PREVIEW = r'''
import json
from app import db
from app.services import imports
db._start_ckpt=lambda:None
assert imports.recover_interrupted()=={'recovered':0,'resumed':0}
assert db.q('select count(*) n from import_sessions')[0]['n']==0
assert not list((db.DATA_DIR/'uploads').glob('*')), 'Parser interruption left an unregistered original upload'
for table in ('flows','batches','main_accounts','import_sources','flow_sources'):
    assert db.q(f'select count(*) n from {table}')[0]['n']==0,table
db.close()
'''


@pytest.mark.parametrize("surface", ["v1", "legacy"])
def test_preview_parser_process_exit_never_persists_an_unregistered_original(tmp_path, surface):
    env = {**os.environ, "FUND_DATA_DIR": str(tmp_path / "synthetic-preview-exit"),
           "MPLCONFIGDIR": str(tmp_path / "mpl"), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
           "UPLOAD_SURFACE": surface}
    root = Path(__file__).resolve().parents[1]
    crashed = subprocess.run([sys.executable, "-c", PREVIEW_CRASH], cwd=root, env=env,
                             capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert crashed.returncode == 81, crashed.stdout + crashed.stderr
    reopened = subprocess.run([sys.executable, "-c", REOPEN_PREVIEW], cwd=root, env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert reopened.returncode == 0, reopened.stdout + reopened.stderr


@pytest.mark.parametrize("phase,exit_code,resumed", [("during_write", 79, True), ("after_receipt", 80, False),
                                                     ("after_data_commit", 82, False)])
@pytest.mark.parametrize("legacy_schema", [False, True], ids=["fresh", "upgraded"])
def test_real_process_interruption_and_committed_receipt_reopen(tmp_path, phase, exit_code, resumed, legacy_schema):
    runtime = tmp_path / "中文 空格 任务"
    env = {**os.environ, "FUND_DATA_DIR": str(runtime), "MPLCONFIGDIR": str(tmp_path / "mpl"),
           "FUNDS_TRACE_LICENSE_SECRET": "synthetic-crash-key-not-for-use", "CRASH_PHASE": phase,
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "LEGACY_SCHEMA": str(int(legacy_schema))}
    root = Path(__file__).resolve().parents[1]
    crashed = subprocess.run([sys.executable, "-c", PREPARE], cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert crashed.returncode == exit_code, crashed.stdout + crashed.stderr
    recovered = subprocess.run([sys.executable, "-c", RECOVER], cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert recovered.returncode == 0, recovered.stdout + recovered.stderr
    result = json.loads(recovered.stdout)
    # A write interrupted mid-commit is redone once at startup (decision P6); a committed
    # receipt only has its completion reported. Either way one batch, never two.
    assert result == {"initial_stage": "done", "resumed": resumed, "started": False, "final_stage": "done"}
