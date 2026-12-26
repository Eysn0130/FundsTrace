"""Exact CSV bytes may change containers without changing their stored facts.

The same bytes arriving in another carrier replay the registered physical
rows: the same member path, or the ordinary standalone CSV of those bytes,
at the same physical row with unchanged stored facts. Each registered flow
is replayed once. A further comparable row (a repeated physical row, a copy
under another member path, another interpretation of the same row) is never
promoted into new money: it supports the one observation when its own cells
prove that, and otherwise stays pending with its original kept.
"""
import base64
import csv
from datetime import datetime
from decimal import Decimal
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from app import case_packages, feedback_import, importer, table_archive, table_import
from app.services import import_posting_overlap, imports
from test_archive_profile_upgrade import COLUMNS, transaction
from test_automatic_table_import import preview
from test_feedback_import_api import complete
from test_feedback_package import _archive, _members, _mutate
from test_table_contract_lifecycle import source_records
from test_table_currency_region_lifecycle import receipt, source_snapshot
from test_table_write_integrity import persisted


def csv_bytes(rows):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(COLUMNS)
    writer.writerows([[row.get(column, "") for column in COLUMNS] for row in rows])
    return output.getvalue().encode("gb18030")


def archive_bytes(members, *, nested=False):
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, data in members:
            archive.writestr(path, data)
    if not nested:
        return result.getvalue()
    outer = io.BytesIO()
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("synthetic-envelope.zip", result.getvalue())
    return outer.getvalue()


def ingest(client, cid, data, filename):
    view = preview(client, cid, data, filename)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    return view, job


def case_flows(database, cid):
    return database.q_raw("select * from flows where case_id=? order by id", [cid])


def assert_pending(record, reason="conflicting_field"):
    """A comparable original row without proof: kept and reported, never money."""
    assert (record["disposition"], record["reason_code"], record["flow_id"]) == (
        "unresolved", reason, None)
    assert record["details"]["counterparty_basis"] == import_posting_overlap.BASIS
    assert record["details"]["financial_effect"] == "undetermined"
    assert reason in record["details"]["validation_issues"].split(",")


def supporting_sources(client, cid, flow_id):
    response = client.get(f"/api/v1/cases/{cid}/flows/{flow_id}/sources", params={"page_size": 100})
    assert response.status_code == 200, response.text
    return [item["source_id"] for item in response.json()["items"]]


@pytest.mark.parametrize("nested", [False, True], ids=["flat", "nested"])
def test_exact_csv_bytes_in_renamed_zip_member_reuse_standalone_flow_ids(
        client, database, make_case, nested):
    cid = make_case("Synthetic exact-byte container identity")
    payload = csv_bytes([
        transaction("SYN-ONE1", "SYN-ONE1", "123.45"),
        transaction("SYN-TWO1", "SYN-TWO1", "2.03", **{"交易时间": "2026-01-02 10:00:00"}),
        transaction("SYN-THREE1", "SYN-THREE1", "4.56", **{"交易时间": "2026-01-03 10:00:00", "交易币种": "USD"}),
    ])
    first, first_job = ingest(client, cid, payload, "standalone.csv")
    assert (first_job["result"]["ok"], first_job["result"]["rows_dup"]) == (3, 0)
    before = case_flows(database, cid)
    frozen = source_snapshot(database, cid, first["import_id"])
    content = archive_bytes([("bank/transactions-001.csv", payload)], nested=nested)
    second, second_job = ingest(client, cid, content, "feedback.zip")
    assert (second_job["result"]["ok"], second_job["result"]["rows_dup"]) == (0, 3)
    assert case_flows(database, cid) == before
    assert database.q_raw("select currency,sum(amount) amount from flows where case_id=? group by currency order by currency", [cid]) == [
        {"currency": "CNY", "amount": Decimal("125.48")}, {"currency": "USD", "amount": Decimal("4.56")}]
    assert source_snapshot(database, cid, first["import_id"]) == frozen
    assert receipt(client, cid, first["import_id"]) == first_job["result"]
    records = source_records(client, cid, second["import_id"])
    path = ("synthetic-envelope.zip/" if nested else "") + "bank/transactions-001.csv"
    digest = hashlib.sha256(payload).hexdigest()
    assert [record["member_path"] for record in records] == [path] * 3
    assert [record["source_row"] for record in records] == [2, 3, 4]
    assert [record["disposition"] for record in records] == ["duplicate"] * 3
    assert [record["record_key"] for record in records] == [table_import.record_key(path, digest, row) for row in (2, 3, 4)]
    assert {int(record["flow_id"]) for record in records} == {row["id"] for row in before}


@pytest.mark.parametrize("nested", [False, True], ids=["flat", "nested"])
@pytest.mark.parametrize("archive_first", [False, True], ids=["csv-first", "archive-first"])
def test_exact_bytes_container_orders_and_replays_do_not_readd_money(
        client, database, make_case, nested, archive_first):
    cid = make_case("Synthetic container order and repeat")
    payload = csv_bytes([transaction("SYN-SAME1", "SYN-SAME1", "1.23")])
    content = archive_bytes([("bank/reply.csv", payload)], nested=nested)
    materials = [(payload, "synthetic.csv"), (content, "synthetic.zip")]
    if archive_first:
        materials.reverse()
    first, first_job = ingest(client, cid, *materials[0])
    assert (first_job["result"]["ok"], first_job["result"]["rows_dup"]) == (1, 0)
    before, frozen = case_flows(database, cid), source_snapshot(database, cid, first["import_id"])
    second, second_job = ingest(client, cid, *materials[1])
    assert (second_job["result"]["ok"], second_job["result"]["rows_dup"]) == (0, 1)
    for data, filename in materials:
        _, repeated = ingest(client, cid, data, "repeat-" + filename)
        assert (repeated["result"]["ok"], repeated["result"]["rows_dup"]) == (0, 1)
    assert case_flows(database, cid) == before
    assert source_snapshot(database, cid, first["import_id"]) == frozen
    assert receipt(client, cid, first["import_id"]) == first_job["result"]
    assert int(source_records(client, cid, second["import_id"])[0]["flow_id"]) == before[0]["id"]


