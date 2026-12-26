"""A transaction's card is read beside the writers and says what it said under their lock."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading

import pytest

from app import analysis_snapshot, case_book, event_resolution, ledger_navigation, main, scoped_flows
from app.services import trace_review, tracing
from test_event_graph import pair
from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted


def ledgers():
    """Folded, conflicting and unproven pairs, a repeated file and records of a third account."""
    blank = {header: "" for header in event_resolution.HEADERS.values()}
    conflict = pair("SYN-CONFLICT", "8.00", day="03")
    conflict[1]["交易金额"] = "9.00"
    unproven = [{**row, **blank} for row in pair("SYN-OPEN", "70.00", day="02")]
    third = [transaction("SYN-C", **blank, **{"付款账号": "SYN-C", "收款账号": "SYN-A", "交易流水号": f"SYN-C{n}",
                                               "交易金额": f"{n}.00", "交易时间": f"2026-01-0{n} 09:00:00"})
             for n in range(1, 5)]
    return [("first.csv", csv_rows(pair("SYN-E1") + conflict)), ("second.csv", csv_rows(unproven + third)),
            ("copy.csv", csv_rows(unproven))]


@pytest.fixture
def case(client, make_case):
    cid = make_case("SYN card snapshot")
    accepted(client, cid, ledgers(), scope_bank=None)
    return cid


def card_text(card):
    review = {key: value for key, value in card["review"].items() if key != "token"}
    return json.dumps({**card, "review": review}, default=str, sort_keys=True, ensure_ascii=False)


def written_out(database, case_id, flow_id, product):
    """The card as it was read before: every statement from the views, under the writers' lock."""
    with database._lock:
        first = main._context(flow_id, 5, "payee", case_id, for_review=True)
        card = trace_review.read(case_id, 0, flow_id, 5, first, main._context, product=product)
        card["review"]["trace_steps"] = tracing.traced_steps(case_id, 0, flow_id)
    return card_text(card)


@pytest.mark.parametrize("product", [False, True])
def test_a_card_says_the_same_laid_out_and_from_copies(client, database, case, monkeypatch, product):
    ids = [row["id"] for row in database.q("select id from flows where case_id=? order by id", [case])]
    kept, laid = [], []
    snapshot = database.snapshot_table
    monkeypatch.setattr(database, "snapshot_table", lambda name, *args: (laid if name == "effective_flows" else kept
                                                                        ).append(name) or snapshot(name, *args))
    chosen = [ids[0], ids[2], ids[4], ids[-1]]
    for flow_id in chosen:
        before = written_out(database, case, flow_id, product)
        assert card_text(main._review_card(case, 0, flow_id, 5, "payee", product)) == before
    assert len(laid) == len(chosen)
    monkeypatch.setattr(case_book, "CARD_RECORDS", 0)
    kept.clear()
    assert card_text(main._review_card(case, 0, chosen[0], 5, "payee", product)) == written_out(
        database, case, chosen[0], product)
    assert len(laid) == len(chosen) and any(name.startswith("trace_read_") for name in kept)


def test_records_are_chosen_alike_from_the_laid_out_case(database, case):
    ids = [row["id"] for row in database.q("select id from flows where case_id=? order by id", [case])]
    accounts = [row["account"] for row in database.q("""select distinct unnest([payer_account,payee_account,self_account])
        account from effective_visible_flows where case_id=? order by 1""", [case])]

    def chosen():
        found = {}
        for view in ("effective_flows", "effective_visible_flows"):
            for account in accounts:
                found[view, account] = database.q_raw(
                    f"select * from {scoped_flows.of(case, [account], view, ids[:1])} order by id")
            found[view, "among"] = database.q_raw(f"select * from {scoped_flows.among(case, ids[1:4], view)} order by id")
            found[view, "none"] = database.q_raw(f"select * from {view}_among(?,?)", [case, []])
        found["page"] = database.q_raw("select * from visible_flow_rows(?,?::bigint[]) order by id", [case, ids])
        return found

    computed = chosen()
    with database.read_snapshot():
        assert case_book.lay_out(case) and scoped_flows.laid_out()
        assert chosen() == computed
    assert not scoped_flows.laid_out()


def opened(client, case_id, flow_id):
    return client.get(f"/api/context/{flow_id}", params={"case_id": case_id, "review": "true"})


def test_a_card_does_not_wait_for_a_running_write(client, database, case):
    flow_id = database.q("select min(id) id from flows where case_id=?", [case])[0]["id"]
    revision = analysis_snapshot.revision(case)
    entered, release, read = threading.Event(), threading.Event(), threading.Event()
    real = main._review_card

    def write():
        with database.transaction():
            analysis_snapshot.invalidate(case)
            entered.set()
            assert release.wait(60)

    def reading(*args):
        card = real(*args)
        if not read.is_set():
            assert card["analysis_revision"] == revision  # Read while the write was open.
            read.set()
            release.set()
        return card

    reading.__wrapped__ = real.__wrapped__
    with ThreadPoolExecutor(1) as pool, pytest.MonkeyPatch.context() as patch:
        patch.setattr(main, "_review_card", reading)
        writer = pool.submit(write)
        assert entered.wait(10)
        try:
            response = opened(client, case, flow_id)
        finally:
            release.set()
        writer.result(10)
    assert read.is_set() and response.status_code == 200, response.text
    # The write committed meanwhile: the card handed out is of the case as it is now, and its review stands.
    card = response.json()
    assert card["analysis_revision"] == analysis_snapshot.revision(case) != revision
    assert trace_review.stands(card["review"]["token"], case, 0, flow_id)


