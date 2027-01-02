"""Synthetic legacy flow pages on either side of the identifier partition limit."""
import hashlib

import pytest

from app import case_book, db, funds_projection as funds, scoped_flows
from test_query_projection_199 import HIGH, SWITCH, add, compare, ready


@pytest.fixture
def large(make_case, monkeypatch):
    monkeypatch.setattr(case_book, "MOST_RECORDS", 0)
    monkeypatch.setattr(scoped_flows, "LARGEST_PART", 3)
    case, other = make_case("SYN partitioned"), make_case("SYN outside")
    add(case, HIGH, "9007199254740991.13", payee="SYN-X", balance="9999999999999999.99")
    add(case, HIGH + 1, "0.01", payer="SYN-X", payee="SYN-A")
    add(case, HIGH + 2, "7.03", "USD", payer="SYN-X", payee="SYN-X")
    for n in range(3, 7):
        add(case, HIGH + n, "0.02", payee="SYN-DENSE")
    add(other, HIGH + 7, "66.66", payee="SYN-X")
    db.x("insert into account_spellings values (?,'SYN-X','SYN-FOREIGN')", [other])
    db.x("update flows set trade_time_utc=timestamp '2019-01-01' where id=?", [HIGH])
    db.x("update flows set trade_time=null where id=?", [HIGH + 1])
    for n in (1, 4):
        db.x("insert into tracked_flows(case_id,flow_id) values (?,?)", [case, HIGH + n])
    ready(case)
    return case


def test_large_unfiltered_pages_do_not_need_a_block_of_all_ids(large, compare):
    first, page = compare(large, plain=True, size=2)
    assert first["total"] == page.total == 7 and page.currencies == 2
    assert [row["id"] for row in first["rows"]] == [HIGH, HIGH + 6]
    assert first["rows"][0]["balance"] == "9999999999999999.99"
    assert page.selected == {"cnt": 7, "total": None, "amount_totals": [
        {"currency": "CNY", "amount": "9007199254740991.22"}, {"currency": "USD", "amount": "7.03"}]}
    last, tail = compare(large, plain=True, size=2, page=4)
    assert [row["id"] for row in last["rows"]] == [HIGH + 1]
    assert tail.selected == page.selected and tail.funds == page.funds


def test_bounded_counter_matches_both_ends_once_and_counts_the_entire_selection(large, compare):
    asked = dict(counter="SYN-X", counter_exact=True, size=1)
    digest = hashlib.sha256(f"{HIGH+1},{HIGH+4}".encode()).hexdigest()
    for number, ids in enumerate(([HIGH], [HIGH + 2], [HIGH + 1], []), 1):
        data, page = compare(large, plain=True, **asked, page=number)
        assert data["total"] == page.total == 3 and page.currencies == 2
        assert data["membership_digest"] == digest
        assert [row["id"] for row in data["rows"]] == ids
        assert page.selected == {"cnt": 3, "total": None, "amount_totals": [
            {"currency": "CNY", "amount": "9007199254740991.14"}, {"currency": "USD", "amount": "7.03"}]}
        assert data["funds"]["totals"] == [
            {"currency": "CNY", "amount": None, "lower": "0.00", "upper": "9007199254740991.14"},
            {"currency": "USD", "amount": None, "lower": "0.00", "upper": "7.03"}]
    missing, empty = compare(large, plain=True, counter="SYN-'?%", counter_exact=True)
    assert missing["rows"] == [] and missing["total"] == empty.currencies == 0
    assert empty.selected == {"cnt": 0, "total": "0.00", "amount_totals": []}


