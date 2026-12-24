"""A selection of several files is kept as a list from the moment it is chosen.

Before, the list lived only in the page: a stop after the first file lost the
rest without a trace. Synthetic rows only.
"""
import pytest

from app import db
from app.services import import_intake_queue as queue, imports
from app.services.cases import ServiceError
import asyncio
import time
from types import SimpleNamespace
import io

from fastapi import UploadFile

from test_import_tasks import body, poll

GROUP = "0" * 31 + "1"


def _csv(tag, amount):
    return ("交易时间,付款账号,收款账号,交易金额,本方账号\n"
            f"2026-01-01 10:00:00,000SYN-{tag},000SYN-B,{amount},000SYN-{tag}\n").encode()


def _listed(*names):
    return [{"position": index, "name": name, "directory": False,
             "files": [{"relative_name": name, "size_bytes": 10 + index, "modified_ms": 1}]} for index, name in enumerate(names)]


def upload(case, name, data):
    return asyncio.run(imports.upload(str(case), UploadFile(filename=name, file=io.BytesIO(data))))


@pytest.fixture
def case(database, make_case):
    return str(make_case())


def test_files_not_reached_before_a_stop_are_still_owed_and_done_ones_are_not(case):
    listed = queue.record(case, GROUP, _listed("a.csv", "b.csv", "c.csv"))["items"]
    assert [item["state"] for item in listed] == ["missing"] * 3
    first = upload(case, "a.csv", _csv("A", "1.00"))
    queue.bind(case, listed[0]["entry_id"], [first["import_id"]], True)
    # A preview nothing was committed from is still owed: after a stop nobody would confirm it.
    assert [item["name"] for item in queue.pending(case)["items"]] == ["a.csv", "b.csv", "c.csv"]
    imports.commit(case, first["import_id"], body(first, material_group_id=GROUP))
    poll(case, first["import_id"])
    owed = queue.pending(case)["items"]
    assert [(item["name"], item["position"], item["group_id"], item["state"]) for item in owed] == [
        ("b.csv", 1, GROUP, "missing"), ("c.csv", 2, GROUP, "missing")]
    assert owed[0]["files"] == [{"relative_name": "b.csv", "size_bytes": 11, "modified_ms": 1}]
    # The same list sent again (a retry) adds nothing.
    assert len(queue.record(case, GROUP, _listed("a.csv", "b.csv", "c.csv"))["items"]) == 3
    assert len(db.q_raw("select 1 from import_intake_entries")) == 3


def test_a_removed_file_is_not_owed_and_a_second_preview_discards_the_first(case):
    listed = queue.record(case, GROUP, _listed("a.csv", "b.csv"))["items"]
    queue.remove(case, listed[1]["entry_id"])
    assert [item["name"] for item in queue.pending(case)["items"]] == ["a.csv"]
    with pytest.raises(ServiceError):
        queue.remove(case, listed[1]["entry_id"])
    first = upload(case, "a.csv", _csv("A", "1.00"))
    queue.bind(case, listed[0]["entry_id"], [first["import_id"]], True)
    again = upload(case, "a.csv", _csv("A", "1.00"))
    queue.bind(case, listed[0]["entry_id"], [again["import_id"]], True)
    assert not db.q_raw("select 1 from import_sessions where import_id=?", [first["import_id"]])
    imports.commit(case, again["import_id"], body(again, material_group_id=GROUP))
    poll(case, again["import_id"])
    assert queue.pending(case)["items"] == []
    other = upload(case, "x.csv", _csv("X", "2.00"))
    with pytest.raises(ServiceError) as refused:
        queue.bind(case, listed[0]["entry_id"], [other["import_id"]], True)
    assert refused.value.code == "import_intake_committed"


