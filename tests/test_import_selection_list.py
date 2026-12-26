"""A selection of several files is kept as a list from the moment it is chosen.

Before, the list lived only in the page: a stop after the first file lost the
rest without a trace. Synthetic rows only.
"""
import pytest

from app import db
from app.services import import_intake_queue as queue, imports
from app.services.cases import ServiceError
import asyncio
import hashlib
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
    assert (early.status_code, early.json()["error"]["code"]) == (409, "import_intake_held")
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


def test_what_the_user_stopped_keeps_its_line_but_is_not_kept_a_copy_of_again(client, case):
    a, b = _csv("A", "1.00"), _csv("B", "2.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a), ("b.csv", b)))["items"]
    _keep(case, listed[0], a)
    answer = client.post(f"/api/v1/cases/{case}/imports/selections/forget",
                         json={"entry_ids": [entry["entry_id"] for entry in listed], "stopped": True})
    assert answer.status_code == 200, answer.text
    assert [(item["name"], item["state"], item["staged"]) for item in queue.pending(case)["items"]] == [
        ("a.csv", "missing", False), ("b.csv", "missing", False)]
    assert not (queue._root() / listed[0]["entry_id"]).exists()
    # A copy that was still on its way when the user stopped is refused: chosen again, the file is read directly.
    with pytest.raises(ServiceError) as refused:
        _keep(case, listed[1], b)
    assert refused.value.code == "import_staging_unavailable"
    assert not queue.pending(case)["items"][1]["staged"] and not any(queue._root().iterdir())


def test_a_file_chosen_again_with_other_bytes_of_the_same_size_is_imported_as_chosen_last(client, case):
    first, last = _csv("A", "1.00"), _csv("A", "9.00")
    assert len(first) == len(last)
    listed = queue.record(case, GROUP, _sized(("a.csv", first)))["items"]
    _keep(case, listed[0], first)
    _keep(case, listed[0], last)
    _over_v1(client, case, listed[0])
    assert {row["amount"].rstrip("0").rstrip(".") for row in _flows(case)} == {"9"}


def test_of_two_copies_of_one_file_arriving_together_the_one_asked_in_last_is_kept_whole(case):
    data = _csv("A", "1.00") * 4000
    other = bytes(reversed(data))
    listed = queue.record(case, GROUP, _sized(("a.csv", data)))["items"]

    async def both():
        return await asyncio.gather(queue.store(case, listed[0]["entry_id"], 0, _blocks(data, 4096)),
                                    queue.store(case, listed[0]["entry_id"], 0, _blocks(other, 4096)), return_exceptions=True)
    outcomes = asyncio.run(both())
    refused = [outcome for outcome in outcomes if isinstance(outcome, ServiceError)]
    assert len(refused) == 1 and refused[0].code == "import_staging_unavailable"
    kept = (queue._root() / listed[0]["entry_id"] / "0").read_bytes()
    assert kept == (other if outcomes[0] is refused[0] else data)
    [row] = db.q_raw("select sha256,stored from import_intake_files where entry_id=?", [listed[0]["entry_id"]])
    assert row["stored"] and row["sha256"] == hashlib.sha256(kept).hexdigest()
    assert [item.name for item in queue._root().iterdir()] == [listed[0]["entry_id"]], "no temporary file is left"


def _slow(data, gate):
    async def blocks():
        yield data[:5]
        await gate.wait()
        yield data[5:]
    return blocks()


@pytest.mark.parametrize("meanwhile", ["given up", "chosen again"])
def test_bytes_still_on_their_way_do_not_come_back_once_their_file_was_given_up_or_chosen_again(client, case, meanwhile):
    first, last = _csv("A", "1.00"), _csv("A", "9.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", first)))["items"]
    entry = listed[0]["entry_id"]

    async def run():
        gate = asyncio.Event()
        older = asyncio.create_task(queue.store(case, entry, 0, _slow(first, gate)))
        await asyncio.sleep(0.05)
        if meanwhile == "given up":
            queue.forget(case, [entry], False)
        else:
            await queue.store(case, entry, 0, _blocks(last))
        gate.set()
        return (await asyncio.gather(older, return_exceptions=True))[0]
    late = asyncio.run(run())
    assert isinstance(late, ServiceError) and late.code == "import_staging_unavailable"
    if meanwhile == "given up":
        assert not queue.pending(case)["items"][0]["staged"] and not any(queue._root().iterdir())
    else:
        _over_v1(client, case, listed[0])
        assert {row["amount"].rstrip("0").rstrip(".") for row in _flows(case)} == {"9"}


def test_a_copy_that_is_not_the_bytes_recorded_is_not_previewed_from(client, case):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    _keep(case, listed[0], a)
    (queue._root() / listed[0]["entry_id"] / "0").write_bytes(_csv("A", "9.00"))
    answer = client.post(f"/api/v1/cases/{case}/imports/selections/{listed[0]['entry_id']}/preview")
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "import_intake_not_staged")
    assert _flows(case) == [] and not (queue._root() / listed[0]["entry_id"]).exists()


