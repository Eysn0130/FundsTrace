"""A ready confirmation is bound to the history-dependent admission it showed."""
from decimal import Decimal
import json
import time

import pytest

from test_archive_header_v4_lifecycle import ALL_CURRENCIES, csv_data, held_under_v4, preview, withdraw
from test_table_container_identity import archive_bytes, case_flows
from test_table_contract_lifecycle import source_records


def upload(client, cid, payload, *, legacy):
    if not legacy:
        return preview(client, cid, payload, "standalone.csv")
    response = client.post("/api/import/preview", params={"case_id": cid}, files={"file": ("standalone.csv", payload)})
    assert response.status_code == 200, response.text
    return response.json()


def confirmation(cid, view, *, legacy):
    body = {"mode": view["mode"], "mapping": view["mapping"]}
    return {**body, "case_id": cid, "import_id": view["import_id"]} if legacy else body


def start(client, cid, view, *, legacy):
    url = "/api/import/commit" if legacy else f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit"
    response = client.post(url, json=confirmation(cid, view, legacy=legacy))
    assert response.status_code == 200, response.text
    assert response.json()["started"] is True


def refresh(client, cid, view, *, legacy):
    url = "/api/import/repreview" if legacy else f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview"
    response = client.post(url, json=confirmation(cid, view, legacy=legacy))
    assert response.status_code == 200, response.text
    return response.json()


def settle(client, cid, view, *, legacy):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        response = (client.get("/api/import/progress", params={"import_id": view["import_id"], "case_id": cid})
                    if legacy else client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}"))
        assert response.status_code == 200, response.text
        job = response.json()
        if job["stage"] in ("done", "error"):
            return job
        time.sleep(.01)
    raise AssertionError("Synthetic import did not settle")


def written(database, cid, view):
    return (case_flows(database, cid),
            database.q("select count(*) n from flow_sources where case_id=? and source_id=?",
                       [cid, view["import_id"]])[0]["n"],
            database.q("select count(*) n from import_sources where case_id=? and source_id=?",
                       [cid, view["import_id"]])[0]["n"])


def assert_asks_for_a_new_preview(job):
    assert (job["stage"], job["error_code"], job["result"]) == ("error", "preview_history_changed", None)
    assert "重新预览" in job["error"] and job["recoverable"] is True


@pytest.mark.parametrize("legacy", [False, True])
def test_a_confirmation_of_zero_rows_books_nothing_after_another_source_is_withdrawn(
        client, database, make_case, monkeypatch, legacy):
    cid = make_case("Synthetic stale confirmation")
    payload = csv_data(ALL_CURRENCIES)
    _held, held_job = held_under_v4(client, database, cid, archive_bytes([("bank/all.csv", payload)], nested=True),
                                    monkeypatch)
    shown = upload(client, cid, payload, legacy=legacy)
    # The user confirmed a preview in which nothing would be booked.
    assert (shown["table_summary"]["accepted"], shown["table_summary"]["unresolved"]) == (0, 2)
    withdraw(client, cid, held_job)
    batches = database.q("select id from batches where case_id=? order by id", [cid])
    assert written(database, cid, shown) == ([], 0, 0)
    start(client, cid, shown, legacy=legacy)
    assert_asks_for_a_new_preview(settle(client, cid, shown, legacy=legacy))
    assert written(database, cid, shown) == ([], 0, 0)
    assert database.q("select id from batches where case_id=? order by id", [cid]) == batches
    # Confirming the same stale preview again changes nothing either.
    start(client, cid, shown, legacy=legacy)
    assert_asks_for_a_new_preview(settle(client, cid, shown, legacy=legacy))
    assert written(database, cid, shown) == ([], 0, 0)
    # A refreshed preview shows the two rows and its confirmation books them.
    current = refresh(client, cid, shown, legacy=legacy)
    assert (current["table_summary"]["accepted"], current["table_summary"]["unresolved"]) == (2, 0)
    start(client, cid, current, legacy=legacy)
    job = settle(client, cid, current, legacy=legacy)
    assert (job["stage"], job["result"]["ok"]) == ("done", 2)
    assert sorted((row["amount"], row["currency"]) for row in case_flows(database, cid)) == [
        (Decimal("1.23"), "CNY"), (Decimal("4.56"), "CNY")]
    assert [record["reason_code"] for record in source_records(client, cid, current["import_id"])
            if record["source_row"] > 2] == ["transaction_valid"] * 2