def test_scattered_matches_at_the_profiled_cardinality(client, make_case, monkeypatch):
    """Keep the full 3,907 hits, spread through a small case. Report timings only, never gate a shared runner on them."""
    from collections import Counter
    from itertools import islice
    import json
    import sys
    import time

    case = make_case("SYN scattered")
    # Pin the clock and generation so the full response bytes can be checked across separate runs.
    # 257 and 24,576 are coprime. Hits are spread over the entire case, including on later pages.
    db.x("""insert into flows(id,case_id,trade_time,payer_account,payee_account,self_account,
            payer_name,payee_name,self_name,amount,currency,balance,trade_no,created_at)
        select ?+i,?,timestamp '2026-01-02' + i * interval 1 second,'SYN-A',
            if(i*257%24576<3907,'SYN-X','SYN-DENSE'),'SYN-A','甲','乙','甲',0.01,
            if(i%7=0,'USD','CNY'),null,'SYN-'||i,timestamp '2026-01-03' from range(24576) r(i)""", [HIGH, case])
    db.x("insert into analysis_state(case_id,revision) values (?,?)", [case, "2160" * 8])
    monkeypatch.setattr(scoped_flows, "LARGEST_PART", 12288)
    query = db.q_raw
    phases = Counter()

    def timed(sql, params=None):
        caller = sys._getframe(1).f_code.co_name
        start = time.perf_counter_ns()
        result = query(sql, params)
        key = caller
        if caller == "_plain_page":
            key = ("totals_and_keys" if "_plain_matches" in sql else "totals" if "ordinary_facts" in sql
                   else "keys" if "observation_ids" in sql else "decisions")
        if caller == "_counter_block":
            key = "raw_count" if "count(*)" in sql else "projection"
        phases[key] += time.perf_counter_ns() - start
        return result

    monkeypatch.setattr(db, "q_raw", timed)
    samples, controls = [], {}
    exact = {"counter": "SYN-X", "counter_exact": True}
    # One cent per record. Count independently from the generator, not the query's rows.
    def hits(i):
        return i * 257 % 24576 < 3907

    usd = sum(hits(i) for i in range(0, 24576, 7))
    for cycle, enabled in enumerate("10" + "1" * 8):
        monkeypatch.setenv(SWITCH, enabled)
        for label, params in (("all", {}), ("exact", exact), ("later", {**exact, "page": 6})):
            phases.clear()
            start = time.perf_counter_ns()
            response = client.get("/api/flows", params={"case_id": case, "size": 50, **params})
            elapsed = time.perf_counter_ns() - start
            assert response.status_code == 200, response.text
            assert response.content == controls.setdefault(label, response.content)
            body = response.json()
            assert body["total"] == (24576 if label == "all" else 3907)
            assert len(body["rows"]) == 50
            expected = (HIGH + i for i in reversed(range(24576)) if label == "all" or hits(i))
            start_row = 250 if label == "later" else 0
            assert [r["id"] for r in body["rows"]] == list(islice(expected, start_row, start_row + 50))
            if label != "all":
                assert all(r["payee_account"] == "SYN-X" for r in body["rows"])
                assert ("_parts" in phases) == (enabled == "0")
                assert body["funds"]["totals"] == [
                    {"currency": code, "amount": None, "lower": "0.00", "upper": f"{cents//100}.{cents%100:02}"}
                    for code, cents in (("CNY", 3907 - usd), ("USD", usd))]
            assert ("ledger_page" in phases) == (enabled == "0")
            samples.append({"cycle": cycle, "enabled": enabled, "label": label,
                            "ms": round(elapsed / 1e6, 3), "sha": hashlib.sha256(response.content).hexdigest(),
                            "sql_ms": {k: round(v / 1e6, 3) for k, v in phases.items()}})
    print("FT216", json.dumps({"engine": db.duckdb.__version__, "samples": samples}))


