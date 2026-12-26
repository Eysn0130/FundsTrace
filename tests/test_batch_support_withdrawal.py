"""Public batch withdrawal retains observations with another active source."""
import hashlib
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import evidence_resolution, event_resolution
from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted
from test_export_integrity import workbook, records


def setup_pair(client, cid):
    inputs = [("sender.csv", csv_rows([transaction("SYN-A")])),
              ("recipient.csv", csv_rows([transaction("SYN-B")]))]
    _, first = accepted(client, cid, inputs, scope_bank=None)
    _, second = accepted(client, cid, list(reversed(inputs)), scope_bank=None, zipped=True)
    assert (first["ok"], second["ok"], second["rows_dup"]) == (2, 0, 2)
    rows = client.get("/api/flows", params={"case_id": cid, "granularity": "observations"}).json()["rows"]
    ids = [row["id"] for row in rows]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    return first, second, ids


@pytest.mark.parametrize("first_removed", [True, False])
def test_last_support_controls_observations_graph_events_and_package(client, database, make_case, first_removed):
    cid = make_case("Synthetic independently supported observation")
    first, second, ids = setup_pair(client, cid)
    removed, kept = (first, second) if first_removed else (second, first)
    receipt_url = f"/api/v1/cases/{cid}/imports/{removed['source_id']}"
    source_url = f"/api/v1/cases/{cid}/sources/{removed['source_id']}/file"
    historical_receipt = client.get(receipt_url).json()["result"]
    original_file = client.get(source_url).content
    original = database.q_raw("select id,trade_time,amount,balance,trade_no,self_account,payer_account,payee_account from flows where case_id=? order by id", [cid])
    assert client.delete(f"/api/batches/{removed['batch_id']}", params={"case_id": cid}).status_code == 200
    assert database.q_raw("select id,trade_time,amount,balance,trade_no,self_account,payer_account,payee_account from flows where case_id=? order by id", [cid]) == original
    assert database.q_raw("select distinct batch_id from flows where case_id=?", [cid]) == [{"batch_id": int(kept["batch_id"])}]
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert set(map(str, graph["tracked_ids"])) == set(map(str, ids))
    assert event_resolution.summary(cid)["confirmed_events"] == 1
    assert graph["funds"]["totals"][0]["amount"] == "100.00"
    assert database.q_raw("select count(*) n from flow_sources where case_id=?", [cid]) == [{"n": 2}]
    assert database.q_raw("select count(*) n from import_records where case_id=? and disposition='removed'", [cid]) == [{"n": 2}]
    assert client.get(receipt_url).json()["result"] == historical_receipt
    assert client.get(source_url).content == original_file
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200
    restored = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    other = restored.json()["case_id"]
    assert event_resolution.summary(other)["confirmed_events"] == 1
    assert client.delete(f"/api/batches/{kept['batch_id']}", params={"case_id": cid}).status_code == 200
    assert client.get("/api/flows", params={"case_id": cid, "granularity": "observations"}).json()["total"] == 0
    assert client.get("/api/graph", params={"case_id": cid}).json()["tracked_ids"] == []
    assert event_resolution.summary(cid)["confirmed_events"] == 0
    assert event_resolution.summary(other)["confirmed_events"] == 1


def test_source_menu_metadata_and_withdrawal_are_bound_to_the_registered_original(client, make_case):
    cid, other = make_case("Synthetic an original source"), make_case("Synthetic another case")
    first, second, tracked = setup_pair(client, cid)
    path = f"/api/v1/cases/{cid}/sources/{first['source_id']}"
    foreign = f"/api/v1/cases/{other}/sources/{first['source_id']}"
    original_bytes = client.get(f"{path}/file").content
    metadata = client.get(f"{path}/metadata").json()
    assert metadata["active_batch_id"] == first["batch_id"]
    assert metadata["source_id"] == first["source_id"] and metadata["case_id"] == str(cid)
    assert metadata["size_bytes"] == len(original_bytes) and metadata["sha256"] == hashlib.sha256(original_bytes).hexdigest()
    assert metadata["source_available"] and metadata["material_name"].endswith("号检材")
    flow_sources = client.get(f"/api/v1/cases/{cid}/flows/{tracked[0]}/sources").json()["items"]
    registered = next(item for item in flow_sources if item["source_id"] == first["source_id"])
    assert metadata["registered_at"] == registered["imported_at"] and metadata["registered_at"].endswith("Z")
    assert client.get(f"{foreign}/metadata").status_code == 404
    assert client.delete(f"{foreign}/operation", params={"expected_batch_id": first["batch_id"]}).status_code == 404
    assert client.delete(f"{path}/operation", params={"expected_batch_id": second["batch_id"]}).status_code == 409
    receipt_url = f"/api/v1/cases/{cid}/imports/{first['source_id']}"
    receipt = client.get(receipt_url).json()["result"]

    outcome = client.delete(f"{path}/operation", params={"expected_batch_id": first["batch_id"]})
    assert outcome.json() == {"source_id": first["source_id"], "batch_id": first["batch_id"], "case_id": str(cid)}
    latest = client.get(f"{path}/metadata").json()
    assert latest == {**metadata, "withdrawn": True, "active_batch_id": None}
    assert client.get(f"{path}/file").content == original_bytes
    job = client.get(receipt_url).json()
    assert job["withdrawn"] and job["result"] == receipt
    assert all(member["dispositions"] == {"removed": 1} for member in job["member_results"])
    assert client.delete(f"{path}/operation", params={"expected_batch_id": first["batch_id"]}).status_code == 409
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert set(map(str, graph["tracked_ids"])) == set(map(str, tracked))
    assert graph["funds"]["totals"][0]["amount"] == "100.00"


