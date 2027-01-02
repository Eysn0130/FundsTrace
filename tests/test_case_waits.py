"""After an update a large case opens with the figures it had, and is derived beside the user (``case_derivation``).

``fixtures/data-0.1.17.zip`` is the data folder the released 0.1.17 left (scripts/package_format_compat.py): one case with
an account under two names, the user's marks on both, a photo, a canvas and tracked records. Synthetic data only.
"""
from datetime import timedelta
from pathlib import Path
import json
import pickle
import threading
import time
import zipfile

import duckdb
import pytest

from fastapi.testclient import TestClient

from app import account_identity, analysis_snapshot, case_derivation, diagnostics, foreground, mirror_pairs, pages_beside, same_side_pairs
from app.main import app
from app.services import case_database, cases, imports, upgrade_reread
from app.services.decisions import queue as decision_queue
from test_import_auto_resume import interrupted_commit, no_workbench  # noqa: F401 - a fixture
from test_mirror_pending_groups import decide, payee, payer, pending

RELEASED = Path(__file__).parent / "fixtures" / "data-0.1.17.zip"
OWN = "6222000000000018"
MARKS = ("main_accounts", "account_ids", "account_photos", "focus_nodes", "canvases", "tracked_flows")
# When something was written, and the numbers of revisions and stored folders, differ between any two derivations.
_VARYING = ("revision", "generation", "basis", "source_generation", "index_generation")


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(upgrade_reread, "RETRY_AFTER", (0.0, 0.0, 0.0))


def reopen(database):
    assert case_derivation.stop(30) and account_identity.stop(30)
    with database._lock:
        if database._con is not None:
            database._con.close()
        database._con = None
        return database.con()


def released(database, monkeypatch, rows=0):
    """The folder of 0.1.17 opened by this program; cases of more than ``rows`` records wait."""
    monkeypatch.setattr(case_derivation, "OPENING_ROWS", rows)
    assert case_derivation.stop(30) and account_identity.stop(30)
    with database._lock:
        if database._con is not None:
            database._con.close()
        database._con = None
        for path in database.DATA_DIR.glob("fund.duckdb*"):
            path.unlink()
        with zipfile.ZipFile(RELEASED) as folder:
            folder.extractall(database.DATA_DIR)
        database.con()
    return database.q_raw("select id from cases where name like 'Synthetic%'")[0]["id"]


def stored(database, case_id):
    """{table: its rows of the case}, without when they were written."""
    assert account_identity.wait_idle(60)
    found = {}
    for table in database.q_raw("""select t.table_name name from information_schema.tables t join information_schema.columns c
            on c.table_name=t.table_name and c.column_name='case_id' where t.table_type='BASE TABLE' order by 1"""):
        columns = [row["column_name"] for row in database.q_raw("""select column_name from information_schema.columns
            where table_name=? and data_type not like 'TIMESTAMP%' order by ordinal_position""", [table["name"]])
                   if row["column_name"] not in _VARYING]
        listed = ",".join(f'"{column}"' for column in columns)
        found[table["name"]] = sorted(map(repr, database.con().execute(
            f'select {listed} from "{table["name"]}" where case_id=?', [case_id]).fetchall()))
    return found


def differing(one, other):
    return {table: (one[table], other[table]) for table in one if one[table] != other[table]}


def make_stale(database, *case_ids):
    """As an earlier version of the program left the cases."""
    assert account_identity.wait_idle(60)
    for case_id in case_ids:
        database.x("update mirror_state set policy='earlier' where case_id=?", [case_id])
        database.x("update same_side_state set policy='earlier' where case_id=?", [case_id])


def stale():
    return {case_id for find, _ in case_derivation._steps() for case_id in find()}


def test_a_case_of_0_1_17_derived_in_the_background_is_the_one_derived_at_opening(client, database, monkeypatch):
    cid = released(database, monkeypatch, rows=10**6)
    assert not case_derivation.waits(cid) and not stale()
    at_opening = stored(database, cid)
    assert [len(at_opening[table]) for table in MARKS] == [1, 1, 1, 1, 1, 6]

    assert released(database, monkeypatch) == cid
    assert case_derivation.reason(cid) == "pending" and cid in stale()
    before = stored(database, cid)
    assert [len(before[table]) for table in MARKS] == [2, 1, 1, 1, 1, 6]
    # It opens as it was, and says that its figures wait.
    graph = client.get("/api/graph", params={"case_id": cid})
    assert graph.status_code == 200 and graph.json()["ledgers_unread"] == "pending" and len(graph.json()["edges"])
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["unjudged_files"] == 3 and stats["ledgers_pending"] is True
    with monkeypatch.context() as unfiled:  # as in a case whose payments no file states
        unfiled.setattr(upgrade_reread, "unjudged_count", lambda _: 0)
        assert client.get(f"/api/v1/cases/{cid}/stats").json()["ledgers_pending"] is True
    assert not differing(before, stored(database, cid))

    case_derivation.settle_all()
    assert not case_derivation.waits(cid) and not stale()
    after = stored(database, cid)
    assert not differing(at_opening, after)
    assert database.q_raw("select account from main_accounts where case_id=?", [cid]) == [{"account": OWN}]
    assert database.q_raw("select account from focus_nodes where case_id=?", [cid]) == [{"account": OWN}]
    [node] = [node for node in client.get("/api/graph", params={"case_id": cid}).json()["nodes"] if node["account"] == OWN]
    assert node["id_no"] == "11010519491231002X" and node["photo_at"] and node["is_main"]
    assert "ledgers_pending" not in client.get(f"/api/v1/cases/{cid}/stats").json()


def test_an_answer_given_before_stands_after_the_background(client, database, make_case, monkeypatch):
    from test_cross_source_support import register
    cid = make_case("SYN answered")
    register(client, cid, payer("2026-01-02 10:00:00"))
    register(client, cid, payee("2026-01-02 10:10:00"))
    [group] = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    reopen(database)  # the look for number cells at the start after an import
    answered = stored(database, cid)
    make_stale(database, cid)
    monkeypatch.setattr(case_derivation, "OPENING_ROWS", 0)
    reopen(database)
    assert case_derivation.waits(cid)
    case_derivation.settle_all()
    assert not stale() and not differing(answered, stored(database, cid))


