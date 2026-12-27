"""The numbers of an account are read within the interactive budget, and an account whose numbers cannot be is held back."""
from contextlib import suppress
from datetime import datetime

import duckdb
import pytest

from app import analysis_snapshot, db, ledger_navigation, main, principal_ledger, scoped_flows
from app.services import tracing
from app.services.decisions import trace_route

import test_range_open_rows as open_rows
from test_range_open_rows import names  # noqa: F401 (a fixture)
import test_unsettled_accounts as unsettled
from test_unsettled_accounts import A, CARD_N, M, N

RECORDS, MiB = 100_000, 1024**2


def _short(*_, **__):
    """As the engine fails: a transaction around it is given up with the statement."""
    ledger_navigation._numbers_wanted()
    with suppress(duckdb.Error):
        db.q_raw("select error('SYN')")
    raise duckdb.OutOfMemoryException("SYN short of memory")


def _large(cid):
    """100,000 more records of 800 accounts in long cells, each with the card of its own account; a few not settled."""
    [first] = db.q_raw("select min(id) id from flows where case_id=? and self_account=?", [cid, N])
    own, peer = "cast(200000000000000000+i%800 as varchar)", "cast(300000000000000000+hash(i)%40000 as varchar)"
    long = ",".join(f"repeat(md5(concat(i,'{name}')),3) as {name}" for name in ("summary", "channel", "payer_name", "payee_name", "trade_no"))
    db.x(f"""insert into flows by name select f.* replace(1000000+i as id,{own} as self_account,if(i%2=0,{own},{peer}) as payer_account,
            if(i%2=1,{own},{peer}) as payee_account,{long}) from (select * from flows where id=?) f, range({RECORDS}) t(i)""", [first["id"]])
    for role in ("self", "payer", "payee"):
        db.x(f"""insert into resolved_endpoints by name select s.* replace(f.id as flow_id,'{role}' as role,f.{role}_account as entity_id,
                f.{role}_account as endpoint_account,'' as endpoint_card,if('{role}'='self' and f.id%800<90 and (f.id//800)%10=0,'conflict','resolved') as state)
            from flows f,(select * from resolved_endpoints where flow_id=? and role='self') s where f.id>=1000000""", [first["id"]])
    db.x("""insert into flow_source_cards by name select c.* replace(f.id as flow_id,'6222'||right(f.self_account,12) as own_card,f.self_account as own_account)
        from flows f,(select * from flow_source_cards where flow_id=? limit 1) c where f.id>=1000000""", [first["id"]])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)


def test_the_numbers_of_a_few_accounts_and_of_all_are_read_at_a_low_limit(client, make_case):
    """Half of what reading them together took; both ways of reading find the same."""
    cid = unsettled._case(client, make_case, unsettled._book(N, CARD_N), [(M, CARD_N)])
    _large(cid)
    few = [row["entity_id"] for row in db.q_raw("select distinct entity_id from resolved_endpoints where role='self' and state='conflict'")]
    assert 50 < len(few) < 150
    resting = db._current_limit(db.con())
    threads = db.con().execute("select current_setting('threads')").fetchone()[0]
    try:
        db.con().execute("set threads=2")
        db._set_memory_limit(db.con(), 250 * MiB)
        alone = ledger_navigation.known_numbers(cid, few)
        every = ledger_navigation.known_numbers(cid, ledger_navigation._own_accounts(cid))
    finally:
        db._set_memory_limit(db.con(), resting)
        db.con().execute(f"set threads={threads}")
    assert len(every) > 800 and alone.items() <= every.items()
    assert every["200000000000000005"] == {"200000000000000005", "6222000000000005"}


@pytest.mark.parametrize("largest", [600_000, 3])
@pytest.mark.parametrize("share", [0, 1])
def test_records_read_alone_whole_or_in_parts_give_the_same_numbers(client, make_case, monkeypatch, largest, share):
    cid = unsettled._case(client, make_case, unsettled._book(N, CARD_N), [(M, CARD_N)])
    expected = ledger_navigation.known_numbers(cid, [A, N, M])
    assert CARD_N in expected[N] and unsettled.CARD_A in expected[A]
    monkeypatch.setattr(scoped_flows, "LARGEST_PART", largest)
    monkeypatch.setattr(scoped_flows, "LARGEST_SHARE", share)
    assert ledger_navigation.known_numbers(cid, [A, N, M]) == expected