def test_count_precedes_projection_and_dense_placeholders_still_partition(large, compare, monkeypatch):
    import os

    query, path = db.q_raw, []

    def observe(sql, params=None):
        rows = query(sql, params)
        if os.environ.get(SWITCH) == "1":
            if "count(*) n from flows where case_id=? and (payer_account=? or payee_account=?)" in sql:
                assert db.in_read_snapshot()
                path.append(rows[0]["n"])
            elif "with matches as materialized" in sql or "string_agg(id,',') counted,null::varchar aside" in sql:
                assert len(path) == 1 and path[0] <= scoped_flows.LARGEST_PART
                path.append("block")
            elif "ntile(" in sql:
                path.append("parts")
        return rows

    monkeypatch.setattr(db, "q_raw", observe)

    def check(key, count, *, fast):
        path.clear()
        data, page = compare(large, plain=fast, counter=key, counter_exact=True)
        assert path == [count, "block" if fast else "parts"]
        return data, page

    data, page = check("SYN-DENSE", 4, fast=False)
    assert data["total"] == 4 and page.selected["total"] == "0.08"
    with monkeypatch.context() as cap:
        cap.setattr(funds, "_COUNTED_BY_IDS", 2)
        assert check("SYN-X", 3, fast=False)[0]["total"] == 3
    db.x("update flows set payee_account='00-０' where case_id=? and payee_account='SYN-DENSE'", [large])
    data, page = check("00-０", 4, fast=False)
    assert data["rows"] == [] and page.selected["cnt"] == 0
    db.x("update flows set payee_account='SYN-OTHER' where id=?", [HIGH + 6])
    db.x("""update flows set payer_account=payee_account,self_account=payee_account,payer_name='乙',payee_name='甲'
        where id=?""", [HIGH + 3])
    data, page = check("00-０", 3, fast=True)
    assert [(r["id"], r["payer_account"], r["payee_account"]) for r in data["rows"]] == [(HIGH + 3, "", "00-０")]
    assert page.selected["total"] == "0.02"
    assert check("SYN-X", 3, fast=True)[0]["total"] == 3


def test_other_filters_aliases_source_only_and_incomplete_decisions_keep_the_full_reader(large, compare):
    exact = dict(counter="SYN-X", counter_exact=True)
    narrowed, page = compare(large, plain=False, min_amount="5.00", **exact)
    assert [r["id"] for r in narrowed["rows"]] == [HIGH, HIGH + 2] and page.currencies == 2
    tracked, _ = compare(large, plain=False, tracked=1, **exact)
    assert [r["id"] for r in tracked["rows"]] == [HIGH + 1]
    db.x("insert into account_spellings values (?,'SYN-X','SYN-ALIAS')", [large])
    renamed, _ = compare(large, plain=False, counter="SYN-ALIAS", counter_exact=True)
    assert renamed["total"] == 3 and renamed["rows"][0]["raw_payee_account"] == "SYN-X"
    assert compare(large, plain=False, **exact)[0]["total"] == 0
    db.x("delete from account_spellings where case_id=?", [large])
    db.x("insert into source_ledger_index(case_id,flow_id,counter_account) values (?,?,'SYN-X')", [large, HIGH + 3])
    source, page = compare(large, plain=False, **exact)
    assert source["total"] == 4 and page.selected["cnt"] == source["funds"]["observation_count"] == 3
    assert [r["id"] for r in source["rows"] if r["source_counter_account"]] == [HIGH + 3]
    db.x("delete from source_ledger_index where case_id=?", [large])
    db.x("""insert into event_observation_cache(case_id,source_id,record_no,reference_key,flow_id,
        effective,source_typed,typed_accounts,evidence) values (?,'SYN',1,'SYN',?,true,false,false,'')""",
        [large, HIGH + 5])
    blocked, _ = compare(large, plain=False, size=1, **exact)
    db.x("delete from event_observation_cache where case_id=?", [large])
    assert compare(large, plain=True, size=1, **exact)[0] == blocked


