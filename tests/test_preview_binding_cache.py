"""Public pure-plan cache admission with cancellation and auxiliary evidence."""
import hashlib
import io
import json
from pathlib import Path
import zipfile

import pytest

from app import import_preview_cache as cache, import_staging, table_archive
from app.services import imports
from test_folder_evidence import account, complete, preview, table
from test_table_cancellations import round_trip, source, transaction


@pytest.fixture(autouse=True)
def isolated_cache():
    cache.discard()
    yield
    cache.discard()


def members(cancelled, *, conflicting=False):
    rows = round_trip()
    for row, tail in zip(rows, ('100000', '100001', '100002')):
        row['交易时间'] = '2026-01-01 10:00:00.' + tail
    ordinary = transaction(**{'交易流水号':'SYN-OTHER1', '交易金额':'10.03', '交易余额':'',
        '交易币种':'USD', '收付标志':'入', '交易时间':'2026-01-01 10:00:01.123456'})
    if not cancelled:
        rows = rows[:1]
    rows.append(ordinary)
    if conflicting:
        for row in rows:
            row['IP地址'] = row['摘要说明']
        rows[1]['IP地址'] = 'Synthetic historical alternate summary'
    return [('SYN-REQUEST/Synthetic bank交易明细信息.csv', source(rows)[0]),
        ('accounts.csv', table('account',[account(number='SYN-OWN',card='')])),
        ('children.csv', table('subaccount',[{'银行名称':'Synthetic bank','开户账号':'SYN-PARENT','子账户账号':'SYN-OWN'}])),
        ('manifest.csv', table('task',[{'请求单号':'SYN-REQUEST','银行名称':'Synthetic bank'}]))]


def observe(monkeypatch):
    """Read scalars/hashes only after the existing stamp; never call it extra."""
    observations = {'retain':[], 'take':[], 'key_fields_equal':[], 'parse_calls':0,
                    'stamp_equal':[], 'file_equal':[], 'metadata_equal':[], 'items_equal':[],
                    'lookup_rows':[], 'namespaces':[]}
    snapshots, key_hashes = [], []
    def digest(value):
        return hashlib.sha256(import_staging._encode_value(value)).digest()
    original_stamp, original_retain, original_take, original_parse = cache.stamp, cache.retain, cache.take, imports._parse
    def stamped(parsed):
        result = original_stamp(parsed)
        frame,sheet,mode,mapping,rows,stats = parsed
        plan = frame.attrs.get('table_plan')
        if result is None or plan is None:
            return result
        store = plan['_plan_store']
        kinds = ('records','rows','cancelled_rows','cancellations')
        metadata = {k:v for k,v in plan.items() if k not in (*kinds,'_plan_store','_details_pool')}
        metadata.update(_frame_columns=list(frame.columns),_sheet=sheet,_mode=mode,_mapping=mapping,
            _stats=stats,_counts=store._counts,_ends=store._ends,_member_details=store._member_details,
            _details_version=store._details_version,
            _frame_attrs={k:v for k,v in frame.attrs.items() if k!='table_plan'})
        path = Path(store._con.execute('pragma database_list').fetchone()[2])
        current = (result,hashlib.sha256(path.read_bytes()).digest(),digest(metadata),
            digest(store._con.execute('select * from items order by kind,position').fetchall()))
        if snapshots:
            for key,before,after in zip(('stamp_equal','file_equal','metadata_equal','items_equal'),snapshots[-1],current):
                observations[key].append(before==after)
        snapshots.append(current)
        observations['lookup_rows'].append(store._con.execute('select count(*) from lookup').fetchone()[0])
        observations['namespaces'].append(store._namespace)
        return result
    def retained(key,parsed,original_stamp):
        key_hashes[:] = [digest(v) for v in key]
        result = original_retain(key,parsed,original_stamp)
        observations['retain'].append(result)
        return result
    def taken(key):
        observations['key_fields_equal'].append([a==digest(b) for a,b in zip(key_hashes,key)])
        result = original_take(key)
        observations['take'].append(result is not None)
        return result
    def parsed(*args,**kwargs):
        observations['parse_calls'] += 1
        return original_parse(*args,**kwargs)
    monkeypatch.setattr(cache,'stamp',stamped)
    monkeypatch.setattr(cache,'retain',retained)
    monkeypatch.setattr(cache,'take',taken)
    monkeypatch.setattr(imports,'_parse',parsed)
    return observations


