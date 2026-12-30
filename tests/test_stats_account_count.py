"""Account counts preserve the frozen ordinary/source endpoint set."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading

import pytest

from app import analysis_snapshot, db, funds_projection
from app.services import cases
from test_funds_projection import flow, event


FROZEN_ACCOUNT_SQL = """select count(distinct account) accounts from (
    select payer_account account from ordinary_facts union all
    select payee_account from ordinary_facts union all
    select f.payer_account from effective_visible_flows f join source_ledger_index l
      on l.case_id=f.case_id and l.flow_id=f.id where f.case_id=? union all
    select f.payee_account from effective_visible_flows f join source_ledger_index l
      on l.case_id=f.case_id and l.flow_id=f.id where f.case_id=? union all
    select f.self_account from effective_visible_flows f join source_ledger_index l
      on l.case_id=f.case_id and l.flow_id=f.id where f.case_id=? union all
    select f.source_counter_id from effective_visible_flows f where f.case_id=?
    ) where coalesce(account,'')<>''"""


def frozen_account_count(case_id):
    return db.q_raw(funds_projection.cte('select * from effective_flows where case_id=?') +
                    FROZEN_ACCOUNT_SQL, [case_id] * 5)[0]['accounts']


def account_case(database, make_case, *, ledger=True, nonrepresentative=False):
    cid, foreign = make_case('SYN account set'), make_case('SYN foreign account set')
    flow(database, cid, 1, payer='A', payee='B')
    flow(database, cid, 2, payer='HIDDEN', payee='GHOST')
    # Isolate the projection contract: a nonrepresentative observation must not
    # enlarge ordinary_facts, even if its stored raw endpoints differ.
    event(database, cid, 'SYN-EVENT', [1, 2], payer='A', payee='B')
    if ledger:
        flow(database, cid, 3, '-1.00', payer='LP', payee='LQ')
        database.x("update flows set self_account='LS' where id=3 and case_id=?", [cid])
    flow(database, cid, 4, '1.00', payer=' ', payee='')
    flow(database, cid, 5, '1.00', payer=None, payee='A')
    flow(database, cid, 6, '1.00', payer='A', payee='a')
    flow(database, foreign, 100, payer='FOREIGN-A', payee='FOREIGN-B')
    if ledger:
        database.x('insert into source_ledger_index(case_id,flow_id) values (?,3)', [cid])
    if nonrepresentative:
        database.x('insert into source_ledger_index(case_id,flow_id) values (?,2)', [cid])
    # A foreign index row cannot grant ledger endpoints to this case.
    database.x('insert into source_ledger_index(case_id,flow_id) values (?,2)', [foreign])
    for number, counter in ((2, 'CounterOnly'), (4, ''), (5, 'A')):
        database.x("""insert into resolved_endpoints(case_id,flow_id,role,entity_id,state,reason)
            values (?,?,'counter',?,'resolved','SYN account-set fixture')""", [cid, number, counter])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    expected = {'A', 'B', 'CounterOnly', ' ', 'a'}
    if ledger:
        expected.update(('LP', 'LQ', 'LS'))
    if nonrepresentative:
        expected.update(('HIDDEN', 'GHOST'))
    return cid, expected


@pytest.mark.parametrize('ledger,nonrepresentative', [(False, False), (True, False), (True, True)])
def test_exact_set_keeps_ordinary_representative_and_all_visible_counters(database, make_case, ledger, nonrepresentative):
    cid, expected = account_case(database, make_case, ledger=ledger, nonrepresentative=nonrepresentative)
    assert cases.account_count(cid) == frozen_account_count(cid) == len(expected)


def test_empty_case_does_not_count_foreign_accounts(database, make_case):
    cid = make_case('SYN empty account set')
    foreign = make_case('SYN other account set')
    flow(database, foreign, 100, payer='FOREIGN-A', payee='FOREIGN-B')
    assert cases.account_count(cid) == frozen_account_count(cid) == 0


@pytest.mark.parametrize('surface', ['legacy', 'v1'])
def test_full_stats_dto_matches_frozen_account_sql(client, database, make_case, monkeypatch, surface):
    cid, expected_accounts = account_case(database, make_case)
    url = f'/api/stats?case_id={cid}' if surface == 'legacy' else f'/api/v1/cases/{cid}/stats'
    with monkeypatch.context() as old:
        old.setattr(cases, 'account_count', frozen_account_count)
        response = client.get(url)
        assert response.status_code == 200, response.text
        expected = response.json()
    actual = client.get(url)
    assert actual.status_code == 200, actual.text
    assert actual.json() == expected
    assert actual.json()['accounts'] == len(expected_accounts)


def test_account_sets_are_read_one_after_the_other_with_narrow_rows(database, make_case, monkeypatch):
    """A large case's fact projection and visible records do not fit the budget at once (P5)."""
    cid, expected = account_case(database, make_case)
    original, statements = database.q_raw, []

    def query(sql, params=None):
        if 'account' in sql and ('ordinary_facts' in sql or 'effective_visible_flows' in sql):
            statements.append((sql, params))
        return original(sql, params)

    monkeypatch.setattr(database, 'q_raw', query)
    assert cases.account_count(cid) == len(expected)
    facts, visible = statements
    assert 'effective_visible_flows' not in facts[0] and facts[1] == [cid]
    assert 'select case_id,id,amount,currency,balance,payer_account,payee_account' in ' '.join(facts[0].split())
    assert visible[0].count('effective_visible_flows') == 1 and 'ordinary_facts' not in visible[0]
    assert visible[1] == [cid]


