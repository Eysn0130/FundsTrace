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
import threading
import time
from types import SimpleNamespace

from fastapi import UploadFile
import pytest

from app import db, diagnostics
from app.api.models import RepreviewRequest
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
# As the application's shutdown does: the background reading ends before the database closes.
db.close()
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
# As the application's shutdown does: the background reading ends before the database closes.
db.close()
'''


def run(script, runtime, tmp_path, *, crash, extra=None):
    env = {**os.environ, "FUND_DATA_DIR": str(runtime), "MPLCONFIGDIR": str(tmp_path / "mpl"),
           "FUNDS_TRACE_LICENSE_SECRET": "synthetic-resume-key-not-for-use", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONUTF8": "1", "CSV_ROWS": CSV_ROWS, "CRASH": "1" if crash else "0", **(extra or {})}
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


# The program closes while a long statement of the import runs; the host ends the process that does not
# finish closing in its time.
CLOSED = IMPORT.split("if os.environ['CRASH']=='1':")[0] + r"""
import threading
writing=threading.Event()
real_insert=db.insert_dataframe
def slow_insert(*args):
    real_insert(*args)
    writing.set()
    db.q_raw('select count(*) n from range(100000000000) t(i) where i%7=3')
db.insert_dataframe=slow_insert
imports.commit(str(cid),preview['import_id'],CommitRequest(mode=preview['mode'],mapping=preview['mapping'],mark_accounts=[]))
assert writing.wait(30)
closing=threading.Thread(target=db.close,args=(0.05,),daemon=True)
closing.start()
closing.join(2)
os._exit(79)
"""


def test_an_import_the_program_closed_over_is_redone_on_the_next_start(tmp_path):
    """Closing never ends the statement of an import: ended, it reported a failure, which no start redoes
    (review of 2026-12-24)."""
    runtime = tmp_path / "关闭 重启"
    closed = run(CLOSED, runtime, tmp_path, crash=False)
    assert closed.returncode == 79, closed.stdout + closed.stderr
    restarted = run(RESTART, runtime, tmp_path, crash=False)
    assert restarted.returncode == 0, restarted.stdout + restarted.stderr
    left = json.loads(restarted.stdout)
    assert (left["stage"], left["attempt"], left["resumed"]) == ("done", 2, True)
    assert left["counts"] == {"flows": 3, "batches": 1, "flow_sources": 3, "import_sources": 1}
    assert left["amounts"] == ["0.67", "123.45", "88.00"]


# A start after an update, stopped inside the redo: right after its preview of
# the original (probe), inside the takeover transaction, or after the takeover
# committed but before the preview's copy of the original was deleted.
KILLED_REDO = r"""
import json,os,time
from fastapi.testclient import TestClient
from app import db,license as licensing
from app.services import imports
db._start_ckpt=lambda:None
for row in db.q_raw("select import_id,request_json from import_sessions where stage in ('parsing','importing')"):
    request={**json.loads(row['request_json']),'_code_identity':'synthetic-earlier-version'}
    db.x('update import_sessions set request_json=? where import_id=?',[json.dumps(request),row['import_id']])
point=os.environ['KILL']
if point=='copy':
    imports.evidence_resolution.operation_context=lambda *args,**kwargs:os._exit(77)
elif point=='probe':
    real_upload=imports._upload_sync
    def probe(*args,**kwargs):
        real_upload(*args,**kwargs)
        os._exit(77)
    imports._upload_sync=probe
elif point=='takeover':
    real_commit=imports._commit
    def takeover(*args,**kwargs):
        if (kwargs.get('extra') or {}).get(imports._RESUMED_UPDATED):
            real_commit(*args,**kwargs)
            os._exit(77)
        return real_commit(*args,**kwargs)
    imports._commit=takeover
else:
    real_purge=imports.purge_deleted_case_uploads
    def purge(*args,**kwargs):
        if db.q_raw('select count(*) n from import_file_gc')[0]['n']:
            os._exit(77)
        return real_purge(*args,**kwargs)
    imports.purge_deleted_case_uploads=purge
licensing.machine_code=lambda:'SYNTHETIC-RESUME-TEST'
licensing.save_key(licensing.issue(licensing.machine_code()))
from app.main import app
with TestClient(app) as client:
    time.sleep(50)
"""

# The next start, and what it leaves: sessions, files and money.
LEFT = r"""
import json,time
from fastapi.testclient import TestClient
from app import db,license as licensing
from app.services import imports
db._start_ckpt=lambda:None
state=json.loads((db.DATA_DIR/'control.json').read_text())
licensing.machine_code=lambda:'SYNTHETIC-RESUME-TEST'
licensing.save_key(licensing.issue(licensing.machine_code()))
from app.main import app
with TestClient(app) as client:
    time.sleep(0.5)
    listed=[(row['import_id'],row['stage'],row['error_code']) for row in client.get(f"/api/v1/cases/{state['case_id']}/imports").json()['items']]
print(json.dumps({'listed':listed,'sessions':[row['import_id'] for row in db.q_raw('select import_id from import_sessions')],
                  'files':sorted(path.name for path in imports._directory().iterdir()),
                  'queued':db.q_raw('select count(*) n from import_file_gc')[0]['n'],
                  'staged':db.q_raw('select count(*) n from import_upload_staging')[0]['n'],
                  'flows':db.q_raw('select count(*) n from flows')[0]['n'],'batches':db.q_raw('select count(*) n from batches')[0]['n']}))
db._con.close()
db._con=None
"""


@pytest.mark.parametrize("point", ["copy", "probe", "takeover", "after"])
def test_a_stop_inside_a_redo_after_an_update_leaves_no_session_copy_or_money(tmp_path, point):
    runtime = tmp_path / f"更新后 {point}"
    assert run(IMPORT, runtime, tmp_path, crash=True).returncode == 79
    env = {"KILL": point}
    killed = run(KILLED_REDO, runtime, tmp_path, crash=False, extra=env)
    assert killed.returncode == 77, killed.stdout + killed.stderr
    left = run(LEFT, runtime, tmp_path, crash=False)
    assert left.returncode == 0, left.stdout + left.stderr
    state = json.loads((runtime / "control.json").read_text())
    iid = state["import_id"]
    assert json.loads(left.stdout) == {
        "listed": [[iid, "error", "import_interrupted"]], "sessions": [iid], "files": [f"{iid}.csv"], "queued": 0,
        "staged": 0, "flows": 0, "batches": 0}


# A user's own upload stopped after its original was written, before its session committed.
UPLOAD_STOPPED = r"""
import asyncio,io,json,os
from fastapi import UploadFile
from app import db
from app.services import imports
db._start_ckpt=lambda:None
cid=db.q("insert into cases(name) values ('Synthetic upload stopped') returning id")[0]['id']
(db.DATA_DIR/'control.json').write_text(json.dumps({'case_id':str(cid),'import_id':''}))
imports.evidence_resolution.operation_context=lambda *args,**kwargs:os._exit(77)
asyncio.run(imports.upload(str(cid),UploadFile(file=io.BytesIO(os.environ['CSV_ROWS'].encode()),filename='合成 上传.csv')))
"""


def test_a_stop_after_an_upload_wrote_its_original_leaves_no_file(tmp_path):
    runtime = tmp_path / "上传中断"
    stopped = run(UPLOAD_STOPPED, runtime, tmp_path, crash=False)
    assert stopped.returncode == 77, stopped.stdout + stopped.stderr
    assert [path.suffix for path in (runtime / "uploads").iterdir()] == [".csv"]  # the original was written
    left = run(LEFT, runtime, tmp_path, crash=False)
    assert left.returncode == 0, left.stdout + left.stderr
    assert json.loads(left.stdout) == {"listed": [], "sessions": [], "files": [], "queued": 0, "staged": 0,
                                       "flows": 0, "batches": 0}


def test_a_purge_while_an_upload_is_in_flight_leaves_its_original(database, make_case, monkeypatch):
    cid = make_case()
    real = imports.evidence_resolution.operation_context
    seen = []

    def meanwhile(*args, **kwargs):
        if not seen:  # the original is written, its session not yet committed
            seen.append(sorted(path.name for path in imports._directory().iterdir()))
            imports.purge_deleted_case_uploads()  # as another case's deletion would
            imports.recover_staged_uploads()  # only an earlier run's leftovers
        return real(*args, **kwargs)

    monkeypatch.setattr(imports.evidence_resolution, "operation_context", meanwhile)
    iid = upload(cid)["import_id"]
    assert seen == [[f"{iid}.csv"]]
    assert imports._path(iid, ".csv").is_file()
    assert database.q("select count(*) n from import_upload_staging")[0]["n"] == 0
    assert database.q("select count(*) n from import_file_gc")[0]["n"] == 0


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
    monkeypatch.setattr(imports, "_activity", {"page": None, "expected": False, "done": set()})


RESUMED_LINE = "该导入曾因程序关闭中断，重启后已用保存的原文件自动完成，未重复入账"
UPDATED_LINE = "该导入曾因程序关闭中断，重启后已按当前版本的读法用保存的原文件自动完成，未重复入账"


class _Idle:
    """A worker that never runs: started, it is not alive, and joining it returns at once."""

    def start(self):
        return None

    def join(self, timeout=None):
        return None

    def is_alive(self):
        return False


def idle_thread(**kwargs):
    """A stand-in for threading.Thread whose worker never runs (a stopped process's request)."""
    return _Idle()


def interrupted_commit(database, monkeypatch, cid, content=None):
    """A frozen commit request whose worker never ran, as left by a stopped process."""
    if content is None:
        preview = upload(cid)
    else:
        preview = asyncio.run(imports.upload(str(cid), UploadFile(filename="synthetic.csv", file=io.BytesIO(content))))
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", idle_thread)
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
    assert job["resumed_notice"] == RESUMED_LINE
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


def test_the_notice_is_given_only_once_the_redo_is_done(database, make_case, monkeypatch):
    cid = make_case()
    iid = interrupted_commit(database, monkeypatch, cid)
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", idle_thread)
        assert imports.recover_interrupted()["resumed"] == 1
    job = imports.progress(str(cid), iid)
    assert (job["stage"], job["resumed_after_restart"], job["resumed_notice"]) == ("parsing", True, None)
    [item] = imports.list_sessions(str(cid))["items"]
    assert (item["resumed_after_restart"], item["resumed_notice"]) == (True, None)


@pytest.mark.parametrize("holder", ["redo", "preview"])
def test_a_preview_while_the_preview_slot_is_held_waits_its_turn(database, make_case, monkeypatch, holder):
    # With the preview queue (F43) a preview no longer fails while a redo or
    # another preview holds the slot (previously 409 preview_busy): it waits,
    # then runs. The redo itself still takes the slot directly.
    cid = make_case()
    results = []

    def send():
        results.append(upload(cid))

    hold = imports._redo_preview() if holder == "redo" else imports._preview_lock
    with hold:
        waiting = threading.Thread(target=send, daemon=True)
        waiting.start()
        time.sleep(0.5)
        assert waiting.is_alive() and results == []
    waiting.join(30)
    assert not waiting.is_alive() and results and results[0]["import_id"]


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
    assert job["message"].endswith("；" + UPDATED_LINE) and job["resumed_notice"] == UPDATED_LINE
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


def first_screen(*paths):
    for path in paths:
        imports.note_request(path)
        imports.note_response(path)


def flow_count(database, cid):
    return database.q("select count(*) n from flows where case_id=?", [cid])[0]["n"]


def test_on_the_desktop_a_redo_writes_only_after_the_workbench_first_screen(database, make_case, monkeypatch):
    monkeypatch.setattr(imports, "_FIRST_SCREEN_LIMIT", 30.0)
    cid = make_case()
    iid = interrupted_commit(database, monkeypatch, cid)
    imports.expect_first_screen()  # the desktop host loads the workbench after the backend starts
    imports.recover_interrupted()
    time.sleep(1.0)
    # The window has not asked for its first screen yet: nothing takes the write lock.
    assert imports.progress(str(cid), iid)["stage"] in ("parsing", "importing")
    assert flow_count(database, cid) == 0
    first_screen("/", "/api/cases")
    time.sleep(0.5)
    assert flow_count(database, cid) == 0  # the case statistics are still on their way
    first_screen(f"/api/stats")
    job = poll(cid, iid)
    assert (job["stage"], job["result"]["ok"]) == ("done", 2)


def test_a_page_that_keeps_polling_does_not_hold_the_redo_back(database, make_case, monkeypatch):
    monkeypatch.setattr(imports, "_FIRST_SCREEN_LIMIT", 30.0)
    cid = make_case()
    iid = interrupted_commit(database, monkeypatch, cid)
    imports.expect_first_screen()
    stop = threading.Event()

    def polling():
        while not stop.is_set():
            imports.note_request(f"/api/v1/cases/{cid}/imports")
            time.sleep(0.05)

    poller = threading.Thread(target=polling, daemon=True)
    poller.start()
    try:
        imports.recover_interrupted()
        first_screen("/", "/api/cases", "/api/stats")
        job = poll(cid, iid)  # within 10 s, far below the 30 s cap
        assert job["stage"] == "done"
    finally:
        stop.set()
        poller.join()


def test_the_installed_identity_comes_from_the_build_manifest(tmp_path, monkeypatch):
    from app import code_identity
    built = code_identity.build_manifest()
    # A source run and the build that packages it agree on the identity.
    assert code_identity.load() == built and built["version"] and len(built["sources"]) == 64
    # The installed backend has no sources and no desktop/package.json.
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    def started():
        """The identity a new process of the installed app computes."""
        monkeypatch.setattr(imports, "_code_identity", None)
        return imports.code_identity()

    manifest = tmp_path / code_identity.MANIFEST
    manifest.write_text(json.dumps({"version": "0.2.0", "sources": "1" * 64}), encoding="utf-8")
    first = started()
    assert started() == first
    manifest.write_text(json.dumps({"version": "0.2.1", "sources": "1" * 64}), encoding="utf-8")
    upgraded = started()
    assert upgraded != first
    manifest.write_text(json.dumps({"version": "0.2.1", "sources": "2" * 64}), encoding="utf-8")
    assert started() not in (first, upgraded)
    # Unreadable: never an empty identity shared by every version; each start differs.
    for broken in (None, "{}", json.dumps({"version": "", "sources": "1" * 64})):
        manifest.unlink(missing_ok=True)
        if broken is not None:
            manifest.write_text(broken, encoding="utf-8")
        unknown = started()
        assert unknown not in (first, upgraded) and started() != unknown


def test_after_an_update_a_reference_choice_conflict_waits_for_the_user(database, make_case, monkeypatch):
    cid = make_case("Synthetic import the new reading finds a reference choice in")
    iid = interrupted_commit(database, monkeypatch, cid)
    tamper_identity(database, iid)
    # The new version reads a reference choice in the original, as a fresh upload would show it.
    real_parse, real_result = imports._parse, imports._preview_result

    def parse(*args, **kwargs):
        parsed = real_parse(*args, **kwargs)
        if (plan := parsed[0].attrs.get("table_plan")) is not None:
            plan["_reference_choice_conflict"] = True
        return parsed

    monkeypatch.setattr(imports, "_parse", parse)
    monkeypatch.setattr(imports, "_preview_result",
                        lambda *args, **kwargs: {**real_result(*args, **kwargs), "reference_policy_available": True})
    imports.recover_interrupted()
    job = poll(cid, iid)
    assert (job["stage"], job["error_code"]) == ("error", "import_interrupted"), job
    for table in ("flows", "batches", "flow_sources", "import_sources"):
        assert database.q(f"select count(*) n from {table} where case_id=?", [cid])[0]["n"] == 0, table
    # No second session or retained copy is left behind.
    assert [row["import_id"] for row in database.q_raw("select import_id from import_sessions where case_id=?", [cid])] == [iid]


def test_after_an_update_a_mapping_the_user_chose_waits_for_the_user(database, make_case, monkeypatch):
    cid = make_case("Synthetic import mapped by hand")
    preview = upload(cid)
    # The user reads the payer column as the own account, not the column the automatic preview proposes.
    chosen = {**preview["mapping"], "self_account": "付款人账号"}
    chosen = imports.repreview(str(cid), preview["import_id"], RepreviewRequest(mode=preview["mode"], mapping=chosen))["mapping"]
    assert chosen != preview["mapping"]
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", idle_thread)
        submitted = SimpleNamespace(mode=preview["mode"], mapping=chosen, self_accounts=[], mark_accounts=None)
        assert imports.commit(str(cid), preview["import_id"], submitted)["started"]
    iid = preview["import_id"]
    database.x("update import_sessions set owner_token='previous-process' where import_id=?", [iid])
    tamper_identity(database, iid)
    imports.recover_interrupted()
    job = poll(cid, iid)
    assert (job["stage"], job["error_code"]) == ("error", "import_interrupted"), job
    assert flow_count(database, cid) == 0


def test_after_an_update_the_new_preview_does_not_hold_the_write_lock(client, database, make_case, monkeypatch):
    cid = make_case()
    iid = interrupted_commit(database, monkeypatch, cid)
    tamper_identity(database, iid)
    reading, release = threading.Event(), threading.Event()
    real = imports.table_import._amount_field

    def slow(*args, **kwargs):
        if not reading.is_set():
            reading.set()
            release.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(imports.table_import, "_amount_field", slow)
    try:
        imports.recover_interrupted()
        assert reading.wait(10)  # the new version is reading the original
        started = time.monotonic()
        assert client.get("/api/cases").status_code == 200
        with db.transaction():
            pass
        assert time.monotonic() - started < 2.0
    finally:
        release.set()
    assert poll(cid, iid)["stage"] == "done"


def test_a_staged_upload_this_version_cannot_name_does_not_stop_the_start(database):
    """A later version's suffix (or a foreign ID) left by a stopped upload, then a downgrade: on 04291c8
    recover_staged_uploads raised ServiceError on the startup path and the application did not open."""
    with database.transaction():
        database.x("insert into import_upload_staging(import_id,suffix,run_id,created_at) values (?,?,?,?)",
                   ["a" * 32, ".xlsm", "earlier-run", imports._now()])
        database.x("insert into import_upload_staging(import_id,suffix,run_id,created_at) values (?,?,?,?)",
                   ["../outside", ".csv", "earlier-run", imports._now()])
    imports.recover_interrupted()
    assert database.q("select count(*) n from import_upload_staging")[0]["n"] == 2  # kept, never acted on
    assert database.q("select count(*) n from import_file_gc")[0]["n"] == 0
