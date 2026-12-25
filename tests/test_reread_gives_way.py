"""A case being re-read gives way to the user, whole, and is read again later. Synthetic cases only."""
import threading
import time

import pytest

from app import foreground
from app.services import imports, upgrade_reread
from test_upgrade_reread import HEADER, ROWS, counted, facts, load, status, tracked, upgrade
from test_upgrade_reread import _former_amount_sign, old_case  # noqa: F401 - fixtures


@pytest.fixture(autouse=True)
def _soon(monkeypatch):
    monkeypatch.setattr(upgrade_reread, "GIVE_WAY_AFTER", 0.2)
    monkeypatch.setattr(upgrade_reread, "RETRY_AFTER", (0.5,) * 5)


def _once(monkeypatch, name, stop, module=upgrade_reread):
    """``stop`` runs before the first call of one step of the re-read."""
    real, reached, calls = getattr(module, name), threading.Event(), []

    def step(*args, **kwargs):
        calls.append(None)
        if len(calls) == 1:
            reached.set()
            stop()
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, step)
    return reached


def _long_statement(database):
    return lambda: database.q_raw("select count(*) from range(1000000000) a, range(100000) b where a.range+b.range=-1")


@pytest.mark.parametrize("step", ("_snapshot", "_withdraw_originals", "_follow", "_write_mapping"))
def test_a_write_that_waits_ends_the_rereads_write_whole_and_it_is_read_again(client, database, old_case, monkeypatch, step):
    before, canvas = facts(database, old_case), tracked(database, old_case)
    upgrade(monkeypatch)
    after_it, outcomes, real = [], [], upgrade_reread.reread_case

    def reread(case_id, **how):
        outcomes.append(real(case_id, **how))
        after_it.append((facts(database, old_case), status(client, old_case)["state"]))
        return outcomes[-1]

    monkeypatch.setattr(upgrade_reread, "reread_case", reread)
    reached = _once(monkeypatch, step, _long_statement(database))
    assert upgrade_reread._start(upgrade_reread._drain)
    assert reached.wait(30)
    started = time.monotonic()
    client.post("/api/v1/cases", json={"name": "Synthetic new case"}).raise_for_status()
    assert time.monotonic() - started < 10
    upgrade_reread.wait_idle(60)
    assert outcomes == ["gave_way", "current"]
    left, state = after_it[0]
    assert state == "pending" and left == before  # nothing of the new reading, nor a session of it
    assert counted(client, old_case) == (3, "150.00")
    assert tracked(database, old_case) == canvas
    assert database.q_raw("select 1 from import_sessions where case_id=? and stage<>'done'", [old_case]) == []
    folders = [path for path in (upgrade_reread.revision_root() / str(old_case)).iterdir()]
    assert len(folders) == 1  # the revision of the reading that was written


def test_an_interruption_that_is_caught_on_the_way_never_reaches_the_commit(client, database, old_case, monkeypatch):
    before = facts(database, old_case)
    upgrade(monkeypatch)

    def swallowed():
        until = time.monotonic() + 1
        while time.monotonic() < until:
            try:
                database.q_raw("select 1")
            except Exception:
                pass

    reached = _once(monkeypatch, "_follow", swallowed)
    monkeypatch.setattr(foreground, "kept_waiting", lambda _seconds: reached.is_set())
    assert upgrade_reread.reread_case(old_case) == "gave_way"
    assert facts(database, old_case) == before


def test_reading_an_original_inside_the_write_stops_at_its_next_rows(client, database, old_case, monkeypatch):
    before = facts(database, old_case)
    upgrade(monkeypatch)
    monkeypatch.setattr(upgrade_reread, "_PARSED_RECORDS", 0)  # parsed at the write
    from app import import_progress
    real, reached = imports._parse_committed, threading.Event()

    def parse(*args):
        reached.set()
        for row in range(1000):  # no statement runs here
            time.sleep(0.01)
            import_progress.rows_read(row)
        return real(*args)

    monkeypatch.setattr(imports, "_parse_committed", parse)
    monkeypatch.setattr(foreground, "kept_waiting", lambda _seconds: reached.is_set())
    started = time.monotonic()
    assert upgrade_reread.reread_case(old_case) == "gave_way"
    assert time.monotonic() - started < 8
    assert facts(database, old_case) == before