@pytest.mark.parametrize('zipped',[False,True])
@pytest.mark.parametrize('cancelled',[False,True])
def test_pure_cancellation_preview_is_reused_without_case_facts(client,database,make_case,monkeypatch,zipped,cancelled):
    cid = make_case('Synthetic binding cache')
    seen = observe(monkeypatch)
    view = preview(client,cid,members(cancelled),zipped=zipped,scope_bank=None)
    assert view['table_summary']['profile'] == table_archive.BANK_SOURCE_EVIDENCE_PROFILE
    assert view['table_summary']['accepted'] == 2
    assert view['table_summary']['cancelled'] == (2 if cancelled else 0)
    job = complete(client,cid,view)
    assert job['stage']=='done',job
    page = client.get(f'/api/v1/cases/{cid}/flows').json()
    assert page['total'] == (4 if cancelled else 2)
    assert page['funds']['observation_count'] == 2
    by_no = {r['trade_no']:r for r in page['items'] if not r['source_ledger']}
    assert set(by_no)=={'SYN-WITNESS1','SYN-OTHER1'}
    assert (by_no['SYN-WITNESS1']['amount'],by_no['SYN-WITNESS1']['currency'],by_no['SYN-WITNESS1']['trade_time']) == ('1.00','CNY','2026-01-01 10:00:00.100000')
    assert (by_no['SYN-OTHER1']['amount'],by_no['SYN-OTHER1']['currency'],by_no['SYN-OTHER1']['trade_time'],by_no['SYN-OTHER1']['balance']) == ('10.03','USD','2026-01-01 10:00:01.123456',None)
    assert (by_no['SYN-WITNESS1']['raw_payer_account'],by_no['SYN-WITNESS1']['raw_payee_account']) == ('SYN-OWN','SYN-COUNTER')
    assert (by_no['SYN-OTHER1']['raw_payer_account'],by_no['SYN-OTHER1']['raw_payee_account']) == ('SYN-COUNTER','SYN-OWN')
    print('CACHE_ADMISSION_SAFE '+json.dumps({'zipped':zipped,'cancelled':cancelled,**seen},sort_keys=True))
    assert seen['key_fields_equal'] and all(all(fields) for fields in seen['key_fields_equal'])
    assert seen['retain']==[True]
    assert seen['take']==[True]
    assert seen['parse_calls']==1


@pytest.mark.parametrize('reason', ['hit', 'expiry', 'missing'])
def test_cancellation_cache_support_withdrawal_and_package(client,database,make_case,monkeypatch,reason):
    cid = make_case('Synthetic binding lifetime')
    original = members(True)
    seen = observe(monkeypatch)
    view = preview(client,cid,original,scope_bank=None)
    if reason == 'expiry':
        cache._expire(cache._slot[1])
    elif reason == 'missing':
        cache.discard()
    first = complete(client,cid,view)
    assert first['stage'] == 'done'
    assert seen['take'] == [reason == 'hit']
    assert seen['parse_calls'] == (1 if reason == 'hit' else 2)
    repeated = preview(client,cid,original,zipped=True,scope_bank=None)
    assert cache._slot is not None
    second = complete(client,cid,repeated)
    assert second['stage'] == 'done'
    page = client.get(f'/api/v1/cases/{cid}/flows').json()
    assert page['total'] == 4 and page['funds']['observation_count'] == 2
    for row in page['items']:
        assert client.get(f"/api/v1/cases/{cid}/flows/{row['id']}/sources").json()['total'] == 2
    for result in (first['result'], second['result']):
        response = client.get(f"/api/v1/cases/{cid}/sources/{result['source_id']}/report")
        assert response.status_code == 200
        tx = [r for r in response.json()['items'] if r['member_path'] == original[0][0]]
        assert [r['source_row'] for r in tx] == [2,3,4,5]
        assert [r['disposition'] for r in tx][1:3] == ['cancelled','cancelled']
        downloaded = client.get(f"/api/v1/cases/{cid}/sources/{result['source_id']}/file")
        assert downloaded.status_code == 200
        with zipfile.ZipFile(io.BytesIO(downloaded.content)) as package:
            assert set(package.namelist()) == {name for name,_ in original}
            assert all(package.read(name) == content for name,content in original)
    saved = client.get(f'/api/cases/{cid}/export')
    restored = client.post('/api/cases/import',files={'file':('synthetic.fundcase',saved.content)})
    assert restored.status_code == 200
    new_id = restored.json()['case_id']
    new_rows = client.get(f'/api/v1/cases/{new_id}/flows').json()
    fields = ('trade_no','amount','currency','balance','trade_time','raw_payer_account','raw_payee_account')
    assert sorted(tuple(r[k] for k in fields) for r in new_rows['items']) == sorted(tuple(r[k] for k in fields) for r in page['items'])
    for result, remaining in ((first['result'],4),(second['result'],0)):
        assert client.delete(f"/api/batches/{result['batch_id']}",params={'case_id':cid}).status_code == 200
        assert client.get(f'/api/v1/cases/{cid}/flows').json()['total'] == remaining
    assert not list(Path(database.DATA_DIR).glob('funds-trace-binding-*'))