def test_stopped_in_the_middle_it_is_as_it_was_and_the_next_start_derives_it(client, database, monkeypatch):
    cid = released(database, monkeypatch, rows=10**6)
    at_opening = stored(database, cid)
    released(database, monkeypatch)
    before = stored(database, cid)
    there, rebuild = threading.Event(), mirror_pairs.rebuild

    def held(case_id):
        there.set()
        while not case_derivation._ended.is_set():
            database.q_raw("select count(*) from range(1000)")
        return rebuild(case_id)

    with monkeypatch.context() as stopped:
        stopped.setattr(mirror_pairs, "rebuild", held)
        worker = threading.Thread(target=case_derivation.settle_all)
        worker.start()
        assert there.wait(60)
        assert case_derivation.stop(60)
        worker.join(60)
        assert not worker.is_alive()
    assert case_derivation.reason(cid) == "pending" and not differing(before, stored(database, cid))

    reopen(database)
    assert case_derivation.reason(cid) == "pending"
    case_derivation.settle_all()
    assert not differing(at_opening, stored(database, cid))


@pytest.mark.parametrize("step", [same_side_pairs, mirror_pairs])
def test_short_of_memory_the_case_stays_readable_and_the_next_start_tries_again(client, database, monkeypatch, step):
    cid = released(database, monkeypatch, rows=10**6)
    at_opening = stored(database, cid)
    released(database, monkeypatch)
    before = stored(database, cid)

    def short(*_):
        raise duckdb.OutOfMemoryException("SYN")

    with monkeypatch.context() as small:
        small.setattr(step, "rebuild", short)
        case_derivation.settle_all()
        assert case_derivation.reason(cid) == "memory" and not differing(before, stored(database, cid))
        assert client.get("/api/graph", params={"case_id": cid}).json()["ledgers_unread"] == "memory"
        # The overview opens, and offers to try again there.
        overview = client.get(f"/api/v1/cases/{cid}/stats").json()
        assert overview["unjudged_files"] == 3 and overview["certainty"]["state"] == "failed"
        assert client.get(f"/api/v1/cases/{cid}/flows").status_code == 200
        case_derivation.settle_all()  # not again in this run
        # At opening too: the program starts, whatever the case's size.
        small.setattr(case_derivation, "OPENING_ROWS", 10**6)
        reopen(database)
        assert case_derivation.reason(cid) == "pending" and not differing(before, stored(database, cid))
    reopen(database)
    case_derivation.settle_all()
    assert not differing(at_opening, stored(database, cid))


def test_an_error_in_one_case_keeps_neither_the_program_nor_the_others_from_opening(client, database, make_case, monkeypatch):
    from test_cross_source_support import register
    broken, sound = make_case("SYN broken"), make_case("SYN sound")
    for cid in (broken, sound):
        register(client, cid, payer("2026-01-02 10:00:00"))
    reopen(database)
    before = stored(database, broken)
    make_stale(database, broken, sound)
    left, recorded, rebuild = stored(database, broken), [], mirror_pairs.rebuild

    def fails(case_id):
        if case_id == broken:
            raise ValueError("SYN")
        return rebuild(case_id)

    monkeypatch.setattr(diagnostics, "record", lambda event, **more: recorded.append((event, more)))
    with monkeypatch.context() as faulty:
        faulty.setattr(mirror_pairs, "rebuild", fails)
        reopen(database)
        assert case_derivation.reason(broken) == "pending" and stale() == {broken}
        [(event, more)] = recorded
        assert (event, more["case_id"], more["code"]) == ("case_derivation_failed", broken, "failed")
        assert isinstance(more["error"], ValueError)
        case_derivation.settle_all()
        assert case_derivation.reason(broken) == "failed" and not differing(left, stored(database, broken))
        assert client.get("/api/graph", params={"case_id": broken}).json()["ledgers_unread"] == "failed"
    reopen(database)
    assert not stale() and not differing(before, stored(database, broken))


def test_what_would_recalculate_a_waiting_case_is_refused_whole_and_works_afterwards(client, database, monkeypatch):
    from test_automatic_table_import import preview
    cid = released(database, monkeypatch)
    base = f"/api/v1/cases/{cid}"
    view = preview(client, cid, ("交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,币种,余额,摘要\n"
                                 "2024-02-05 09:00:00,SYN-0001,甲,SYN-0002,乙,收,100.00,CNY,1100.00,转账\n").encode())
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    batch = database.q_raw("select min(id) id from batches where case_id=?", [cid])[0]["id"]
    before = stored(database, cid)

    refused = client.post(f"{base}/imports/{view['import_id']}/commit", json=body)
    assert refused.status_code == 409 and refused.json()["error"]["message"] == case_derivation.BUSY
    refused = client.delete(f"/api/batches/{batch}", params={"case_id": cid})
    assert refused.status_code == 409 and refused.json()["detail"] == case_derivation.BUSY
    for rebuild in (mirror_pairs.rebuild, same_side_pairs.rebuild):
        with pytest.raises(Exception) as error, database.transaction():
            database.x("delete from main_accounts where case_id=?", [cid])
            rebuild(cid)
        assert error.value.code == "case_waits"
    assert not differing(before, stored(database, cid))
    # Reports wait; the case itself can be handed on, and marks of the user's are written.
    revision = analysis_snapshot.revision(cid)
    exported = client.get("/api/export/tracked.xlsx", params={"case_id": cid, "expected_revision": revision})
    assert exported.status_code == 409
    assert client.get(f"/api/cases/{cid}/export").status_code == 200
    node = database.q_raw("select account from focus_nodes where case_id=?", [cid])[0]["account"]
    assert client.post("/api/focus-nodes/set", json={"case_id": cid, "account": node, "on": False}).status_code == 200

    case_derivation.settle_all()
    assert not database.q_raw("select 1 from focus_nodes where case_id=?", [cid])
    assert client.post(f"{base}/imports/{view['import_id']}/commit", json=body).status_code == 200
    deadline = time.monotonic() + 60
    while (job := client.get(f"{base}/imports/{view['import_id']}").json())["stage"] not in ("done", "error"):
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert job["stage"] == "done", job
    assert client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code == 200