@pytest.mark.parametrize("rollback", [False, True])
def test_one_snapshot_from_raw_bound_through_projection_and_evidence(large, client, monkeypatch, rollback):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setenv(SWITCH, "1")
    params = {"case_id": large, "counter": "SYN-X", "counter_exact": True}
    before = client.get("/api/flows", params=params)
    assert before.status_code == 200 and before.json()["total"] == 3
    query, seen = db.q_raw, []

    class Rollback(Exception):
        pass

    def change():
        try:
            with db.transaction():
                add(large, HIGH + 17, "1.11", payee="SYN-X")
                db.x("insert into tracked_flows(case_id,flow_id) values (?,?)", [large, HIGH + 17])
                db.x("update flows set amount=2.22 where id=?", [HIGH])
                ready(large)
                if rollback:
                    raise Rollback()
        except Rollback:
            pass

    def between(sql, args=None):
        rows = query(sql, args)
        if "count(*) n from flows where case_id=? and (payer_account=? or payee_account=?)" in sql:
            assert db.in_read_snapshot() and rows[0]["n"] == 3
            seen.append(True)
            with ThreadPoolExecutor(1) as writer:
                writer.submit(change).result(5)
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(db, "q_raw", between)
        during = client.get("/api/flows", params=params)
    assert seen == [True] and during.status_code == 200 and during.content == before.content
    after = client.get("/api/flows", params=params)
    assert after.status_code == 200
    if rollback:
        assert after.content == before.content
    else:
        assert after.json()["total"] == 4 and after.json()["rows"][0]["amount"] == "2.22"
        assert after.json()["analysis_revision"] != before.json()["analysis_revision"]
        assert after.json()["membership_digest"] != before.json()["membership_digest"]


def test_incomplete_snapshot_and_background_refusal_do_not_escape(large, client, compare, monkeypatch):
    from app import foreground
    from app.services import upgrade_reread

    monkeypatch.setenv(SWITCH, "1")
    exact = dict(counter="SYN-X", counter_exact=True)
    # Initializing the revision also derives an own transfer for the two equal ends.
    # Even a later private reader must honor that new mapping.
    db.x("delete from analysis_state where case_id=?", [large])
    mapped, _ = compare(large, plain=False, **exact)
    assert db.q_raw("select flow_id from own_transfers where case_id=?", [large]) == [{"flow_id": HIGH + 2}]
    assert compare(large, plain=False, **exact)[0] == mapped
    # Repeat the old-case entry on an ordinary, eligible book.
    db.x("update flows set payer_account='SYN-A' where id=?", [HIGH + 2])
    db.x("delete from analysis_state where case_id=?", [large])
    locked, _ = compare(large, plain=False, **exact)
    assert not db.q_raw("select 1 from own_transfers where case_id=?", [large])
    assert compare(large, plain=True, **exact)[0] == locked
    with db.read_snapshot():
        db.snapshot_table("partial_case", "select id from flows where case_id=? limit 1", [large])
        assert not scoped_flows.plain_listing(large)
    assert not db.in_read_snapshot() and not scoped_flows.plain_listing(large)
    with monkeypatch.context() as busy:
        # Exercise the actual admission check without borrowing memory or starting a background worker.
        busy.setattr(foreground, "work", foreground.Work(-1, large, True, False, False))
        busy.setattr(db, "_active_headroom", (1, 1))
        busy.setattr(db, "_headroom_thread", -1)
        busy.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 0)
        busy.setattr(funds, "ledger_page", lambda *a, **k: pytest.fail("read beside refused work"))
        for params in ({}, exact):
            refused = client.get("/api/flows", params={"case_id": large, **params})
            assert refused.status_code == 409 and refused.headers["X-FundsTrace-Case"] == "waits"
            assert "后台正在核对本案流水" in refused.json()["detail"]
    assert client.get("/api/flows", params={"case_id": large, **exact}).json() == locked


