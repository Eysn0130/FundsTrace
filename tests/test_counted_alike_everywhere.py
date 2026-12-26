"""What two sources print of one payment is one payment on every page (PR 546: rows a restored package keeps beside a later
export, and a table beside an evidence table, are stored twice, joined, and counted once).

A stored row is no payment: each test reads the ledger page, the account's summary, the canvas lines, the Excel export and
the tables the canvas Agent counts in.
"""
import io

import openpyxl
import pytest

from app.services import case_database
from app.services.decisions import calibration
from test_automatic_table_import import preview
from test_decisions_import_queue import models  # noqa: F401
from test_event_import import csv_rows, transaction
from test_import_summary_agreement import _offers, _submit, measured  # noqa: F401
from test_import_summary_overlap import _complete, _data
from test_mirror_pending_groups import export_import
from test_posting_prints import asked, counted
from test_same_side_pending import _import


# The way the Agent's table description tells it to count: one row for each fact_key.
COUNTING = """select count(*), sum(amount) from (
    select fact_key, any_value(fact_amount) amount from ledger_rows where fact_key is not null group by fact_key)"""


def everywhere(client, case, own):
    """``{place: (payments, amount)}``; the places that show an amount alone give None for the payments."""
    count, [(_, total)] = counted(client, case)
    profile = client.get(f"/api/accounts/{own}/profile", params={"case_id": case}).raise_for_status().json()
    found = {"ledger page": (count, total),
             "account": (None, f'{sum(float(entry["amount"]) for side in ("in_totals", "out_totals") for entry in profile[side]):.2f}')}
    listed = client.get("/api/flows", params={"case_id": case, "page": 1, "size": 50, "granularity": "observations", "canvas_id": 0}).json()
    rows = listed.get("items") or listed["rows"]
    client.post("/api/track", json={"case_id": case, "canvas_id": 0, "flow_ids": sorted({int(row["id"]) for row in rows})}).raise_for_status()
    edges = client.get("/api/graph", params={"case_id": case, "canvas_id": 0}).json()["edges"]
    found["canvas"] = sum(edge["cnt"] for edge in edges), f'{sum(float(edge["total"]) for edge in edges):.2f}'
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case, "canvas_id": 0}).raise_for_status().content))
    sheet = list(book["追踪流水"].iter_rows(values_only=True))
    head = next(row for row in sheet if "交易金额" in row)
    amounts = [float(row[head.index("交易金额")]) for row in sheet[sheet.index(head) + 1:] if row[head.index("交易金额")] not in (None, "")]
    found["Excel"] = len(amounts), f"{sum(amounts):.2f}"
    try:
        [row] = case_database.query(case_database.snapshot(case), COUNTING).rows
        found["Agent"] = int(row[0]), f"{float(row[1]):.2f}"
    finally:
        case_database.release()
    return found


@pytest.mark.parametrize("confirmed", [False, True])
def test_an_export_beside_its_restored_package_counts_once(client, make_case, measured, monkeypatch, confirmed):  # noqa: F811
    monkeypatch.setattr(calibration, "ENTRIES", ())
    case = make_case("SYN restored")
    _complete(client, case, preview(client, case, _data()))
    _, case = export_import(client, case)
    view = preview(client, case, _data(ending="\r\n"))
    if confirmed:
        [suggestion] = _offers(client, case, view)
        view = _submit(client, case, view, suggestion, confirmed_by_user=True).raise_for_status().json()
    assert _complete(client, case, view)["table_summary"]["unresolved"] == 0
    found = everywhere(client, case, "SYN-A")
    assert found == {place: (None if place == "account" else 4, "11.00") for place in found} and asked(client, case) == 0


@pytest.mark.parametrize("evidence_first", [False, True])
def test_a_table_beside_an_evidence_table_counts_once(client, make_case, evidence_first):
    case = make_case("SYN evidence table")
    ledger = transaction("SYN-A", **{"支付唯一编号": "SYN-E1"})
    table = {name: value for name, value in ledger.items() if name not in ("参考号机构", "参考号渠道", "参考号业务域")} | {"支付唯一编号": ""}
    steps = [("ledger.csv", csv_rows([ledger])), ("table.csv", csv_rows([table]))]
    for name, blob in steps if evidence_first else steps[::-1]:
        _import(client, case, name, blob)
    found = everywhere(client, case, "SYN-A")
    assert found == {place: (None if place == "account" else 1, "100.00") for place in found} and asked(client, case) == 0
