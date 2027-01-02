"""A comparison of a case's books that broke off: the user starts it again from the overview, and a start of the program
only where it can allow clearly more memory than the last one had. Invented rows only."""
import threading

import pytest

from app import account_identity, case_derivation, db
from test_cross_source_support import cold_reopen, register
from test_ledger_identity import ACCOUNT, CARD, _book, _busy
from test_ledger_identity_whole_reading import _couples, _rows, _table

COMPARED = account_identity._joined


@pytest.fixture
def broken(client, make_case, monkeypatch):
    """A case whose second export came while the comparison ran short of memory, and how often it was tried."""
    cid, tried = make_case("compare again"), []
    register(client, cid, _book("acc.csv", "本方账号", ACCOUNT, _busy()))

    def short(case_id, *_):
        tried.append(case_id)
        raise db.duckdb.OutOfMemoryException("synthetic")
    monkeypatch.setattr(account_identity, "_joined", short)
    register(client, cid, _book("card.csv", "本方卡号", CARD, _busy()))
    assert account_identity.wait_idle(120) and account_identity.unread(cid) == "memory" and len(tried) == 1
    return cid, tried


def _ask(client, cid):
    return client.post("/api/graph/ledgers-unread", json={"case_id": cid}).raise_for_status().json()["ledgers_unread"]


def _start(database):
    cold_reopen(database)
    account_identity.ensure_all()
    assert account_identity.wait_idle(120)


def _stored(cid):
    [row] = db.q_raw("select policy,recheck from ledger_identity_state where case_id=?", [cid])
    return row["recheck"] or row["policy"].removeprefix("unread:")


def _under(cid):
    return int(_stored(cid).removeprefix("memory@"))