def test_withdrawal_failure_rolls_back_support_ownership_and_graph(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic atomic support withdrawal")
    first, _, _ = setup_pair(client, cid)
    tables = ("flows", "flow_sources", "import_records", "evidence_sources", "import_source_operations", "batches", "tracked_flows")
    def snapshot():
        return {name: database.q_raw(f"select * from {name} where case_id=? order by all", [cid]) for name in tables}
    before = snapshot()
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic rebuild failure")
    monkeypatch.setattr(evidence_resolution, "rebuild", fail)
    with pytest.raises(RuntimeError, match="synthetic rebuild failure"):
        client.delete(f"/api/batches/{first['batch_id']}", params={"case_id": cid})
    assert snapshot() == before
    response = client.delete(f"/api/v1/cases/{cid}/sources/{first['source_id']}/operation",
                             params={"expected_batch_id": first["batch_id"]})
    assert response.status_code == 500
    assert snapshot() == before


def test_mixed_batch_and_cross_case_with_three_supports(client, database, make_case):
    cid, other = make_case("Synthetic mixed support"), make_case("Synthetic unrelated case")
    shared = [("sender.csv", csv_rows([transaction("SYN-A")])),
              ("recipient.csv", csv_rows([transaction("SYN-B")]))]
    unique = transaction("SYN-A", **{"交易流水号": "SYN-UNIQUE1", "跨账簿事件参考号": "SYN-E2", "交易金额": "1.01"})
    _, first = accepted(client, cid, [*shared, ("unique.csv", csv_rows([unique]))], scope_bank=None)
    _, second = accepted(client, cid, shared, scope_bank=None)
    _, third = accepted(client, cid, shared, scope_bank=None, zipped=True)
    setup_pair(client, other)
    rows = client.get("/api/flows", params={"case_id": cid, "granularity": "observations"}).json()["rows"]
    shared_ids = {row["id"] for row in rows if row["trade_no"] != "SYN-UNIQUE1"}
    assert len(rows) == 3 and len(shared_ids) == 2
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in rows]}).status_code == 200
    other_before = client.get("/api/graph", params={"case_id": other}).json()
    missing_case = client.delete(f"/api/batches/{first['batch_id']}", params={"case_id": 99999})
    assert (missing_case.status_code, missing_case.json()) == (404, {"detail": "案件不存在"})
    assert client.delete(f"/api/batches/{first['batch_id']}", params={"case_id": other}).status_code == 404
    before = client.get("/api/graph", params={"case_id": cid}).json()
    assert client.delete(f"/api/batches/{first['batch_id']}", params={"case_id": cid}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert graph["analysis_revision"] != before["analysis_revision"]
    assert client.get("/api/export/tracked.xlsx", params={"case_id": cid, "expected_revision": before["analysis_revision"]}).status_code == 409
    assert set(map(str, graph["tracked_ids"])) == set(map(str, shared_ids))
    book = workbook(client, cid)
    assert {row["原流水ID"] for row in records(book["原始账簿观察"])} == set(map(str, shared_ids))
    book.close()
    for receipt, remaining in ((second, 2), (third, 0)):
        assert client.delete(f"/api/batches/{receipt['batch_id']}", params={"case_id": cid}).status_code == 200
        assert client.get("/api/flows", params={"case_id": cid, "granularity": "observations"}).json()["total"] == remaining
    other_after = client.get("/api/graph", params={"case_id": other}).json()
    # Grouped graph nodes have no ordering contract. Compare every field and
    # retain duplicates, while ignoring only this incidental SQL row order.
    assert {**other_after, "nodes": sorted(other_after["nodes"], key=lambda node: node["account"])} == {
        **other_before, "nodes": sorted(other_before["nodes"], key=lambda node: node["account"])}


@pytest.mark.parametrize("by_source", [False, True])
def test_withdrawal_rollback_requires_the_original_finished_operation(client, make_case, monkeypatch, by_source):
    cid = make_case("Synthetic withdrawal completion")
    first, _, tracked = setup_pair(client, cid)
    batch, source = first["batch_id"], first["source_id"]
    path = f"/api/batches/{batch}?case_id={cid}"
    if by_source:
        path = f"/api/v1/cases/{cid}/sources/{source}/operation?expected_batch_id={batch}"
    operation = str(uuid.uuid4())
    headers = {"X-FundsTrace-Withdrawal": operation}
    query = {"case_id": cid, "operation_id": operation}
    if by_source:
        query["source_id"] = source

    def check(**changes):
        return client.get(f"/api/batches/{batch}/withdrawal", params={**query, **changes}).raise_for_status().json()

    metadata = f"/api/v1/cases/{cid}/sources/{source}/metadata"
    held, release = threading.Event(), threading.Event()

    def fail(*args, **kwargs):
        held.set()
        assert release.wait(30)
        raise RuntimeError("synthetic rebuild failure")

    with monkeypatch.context() as patch, ThreadPoolExecutor(1) as pool:
        patch.setattr(evidence_resolution, "rebuild", fail)
        future = pool.submit(client.delete, path, headers=headers)
        try:
            assert held.wait(20)
            assert client.get(metadata).json()["active_batch_id"] == batch
            assert check()["state"] == "unknown"
        finally:
            release.set()
        if by_source:
            assert future.result().status_code == 500
        else:
            with pytest.raises(RuntimeError, match="synthetic rebuild failure"):
                future.result()
    assert check(operation_id=str(uuid.uuid4()))["state"] == "unknown"
    assert check(source_id="0" * 32)["state"] == "unknown"
    assert check(case_id=make_case("Synthetic unrelated case"))["state"] == "unknown"
    revision = client.get(f"/api/v1/cases/{cid}/stats").json()["analysis_revision"]
    assert check() == {"case_id": str(cid), "operation_id": operation, "batch_id": batch,
                       "source_id": source if by_source else None, "state": "not_applied", "batch_active": True,
                       "analysis_revision": revision}
    assert client.get(metadata).json()["active_batch_id"] == batch
    assert set(client.get(f"/api/graph?case_id={cid}").json()["tracked_ids"]) == set(tracked)
    second = str(uuid.uuid4())
    assert client.delete(path, headers={"X-FundsTrace-Withdrawal": second}).is_success
    assert client.get(metadata).json()["withdrawn"]
    # The failed operation stays failed even though another operation
    # committed the same withdrawal. Both reads describe today's support.
    a, b = check(), check(operation_id=second)
    assert (a["state"], b["state"]) == ("not_applied", "withdrawn"), (a, b)
    assert a["batch_active"] is b["batch_active"] is False
    assert a["analysis_revision"] == b["analysis_revision"] != revision
    assert a["operation_id"] == operation and b["operation_id"] == second


@pytest.mark.parametrize("by_source", [False, True])
def test_withdrawal_commits_before_queue_notification(client, make_case, monkeypatch, by_source):
    from app.services.decisions import queue

    cid = make_case("SYN committed withdrawal")
    first, _, _ = setup_pair(client, cid)
    batch, source = first["batch_id"], first["source_id"]
    path = f"/api/batches/{batch}?case_id={cid}"
    operation = str(uuid.uuid4())
    query = {"case_id": cid, "operation_id": operation}
    if by_source:
        path = f"/api/v1/cases/{cid}/sources/{source}/operation?expected_batch_id={batch}"
        query["source_id"] = source
    observed = []

    def notify(case_id):
        observed.append(client.get(f"/api/batches/{batch}/withdrawal", params=query).raise_for_status().json())
        raise RuntimeError("synthetic notification failure")

    monkeypatch.setattr(queue, "source_changed", notify)
    headers = {"X-FundsTrace-Withdrawal": operation}
    if by_source:
        assert client.delete(path, headers=headers).status_code == 500
    else:
        with pytest.raises(RuntimeError, match="synthetic notification failure"):
            client.delete(path, headers=headers)
    assert [row["state"] for row in observed] == ["withdrawn"]
    assert client.get(f"/api/batches/{batch}/withdrawal", params=query).json() == observed[0]
    assert client.get(f"/api/v1/cases/{cid}/sources/{source}/metadata").json()["withdrawn"]
