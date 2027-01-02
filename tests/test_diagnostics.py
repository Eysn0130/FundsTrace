"""Value-free diagnostics: class and code locations only, never messages or values."""
import asyncio
import io
import json
import shutil
import os
from pathlib import Path
import subprocess
import sys

from fastapi import UploadFile
import openpyxl
import pytest

from app import db, diagnostics, duckdb_engine, xlsx_cells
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


def test_an_unexplained_xlsx_read_failure_keeps_its_hidden_cause(database, make_case, monkeypatch):
    cid = make_case()
    book = openpyxl.Workbook()
    book.active.append(["交易时间", "交易金额"])
    raw = io.BytesIO()
    book.save(raw)

    def broken(*args, **kwargs):
        raise RuntimeError(SECRET)

    # The reader wraps any workbook failure as an unreadable file (from None).
    monkeypatch.setattr(xlsx_cells, "load", broken)
    with pytest.raises(imports.ServiceError) as failure:
        asyncio.run(imports.upload(str(cid), UploadFile(filename="synthetic.xlsx", file=io.BytesIO(raw.getvalue()))))
    assert (failure.value.code, failure.value.failure_kind) == ("invalid_table_file", "unknown")
    [entry] = [item for item in records() if item["event"] == "import_read_failed"]
    assert (entry["error"], entry["code"]) == ("app.table_import.TableImportError", "invalid_table_file")
    assert entry["causes"][0]["error"] == "RuntimeError" and SECRET not in written()


def test_a_known_format_error_is_not_recorded(database, make_case):
    cid = make_case()
    with pytest.raises(imports.ServiceError) as failure:
        asyncio.run(imports.upload(str(cid), UploadFile(filename="synthetic.xlsx", file=io.BytesIO(b"not a workbook"))))
    assert failure.value.failure_kind == "file"
    assert not [item for item in records() if item["event"] == "import_read_failed"]


def deep(depth):
    if depth:
        deep(depth - 1)
    raise ValueError(SECRET)


def test_a_failure_for_want_of_memory_keeps_the_budget_and_nothing_else_of_the_message(database):
    engine = duckdb_engine.connect(config={"memory_limit": "20MB", "temp_directory": ""})
    with pytest.raises(db.duckdb.OutOfMemoryException) as failed:
        engine.execute(f"create table t as select range||'{SECRET}' v from range(9000000)")
    diagnostics.record("import_failed", error=failed.value)
    try:
        raise RuntimeError(SECRET) from failed.value
    except RuntimeError as error:
        diagnostics.record("import_failed", error=error)
    direct, wrapped = records()
    for memory in (direct["memory"], wrapped["causes"][0]["memory"]):
        assert memory["limit"] == "19.0 MiB" and memory["used"].endswith(" MiB") and set(memory) <= {"used", "limit", "available"}
    assert SECRET not in written()
    diagnostics.record("import_failed", error=db.duckdb.OutOfMemoryException(f"of another kind {SECRET}"))
    assert "memory" not in records()[-1] and SECRET not in written()


def test_a_long_trace_keeps_where_the_application_called_in_and_where_it_failed(database):
    try:
        deep(30)
    except ValueError as error:
        diagnostics.record("synthetic", error=error)
    [entry] = records()
    frames = entry["frames"]
    # The test frame plus 31 calls of deep: 32 frames, 16 kept.
    assert len(frames) == 16 and entry["frames_omitted"] == 32 - 16
    assert frames[0]["function"] == "test_a_long_trace_keeps_where_the_application_called_in_and_where_it_failed"
    assert all(frame["function"] == "deep" for frame in frames[1:])


def test_only_route_templates_under_the_api_are_kept(database):
    diagnostics.record("synthetic", route="/Users/synthetic-case/data.csv")
    diagnostics.record("synthetic", route="/api/v1/cases/{case_id}")
    assert [entry.get("route") for entry in records()] == [None, "/api/v1/cases/{case_id}"]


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


def test_an_unexpected_api_error_names_its_import_session(client, make_case, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(imports, "intake", broken)
    cid, import_id = make_case(), "ab" * 16
    assert client.get(f"/api/v1/cases/{cid}/imports/{import_id}/intake").status_code == 500
    [entry] = [item for item in records() if item["event"] == "api_failed"]
    assert (entry["import_id"], entry["route"]) == (import_id, "/api/v1/cases/{case_id}/imports/{import_id}/intake")


def test_an_interrupted_import_is_recorded_with_its_stage_at_startup_recovery(database, make_case):
    cid = make_case()
    preview = upload(cid)
    database.x("update import_sessions set stage='parsing',owner_token='synthetic-other-owner' where import_id=?",
               [preview["import_id"]])
    assert imports.recover_interrupted()["recovered"] == 1
    assert [(item["event"], item["import_id"], item["stage"]) for item in records() if item["event"] != "import_rows_read"] == [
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


def test_an_import_still_fails_cleanly_when_the_record_cannot_be_written(database, make_case, monkeypatch):
    cid = make_case()
    preview = upload(cid)
    shutil.rmtree(diagnostics.path().parent)  # The preview left its counts there.
    diagnostics.path().parent.write_text("a plain file where the directory belongs")

    def fail(*args, **kwargs):
        raise ValueError(SECRET)

    monkeypatch.setattr(imports.importer, "commit_rows", fail)
    imports.commit(str(cid), preview["import_id"], body(preview))
    result = poll(cid, preview["import_id"])
    assert (result["stage"], result["error_code"]) == ("error", "import_failed")


def test_the_desktop_backend_records_an_unexpected_stop_without_its_bootstrap(tmp_path):
    root = Path(__file__).resolve().parents[1]
    data, token = tmp_path / "数据 目录", "c" * 64
    data.mkdir()
    # A book binding marker without its owner profile stops startup after the
    # database module (and so the data directory) is loaded.
    (data / "book-bound").write_text("synthetic")
    env = dict(os.environ, FUND_DATA_DIR=str(tmp_path / "must-not-be-used"), PYTHONUTF8="1",
               PYTHONDONTWRITEBYTECODE="1")
    env.pop("FUNDS_TRACE_LICENSE_SECRET", None)
    env["FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE"] = str(tmp_path / "absent-public-key.pem")
    bootstrap = json.dumps({"protocol": 1, "token": token, "dataDir": str(data), "synthetic": False}, ensure_ascii=False)
    child = subprocess.run([sys.executable, str(root / "desktop_backend.py")], cwd=tmp_path, env=env,
                           input=bootstrap + "\n", capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert child.returncode == 1 and token not in child.stderr
    log = data / "logs" / "diagnostics.jsonl"
    [entry] = [json.loads(line) for line in log.read_text(encoding="ascii").splitlines()]
    assert entry["event"] == "backend_stopped" and entry["error"] == "KeyError"
    assert token not in log.read_text(encoding="ascii") and "数据" not in log.read_text(encoding="ascii")