def test_open_pair_and_disputed_original_still_reach_the_row(client, make_case, compare, monkeypatch):
    from app import account_identity
    from test_cross_source_support import base_rows, csv_carrier, register, supports, withdraw
    from test_reread_money_effects import _original_warning, _warnings

    monkeypatch.setattr(scoped_flows, "LARGEST_PART", 3)
    case = make_case("SYN open original")
    source = register(client, case, csv_carrier([{**r, "本方卡号": ""} for r in base_rows()]))
    assert account_identity.wait_idle(60)
    disputed, left, right = (int(source["rows"][n]["flow_id"]) for n in (2, 3, 4))
    _warnings(case, _original_warning(case, source, 2))
    db.x("insert into mirror_waiting values (?,?,?)", [case, left, right])
    ready(case)
    whole, page = compare(case, plain=True)
    assert {r["id"] for r in whole["rows"] if r.get("undecided")} == {disputed, left, right}
    assert page.selected["amount_totals"] == [
        {"currency": "CNY", "amount": "64.81"}, {"currency": "USD", "amount": "9.36"}]
    exact = dict(counter="10002", counter_exact=True)
    data, selected = compare(case, plain=True, **exact)
    assert data["total"] == 1 and data["rows"][0]["id"] == disputed and data["rows"][0]["undecided"]
    assert selected.selected["total"] == "40.21" and supports(client, case, disputed) == 1
    assert withdraw(client, case, source) == 200 and account_identity.wait_idle(60)
    after, empty = compare(case, plain=False, **exact)
    assert after["analysis_revision"] != data["analysis_revision"]
    assert after["rows"] == [] and after["total"] == empty.selected["cnt"] == 0


def test_missing_money_and_unselected_currency_doubt_in_a_bounded_search(large, compare):
    exact = dict(counter="SYN-X", counter_exact=True)
    db.x("update flows set amount=null where id=?", [HIGH])
    db.x("update flows set amount=-1.01 where id=?", [HIGH + 1])
    db.x("update flows set currency=null where id=?", [HIGH + 2])
    ready(large)
    data, page = compare(large, plain=True, **exact)
    assert data["funds"]["status"] == "unknown"
    assert page.selected == {"cnt": 3, "total": None, "amount_totals": [
        {"currency": "", "amount": "7.03"}, {"currency": "CNY", "amount": None}]}
    assert [r["amount"] for r in data["rows"]] == [None, "7.03", "-1.01"]
    assert data["funds"]["totals"] == [
        {"currency": code, "amount": None, "lower": "0.00", "upper": None} for code in ("CNY", None)]
    db.x("update flows set currency='01' where id=?", [HIGH + 6])
    assert compare(large, plain=False, **exact)[0] == data


def test_bounded_ids_cannot_override_a_different_contract_or_a_refusal(large, client, monkeypatch):
    from dataclasses import replace
    from app import analysis_snapshot, foreground, source_ledger

    monkeypatch.setenv(SWITCH, "1")
    where = "case_id = ? and ((payer_account = ? or payee_account = ?) or source_counter_account = ? or source_counter_id = ?)"
    with analysis_snapshot.case_read_snapshot(large):
        sql, params, financial = source_ledger.visible_selection(large, where, [large, *(["SYN-X"] * 4)])
        payload = ("select * from visible_flow_rows(?,?::bigint[])", [large])
        assert scoped_flows.bounded_counter(params[0])
        for altered, args, by_ids, counted in (
                (sql + " and false", params, payload, financial),
                (sql, [params[0], "[1]"], payload, financial),
                (sql, params, (payload[0], [large + 1]), financial),
                (sql, params, payload, replace(financial, params=[large, "[]"])),
                (sql, params, payload, replace(financial, condition="false")),
                (sql, [str(params[0]), "[]"], payload, financial)):
            assert funds._plain_page(altered, args, 50, 0, by_ids, counted) is None
        with monkeypatch.context() as off:
            off.setenv(SWITCH, "0")
            assert funds._plain_page(sql, params, 50, 0, payload, financial) is None

    exits = []

    def refuse(*args, **kwargs):
        assert db.in_read_snapshot()
        db.after_db_scope(lambda: exits.append((db.in_read_snapshot(), db.snapshot_tables())))
        raise foreground.KeptWaiting(same=True)

    query = {"case_id": large, "counter_exact": True, "counter": "SYN-X"}
    with monkeypatch.context() as blocked:
        blocked.setattr(funds, "_page_rows", refuse)
        failed = client.get("/api/flows", params=query)
        assert failed.status_code == 409 and failed.headers["X-FundsTrace-Case"] == "waits"
    assert exits == [(False, {})]
    recovered = client.get("/api/flows", params=query)
    assert recovered.status_code == 200 and recovered.json()["total"] == 3