@pytest.mark.parametrize("changes", [1, 10])
def test_a_card_the_case_moved_on_from_is_read_again(client, database, case, monkeypatch, changes):
    flow_id = database.q("select min(id) id from flows where case_id=?", [case])[0]["id"]
    real, beside, held = main._review_card, [], []

    def beside_writers(*args):
        card = real(*args)
        beside.append(card["review"]["token"])
        if len(beside) <= changes:
            analysis_snapshot.invalidate(case)
        return card

    def under_lock(*args):
        assert database._lock._is_owned()
        held.append(True)
        return real.__wrapped__(*args)

    beside_writers.__wrapped__ = under_lock
    monkeypatch.setattr(main, "_review_card", beside_writers)
    response = opened(client, case, flow_id)
    assert response.status_code == 200, response.text
    assert (len(beside), len(held)) == ((2, 0) if changes == 1 else (main._CARD_READS, 1))
    card = response.json()
    assert card["analysis_revision"] == analysis_snapshot.revision(case)
    assert trace_review.stands(card["review"]["token"], case, 0, flow_id)
    assert not any(trace_review.stands(token, case, 0, flow_id) for token in beside if token != card["review"]["token"])


def test_a_card_of_a_case_without_a_revision_starts_one(client, database, case):
    flow_id = database.q("select min(id) id from flows where case_id=?", [case])[0]["id"]
    database.x("delete from analysis_state where case_id=?", [case])
    response = opened(client, case, flow_id)
    assert response.status_code == 200, response.text
    assert response.json()["analysis_revision"] == analysis_snapshot.revision(case)


def test_a_missing_record_canvas_or_case_is_refused(client, database, case):
    flow_id = database.q("select min(id) id from flows where case_id=?", [case])[0]["id"]
    assert opened(client, case, 10**9).status_code == 404
    assert opened(client, case + 10**6, flow_id).status_code == 404
    missing = client.get(f"/api/context/{flow_id}", params={"case_id": case, "canvas_id": 10**9, "review": "true"})
    assert missing.status_code == 404 and missing.headers["X-FundsTrace-Canvas-Error"] == "missing"


def test_two_readings_in_one_snapshot_keep_their_own_copies(database, case):
    accounts = [row["self_account"] for row in database.q(
        "select distinct self_account from effective_flows where case_id=? order by 1", [case])]
    with database.read_snapshot():
        for account in accounts[:2]:
            with ledger_navigation.one_reading(copies_in_snapshot=True):
                for view in ("effective_flows", "effective_visible_flows"):
                    table = ledger_navigation._flows(case, account, view)
                    assert table.startswith("temp.trace_read_")
                    assert database.q_raw(f"select * from {table} order by id") == database.q_raw(
                        f"select * from {scoped_flows.of(case, [account], view)} order by id")


def test_a_larger_case_is_laid_out_only_where_there_is_room(database, case, monkeypatch):
    monkeypatch.setattr(case_book, "MOST_RECORDS", 0)
    for room, laid in ((1, False), (10**6, True)):
        monkeypatch.setattr(ledger_navigation, "_copy_room", lambda: room)
        with database.read_snapshot():
            assert case_book.lay_out(case, case_book.CARD_RECORDS) is laid


@pytest.mark.parametrize("held", [False, True], ids=["beside", "under_lock"])
def test_the_card_after_a_pair_rule_is_the_case_as_the_rule_left_it(client, database, case, monkeypatch, held):
    from app.services import decisions
    from app.services.decisions import card_queue
    flow_id = database.q("select min(id) id from flows where case_id=?", [case])[0]["id"]
    applied, locks = [], []

    def rule(case_id, _canvas_id, _flow_id, card):
        applied.append(card["review"]["token"])
        analysis_snapshot.invalidate(case_id)
        return True

    monkeypatch.setattr(decisions, "runtime_present", lambda _state: True)
    monkeypatch.setattr(card_queue, "apply_pair_rule", rule)
    monkeypatch.setattr(main, "_follow_card", lambda *_: locks.append(database._lock._is_owned()))
    if held:
        monkeypatch.setattr(main, "_CARD_READS", 0)
    response = opened(client, case, flow_id)
    assert response.status_code == 200, response.text
    card = response.json()
    assert len(applied) == 1 and locks == [True]
    assert card["analysis_revision"] == analysis_snapshot.revision(case)
    assert trace_review.stands(card["review"]["token"], case, 0, flow_id)
    assert not trace_review.stands(applied[0], case, 0, flow_id)


def test_competing_records_are_cited_in_order_of_time(database, case, monkeypatch):
    rows = database.q_raw("select *,cast(trade_time as varchar) stamp from effective_flows where case_id=? order by trade_time,id", [case])
    found = [{key: row[key] for key in ("id", "trade_time_utc", "stamp")} for row in rows]
    monkeypatch.setattr(ledger_navigation, "_unsettled_moves", lambda *_: [])
    read = []
    for order in (found, found[::-1]):
        monkeypatch.setattr(ledger_navigation, "_other_ledger_rows", lambda *_, order=order: order)
        read.append([key for key, *_ in ledger_navigation.group_competition(case, "SYN-A", rows[:1])[1]])
    assert read[0] == read[1] == [str(row["id"]) for row in found]