def test_a_list_and_its_sessions_stay_inside_their_case(case, make_case):
    listed = queue.record(case, GROUP, _listed("a.csv"))["items"]
    other = str(make_case("Synthetic other"))
    with pytest.raises(ServiceError) as mismatch:
        queue.record(other, GROUP, _listed("a.csv"))
    assert mismatch.value.code == "material_group_case_mismatch"
    with pytest.raises(ServiceError):
        queue.remove(other, listed[0]["entry_id"])
    foreign = upload(other, "a.csv", _csv("A", "1.00"))
    with pytest.raises(ServiceError) as refused:
        queue.bind(case, listed[0]["entry_id"], [foreign["import_id"]], True)
    assert refused.value.code == "import_intake_session_mismatch"
    assert queue.pending(other)["items"] == []


def test_the_list_is_reachable_over_v1(case, client):
    made = client.post(f"/api/v1/cases/{case}/imports/selections", json={"group_id": GROUP, "entries": _listed("a.csv", "b.csv")})
    assert made.status_code == 200, made.text
    entry = made.json()["items"][1]["entry_id"]
    assert client.delete(f"/api/v1/cases/{case}/imports/selections/{entry}").status_code == 200
    assert [item["name"] for item in client.get(f"/api/v1/cases/{case}/imports/selections").json()["items"]] == ["a.csv"]
    assert client.post(f"/api/v1/cases/{case}/imports/selections", json={"group_id": "x", "entries": []}).status_code == 422


def test_the_list_goes_with_its_case_and_is_not_part_of_an_upgrade_snapshot(case, make_case):
    from app import case_packages
    from app.services import upgrade_reread
    make_case("Synthetic kept")  # the last case cannot be deleted
    listed = queue.record(case, GROUP, _listed("a.csv", "b.csv"))["items"]
    first = upload(case, "a.csv", _csv("A", "1.00"))
    queue.bind(case, listed[0]["entry_id"], [first["import_id"]], True)
    tables = ("import_intake_entries", "import_intake_files", "import_intake_sessions")
    assert set(tables) <= upgrade_reread._KEPT
    case_packages.delete_package_case(case)
    for table in tables:
        assert not db.q_raw(f"select 1 from {table}"), table


def test_an_archive_read_as_batches_is_owed_until_every_batch_was_committed(case):
    listed = queue.record(case, GROUP, _listed("big.zip", "b.csv"))["items"]
    parts = [upload(case, f"part{index}.csv", _csv(f"P{index}", "1.00")) for index in range(3)]
    queue.bind(case, listed[0]["entry_id"], [part["import_id"] for part in parts], False)
    imports.commit(case, parts[0]["import_id"], body(parts[0], material_group_id=GROUP))
    poll(case, parts[0]["import_id"])
    imports.recover_interrupted()
    # While the start-up redo still has the first batch, the others are owed all the same.
    db.x("update import_sessions set stage='parsing' where import_id=?", [parts[0]["import_id"]])
    assert [(item["name"], item["state"]) for item in queue.pending(case)["items"]] == [("big.zip", "partial"), ("b.csv", "missing")]
    db.x("update import_sessions set stage='done' where import_id=?", [parts[0]["import_id"]])
    owed = queue.pending(case)["items"]
    assert [(item["name"], item["state"]) for item in owed] == [("big.zip", "partial"), ("b.csv", "missing")]
    assert owed[0]["import_ids"] == [part["import_id"] for part in parts]
    for part in parts[1:]:
        imports.commit(case, part["import_id"], body(part, material_group_id=GROUP))
        poll(case, part["import_id"])
    assert [item["name"] for item in queue.pending(case)["items"]] == ["b.csv"]


def test_a_session_answers_for_one_line_only(case):
    listed = queue.record(case, GROUP, _listed("a.csv", "b.csv"))["items"]
    first = upload(case, "a.csv", _csv("A", "1.00"))
    queue.bind(case, listed[0]["entry_id"], [first["import_id"]], True)
    with pytest.raises(ServiceError) as refused:
        queue.bind(case, listed[1]["entry_id"], [first["import_id"]], True)
    assert refused.value.code == "import_intake_session_mismatch"


# ---- going on from a kept copy -------------------------------------------------------------------------------

async def _blocks(data, size=7):
    for start in range(0, len(data), size):
        yield data[start:start + size]


