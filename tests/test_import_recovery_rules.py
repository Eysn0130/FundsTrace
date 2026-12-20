"""Changes to the final preview, including effects outside the visible money columns."""
import asyncio
import io
import json
import threading

import pytest
from fastapi import UploadFile

from app import db, table_amount_sign
from app.api.models import CommitRequest
from app.services import imports
from app.services.decisions import import_queue
from test_amount_sign_preview_history import _preview_as
from test_automatic_table_import import preview
from test_feedback_import_api import transaction
from test_folder_evidence import complete, table
from test_import_auto_resume import idle_thread, tamper_identity
from test_import_balance_rule import OPEN_BALANCE, OPEN_DIRECTION, ledger
from test_import_column_decision import finished
from test_mirror_second_review import state
from test_signed_amount_direction import _observations, _records


def _pair(status):
    return table("transaction", [
        transaction(交易账号="000007101", 交易卡号="000009111", 交易对手账卡号="000008999", 收付标志="入",
                    交易时间="2037-02-01 10:00:00", 交易金额="1.00", 交易余额="78.74", 交易流水号="SYN-OTH-200",
                    交易是否成功="成功", 备注=""),
        transaction(交易账号="000007101", 交易卡号="000009111", 交易对手账卡号="000009112", 收付标志="出",
                    交易时间="2037-02-01 11:12:13", 交易金额="18.73", 交易余额="60.01", 交易流水号="SYN-REF-729",
                    交易是否成功=status, 备注=""),
        transaction(交易账号="000007102", 交易卡号="000009112", 交易对手账卡号="000009111", 收付标志="入",
                    交易时间="2037-02-01 11:12:13", 交易金额="18.73", 交易余额="35.80", 交易流水号="SYN-REF-729",
                    交易是否成功="成功", 备注="")])


@pytest.mark.parametrize("version", [3, 4, 5])
@pytest.mark.parametrize("status", ["成功", "待处理"])
def test_reported_status_can_change_the_mirror_even_with_identical_postings(
        client, make_case, monkeypatch, version, status):
    cid = make_case()
    view = _preview_as(client, cid, _pair(status), version, monkeypatch)
    job = complete(client, cid, view, ready=True)
    if status == "成功":
        assert job["stage"] == "done" and state(client, cid) == (2, "19.73", 0)
    else:
        assert job["stage"] == "error" and job["error_code"] == table_amount_sign.REPREVIEW
        assert not _observations(client, cid)
        current = preview(client, cid, _pair(status))
        assert complete(client, cid, current, ready=True)["stage"] == "done"
        assert state(client, cid) == (3, "38.46", 1)
        details = _records(client, cid, current)[3]["details"]
        assert details["reported_status"] == json.loads(details["source_ledger_evidence"])["reported_status"] == "unknown"


@pytest.mark.parametrize("heading,field", [(OPEN_BALANCE, "balance"), (OPEN_DIRECTION, "direction")])
def test_restart_uses_the_complete_current_preview_and_keeps_its_probe_private(
        client, make_case, monkeypatch, heading, field):
    cid = make_case()
    raw = ledger(heading)
    # Freeze the upload before the subsequent column rule, as an older reader did.
    old = asyncio.run(imports.upload(str(cid), UploadFile(filename="earlier.csv", file=io.BytesIO(raw))))
    assert old["automatic"] and field not in old["mapping"]
    iid = old["import_id"]
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", idle_thread)
        request = CommitRequest(mode=old["mode"], mapping=old["mapping"],
                                ready_revision=old["ready_evidence"]["revision"])
        assert imports.commit(str(cid), iid, request)["started"]
    db.x("update import_sessions set owner_token='previous-process' where import_id=?", [iid])
    tamper_identity(db, iid)
    started, release = threading.Event(), threading.Event()
    probe = []
    apply = import_queue.apply_rules

    def pause(case, fresh, view):
        result = apply(case, fresh, view)
        probe.append(result)
        started.set()
        assert release.wait(20)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(import_queue, "apply_rules", pause)
        assert imports.recover_interrupted()["resumed"] == 1
        try:
            assert started.wait(10)
            assert probe[0]["automatic"] and field in probe[0]["mapping"]
            key = probe[0]["import_id"]
            path = f"/api/v1/cases/{cid}/imports"
            assert client.get(f"{path}/{key}").status_code == 404
            assert [r["import_id"] for r in client.get(path).json()["items"]] == [iid]
        finally:
            release.set()
        job = finished(client, cid, iid)
    assert (job["stage"], job["error_code"]) == ("error", "import_interrupted")
    for name in ("flows", "batches", "flow_sources", "import_sources", "import_column_decisions", "model_attempts"):
        assert not db.q_raw(f"select 1 from {name} where case_id=?", [cid])
    assert not db.q_raw("select 1 from import_sessions where import_id=?", [key])
    current = preview(client, cid, raw)
    assert current["mapping"] == probe[0]["mapping"]
    assert complete(client, cid, current, ready=True)["result"]["ok"] == 24
