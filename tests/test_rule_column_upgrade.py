"""A prior column proof never becomes the user's choice merely by echoing an old preview."""
import json

import pytest

from app import db, import_balance_proof
from app.services import import_column_decision, upgrade_reread
from test_import_balance_rule import OPEN_BALANCE, OPEN_DIRECTION, complete, frozen, ledger, preview


def _request(view):
    return {"mode": view["mode"], "mapping": view["mapping"], "ready_revision": view["ready_evidence"]["revision"]}


def _stored(view):
    return json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                               [view["import_id"]])[0]["request_json"])


def _old_preview(client, case, heading, monkeypatch):
    with monkeypatch.context() as older:
        older.setattr(import_balance_proof, "POLICY", "retired-proof")
        ready = preview(client, case, ledger(heading))
    assert ready["automatic"] and frozen(ready)
    return ready


@pytest.mark.parametrize("heading", [OPEN_BALANCE, OPEN_DIRECTION])
def test_an_expired_rule_requires_a_new_proof_and_cannot_post_on_the_old_revision(
        client, make_case, monkeypatch, heading):
    case = make_case()
    view = _old_preview(client, case, heading, monkeypatch)
    base = f"/api/v1/cases/{case}"
    task = base + "/imports/" + view["import_id"]
    refused = client.post(task + "/commit", json=_request(view))
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "preview_changed"
    assert not client.get(base + "/flows").json()["items"]
    new = client.post(task + "/preview", json=_request(view)).raise_for_status().json()
    assert frozen(new) == frozen(view) and new["mapping"] == view["mapping"]
    assert new["ready_evidence"]["revision"] != view["ready_evidence"]["revision"]
    history = _stored(new)[import_column_decision.KEY]
    assert [entry["decision"]["proof"]["version"] for entry in history["superseded"]] == ["retired-proof"]
    assert [entry["decision"]["proof"]["version"] for entry in history["decisions"]] == [import_balance_proof.POLICY]
    assert client.post(task + "/commit", json=_request(view)).status_code == 409
    result = complete(client, case, new, ready=True)
    assert result["stage"] == "done" and result["result"]["ok"] == 24


def test_a_refuted_old_use_is_preserved_as_history_and_not_reapplied(client, make_case, monkeypatch):
    from app.services.decisions import import_queue
    case = make_case()
    view = _old_preview(client, case, OPEN_BALANCE, monkeypatch)
    monkeypatch.setattr(import_queue, "balance_rule", lambda *_a, **_kw: ({}, None))
    task = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    new = client.post(task + "/preview", json=_request(view)).raise_for_status().json()
    assert not frozen(new) and "balance" not in new["mapping"] and not new["automatic"]
    [old] = _stored(new)[import_column_decision.KEY]["superseded"]
    assert old["basis"] == "rule_verified"
    assert complete(client, case, new, ready=True)["result"]["ok"] == 24
    items = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert len(items) == 24 and all(row["balance"] is None for row in items)


def test_an_already_posted_rule_receipt_waits_for_review_on_upgrade(client, make_case, monkeypatch):
    from test_upgrade_reread import facts, status
    case = make_case()
    with monkeypatch.context() as older:
        older.setattr(import_balance_proof, "POLICY", "retired-proof")
        older.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION - 1)
        view = preview(client, case, ledger(OPEN_BALANCE))
        receipt = complete(client, case, view, ready=True)["result"]
    before = facts(db, case)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    [held] = status(client, case)["needs_review"]
    assert held["reason"] == "reread_needs_review"
    assert facts(db, case) == before
    task = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    assert client.get(task).raise_for_status().json()["result"] == receipt


@pytest.mark.parametrize("override", [False, True])
def test_editing_a_different_mapping_cannot_promote_an_expired_echo_to_user_input(
        client, make_case, monkeypatch, override):
    case = make_case()
    source = ledger(OPEN_BALANCE + ",摘要,提要栏", extra=lambda *_: ["SYN-ONE", "SYN-TWO"])
    with monkeypatch.context() as older:
        older.setattr(import_balance_proof, "POLICY", "retired-proof")
        view = preview(client, case, source)
    assert frozen(view) == [("balance", 6, "rule_verified", "rule")]
    task = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    mapping = dict(view["mapping"])
    # Omitting an override restores ordinary recognition. A new explicit selection takes precedence.
    assert mapping.pop("summary") == "摘要"
    if override:
        mapping["summary"] = "提要栏"
    edited = client.post(task + "/preview", json={**_request(view), "mapping": mapping}).raise_for_status().json()
    assert "balance" not in edited["mapping"]
    assert edited["mapping"]["summary"] == ("提要栏" if override else "摘要")
    assert complete(client, case, edited, ready=True)["result"]["ok"] == 24
    flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert len(flows) == 24 and all(row["balance"] is None for row in flows)
    assert {row["summary"] for row in flows} == {"SYN-TWO" if override else "SYN-ONE"}