def test_no_figures_of_a_waiting_case_are_handed_out(client, database, monkeypatch):
    cid = released(database, monkeypatch)
    source = database.q_raw("select source_id,member_path from import_members where case_id=? and role='table' order by 1 limit 1", [cid])[0]
    accounts = [row["account"] for row in database.q_raw("""select distinct payer_account account from effective_flows where case_id=?
        and payer_account<>'' order by 1""", [cid])]
    share = {"case_id": str(cid), "expected_revision": analysis_snapshot.revision(cid)}

    def asked():
        revision = analysis_snapshot.revision(cid)
        brief = f"/api/v1/cases/{cid}/imports/{source['source_id']}/report"
        member = {"member_path": source["member_path"], "expected_revision": revision}
        return {
            "report": client.post("/api/analysis/report", json={"case_id": cid, "params": {"algorithms": ["cycles"]}, "expected_revision": revision}),
            "brief": client.get(brief, params=member), "brief document": client.get(brief + "/document", params=member),
            "paths": client.post("/api/canvas/investigation/paths", json={
                "case_id": cid, "canvas_id": 0, "start_account": accounts[0], "end_account": accounts[1]}),
            "workbook": client.get("/api/export/tracked.xlsx", params={"case_id": cid, "expected_revision": revision}),
        }

    refused = asked()
    assert {name: answer.status_code for name, answer in refused.items()} == dict.fromkeys(refused, 409)
    assert refused["report"].json()["detail"] == case_derivation.BUSY and refused["report"].headers["X-FundsTrace-Case"] == "waits"
    assert refused["brief document"].json()["error"]["message"] == case_derivation.BUSY
    with pytest.raises(Exception) as error:
        case_derivation.refuse_report(int(share["case_id"]))  # the source-share reports ask the same (principal_routes)
    assert error.value.status_code == 409
    case_derivation.settle_all()
    accounts[:] = [row["account"] for row in database.q_raw("""select distinct payer_account account from effective_flows where case_id=?
        and payer_account<>'' order by 1""", [cid])]
    answered = asked()
    assert {name: answer.status_code for name, answer in answered.items()} == dict.fromkeys(answered, 200)


def test_a_waiting_case_is_not_calculated(client, database, monkeypatch):
    cid = released(database, monkeypatch)

    def asked():
        flow = database.q_raw("""select id,payer_account,payee_account,currency from effective_flows where case_id=?
            and payer_account<>'' and payee_account<>'' order by id limit 1""", [cid])[0]
        source = str(flow["id"])
        share = {"case_id": str(cid), "currency": flow["currency"], "start": "2000-01-01T00:00:00", "end": "2099-12-31T00:00:00",
                 "source_flow_id": source, "target_flow_ids": [source]}
        answers = {
            "run": client.post("/api/analysis/run", json={"case_id": cid, "params": {"algorithms": ["cycles"]}}),
            "paths": client.post("/api/analysis/paths", json={
                "case_id": cid, "src": flow["payer_account"], "dst": flow["payee_account"]}),
            "principal": client.post("/api/analysis/principal", json={**share, "account": flow["payee_account"]}),
            "network": client.post("/api/analysis/principal/network", json={
                **share, "accounts": [{"account": flow["payee_account"]}]}),
        }
        return {name: (answer.status_code, answer.json().get("detail")) for name, answer in answers.items()}

    assert asked() == dict.fromkeys(("run", "paths", "principal", "network"), (409, case_derivation.BUSY))
    case_derivation.settle_all()
    assert asked() == dict.fromkeys(("run", "paths", "principal", "network"), (200, None))


def test_the_assistant_and_the_2_plus_1_leave_a_waiting_case_alone(database, monkeypatch):
    cid = released(database, monkeypatch)
    with pytest.raises(case_database.SnapshotError) as error:
        case_database.give_way(cid)
    assert str(error.value) == case_database.BUSY or case_database.BUSY in error.value.args
    asked = []
    waiting = decision_queue.DecisionQueue(lambda: None)
    monkeypatch.setattr(decision_queue, "_calibrated", lambda domain: asked.append(domain))
    waiting.feed(cid)
    assert asked == []


def test_a_reread_waits_for_the_case(database, monkeypatch):
    cid = released(database, monkeypatch)
    assert upgrade_reread.reread_case(cid) == "waiting"


def test_an_import_the_update_interrupted_is_redone_once_its_case_is_derived(database, make_case, monkeypatch, no_workbench):  # noqa: F811
    cid = make_case("SYN interrupted")
    interrupted_commit(database, monkeypatch, cid)
    with case_derivation._guard:
        case_derivation._waiting[cid] = "pending"
    order, derive, run = [], case_derivation._derive, imports._run
    monkeypatch.setattr(case_derivation, "_derive", lambda case_id, *more: (order.append("derived"), derive(case_id, *more)))
    monkeypatch.setattr(imports, "_run", lambda import_id: (order.append("imported"), run(import_id)))
    imports.recover_interrupted()
    imports.wait_resumed(60)
    assert order == ["derived", "imported"]
    assert imports.list_sessions(str(cid))["items"][0]["resumed_after_restart"] is True
    assert database.q_raw("select count(*) n from flows where case_id=?", [cid])[0]["n"] == 2


def test_an_import_whose_case_was_still_waiting_when_the_program_closed_stays_with_the_next_start(
        database, make_case, monkeypatch, no_workbench):  # noqa: F811
    cid, other = make_case("SYN interrupted"), make_case("SYN other")
    first, second = interrupted_commit(database, monkeypatch, cid), interrupted_commit(database, monkeypatch, other)
    with case_derivation._guard:
        case_derivation._waiting[cid] = "pending"

    def closes(case_id, *_):
        case_derivation._ended.set()
        raise InterruptedError

    with monkeypatch.context() as closing:
        closing.setattr(case_derivation, "_derive", closes)
        assert imports.recover_interrupted()["resumed"] == 2
        imports.wait_resumed(60)
    count = lambda case_id: database.q_raw("select count(*) n from flows where case_id=?", [case_id])[0]["n"]
    # The other case does not wait for this one; what was not tried is not marked as tried.
    assert (count(cid), count(other)) == (0, 2)
    [row] = database.q_raw("select stage,error_code,request_json from import_sessions where import_id=?", [first])
    assert (row["stage"], row["error_code"]) == ("parsing", None) and imports._RESUMED_AFTER_RESTART not in json.loads(row["request_json"])

    monkeypatch.setattr(imports, "OWNER_TOKEN", "next-process")
    reopen(database)
    assert imports.recover_interrupted()["resumed"] == 1
    imports.wait_resumed(60)
    assert (count(cid), count(other)) == (2, 2)