def test_real_historical_mapping_change_still_rejects_pure_plan_cache(client,database,make_case,monkeypatch):
    from test_table_cancellation_container import summary_ready, done, raw
    from test_table_currency_region_lifecycle import source_snapshot, receipt
    cid = make_case('Synthetic historical binding conflict')
    payload = members(True,conflicting=True)[0][1]
    historical = summary_ready(client,cid,payload,monkeypatch,'funds-trace-table-v19')
    old_job = done(client,cid,historical)
    before, old_source = raw(database,cid), source_snapshot(database,cid,historical['import_id'])
    seen = observe(monkeypatch)
    from test_archive_profile_upgrade import frozen_preview
    from test_folder_evidence import archive
    # Preserve the ordinary CSV's canonical member path and family. The
    # supported v19 summary mapping is a real historical interpretation;
    # no database mutation or replacement binding function manufactures it.
    view = frozen_preview(client,cid,archive([('table.csv',payload)]),monkeypatch,table_archive.MICROSECOND_PROFILE)
    assert view['table_summary']['cancelled'] == 0
    assert cache._slot is None
    assert seen['retain'] == [False]
    assert seen['metadata_equal'] == [False]
    assert seen['items_equal'] == [False]
    job = done(client,cid,view)
    assert seen['take'] == [False] and seen['parse_calls'] == 2
    assert job['result']['table_summary']['cancelled'] == 0
    assert raw(database,cid) == before
    assert source_snapshot(database,cid,historical['import_id']) == old_source
    assert receipt(client,cid,historical['import_id']) == old_job['result']
    assert not list(Path(database.DATA_DIR).glob('funds-trace-binding-*'))


@pytest.fixture
def third_row_held(monkeypatch):
    """A row listed again at the end of a table counts and is asked since the ruling of 2026-12-24, so nothing in this
    table is held by itself any more. These tests are about the plan a hold is bound to: the last row is held here."""
    from app.services import import_posting_overlap as overlap
    bind = overlap.held_rows

    def held(case, plan, rows, *args, **options):
        found = bind(case, plan, rows, *args, **options)
        return {*found, 3}

    monkeypatch.setattr(overlap, "held_rows", held)


def _terminal_preview(client, cid, *, zipped=False):
    from test_automatic_table_import import preview as upload
    from test_folder_evidence import archive
    from test_same_ledger_repeat import _file, _row

    opening = _row("10:00:00", "贷", "1000.00", "1000.00", "SYN-X")
    debit = _row("10:00:30", "借", "100.00", "900.00")
    payload = _file(opening, debit, debit)
    return (upload(client, cid, archive([("SYN.csv", payload)]), "SYN.zip") if zipped
            else upload(client, cid, payload, "SYN.csv"))


@pytest.mark.parametrize("zipped", [False, True])
def test_preview_overlap_holds_are_shown_but_only_the_pristine_plan_is_reused(
        client, database, make_case, monkeypatch, third_row_held, zipped):
    from app.services import import_posting_overlap as overlap

    cid = make_case("SYN temporary posting hold")
    observed = observe(monkeypatch)
    calls = []
    bind = overlap.held_rows

    def checked(case, plan, rows, *args, **options):
        calls.append((options["commit"], len(rows), plan["records"][2]["disposition"], overlap.HOLD in plan))
        return bind(case, plan, rows, *args, **options)

    monkeypatch.setattr(overlap, "held_rows", checked)
    view = _terminal_preview(client, cid, zipped=zipped)
    summary = view['table_summary']
    assert (summary['accepted'], summary['unresolved'], view['automatic']) == (2, 1, False)
    assert observed['retain'] == [True]
    assert observed['file_equal'] == observed['metadata_equal'] == observed['items_equal'] == [True]
    parsed = cache._slot[1]
    plan = parsed[0].attrs['table_plan']
    assert len(parsed[4]) == 3 and plan['records'][2]['disposition'] == 'accepted'
    assert not {overlap.HOLD, overlap.NUMBER_CELLS, '_card_conflict_notes', imports._HISTORY_ADMISSION} & plan.keys()
    job = complete(client, cid, view, ready=True)
    assert job['stage'] == 'done', job
    assert observed['take'] == [True] and observed['parse_calls'] == 1
    assert calls == [(False, 3, 'accepted', False), (True, 3, 'accepted', False)]
    assert (job['result']['ok'], job['result']['table_summary']['unresolved']) == (2, 1)
    records = database.q_raw('''select source_row,disposition from import_records where case_id=?
        and source_id=? order by source_row''', [cid, view['import_id']])
    assert [(r['source_row'], r['disposition']) for r in records] == [(2, 'imported'), (3, 'imported'), (4, 'unresolved')]


