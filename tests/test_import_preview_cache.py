"""Public import boundaries for an optional, single-owner pure preview cache."""
import datetime as dt
from decimal import Decimal
import hashlib
import io
import os
from pathlib import Path
import stat
import time
from types import SimpleNamespace

import pytest

from app import import_preview_cache as cache, import_staging, importer, table_archive
from app.services import imports
from test_folder_evidence import complete, preview, transaction
from test_table_cancellations import source
from test_import_chunk_transactions import snapshot
from test_automatic_table_import import preview as standalone_preview


@pytest.fixture(autouse=True)
def isolated_cache():
    cache.discard()
    yield
    cache.discard()


def view(client, cid, number='SYN-CACHE1'):
    return preview(client, cid, [('rows.csv', source([transaction(**{
        '交易流水号': number, '交易时间': '2026-01-01 10:00:00.123456', '交易金额': '100.01'})])[0])], scope_bank=None)


def no_parse(*args, **kwargs):
    raise AssertionError('a sealed pure preview should be reused')


def standalone_content(kind):
    rows = [["交易流水号", "date", "payer_account", "payee_account", "amount", "currency"],
            ["SYN-CACHE-ONE1", "2026-01-01 10:00:00.123456", "000001", "SYN-B", "1.01", "CNY"],
            ["SYN-CACHE-TWO1", "2026-01-02 10:00:00.123456", "000001", "SYN-C", "2.03", "USD"]]
    if kind == "csv":
        import csv
        stream = io.StringIO(newline="")
        csv.writer(stream).writerows(rows)
        return stream.getvalue().encode()
    if kind == "xls":
        from xls_fixtures import workbook
        return workbook([("Synthetic transactions", rows)])
    from openpyxl import Workbook
    book = Workbook()
    for row in rows:
        book.active.append(row)
    book.active.append(["SYN-CACHE-FORMULA", "2026-01-03", "000001", "SYN-D", "=1+1", "CNY"])
    output = io.BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


@pytest.mark.parametrize("kind", ["csv", "xlsx", "xls"])
def test_public_standalone_commit_reuses_sealed_preview_and_preserves_facts_and_replay(
        client, database, make_case, monkeypatch, kind):
    cid = make_case("Synthetic standalone preview reuse")
    payload = standalone_content(kind)
    for attempt in range(2):
        v = standalone_preview(client, cid, payload, f"synthetic.{kind}")
        assert cache._slot is not None
        plan = cache._slot[1][0].attrs["table_plan"]
        assert "cancelled_rows" not in plan and "cancellations" not in plan
        store = plan["_plan_store"]
        with monkeypatch.context() as hit:
            hit.setattr(imports, "_parse", no_parse)
            job = complete(client, cid, v)
        assert job["stage"] == "done", job
        assert (job["result"]["ok"], job["result"]["rows_dup"]) == ((2, 0) if attempt == 0 else (0, 2))
        assert store._closed and cache._slot is None
        assert database.q_raw("select trade_no,trade_time,payer_account,payee_account,amount,currency from flows where case_id=? order by trade_no", [cid]) == [
            {"trade_no": "SYN-CACHE-ONE1", "trade_time": dt.datetime(2026, 1, 1, 10, 0, 0, 123456), "payer_account": "000001", "payee_account": "SYN-B", "amount": Decimal("1.01"), "currency": "CNY"},
            {"trade_no": "SYN-CACHE-TWO1", "trade_time": dt.datetime(2026, 1, 2, 10, 0, 0, 123456), "payer_account": "000001", "payee_account": "SYN-C", "amount": Decimal("2.03"), "currency": "USD"}]
        records = database.q_raw("select source_row,disposition,reason_code from import_records where case_id=? and source_id=? order by record_no", [cid, v["import_id"]])
        assert records == [{"source_row": number, "disposition": "imported" if attempt == 0 else "duplicate", "reason_code": "transaction_valid"} for number in (2, 3)] + (
            [{"source_row": 4, "disposition": "unresolved", "reason_code": "formula_value"}] if kind == "xlsx" else [])
        assert client.get(f"/api/v1/cases/{cid}/imports/{v['import_id']}").json()["result"] == job["result"]