def _keep(case, entry, data, ordinal=0):
    return asyncio.run(queue.store(case, entry["entry_id"], ordinal, _blocks(data)))


def _sized(*files):
    return [{"position": index, "name": name, "directory": False,
             "files": [{"relative_name": name, "size_bytes": len(data)}]} for index, (name, data) in enumerate(files)]


def test_a_kept_copy_makes_an_entry_able_to_go_on_and_is_given_up_once_it_is_not_needed(case):
    a, b = _csv("A", "1.00"), _csv("B", "2.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a), ("b.csv", b)))["items"]
    assert [item["staged"] for item in listed] == [False, False]
    assert _keep(case, listed[0], a)["stored"] is True
    assert _keep(case, listed[0], a)["stored"] is True  # sent twice: kept once
    with pytest.raises(ServiceError) as changed:
        _keep(case, listed[1], b + b"x")
    assert changed.value.code == "import_intake_file_changed"
    with pytest.raises(ServiceError):
        _keep(case, listed[1], b[:-1])
    assert [item["staged"] for item in queue.pending(case)["items"]] == [True, False]
    assert sorted(path.name for path in (queue._root() / listed[0]["entry_id"]).iterdir()) == ["0"]
    assert not (queue._root() / listed[1]["entry_id"]).exists() or not list((queue._root() / listed[1]["entry_id"]).iterdir())
    queue.remove(case, listed[0]["entry_id"])
    assert not (queue._root() / listed[0]["entry_id"]).exists()


def test_room_is_never_forced(case, monkeypatch):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a), ("b.csv", a)))["items"]
    monkeypatch.setattr(queue, "STAGED_LIMIT", len(a) + 1)
    _keep(case, listed[0], a)
    with pytest.raises(ServiceError) as full:
        _keep(case, listed[1], a)
    assert (full.value.status, full.value.code) == (507, "import_staging_unavailable")
    monkeypatch.setattr(queue, "STAGED_LIMIT", 10 ** 9)
    monkeypatch.setattr(queue.shutil, "disk_usage", lambda _path: SimpleNamespace(free=queue.FREE_RESERVE))
    with pytest.raises(ServiceError) as low:
        _keep(case, listed[1], a)
    assert low.value.code == "import_staging_unavailable"
    assert [item["staged"] for item in queue.pending(case)["items"]] == [True, False]


def _flows(case):
    return db.q_raw("select trade_time,cast(amount as varchar) amount,payer_account,payee_account,currency from flows "
                    "where case_id=? order by trade_time,amount,payer_account,payee_account", [int(case)])


def _materials(case):
    return [row["material_name"].rsplit("-", 1)[1] for row in db.q_raw(
        "select material_name from import_materials where case_id=? order by file_no", [int(case)])]


def _over_v1(client, case, entry):
    answer = client.post(f"/api/v1/cases/{case}/imports/selections/{entry['entry_id']}/preview")
    assert answer.status_code == 200, answer.text
    value = answer.json()
    started = client.post(f"/api/v1/cases/{case}/imports/{value['import_id']}/commit", json={
        "mode": value["mode"], "mapping": {**value["mapping"], "self_account": "本方账号"}, "self_accounts": [], "material_group_id": GROUP})
    assert started.status_code == 200, started.text
    assert poll(case, value["import_id"])["stage"] == "done"
    return value


