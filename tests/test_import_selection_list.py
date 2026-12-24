"""A selection of several files is kept as a list from the moment it is chosen.

Before, the list lived only in the page: a stop after the first file lost the
rest without a trace. Synthetic rows only.
"""
import pytest

from app import db
from app.services import import_intake_queue as queue, imports
from app.services.cases import ServiceError
import asyncio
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
