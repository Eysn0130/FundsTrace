"""A frozen request cannot select a different reading by changing readers."""
import json

import duckdb
import pytest

from app import reading_lineage as lineage
from app.services import imports, upgrade_reread
from test_cross_source_support import cold_reopen
from test_reading_lineage import LEGACY


def _sessions():
    gates = imports._current_readings()
    for key, value in gates.items():
        yield key, json.dumps({lineage.KEY: lineage.FAMILY, "_readings": {key: value + 1}})
    for key, alias in imports._LEGACY_READING_KEYS.items():
        yield alias, json.dumps({lineage.KEY: lineage.FAMILY, "_readings": gates, alias: gates[key]+1})
    yield "currency", json.dumps({imports.SOURCE_CURRENCY_INTERPRETATION_KEY:
                                  imports.SOURCE_CURRENCY_INTERPRETATION_VERSION + 1})
    yield "mixed", '{"_cell_reading_interpretation":6,"_readings":{"cell_reading":7}}'
    yield "unknown", '{"_readings":{"SYN-future":1}}'
    yield "not-versions", '{"_readings":[]}'
    yield "negative", '{"_readings":{"table_structure":-1}}'
    yield "not-integer", '{"_readings":{"balance_reading":false}}'
    yield "repeated-generation", '{"_interpretation_generation":49,"_interpretation_generation":88}'
    yield "repeated-dictionary", '{"_readings":{"table_structure":13},"_readings":{"table_structure":25}}'
    yield "repeated-policy", '{"_readings":{"amount_sign":31,"amount_sign":12}}'
    yield "non-object", '[{"_interpretation_generation":88}]'


def test_only_unambiguous_known_versions_reach_recovery():
    accepted, replayable = [], []
    with duckdb.connect(":memory:") as con:
        con.execute("create table import_sessions(request_json varchar)")
        for label, raw in _sessions():
            con.execute("delete from import_sessions")
            con.execute("insert into import_sessions values (?)", [raw])
            try:
                lineage.check_database(con)
            except lineage.IncompatibleDatabase as exc:
                assert str(exc) == lineage.INCOMPATIBLE
            else:
                accepted.append(label)
            value = json.loads(raw)
            if isinstance(value, dict) and not label.startswith("repeated-"):
                if lineage.compatible_request(value, upgrade_reread.REREAD_GENERATION):
                    replayable.append(label)
    assert not accepted and not replayable, (accepted, replayable)


def test_a_repeated_source_reading_cannot_hide_an_incompatible_version():
    with duckdb.connect(":memory:") as con:
        con.execute("create table import_sources(case_id bigint, readings_json varchar)")
        raw = '{"table_structure":"table-structure-reading-v25",' + json.dumps(LEGACY)[1:]
        con.execute("insert into import_sources values (1,?)", [raw])
        with pytest.raises(lineage.IncompatibleDatabase):
            lineage.check_database(con)


def test_matching_older_labels_still_open():
    current = imports._current_readings()
    previous = {"table_structure": 14, "cell_reading": 7, "amount_sign": 12, "unit_statement": 3}
    with duckdb.connect(":memory:") as con:
        con.execute("create table import_sessions(request_json varchar)")
        for request in ({}, {"_readings": {}}, {"_table_structure_reading": 13},
                        {"_interpretation_generation": 49, "_readings": previous},
                        {"_readings": current, lineage.KEY: lineage.FAMILY,
                         **{alias: current[name] for name, alias in imports._LEGACY_READING_KEYS.items()}}):
            assert lineage.compatible_request(request, upgrade_reread.REREAD_GENERATION)
            con.execute("insert into import_sessions values (?)", [json.dumps(request)])
        lineage.check_database(con)


def test_ambiguous_owner_cannot_spend_a_retry(database, make_case):
    case = int(make_case("SYN frozen version"))
    request = '{"_interpretation_generation":49,"_interpretation_generation":88,"mode":"table"}'
    database.x("""insert into import_sessions(import_id,case_id,surface,filename,suffix,sha256,
          size_bytes,request_json,stage) values ('SYN-prior',?,'v1','SYN.csv','.csv','SYN',1,?,'importing')""",
               [case, request])
    cold_reopen(database)
    with database._lock, pytest.raises(lineage.IncompatibleDatabase):
        database.con()
    assert database._con is None
    with database._connect(database.DB_PATH) as con:
        assert con.execute("select request_json,stage,attempt from import_sessions").fetchall() == [
            (request, "importing", 0)]