def test_going_on_from_kept_copies_after_a_stop_books_what_one_run_would_have(client, make_case):
    # b repeats a's first row, so which file books it and which counts it as a duplicate depends on the order.
    a = _csv("A", "1.00")
    b = a + "2026-01-03 10:00:00,000SYN-B,000SYN-C,3.00,000SYN-B\n".encode()
    c = _csv("C", "4.00")
    files = (("a.csv", a), ("b.csv", b), ("c.csv", c))
    once = str(make_case("Synthetic one run"))
    for name, data in files:
        value = upload(once, name, data)
        imports.commit(once, value["import_id"], body(value, material_group_id="1" * 32))
        poll(once, value["import_id"])

    case = str(make_case("Synthetic stopped"))
    listed = queue.record(case, GROUP, _sized(*files))["items"]
    for entry, (_name, data) in zip(listed, files):
        _keep(case, entry, data)
    _over_v1(client, case, listed[0])
    # The process ends here: what the page knew is gone. At the next start the list still has b and c, in order.
    imports.recover_interrupted()
    queue.sweep()
    owed = queue.pending(case)["items"]
    assert [(item["name"], item["staged"]) for item in owed] == [("b.csv", True), ("c.csv", True)]
    assert not (queue._root() / listed[0]["entry_id"]).exists(), "a committed file keeps no second copy"
    # c may not overtake b.
    early = client.post(f"/api/v1/cases/{case}/imports/selections/{listed[2]['entry_id']}/preview")
    assert (early.status_code, early.json()["error"]["code"]) == (409, "import_intake_wait")
    for entry in owed:
        _over_v1(client, case, entry)
    assert queue.pending(case)["items"] == []
    queue.sweep()
    assert not any(queue._root().iterdir())
    assert _flows(case) == _flows(once)
    assert _materials(case) == _materials(once)
    dup = lambda cid: [row["n"] for row in db.q_raw(
        "select cast(json_extract(result_json,'$.rows_dup') as integer) n from import_sessions where case_id=? order by created_at", [int(cid)])]
    assert dup(case) == dup(once) == [0, 1, 0]