def test_folded_csv_physical_rows_each_replay_their_flow_in_an_archive(
        client, database, make_case):
    cid = make_case("Synthetic folded standalone physical rows")
    row = transaction("SYN-TWICE1", "SYN-TWICE1", "1.23")
    payload = csv_bytes([row, dict(row)])
    first, initial = ingest(client, cid, payload, "standalone.csv")
    assert (initial["result"]["ok"], initial["result"]["rows_dup"]) == (1, 1)
    before = case_flows(database, cid)
    frozen = source_snapshot(database, cid, first["import_id"])
    content = archive_bytes([("bank/two-physical-rows.csv", payload)], nested=True)
    second, replayed = ingest(client, cid, content, "synthetic.zip")
    # The same bytes in another carrier replay each registered physical row:
    # the repeated row is registered on the one flow too, so it is that row
    # again, a duplicate, never a second 1.23 (review of df74368, L3;
    # formerly held as pending).
    assert (replayed["result"]["ok"], replayed["result"]["rows_dup"]) == (0, 2)
    assert case_flows(database, cid) == before
    assert sum(row["amount"] for row in before) == Decimal("1.23")
    records = source_records(client, cid, second["import_id"])
    assert [record["source_row"] for record in records] == [2, 3]
    assert [record["disposition"] for record in records] == ["duplicate", "duplicate"]
    assert [int(record["flow_id"]) for record in records] == [before[0]["id"]] * 2
    for data, filename, expected in [(payload, "repeat.csv", (0, 2)), (content, "repeat.zip", (0, 2))]:
        _, repeated = ingest(client, cid, data, filename)
        assert (repeated["result"]["ok"], repeated["result"]["rows_dup"]) == expected
    assert case_flows(database, cid) == before
    assert source_snapshot(database, cid, first["import_id"]) == frozen
    assert receipt(client, cid, first["import_id"]) == initial["result"]


def balance_chain():
    """One 1.23 debit printed twice, then a 1.00 debit: 100.00 -> 98.77 -> 97.77."""
    printed = transaction("SYN-CHAIN-A1", "SYN-CHAIN-A1", "1.23", **{"交易余额": "98.77"})
    return [printed, dict(printed), transaction("SYN-CHAIN-B1", "SYN-CHAIN-B1", "1.00", **{
        "交易余额": "97.77", "交易时间": "2026-01-01 10:05:00"})]


@pytest.mark.parametrize("standalone_first", [True, False], ids=["csv-first", "archive-only"])
def test_archive_never_adds_money_that_the_balance_column_of_the_same_rows_refutes(
        client, database, make_case, standalone_first):
    """Counterexample that keeps the repeated row out of the money.

    The running balance leaves 2.23 between 100.00 and 97.77, and the second
    identical row repeats 98.77, so it cannot be another 1.23 debit. Counting
    each physical archive row separately recorded 3.46 for these bytes.
    """
    cid = make_case("Synthetic balance chain with a repeated row")
    payload = csv_bytes(balance_chain())
    proved = Decimal("100.00") - Decimal("97.77")
    if standalone_first:
        _, standalone = ingest(client, cid, payload, "standalone.csv")
        assert (standalone["result"]["ok"], standalone["result"]["rows_dup"]) == (2, 1)
        assert sum(row["amount"] for row in case_flows(database, cid)) == proved
    before = case_flows(database, cid)
    view, job = ingest(client, cid, archive_bytes([("bank/chain.csv", payload)]), "chain.zip")
    records = source_records(client, cid, view["import_id"])
    assert [record["source_row"] for record in records] == [2, 3, 4]
    if standalone_first:
        # Review of df74368, L3: the archive is the same bytes, so the reprint row replays the flow it
        # is registered on as a copy, as every other row does (formerly held as pending).
        assert (job["result"]["ok"], job["result"]["rows_dup"]) == (0, 3)
        assert [record["disposition"] for record in records] == ["duplicate", "duplicate", "duplicate"]
        assert [int(records[index]["flow_id"]) for index in (0, 2)] == [row["id"] for row in before]
        assert records[1]["flow_id"] == records[0]["flow_id"]
        assert case_flows(database, cid) == before
    else:
        # Ruling D3: the same balance after the movement proves the second row a reprint, one 1.23,
        # as the standalone table reads it (above). Review of 3beacb1 (H-a): the former guard on
        # alternate column readings no longer holds two rows of one member D3 decides, so the
        # archive counts what the table counts (formerly both rows pending, only the 1.00).
        assert (job["result"]["ok"], job["result"]["rows_dup"]) == (2, 1)
        assert [record["disposition"] for record in records] == ["imported", "duplicate", "imported"]
        assert sorted(row["amount"] for row in case_flows(database, cid)) == [Decimal("1.00"), Decimal("1.23")]
    assert sum(row["amount"] for row in case_flows(database, cid)) <= proved


def test_rows_promoted_before_the_posting_guard_stay_replayable_in_both_carriers(
        client, database, make_case, monkeypatch):
    cid = make_case("Synthetic promotion registered before the posting guard")
    row = transaction("SYN-PROMOTED", "SYN-PROMOTED", "1.23")
    payload = csv_bytes([row, dict(row)])
    content = archive_bytes([("bank/two-physical-rows.csv", payload)], nested=True)
    with monkeypatch.context() as earlier:
        # Recreate a case in which an earlier release folded the standalone
        # rows and then promoted the repeated archive row to its own flow.
        earlier.setattr(import_posting_overlap, "held_rows", lambda *args, **options: set())
        first, initial = ingest(client, cid, payload, "standalone.csv")
        second, promoted = ingest(client, cid, content, "synthetic.zip")
    assert (initial["result"]["ok"], initial["result"]["rows_dup"]) == (1, 1)
    assert (promoted["result"]["ok"], promoted["result"]["rows_dup"]) == (1, 1)
    rows = case_flows(database, cid)
    assert len(rows) == 2 and sum(row["amount"] for row in rows) == Decimal("2.46")
    frozen = [source_snapshot(database, cid, view["import_id"]) for view in (first, second)]
    # Registered facts are history: the same bytes neither add to them nor
    # are left pending, in either carrier.
    for data, filename in [(payload, "repeat.csv"), (content, "repeat.zip")]:
        view, repeated = ingest(client, cid, data, filename)
        assert (repeated["result"]["ok"], repeated["result"]["rows_dup"]) == (0, 2)
        records = source_records(client, cid, view["import_id"])
        assert [record["disposition"] for record in records] == ["duplicate", "duplicate"]
        assert {int(record["flow_id"]) for record in records} <= {row["id"] for row in rows}
    replayed = source_records(client, cid, view["import_id"])
    assert [int(record["flow_id"]) for record in replayed] == [row["id"] for row in rows]
    assert case_flows(database, cid) == rows
    assert [source_snapshot(database, cid, view["import_id"]) for view in (first, second)] == frozen
    assert receipt(client, cid, first["import_id"]) == initial["result"]
    assert receipt(client, cid, second["import_id"]) == promoted["result"]