@pytest.mark.parametrize("limit", ["edits", "bytes"])
def test_over_budget_holds_keep_the_bound_preview_and_reparse(client, make_case, monkeypatch, third_row_held, limit):
    cid = make_case("SYN over-budget hold")
    seen = observe(monkeypatch)
    monkeypatch.setattr(import_staging, "PREVIEW_EDIT_LIMIT" if limit == "edits" else "MEMORY_PAYLOAD_BYTES", 1)
    view = _terminal_preview(client, cid)
    assert not view['automatic'] and view['table_summary']['unresolved'] == 1
    assert cache._slot is None and seen['retain'] == [False]
    job = complete(client, cid, view, ready=True)
    assert job['stage'] == 'done' and job['result']['ok'] == 2
    assert job['result']['table_summary']['unresolved'] == 1
    assert seen['take'] == [False] and seen['parse_calls'] == 2


def test_holds_cannot_hide_an_earlier_history_change(client, make_case, monkeypatch, third_row_held):
    cid = make_case("SYN history before overlap")
    history = imports._bind_table_plan_history

    def change(case_id, parsed, **options):
        matched = history(case_id, parsed, **options)
        parsed[0].attrs['table_plan']['records'][0]['details']['reason'] = 'SYN prior history'
        return matched

    monkeypatch.setattr(imports, '_bind_table_plan_history', change)
    view = _terminal_preview(client, cid)
    assert view['table_summary']['unresolved'] == 1 and cache._slot is None


@pytest.mark.parametrize("damage", ["original", "record", "metadata"])
def test_held_preview_rechecks_original_and_plan_before_any_write(client, database, make_case, third_row_held, damage):
    from test_import_chunk_transactions import snapshot

    cid = make_case("SYN sealed hold")
    view = _terminal_preview(client, cid)
    plan = cache._slot[1][0].attrs['table_plan']
    before = snapshot(database, cid)
    if damage == "original":
        path = imports._path(view['import_id'], '.csv')
        path.write_bytes(path.read_bytes().replace(b'900.00', b'999.00'))
        response = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit",
                               json={'mode': view['mode'], 'mapping': view['mapping']})
        assert response.status_code == 409 and response.json()['error']['code'] == 'source_changed'
    else:
        if damage == "record":
            plan["records"][2]["details"]["reason"] = "SYN damaged"
        else:
            plan["stats"]["accepted"] = 10
        job = complete(client, cid, view, ready=True)
        assert job['stage'] == 'error' and job['error_code'] == 'import_integrity_failed'
    assert snapshot(database, cid) == before


def test_holds_rollback_spanning_more_than_the_sqlite_page_cache_drops_all_bound_aliases(database):
    store = import_staging.PlanStore()
    try:
        records, rows = store.sequence("records"), store.sequence("rows")
        records.extend({"record_no": i, "disposition": "accepted", "details": {
            "reason": "SYN before", "note": hashlib.shake_128(str(i).encode()).hexdigest(2200)}}
            for i in range(1, 2305))
        rows.extend({"_source_row": i} for i in range(1, 2305))
        store._con.commit()
        path = Path(store._con.execute("pragma database_list").fetchone()[2])
        assert path.stat().st_size > 4 * 1024 * 1024

        def digest():
            with path.open('rb') as stream:
                return hashlib.file_digest(stream, 'sha256').digest()

        before = digest()
        plan, stats = {"rows": rows, "records": records}, {"ok": len(rows)}
        with store.preview_holds(plan, stats):
            plan["holds"] = list(range(1, 205))
            for item in records:
                item["details"]["reason"] = "SYN bound"
            rows.remove_numbers(set(plan["holds"]))
            stats["ok"] = len(rows)
            assert len(rows) == 2100 and records[0]["details"]["reason"] == "SYN bound"
            alias = records[0]["details"]
            assert digest() == before and list(path.parent.iterdir()) == [path]
        assert digest() == before and len(rows) == stats["ok"] == 2304 and "holds" not in plan
        assert store._con.execute("pragma journal_mode").fetchone()[0] == "off"
        assert store._con.execute("pragma cache_spill").fetchone()[0] > 0
        with pytest.raises(ValueError):
            alias["reason"] = "SYN stale"
        assert all(record["details"]["reason"] == "SYN before" for record in records)
    finally:
        store.close()