def _conflicting_session(database, key):
    [item] = database.q_raw("select request_json from import_sessions where import_id=?", [key])
    request = item["request_json"]
    assert json.loads(request)["_readings"]["table_structure"] == imports._current_readings()["table_structure"]
    duplicated = '{"_readings":{"table_structure":25},' + request.lstrip()[1:]
    assert json.loads(duplicated) == json.loads(request)
    database.x("update import_sessions set request_json=? where import_id=?", [duplicated, key])


def test_a_ready_request_with_two_readers_does_not_start(database, make_case, monkeypatch):
    from test_import_auto_resume import body, idle_thread, upload

    case = make_case("SYN conflicting commit")
    preview = upload(case)
    key = preview["import_id"]
    _conflicting_session(database, key)
    with monkeypatch.context() as freeze:
        freeze.setattr(imports.threading, "Thread", idle_thread)
        with pytest.raises(imports.ServiceError) as raised:
            imports.commit(str(case), key, body(preview))
    assert (raised.value.status, raised.value.code) == (409, "preview_changed")
    assert database.q_raw("select stage,attempt from import_sessions where import_id=?", [key]) == [
        {"stage": "ready", "attempt": 0}]
    assert not database.q_raw("select 1 from flows where case_id=?", [case])


def test_completion_only_recovery_does_not_authorize_a_different_frozen_job(
        client, make_case, database, monkeypatch):
    from test_cross_source_support import register
    from test_import_auto_resume import interrupted_commit

    case = int(make_case("SYN two owners"))
    content = ("交易时间,付款账号,收款账号,交易金额,本方账号,交易币种\n"
               "2040-02-18 14:05:07,SYN-A,SYN-B,1.29,SYN-A,CNY\n")
    done = register(client, case, ("SYN-control.csv", content.encode()))["source_id"]
    waiting = interrupted_commit(database, monkeypatch, case)
    sql = """select f.id,f.payer_account,f.payee_account,f.amount,f.currency,s.source_id,s.source_row
             from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id where f.case_id=?"""
    before = database.q_raw(sql, [case])
    [flow] = before
    assert flow["source_id"] == done and flow["source_row"] == 1 and str(flow["amount"]) == "1.29"
    query = "select stage,attempt,result_json,error_code from import_sessions where import_id=?"
    [receipt] = database.q_raw(query, [done])
    [frozen] = database.q_raw(query, [waiting])
    assert receipt["stage"] == "done" and receipt["result_json"] and not frozen["result_json"]
    with database.transaction():
        _conflicting_session(database, waiting)
        _conflicting_session(database, done)
        database.x("update import_sessions set stage='importing',owner_token='SYN-previous' where import_id=?", [done])
    called = []
    run = imports._run

    def observed(key, *args, **kwargs):
        called.append(key)
        return run(key, *args, **kwargs)

    monkeypatch.setattr(imports, "_run", observed)
    counts = imports.recover_interrupted()
    imports.wait_resumed(30)
    assert database.q_raw(query, [done]) == [receipt]
    assert counts == {"recovered": 1, "resumed": 0}
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
    assert not called
    assert database.q_raw(query, [waiting]) == [{**frozen, "stage": "error", "error_code": "import_interrupted"}]
    assert database.q_raw(sql, [case]) == before


def test_duplicate_versions_do_not_create_a_case(client, database, make_case, tmp_path):
    from test_cases import archive_of, exported, import_package, members, rewrite_parquet
    from test_cross_source_support import register
    from test_wallet_statement import WX, WX_OUT, workbook

    case = int(make_case("SYN package ambiguity"))
    data = workbook([["微信支付账单明细"], ["微信昵称：[演示昵称]"], [], WX, WX_OUT])
    register(client, case, ("SYN.xlsx", data))
    [entry] = database.q_raw("select readings_json from import_sources where case_id=?", [case])
    assert "table_structure" in json.loads(entry["readings_json"])
    previous = database.q_raw("select id from cases order by id")
    content = exported(client, case)
    entries = members(content)
    rewrite_parquet(entries, "import_sources", """update rows set readings_json=
        '{"table_structure":"table-structure-reading-v25",' || substr(readings_json,2)""", tmp_path)
    refused = import_package(client, archive_of(entries))
    assert refused.status_code == 400 and "来源读法" in refused.text
    assert database.q_raw("select id from cases order by id") == previous
    assert int(import_package(client, content).raise_for_status().json()["case_id"]) != case
