"""A re-read can restore the same source, batch, bytes and column revision.
Only a new review of that registration may replace it after the revert.
"""
from decimal import Decimal
import json

import pytest

from app.services import imports, upgrade_reread
from app.services.decisions import import_queue
from test_automatic_table_import import preview
from test_decisions_import_queue import COMPLETE, models, staged  # noqa: F401
from test_folder_evidence import complete
from test_import_auto_resume import frozen, idle_thread, tamper_identity
from test_import_column_apply import active_sources, finished
from test_import_column_decision import repreview
from test_import_open_fields import _ledger
from test_import_replacement_grants import assert_registration, endpoint, manual
from test_upgrade_reread import counted, revert_current, status, upgrade_amounts


def submit(client, case, view, *, explicit=True):
    body = {"mode": view["mode"], "mapping": view["mapping"]}
    if explicit:
        body["ready_revision"] = view["ready_evidence"]["revision"]
    return client.post(endpoint(case, view) + "/commit", json=body)


def original_and_copy(client, case):
    old = preview(client, case, COMPLETE)
    result = complete(client, case, old, ready=True)["result"]
    return old, result, manual(client, case, old)


def changed(response):
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "reread_source_changed"


def replace_and_revert(client, case, monkeypatch):
    with monkeypatch.context() as patch:
        upgrade_amounts(patch, {("amount", Decimal("22.50")): Decimal("25.00")})
        assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
        assert counted(client, case) == (2, "125.25")
        assert revert_current(client, case).status_code == 200
    assert counted(client, case) == (2, "122.75")


def test_unsubmitted_copy_does_not_follow_a_reverted_original(client, database, make_case, monkeypatch):
    case = make_case()
    old, result, copy = original_and_copy(client, case)
    replace_and_revert(client, case, monkeypatch)
    # No read or attempted commit of this preview while the original was gone.
    changed(staged(client, case, copy))
    changed(repreview(client, case, copy))
    changed(submit(client, case, copy))
    changed(submit(client, case, copy, explicit=False))
    assert_registration(client, database, case, old, result)
    fresh = manual(client, case, old)
    assert fresh["import_id"] != copy["import_id"] and not fresh["automatic"]
    assert fresh["ready_evidence"]["revision"] != copy["ready_evidence"]["revision"]
    assert staged(client, case, fresh).status_code == 200
    assert_registration(client, database, case, old, result)
    assert complete(client, case, fresh, ready=True)["stage"] == "done"
    assert not submit(client, case, fresh).json()["started"]
    assert active_sources(case) == [fresh["import_id"]]


@pytest.mark.parametrize("rollback", [False, True])
def test_unchanged_or_rolled_back_reread_keeps_copy(client, database, make_case, monkeypatch, rollback):
    case = make_case()
    old, result, copy = original_and_copy(client, case)
    with monkeypatch.context() as patch:
        upgrade_amounts(patch, {("amount", Decimal("22.50")): Decimal("25.00")} if rollback else {})
        if rollback:
            def fail(*args):
                raise RuntimeError("synthetic failure after the re-read writes")
            patch.setattr(upgrade_reread, "_write_mapping", fail)
        upgrade_reread.run_pending()
        assert status(client, case)["state"] == ("failed" if rollback else "none")
    assert_registration(client, database, case, old, result)
    assert staged(client, case, copy).status_code == 200
    assert complete(client, case, copy, ready=True)["stage"] == "done"
    assert active_sources(case) == [copy["import_id"]]


def stop_at_acceptance(client, database, case, view, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", idle_thread)
        assert submit(client, case, view).raise_for_status().json()["started"]
    iid = view["import_id"]
    tamper_identity(database, iid)
    database.x("update import_sessions set owner_token='previous-process' where import_id=?", [iid])


def test_pre_instance_frozen_request_and_later_independent_recovery(client, database, make_case, monkeypatch):
    case = make_case()
    old, result, copy = original_and_copy(client, case)
    iid = copy["import_id"]
    # Save a real acceptance with this preview's identity. P5 won't run
    # during an active commit, so keep the acceptance out of its way.
    stop_at_acceptance(client, database, case, copy, monkeypatch)
    previous = frozen(database, iid)
    previous[imports._REPLACEMENT_BINDING].pop("instance")
    database.x("update import_sessions set stage='error' where import_id=?", [iid])
    replace_and_revert(client, case, monkeypatch)
    # Historical P5 left a reverted successor receipt but no instance on O.
    prior = frozen(database, old["import_id"])
    prior.pop(imports._REPLACED_BY, None)
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(prior), old["import_id"]])
    # The old client accepted the stale copy *after* the revert.
    previous[imports._COMMITTED_AT_KEY] = imports._now().isoformat()
    database.x("update import_sessions set stage='parsing',request_json=? where import_id=?", [json.dumps(previous), iid])
    assert imports.recover_interrupted() == {"recovered": 1, "resumed": 0}
    job = finished(client, case, iid)
    assert (job["stage"], job["error_code"], job["result"]) == ("error", "reread_source_changed", None)
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
    assert_registration(client, database, case, old, result)

    fresh = manual(client, case, old)
    stop_at_acceptance(client, database, case, fresh, monkeypatch)
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 1}
    imports.wait_resumed(15)
    job = finished(client, case, fresh["import_id"])
    assert job["stage"] == "done" and job["resumed_after_restart"]
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
    assert_registration(client, database, case, fresh, job["result"])
    assert not submit(client, case, fresh).json()["started"]


def test_only_the_winning_replacement_can_write(client, database, make_case, monkeypatch):
    case = make_case()
    old, result, copy = original_and_copy(client, case)
    other = manual(client, case, old)
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", idle_thread)
        assert submit(client, case, copy).json()["started"]
    assert_registration(client, database, case, old, result)
    winner = complete(client, case, other, ready=True)
    assert winner["stage"] == "done"
    imports._run(copy["import_id"])
    job = finished(client, case, copy["import_id"])
    assert (job["stage"], job["error_code"], job["result"]) == ("error", "reread_source_changed", None)
    assert_registration(client, database, case, other, winner["result"])


def test_revert_cannot_restore_an_old_column_confirmation(client, make_case, models, monkeypatch):
    case = make_case()
    models[1]["answer"] = lambda *_: ("summary", .97)
    old = preview(client, case, _ledger("业务附言", ["SYN memo one", "SYN memo two"]))
    assert import_queue.settle(client.app, 10)
    assert complete(client, case, old, ready=True)["stage"] == "done"
    copy = manual(client, case, old)
    assert import_queue.settle(client.app, 10)
    [entry] = staged(client, case, copy).raise_for_status().json()["decisions"]
    assert entry["status"] == "suggested"
    choice = {"receipt_id": entry["position"], "confirmed_by_user": True}
    with monkeypatch.context() as patch:
        upgrade_amounts(patch, {("amount", Decimal("100.25")): Decimal("101.25")})
        assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
        assert counted(client, case) == (2, "202.50")
        assert revert_current(client, case).status_code == 200
    changed(repreview(client, case, copy, column_decisions=[choice]))
    assert client.get("/api/v1/import-column-memory").json()["entries"] == []
    assert active_sources(case) == [old["import_id"]]
    assert counted(client, case) == (2, "200.50")