def test_hold_budget_counts_the_larger_replacement_before_writing(database, monkeypatch):
    store = import_staging.PlanStore()
    try:
        records = store.sequence("records")
        original = {"record_no": 1, "disposition": "accepted", "details": {"reason": "SYN short"}}
        replacement = "SYN " + hashlib.shake_128(b"synthetic replacement").hexdigest(4096)
        limit = 1024
        assert len(import_staging._encode_value(original)) < limit
        assert len(import_staging._pack_value({"reason": replacement})) > limit
        records.append(original)
        monkeypatch.setattr(import_staging, "MEMORY_PAYLOAD_BYTES", limit)
        plan = {"records": records}
        with store.preview_holds(plan, {}):
            plan["holds"] = [1]
            records[0]["details"]["reason"] = replacement
        # Over budget: keep the bound preview. No rollback can make it look pristine.
        assert plan["holds"] == [1]
        assert records[0]["details"]["reason"] == replacement
        assert store._con.execute("pragma journal_mode").fetchone()[0] == "off"
    finally:
        store.close()


def _overlapping(shape):
    """An upload whose overlap check joins rows without holding them all."""
    from test_folder_evidence import archive
    from test_same_ledger_repeat import _file, _row

    rows = [_row("10:00:00", "贷", "1000.00", "1000.00", "SYN-1"), _row("10:01:00", "借", "100.00", "900.00", "SYN-2"),
            _row("10:02:00", "贷", "50.00", "950.00", "SYN-3")]
    table = _file(*rows)
    if shape == "row listed again":
        return _file(*rows, rows[1]), "SYN.csv", None
    if shape == "table twice":
        return archive([("a.csv", table), ("b/a.csv", table)]), "SYN.zip", None
    if shape == "rows in two files":
        return archive([("a.csv", table), ("b.csv", _file(*rows[1:], _row("10:03:00", "借", "20.00", "930.00", "SYN-4")))]), "SYN.zip", None
    return _file(*rows[1:], _row("10:03:00", "借", "20.00", "930.00", "SYN-4")), "SYN-2.csv", table


@pytest.mark.parametrize("shape", ["row listed again", "table twice", "rows in two files", "rows already in the case"])
def test_a_preview_that_joins_rows_is_kept_and_commits_as_a_second_reading(client, database, make_case, monkeypatch, shape):
    from test_automatic_table_import import preview as upload

    payload, name, earlier = _overlapping(shape)

    def outcome(title, kept):
        cid = make_case(title)
        if earlier:
            assert complete(client, cid, upload(client, cid, earlier, "SYN-1.csv"), ready=True)["stage"] == "done"
        with monkeypatch.context() as patch:
            if not kept:
                patch.setattr(cache, "retain", lambda *_: False)
            seen = observe(patch)
            view = upload(client, cid, payload, name)
            job = complete(client, cid, view, ready=True)
        assert job["stage"] == "done", job
        assert (seen["retain"], seen["take"], seen["parse_calls"]) == ([kept], [kept], 1 if kept else 2)
        records = database.q_raw("""select member_path,source_row,disposition,reason_code,details_json from import_records
            where case_id=? and source_id=? order by record_no""", [cid, view["import_id"]])
        links = database.q_raw("""select s.source_row,s.disposition,f.trade_no,f.amount::varchar amount,f.balance::varchar balance
            from flow_sources s join flows f on f.case_id=s.case_id and f.id=s.flow_id
            where s.case_id=? order by s.source_id=?,s.source_row""", [cid, view["import_id"]])
        found = [view["table_summary"], view["stats"], job["result"]["table_summary"], records, links]
        return json.loads(json.dumps(found, default=str).replace(view["import_id"], "SYN"))

    assert outcome("SYN kept", True) == outcome("SYN read again", False)