def test_a_source_committed_after_the_preview_still_holds_rows_without_a_new_preview(
        client, database, make_case, monkeypatch):
    # The recheck in the write transaction may only book less than was shown.
    cid = make_case("Synthetic confirmation before a holding source")
    payload = csv_data(ALL_CURRENCIES)
    shown = upload(client, cid, payload, legacy=False)
    assert (shown["table_summary"]["accepted"], shown["table_summary"]["unresolved"]) == (2, 0)
    held_under_v4(client, database, cid, archive_bytes([("bank/all.csv", payload)], nested=True), monkeypatch)
    start(client, cid, shown, legacy=False)
    job = settle(client, cid, shown, legacy=False)
    assert (job["stage"], job["result"]["ok"]) == ("done", 0)
    assert case_flows(database, cid) == []
    assert [record["reason_code"] for record in source_records(client, cid, shown["import_id"])
            if record["source_row"] > 2] == ["conflicting_field"] * 2


def test_an_unchanged_history_still_commits_the_confirmed_holds(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic unchanged history")
    payload = csv_data(ALL_CURRENCIES)
    held_under_v4(client, database, cid, archive_bytes([("bank/all.csv", payload)], nested=True), monkeypatch)
    shown = upload(client, cid, payload, legacy=False)
    assert (shown["table_summary"]["accepted"], shown["table_summary"]["unresolved"]) == (0, 2)
    start(client, cid, shown, legacy=False)
    job = settle(client, cid, shown, legacy=False)
    assert (job["stage"], job["result"]["ok"]) == ("done", 0)
    assert case_flows(database, cid) == []


@pytest.mark.parametrize("unbound", [False, True])
def test_a_confirmation_without_a_history_binding_is_refused_once_the_case_has_stored_sources(
        client, database, make_case, monkeypatch, unbound):
    """A ready session from before the binding, or a preview made without a case."""
    cid = make_case("Synthetic confirmation without a binding")
    payload = csv_data(ALL_CURRENCIES)
    _held, held_job = held_under_v4(client, database, cid, archive_bytes([("bank/all.csv", payload)], nested=True),
                                    monkeypatch)
    if unbound:
        response = client.post("/api/import/preview", files={"file": ("standalone.csv", payload)})
        assert response.status_code == 200, response.text
        shown = response.json()
    else:
        shown = upload(client, cid, payload, legacy=False)
        assert (shown["table_summary"]["accepted"], shown["table_summary"]["unresolved"]) == (0, 2)
        stored = json.loads(database.q_raw("select request_json from import_sessions where import_id=?",
                                           [shown["import_id"]])[0]["request_json"])
        assert stored.pop("_history_admission_v1")
        database.x("update import_sessions set request_json=? where import_id=?",
                   [json.dumps(stored, ensure_ascii=False), shown["import_id"]])
    withdraw(client, cid, held_job)
    start(client, cid, shown, legacy=unbound)
    assert_asks_for_a_new_preview(settle(client, cid, shown, legacy=unbound))
    assert written(database, cid, shown) == ([], 0, 0)
    current = refresh(client, cid, shown, legacy=unbound)
    assert (current["table_summary"]["accepted"], current["table_summary"]["unresolved"]) == (2, 0)
    start(client, cid, current, legacy=unbound)
    job = settle(client, cid, current, legacy=unbound)
    assert (job["stage"], job["result"]["ok"]) == ("done", 2)
    assert sorted((row["amount"], row["currency"]) for row in case_flows(database, cid)) == [
        (Decimal("1.23"), "CNY"), (Decimal("4.56"), "CNY")]


def test_a_confirmation_without_a_history_binding_commits_into_a_case_without_stored_sources(
        client, database, make_case):
    cid = make_case("Synthetic first source without a binding")
    response = client.post("/api/import/preview", files={"file": ("standalone.csv", csv_data(ALL_CURRENCIES))})
    assert response.status_code == 200, response.text
    shown = response.json()
    start(client, cid, shown, legacy=True)
    job = settle(client, cid, shown, legacy=True)
    assert (job["stage"], job["result"]["ok"]) == ("done", 2)