def test_a_preview_takes_the_slot_a_reread_reads_with(client, database, old_case, make_case, monkeypatch):
    other = make_case("Synthetic case of the user's")
    upgrade(monkeypatch)
    from app import import_progress
    real, reached, done = imports._upload_sync, threading.Event(), []

    def upload(cancelled, *args, **how):
        if how.get("redo_probe_of") and not done:
            done.append(None)
            reached.set()
            for row in range(3000):
                time.sleep(0.01)
                import_progress.rows_read(row)
        return real(cancelled, *args, **how)

    monkeypatch.setattr(imports, "_upload_sync", upload)
    assert upgrade_reread._start(upgrade_reread._drain)
    assert reached.wait(30)
    load(client, other, HEADER + ROWS)  # its preview is not refused
    upgrade_reread.wait_idle(60)
    assert status(client, old_case)["state"] == "current"


def test_a_case_that_gave_way_five_times_is_read_to_its_end(client, old_case, monkeypatch):
    upgrade(monkeypatch)
    monkeypatch.setattr(upgrade_reread, "RETRY_AFTER", (0.0,) * 5)
    monkeypatch.setattr(foreground, "kept_waiting", lambda _seconds: True)
    real, outcomes = upgrade_reread.reread_case, []
    monkeypatch.setattr(upgrade_reread, "reread_case",
                        lambda case_id, **how: outcomes.append(real(case_id, **how)) or outcomes[-1])
    slow = upgrade_reread._follow
    monkeypatch.setattr(upgrade_reread, "_follow", lambda case_id: (time.sleep(0.3), slow(case_id)))
    assert upgrade_reread._drain() == {"reread": 1, "skipped": 0}
    assert outcomes == ["gave_way"] * 5 + ["current"]


def test_the_other_cases_come_first_and_the_wait_before_a_retry_grows(client, database, make_case, monkeypatch):
    cases = [make_case("Synthetic A"), make_case("Synthetic B")]
    done, calls, waits = set(), [], []
    monkeypatch.setattr(upgrade_reread, "_due", lambda: [case for case in cases if case not in done])
    monkeypatch.setattr(upgrade_reread, "_yield_to_user", lambda times=0, since=0.0: waits.append(times) or True)

    def reread(case_id, **how):
        calls.append(case_id)
        if case_id == cases[0] and calls.count(case_id) < 3:
            return "gave_way"
        done.add(case_id)
        return "current"

    monkeypatch.setattr(upgrade_reread, "reread_case", reread)
    assert upgrade_reread._drain() == {"reread": 2, "skipped": 0}
    assert calls == [cases[0], cases[1], cases[0], cases[0]] and waits == [0, 0, 1, 2]


def test_a_retry_waits_for_a_quiet_but_not_for_ever(monkeypatch):
    monkeypatch.setattr(foreground, "busy", lambda: False)
    monkeypatch.setattr(foreground, "idle_for", lambda: 0.1)  # the user keeps writing
    monkeypatch.setattr(upgrade_reread, "RETRY_AFTER", (60.0,) * 5)
    monkeypatch.setattr(upgrade_reread, "RETRY_LIMIT", 0.5)
    started = time.monotonic()
    assert upgrade_reread._yield_to_user(1, started) and time.monotonic() - started >= 0.5
    assert upgrade_reread._yield_to_user() and time.monotonic() - started < 5  # a case that never gave way
    monkeypatch.setattr(upgrade_reread, "_requeued", {1})
    assert upgrade_reread._yield_to_user(1, time.monotonic()) is False