def test_a_copy_is_given_up_as_soon_as_its_commit_began(client, case):
    a, b = _csv("A", "1.00"), _csv("B", "2.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a), ("b.csv", b)))["items"]
    for entry, data in zip(listed, (a, b)):
        _keep(case, entry, data)
    _over_v1(client, case, listed[0])
    assert [item.name for item in queue._root().iterdir()] == [listed[1]["entry_id"]]


def test_files_of_a_case_keep_their_order_across_selections(client, case):
    a, b = _csv("A", "1.00"), _csv("B", "2.00")
    [first] = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    [second] = queue.record(case, "0" * 31 + "2", _sized(("b.csv", b)))["items"]
    _keep(case, second, b)
    # a has to be chosen again: b is not gone on with past it.
    held = client.post(f"/api/v1/cases/{case}/imports/selections/{second['entry_id']}/preview")
    assert (held.status_code, held.json()["error"]["code"]) == (409, "import_intake_held")
    _keep(case, first, a)
    still = client.post(f"/api/v1/cases/{case}/imports/selections/{second['entry_id']}/preview")
    assert (still.status_code, still.json()["error"]["code"]) == (409, "import_intake_held")
    _over_v1(client, case, first)
    _over_v1(client, case, second)
    assert queue.pending(case)["items"] == []


def test_a_copy_whose_preview_a_process_did_not_survive_is_not_tried_by_itself_again(client, case, monkeypatch):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    _keep(case, listed[0], a)
    queue.claim(case, listed[0]["entry_id"])  # the process ends inside the reading
    queue.sweep(startup=True)
    assert [(item["state"], item["staged"]) for item in queue.pending(case)["items"]] == [("missing", False)]
    assert not any(queue._root().iterdir())


def test_a_reading_that_fails_gives_the_copy_up_and_one_that_is_busy_keeps_it(client, case, monkeypatch):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    _keep(case, listed[0], a)
    url = f"/api/v1/cases/{case}/imports/selections/{listed[0]['entry_id']}/preview"
    real = imports.upload

    async def busy(*args, **kwargs):
        raise ServiceError(409, "preview_busy", "合成占用")
    monkeypatch.setattr(imports, "upload", busy)
    assert client.post(url).json()["error"]["code"] == "preview_busy"
    assert queue.pending(case)["items"][0]["staged"] and not (queue._root() / listed[0]["entry_id"] / "claimed").exists()

    async def broken(*args, **kwargs):
        raise RuntimeError("synthetic")
    monkeypatch.setattr(imports, "upload", broken)
    assert client.post(url).status_code == 500
    monkeypatch.setattr(imports, "upload", real)
    assert not queue.pending(case)["items"][0]["staged"]
    assert client.post(url).json()["error"]["code"] == "import_intake_not_staged"


def test_clearing_copies_never_fails_over_one_it_cannot_remove(case, monkeypatch):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    _keep(case, listed[0], a)
    stray = queue._root() / "incoming-stray"
    stray.write_bytes(b"x")
    monkeypatch.setattr(type(stray), "unlink", lambda self, missing_ok=False: (_ for _ in ()).throw(PermissionError("in use")))
    queue.sweep(startup=True)
    assert queue.pending(case)["items"][0]["staged"]


def test_only_what_an_ended_process_left_is_marked_as_interrupted(case):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    assert [item["interrupted"] for item in queue.pending(case)["items"]] == [False]
    queue._listed_here.discard(listed[0]["entry_id"])  # as after a restart
    assert [item["interrupted"] for item in queue.pending(case)["items"]] == [True]


def test_a_copy_given_up_without_a_stop_may_be_kept_again_and_another_case_cannot_give_it_up(client, case, make_case):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    _keep(case, listed[0], a)
    other = str(make_case("Synthetic other"))
    assert client.post(f"/api/v1/cases/{other}/imports/selections/forget", json={"entry_ids": [listed[0]["entry_id"]]}).status_code == 200
    assert queue.pending(case)["items"][0]["staged"]
    assert client.post(f"/api/v1/cases/{case}/imports/selections/forget", json={"entry_ids": [listed[0]["entry_id"]]}).status_code == 200
    assert not queue.pending(case)["items"][0]["staged"] and not any(queue._root().iterdir())
    _keep(case, listed[0], a)
    assert queue.pending(case)["items"][0]["staged"]


def test_an_older_copy_is_gone_once_other_bytes_are_asked_in_or_the_file_was_read_directly(client, case, monkeypatch):
    first, last = _csv("A", "1.00"), _csv("A", "9.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", first)))["items"]
    entry = listed[0]["entry_id"]
    _keep(case, listed[0], first)
    # The bytes chosen again find no room: the older copy does not stand in for them.
    with monkeypatch.context() as short:  # undoing everything would take the test's database away too
        short.setattr(queue, "STAGED_LIMIT", 1)
        with pytest.raises(ServiceError) as refused:
            _keep(case, listed[0], last)
    assert refused.value.code == "import_staging_unavailable"
    assert not queue.pending(case)["items"][0]["staged"] and not (queue._root() / entry / "0").exists()
    # Kept again, then read directly by the page: what the page read is what the entry stands for.
    _keep(case, listed[0], first)
    value = upload(case, "a.csv", last)
    answer = client.post(f"/api/v1/cases/{case}/imports/selections/{entry}/sessions", json={"import_ids": [value["import_id"]], "automatic": True})
    assert answer.status_code == 200, answer.text
    assert not queue.pending(case)["items"][0]["staged"] and not (queue._root() / entry).exists()