def test_closing_while_the_program_computes_ends_the_derivation_at_its_next_statement(database, monkeypatch):
    released(database, monkeypatch)
    there, asked = threading.Event(), []

    def computes(case_id):
        there.set()
        until = time.monotonic() + 1.0
        while time.monotonic() < until:  # no statement runs: an interrupt now is lost
            sum(range(1000))
        for turn in range(200):
            asked.append(turn)
            database.q_raw("select count(*) from range(200000000) t(i) where i%7=3")

    monkeypatch.setattr(mirror_pairs, "rebuild", computes)
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    with TestClient(app):
        assert there.wait(60)
    assert case_derivation._running is None and len(asked) <= 1
    upgrade_reread.wait_idle(30)


def test_many_cases_together_open_within_the_time_and_are_all_derived(client, database, make_case, monkeypatch):
    from test_cross_source_support import register
    cases = [make_case(f"SYN case {turn}") for turn in range(6)]
    for turn, cid in enumerate(cases):
        register(client, cid, payer(*(f"2026-01-{day:02} 10:00:00" for day in range(1, turn + 2))))
        register(client, cid, payee(*(f"2026-01-{day:02} 10:10:00" for day in range(1, turn + 2))))
    reopen(database)
    kept = {cid: stored(database, cid) for cid in cases}
    make_stale(database, *cases)
    clock, derive = [0.0], case_derivation._derive

    def takes_25_seconds(case_id, *more):
        derive(case_id, *more)
        clock[0] += 25.0

    with monkeypatch.context() as slow:
        slow.setattr(case_derivation, "_derive", takes_25_seconds)
        slow.setattr(case_derivation.time, "monotonic", lambda: clock[0])
        reopen(database)
    # The smallest first; none is begun once the time is used up.
    assert [cid for cid in cases if not case_derivation.waits(cid)] == cases[:3] and stale() == set(cases[3:])
    case_derivation.settle_all()
    assert not stale() and not any(map(case_derivation.waits, cases))
    assert all(not differing(kept[cid], stored(database, cid)) for cid in cases)


def test_a_large_new_case_waits_for_nothing_at_the_next_start(client, database, make_case, monkeypatch):
    from test_cross_source_support import register
    cid = make_case("SYN new")
    register(client, cid, payer("2026-01-02 10:00:00"))
    monkeypatch.setattr(case_derivation, "OPENING_ROWS", 0)
    reopen(database)
    assert not case_derivation.waits(cid) and stale() == {cid}
    register(client, cid, payee("2026-01-02 10:10:00"))
    before = stored(database, cid)
    case_derivation.settle_all()
    assert not stale() and differing(before, stored(database, cid)).keys() == {"same_side_state"}
    reopen(database)
    assert not case_derivation._unread


def test_the_user_works_in_another_case_meanwhile(client, database, make_case, monkeypatch):
    monkeypatch.setattr(upgrade_reread, "GIVE_WAY_AFTER", 0.1)
    monkeypatch.setattr(case_derivation, "OPENING_ROWS", 10**6)
    cid = released(database, monkeypatch, rows=10**6)
    at_opening = stored(database, cid)
    released(database, monkeypatch)
    there, rebuild, tries = threading.Event(), mirror_pairs.rebuild, []

    def long(case_id):
        tries.append(case_id)
        there.set()
        until = time.monotonic() + 60
        while len(tries) == 1 and time.monotonic() < until:  # the first try would take a minute
            database.q_raw("select count(*) from range(1000)")
        return rebuild(case_id)

    monkeypatch.setattr(mirror_pairs, "rebuild", long)
    worker = threading.Thread(target=case_derivation.settle_all)
    worker.start()
    assert there.wait(60)
    began = time.monotonic()
    assert client.post("/api/cases", json={"name": "SYN other"}).status_code == 200
    assert time.monotonic() - began < 30
    worker.join(120)
    assert not worker.is_alive() and len(tries) >= 2 and not case_derivation.waits(cid)
    assert not differing(at_opening, stored(database, cid))


def test_a_case_deleted_while_it_waits_is_dropped(client, database, monkeypatch):
    cid = released(database, monkeypatch)
    assert client.delete(f"/api/cases/{cid}").status_code == 200
    case_derivation.settle_all()
    assert not case_derivation.waits(cid)


@pytest.fixture
def held(monkeypatch):
    """``held(module, name)``: the function waits when it is called, until ``go`` is set."""
    def hold(module, name):
        there, go, real = threading.Event(), threading.Event(), getattr(module, name)

        def waits(*args, **options):
            there.set()
            assert go.wait(120)
            return real(*args, **options)
        monkeypatch.setattr(module, name, waits)
        opened.append(go)
        return there, go
    opened = []
    yield hold
    for go in opened:
        go.set()


def opening(cid):
    """What a page asks for on opening the case, and what else it can ask for."""
    first = {"stats": f"/api/v1/cases/{cid}/stats", "totals": f"/api/stats?case_id={cid}", "canvas": f"/api/graph?case_id={cid}",
             "transactions": f"/api/v1/cases/{cid}/flows?account=&kw=&page=1&page_size=50&granularity=events"}
    beside = {"sources": f"/api/v1/cases/{cid}/flows/1/sources", "files": f"/api/v1/cases/{cid}/imports", "batches": f"/api/batches?case_id={cid}",
              "canvases": f"/api/canvases?case_id={cid}", "sign": f"/api/graph/ledgers-unread?case_id={cid}", "cases": "/api/v1/cases?with_counts=true"}
    others = {"accounts": f"/api/account-registry?case_id={cid}", "second page": f"/api/v1/cases/{cid}/flows?page=2",
              "resolution": f"/api/v1/cases/{cid}/resolution", "card": f"/api/context/1?case_id={cid}", "main accounts": f"/api/main-accounts?case_id={cid}",
              "directions": f"/api/v1/cases/{cid}/row-directions"}
    return first, beside, others