def test_archive_rows_registered_before_the_posting_guard_replay_their_own_flows(
        client, database, make_case, monkeypatch):
    cid = make_case("Synthetic archive registered before the posting guard")
    row = transaction("SYN-EARLIER", "SYN-EARLIER", "1.23")
    payload = csv_bytes([row, dict(row)])
    content = archive_bytes([("bank/earlier.csv", payload)])
    with monkeypatch.context() as earlier:
        # Recreate a source registered when each physical archive row was its own flow.
        earlier.setattr(import_posting_overlap, "held_rows", lambda *args, **options: set())
        first, registered = ingest(client, cid, content, "earlier.zip")
    assert (registered["result"]["ok"], registered["result"]["rows_dup"]) == (2, 0)
    before = case_flows(database, cid)
    frozen = source_snapshot(database, cid, first["import_id"])
    # Historical flows are not rewritten, and the same archive is not left
    # pending: each row replays the flow registered for its exact record.
    view, repeated = ingest(client, cid, content, "repeat.zip")
    assert (repeated["result"]["ok"], repeated["result"]["rows_dup"]) == (0, 2)
    records = source_records(client, cid, view["import_id"])
    assert [record["disposition"] for record in records] == ["duplicate", "duplicate"]
    assert [int(record["flow_id"]) for record in records] == [row["id"] for row in before]
    assert case_flows(database, cid) == before
    # The standalone CSV of those bytes arrives later: its rows are the
    # registered physical rows and fold into them, neither pending nor new.
    later, standalone = ingest(client, cid, payload, "later.csv")
    assert (standalone["result"]["ok"], standalone["result"]["rows_dup"]) == (0, 2)
    assert [record["disposition"] for record in source_records(client, cid, later["import_id"])] == ["duplicate"] * 2
    assert case_flows(database, cid) == before
    assert source_snapshot(database, cid, first["import_id"]) == frozen
    assert receipt(client, cid, first["import_id"]) == registered["result"]


def test_two_archive_paths_with_identical_bytes_reuse_each_old_flow_at_most_once_without_new_money(
        client, database, make_case):
    cid = make_case("Synthetic same bytes in two archive paths")
    payload = csv_bytes([transaction("SYN-PATHS1", "SYN-PATHS1", "1.23")])
    first, _ = ingest(client, cid, payload, "standalone.csv")
    old_flow = case_flows(database, cid)[0]
    frozen = source_snapshot(database, cid, first["import_id"])
    content = archive_bytes([("bank/first.csv", payload), ("bank/second.csv", payload)])
    view, result = ingest(client, cid, content, "two-paths.zip")
    # One file saved under two paths states one posting. The first path
    # replays the standalone flow; the copy may not become a second 1.23.
    # Codex recheck of 99d0198, item 3 (ruling 2026-12-04): a member
    # byte-identical to another member is that original uploaded again and
    # replays its physical row too (formerly held as pending).
    assert (result["result"]["ok"], result["result"]["rows_dup"]) == (0, 2)
    records = source_records(client, cid, view["import_id"])
    assert [record["member_path"] for record in records] == ["bank/first.csv", "bank/second.csv"]
    assert [record["disposition"] for record in records] == ["duplicate", "duplicate"]
    assert len({record["record_key"] for record in records}) == 2
    assert [int(record["flow_id"]) for record in records] == [old_flow["id"]] * 2
    # The first path is the standalone original uploaded again and says so; the second names the sheet of the same
    # upload it lists again (one whole table printed twice is one table).
    first_reason, second_reason = (record["details"]["reason"] for record in records)
    assert import_posting_overlap.COPY_NOTE in first_reason and "是同一张表再列一遍" in second_reason
    assert case_flows(database, cid) == [old_flow]
    _, repeated = ingest(client, cid, content, "repeat.zip")
    assert (repeated["result"]["ok"], repeated["result"]["rows_dup"]) == (0, 2)
    assert case_flows(database, cid) == [old_flow]
    assert source_snapshot(database, cid, first["import_id"]) == frozen


def test_equal_facts_from_different_csv_bytes_support_one_observation_by_their_own_cells(
        client, database, make_case):
    cid = make_case("Synthetic different bytes equal fields")
    payload = csv_bytes([transaction("SYN-EQUAL1", "SYN-EQUAL1", "1.23")])
    changed = payload.replace(b"\r\n", b"\n")
    assert changed != payload
    first, _ = ingest(client, cid, payload, "standalone.csv")
    old_flow = case_flows(database, cid)[0]
    frozen = source_snapshot(database, cid, first["import_id"])
    content = archive_bytes([("bank/same-fields.csv", changed)], nested=True)
    view, result = ingest(client, cid, content, "different-bytes.zip")
    # Other bytes have no byte identity and gain no standalone fallback. The
    # same posting was counted as a second 1.23; now the row's own cells equal
    # the registered row and its number is exclusive in both originals, so it
    # is another source of the one observation.
    assert (result["result"]["ok"], result["result"]["rows_dup"]) == (0, 1)
    records = source_records(client, cid, view["import_id"])
    assert records[0]["disposition"] == "duplicate" and int(records[0]["flow_id"]) == old_flow["id"]
    assert import_posting_overlap.SUPPORT_NOTE in records[0]["details"]["reason"]
    assert case_flows(database, cid) == [old_flow]
    assert source_records(client, cid, first["import_id"])[0]["flow_id"] == str(old_flow["id"])
    assert source_snapshot(database, cid, first["import_id"]) == frozen
    assert sorted(supporting_sources(client, cid, old_flow["id"])) == sorted([first["import_id"], view["import_id"]])


def test_equal_facts_from_different_csv_bytes_without_an_exclusive_number_are_one_posting(
        client, database, make_case):
    cid = make_case("Synthetic different bytes without a number")
    payload = csv_bytes([transaction("", "", "1.23")])
    changed = payload.replace(b"\r\n", b"\n")
    first, _ = ingest(client, cid, payload, "standalone.csv")
    old_flow = case_flows(database, cid)[0]
    view, result = ingest(client, cid, archive_bytes([("bank/same-fields.csv", changed)]), "different-bytes.zip")
    # Every cell of the row is alike, its balance and second included: the other export's row is this one again
    # (ruling of 2026-12-24), and there is no second 1.23.
    assert (result["result"]["ok"], result["result"]["rows_dup"]) == (0, 1)
    assert source_records(client, cid, view["import_id"])[0]["disposition"] == "duplicate"
    assert case_flows(database, cid) == [old_flow]
    assert sorted(supporting_sources(client, cid, old_flow["id"])) == sorted([first["import_id"], view["import_id"]])