def test_a_copy_being_read_for_one_window_is_not_read_for_another(client, case):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    _keep(case, listed[0], a)
    queue.claim(case, listed[0]["entry_id"])
    answer = client.post(f"/api/v1/cases/{case}/imports/selections/{listed[0]['entry_id']}/preview")
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "import_intake_wait")
    queue.unclaim(listed[0]["entry_id"])
    assert client.post(f"/api/v1/cases/{case}/imports/selections/{listed[0]['entry_id']}/preview").status_code == 200


def test_a_file_that_is_no_statement_is_marked_so_until_it_is_chosen_again(client, case):
    bad, good = b"garbage\x00\x01\x02 not a table\n", _csv("B", "2.00")
    listed = queue.record(case, GROUP, _sized(("bad.csv", bad), ("b.csv", good)))["items"]
    # Read from its kept copy and refused by the reader.
    _keep(case, listed[0], bad)
    answer = client.post(f"/api/v1/cases/{case}/imports/selections/{listed[0]['entry_id']}/preview")
    assert answer.status_code == 400, answer.text
    # Read straight from the window and refused there: the window says so.
    answer = client.post(f"/api/v1/cases/{case}/imports/selections/forget",
                         json={"entry_ids": [listed[1]["entry_id"]], "stopped": False, "unreadable": True})
    assert answer.status_code == 200, answer.text
    assert [(item["name"], item["state"], item["unreadable"], item["staged"]) for item in queue.pending(case)["items"]] == [
        ("bad.csv", "missing", True, False), ("b.csv", "missing", True, False)]
    # Chosen again, the line is read afresh and may keep a copy again.
    client.post(f"/api/v1/cases/{case}/imports/selections/forget", json={"entry_ids": [listed[1]["entry_id"]], "stopped": False})
    _keep(case, listed[1], good)
    assert [(item["name"], item["unreadable"], item["staged"]) for item in queue.pending(case)["items"]] == [
        ("bad.csv", True, False), ("b.csv", False, True)]


def test_an_import_already_committed_from_is_never_marked_unreadable(client, case):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    _keep(case, listed[0], a)
    _over_v1(client, case, listed[0])
    client.post(f"/api/v1/cases/{case}/imports/selections/forget",
                json={"entry_ids": [listed[0]["entry_id"]], "stopped": False, "unreadable": True})
    assert queue.pending(case)["items"] == []
    assert db.q_raw("select state from import_intake_entries where entry_id=?", [listed[0]["entry_id"]])[0]["state"] == "listed"


@pytest.mark.parametrize("kind", ["damaged", "unnamed_400", "program"])
def test_only_a_file_the_reader_refused_is_marked_unreadable(client, case, monkeypatch, kind):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    _keep(case, listed[0], a)
    if kind == "damaged":
        # A copy damaged where it was kept was never read: the import is still unfinished.
        kept = next(path for path in (queue._root() / listed[0]["entry_id"]).iterdir() if path.is_file())
        kept.write_bytes(b"x" * len(a))
        expected = 409
    else:
        # A 400 that does not name the file as the cause, and a failure of the program, are not the reader's refusal.
        from app.api import v1
        failure = ServiceError(400, "invalid_import_file", "合成失败") if kind == "unnamed_400" else RuntimeError("synthetic")

        async def fail(*_args, **_kwargs):
            raise failure
        monkeypatch.setattr(v1, "upload", fail)
        expected = 400 if kind == "unnamed_400" else 500
    answer = client.post(f"/api/v1/cases/{case}/imports/selections/{listed[0]['entry_id']}/preview")
    assert answer.status_code == expected, answer.text
    assert [(item["name"], item["unreadable"], item["staged"]) for item in queue.pending(case)["items"]] == [("a.csv", False, False)]


def test_a_refused_file_read_into_a_preview_after_all_is_unreadable_no_more(client, case):
    a = _csv("A", "1.00")
    listed = queue.record(case, GROUP, _sized(("a.csv", a)))["items"]
    queue.forget(case, [listed[0]["entry_id"]], False, True)
    assert queue.pending(case)["items"][0]["unreadable"]
    made = client.post(f"/api/v1/cases/{case}/imports/preview", files={"file": ("a.csv", a, "text/csv")})
    assert made.status_code == 200, made.text
    queue.bind(case, listed[0]["entry_id"], [made.json()["import_id"]], False, read_directly=True)
    assert not queue.pending(case)["items"][0]["unreadable"]