def in_order(value):
    """A canvas lists what it holds in no fixed order."""
    if isinstance(value, dict):
        return {key: in_order(item) for key, item in value.items()}
    return sorted(map(in_order, value), key=repr) if isinstance(value, list) else value


def answers(client, paths, *, seconds=20):
    """{name: (status, body)} of requests sent together; none may take long."""
    found, began = {}, time.monotonic()

    def ask(name, path):
        response = client.get(path)
        body = response.json()
        if isinstance(body, dict) and "edges" in body:
            body = in_order(body)
        found[name] = response.status_code, body
    threads = [threading.Thread(target=ask, args=item, daemon=True) for item in paths.items()]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0.0, seconds - (time.monotonic() - began)))
    assert set(found) == set(paths), f"no answer: {set(paths) - set(found)}"
    return found


def deriving(case_id):
    worker = threading.Thread(target=case_derivation.settle, args=(case_id,), daemon=True)
    worker.start()
    return worker


def test_a_large_case_opens_while_it_is_derived(client, database, monkeypatch, held):
    """On the case of 108 files its totals had no answer for the half hour of the derivation: a small case never waits
    for the memory it borrows. The limit of a large one is lowered here, and the memory is really borrowed."""
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    cid = released(database, monkeypatch)
    first, beside, others = opening(cid)
    before = answers(client, {**first, **beside})
    assert {status for status, _ in before.values()} == {200}
    monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 5120)
    there, go = held(mirror_pairs, "rebuild")
    worker = deriving(cid)
    assert there.wait(60)
    assert database._active_headroom is not None and database._headroom_thread == worker.ident
    assert answers(client, {**first, **beside}) == before
    assert before["canvas"][1]["ledgers_unread"] == "pending" and before["stats"][1]["ledgers_pending"] is True
    assert len({before[name][1]["analysis_revision"] for name in first}) == 1
    frame = client.get(first["canvas"], headers={"X-FundsTrace-Graph": "rows-v1"})
    assert frame.status_code == 200 and len(frame.json()["nodes"]) == len(before["canvas"][1]["nodes"])
    refused = answers(client, others)
    assert {name: status for name, (status, _) in refused.items()} == dict.fromkeys(others, 409)
    assert refused["accounts"][1]["detail"] == refused["resolution"][1]["error"]["message"] == case_derivation.BUSY
    assert refused["resolution"][1]["error"]["code"] == "case_waits"
    assert refused["card"][1]["detail"] == "后台正在核对流水，请稍后再试。"  # whichever case the lock is held for
    # Asked again and again it goes on: only what the user writes makes it give way.
    client.post("/api/context/summary", json={"case_id": cid, "flow_ids": [1]})
    assert worker.is_alive() and case_derivation._running == worker.ident
    go.set()
    worker.join(60)
    assert not case_derivation.waits(cid) and foreground.work is None and not pages_beside._kept
    after = answers(client, {**first, **beside, **others})
    assert {status for status, _ in after.values()} == {200}
    assert after["stats"][1]["analysis_revision"] != before["stats"][1]["analysis_revision"] and after["stats"] != before["stats"]


@pytest.mark.parametrize("read", ["before", "now", "refused"])
def test_the_list_counts_a_settled_case_with_a_question_beside_a_large_derivation(client, database, make_case, monkeypatch, held, read):
    """The kept counts wait for nobody. What only the questions tell is not called confirmed until they can be read."""
    from test_near_times import DAY, account, book, brought
    from test_unproved_copies import HEAD, lines, questions, twin
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    cid, asked = released(database, monkeypatch), make_case("SYN question")
    rows = book(1, [DAY + timedelta(hours=9 * turn, seconds=7 * turn) for turn in range(3)])
    brought(client, asked, *({own: HEAD + lines(own, [{**row, "number": ""} for row in rows], "none")} for own in (account(1), twin(1))))
    assert questions(asked)

    def listed():
        [(status, body)] = answers(client, {"cases": "/api/v1/cases?with_counts=true"}).values()
        assert status == 200
        return {int(item["id"]): item for item in body["items"]}
    before = listed()
    assert before[asked]["certainty"]["state"] == "settled" and before[asked]["certainty"]["open"]["cnt"] > 0
    monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 5120)
    there, go = held(mirror_pairs, "rebuild")
    worker = deriving(cid)
    assert there.wait(60) and database._active_headroom is not None
    if read != "before":
        cases._COUNTS[str(database.DB_PATH), asked][3].clear()

    def refused(_):
        raise foreground.KeptWaiting(False)
    with monkeypatch.context() as beside:
        if read != "now":
            beside.setattr(cases, "_case_counts", refused)
        during = listed()
    unconfirmed = {**before[asked], "certainty": {"state": "pending", "confirmed": None, "open": None}}
    assert during.keys() == before.keys() and during[cid] == before[cid]
    assert during[asked] == (before[asked] if read != "refused" else unconfirmed)
    # Once derived, the books of the large case are compared, on borrowed memory too: what was not read before then waits
    # for that as well, and is not called confirmed. Nothing waits once it has ended.
    compared, on = held(account_identity, "_joined")
    go.set()
    worker.join(60)
    assert compared.wait(60) and not case_derivation.waits(cid)
    assert database._active_headroom is not None and database._headroom_thread == account_identity._worker.ident
    meanwhile = listed()
    on.set()
    assert meanwhile[asked] == (before[asked] if read == "before" else unconfirmed)
    assert meanwhile[cid]["certainty"] == unconfirmed["certainty"]
    assert account_identity.wait_idle(60)
    assert listed()[asked] == before[asked]


def test_what_was_kept_is_dropped_with_the_commit(client, database, monkeypatch, held):
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    cid = released(database, monkeypatch)
    monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 5120)
    kept, real = [], database.after_db_scope

    def noted(callback, *args):
        real(lambda: kept.append((len(pages_beside._kept), database._lock._is_owned(), stale())) if callback is pages_beside.drop else None)
        real(callback, *args)  # runs first
    monkeypatch.setattr(database, "after_db_scope", noted)
    assert case_derivation.settle(cid)
    assert kept == [(0, True, set())]