def test_archive_to_archive_renamed_path_supports_one_observation_and_survives_the_first_withdrawal(
        client, database, make_case):
    cid = make_case("Synthetic archive path occurrences")
    payload = csv_bytes([transaction("SYN-ARCHIVE1", "SYN-ARCHIVE1", "1.23")])
    first_data = archive_bytes([("bank/first.csv", payload)])
    first, first_job = ingest(client, cid, first_data, "first.zip")
    before = case_flows(database, cid)
    second_data = archive_bytes([("bank/second.csv", payload)])
    second, result = ingest(client, cid, second_data, "second.zip")
    # A renamed member is neither the exact archive identity nor a standalone
    # CSV, so no path fallback applies. The identical bytes were counted as a
    # second 1.23; the row's own cells now support the one observation.
    assert (result["result"]["ok"], result["result"]["rows_dup"]) == (0, 1)
    assert case_flows(database, cid) == before
    record = source_records(client, cid, second["import_id"])[0]
    assert record["member_path"] == "bank/second.csv" and record["disposition"] == "duplicate"
    assert record["flow_id"] == source_records(client, cid, first["import_id"])[0]["flow_id"] == str(before[0]["id"])
    # Item 3 (ruling 2026-12-04): byte-identical to the registered member, so it replays that
    # physical row as the same original uploaded again, and says so (formerly its own cells' support
    # note; review of 8fd8bad, L2).
    assert import_posting_overlap.COPY_NOTE in record["details"]["reason"]
    for data in (first_data, second_data):
        repeated = ingest(client, cid, data, "repeat.zip")[1]["result"]
        assert (repeated["ok"], repeated["rows_dup"]) == (0, 1)
    assert case_flows(database, cid) == before
    assert len(supporting_sources(client, cid, before[0]["id"])) == 4
    response = client.delete(f"/api/batches/{first_job['result']['batch_id']}", params={"case_id": cid})
    assert response.status_code == 200, response.text
    # The observation moves to a remaining source's batch; its facts stay.
    assert [{**row, "batch_id": None} for row in case_flows(database, cid)] == [{**row, "batch_id": None} for row in before]
    assert first["import_id"] not in supporting_sources(client, cid, before[0]["id"])
    assert second["import_id"] in supporting_sources(client, cid, before[0]["id"])


@pytest.mark.parametrize("filename", ["standalone.txt", "standalone.tsv", "standalone", "standalone.CSV", "standalone.TsV"])
def test_existing_csv_reader_extensions_supply_same_bytes_fallback(client, database, make_case, filename):
    cid = make_case("Synthetic existing CSV reader extensions")
    payload = csv_bytes([transaction("SYN-EXT1", "SYN-EXT1", "1.23")])
    _, first = ingest(client, cid, payload, filename)
    assert first["result"]["ok"] == 1
    before = case_flows(database, cid)
    content = archive_bytes([("bank/reply.csv", payload)])
    _, second = ingest(client, cid, content, "synthetic.zip")
    assert (second["result"]["ok"], second["result"]["rows_dup"]) == (0, 1)
    assert case_flows(database, cid) == before


def test_legacy_excel_labelled_format4_source_stays_readable_but_cannot_supply_csv_fallback(
        client, database, make_case, tmp_path):
    cid = make_case("Synthetic compatible old Excel source metadata")
    payload = csv_bytes([transaction("SYN-OLD-EXCEL1", "SYN-OLD-EXCEL1", "1.23")])
    ingest(client, cid, payload, "standalone.csv")
    package = _members(case_packages.export_package(cid)[0])
    # Historical format 4 permits this combination. Keeping it readable does
    # not authorize treating its source as an ordinary standalone CSV.
    _mutate(package, "import_sources", "update entries set filename='legacy.xlsx',sheet='Workbook'", tmp_path)
    response = client.post("/api/cases/import", files={"file": ("legacy.fundcase", _archive(package))})
    assert response.status_code == 200, response.text
    restored = response.json()["case_id"]
    before = case_flows(database, restored)
    assert len(before) == 1
    old_source = database.q_raw("select source_id,filename,sheet from import_sources where case_id=?", [restored])[0]
    assert (old_source["filename"], old_source["sheet"]) == ("legacy.xlsx", "Workbook")
    frozen = source_snapshot(database, restored, old_source["source_id"])
    content = archive_bytes([("bank/renamed.csv", payload)])
    view, job = ingest(client, restored, content, "synthetic.zip")
    # No fallback links the labelled source, and its original row cannot be read back. The stored flow itself, alike in
    # every field with its number, second and balance, says the row is that posting again: no second 1.23.
    assert (job["result"]["ok"], job["result"]["rows_dup"]) == (0, 1)
    assert case_flows(database, restored) == before
    assert source_records(client, restored, view["import_id"])[0]["flow_id"] == str(before[0]["id"])
    assert sorted(supporting_sources(client, restored, before[0]["id"])) == sorted(
        [old_source["source_id"], view["import_id"]])
    assert source_snapshot(database, restored, old_source["source_id"]) == frozen


@pytest.mark.parametrize("archive_profile", ["funds-trace-table-archive-v3", "funds-trace-table-archive-v4"],
                         ids=["frozen-v3", "default-v4"])
