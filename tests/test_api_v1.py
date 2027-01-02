"""Lossless, case-bound public v1 behavior on synthetic temporary DuckDB."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pandas as pd
import pytest

from app import main
from app import account_identity, license as licensing
from app.services import cases, imports
from funds_assertions import unresolved_funds


def assert_error(response, status, code=None):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message"}
    assert body["error"]["message"]
    if code:
        assert body["error"]["code"] == code
    return body


def synthetic_file(extension="csv", mode="A"):
    if mode == "A":
        frame = pd.DataFrame([
            {"流水号": "SYN-001", "交易时间": "2026-01-01 10:00:00", "付款人账号": "000SYN-A",
             "付款人名称": "Synthetic sender", "收款人账号": "000SYN-B", "收款人名称": "Synthetic receiver",
             "交易金额": "9999999999999999.99", "余额": "8888888888888888.88", "本方账号": "000SYN-A"},
            {"流水号": "SYN-002", "交易时间": "2026-01-01 10:00:00", "付款人账号": "000SYN-B",
             "付款人名称": "Synthetic receiver", "收款人账号": "000SYN-C", "收款人名称": "Synthetic next",
             "交易金额": "0.01", "余额": "0.00", "本方账号": "000SYN-A"},
        ])
    else:
        frame = pd.DataFrame([
            {"交易时间": "2026-01-02 10:00:00", "本方账号": "000SYN-SELF", "本方户名": "Synthetic self",
             "对方账号": "000SYN-OTHER", "对方户名": "Synthetic other", "收支标志": "收入", "交易金额": "23.45"},
            {"交易时间": "2026-01-02 11:00:00", "本方账号": "000SYN-SELF", "本方户名": "Synthetic self",
             "对方账号": "000SYN-OTHER", "对方户名": "Synthetic other", "收支标志": "支出", "交易金额": "12.34"},
        ])
    if extension == "csv":
        return frame.to_csv(index=False).encode("utf-8-sig")
    buffer = io.BytesIO()
    frame.to_excel(buffer, index=False)
    return buffer.getvalue()


def upload(client, case_id, extension="csv", mode="A"):
    response = client.post(f"/api/v1/cases/{case_id}/imports/preview",
                           files={"file": (f"synthetic.{extension}", synthetic_file(extension, mode))})
    assert response.status_code == 200, response.text
    return response.json()


def poll(client, case_id, import_id):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/cases/{case_id}/imports/{import_id}")
        assert response.status_code == 200, response.text
        job = response.json()
        if job["stage"] in ("done", "error"):
            return job
        time.sleep(0.01)
    pytest.fail("Synthetic v1 import did not finish within a minute")


def test_cases_creation_and_error_contract(client):
    response = client.post("/api/v1/cases", json={"name": "  Synthetic v1  "})
    assert response.status_code == 201
    case = response.json()
    assert case["id"].isdigit() and case["name"] == "Synthetic v1"
    assert isinstance(case["created_at"], str)
    assert case in client.get("/api/v1/cases").json()["items"]
    assert_error(client.post("/api/v1/cases", json={"name": "Synthetic v1"}), 409, "case_name_exists")
    assert_error(client.post("/api/v1/cases", json={"name": " "}), 422)
    assert_error(client.post("/api/v1/cases", json={"name": "Synthetic other", "case_id": 1}), 422)
    assert_error(client.post("/api/v1/cases", content="{broken", headers={"Content-Type": "application/json"}), 422)


def test_routing_errors_use_v1_shape_and_legacy_errors_remain_compatible(client):
    assert_error(client.get("/api/v1/not-a-route"), 404, "http_404")
    response = client.put("/api/v1/cases", json={})
    assert_error(response, 405, "http_405")
    assert "allow" in response.headers
    legacy = client.get("/api/not-a-route")
    assert legacy.status_code == 404 and legacy.json() == {"detail": "Not Found"}


def test_unactivated_state_allows_both_api_versions(client, monkeypatch, make_case):
    monkeypatch.setattr(licensing, "is_activated", lambda: False)
    cid = make_case("Synthetic optional license")
    versioned, legacy = client.get("/api/v1/cases"), client.get("/api/cases")
    assert versioned.status_code == legacy.status_code == 200
    assert any(item["id"] == str(cid) for item in versioned.json()["items"])
    assert any(item["id"] == cid for item in legacy.json())


def test_precise_identifiers_amounts_stats_filters_and_stable_pagination(client, database, make_case):
    cid, other = make_case("Precision"), make_case("Other")
    high = 9007199254740993
    database.x("insert into batches(id,case_id,filename) values (?,?,?)", [high, cid, "synthetic.csv"])
    values = [
        (high, cid, high, "SYN-first", "2026-01-01 10:00:00", "000A", "000B", Decimal("9999999999999999.99"), Decimal("8888888888888888.88"), "Needle"),
        (high + 1, cid, high, "SYN-second1", "2026-01-01 10:00:00", "000A", "000C", Decimal("0.01"), None, "Second"),
        (high + 2, cid, None, "SYN-null-time", None, "000Z", "000Y", Decimal("1.00"), None, None),
        (high + 3, other, None, "SYN-other1", "2026-02-01", "000A", "000B", Decimal("50.00"), None, "Needle"),
    ]
    database.executemany("insert into flows(id,case_id,batch_id,trade_no,trade_time,payer_account,payee_account,amount,balance,summary) values (?,?,?,?,?,?,?,?,?,?)", values)
    with database.transaction():  # As a write does: nothing is confirmed before the accounts are compared.
        account_identity.read_later(cid)
    assert account_identity.wait_idle(60)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert len(stats.pop("analysis_revision")) == 32
    assert stats.pop("event_summary") is None
    assert stats == {"source_ledger": {"count": 0, "paired_count": 0, "unknown_effect_count": 0, "zero_count": 0},
                     "case_id": str(cid), "flows": 3, "accounts": 5, "batches": 1,
                     "amount_total": "10000000000000001.00", "currency": "CNY",
                     "amount_totals": [{"currency": "CNY", "amount": "10000000000000001.00"}],
                     "currency_counts": [{"currency": "CNY", "count": 3}], "undecided_groups": [],
                     "certainty": {"state": "settled", "open": {"cnt": 0, "amount_totals": []}, "confirmed": {
                         "cnt": 3, "amount_totals": [{"currency": "CNY", "amount": "10000000000000001.00", "count": 3}]}},
                     "tmin": "2026-01-01 10:00:00", "tmax": "2026-01-01 10:00:00", "time_basis": "unqualified",
                     "funds": unresolved_funds(3, ("CNY", "10000000000000001.00")),
                     "statistics_policy": "selected-transactions-v1",
                     "resolution": None, "resolution_revision": None,
                     "import_coverage": {"scope": "source_reported_flows", "unresolved_records": 0,
                                         "non_monetary_records": 0, "cancelled_records": 0,
                                         "excluded_flows": 0, "financial_interpretation_complete": True}}
    pages = [client.get(f"/api/v1/cases/{cid}/flows", params={"page": page, "page_size": 1}).json() for page in (1, 2, 3, 4)]
    assert [page["items"][0]["id"] for page in pages[:3]] == [str(high + 1), str(high), str(high + 2)]
    assert pages[3]["items"] == []
    assert all(page["total"] == 3 and page["case_id"] == str(cid) and page["page_size"] == 1 for page in pages)
    precise = pages[1]["items"][0]
    assert precise["amount"] == "9999999999999999.99" and precise["balance"] == "8888888888888888.88"
    assert precise["batch_id"] == str(high) and precise["case_id"] == str(cid)
    nullable = pages[2]["items"][0]
    assert nullable["trade_time"] is None and nullable["batch_id"] is None and nullable["summary"] == "" and nullable["payer_name"] == ""
    filtered = client.get(f"/api/v1/cases/{cid}/flows", params={"account": "000a", "kw": "needle"}).json()
    assert filtered["total"] == 1 and filtered["items"][0]["id"] == str(high)
    other_stats = client.get(f"/api/v1/cases/{other}/stats").json()
    assert other_stats["amount_total"] == "50.00"
    assert other_stats["funds"] == unresolved_funds(1, ("CNY", "50.00"))


def test_case_stats_keep_currencies_separate_and_empty_case_explicit(client, database, make_case):
    cid = make_case()
    empty = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert empty["amount_total"] == "0.00" and empty["currency"] is None and empty["amount_totals"] == []
    assert empty["flows"] == 0 and empty["funds"] == unresolved_funds(0)
    assert empty["statistics_policy"] == "selected-transactions-v1"
    database.executemany("insert into flows(case_id,amount,currency) values (?,?,?)", [
        (cid, Decimal("12.34"), "CNY"), (cid, Decimal("0.01"), "CNY"), (cid, Decimal("9.87"), "USD")])
    mixed = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert mixed["amount_total"] is None and mixed["currency"] is None
    assert mixed["amount_totals"] == [{"currency": "CNY", "amount": "12.35"}, {"currency": "USD", "amount": "9.87"}]
    assert mixed["flows"] == 3
    assert mixed["funds"] == unresolved_funds(3, ("CNY", "12.35"), ("USD", "9.87"))
    database.x("update flows set currency=null where currency='USD'")
    unknown = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert unknown["amount_total"] is None
    assert unknown["amount_totals"] == [{"currency": "", "amount": "9.87"}, {"currency": "CNY", "amount": "12.35"}]
    # Missing currency could belong to CNY, so its upper bound is unknown too.
    assert unknown["funds"] == unresolved_funds(3, ("CNY", None), (None, None))


@pytest.mark.parametrize("query", [{"page": 0}, {"page": -1}, {"page": 2147483648}, {"page_size": 0}, {"page_size": 201}, {"page": "no"}])
def test_pagination_validation(client, make_case, query):
    cid = make_case()
    assert_error(client.get(f"/api/v1/cases/{cid}/flows", params=query), 422, "invalid_request")


def test_missing_cases_and_internal_error_do_not_leak_paths(client, make_case, monkeypatch):
    for endpoint in ("stats", "flows"):
        assert_error(client.get(f"/api/v1/cases/9999999999999999999/{endpoint}"), 404, "case_not_found")
    assert_error(client.get("/api/v1/cases/1.5/stats"), 422)
    cid = make_case()
    def fail(*args):
        raise RuntimeError("/private/synthetic/path traceback secret stack")
    monkeypatch.setattr(cases, "stats", fail)
    response = client.get(f"/api/v1/cases/{cid}/stats")
    assert_error(response, 500, "internal_error")
    assert "/private" not in response.text and "traceback" not in response.text


@pytest.mark.parametrize("extension", ["csv", "xlsx"])
def test_bound_import_preview_repreview_commit_poll_and_exact_decimal(client, database, make_case, extension):
    cid = make_case(f"Import {extension}")
    preview = upload(client, cid, extension)
    assert preview["case_id"] == str(cid) and preview["stats"]["total"] == 2
    assert preview["preview"][0]["amount"] == "9999999999999999.99"
    assert preview["preview"][0]["balance"] == "8888888888888888.88"
    import_id = preview["import_id"]
    metadata = database.q_raw("select case_id,surface from import_sessions where import_id=?", [import_id])[0]
    assert metadata["case_id"] == cid and metadata["surface"] == "v1"
    base = f"/api/v1/cases/{cid}/imports/{import_id}"
    assert_error(client.get(base), 404, "import_job_not_found")
    mapping = {**preview["mapping"], "self_account": "本方账号"}
    repreview = client.post(f"{base}/preview", json={"mode": "A", "mapping": mapping})
    assert repreview.status_code == 200, repreview.text
    assert repreview.json()["filename"] == f"synthetic.{extension}"
    assert repreview.json()["self_accounts_in_file"] == [{"account": "000SYN-A", "name": "", "count": 2}]
    started = client.post(f"{base}/commit", json={"mode": "A", "mapping": mapping, "mark_accounts": []})
    assert started.status_code == 200 and started.json() == {"case_id": str(cid), "import_id": import_id, "started": True}
    job = poll(client, cid, import_id)
    assert job["stage"] == "done" and job["error"] is None
    assert job["result"]["ok"] == 2 and job["result"]["rows_dup"] == 0
    assert job["result"]["batch_id"].isdigit() and job["result"]["main_detected"] == []
    assert client.post(f"{base}/commit", json={"mode": "A", "mapping": mapping}).json()["started"] is False
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert {row["amount"] for row in flows} == {"9999999999999999.99", "0.01"}
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["amount_total"] == "10000000000000000.00" and stats["flows"] == 2
    assert stats["funds"] == unresolved_funds(2, ("CNY", "10000000000000000.00"))


def test_mode_b_direction_and_default_main_marking(client, make_case):
    cid = make_case()
    preview = upload(client, cid, mode="B")
    assert preview["mode"] == "B"
    response = client.post(f"/api/v1/cases/{cid}/imports/{preview['import_id']}/commit",
                           json={"mode": "B", "mapping": preview["mapping"], "self_accounts": ["000EXTRA"]})
    assert response.status_code == 200
    job = poll(client, cid, preview["import_id"])
    assert job["stage"] == "done", job
    assert {item["account"] for item in job["result"]["main_detected"]} == {"000SYN-SELF", "000EXTRA"}
    rows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert [(row["payer_account"], row["payee_account"], row["amount"]) for row in rows] == [
        ("000SYN-SELF", "000SYN-OTHER", "12.34"), ("000SYN-OTHER", "000SYN-SELF", "23.45")]


def test_all_import_endpoints_reject_other_case_unbound_metadata_and_deleted_case(client, database, make_case):
    cid, other = make_case("Owner"), make_case("Other")
    preview = upload(client, cid)
    body = {"mode": "A", "mapping": preview["mapping"]}
    iid = preview["import_id"]
    for suffix in ("preview", "commit"):
        assert_error(client.post(f"/api/v1/cases/{other}/imports/{iid}/{suffix}", json=body), 404, "import_not_found")
    assert_error(client.get(f"/api/v1/cases/{other}/imports/{iid}"), 404, "import_not_found")
    database.x("update import_sessions set surface='legacy',case_id=null where import_id=?", [iid])
    for suffix in ("preview", "commit"):
        assert_error(client.post(f"/api/v1/cases/{cid}/imports/{iid}/{suffix}", json=body), 404, "import_not_found")
    assert_error(client.get(f"/api/v1/cases/{cid}/imports/{iid}"), 404, "import_not_found")
    database.x("update import_sessions set surface='v1',case_id=? where import_id=?", [cid, iid])
    database.x("delete from cases where id=?", [cid])
    assert_error(client.post(f"/api/v1/cases/{cid}/imports/{iid}/commit", json=body), 404, "case_not_found")
    assert database.q("select count(*) n from batches") == [{"n": 0}]


def test_upload_and_mapping_errors_are_actionable_and_failed_upload_is_cleaned(client, database, make_case):
    cid = make_case()
    base = f"/api/v1/cases/{cid}/imports/preview"
    assert_error(client.post(base, files={"file": ("bad.exe", b"x")}), 400, "unsupported_file_type")
    # A structurally damaged CSV is rejected; an unfamiliar valid table instead
    # receives a complete unresolved journal, covered separately below.
    response = client.post(base, files={"file": ("/private/synthetic/bad.csv", b'"unterminated,record\n')})
    assert_error(response, 400, "invalid_table_file")
    assert "/private" not in response.text
    # Invalid input is now parsed before creating its storage directory.
    uploads = database.DATA_DIR / "uploads"
    assert not uploads.exists() or list(uploads.iterdir()) == []
    assert database.q("select count(*) n from import_sessions where case_id=?", [cid]) == [{"n": 0}]
    assert_error(client.post(base), 422)
    preview = upload(client, cid)
    route = f"/api/v1/cases/{cid}/imports/{preview['import_id']}"
    for suffix in ("preview", "commit"):
        assert_error(client.post(f"{route}/{suffix}", json={"mode": "A", "mapping": {"trade_time": "does not exist"}}), 422, "invalid_mapping")
    assert_error(client.post(f"{route}/commit", json={"mode": "A", "mapping": preview["mapping"], "self_accounts": ["bad,account"]}), 422)
    assert_error(client.post(f"{route}/preview", json={"mode": "C", "mapping": {}}), 422)


def test_unknown_table_completes_with_every_record_retained_as_unresolved(client, database, make_case):
    cid = make_case("Synthetic unknown valid table")
    content = b"cannot,identify\none,two"
    response = client.post(f"/api/v1/cases/{cid}/imports/preview",
                           files={"file": ("unknown.csv", content)})
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["automatic"] is True and preview["mapping"] == {} and preview["preview"] == []
    assert preview["layout_model_trial"] is False
    assert preview["table_summary"]["record_total"] == preview["table_summary"]["unresolved"] == 2
    assert preview["table_summary"]["reason_counts"] == {"unknown_table": 2}
    base = f"/api/v1/cases/{cid}/imports/{preview['import_id']}"
    started = client.post(base + "/commit", json={"mode": preview["mode"], "mapping": {}})
    assert started.status_code == 200 and started.json()["started"] is True
    job = poll(client, cid, preview["import_id"])
    assert job["stage"] == "done" and job["error"] is None and job["result"]["ok"] == 0
    assert job["result"]["table_summary"]["record_total"] == job["result"]["table_summary"]["unresolved"] == 2
    journal = client.get(base + "/records").json()
    assert journal["total"] == 2
    assert [(record["record_no"], record["member_path"], record["source_row"],
             record["disposition"], record["reason_code"], record["flow_id"]) for record in journal["items"]] == [
        (1, "table.csv", 1, "unresolved", "unknown_table", None),
        (2, "table.csv", 2, "unresolved", "unknown_table", None)]
    assert database.q("select count(*) n from flows where case_id=?", [cid]) == [{"n": 0}]
    original = client.get(f"/api/v1/cases/{cid}/sources/{preview['import_id']}/file")
    assert original.status_code == 200 and original.content == content


def test_model_trial_is_disabled_on_the_normal_api(client, make_case):
    case = make_case()
    assert client.get("/api/v1/model-trial/status").json() == {"enabled": False, "configured": False}
    result = client.post(f"/api/v1/cases/{case}/review-model-trial", json={
        "kind": "pair", "anchor_id": "1", "review_token": "0" * 32,
    })
    assert_error(result, 404, "model_trial_disabled")


def test_concurrent_same_session_commit_starts_one_atomic_job(client, database, make_case, monkeypatch):
    cid = make_case()
    preview = upload(client, cid)
    entered, release = threading.Event(), threading.Event()
    original = imports._run
    def blocked(*args):
        entered.set()
        assert release.wait(timeout=10)
        return original(*args)
    monkeypatch.setattr(imports, "_run", blocked)
    body = {"mode": "A", "mapping": preview["mapping"]}
    route = f"/api/v1/cases/{cid}/imports/{preview['import_id']}/commit"
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(client.post, route, json=body) for _ in range(2)]
            results = [future.result(timeout=10) for future in futures]
        assert entered.wait(timeout=5)
        assert all(response.status_code == 200 for response in results)
        assert sorted(response.json()["started"] for response in results) == [False, True]
    finally:
        release.set()
    assert poll(client, cid, preview["import_id"])["stage"] == "done"
    assert database.q("select count(*) n from batches where case_id=?", [cid]) == [{"n": 1}]


def test_job_error_is_safe_and_real_commit_rolls_back(client, database, make_case, monkeypatch):
    cid = make_case()
    preview = upload(client, cid)
    def fail(*args):
        raise RuntimeError("/private/synthetic/path traceback internal SQL")
    monkeypatch.setattr(database, "insert_dataframe", fail)
    route = f"/api/v1/cases/{cid}/imports/{preview['import_id']}/commit"
    assert client.post(route, json={"mode": "A", "mapping": preview["mapping"]}).status_code == 200
    job = poll(client, cid, preview["import_id"])
    assert job["stage"] == "error" and job["result"] is None
    assert "/private" not in json.dumps(job) and "traceback" not in json.dumps(job)
    assert job["error"] == job["message"]
    assert database.q("select count(*) n from batches") == [{"n": 0}]
    assert database.q("select count(*) n from flows") == [{"n": 0}]


def test_poll_waits_for_atomic_result_before_reporting_terminal_success(client, database, make_case, monkeypatch):
    cid = make_case()
    preview = upload(client, cid)
    entered, release = threading.Event(), threading.Event()
    original = imports._run
    def delayed_import(import_id):
        entered.set()
        assert release.wait(timeout=10)
        return original(import_id)
    monkeypatch.setattr(imports, "_run", delayed_import)
    base = f"/api/v1/cases/{cid}/imports/{preview['import_id']}"
    try:
        assert client.post(f"{base}/commit", json={"mode": "A", "mapping": preview["mapping"]}).status_code == 200
        assert entered.wait(timeout=5)
        pending = client.get(base).json()
        assert pending["stage"] == "parsing" and pending["result"] is None
        assert database.q("select count(*) n from flows where case_id=?", [cid]) == [{"n": 0}]
    finally:
        release.set()
    finished = poll(client, cid, preview["import_id"])
    assert finished["stage"] == "done" and finished["result"]["ok"] == 2
    assert database.q_raw("select result_json from import_sessions where import_id=?", [preview['import_id']])[0]['result_json'] is not None


def test_contract_generation_is_current_and_ignores_inherited_data_directory(tmp_path):
    root = Path(__file__).resolve().parents[1]
    forbidden_data = tmp_path / "inherited-runtime-must-stay-absent"
    env = {**os.environ, "FUND_DATA_DIR": str(forbidden_data)}
    result = subprocess.run([sys.executable, str(root / "scripts/export_api_contract.py"), "--check"],
                            cwd=root, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not forbidden_data.exists()
    schema = json.loads((root / "contracts/openapi-v1.json").read_text())
    assert all(path.startswith("/api/v1/") for path in schema["paths"])
    operations = [operation for path in schema["paths"].values() for operation in path.values()]
    assert len(operations) == len({operation["operationId"] for operation in operations}) == 78
    answer = schema["paths"]["/api/v1/cases/{case_id}/imports/{source_id}/answers"]["post"]
    assert answer["operationId"] == "v1_answer_import"
    assert answer["requestBody"] == {
        "required": True, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ImportAnswersRequest"}}}}
    assert answer["responses"]["200"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/CommitStarted"}
    review = schema["paths"]["/api/v1/cases/{case_id}/reread/sources/{source_id}/preview"]["post"]
    assert review["operationId"] == "v1_reread_review_preview"
    assert review["responses"]["200"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/ImportPreview"}
    reread = "/api/v1/cases/{case_id}/reread"
    for path, method, operation_id in ((reread, "get", "v1_reread_status"), (reread + "/revert", "post", "v1_reread_revert"),
                                       (reread + "/apply", "post", "v1_reread_apply")):
        operation = schema["paths"][path][method]
        assert operation["operationId"] == operation_id
        assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/RereadStatus"}
    assert {"v1_same_side_decision", "v1_same_side_group_pairs"} <= {operation["operationId"] for operation in operations}
    # The background 2+1 decision status of a case.
    assert {"v1_decision_status", "v1_column_use_decisions", "v1_ask_column_use", "v1_decision_reason_classes"} <= {operation["operationId"] for operation in operations}
    # Four operations were added to the 44 of the previous contract, then the
    # same-pair decision (ticket P0-2) and its group's candidate pairs.
    assert {"v1_opening_name_response", "v1_read_recorded_clock", "v1_reported_residence",
            "v1_subaccount_source_column", "v1_mirror_decision", "v1_mirror_couple_decision", "v1_mirror_possible", "v1_mirror_possible_decision", "v1_mirror_group_pairs"} <= {
        operation["operationId"] for operation in operations}
    pairs = schema["paths"]["/api/v1/cases/{case_id}/mirror-groups/{group_key}/pairs"]["get"]
    assert pairs["responses"]["200"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/MirrorPairPage"}
    assert {"v1_import_intake", "v1_intake_member_file", "v1_intake_pdf_page", "v1_model_trial_receipt"} <= {
        operation["operationId"] for operation in operations}
    assert {'v1_source_metadata', 'v1_withdraw_source'} <= {operation['operationId'] for operation in operations}
    assert {'v1_import_review','v1_import_review_compare','v1_import_funds_report','v1_import_funds_verify','v1_import_funds_records','v1_import_funds_document','v1_import_funds_accounts'} <= {operation['operationId'] for operation in operations}
    download = schema["paths"]["/api/v1/cases/{case_id}/sources/{source_id}/file"]["get"]
    assert download["responses"]["200"]["content"]["application/octet-stream"]["schema"] == {"type": "string", "format": "binary"}
    report = schema["paths"]["/api/v1/cases/{case_id}/sources/{source_id}/report"]["get"]
    assert report["operationId"] == "v1_import_report"
    assert report["responses"]["200"]["content"]["application/json"]["schema"] == {"type": "string", "format": "binary"}
    records = schema["paths"]["/api/v1/cases/{case_id}/imports/{source_id}/records"]["get"]
    assert records["operationId"] == "v1_import_records"
    assert records["responses"]["200"]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/ImportRecordPage"}
    signed_amounts = schema["paths"]["/api/v1/cases/{case_id}/imports/{source_id}/review/signed-amounts"]["get"]
    assert signed_amounts["operationId"] == "v1_import_review_signed_amounts"
    assert signed_amounts["responses"]["200"]["content"]["application/json"]["schema"]["anyOf"] == [
        {"$ref": "#/components/schemas/ImportSignedAmountReview"}, {"type": "null"},
    ]
    ready = "/api/v1/cases/{case_id}/imports/{import_id}/ready-evidence"
    layout = "/api/v1/cases/{case_id}/imports/{import_id}/layout-review"
    for path, operation_id, model in (
        (ready, "v1_read_ready_import_evidence", "ImportReadyEvidence"),
        (ready + "/proposal", "v1_validate_ready_import_proposal", "ImportReadyProposal"),
        (ready + "/verify", "v1_verify_ready_import_role", "ImportReadyVerdict"),
        (layout, "v1_read_import_layout", "ImportLayoutWindow"),
        (layout + "/column-evidence", "v1_import_column_evidence", "ImportColumnEvidence"),
        (layout + "/dry-run", "v1_trial_import_layout", "ImportLayoutTrial"),
        (layout + "/apply", "v1_apply_import_layout", "ImportPreview"),
        (layout + "/assistance", "v1_import_assistance", "AssistancePacket"),
        ("/api/v1/cases/{case_id}/review-assistance", "v1_review_assistance", "AssistancePacket"),
        (layout + "/model-trial", "v1_import_model_trial", "ModelTrialResult"),
        (layout + "/reference-policy-trial", "v1_import_reference_policy_trial", "ModelTrialResult"),
        ("/api/v1/cases/{case_id}/review-model-trial", "v1_review_model_trial", "ModelTrialResult"),
    ):
        operation = schema["paths"][path]["post"]
        assert operation["operationId"] == operation_id
        assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
            "$ref": f"#/components/schemas/{model}",
        }
    for operation in operations:
        for status in ("400", "403", "404", "405", "409", "422", "500"):
            assert operation["responses"][status]["content"]["application/json"]["schema"] == {"$ref": "#/components/schemas/ApiError"}
    properties = schema["components"]["schemas"]["Flow"]["properties"]
    assert properties["id"]["type"] == "string"
    assert properties["amount"]["anyOf"] == [
        {"type": "string", "pattern": r"^-?[0-9]+\.[0-9]{2}$"}, {"type": "null"}]