@pytest.mark.parametrize("ends", ["gives way", "memory", "closes"])
def test_nothing_is_kept_however_the_derivation_ends(database, monkeypatch, ends):
    cid = released(database, monkeypatch)
    monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 5120)
    seen, error = [], {"gives way": foreground.GaveWay, "memory": duckdb.OutOfMemoryException, "closes": InterruptedError}[ends]

    def fails(_):
        seen.append(len(pages_beside._kept))
        if ends == "closes":
            case_derivation._ended.set()
        raise error("SYN")
    monkeypatch.setattr(mirror_pairs, "rebuild", fails)
    if ends == "gives way":
        monkeypatch.setattr(upgrade_reread, "_yield_to_user", lambda gave_way, *_, **__: gave_way > 1 and case_derivation._ended.set())
    assert not case_derivation.settle(cid)
    assert seen and all(seen) and not pages_beside._kept and foreground.work is None


def test_a_page_that_does_not_fit_is_not_kept(client, database, monkeypatch, held):
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    cid = released(database, monkeypatch)
    monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 5120)
    first, beside, _ = opening(cid)
    stats = len(pickle.dumps(cases.stats(str(cid))))
    monkeypatch.setattr(pages_beside, "KEPT_BYTES", stats)
    there, go = held(mirror_pairs, "rebuild")
    worker = deriving(cid)
    assert there.wait(60)
    assert sum(map(len, pages_beside._kept.values())) <= stats
    found = answers(client, {**first, **beside})
    assert (found["stats"][0], found["canvas"][0]) == (200, 409)
    assert found["canvas"][1]["detail"] == case_derivation.BUSY and found["cases"][0] == 200
    go.set()
    worker.join(60)


def test_a_smaller_case_is_read_beside_the_derivation(client, database, make_case, monkeypatch, held):
    from test_cross_source_support import register
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    cid = released(database, monkeypatch)
    other = make_case("SYN other")
    register(client, other, payer("2026-01-02 10:00:00"))
    assert account_identity.wait_idle(60)
    first, beside, others = opening(other)
    flow = database.q_raw("select min(id) id from flows where case_id=?", [other])[0]["id"]
    beside["sources"] = f"/api/v1/cases/{other}/flows/{flow}/sources"
    before = answers(client, {**first, **beside})
    monkeypatch.setattr(upgrade_reread, "large_write", lambda case_id, **_: int(case_id) == cid)
    there, go = held(mirror_pairs, "rebuild")
    worker = deriving(cid)
    assert there.wait(60)
    assert answers(client, {**first, **beside}) == before
    live = answers(client, {name: others[name] for name in ("accounts", "second page", "resolution")})
    assert {status for status, _ in live.values()} == {200}
    # Large too, and not the one being derived: its own words.
    monkeypatch.setattr(upgrade_reread, "large_write", lambda case_id, **_: True)
    [(status, body)] = answers(client, {"accounts": others["accounts"]}).values()
    assert (status, body["detail"]) == (409, "后台正在核对流水，请稍后再试。")
    go.set()
    worker.join(60)


def test_what_the_user_enters_in_the_last_round_is_saved_or_refused_whole(client, database, make_case, monkeypatch, held):
    """In its last round the derivation gives way to nobody. A canvas is saved beside it. Anything else a click enters,
    in any case, is refused within seconds and nothing of it is written; the page keeps it, and entered again after the
    derivation it is there. What is no request of the user's waits, and so does the import of a file."""
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    monkeypatch.setattr(upgrade_reread, "RETRY_AFTER", ())
    monkeypatch.setattr(foreground, "SOON", 0.3)
    cid = released(database, monkeypatch)
    other = make_case("SYN other")
    monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 5120)
    there, go = held(mirror_pairs, "rebuild")
    worker = deriving(cid)
    assert there.wait(60)
    assert foreground.work.gives_way is False
    saved = client.post("/api/canvases/save", json={"case_id": cid, "name": "SYN beside", "snapshot": {"nodes": []}})
    assert saved.status_code == 200, saved.text
    assert "SYN beside" in [canvas["name"] for canvas in client.get(f"/api/canvases?case_id={cid}").json()]
    def account():
        return client.get(f"/api/graph?case_id={cid}").json()["nodes"][0]["account"]
    whose = account()
    entered = {"main account": ("/api/main-accounts", {"case_id": cid, "account": whose, "is_main": True, "on": True}),
               "number": ("/api/account-ids/set", {"case_id": cid, "account": whose, "id_no": "110101199001010011"}),
               "focus": ("/api/focus-nodes/set", {"case_id": cid, "account": whose, "on": True, "scale": 2}),
               "other case": ("/api/main-accounts", {"case_id": other, "account": "SYN-Y", "on": True}),
               "new case": ("/api/v1/cases", {"name": "SYN new"})}
    marks = ("main_accounts", "account_ids", "focus_nodes", "cases")

    def contents():
        with database.read_snapshot():
            return {table: database.q_raw(f"select * from {table} order by all") for table in marks}
    before = contents()
    began = time.monotonic()
    for name, (path, body) in entered.items():
        refused = client.post(path, json=body)
        assert refused.status_code == 409, (name, refused.text)
        assert "后台正在核对" in refused.text
        assert refused.headers.get("X-FundsTrace-Case") == "waits" or refused.json()["error"]["code"] == "case_waits"
    assert time.monotonic() - began < 30
    assert contents() == before
    done = []

    def by_the_program():
        with database.transaction():
            done.append("program")

    def file():
        with foreground.request("POST", f"/api/v1/cases/{other}/imports/preview"), database._lock:
            done.append("import")
    waiting = [threading.Thread(target=target, daemon=True) for target in (by_the_program, file)]
    for thread in waiting:
        thread.start()
    time.sleep(1.5)
    assert not done and worker.is_alive()
    go.set()
    for thread in (worker, *waiting):
        thread.join(60)
    assert sorted(done) == ["import", "program"]
    assert case_derivation.reason(cid) is None and account_identity.wait_idle(60)
    for name in ("main account", "number", "focus", "new case"):
        path, body = entered[name]
        body = {**body, "account": account()} if "account" in body else body
        assert client.post(path, json=body).status_code in (200, 201), name


