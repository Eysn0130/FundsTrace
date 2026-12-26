"""A withdrawal may not split the numbering evidence used by one review."""
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from app import mirror_pairs
from app.services import imports, trial_pair_comparison
from app.services.cases import ServiceError


def test_source_withdrawal_waits_for_all_serial_evidence_pages(database, make_case, monkeypatch):
    cid = make_case("SYN concurrent source withdrawal")
    connection = database.con()
    batch = connection.execute("insert into batches(case_id) values (?) returning id", [cid]).fetchone()[0]
    connection.execute("""insert into flows(id,case_id,batch_id,trade_no,payer_account,payee_account,self_account,amount)
        select i,?,?,case when i<=2 then 'SYN-reused-1' else 'SYN-single-'||i end,'SYN-A','SYN-B','SYN-A',i
        from range(1,2051) rows(i)""", [cid, batch])
    connection.execute("""insert into flow_sources
        select ?,'SYN-source',id,id,'imported' from flows where case_id=?""", [cid, cid])
    connection.execute("insert into import_source_operations values (?,'SYN-source',?,true)", [cid, batch])
    connection.execute("""insert into import_records select ?,'SYN-source',id,'ledger.csv',id,'SYN-'||id,
        'imported','synthetic', json_object('source_ledger_evidence',json_object('header_scope','1',
        'direction','out','source_currency','CNY','row',json_object('self_account','SYN-A','payer_account','SYN-A',
        'payee_account','SYN-B','payer_bank','SYN-bank','trade_no',trade_no,'amount',id))::varchar)::varchar
        from flows where case_id=?""", [cid, cid])
    before = mirror_pairs._Classes(cid).reused_serial_rows
    assert before == set(range(1, 2051))

    first_page, may_continue = threading.Event(), threading.Event()
    run_query = database.q_raw

    def wait_after_first_page(sql, params=None):
        rows = run_query(sql, params)
        if params and len(params) == 5 and params[1] == "SYN-source" and not first_page.is_set():
            first_page.set()
            assert may_continue.wait(10)
        return rows

    def withdraw():
        assert first_page.wait(10)
        # If the review owns the lock, continue its read before waiting for the
        # withdrawal. An unlocked review must see the completed withdrawal here.
        acquired = database._lock.acquire(blocking=False)
        if not acquired:
            may_continue.set()
        try:
            imports.withdraw_batch(str(cid), batch)
        finally:
            if acquired:
                database._lock.release()
            may_continue.set()

    monkeypatch.setattr(database, "q_raw", wait_after_first_page)
    with ThreadPoolExecutor(1) as pool:
        write = pool.submit(withdraw)
        during = mirror_pairs._Classes(cid).reused_serial_rows
        write.result()
    after = mirror_pairs._Classes(cid).reused_serial_rows

    assert during == before
    assert after == set()


def test_compare_rejects_withdrawal_before_linking_original_to_rule(database, make_case, monkeypatch):
    from test_import_tasks import body, poll, upload

    cid = make_case("SYN stale original comparison")
    preview = upload(cid)
    source = preview["import_id"]
    imports.commit(str(cid), source, body(preview))
    done = poll(cid, source)
    assert done["stage"] == "done"
    batch = int(done["result"]["batch_id"])
    records = database.q_raw("""select record_no,member_path from import_records
        where case_id=? and source_id=? and disposition='imported' order by record_no""", [cid, source])
    selection = SimpleNamespace(member_path=records[0]["member_path"], record_nos=[row["record_no"] for row in records])
    assert len(selection.record_nos) == 2
    compare_original = trial_pair_comparison._compare

    def withdraw_after_comparing(*args, **kwargs):
        result = compare_original(*args, **kwargs)
        imports.withdraw_source(str(cid), source, str(batch))
        return result

    monkeypatch.setattr(trial_pair_comparison, "_compare", withdraw_after_comparing)
    with pytest.raises(ServiceError) as changed:
        trial_pair_comparison.compare(str(cid), source, selection)
    assert (changed.value.status, changed.value.code) == (409, "source_operation_changed")