def test_an_account_is_held_back_as_unsettled_where_the_numbers_cannot_be_read(client, make_case, monkeypatch):
    cid = unsettled._case(client, make_case, unsettled._book(N, CARD_N), [(M, CARD_N)])
    assert not unsettled._held(cid)
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    with monkeypatch.context() as short:
        short.setattr(ledger_navigation, "known_numbers", _short)
        found = principal_ledger.read(cid, A, "CNY", datetime(2026, 1, 3), datetime(2026, 1, 3, 23))
        assert found["status"] == "unknown" and found["reasons"] == [unsettled.UNSETTLED]
        [paid] = db.q_raw("select id from flows where case_id=? and self_account=? and amount=100", [cid, A])
        answer = client.get(f"/api/context/{paid['id']}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"})
        assert answer.status_code == 200, answer.text
    assert not unsettled._held(cid)  # Nothing of the failure is kept.


def test_an_open_row_holds_back_the_range_where_the_numbers_cannot_be_read(client, make_case, monkeypatch):
    cid = open_rows._started(client, make_case, open_rows._BOOK)
    open_rows._add(client, cid, open_rows._open(open_rows.D, open_rows.E))
    assert open_rows._range(cid)["conditional_group_share"]
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    monkeypatch.setattr(ledger_navigation, "known_numbers", _short)
    held = open_rows._range(cid)
    assert not held.get("conditional_group_share") and open_rows.HELD in str(held), held
    assert ledger_navigation.unposted_may_cancel(cid, open_rows.A, "CNY", datetime(2026, 5, 19), datetime(2026, 5, 20))
    found = principal_ledger.read(cid, open_rows.A, "CNY", datetime(2026, 5, 19), datetime(2026, 5, 19, 23))
    assert set(found["reasons"]) == {open_rows.HELD, open_rows.CANCELLED}  # Neither alone says why.


def test_a_failure_within_a_transaction_or_snapshot_goes_to_whoever_opened_it(client, make_case, monkeypatch):
    cid = unsettled._case(client, make_case, unsettled._book(N, CARD_N), [(M, CARD_N)])
    monkeypatch.setattr(ledger_navigation, "known_numbers", _short)
    for opened in (db.transaction, db.read_snapshot):
        with pytest.raises(duckdb.OutOfMemoryException), opened():
            unsettled._held(cid)


@pytest.mark.parametrize("failures", [1, 100])
def test_the_trace_button_answers_where_the_numbers_cannot_be_read(client, make_case, monkeypatch, failures):
    """Done again with more memory it traces; without the numbers it holds the account back until it is asked again."""
    cid = unsettled._case(client, make_case, unsettled._book(N, CARD_N), [(M, CARD_N)])
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    [paid] = db.q_raw("select id from flows where case_id=? and self_account=? and amount=100", [cid, A])
    body = {"case_id": cid, "flow_ids": [paid["id"]], "direction": "target", "x": 5}

    def principal():
        answer = client.post("/api/track/bulk", json=body)
        assert answer.status_code == 200, answer.text
        return {key: value for key, value in answer.json()["detail"][0]["principal"].items() if key != "revision"}

    whole, read, calls = principal(), ledger_navigation.known_numbers, []
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()

    def short(*asked):
        calls.append(asked)
        return _short() if len(calls) <= failures else read(*asked)

    with monkeypatch.context() as failing:
        failing.setattr(ledger_navigation, "known_numbers", short)
        analysis_snapshot.invalidate(cid, refresh_source_index=False)
        found = principal()
        assert (found == whole) is (failures == 1), found
    assert not tracing.marked_stale(cid)  # What waits to be decided again would bar the canvas from being exported.
    assert principal() == whole


def test_what_follows_the_commit_of_a_trace_is_not_done_again(client, make_case, monkeypatch):
    cid = unsettled._case(client, make_case, unsettled._book(N, CARD_N), [(M, CARD_N)])
    [paid] = db.q_raw("select id from flows where case_id=? and self_account=? and amount=100", [cid, A])
    done = []
    monkeypatch.setattr(main.decisions, "runtime_present", lambda state: True)
    monkeypatch.setattr(trace_route, "issue", lambda *_: done.append("traced") or [{"anchor_id": str(paid["id"]), "ticket": "0" * 64}])
    monkeypatch.setattr(trace_route, "schedule", _short)
    with pytest.raises(duckdb.OutOfMemoryException):
        main.track_bulk(main.BulkTrackIn(case_id=cid, flow_ids=[paid["id"]], direction="target"))
    assert done == ["traced"]
