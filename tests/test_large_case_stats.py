"""The statistics of a large case are read within the shipped memory budget, without borrowing more."""
from contextlib import nullcontext

from app import analysis_snapshot
from test_large_case_pages import ROWS, large_case


def imported_case(database, make_case):
    """``large_case`` with the import journal its records came from, a hundred of them of no amount."""
    cid = large_case(database, make_case)
    database.x("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,row_kind,parser_version,mapping_json,sheet)
        select 'SYN'||n,?,'SYN'||n||'.csv',sha256('SYN'||n),1,'append','table_record','funds-trace-table-v54','{}','' from range(1,9) r(n)""", [cid])
    database.x("""insert into import_members(case_id,source_id,member_path,role,sha256,size_bytes,encoding,row_count)
        select ?,'SYN'||n,'SYN'||n||'.csv','transaction',sha256('SYN'||n),1,'utf-8',? from range(1,9) r(n)""", [cid, ROWS // 8])
    database.x("""insert into import_records(case_id,source_id,record_no,member_path,source_row,record_key,disposition,reason_code,details_json)
        select case_id,'SYN'||(id%8+1),id//8+1,'SYN'||(id%8+1)||'.csv',id//8+2,sha256('SYN'||id),'imported','',
            json_object('synthetic',repeat('x',400)) from flows where case_id=?""", [cid])
    database.x("""insert into flow_sources(case_id,source_id,source_row,flow_id,disposition)
        select case_id,'SYN'||(id%8+1),id//8+1,id,'imported' from flows where case_id=?""", [cid])
    database.x("insert into source_ledger_index(case_id,flow_id) select case_id,id from flows where case_id=? and id%1600=0", [cid])
    database.x("update flows set amount=0 where case_id=? and id%1600=0", [cid])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    analysis_snapshot.revision(cid)
    database.x("checkpoint")
    return cid


def test_both_statistics_of_a_large_case_fit_the_budget_of_its_size(client, database, make_case, monkeypatch):
    """The older endpoint ended in an error for 1.5 million records: it counted the projected flows again
    beside the classified import records. The canvas opens with it."""
    cid = imported_case(database, make_case)
    connection = database.con()
    before, threads = database._current_limit(connection), database.q_raw("select current_setting('threads') n")[0]["n"]
    paths = ("/api/stats", {"case_id": cid}), (f"/api/v1/cases/{cid}/stats", {}), ("/api/v1/cases", {"with_counts": "true"})
    whole = [client.get(path, params=params).json() for path, params in paths]
    analysis_snapshot.invalidate(cid, refresh_source_index=False)  # The counts of the case list are kept by revision.
    try:
        connection.execute("set threads=4")
        database._set_memory_limit(connection, 352 * 1024**2)
        monkeypatch.setattr(database, "memory_headroom", lambda *_, **__: nullcontext())
        for (path, params), expected in zip(paths, whole):
            response = client.get(path, params=params)
            assert response.status_code == 200, (path, response.text)
            volatile = {"analysis_revision": None}
            assert {**response.json(), **volatile} == {**expected, **volatile}
    finally:
        connection.execute(f"set threads={threads}")
        database._set_memory_limit(connection, before)
    old, new, listed = whole
    [counts] = [item for item in listed["items"] if item["id"] == str(cid)]
    assert old["flows"] == new["flows"] == counts["flow_count"] > 0
    assert old["accounts"] == new["accounts"] == counts["account_count"] > 0
    assert old["import_coverage"] == new["import_coverage"] and old["import_coverage"]["excluded_flows"] == 0
    assert old["amount_totals"] == new["amount_totals"] and old["funds"] == new["funds"]
    # ``excluded_count`` counts before the lookups of accounts and cards: they add and drop no row.
    assert database.q_raw("""select count(*) n from (select id from effective_flows where case_id=$1) a
        full join (select id from source_effective_flows where case_id=$1) b using(id) where a.id is null or b.id is null""", [cid])[0]["n"] == 0
    assert database.q_raw("select count(*) n from effective_flows where case_id=?", [cid])[0]["n"] == old["funds"]["observation_count"]


def test_account_count_keeps_the_same_book_endpoints_in_a_bounded_read(database, make_case, monkeypatch):
    """A full rank of the postings used 600 MiB. Only the endpoints of the counted facts are needed."""
    from app.services import cases
    import test_large_case_pages as pages
    import test_large_case_stats as stats

    size = 320_000
    for module in (pages, stats):
        monkeypatch.setattr(module, "ROWS", size)
    cid = imported_case(database, make_case)
    database.x("checkpoint")
    # Each twentieth record and the next share an event. On every 1600th
    # ledger-only record its partner stands for the event. Rows 51, 151, ...
    # have already been paired with the earlier print. Count the ledger too.
    endpoints = set()
    for i in range(1, size + 1):
        if i % 100 == 51 or (i % 20 == 1 and (i - 1) % 1600):
            continue
        endpoints.update((f"SYN62230000000000{i % 400:06d}", f"SYN6217{i * 17 % 9000:08d}"))
    connection = database.con()
    limit = database._current_limit(connection)
    threads = database.q_raw("select current_setting('threads') n")[0]["n"]
    try:
        connection.execute("set threads=1")
        database._set_memory_limit(connection, 464 * 1024**2)
        monkeypatch.setattr(database, "memory_headroom", lambda *_, **__: nullcontext())
        assert cases.account_count(cid) == len(endpoints) == 8882
        assert database._current_limit(connection) == 464 * 1024**2
    finally:
        connection.execute(f"set threads={threads}")
        database._set_memory_limit(connection, limit)