def test_equal_sha_and_position_with_advanced_mapping_cannot_reuse_changed_full_facts(
        client, database, make_case, monkeypatch, archive_profile):
    from test_archive_profile_upgrade import frozen_preview
    from test_table_mapping_coverage import coverage

    cid = make_case("Synthetic advanced mapping standalone fallback")
    payload = csv_bytes([transaction("SYN-MAPPING1", "SYN-MAPPING1", "1.23", **{
        "摘要说明": "Synthetic source summary", "IP地址": "Synthetic alternate mapped summary"})])
    view = preview(client, cid, payload, "standalone.csv")
    response = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview", json={
        "mode": view["mode"], "mapping": {**view["mapping"], "summary": "IP地址"}})
    assert response.status_code == 200, response.text
    first = complete(client, cid, response.json())
    assert first["stage"] == "done" and first["result"]["ok"] == 1
    before = case_flows(database, cid)
    frozen = source_snapshot(database, cid, view["import_id"])
    assert before[0]["summary"] == "Synthetic alternate mapped summary"
    content = archive_bytes([("bank/original.csv", payload)], nested=True)
    current = frozen_preview(client, cid, content, monkeypatch, archive_profile)
    assert current["table_summary"]["profile"] == archive_profile
    second = complete(client, cid, current)
    assert second["stage"] == "done", second
    after = case_flows(database, cid)
    records = source_records(client, cid, current["import_id"])
    assert len(records) == 1 and records[0]["source_row"] == 2
    # One physical row cannot be two payments. The summary moves no money (ruling of 2026-12-24), so either
    # profile finds the registered 1.23 again and neither leaves a gap.
    assert (second["result"]["ok"], second["result"]["rows_dup"]) == (0, 1)
    assert after == before
    assert (records[0]["disposition"], records[0]["flow_id"]) == ("duplicate", str(before[0]["id"]))
    gap = coverage(client, cid)
    assert gap["unresolved_records"] == 0 and gap["financial_interpretation_complete"] is True
    assert source_snapshot(database, cid, view["import_id"]) == frozen
    assert receipt(client, cid, view["import_id"]) == first["result"]


@pytest.mark.parametrize("archive_profile", ["funds-trace-table-archive-v3", "funds-trace-table-archive-v4"],
                         ids=["frozen-v3", "default-v4"])
def test_one_physical_row_under_another_number_and_own_account_waits(client, database, make_case, monkeypatch, archive_profile):
    from test_archive_profile_upgrade import frozen_preview

    cid = make_case("Synthetic number and own account")
    payload = csv_bytes([transaction("SYN-FULL-FACTS1", "SYN-FULL-FACTS1", "1.23")])
    ingest(client, cid, payload, "standalone.csv")
    database.x("update flows set trade_no='SYN-CHANGED2',self_account='SYN-THIRD-PARTY' where case_id=?", [cid])
    before = case_flows(database, cid)
    view = frozen_preview(client, cid, archive_bytes([("bank/full-facts.csv", payload)]), monkeypatch, archive_profile)
    second = complete(client, cid, view)
    assert (second["result"]["ok"], second["result"]["rows_dup"]) == (0, 0)
    assert case_flows(database, cid) == before
    assert [record["disposition"] for record in source_records(client, cid, view["import_id"])] == ["unresolved"]


@pytest.mark.parametrize("archive_profile", ["funds-trace-table-archive-v3", "funds-trace-table-archive-v4"],
                         ids=["frozen-v3", "default-v4"])
@pytest.mark.parametrize("field,value", [
    ("trade_no", "SYN-CHANGED2"), ("trade_time", datetime(2026, 1, 1, 10, 0, 1)),
    ("payer_name", "Synthetic changed payer"), ("payer_account", "SYN-CHANGED-PAYER"),
    ("payer_bank", "Synthetic changed payer bank"), ("payee_name", "Synthetic changed payee"),
    ("payee_account", "SYN-CHANGED-PAYEE"), ("payee_bank", "Synthetic changed payee bank"),
    ("amount", "9.99"), ("balance", "99.99"), ("currency", "USD"),
    ("summary", "Synthetic changed summary"), ("channel", "SYN-CHANGED-CHANNEL"),
    ("self_account", "SYN-THIRD-PARTY"), ("self_name", "Synthetic changed owner"),
])
def test_standalone_fallback_compares_every_stored_fact_and_both_self_identity_fields(
        client, database, make_case, monkeypatch, field, value, archive_profile):
    from test_archive_profile_upgrade import frozen_preview
    from test_table_mapping_coverage import coverage

    cid = make_case("Synthetic controlled historical fact boundary")
    payload = csv_bytes([transaction("SYN-FULL-FACTS1", "SYN-FULL-FACTS1", "1.23")])
    first, initial = ingest(client, cid, payload, "standalone.csv")
    old_id = case_flows(database, cid)[0]["id"]
    # Controlled historical storage isolates the fallback comparison. The
    # journal identity/SHA stays untouched; this is not a claimed bank record.
    database.x(f"update flows set {field}=? where case_id=? and id=?", [value, cid, old_id])
    before = case_flows(database, cid)
    frozen = source_snapshot(database, cid, first["import_id"])
    content = archive_bytes([("bank/full-facts.csv", payload)])
    view = frozen_preview(client, cid, content, monkeypatch, archive_profile)
    assert view["table_summary"]["profile"] == archive_profile
    second = complete(client, cid, view)
    assert second["stage"] == "done", second
    after = case_flows(database, cid)
    records = source_records(client, cid, view["import_id"])
    assert len(records) == 1 and records[0]["source_row"] == 2
    # The clock, amount, currency and the account's own side say which money moved: a stored fact changed there leaves
    # nothing for frozen v3 to compare with. The number, the balance and the own account are what proves one payment, and
    # two holder names on an own account that is no complete number are two books (`two_holders`), so a conflict there
    # waits: one physical row adds no second payment (docs/automatic-import.md, archive-v3). Every other fact is what one
    # bank prints and another leaves out: the row, with the number, second and balance of the registered payment, is that
    # payment again (ruling of 2026-12-24).
    comparable = field not in {"trade_time", "payer_account", "amount", "currency"}
    proves = field in {"trade_no", "balance", "self_account", "self_name"}
    if archive_profile == "funds-trace-table-archive-v3" and not comparable:
        assert (second["result"]["ok"], second["result"]["rows_dup"]) == (1, 0)
        assert len(after) == 2 and after[0] == before[0]
        assert int(records[0]["flow_id"]) != old_id
    elif comparable and not proves:
        assert (second["result"]["ok"], second["result"]["rows_dup"]) == (0, 1)
        assert after == before
        assert (records[0]["disposition"], int(records[0]["flow_id"])) == ("duplicate", old_id)
        assert coverage(client, cid)["unresolved_records"] == 0
    else:
        assert (second["result"]["ok"], second["result"]["rows_dup"]) == (0, 0)
        assert after == before
        assert (records[0]["disposition"], records[0]["reason_code"], records[0]["flow_id"]) == (
            "unresolved", "conflicting_field", None)
        assert records[0]["details"]["counterparty_basis"] == (
            import_posting_overlap.BASIS if field == "balance" or archive_profile == "funds-trace-table-archive-v3" and field == "self_account"
            else table_import.ARCHIVE_HISTORY_CONFLICT_BASIS)
        assert records[0]["details"]["financial_effect"] == "undetermined"
        assert "conflicting_field" in records[0]["details"]["validation_issues"].split(",")
        gap = coverage(client, cid)
        assert gap["unresolved_records"] > 0 and gap["financial_interpretation_complete"] is False
    assert source_snapshot(database, cid, first["import_id"]) == frozen
    assert receipt(client, cid, first["import_id"]) == initial["result"]