@pytest.mark.parametrize("whole", [True, False])
def test_a_page_and_a_save_wait_for_work_on_a_small_case(client, database, monkeypatch, whole):
    """Such work is over in seconds, also on a slow computer. The wait has an end all the same, and says why."""
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    monkeypatch.setattr(upgrade_reread, "RETRY_AFTER", ())
    monkeypatch.setattr(foreground, "SOON", 0.1)
    cid = released(database, monkeypatch)
    monkeypatch.setattr(case_derivation, "OPENING_ROWS", 10**6)
    there, go, found = threading.Event(), threading.Event(), {}

    def works():
        with pages_beside.prepared(cid, whole=whole), database._lock:
            there.set()
            assert go.wait(120)

    def asks(method, path):
        try:
            with foreground.request(method, path), database._lock:
                found[method] = "answered"
        except foreground.KeptWaiting as error:
            found[method] = error.status_code, error.detail
    worker = threading.Thread(target=works, daemon=True)
    worker.start()
    assert there.wait(60) and foreground.work.brief

    def both():
        asking = [threading.Thread(target=asks, args=request, daemon=True) for request in (
            ("GET", f"/api/v1/cases/{cid}/flows"), ("POST", "/api/main-accounts"))]
        for thread in asking:
            thread.start()
        return asking
    try:
        with monkeypatch.context() as short:
            short.setattr(foreground, "BRIEF", 0.5)
            for thread in both():
                thread.join(30)
            assert found == dict.fromkeys(("GET", "POST"), (409, "后台正在核对流水，请稍后再试。"))
        found.clear()
        asking = both()
        time.sleep(1.0)
        assert not found and all(thread.is_alive() for thread in asking)
    finally:
        go.set()
    for thread in (worker, *asking):
        thread.join(60)
    assert found == {"GET": "answered", "POST": "answered"} and foreground.work is None


def test_a_write_that_has_begun_is_not_refused(client, database, monkeypatch, held):
    """A request may take the lock more than once. Refused between two, it would be left half done."""
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    monkeypatch.setattr(upgrade_reread, "RETRY_AFTER", ())
    monkeypatch.setattr(foreground, "SOON", 0.3)
    cid = released(database, monkeypatch)
    there, go = held(mirror_pairs, "rebuild")
    first, second, done = threading.Event(), threading.Event(), []

    def writes():
        with foreground.request("POST", "/api/main-accounts"):
            with database._lock:
                first.set()
            assert second.wait(60)
            with database._lock:
                done.append(True)
    writer = threading.Thread(target=writes, daemon=True)
    writer.start()
    assert first.wait(30)
    monkeypatch.setattr(upgrade_reread, "_yield_to_user", lambda *_, **__: None)
    worker = deriving(cid)
    assert there.wait(60)
    second.set()
    writer.join(2)
    assert writer.is_alive() and not done
    go.set()
    writer.join(60)
    worker.join(60)
    assert done


def test_a_large_case_opens_while_its_books_are_compared(client, database, make_case, monkeypatch, held):
    from test_cross_source_support import register
    monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 5120)
    cid, other = make_case("SYN large"), make_case("SYN other")
    register(client, other, payer("2026-01-02 10:00:00"))
    assert account_identity.wait_idle(60)
    register(client, cid, payer("2026-01-02 10:00:00"))
    assert account_identity.wait_idle(60)
    there, go = held(account_identity, "_compared")
    with database.transaction():
        account_identity.read_again(cid)  # as an answer about two of its rows does
    assert there.wait(60) and database._active_headroom is not None
    first, beside, others = opening(cid)
    flow = database.q_raw("select min(id) id from flows where case_id=?", [cid])[0]["id"]
    beside["sources"] = f"/api/v1/cases/{cid}/flows/{flow}/sources"
    found = answers(client, {**first, **beside})
    assert {status for status, _ in found.values()} == {200}
    assert found["stats"][1]["flows"] == 1 and found["stats"][1]["analysis_revision"] == found["canvas"][1]["analysis_revision"]
    [(status, body)] = answers(client, {"second page": others["second page"]}).values()
    assert (status, body["error"]["code"], body["error"]["message"]) == (409, "case_waits", case_derivation.BUSY)
    # A write to another case changes nothing here; one to this case, and what was read before it is not shown any more.
    with database.transaction():
        analysis_snapshot.invalidate(other)
    assert answers(client, {"stats": first["stats"]})["stats"][0] == 200
    with database.transaction():
        analysis_snapshot.invalidate(cid)
    refused = answers(client, first)
    assert (refused["stats"][0], refused["canvas"][0]) == (409, 200)
    # A case that is deleted is gone at once.
    with database.transaction():
        for table in ("analysis_state", "cases"):
            database.x(f"delete from {table} where {'id' if table == 'cases' else 'case_id'}=?", [cid])
    assert answers(client, {"stats": first["stats"]})["stats"][0] == 404
    go.set()
    assert account_identity.wait_idle(60) and foreground.work is None


def test_a_user_who_keeps_saving_does_not_keep_the_derivation_from_ending(client, database, monkeypatch):
    """Each save makes it give way and is stored. After the last of ``RETRY_AFTER`` it is derived to its end."""
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    monkeypatch.setattr(foreground, "SOON", 0.3)
    cid = released(database, monkeypatch)
    rounds = len(upgrade_reread.RETRY_AFTER)
    assert rounds == 3  # five in the program (``released`` leaves out the quiet between them)
    monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 5120)
    monkeypatch.setattr(foreground, "AFTER_WRITE", 0.0)
    began, answered, real = [], [], mirror_pairs.rebuild

    def save(scale):
        answered.append(client.post("/api/focus-nodes/set", json={"case_id": cid, "account": whose, "on": True, "scale": scale}).status_code)

    def always_saving(*args, **options):
        began.append(foreground.work.gives_way)
        user = threading.Thread(target=save, args=(1 + len(began),), daemon=True)
        user.start()
        until = time.monotonic() + 30
        while user.is_alive() and time.monotonic() < until:
            # A statement as long as those of a large case: interrupted once the save has waited.
            database.con().execute("select sum(hash(a.range)) from range(20000) a, range(20000) b").fetchall()
        return real(*args, **options)
    whose = client.get(f"/api/graph?case_id={cid}").json()["nodes"][0]["account"]
    monkeypatch.setattr(mirror_pairs, "rebuild", always_saving)
    assert case_derivation.settle(cid)
    assert began == [True] * rounds + [False]
    until = time.monotonic() + 30
    while len(answered) <= rounds and time.monotonic() < until:
        time.sleep(0.05)
    assert answered == [200] * rounds + [409]
    assert case_derivation.reason(cid) is None and not pages_beside._kept


