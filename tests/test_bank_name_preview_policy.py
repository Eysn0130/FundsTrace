"""A bank label may require a role check without becoming an opening-bank column."""
import json

import pytest

from app import db, import_preview_cache, table_import
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_signed_amount_direction import _observations, _records


def _source(bank):
    return (f"交易时间\t本方账号\t交易对方账号\t收付标志\t交易金额\t{bank}\n"
            "2026-01-02 08:11:22\tSYN-A\tSYN-B\t进\t15.25\t合成机构\n"
            "2026-01-02 09:11:22\tSYN-A\tSYN-C\t出\t5.75\t合成机构\n").encode()


@pytest.mark.parametrize("heading", ["对手行名", "交易对方行名", "对手方行名", "对方银行名称"])
def test_fresh_preview_does_not_act_like_a_legacy_mapping(client, make_case, heading):
    case = make_case()
    blob = _source(heading)
    view = preview(client, case, blob, "synthetic.tsv")
    assert view["automatic"] and view["ready_evidence"]
    assert view["table_summary"]["accepted"] == 2
    assert "counter_bank" not in view["mapping"]
    import_preview_cache.discard(view["import_id"])
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    rows = sorted(_observations(client, case), key=lambda f: f["trade_time"])
    assert [(r["payer_account"], r["payee_account"], r["amount"]) for r in rows] == [
        ("SYN-B", "SYN-A", "15.25"), ("SYN-A", "SYN-C", "5.75")]
    assert not any(r.get("payer_bank") or r.get("payee_bank") for r in rows)
    assert set(_records(client, case, view)) == {2, 3}
    api = f"/api/v1/cases/{case}"
    assert client.get(api + f"/sources/{view['import_id']}/file").content == blob
    assert complete(client, case, view, ready=True)["result"] == job["result"]
    client.delete(api + f"/sources/{view['import_id']}/operation",
                  params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
    assert not _observations(client, case)


def test_unmarked_legacy_bank_use_needs_a_bound_repreview(client, make_case):
    case = make_case()
    view = preview(client, case, _source("对手行名"), "synthetic.tsv")
    api = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    request = json.loads(db.q_raw("select request_json from import_sessions where import_id=?",
                                  [view["import_id"]])[0]["request_json"])
    request.pop(table_import.COUNTER_BANK_NAME_POLICY_KEY, None)
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), view["import_id"]])
    body = {"mode": view["mode"], "mapping": view["mapping"], "ready_revision": view["ready_evidence"]["revision"]}
    refused = client.post(api + "/commit", json=body)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "preview_changed"
    assert not _observations(client, case)
    new = client.post(api + "/preview", json=body).raise_for_status().json()
    assert client.post(api + "/commit", json=body).status_code == 409
    assert client.post(api + "/commit", json={"mode": new["mode"], "mapping": new["mapping"]}).status_code == 409
    assert complete(client, case, new, ready=True)["result"]["ok"] == 2


@pytest.mark.parametrize("role", ["counter_bank", "payer_bank", "payee_bank", "counter_account", "self_account",
                                  "counter_card", "counter_name", "amount"])
def test_unknown_bank_label_cannot_take_another_physical_role(client, make_case, role):
    cid = make_case()
    view = preview(client, cid, _source("对手行名"), "synthetic.tsv")
    api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    wrong = {"mode": view["mode"], "mapping": {**view["mapping"], role: "对手行名"},
             "ready_revision": view["ready_evidence"]["revision"]}
    response = client.post(api + "/preview", json=wrong)
    assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_mapping"
    assert client.post(api + "/commit", json=wrong).status_code in (409, 422)
    assert not _observations(client, cid)
    assert complete(client, cid, view, ready=True)["result"]["ok"] == 2


@pytest.mark.parametrize("marked", [True, False])
def test_retained_bank_label_cannot_replace_an_account_after_repreview(client, make_case, marked):
    cid = make_case()
    blob = _source("对手行名\t对方开户行\t自选说明").replace(
        "合成机构".encode(), "合成机构\t合成开户行\t自选摘要".encode())
    view = preview(client, cid, blob, "synthetic.tsv")
    api = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    view = client.post(api + "/preview", json={"mode": view["mode"], "mapping": {
        **view["mapping"], "summary": "自选说明"}}).raise_for_status().json()
    assert view["mapping"]["counter_bank"] == "对方开户行"
    chosen = {**view["mapping"], "counter_account": "对手行名"}
    [row] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(row["request_json"])
    request["mapping"] = chosen
    if not marked:
        request.pop(table_import.COUNTER_BANK_NAME_POLICY_KEY)
    db.x("update import_sessions set request_json=?, mapping_json=? where import_id=?",
         [json.dumps(request), json.dumps(chosen), view["import_id"]])
    import_preview_cache.discard(view["import_id"])
    stale = {"mode": view["mode"], "mapping": chosen, "ready_revision": view["ready_evidence"]["revision"]}
    refused = client.post(api + "/commit", json=stale)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "preview_changed"
    assert not _observations(client, cid)
    renewed = client.post(api + "/preview", json=stale).raise_for_status().json()
    assert renewed["mapping"] == view["mapping"]
    assert client.post(api + "/commit", json=stale).status_code == 409
    import_preview_cache.discard(view["import_id"])
    assert complete(client, cid, renewed, ready=True)["result"]["ok"] == 2
    rows = sorted(_observations(client, cid), key=lambda f: f["trade_time"])
    assert [(r["payer_account"], r["payee_account"], r["summary"]) for r in rows] == [
        ("SYN-B", "SYN-A", "自选摘要"), ("SYN-A", "SYN-C", "自选摘要")]
    assert rows[0]["payer_bank"] == rows[1]["payee_bank"] == "合成开户行"