@pytest.mark.parametrize("stored", ["SYN-CHANGED1", "SYN-CHANGED", ""])
def test_a_new_archive_of_an_original_whose_stored_number_was_altered_waits(client, database, make_case, stored):
    cid = make_case("Synthetic altered number, current reading")
    payload = csv_bytes([transaction("SYN-FULL-FACTS1", "SYN-FULL-FACTS1", "1.23")])
    ingest(client, cid, payload, "standalone.csv")
    database.x("update flows set trade_no=? where case_id=?", [stored, cid])
    before = case_flows(database, cid)
    view, second = ingest(client, cid, archive_bytes([("bank/full-facts.csv", payload)]), "archive.zip")
    [record] = source_records(client, cid, view["import_id"])
    assert view["table_summary"]["profile"] == table_archive.PROFILE and case_flows(database, cid) == before
    assert (second["result"]["ok"], record["disposition"], record["reason_code"]) == (0, "unresolved", "conflicting_field")


@pytest.mark.parametrize("profile", [table_archive.REFERENCE_PROFILE, table_archive.CANCELLATION_PROFILE,
                                     table_archive.HEADER_PROFILE])
def test_a_session_of_a_frozen_archive_reader_waits_under_the_current_one(client, database, make_case, monkeypatch, profile):
    from test_archive_profile_upgrade import frozen_preview

    cid = make_case("Synthetic altered number, session of an old reader")
    payload = csv_bytes([transaction("SYN-FULL-FACTS1", "SYN-FULL-FACTS1", "1.23")])
    ingest(client, cid, payload, "standalone.csv")
    database.x("update flows set trade_no='SYN-CHANGED1' where case_id=?", [cid])
    before = case_flows(database, cid)
    view = frozen_preview(client, cid, archive_bytes([("bank/full-facts.csv", payload)]), monkeypatch, profile)
    # A session that old carries none of the later keys.
    where = "where import_id=?", [view["import_id"]]
    request = json.loads(database.q_raw("select request_json from import_sessions " + where[0], where[1])[0]["request_json"])
    for key in (imports.SOURCE_CURRENCY_INTERPRETATION_KEY, import_posting_overlap.POSTING_IDENTITY_KEY, imports.READINGS_KEY):
        request.pop(key, None)
    database.x("update import_sessions set request_json=? " + where[0], [json.dumps(request), *where[1]])
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    refused = client.post(base + "/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []})
    assert (refused.status_code, refused.json()["error"]["code"]) == (409, "preview_changed"), refused.text
    again = client.post(base + "/preview", json={"mode": view["mode"], "mapping": view["mapping"]})
    assert again.status_code == 200, again.text
    assert again.json()["table_summary"]["profile"] == table_archive.PROFILE
    second = complete(client, cid, again.json())
    [record] = source_records(client, cid, view["import_id"])
    assert case_flows(database, cid) == before
    assert (second["result"]["ok"], record["disposition"], record["reason_code"]) == (0, "unresolved", "conflicting_field")


def test_exact_archive_identity_reserves_its_old_flow_before_earlier_fallback_candidate(
        client, database, make_case):
    cid = make_case("Synthetic exact identity precedes fallback")
    payload = csv_bytes([transaction("SYN-PRIORITY1", "SYN-PRIORITY1", "1.23")])
    _, _ = ingest(client, cid, payload, "standalone.csv")
    original = case_flows(database, cid)[0]
    exact_content = archive_bytes([("bank/exact.csv", payload)])
    exact, old_job = ingest(client, cid, exact_content, "exact.zip")
    assert (old_job["result"]["ok"], old_job["result"]["rows_dup"]) == (0, 1)
    frozen = source_snapshot(database, cid, exact["import_id"])
    # The first member has only the new standalone identity. The later member
    # already owns the exact physical identity and must keep its old flow ID.
    combined = archive_bytes([("bank/new-first.csv", payload), ("bank/exact.csv", payload)])
    view, current = ingest(client, cid, combined, "combined.zip")
    # The earlier copy cannot take the flow away, and it is one more copy of
    # the same posting rather than a second 1.23. Item 3 (ruling 2026-12-04):
    # byte-identical members are the same original uploaded again, so the
    # earlier copy follows the same physical row (formerly held as pending).
    assert (current["result"]["ok"], current["result"]["rows_dup"]) == (0, 2)
    records = source_records(client, cid, view["import_id"])
    assert [record["member_path"] for record in records] == ["bank/new-first.csv", "bank/exact.csv"]
    assert [record["disposition"] for record in records] == ["duplicate", "duplicate"]
    assert [int(record["flow_id"]) for record in records] == [original["id"]] * 2
    assert case_flows(database, cid) == [original]
    assert source_snapshot(database, cid, exact["import_id"]) == frozen


def test_standalone_fallback_allocates_shared_old_flow_in_current_member_order(
        client, database, make_case):
    cid = make_case("Synthetic fallback current source order")
    payload_a = csv_bytes([transaction("SYN-ORDER1", "SYN-ORDER1", "1.23")])
    payload_b = payload_a.replace(b"\r\n", b"\n")
    assert payload_a != payload_b
    source_a, first = ingest(client, cid, payload_a, "a.csv")
    source_b, second = ingest(client, cid, payload_b, "b.csv")
    assert (first["result"]["ok"], second["result"]["ok"], second["result"]["rows_dup"]) == (1, 0, 1)
    old = case_flows(database, cid)[0]
    frozen_a = source_snapshot(database, cid, source_a["import_id"])
    frozen_b = source_snapshot(database, cid, source_b["import_id"])
    # Historical sources encountered A before B. Current physical occurrences
    # encounter B before A and must get the single available flow in that order.
    content = archive_bytes([("bank/B.csv", payload_b), ("bank/A.csv", payload_a)])
    view, job = ingest(client, cid, content, "ordered.zip")
    # The two standalone files were one flow. Their archive copies are still
    # one posting: each member is the same bytes as a registered file, so its
    # row replays the flow that file's row is registered on, and the later
    # member is not a second 1.23 (review of df74368, L3; formerly pending).
    assert (job["result"]["ok"], job["result"]["rows_dup"]) == (0, 2)
    records = source_records(client, cid, view["import_id"])
    assert [record["member_path"] for record in records] == ["bank/B.csv", "bank/A.csv"]
    assert [record["disposition"] for record in records] == ["duplicate", "duplicate"]
    assert [int(record["flow_id"]) for record in records] == [old["id"]] * 2
    assert case_flows(database, cid) == [old]
    assert source_snapshot(database, cid, source_a["import_id"]) == frozen_a
    assert source_snapshot(database, cid, source_b["import_id"]) == frozen_b


def test_standalone_identity_is_case_bound_and_never_links_to_another_case(client, database, make_case):
    first_case, other = make_case("Synthetic identity origin"), make_case("Synthetic isolated envelope")
    payload = csv_bytes([transaction("SYN-CASE1", "SYN-CASE1", "1.23")])
    first, _ = ingest(client, first_case, payload, "standalone.csv")
    before = case_flows(database, first_case)
    content = archive_bytes([("bank/reply.csv", payload)])
    second, result = ingest(client, other, content, "synthetic.zip")
    assert (result["result"]["ok"], result["result"]["rows_dup"]) == (1, 0)
    assert case_flows(database, first_case) == before
    record = source_records(client, other, second["import_id"])[0]
    assert int(record["flow_id"]) != before[0]["id"]
    assert client.get(f"/api/v1/cases/{other}/sources/{first['import_id']}/report").status_code == 404


def test_container_fallback_and_pending_copy_roll_back_together_after_late_journal_failure(
        client, database, make_case, monkeypatch):
    cid = make_case("Synthetic container fallback transaction")
    payload = csv_bytes([transaction("SYN-ROLLBACK1", "SYN-ROLLBACK1", "1.23")])
    first, first_job = ingest(client, cid, payload, "standalone.csv")
    before = persisted(database)
    content = archive_bytes([("bank/first.csv", payload), ("bank/second.csv", payload)])
    view = preview(client, cid, content, "synthetic.zip")
    write = database.insert_dataframe

    def fail_after_journal(table, frame, columns):
        result = write(table, frame, columns)
        if table == "import_records":
            raise RuntimeError("Synthetic D01 late journal rollback")
        return result

    with monkeypatch.context() as failure:
        failure.setattr(database, "insert_dataframe", fail_after_journal)
        failed = complete(client, cid, view)
    assert failed["stage"] == "error" and failed["result"] is None
    assert persisted(database) == before
    assert receipt(client, cid, first["import_id"]) == first_job["result"]
    retried = complete(client, cid, view)
    # Item 3 (ruling 2026-12-04): the byte-identical copy replays its physical row (formerly pending).
    assert retried["stage"] == "done" and (retried["result"]["ok"], retried["result"]["rows_dup"]) == (0, 2)
    records = source_records(client, cid, view["import_id"])
    assert [record["disposition"] for record in records] == ["duplicate", "duplicate"]
    # The copy under the second path is the same posting, not a second 1.23.
    assert [int(records[0]["flow_id"])] == [row["id"] for row in case_flows(database, cid)]


def low_level_material(kind):
    """Use real parsers to isolate the optional commit argument's boundary."""
    payload = csv_bytes([
        transaction("SYN-LOW-A1", "SYN-LOW-A1", "1.23"),
        transaction("SYN-LOW-B1", "SYN-LOW-B1", "2.03", **{"交易时间": "2026-01-02 10:00:00"}),
    ])
    if kind == "feedback":
        from test_feedback_import_api import archive, transaction as feedback_transaction

        raw = archive([feedback_transaction()])
        plan = feedback_import.parse(io.BytesIO(raw))
        mode, mapping, filename, row_kind = "B", feedback_import.MAPPING, "legacy-feedback.zip", "archive_record"
    elif kind == "ordinary":
        raw, filename = payload, "ordinary.csv"
        plan = table_import.parse(raw, suffix=".csv")
        mode, mapping, row_kind = plan["mode"], plan["mapping"], table_import.ROW_KIND
    else:
        raw = archive_bytes([("bank/low-level.csv", payload)])
        filename = "synthetic.zip"
        plan = table_archive.parse(io.BytesIO(raw))
        mode, mapping, row_kind = plan["mode"], plan["mapping"], table_import.ROW_KIND
    provenance = {
        "source_id": "a1" * 16, "filename": filename, "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw), "mode": mode, "mapping": mapping, "sheet": "",
        "parser_version": plan["profile"], "row_kind": row_kind,
    }
    keys = {index: table_import.record_key("table.csv", hashlib.sha256(payload).hexdigest(), index + 1)
            for index in (1, 2)}
    return filename, mode, plan["rows"], provenance, keys


@pytest.mark.parametrize("kind", ["ordinary", "feedback", "without-provenance"])
@pytest.mark.parametrize("empty", [False, True], ids=["populated-map", "empty-map"])
def test_standalone_identity_argument_is_not_available_to_other_commit_entrypoints(
        database, make_case, flow_row, kind, empty):
    cid = make_case("Synthetic internal argument source boundary")
    if kind == "without-provenance":
        filename, mode, rows, source = "synthetic.csv", "A", [flow_row()], None
    else:
        filename, mode, rows, source, _ = low_level_material(kind)
    keys = {} if empty else {row.get("_source_row", index): "b" * 64 for index, row in enumerate(rows, 1)}
    before = persisted(database)
    with pytest.raises(importer.ImportError):
        importer.commit_rows(filename, mode, rows, case_id=cid, provenance=source, standalone_csv_keys=keys)
    assert persisted(database) == before


@pytest.mark.parametrize("fault", [
    "missing", "extra", "boolean-position", "string-position", "float-position", "zero-position",
    "negative-position", "short-hash", "long-hash", "nonhex-hash", "uppercase-hash", "nonstring-hash", "not-a-map",
])
def test_archive_standalone_identity_argument_rejects_invalid_positions_or_keys_before_writes(
        database, make_case, fault):
    cid = make_case("Synthetic internal mapping shape boundary")
    filename, mode, rows, source, keys = low_level_material("archive")
    assert [row["_source_row"] for row in rows] == [1, 2]
    if fault == "missing":
        keys.pop(1)
    elif fault == "extra":
        keys[3] = "b" * 64
    elif fault.endswith("position"):
        position = {"boolean-position": True, "string-position": "1", "float-position": 1.0,
                    "zero-position": 0, "negative-position": -1}[fault]
        first = keys.pop(1)
        keys[position] = first
    elif fault == "not-a-map":
        keys = list(keys.items())
    else:
        keys[1] = {"short-hash": "a" * 63, "long-hash": "a" * 65, "nonhex-hash": "g" * 64,
                   "uppercase-hash": "A" * 64, "nonstring-hash": None}[fault]
    before = persisted(database)
    with pytest.raises(importer.ImportError):
        importer.commit_rows(filename, mode, rows, case_id=cid, provenance=source, standalone_csv_keys=keys)
    assert persisted(database) == before


RESTORE_CHILD = r'''
import base64,json,sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()/'tests'))
from app import db,table_import
db._start_ckpt=lambda:None
from app.main import app
from fastapi.testclient import TestClient
from test_table_container_identity import ingest
from test_folder_evidence import assert_unresolved_funds
data=json.load(sys.stdin)
fields=(*table_import.FLOW_FIELDS,'self_account','self_name')
def facts(client,cid):
    response=client.get(f'/api/v1/cases/{cid}/flows')
    assert response.status_code==200,response.text
    return sorted([{field:row[field] for field in fields} for row in response.json()['items']],
                  key=lambda row:json.dumps(row,sort_keys=True))
result=[]
with TestClient(app) as client:
    assert db.q_raw('select * from flows')==[]
    # "before" replays the restored standalone CSV by its bytes, "after" the
    # restored archive member by its exact path. Neither promotes the
    # repeated physical row into a second 1.23: it replays the one flow too
    # (review of df74368, L3).
    for key in ('before','after'):
        package=base64.b64decode(data[key])
        response=client.post('/api/cases/import',files={'file':('synthetic.fundcase',package)})
        assert response.status_code==200,response.text
        cid=response.json()['case_id']
        assert db.q_raw('select * from import_sessions where case_id=?',[cid])==[]
        for content,filename,expected in [(data['archive'],'restored.zip',(0,2)),(data['csv'],'repeat.csv',(0,2)),
                                          (data['archive'],'repeat.zip',(0,2))]:
            view,job=ingest(client,cid,base64.b64decode(content),filename)
            assert (job['result']['ok'],job['result']['rows_dup'])==expected
            if filename!='repeat.csv':
                records=client.get(f"/api/v1/cases/{cid}/sources/{view['import_id']}/report").json()['items']
                assert [(row['source_row'],row['disposition']) for row in records]==[(2,'duplicate'),(3,'duplicate')]
                assert records[1]['flow_id']==records[0]['flow_id']
        assert facts(client,cid)==data['expected']
        stats=client.get(f'/api/v1/cases/{cid}/stats').json()
        assert (stats['flows'],stats['amount_total']) == (1,'1.23')
        assert stats['amount_totals']==[{'currency':'CNY','amount':'1.23'}]
        assert_unresolved_funds(stats['funds'],1,[('CNY','1.23')])
        assert [row['amount'] for row in facts(client,cid)]==['1.23']
        result.append({'flows':stats['flows'],'amount_totals':stats['amount_totals'],'funds':stats['funds']})
print('D01_RESULT='+json.dumps({'database':str(db.DB_PATH),'cases':result}))
db.close()
'''


def test_container_identity_survives_format4_restore_in_new_process_and_clean_database(
        client, database, make_case, tmp_path):
    cid = make_case("Synthetic container identity clean process restore")
    row = transaction("SYN-PORTABLE1", "SYN-PORTABLE1", "1.23")
    payload = csv_bytes([row, dict(row)])
    _, first = ingest(client, cid, payload, "standalone.csv")
    assert (first["result"]["ok"], first["result"]["rows_dup"]) == (1, 1)
    before_package = case_packages.export_package(cid)[0]
    content = archive_bytes([("bank/portable.csv", payload)], nested=True)
    _, replayed = ingest(client, cid, content, "synthetic.zip")
    # Review of df74368, L3: both physical rows of the same bytes replay the one flow.
    assert (replayed["result"]["ok"], replayed["result"]["rows_dup"]) == (0, 2)
    after_package = case_packages.export_package(cid)[0]
    fields = (*table_import.FLOW_FIELDS, "self_account", "self_name")
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    expected = sorted([{field: row[field] for field in fields} for row in flows],
                      key=lambda row: json.dumps(row, sort_keys=True))
    before = persisted(database)
    runtime = tmp_path / "clean-child"
    paths = {key: runtime / name for key, name in (
        ("FUND_DATA_DIR", "data"), ("MPLCONFIGDIR", "mpl"), ("XDG_CACHE_HOME", "cache"),
        ("TMPDIR", "tmp"), ("TMP", "tmp"), ("TEMP", "tmp"))}
    for path in set(paths.values()):
        path.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, **{key: str(path) for key, path in paths.items()},
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
           "FUNDS_TRACE_LICENSE_SECRET": "synthetic-regression-key-not-for-use"}
    env.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
    encoded = lambda data: base64.b64encode(data).decode("ascii")
    control = {"before": encoded(before_package), "after": encoded(after_package),
               "csv": encoded(payload), "archive": encoded(content), "expected": expected,
               "basis": import_posting_overlap.BASIS}
    child = subprocess.run([sys.executable, "-c", RESTORE_CHILD], input=json.dumps(control),
                           cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True,
                           text=True, encoding="utf-8", timeout=180)  # Two restores and four imports take about a minute.
    assert child.returncode == 0, child.stdout + child.stderr
    result = json.loads(next(line.removeprefix("D01_RESULT=") for line in child.stdout.splitlines()
                             if line.startswith("D01_RESULT=")))
    assert Path(result["database"]) == paths["FUND_DATA_DIR"] / "fund.duckdb"
    assert result["cases"][0] == result["cases"][1]
    for stats in result["cases"]:
        assert stats["flows"] == 1
        assert stats["amount_totals"] == [{"currency": "CNY", "amount": '1.23'}]
        assert stats["funds"]["count"] == {"lower": 0, "upper": 1}
        assert stats["funds"]["totals"] == [{"currency": "CNY", "amount": None, "lower": "0.00", "upper": "1.23"}]
    assert persisted(database) == before