def one_round(client, database, monkeypatch):
    """A case that waits, a save of a mark that is refused after 3 seconds, and the rounds begun."""
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    monkeypatch.setattr(foreground, "GIVING_WAY", 3.0)
    cid = released(database, monkeypatch)
    monkeypatch.setattr(upgrade_reread, "LARGE_WRITE_BYTES", 5120)
    whose = client.get(f"/api/graph?case_id={cid}").json()["nodes"][0]["account"]
    rounds, real = [], case_derivation._derive

    def save(scale):
        began = time.monotonic()
        answer = client.post("/api/focus-nodes/set", json={"case_id": cid, "account": whose, "on": True, "scale": scale})
        assert time.monotonic() - began < 10
        return answer.status_code
    monkeypatch.setattr(case_derivation, "_derive", lambda *args: (rounds.append(1), real(*args)))
    return cid, save, rounds


def test_a_save_refused_before_the_derivation_can_end_is_saved_when_it_is_repeated(client, database, monkeypatch, held):
    """It calculates for longer than a save waits, without a statement. The save is refused, and the round ends all the
    same at its next point: the user who repeats it is not refused each time until the derivation has ended."""
    cid, save, rounds = one_round(client, database, monkeypatch)
    there, go = held(mirror_pairs, "rebuild")
    began_again = threading.Event()
    real = upgrade_reread._yield_to_user

    def quiet(times, *args, **options):  # The round after this one waits for the test, not 30 seconds.
        if times:
            assert began_again.wait(120)
        return real(0, *args, **options)
    monkeypatch.setattr(upgrade_reread, "_yield_to_user", quiet)
    worker = deriving(cid)
    assert there.wait(60)
    assert save(2) == 409 and not foreground._waits and worker.is_alive()
    go.set()
    assert save(2) == 200 and len(rounds) == 1 and case_derivation.reason(cid) == "pending"
    began_again.set()
    worker.join(120)
    assert len(rounds) == 2 and case_derivation.reason(cid) is None


def test_a_long_calculation_without_a_statement_ends_for_a_save(client, database, monkeypatch):
    cid, save, rounds = one_round(client, database, monkeypatch)
    there, real, reached = threading.Event(), mirror_pairs.rebuild, []

    def calculates(*args, **options):
        if not there.is_set():
            there.set()
            for _ in foreground.steps(range(6000)):
                reached.append(time.sleep(0.01))
        return real(*args, **options)
    monkeypatch.setattr(mirror_pairs, "rebuild", calculates)
    worker = deriving(cid)
    assert there.wait(60)
    assert save(2) == 200 and len(reached) < 1000
    worker.join(120)
    assert len(rounds) == 2 and case_derivation.reason(cid) is None
    assert list(foreground.steps(range(3))) == [0, 1, 2] and foreground.may_give_way() is None


def test_the_deletion_of_expired_uploads_is_a_click_like_any_other(client, database, monkeypatch, held):
    """In the last round it is refused as others are, and its preview, which only reads, ends no round."""
    monkeypatch.setattr(imports, "recover_interrupted", lambda: None)
    monkeypatch.setattr(foreground, "SOON", 0.3)
    cid = released(database, monkeypatch)
    there, go = held(mirror_pairs, "rebuild")
    seen = []
    real = foreground.waited

    def waited(owner, since):
        seen.append((foreground.reads(), foreground.kept_waiting(0)))
        return real(owner, since)
    monkeypatch.setattr(foreground, "waited", waited)
    worker = deriving(cid)
    assert there.wait(60)
    path = f"/api/v1/cases/{cid}/imports/cleanup"
    preview = client.post(path, json={"dry_run": True})
    assert (preview.status_code, preview.json()["error"]["code"]) == (409, "case_waits")
    assert seen and set(seen) == {(True, False)}
    seen.clear()
    monkeypatch.setattr(foreground, "GIVING_WAY", 1.0)
    refused = client.post(path, json={"dry_run": False})
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "case_waits")
    assert set(seen) == {(False, True)}
    go.set()
    worker.join(120)
    assert case_derivation.reason(cid) is None
    assert client.post(path, json={"dry_run": False}).status_code == 200


def test_a_source_whose_transaction_is_gone_is_counted_and_not_listed(client, database, make_case):
    from test_cross_source_support import register
    cid = make_case("SYN gone")
    register(client, cid, payer("2026-01-02 10:00:00"))
    flow = database.q_raw("select min(id) id from flows where case_id=?", [cid])[0]["id"]
    before = client.get(f"/api/v1/cases/{cid}/flows/{flow}/sources").json()
    source = database.q_raw("select source_id from flow_sources where flow_id=?", [flow])[0]["source_id"]
    with database.transaction():
        for number in (flow, 999_999):
            database.x("delete from event_members where case_id=? and flow_id=?", [cid, number])
            database.x("insert into event_members(case_id,flow_id,event_id,status,reason) values (?,?,'SYN-E','confirmed','synthetic')", [cid, number])
        database.x("insert into flow_sources(case_id,source_id,flow_id,source_row,disposition) values (?,?,999999,9,'accepted')", [cid, source])
    answer = client.get(f"/api/v1/cases/{cid}/flows/{flow}/sources")
    assert answer.status_code == 200, answer.text
    assert [item["observation_flow_id"] for item in answer.json()["items"]] == [str(flow)]
    assert answer.json()["total"] == before["total"] + 1