def test_a_start_tries_again_only_where_clearly_more_memory_can_be_allowed(client, database, broken, monkeypatch):
    cid, tried = broken
    had = _under(cid)
    assert had > 0
    for offer, runs in ((had, 1), (had * 5 // 4 - 1, 1), (had * 5 // 4 + 1, 2)):
        monkeypatch.setattr(db, "headroom_offer", lambda: offer)
        _start(database)
        assert len(tried) == runs and account_identity.unread(cid) == "memory", offer
    # Twice short: the user can still ask, whatever is free, and it says so when it runs short again.
    monkeypatch.setattr(db, "headroom_offer", lambda: 1)
    assert _ask(client, cid) in ("pending", "memory")
    assert account_identity.wait_idle(120) and len(tried) == 3 and account_identity.unread(cid) == "memory"
    monkeypatch.setattr(account_identity, "_joined", COMPARED)
    _ask(client, cid)
    assert account_identity.wait_idle(120) and account_identity.unread(cid) is None
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == 60
    # Nothing of the failure is left, and a start has nothing to do.
    assert _stored(cid) == account_identity.POLICY
    reads = []
    monkeypatch.setattr(account_identity, "_read", reads.append)
    _start(database)
    assert reads == [] and _ask(client, cid) is None and account_identity.wait_idle(60) and reads == []


@pytest.mark.parametrize("earlier", ["memory", "memory+again"])
def test_a_failure_an_earlier_version_stored_is_tried_once_by_a_start(database, broken, monkeypatch, earlier):
    cid, tried = broken
    with db.transaction():
        db.x("update ledger_identity_state set policy=?,recheck=null where case_id=?", ["unread:" + earlier, cid])
    assert account_identity.unread(cid) == "memory"
    for _ in range(2):
        _start(database)
        assert len(tried) == 2 and _under(cid) > 0


def test_short_of_memory_twice_the_next_start_with_enough_of_it_compares(client, database, broken, monkeypatch):
    cid, tried = broken
    monkeypatch.setattr(db, "headroom_offer", lambda: 10**15)
    _start(database)
    assert len(tried) == 2 and account_identity.unread(cid) == "memory"
    monkeypatch.setattr(account_identity, "_joined", COMPARED)
    _start(database)
    assert account_identity.unread(cid) is None and client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == 60


def test_one_group_of_numbers_that_cannot_be_compared_is_tried_again_by_the_user(client, database, make_case, monkeypatch):
    from app.services import case_database
    cid, couples = make_case(), [(numbers, rows[:120]) for numbers, rows in _couples(2)]
    compare, tried = account_identity._copies_unpaired, []

    def broken(ours, theirs, *args, **options):
        if ours[0].serial.endswith("-1"):
            tried.append(1)
            raise KeyError("synthetic")
        return compare(ours, theirs, *args, **options)
    monkeypatch.setattr(account_identity, "_copies_unpaired", broken)
    for numbers, rows in couples:
        for own in numbers:
            register(client, cid, _table(f"{own}.csv", [(own, _rows(rows))]))

    def joined():
        assert account_identity.wait_idle(120)
        return {row["member"][-5] for row in db.q_raw("select member from standing_ledger_identities where case_id=?", [cid])}
    assert joined() == {"0"} and account_identity.unread(cid) == "failed"
    for again in (lambda: _start(database), lambda: _ask(client, cid)):
        before = len(tried)
        again()
        assert joined() == {"0"} and len(tried) > before and account_identity.unread(cid) == "failed"
    with pytest.raises(case_database.SnapshotError) as refused:
        case_database.snapshot(cid)
    # Opening the program again was tried above and did not help: the text does not name it.
    assert str(refused.value) == "部分流水未能核对完成，相关数字尚未确认。可在“案件与导入”页点“重新核对”。"
    monkeypatch.setattr(account_identity, "_copies_unpaired", compare)
    _ask(client, cid)
    assert joined() == {"0", "1"} and account_identity.unread(cid) is None
    case_database.snapshot(cid)
    case_database.release(cid)


def test_a_second_press_and_one_beside_a_running_comparison_change_nothing(client, broken, monkeypatch):
    cid, _ = broken
    begun, go, reads = threading.Event(), threading.Event(), []

    def slow(case_id, *given):
        reads.append(case_id)
        begun.set()
        assert go.wait(60)
        return COMPARED(case_id, *given)
    monkeypatch.setattr(account_identity, "_joined", slow)
    try:
        assert _ask(client, cid) == "pending" and begun.wait(60)
        assert _ask(client, cid) == "pending"
        # The overview and the list of cases say that it waits.
        assert client.get(f"/api/v1/cases/{cid}/stats").json()["certainty"]["state"] == "pending"
        [listed] = [item for item in client.get("/api/v1/cases", params={"with_counts": True}).json()["items"] if item["id"] == str(cid)]
        assert listed["certainty"]["state"] == "pending"
    finally:
        go.set()
    assert account_identity.wait_idle(120) and reads == [cid] and account_identity.unread(cid) is None


def test_a_press_while_a_start_tries_again_begins_no_second_comparison(client, database, broken, monkeypatch):
    cid, _ = broken
    stored, begun, go, reads = _stored(cid), threading.Event(), threading.Event(), []

    def slow(case_id, *given):
        reads.append(case_id)
        begun.set()
        assert go.wait(60)
        return COMPARED(case_id, *given)
    monkeypatch.setattr(account_identity, "_joined", slow)
    monkeypatch.setattr(db, "headroom_offer", lambda: 10**15)
    cold_reopen(database)
    try:
        account_identity.ensure_all()
        assert begun.wait(60)
        # The page offers no button while it is tried, and what the last one was allowed stays stored.
        assert client.get(f"/api/v1/cases/{cid}/stats").json()["certainty"]["state"] == "pending" and _stored(cid) == stored
        assert _ask(client, cid) == "pending" and _stored(cid) == stored
    finally:
        go.set()
    assert account_identity.wait_idle(120) and reads == [cid] and account_identity.unread(cid) is None
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["certainty"]["state"] != "failed"


@pytest.mark.parametrize("by", ["the worker", "its writer"])
def test_a_2_plus_1_that_cannot_be_told_changes_neither_the_result_nor_the_worker(client, make_case, broken, monkeypatch, by):
    from app.services.decisions import queue as decision_queue
    cid, tried = broken
    told = []

    def feed(case_id):
        told.append(case_id)
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(decision_queue, "feed", feed)

    def again():
        if by == "the worker":
            _ask(client, cid)
        else:
            with db.transaction():
                db.x("update ledger_identity_state set recheck='pending' where case_id=? and policy=?", [cid, account_identity.POLICY])
            with account_identity._guard:
                account_identity._tried.discard(cid)
            account_identity.read_now(cid)
        assert account_identity.wait_idle(120)
    # Short of memory once more: the worker ends its turn, and a later case is compared.
    again()
    assert len(tried) == 2 and told and account_identity.unread(cid) == "memory" and account_identity._worker is None
    monkeypatch.setattr(account_identity, "_joined", COMPARED)
    other = make_case("after the error")
    register(client, other, _book("other.csv", "本方账号", ACCOUNT, _busy()))
    assert account_identity.wait_idle(120) and account_identity.unread(other) is None
    told.clear()
    again()
    assert told == [cid] and account_identity.unread(cid) is None


def test_a_queued_case_that_was_tried_already_does_not_say_that_it_waits(broken, monkeypatch):
    cid, _ = broken
    monkeypatch.setitem(account_identity._pending, cid, None)
    assert cid in account_identity._tried and account_identity.unread(cid) == "memory"
    account_identity._tried.discard(cid)
    assert account_identity.unread(cid) == "pending"


def test_the_case_id_is_taken_as_the_text_the_page_sends(client, broken, monkeypatch):
    cid, _ = broken
    monkeypatch.setattr(account_identity, "_joined", COMPARED)
    answer = client.post("/api/graph/ledgers-unread", json={"case_id": str(cid)})
    assert answer.status_code == 200 and answer.json()["ledgers_unread"] in ("pending", None)
    assert account_identity.wait_idle(120) and account_identity.unread(cid) is None


def test_a_press_leaves_a_derivation_that_waits_alone_and_starts_one_that_broke_off(client, broken, monkeypatch):
    cid, tried = broken
    derived, over = [], threading.Event()
    monkeypatch.setattr(case_derivation, "settle", lambda case_id: (derived.append(case_id), over.set()))
    monkeypatch.setitem(case_derivation._waiting, cid, "pending")
    assert _ask(client, cid) == "pending" and account_identity.wait_idle(60) and len(tried) == 1 and derived == []
    monkeypatch.setitem(case_derivation._waiting, cid, "memory")
    assert _ask(client, cid) == "pending" and over.wait(30) and derived == [cid] and case_derivation.reason(cid) == "pending"


def test_a_case_that_is_not_there_is_refused(client):
    assert client.post("/api/graph/ledgers-unread", json={"case_id": 987654}).status_code == 404