@pytest.mark.parametrize("kind", ["cancelled_rows", "cancellations"])
@pytest.mark.parametrize("damage", ["none", "list", "foreign_owner", "wrong_kind", "added_empty", "unrepresented_data"])
def test_optional_sequence_corruption_cannot_consume_standalone_preview(
        client, database, make_case, kind, damage):
    cid = make_case("Synthetic optional cache sequence")
    v = standalone_preview(client, cid, standalone_content("csv"), "synthetic.csv")
    assert cache._slot is not None
    parsed = cache._slot[1]
    plan = parsed[0].attrs["table_plan"]
    store = plan["_plan_store"]
    other = import_staging.PlanStore()
    before = snapshot(database, cid)
    try:
        if damage == "none":
            plan[kind] = None
        elif damage == "list":
            plan[kind] = []
        elif damage == "foreign_owner":
            plan[kind] = other.sequence(kind)
        elif damage == "wrong_kind":
            plan[kind] = store.sequence("records")
        elif damage == "added_empty":
            plan[kind] = store.sequence(kind)
        else:
            store.sequence(kind).append({"_source_row": 1})
        if damage != "added_empty":
            assert cache.stamp(parsed) is None
        failed = complete(client, cid, v)
        assert failed["stage"] == "error" and failed["error_code"] == "import_integrity_failed"
        assert snapshot(database, cid) == before
        assert store._closed and cache._slot is None
    finally:
        other.close()


@pytest.mark.parametrize("kind", ["cancelled_rows", "cancellations"])
def test_removing_empty_optional_wrapper_invalidates_the_archive_seal(client, database, make_case, kind):
    cid = make_case("Synthetic removed optional wrapper")
    v = view(client, cid)
    plan = cache._slot[1][0].attrs["table_plan"]
    assert len(plan[kind]) == 0
    del plan[kind]
    before = snapshot(database, cid)
    failed = complete(client, cid, v)
    assert failed["stage"] == "error" and failed["error_code"] == "import_integrity_failed"
    assert snapshot(database, cid) == before


def test_wrong_required_sequence_kind_is_not_a_valid_seal(client, database, make_case):
    cid = make_case("Synthetic wrong required cache sequence")
    v = view(client, cid)
    parsed = cache._slot[1]
    parsed[0].attrs["table_plan"]["records"] = parsed[4]
    assert cache.stamp(parsed) is None


def test_public_commit_reuses_one_plan_and_keeps_original_receipt_and_sources(client, database, make_case, monkeypatch):
    cid = make_case('Synthetic cache round trip')
    v = view(client, cid)
    assert cache._slot is not None
    parsed = cache._slot[1]; store = parsed[0].attrs['table_plan']['_plan_store']
    with monkeypatch.context() as hit:
        hit.setattr(imports, '_parse', no_parse)
        job = complete(client, cid, v)
    assert job['stage'] == 'done', job
    assert store._closed and cache._slot is None
    rows = client.get(f'/api/v1/cases/{cid}/flows').json()
    assert rows['total'] == 1
    assert rows['items'][0]['amount'] == '100.01'
    assert rows['items'][0]['trade_time'].endswith('.123456')
    assert client.get(f"/api/v1/cases/{cid}/flows/{rows['items'][0]['id']}/sources").json()['total'] == 1
    before = snapshot(database, cid)
    response = client.post(f"/api/v1/cases/{cid}/imports/{v['import_id']}/commit", json={'mode':v['mode'], 'mapping':v['mapping']})
    assert response.status_code == 200 and response.json()['started'] is False
    assert snapshot(database, cid) == before
    package = client.get(f'/api/cases/{cid}/export')
    restored = client.post('/api/cases/import', files={'file':('synthetic.fundcase', package.content)}).json()['case_id']
    assert client.get(f'/api/v1/cases/{restored}/flows').json()['total'] == 1