@pytest.mark.parametrize('private', [False, True], ids=['shared-lock', 'private-snapshot'])
def test_revision_and_account_set_share_the_caller_view(database, make_case, private):
    cid, expected = account_case(database, make_case)
    started, finished = threading.Event(), threading.Event()

    def write():
        started.set()
        with database.transaction():
            database.x("update flows set payer_account='NEW-A',payee_account='NEW-B' where case_id=? and id=5", [cid])
            analysis_snapshot.invalidate(cid, refresh_source_index=False)
        finished.set()

    with ThreadPoolExecutor(max_workers=1) as pool:
        context = database.read_snapshot() if private else database.read_lock()
        with context:
            before = analysis_snapshot.revision(cid)
            future = pool.submit(write)
            assert started.wait(3)
            if database.in_read_snapshot():
                assert finished.wait(3)
            else:
                assert not finished.wait(0.05)
            assert cases.account_count(cid) == len(expected)
            assert analysis_snapshot.revision(cid) == before
        future.result(timeout=3)
    assert cases.account_count(cid) == len(expected) + 2
    assert analysis_snapshot.revision(cid) != before


@pytest.mark.parametrize("ledger,extra", [(False, False), (True, False), (True, True)])
def test_bounded_account_count_preserves_event_and_source_authority(database, make_case, monkeypatch, ledger, extra):
    from app import native

    cid, expected = account_case(database, make_case, ledger=ledger, nonrepresentative=extra)
    assert cases.account_count(cid) == len(expected)
    monkeypatch.setattr(cases, "_LARGE_COUNTS", 1)
    for reader in (database.read_lock, database.read_snapshot):
        with reader():
            added = cases._extra_accounts(cid)
            assert set(added) == {"A", "CounterOnly"} | ({"LP", "LQ", "LS"} if ledger else set()) | (
                {"HIDDEN", "GHOST"} if extra else set())
            assert cases._count_projected(cid, added) == len(expected)
            assert cases.account_count(cid) == frozen_account_count(cid) == len(expected)
    if native.core is not None:
        with monkeypatch.context() as check:
            planned = []
            actual = cases._count_projected

            def record(case, other):
                planned.append(case)
                return actual(case, other)

            check.setattr(cases, "_count_projected", record)
            assert cases.account_count(cid) == len(expected)
            assert planned == [cid]

    monkeypatch.setattr(cases, "_EXTRA_ROWS", 1)
    with database.read_lock():
        assert cases._extra_accounts(cid) is None
        assert cases.account_count(cid) == len(expected)


def test_supplements_after_internal_moves_and_both_folds(database, make_case, monkeypatch):
    cid = int(make_case("SYN projected counts"))
    flow(database, cid, 11, payer="A", payee="B")
    flow(database, cid, 12, payer="X", payee="Y")
    flow(database, cid, 13, payer="G", payee="H")
    flow(database, cid, 14, payer="INTERNAL", payee="INTERNAL")
    flow(database, cid, 15, payer="both", payee="C")
    original = cases.account_count(cid)
    assert original == 9
    with database.read_lock():
        assert cases._extra_accounts(cid) == []
        assert cases._count_projected(cid, []) == 9
    with database.transaction():
        database.x("insert into own_transfers values (?,14,'unknown',true)", [cid])
        database.x("insert into same_side_folds values (?,11,11),(?,12,11)", [cid, cid])
        database.x("insert into mirror_pairs values (?,11,11,13,'user'),(?,13,11,11,'user')", [cid, cid])
        database.x("""insert into resolved_endpoints(case_id,flow_id,role,entity_id,state,reason)
            values (?,13,'counter','both','resolved','SYN visible'),(?,12,'counter','Y','resolved','SYN visible')""",
            [cid, cid])
    expected = {"A", "B", "Y", "INTERNAL", "both", "C"}
    assert cases.account_count(cid) == len(expected)
    monkeypatch.setattr(cases, "_LARGE_COUNTS", 1)
    with database.read_snapshot():
        added = cases._extra_accounts(cid)
        assert set(added) == {"Y", "INTERNAL", "both"}
        assert cases._count_projected(cid, added) == len(expected)
        assert cases.account_count(cid) == len(expected)


@pytest.mark.parametrize("surface", ["legacy", "v1", "list"])
def test_large_case_summary_and_accounts_match_separate_queries(
        client, database, make_case, monkeypatch, surface):
    from app import native
    cid, expected = account_case(database, make_case, ledger=True, nonrepresentative=True)
    flow(database, cid, 7, "101.29", payer="USD", payee="A")
    flow(database, cid, 8, "0.11", payer="CNY", payee="USD")
    with database.transaction():
        database.x("update flows set currency='USD' where case_id=? and id=7", [cid])
        database.x("update flows set currency='other' where case_id=? and id=8", [cid])
        analysis_snapshot.invalidate(cid, refresh_source_index=False)

    def response():
        if surface == "list":
            cases._COUNTS.pop((str(database.DB_PATH), int(cid)), None)
            payload = client.get("/api/v1/cases?with_counts=true").raise_for_status().json()
            return next(item for item in payload["items"] if item["id"] == str(cid))
        url = f"/api/stats?case_id={cid}" if surface == "legacy" else f"/api/v1/cases/{cid}/stats"
        return client.get(url).raise_for_status().json()

    separate = response()
    assert separate["account_count" if surface == "list" else "accounts"] == len(expected | {"USD", "CNY"})
    selected = []
    project = funds_projection.case_totals

    def observed(case, extras):
        if int(case) == int(cid):
            selected.append(len(extras))
        return project(case, extras)

    monkeypatch.setattr(funds_projection, "case_totals", observed)
    monkeypatch.setattr(cases, "_LARGE_COUNTS", 1)
    assert response() == separate
    assert len(selected) == int(native.core is not None)
    monkeypatch.setattr(cases, "_EXTRA_ROWS", 1)
    assert response() == separate
    assert len(selected) == int(native.core is not None)
