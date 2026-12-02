"""Value-free diagnostics: class and code locations only, never messages or values."""
import json

import pytest

from app import diagnostics
from app.services import imports
from test_import_tasks import body, poll, upload

SECRET = "SYN-SECRET-6217"


def records():
    target = diagnostics.path()
    return [json.loads(line) for line in target.read_text(encoding="ascii").splitlines()] if target.exists() else []


def written():
    target = diagnostics.path()
    return target.read_text(encoding="ascii") if target.exists() else ""


def raise_value_error():
    raise ValueError(f"synthetic failure carrying {SECRET}")


def test_a_record_keeps_the_class_and_code_locations_but_no_message_or_free_field(database):
    try:
        try:
            raise_value_error()
        except ValueError:
            raise imports.ServiceError(400, "invalid_import_file", f"wrapped {SECRET}") from None
    except imports.ServiceError as error:
        diagnostics.record("synthetic", error=error, import_id="0" * 32, code="import_failed",
                           note=f"free text {SECRET}", route="/Users/synthetic case/data file.csv",
                           stage="Parsing With Spaces")
    [entry] = records()
    assert (entry["event"], entry["import_id"], entry["code"]) == ("synthetic", "0" * 32, "import_failed")
    assert (entry["error"], entry["error_code"]) == ("app.services.cases.ServiceError", "invalid_import_file")
    assert {"note", "route", "stage"}.isdisjoint(entry)
    assert entry["frames"][-1] == {"module": "test_diagnostics", "function": entry["frames"][-1]["function"],
                                   "line": entry["frames"][-1]["line"]}
    # The suppressed context still names the reader's own failure.
    [cause] = entry["causes"]
    assert cause["error"] == "ValueError" and cause["frames"][-1]["function"] == "raise_value_error"
    assert SECRET not in written() and "Users" not in written()


def test_an_import_failure_is_recorded_without_its_values(database, make_case, monkeypatch):
    cid = make_case()
    preview = upload(cid)

    def fail(*args, **kwargs):
        raise ValueError(f"synthetic failure carrying {SECRET}")

    monkeypatch.setattr(imports.importer, "commit_rows", fail)
    imports.commit(str(cid), preview["import_id"], body(preview))
    assert poll(cid, preview["import_id"])["stage"] == "error"
    [entry] = [item for item in records() if item["event"] == "import_failed"]
    assert (entry["import_id"], entry["code"], entry["error"]) == (preview["import_id"], "import_failed", "ValueError")
    assert any(frame["module"] == "app.services.imports" and frame["function"] == "_run" for frame in entry["frames"])
    assert SECRET not in written()


def test_a_reader_defect_is_recorded_before_it_becomes_an_unreadable_file(database, make_case, monkeypatch):
    cid = make_case()

    def broken(*args, **kwargs):
        raise KeyError(SECRET)

    monkeypatch.setattr(imports.table_import, "parse", broken)
    with pytest.raises(imports.ServiceError):
        upload(cid)
    [entry] = [item for item in records() if item["event"] == "import_read_failed"]
    assert entry["error"] == "KeyError" and SECRET not in written()


def test_an_unexpected_api_error_is_recorded_with_its_route(client, make_case, monkeypatch):
    from app.services import cases

    def broken(*args, **kwargs):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(cases, "stats", broken)
    cid = make_case()
    response = client.get(f"/api/v1/cases/{cid}/stats")
    assert response.status_code == 500
    [entry] = [item for item in records() if item["event"] == "api_failed"]
    assert (entry["method"], entry["route"], entry["error"]) == ("GET", "/api/v1/cases/{case_id}/stats", "RuntimeError")
    assert SECRET not in written() and "case_id" not in entry


def test_an_interrupted_import_is_recorded_with_its_stage_at_startup_recovery(database, make_case):
    cid = make_case()
    preview = upload(cid)
    database.x("update import_sessions set stage='parsing',owner_token='synthetic-other-owner' where import_id=?",
               [preview["import_id"]])
    assert imports.recover_interrupted()["recovered"] == 1
    assert [(item["event"], item["import_id"], item["stage"]) for item in records()] == [
        ("import_interrupted", preview["import_id"], "parsing")]


def test_a_startup_recovery_failure_is_recorded_and_still_fails(database, monkeypatch):
    import asyncio
    from app import main

    def broken():
        raise RuntimeError(SECRET)

    monkeypatch.setattr(main.import_service, "recover_interrupted", broken)

    async def start():
        async with main.application_lifespan(main.app):
            pass

    with pytest.raises(RuntimeError):
        asyncio.run(start())
    [entry] = [item for item in records() if item["event"] == "startup_failed"]
    assert entry["error"] == "RuntimeError" and SECRET not in written()


def test_the_file_rotates_and_a_failed_write_changes_nothing(database, monkeypatch):
    monkeypatch.setattr(diagnostics, "_LIMIT_BYTES", 400)
    for _ in range(20):
        diagnostics.record("synthetic", code="rotation_check")
    assert diagnostics.path().with_name("diagnostics.jsonl.1").exists() and diagnostics.path().stat().st_size <= 400
    for target in (diagnostics.path(), diagnostics.path().with_name("diagnostics.jsonl.1")):
        target.unlink()
    diagnostics.path().parent.rmdir()
    diagnostics.path().parent.write_text("a plain file where the directory belongs")
    diagnostics.record("synthetic", code="blocked_write")
    assert diagnostics.path().parent.is_file()
