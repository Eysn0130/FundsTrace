"""The Agent's read-only copy of a large case is built within the shipped memory budget, and holds what it always held."""
import pytest

from app import account_identity, analysis_snapshot
from app.services import case_database


def recorded_case(database, make_case, count):
    """Records of several files, a tenth supported twice, whose events, folds and pending groups lie far apart."""
    cid = make_case("Synthetic recorded case")
    database.x("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,row_kind,parser_version,mapping_json,sheet)
        select 'SYN-'||n,?,'SYN-'||n||'.csv','',1,'append','table_record','SYN','{}','' from range(7) r(n)""", [cid])
    database.x("""insert into import_members(case_id,source_id,member_path,role,sha256,size_bytes,encoding,row_count)
        select case_id,source_id,'SYN 成员 '||n,'data','',1,'utf-8',1 from import_sources, range(2) r(n) where case_id=?""", [cid])
    database.x("insert into import_source_operations select case_id,source_id,null,source_id<>'SYN-5' from import_sources where case_id=? and source_id<>'SYN-3'", [cid])
    database.x(f"""insert into flows(id,case_id,trade_time,payer_account,payee_account,self_account,payer_name,payee_name,self_name,amount,currency,balance,trade_no,summary)
        select n*5,?,case when n%9>0 then timestamp '2024-01-01'+(n*7919%{count})*interval '37 second' end,
            case when n%2=0 then a else b end,case when n%2=0 then b else a end,a,'SYN 付款','SYN 收款','SYN 本方',
            (n*104729%9000000+100)/100.0,case when n%50=0 then '' else 'CNY' end,case when n%4>0 then n/7.0 end,
            'SYN'||(n*31+100000000),case n%6 when 0 then null when 1 then '' when 2 then 'nan' when 3 then 'None' else 'SYN 摘要 '||n end
        from (select n,'SYN-A'||n%5 a,'SYN-P'||n%23 b from range(1,{count}+1) r(n))""", [cid])
    # Of the seven files the first holds half of the records; a few of each were not taken, or taken back.
    for support, chosen, disposition in ((0, "true", "imported"), (1, "n%10=0", "duplicate")):
        database.x(f"""insert into import_records(case_id,source_id,record_no,member_path,source_row,record_key,disposition,reason_code,details_json)
            select ?,'SYN-'||case when n%2=0 then {support} else (n+{support})%4 end,n*2+{support},'SYN 成员 '||n//40%2,n+1,'',
                '{disposition}','transaction_valid','{{}}' from range(1,{count}+1) r(n) where {chosen}""", [cid])
        database.x(f"""insert into flow_sources(case_id,source_id,source_row,flow_id,disposition)
            select case_id,source_id,record_no,record_no//2*5,disposition from import_records where case_id=? and disposition='{disposition}'""", [cid])
    database.x(f"""insert into import_records(case_id,source_id,record_no,member_path,source_row,record_key,disposition,reason_code,details_json)
        select ?,'SYN-'||n%7,{count}*2+100+n*2,'SYN 成员 0',{count}+n,'',case when n%3=0 then 'removed' else 'review' end,'SYN','{{}}' from range(14) r(n)""", [cid])
    half = count // 2
    database.x(f"""insert into event_members(case_id,flow_id,event_id,status,reason,pending_group)
        select ?,n*5,case when n%20 in (1,2) then 'SYN-E'||n%{half} end,
            case n%20 when 1 then 'confirmed' when 2 then 'conflict' else 'unknown' end,'synthetic',case when n%20=3 then 'SYN-G'||n%{half} end
        from range(1,{half}*2) r(n) where n%20 between 1 and 4""", [cid])
    database.x("""insert into resolved_events(case_id,event_id,currency,amount,evidence_json)
        select distinct case_id,event_id,'CNY',7.5,'{}' from event_members where case_id=? and status='confirmed'""", [cid])
    database.x(f"""insert into mirror_pairs select ?,(n+{half}-{half}%20)*5,n*5,n*5,'120s' from range(1,{half}) r(n) where n%20=5""", [cid])
    database.x(f"""insert into same_side_folds select ?,n*5,(n+{half}-{half}%20)*5 from range(1,{half}) r(n) where n%20=7""", [cid])
    # These rows come from no import that would have compared the books: that is done, and found nothing.
    database.x("insert into ledger_identity_state(case_id,policy) values (?,?)", [cid, account_identity.POLICY])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    database.x("checkpoint")
    return cid


def built(cid):
    snap = case_database.build(cid)
    try:
        return {table: snap.connection.execute(f"select * from {table}").fetchall() for table in case_database.TABLES}
    finally:
        snap.close()


def test_a_case_read_in_ranges_is_the_case_read_at_once(database, make_case, monkeypatch):
    """A record's event, fold and supporting originals are the same whichever records are read together with it."""
    cid = recorded_case(database, make_case, 400)
    monkeypatch.setattr(case_database, "STRETCH", 10**9)
    whole = built(cid)
    for size in (37, 200):
        monkeypatch.setattr(case_database, "STRETCH", size)
        assert built(cid) == whole
    ledger = whole["ledger_rows"]
    assert [row[2] for row in ledger] == [n * 5 for n in range(1, 401)]
    assert [row[:2] for row in whole["source_records"]] == sorted(row[:2] for row in whole["source_records"])
    for table in ("pending_members", "pairs_known"):
        assert [row[0] for row in whole[table]] == sorted(row[0] for row in whole[table]) != []


def test_a_large_case_is_built_within_the_budget_of_its_size(database, make_case, monkeypatch):
    """One and a half million records took between 6 and 10 GiB of the 2 GiB the product has."""
    cid = recorded_case(database, make_case, 60_000)
    monkeypatch.setattr(case_database, "STRETCH", 8192)
    connection = database.con()
    before, threads = database._current_limit(connection), database.q_raw("select current_setting('threads') n")[0]["n"]
    try:
        connection.execute("set threads=4")
        database._set_memory_limit(connection, 160 * 1024**2)
        snap = case_database.build(cid)
    finally:
        connection.execute(f"set threads={threads}")
        database._set_memory_limit(connection, before)
    try:
        assert snap.rows["ledger_rows"] == 60_000 and snap.rows["source_records"] > 60_000
    finally:
        snap.close()