def test_only_a_write_of_the_users_counts_as_waiting(client, database, make_case):
    cid = make_case("Synthetic case")
    counts = {}

    def asks(name, call):
        with database._lock:
            thread = threading.Thread(target=call)
            thread.start()
            time.sleep(0.5)
            counts[name] = foreground.kept_waiting(0.2)
        thread.join(30)

    asks("write", lambda: client.post("/api/v1/cases", json={"name": "Synthetic new case"}))
    asks("canvas", lambda: client.post("/api/canvases/save", json={"case_id": cid, "name": "a", "snapshot": {"nodes": [], "edges": []}}))
    asks("read", lambda: client.get("/api/cases"))
    asks("background", lambda: database.q("select 1"))
    assert counts == {"write": True, "canvas": True, "read": False, "background": False}
    assert not foreground._waits


@pytest.mark.parametrize("method,path,kind", (
    ("POST", "/api/v1/cases/1/imports/preview", "import"), ("POST", "/api/v1/cases/1/imports/directory/preview", "import"),
    ("POST", "/api/import/commit", "import"), ("POST", "/api/v1/cases/1/reread/sources/a/preview", "import"),
    ("DELETE", "/api/batches/1", "write"), ("POST", "/api/canvases/save", "write"), ("POST", "/api/cases/import", "write"),
    ("GET", "/api/v1/cases/1/imports/a", "read")))
def test_how_long_the_next_case_waits_after_each_request(monkeypatch, method, path, kind):
    foreground.reset()
    monkeypatch.setattr(foreground, "AFTER_WRITE", 5.0)
    monkeypatch.setattr(foreground, "AFTER_IMPORT", 50.0)
    with foreground.request(method, path):
        assert foreground.busy()
    left = foreground._quiet_from - time.monotonic()
    assert (left <= 0 if kind == "read" else 0 < left <= 5 if kind == "write" else 5 < left <= 50)
    assert bool(foreground.imported_at) == (kind == "import")
    foreground.reset()


def test_a_write_asked_to_give_way_never_passes_its_end():
    gives_way = upgrade_reread._GivesWay(threading.Event())
    statements = type("Connection", (), {"interrupt": lambda self: None})()
    with pytest.raises(foreground.GaveWay):
        with gives_way.writing(statements):
            gives_way.asked.set()  # and no later statement was there to fail
    with upgrade_reread._GivesWay(None).writing(statements):
        pass


def test_a_case_deleted_as_it_gave_way_leaves_no_state(client, database, old_case, make_case, monkeypatch):
    from app import case_packages
    make_case("Synthetic kept")  # the last case cannot be deleted
    upgrade(monkeypatch)
    monkeypatch.setattr(foreground, "kept_waiting", lambda _seconds: True)
    slow, discard = upgrade_reread._follow, upgrade_reread._discard
    monkeypatch.setattr(upgrade_reread, "_follow", lambda case_id: (time.sleep(0.3), slow(case_id)))
    monkeypatch.setattr(upgrade_reread, "_discard",
                        lambda *args: (discard(*args), case_packages.delete_package_case(old_case)))
    assert upgrade_reread.reread_case(old_case) == "gave_way"
    assert database.q_raw("select 1 from case_rereads where case_id=?", [old_case]) == []


def test_a_case_the_user_asks_for_again_does_not_wait_out_its_pause(database, make_case, monkeypatch):
    case, calls, waits = make_case("Synthetic A"), [], []
    monkeypatch.setattr(upgrade_reread, "_due", lambda: [case] if len(calls) < 2 else [])
    monkeypatch.setattr(upgrade_reread, "_yield_to_user", lambda times=0, since=0.0: waits.append(times) or True)

    def reread(case_id, **how):
        calls.append(case_id)
        if len(calls) == 1:
            upgrade_reread._requeued.add(case_id)  # as "apply" does
            return "gave_way"
        return "current"

    monkeypatch.setattr(upgrade_reread, "reread_case", reread)
    assert upgrade_reread._drain() == {"reread": 1, "skipped": 0}
    assert waits == [0, 0]