def test_a_later_file_waits_while_an_earlier_commit_of_the_case_is_still_running(client, case):
    a, b = _csv("A", "1.00"), _csv("B", "2.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a), ("b.csv", b)))["items"]
    for entry, data in zip(listed, (a, b)):
        _keep(case, entry, data)
    first = client.post(f"/api/v1/cases/{case}/imports/selections/{listed[0]['entry_id']}/preview").json()
    db.x("update import_sessions set stage='parsing' where import_id=?", [first["import_id"]])  # as the start-up redo leaves it
    waiting = client.post(f"/api/v1/cases/{case}/imports/selections/{listed[1]['entry_id']}/preview")
    assert (waiting.status_code, waiting.json()["error"]["code"]) == (409, "import_intake_wait")
    db.x("update import_sessions set stage='done' where import_id=?", [first["import_id"]])
    assert client.post(f"/api/v1/cases/{case}/imports/selections/{listed[1]['entry_id']}/preview").status_code == 200


def test_a_kept_copy_that_is_no_statement_is_given_up_and_stays_listed(client, case):
    junk = b"\x00\x01not a table"
    listed = queue.record(case, GROUP, [{"position": 0, "name": "junk.xlsx", "directory": False,
                                         "files": [{"relative_name": "junk.xlsx", "size_bytes": len(junk)}]}])["items"]
    _keep(case, listed[0], junk)
    answer = client.post(f"/api/v1/cases/{case}/imports/selections/{listed[0]['entry_id']}/preview")
    assert answer.status_code == 400, answer.text
    assert [(item["state"], item["staged"]) for item in queue.pending(case)["items"]] == [("missing", False)]
    again = client.post(f"/api/v1/cases/{case}/imports/selections/{listed[0]['entry_id']}/preview")
    assert again.json()["error"]["code"] == "import_intake_not_staged"


def _go_on(client, case, files):
    """What the page does when it opens the case again: every file still owed, in the order chosen. One whose copy
    was not kept is chosen again, which keeps a copy as the first choice would have."""
    data = dict(files)
    for entry in queue.pending(case)["items"]:
        if entry["state"] == "working":
            assert poll(case, entry["import_ids"][0])["stage"] == "done"
            continue
        assert entry["state"] == "missing"
        if not entry["staged"]:
            _keep(case, entry, data[entry["name"]])
        for _ in range(200):
            answer = client.post(f"/api/v1/cases/{case}/imports/selections/{entry['entry_id']}/preview")
            if answer.status_code != 409 or answer.json()["error"]["code"] != "import_intake_wait":
                break
            time.sleep(0.05)
        assert answer.status_code == 200, answer.text
        value = answer.json()
        started = client.post(f"/api/v1/cases/{case}/imports/{value['import_id']}/commit", json={
            "mode": value["mode"], "mapping": {**value["mapping"], "self_account": "本方账号"}, "self_accounts": [], "material_group_id": GROUP})
        assert started.status_code == 200, started.text
        assert poll(case, value["import_id"])["stage"] == "done"


@pytest.mark.parametrize("stop", ["listed", "copying", "copied", "previewed", "committing", "committed"])
def test_wherever_the_process_is_stopped_the_case_ends_as_one_run_would_have_left_it(client, make_case, monkeypatch, stop):
    a = _csv("A", "1.00")
    b = a + "2026-01-03 10:00:00,000SYN-B,000SYN-C,3.00,000SYN-B\n".encode()
    c = b + "2026-01-04 10:00:00,000SYN-C,000SYN-D,5.00,000SYN-C\n".encode()
    files = (("a.csv", a), ("b.csv", b), ("c.csv", c))
    once = str(make_case("Synthetic one run"))
    for name, data in files:
        value = upload(once, name, data)
        imports.commit(once, value["import_id"], body(value, material_group_id="1" * 32))
        poll(once, value["import_id"])

    case = str(make_case("Synthetic stopped"))
    listed = queue.record(case, GROUP, _sized(*files))["items"]
    if stop == "copying":
        _keep(case, listed[0], a)
        _over_v1(client, case, listed[0])
        folder = queue._root(create=True) / listed[1]["entry_id"]
        folder.mkdir()
        (folder / "0.part").write_bytes(b[:9])  # b's copy was half written
    elif stop != "listed":
        for entry, (_name, data) in zip(listed, files):
            _keep(case, entry, data)
        _over_v1(client, case, listed[0])
    if stop in ("previewed", "committing", "committed"):
        answer = client.post(f"/api/v1/cases/{case}/imports/selections/{listed[1]['entry_id']}/preview")
        assert answer.status_code == 200, answer.text
        value = answer.json()
        request = {"mode": value["mode"], "mapping": {**value["mapping"], "self_account": "本方账号"}, "self_accounts": [], "material_group_id": GROUP}
        if stop == "committing":
            with monkeypatch.context() as patch:
                patch.setattr(imports.threading, "Thread", lambda **kwargs: SimpleNamespace(start=lambda: None, join=lambda timeout=None: None, is_alive=lambda: False))
                assert client.post(f"/api/v1/cases/{case}/imports/{value['import_id']}/commit", json=request).status_code == 200
            db.x("update import_sessions set owner_token='previous-process' where import_id=?", [value["import_id"]])
        elif stop == "committed":
            assert client.post(f"/api/v1/cases/{case}/imports/{value['import_id']}/commit", json=request).status_code == 200
            assert poll(case, value["import_id"])["stage"] == "done"

    # The process ends here and is started again.
    imports.recover_interrupted()
    queue.sweep()
    assert not list(queue._root().glob("*/*.part"))
    _go_on(client, case, files)

    assert queue.pending(case)["items"] == []
    queue.sweep()
    assert not any(queue._root().iterdir()), "no copy outlives its import"
    assert _flows(case) == _flows(once)
    assert _materials(case) == _materials(once)
    dup = lambda cid: [row["n"] for row in db.q_raw(
        "select cast(json_extract(result_json,'$.rows_dup') as integer) n from import_sessions where case_id=? and stage='done' order by created_at", [int(cid)])]
    assert dup(case) == dup(once) == [0, 1, 2]


def test_a_file_the_user_stopped_keeps_its_line_but_not_its_copy(client, case):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    _keep(case, listed[0], a)
    answer = client.delete(f"/api/v1/cases/{case}/imports/selections/{listed[0]['entry_id']}/files")
    assert answer.status_code == 200, answer.text
    assert [(item["name"], item["state"], item["staged"]) for item in answer.json()["items"]] == [("a.csv", "missing", False)]
    assert not (queue._root() / listed[0]["entry_id"]).exists()
