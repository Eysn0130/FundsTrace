"""The upgrade re-read takes no further case while the user writes or imports. Synthetic cases only."""
import threading
import time
import uuid

import pytest

from app import foreground
from app.services import import_intake_queue, imports, upgrade_reread

HEADER = "交易时间,本方账号,对方账号,交易金额,收付标志,币种\n"
ROW = "2026-03-01 10:00:00,000101,000202,100.00,收,CNY\n"


@pytest.fixture
def two_cases(database, make_case, monkeypatch):
    """Two cases due; ``taken`` says what the worker took, each case held under the write lock for a while."""
    cases = [make_case("Synthetic due A"), make_case("Synthetic due B")]
    taken, waiting, holding = [], [], threading.Event()
    done = set()
    monkeypatch.setattr(upgrade_reread, "_due", lambda: [case for case in cases if case not in done])

    def reread(case_id):
        with database._lock:
            taken.append(case_id)
            waiting.append(foreground._open)
            holding.set()
            time.sleep(0.5)
        done.add(case_id)
        return "current"

    monkeypatch.setattr(upgrade_reread, "reread_case", reread)
    yield cases, taken, holding
    foreground.reset()
    import_intake_queue._listed_here.clear()
    upgrade_reread.wait_idle(30)
    assert not any(waiting), "a case was taken while a request waited"


def _holds(taken, expected, seconds=1.0):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        assert taken == expected
        time.sleep(0.02)


def test_a_write_that_waits_for_a_case_is_answered_before_the_next_case(client, two_cases):
    cases, taken, holding = two_cases
    assert upgrade_reread._start(upgrade_reread._drain)
    assert holding.wait(10)
    created = client.post("/api/v1/cases", json={"name": "Synthetic new case"})
    assert created.status_code == 201, created.text
    assert taken == cases[:1]
    upgrade_reread.wait_idle(30)
    assert taken == cases


def test_the_users_next_request_also_comes_before_the_next_case(client, two_cases, monkeypatch):
    cases, taken, holding = two_cases
    monkeypatch.setattr(foreground, "AFTER_WRITE", 60.0)
    assert upgrade_reread._start(upgrade_reread._drain)
    assert holding.wait(10)
    client.post("/api/v1/cases", json={"name": "Synthetic new case"}).raise_for_status()
    _holds(taken, cases[:1])
    foreground.reset()  # the pause is over
    upgrade_reread.wait_idle(30)
    assert taken == cases


def test_no_case_is_taken_while_an_import_is_written(client, two_cases, monkeypatch):
    cases, taken, _holding = two_cases
    release, real = threading.Event(), imports._run

    def run(import_id, *args, **kwargs):
        assert release.wait(30)
        return real(import_id, *args, **kwargs)

    monkeypatch.setattr(imports, "_run", run)
    base = f"/api/v1/cases/{cases[1]}/imports"
    ready = client.post(base + "/preview", files={"file": ("a.csv", (HEADER + ROW).encode())}).raise_for_status().json()
    client.post(f"{base}/{ready['import_id']}/commit", json={
        "mode": ready["mode"], "mapping": ready["mapping"], "mark_accounts": []}).raise_for_status()
    assert upgrade_reread._start(upgrade_reread._drain)
    try:
        _holds(taken, [])
    finally:
        release.set()
    upgrade_reread.wait_idle(30)
    assert taken == cases


@pytest.mark.parametrize("ends", ("read", "stopped", "left"))
def test_files_still_listed_hold_the_next_case_back(client, two_cases, monkeypatch, ends):
    cases, taken, _holding = two_cases
    monkeypatch.setattr(foreground, "AFTER_IMPORT", 0.01)
    group = uuid.uuid4().hex
    base = f"/api/v1/cases/{cases[0]}/imports/selections"
    listed = client.post(base, json={"group_id": group, "entries": [{"position": 0, "name": "a.csv", "directory": False,
        "files": [{"relative_name": "a.csv", "size_bytes": len((HEADER + ROW).encode())}]}]}).raise_for_status().json()["items"]
    entry = listed[0]["entry_id"]
    assert upgrade_reread._start(upgrade_reread._drain)
    _holds(taken, [])
    if ends == "read":
        ready = client.post(f"/api/v1/cases/{cases[0]}/imports/preview",
                            files={"file": ("a.csv", (HEADER + ROW).encode())}).raise_for_status().json()
        import_intake_queue.bind(cases[0], entry, [ready["import_id"]], False)
    elif ends == "stopped":
        client.delete(f"{base}/{entry}").raise_for_status()
    else:
        monkeypatch.setattr(upgrade_reread, "QUEUED_IMPORT_LIMIT", 0.0)
    upgrade_reread.wait_idle(30)
    assert taken == cases


def test_a_case_deleted_while_the_worker_waited_is_left_alone(client, database, two_cases, make_case, monkeypatch):
    cases, taken, holding = two_cases
    monkeypatch.setattr(foreground, "AFTER_WRITE", 60.0)
    assert upgrade_reread._start(upgrade_reread._drain)
    assert holding.wait(10)
    client.delete(f"/api/cases/{cases[1]}").raise_for_status()
    foreground.reset()
    upgrade_reread.wait_idle(30)
    assert taken == cases[:1]
    assert database.q_raw("select 1 from case_rereads where case_id=?", [cases[1]]) == []