@pytest.mark.parametrize('damage', ['disk', 'metadata', 'notes', 'missing'])
def test_corrupt_cached_plan_fails_before_any_case_write(client, database, make_case, damage):
    cid = make_case('Synthetic damaged cache')
    v = view(client, cid); parsed = cache._slot[1]
    plan = parsed[0].attrs['table_plan']; store = plan['_plan_store']
    path = Path(store._con.execute('pragma database_list').fetchone()[2])
    before = snapshot(database, cid)
    if damage == 'disk':
        with path.open('r+b') as stream:
            stream.seek(-1, os.SEEK_END); byte = stream.read(1); stream.seek(-1, os.SEEK_END); stream.write(bytes([byte[0] ^ 1]))
    elif damage == 'metadata':
        plan['members'][0]['sha256'] = '0' * 64
    elif damage == 'notes':
        plan['records'][0]['details']['reason'] = 'Synthetic corrupt note'
    else:
        path.unlink()
    job = complete(client, cid, v)
    assert job['stage'] == 'error', job
    assert snapshot(database, cid) == before
    assert cache._slot is None and store._closed


def test_changed_original_is_rejected_even_with_valid_cached_plan(client, database, make_case):
    cid = make_case('Synthetic source verification')
    v = view(client, cid)
    session = database.q_raw('select * from import_sessions where import_id=?', [v['import_id']])[0]
    path = imports._path(v['import_id'], session['suffix'])
    path.write_bytes(path.read_bytes() + b'Synthetic damage')
    before = snapshot(database, cid)
    result = client.post(f"/api/v1/cases/{cid}/imports/{v['import_id']}/commit", json={'mode':v['mode'], 'mapping':v['mapping']})
    assert result.status_code == 409 and result.json()['error']['code'] == 'source_changed'
    assert snapshot(database, cid) == before


@pytest.mark.parametrize('reason', ['new_preview', 'expiry', 'repreview', 'recovery', 'missing'])
def test_cache_invalidation_recomputes_without_replaying_writes(client, database, make_case, monkeypatch, reason):
    cid = make_case('Synthetic cache invalidation'); v = view(client, cid)
    parsed = cache._slot[1]; store = parsed[0].attrs['table_plan']['_plan_store']
    if reason == 'new_preview':
        view(client, make_case('Synthetic other preview'), 'SYN-OTHER')
    elif reason == 'expiry':
        cache._expire(parsed)
    elif reason == 'repreview':
        result = client.post(f"/api/v1/cases/{cid}/imports/{v['import_id']}/preview", json={'mode':v['mode'], 'mapping':v['mapping']})
        assert result.status_code == 200, result.text
    elif reason == 'recovery':
        imports.recover_interrupted()
        with database._lock:
            database._con.close(); database._con = None; database.con()
    else:
        cache.discard()
    assert store._closed
    assert client.get(f'/api/v1/cases/{cid}/flows').json()['total'] == 0
    original, calls = imports._parse, []
    def count(*args, **kwargs):
        calls.append(1); return original(*args, **kwargs)
    monkeypatch.setattr(imports, '_parse', count)
    job = complete(client, cid, v)
    assert job['stage'] == 'done' and job['result']['ok'] == 1, job
    assert calls == [1]


def test_cross_case_and_aba_do_not_consume_other_cases_cache(client, database, make_case, monkeypatch):
    first, second = make_case('Synthetic A'), make_case('Synthetic B')
    v = view(client, first); saved = cache._slot
    body = {'mode':v['mode'], 'mapping':v['mapping']}
    wrong = client.post(f"/api/v1/cases/{second}/imports/{v['import_id']}/commit", json=body)
    assert wrong.status_code in (404, 409)
    assert cache._slot is saved
    assert client.get(f'/api/v1/cases/{second}/flows').json()['total'] == 0
    monkeypatch.setattr(imports, '_parse', no_parse)
    assert complete(client, first, v)['stage'] == 'done'
    assert client.get(f'/api/v1/cases/{second}/flows').json()['total'] == 0


def test_commit_rebinds_current_case_inside_atomic_write_and_rolls_back(client, database, make_case, monkeypatch):
    cid = make_case('Synthetic late case validation'); v = view(client, cid)
    store = cache._slot[1][0].attrs['table_plan']['_plan_store']
    before = snapshot(database, cid)
    calls = []
    original = imports._bind_table_plan
    def revalidate(case_id, parsed, **kwargs):
        calls.append(case_id)
        original(case_id, parsed, **kwargs)
        raise imports.ServiceError(409, 'evidence_context_overlap', 'Synthetic late conflict')
    with monkeypatch.context() as hit:
        hit.setattr(imports, '_parse', no_parse)
        hit.setattr(imports, '_bind_table_plan', revalidate)
        job = complete(client, cid, v)
    assert calls == [cid] and job['stage'] == 'error'
    assert job['error_code'] == 'evidence_context_overlap'
    assert snapshot(database, cid) == before and store._closed
    assert complete(client, cid, v)['stage'] == 'done'


def test_failed_writer_does_not_keep_cache_or_partial_facts(client, database, make_case, monkeypatch):
    cid = make_case('Synthetic cached rollback'); v = view(client, cid)
    before = snapshot(database, cid)
    original = importer.commit_rows
    def fail(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError('Synthetic failure after source and flow writes')
    monkeypatch.setattr(importer, 'commit_rows', fail)
    job = complete(client, cid, v)
    assert job['stage'] == 'error' and cache._slot is None
    assert snapshot(database, cid) == before


def test_expired_upload_cleanup_releases_registered_cache(client, database, make_case):
    cid = make_case('Synthetic expired preview'); v = view(client, cid)
    store = cache._slot[1][0].attrs['table_plan']['_plan_store']
    result = imports.cleanup_uploads(cid, now=imports._now() + dt.timedelta(days=8), dry_run=False)
    assert result['deleted'] == 1 and store._closed and cache._slot is None
    assert client.get(f'/api/v1/cases/{cid}/flows').json()['total'] == 0


def test_what_the_case_wrote_into_a_preview_is_not_reused(client, database, make_case, monkeypatch):
    cid = make_case('Synthetic impure preview')
    original = imports._bind_table_plan
    outcomes = iter(('Synthetic outcome at the preview', 'Synthetic outcome at the commit'))
    def change(case_id, parsed, **kwargs):
        record = parsed[0].attrs['table_plan']['records'][0]
        assert 'Synthetic outcome' not in str(record['details'])
        original(case_id, parsed, **kwargs)
        record = parsed[0].attrs['table_plan']['records'][0]
        record['details']['reason'] = next(outcomes)
    monkeypatch.setattr(imports, '_bind_table_plan', change)
    preview = view(client, cid)
    assert 'Synthetic outcome' not in str(cache._slot[1][0].attrs['table_plan']['records'][0]['details'])
    monkeypatch.setattr(imports, '_parse', no_parse)
    assert complete(client, cid, preview)['stage'] == 'done'
    details = database.q_raw('select details_json from import_records where case_id=?', [cid])[0]['details_json']
    assert 'at the commit' in details and 'at the preview' not in details


def test_withdrawal_between_preview_and_commit_is_revalidated(client, database, make_case, monkeypatch):
    cid = make_case('Synthetic withdrawal before cached commit')
    old = complete(client, cid, view(client, cid, 'SYN-OLD1'))
    assert old['stage'] == 'done'
    v = view(client, cid, 'SYN-NEW1'); assert cache._slot is not None
    assert client.delete(f"/api/batches/{old['result']['batch_id']}", params={'case_id':cid}).status_code == 200
    assert client.get(f'/api/v1/cases/{cid}/flows').json()['total'] == 0
    with monkeypatch.context() as hit:
        hit.setattr(imports, '_parse', no_parse)
        job = complete(client, cid, v)
    assert job['stage'] == 'done' and job['result']['ok'] == 1
    rows = client.get(f'/api/v1/cases/{cid}/flows').json()
    assert rows['total'] == 1 and rows['items'][0]['trade_no'] == 'SYN-NEW1'


def test_another_import_invalidates_preview_and_commit_sees_new_facts(client, database, make_case):
    cid = make_case('Synthetic concurrent source')
    pending = view(client, cid)
    other = complete(client, cid, view(client, cid))
    assert other['stage'] == 'done'
    job = complete(client, cid, pending)
    assert job['stage'] == 'done' and job['result']['ok'] == 0 and job['result']['rows_dup'] == 1
    rows = client.get(f'/api/v1/cases/{cid}/flows').json()
    assert rows['total'] == 1
    assert client.get(f"/api/v1/cases/{cid}/flows/{rows['items'][0]['id']}/sources").json()['total'] == 2


def test_real_timer_expires_abandoned_preview(client, database, make_case, monkeypatch):
    import threading
    closed = threading.Event(); original = cache.close
    def observe(parsed):
        original(parsed); closed.set()
    monkeypatch.setattr(cache, 'close', observe)
    monkeypatch.setattr(cache, 'TTL_SECONDS', .05)
    monkeypatch.setattr(cache.write_resources, 'total_bytes', lambda: 16 * 1024 ** 3)
    cid = make_case('Synthetic abandoned preview')
    view(client, cid)
    assert closed.wait(2)
    assert cache._slot is None
    assert client.get(f'/api/v1/cases/{cid}/flows').json()['total'] == 0


def test_profile_change_and_rejected_mapping_cannot_reuse_old_plan(client, database, make_case, monkeypatch):
    cid = make_case('Synthetic changed preview settings'); v = view(client, cid)
    result = client.post(f"/api/v1/cases/{cid}/imports/{v['import_id']}/preview", json={'mode':'A', 'mapping':{}})
    assert result.status_code == 422 and cache._slot is None
    v = view(client, cid)
    with database.transaction():
        database.x('update import_sessions set request_json=? where import_id=?',
                   ['{"_table_profile":"synthetic-unsupported-profile"}', v['import_id']])
    before = snapshot(database, cid)
    result = client.post(f"/api/v1/cases/{cid}/imports/{v['import_id']}/commit", json={'mode':v['mode'], 'mapping':v['mapping']})
    # Mapping/profile validation may reject synchronously; if started, parsing
    # must reject the unsupported configuration rather than consume old facts.
    if result.status_code == 200:
        for _ in range(100):
            job = client.get(f"/api/v1/cases/{cid}/imports/{v['import_id']}").json()
            if job['stage'] == 'error':break
            time.sleep(.01)
        assert job['stage'] == 'error'
    else:
        assert result.status_code in (400, 422)
    assert snapshot(database, cid) == before


@pytest.mark.parametrize('abrupt', [False, True])
def test_process_exit_never_restores_or_replays_a_cached_preview(tmp_path, abrupt):
    import json
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    data = tmp_path / 'synthetic-process'; data.mkdir()
    env = dict(os.environ, FUND_DATA_DIR=str(data), MPLCONFIGDIR=str(tmp_path / 'mpl'),
               CACHE_EXIT_ABRUPT='1' if abrupt else '0')
    for name in ('FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE', 'FUNDS_TRACE_LICENSE_SECRET'):
        env.pop(name, None)
    prepare = r'''
import asyncio,io,json,os,zipfile
from fastapi import UploadFile
from app import db,import_preview_cache
from app.services import imports
from app.table_import import BANK_FEEDBACK_32_COLUMNS
import csv
stream=io.StringIO(newline=''); writer=csv.DictWriter(stream,fieldnames=sorted(BANK_FEEDBACK_32_COLUMNS));writer.writeheader()
writer.writerow({'交易账号':'SYN-A','交易对手账卡号':'SYN-B','交易时间':'2026-01-01 10:00:00','交易金额':'100.01','交易币种':'CNY','收付标志':'出','交易是否成功':'1','交易流水号':'SYN-CACHE1'})
content=io.BytesIO()
with zipfile.ZipFile(content,'w') as archive:archive.writestr('rows.csv',stream.getvalue().encode())
cid=db.q("insert into cases(name) values ('Synthetic process cache') returning id")[0]['id']
v=asyncio.run(imports._upload(str(cid),UploadFile(file=io.BytesIO(content.getvalue()),filename='synthetic.zip'),'v1',resolve_evidence=True))
assert import_preview_cache._slot is not None
(db.DATA_DIR/'control.json').write_text(json.dumps({'case_id':str(cid),'view':v}))
db.close()
if os.environ['CACHE_EXIT_ABRUPT']=='1':os._exit(0)
'''
    recover = r'''
import json,time
from fastapi.testclient import TestClient
from app import db,import_preview_cache
from app.main import app
state=json.loads((db.DATA_DIR/'control.json').read_text());cid=state['case_id'];v=state['view'];url=f"/api/v1/cases/{cid}/imports/{v['import_id']}"
assert import_preview_cache._slot is None
with TestClient(app) as client:
 response=client.get(url)
 assert response.status_code==404 and response.json()['error']['code']=='import_job_not_found'
 assert db.q_raw('select stage from import_sessions where import_id=?',[v['import_id']])[0]['stage']=='ready'
 assert client.get(f'/api/v1/cases/{cid}/flows').json()['total']==0
 assert client.post(url+'/commit',json={'mode':v['mode'],'mapping':v['mapping']}).status_code==200
 for _ in range(6000):
  job=client.get(url).json()
  if job['stage'] in ('done','error'):break
  time.sleep(.01)
 assert job['stage']=='done',job
 assert client.get(f'/api/v1/cases/{cid}/flows').json()['total']==1
print('synthetic restart verified')
db.close()
'''
    first = subprocess.run([sys.executable, '-c', prepare], cwd=root, env=env, capture_output=True, text=True, timeout=30)
    assert first.returncode == 0, first.stderr
    original_hashes = {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (data/'uploads').glob('*') if p.is_file()}
    assert original_hashes
    if not abrupt:
        assert not list(data.glob('funds-trace-plan-*'))
    foreign = data / 'funds-trace-plan-foreign'
    foreign.mkdir()
    (foreign / 'plan.sqlite').write_bytes(b'')
    (foreign / 'notes.txt').write_text('synthetic')
    second = subprocess.run([sys.executable, '-c', recover], cwd=root, env=env, capture_output=True, text=True, timeout=30)
    assert second.returncode == 0, second.stderr
    # What the first process left is gone; a directory that holds anything else stays.
    assert list(data.glob('funds-trace-plan-*')) == [foreign] and len(list(foreign.iterdir())) == 2
    assert 'synthetic restart verified' in second.stdout
    assert {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (data/'uploads').glob('*') if p.is_file()} == original_hashes


class Volume:
    """What os.stat and os.fstat tell of a scratch file on a volume that rounds times or renumbers files."""

    def __init__(self, monkeypatch, *, seconds=0, renumbers=False):
        self.calls, self.on_call = 0, None
        real_stat, real_fstat = os.stat, os.fstat

        def told(value):
            fields = {name: getattr(value, name) for name in ("st_mode", "st_dev", "st_ino", "st_size", "st_mtime_ns")}
            self.calls += 1
            if seconds and self.calls % 3 != 1:
                fields["st_mtime_ns"] -= fields["st_mtime_ns"] % (seconds * 10 ** 9) + 1
            if renumbers:
                fields["st_ino"] += self.calls
            if self.on_call:
                self.on_call(self.calls)
            return SimpleNamespace(**fields)

        def scratch(path):
            return "funds-trace-plan-" in str(path)

        def fstat(number):
            value = real_fstat(number)
            return told(value) if stat.S_ISREG(value.st_mode) else value
        monkeypatch.setattr(cache.os, "fstat", fstat)
        monkeypatch.setattr(cache.os, "stat", lambda path, **options: (
            told(real_stat(path, **options)) if scratch(path) else real_stat(path, **options)))


def scratch_of(parsed):
    return Path(parsed[0].attrs["table_plan"]["_plan_store"]._con.execute("pragma database_list").fetchone()[2])


@pytest.mark.parametrize("volume", [{"seconds": 2}, {"renumbers": True}, {"seconds": 2, "renumbers": True}])
def test_a_volume_with_coarse_times_or_unstable_numbers_keeps_the_preview(client, make_case, monkeypatch, volume):
    cid = make_case("Synthetic preview on another volume")
    with monkeypatch.context() as other:
        seen = Volume(other, **volume)
        v = standalone_preview(client, cid, standalone_content("csv"), "synthetic.csv")
        assert seen.calls and cache._slot is not None
        other.setattr(imports, "_parse", no_parse)
        job = complete(client, cid, v)
    assert job["stage"] == "done" and job["result"]["ok"] == 2


@pytest.mark.parametrize("volume", [{}, {"seconds": 2, "renumbers": True}])
def test_a_scratch_file_that_did_change_is_still_refused(client, database, make_case, monkeypatch, volume):
    cid = make_case("Synthetic changed scratch")
    v = standalone_preview(client, cid, standalone_content("csv"), "synthetic.csv")
    parsed = cache._slot[1]
    path = scratch_of(parsed)
    original = path.read_bytes()

    def flip(call):
        # The same length, between the two readings of one check.
        if call == 3:
            path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    with monkeypatch.context() as other:
        seen = Volume(other, **(volume or {"renumbers": True}))
        seen.on_call = flip
        with pytest.raises(ValueError, match="changed while reading"):
            cache.stamp(parsed)
        path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        before = snapshot(database, cid)
        failed = complete(client, cid, v)
    assert failed["stage"] == "error" and failed["error_code"] == "import_integrity_failed"
    assert snapshot(database, cid) == before


def test_a_scratch_file_cut_while_it_is_read_is_refused(client, make_case, monkeypatch):
    cid = make_case("Synthetic cut scratch")
    standalone_preview(client, cid, standalone_content("csv"), "synthetic.csv")
    parsed = cache._slot[1]
    path = scratch_of(parsed)
    seen = Volume(monkeypatch)
    seen.on_call = lambda call: call == 1 and os.truncate(path, path.stat().st_size - 4096)
    with pytest.raises(ValueError, match="changed while reading"):
        cache.stamp(parsed)


@pytest.fixture
def computer(monkeypatch):
    """A computer with room to spare; a test takes some of it away."""
    room = {"total": 25 * 1000 ** 3, "available": 12 * 1024 ** 3, "disk": 50 * 1024 ** 3}
    monkeypatch.setattr(cache.write_resources, "total_bytes", lambda: room["total"])
    monkeypatch.setattr(cache.write_resources, "available_bytes", lambda: room["available"])
    monkeypatch.setattr(cache.shutil, "disk_usage", lambda path: SimpleNamespace(free=room["disk"]))
    monkeypatch.setattr(cache, "TTL_SECONDS", .05)
    return room


def gone(store, seconds, path=None):
    """Whether the store is closed, and its file (``path``), which is removed a moment later, no longer there."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not (store._closed and (path is None or not Path(path).exists())):
        time.sleep(.01)
    return store._closed and (path is None or not Path(path).exists())


def test_a_computer_with_room_keeps_the_preview_for_the_time_it_is_read(client, database, make_case, monkeypatch, computer):
    cid = make_case("SYN kept while it is read")
    preview = view(client, cid)
    store = cache._slot[1][0].attrs["table_plan"]["_plan_store"]
    assert not gone(store, .5)
    monkeypatch.setattr(imports, "_parse", no_parse)
    assert complete(client, cid, preview)["stage"] == "done"
    assert store._closed and cache._slot is None


@pytest.mark.parametrize("short,value", [("total", 16 * 1024 ** 3), ("total", None), ("available", 5 * 1024 ** 3),
                                         ("available", None), ("disk", 5 * 1024 ** 3)])
def test_a_preview_is_given_up_once_the_computer_has_no_room(client, make_case, computer, short, value):
    view(client, make_case("SYN no room"))
    parsed = cache._slot[1]
    store, path = parsed[0].attrs["table_plan"]["_plan_store"], scratch_of(parsed)
    assert not gone(store, .2)
    computer[short] = value
    assert gone(store, 5, path) and cache._slot is None


def test_a_preview_nobody_confirms_is_given_up_in_the_end(client, make_case, monkeypatch, computer):
    monkeypatch.setattr(cache, "KEPT_SECONDS", .3)
    view(client, make_case("SYN never confirmed"))
    assert gone(cache._slot[1][0].attrs["table_plan"]["_plan_store"], 5) and cache._slot is None


def test_a_smaller_upload_is_kept_beside_the_larger_preview(client, make_case, monkeypatch, computer):
    monkeypatch.setattr(cache, "TTL_SECONDS", 60)
    first, second, third = make_case("SYN large"), make_case("SYN small"), make_case("SYN next")
    sizes, measure = {}, cache.os.path.getsize
    monkeypatch.setattr(cache.os.path, "getsize", lambda path: sizes.get(str(path)) or measure(path))
    large = view(client, first)
    kept = cache._slot
    sizes[str(scratch_of(kept[1]))] = 1 << 40
    view(client, second)
    passed_by = cache._beside[1][0].attrs["table_plan"]["_plan_store"]
    small = view(client, third)
    assert passed_by._closed and cache._slot is kept and cache._beside is not None
    monkeypatch.setattr(imports, "_parse", no_parse)
    assert complete(client, third, small)["stage"] == "done"
    assert cache._slot is kept and cache._beside is None
    assert complete(client, first, large)["stage"] == "done"
    assert cache._slot is None


def test_the_smaller_preview_is_kept_for_the_short_time_only(client, make_case, monkeypatch, computer):
    sizes, measure = {}, cache.os.path.getsize
    monkeypatch.setattr(cache.os.path, "getsize", lambda path: sizes.get(str(path)) or measure(path))
    view(client, make_case("SYN large"))
    kept = cache._slot[1]
    sizes[str(scratch_of(kept))] = 1 << 40
    view(client, make_case("SYN small"))
    deadline = time.monotonic() + 5
    while cache._beside is not None and time.monotonic() < deadline:
        time.sleep(.01)
    assert cache._beside is None and cache._slot[1] is kept


@pytest.mark.parametrize("room", [True, False])
def test_reading_another_file_gives_the_preview_up_only_without_room(client, make_case, monkeypatch, computer, room):
    monkeypatch.setattr(cache, "TTL_SECONDS", 60)
    view(client, make_case("SYN waiting"))
    store = cache._slot[1][0].attrs["table_plan"]["_plan_store"]
    if not room:
        computer["available"] = 0
    cache.make_way()
    assert store._closed is not room


def test_deleting_the_case_removes_the_kept_reading(client, make_case, computer):
    cid = make_case("SYN deleted")
    view(client, cid)
    path = scratch_of(cache._slot[1])
    assert client.delete(f"/api/cases/{cid}").status_code == 200
    assert cache._slot is None and not path.exists()


def test_the_start_removes_only_scratch_nobody_uses(database, tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DATA_DIR", tmp_path)
    left = [tmp_path / "funds-trace-plan-left", tmp_path / "funds-trace-binding-left"]
    for folder, name in zip(left, ("plan.sqlite", "lookup.sqlite")):
        folder.mkdir()
        (folder / name).write_bytes(b"synthetic")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "plan.sqlite").write_bytes(b"synthetic")
    (tmp_path / "funds-trace-plan-link").symlink_to(elsewhere, target_is_directory=True)
    store = import_staging.PlanStore()
    try:
        remove = os.rmdir
        with monkeypatch.context() as refused:
            refused.setattr(os, "rmdir", lambda path: (_ for _ in ()).throw(PermissionError("synthetic")))
            import_staging.remove_left_scratch()
        assert all(folder.is_dir() for folder in left)
        import_staging.remove_left_scratch()
        assert not any(folder.exists() for folder in left) and os.rmdir is remove
        assert (elsewhere / "plan.sqlite").exists() and (tmp_path / "funds-trace-plan-link").is_symlink()
        assert Path(store._con.execute("pragma database_list").fetchone()[2]).exists()
    finally:
        store.close()
    with monkeypatch.context() as refused:
        refused.setattr(os, "scandir", lambda path: (_ for _ in ()).throw(PermissionError("synthetic")))
        import_staging.remove_left_scratch()


def test_a_preview_with_a_pdf_not_read_to_its_end_is_read_again(client, make_case, monkeypatch, computer):
    monkeypatch.setattr(imports, "pdf_cut_short", lambda request: True)
    view(client, make_case("SYN cut short"))
    assert cache._slot is None
