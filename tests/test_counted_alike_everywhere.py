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
def test_an_export_beside_its_restored_package_counts_once(client, make_case, measured, monkeypatch, confirmed, request):  # noqa: F811
    monkeypatch.setattr(calibration, "ENTRIES", ())
    if confirmed:
        # The imported helpers leave 业务附言 open in their own modules. Their pytest marks do not follow the import.
        request.getfixturevalue("remark_headings_left_open")
    case = make_case("SYN restored")
    _complete(client, case, preview(client, case, _data()))
    _, case = export_import(client, case)
    view = preview(client, case, _data(ending="\r\n"))
    if confirmed:
        [suggestion] = _offers(client, case, view)
        assert (suggestion["column"], suggestion["field"], suggestion["admission"]) == (9, "summary", "confirm_required")
        view = _submit(client, case, view, suggestion, confirmed_by_user=True).raise_for_status().json()
    else:
        assert view["mapping"]["summary"] == "业务附言"
        assert _offers(client, case, view) == [] and not request.getfixturevalue("models")[0]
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


def _second_of(rows):
    """A book of ``(time, side, amount, balance)`` without numbers."""
    return ["2026-01-05 " + when + f",9990001000200030004,9990002000300040005,合成乙,{side},{amount},{balance},CNY" for when, side, amount, balance in rows]


@pytest.mark.parametrize("rows,payments,asks", [
    # Printed 90 twice: from 90 no debit of 10 leads to 90, so the balances refute the second and it is asked about.
    ([("09:00:01", "贷", 1, 100), ("10:00:07", "借", 10, 90), ("10:00:07", "借", 10, 90), ("10:00:07", "贷", 3, 93), ("11:00:01", "借", 5, 78)], 5, True),
    # There and back and there again: each row leads to the next.
    ([("09:00:01", "贷", 1, 100), ("10:00:07", "借", 10, 90), ("10:00:07", "贷", 10, 100), ("10:00:07", "借", 10, 90), ("11:00:01", "借", 5, 85)], 5, False),
    # Every row of the second states the balance after all of them.
    ([("09:00:01", "贷", 1, 100), ("10:00:07", "借", 10, 83), ("10:00:07", "借", 10, 83), ("10:00:07", "贷", 3, 83), ("11:00:01", "借", 5, 78)], 5, False),
], ids=["refuted", "back and forth", "closing balance"])
@pytest.mark.parametrize("turned", [False, True], ids=["as written", "newest first"])
def test_balances_silence_the_question_only_where_the_printed_ones_fit(client, make_case, rows, payments, asks, turned):
    case = make_case("SYN second")
    text = "\n".join(["交易时间,本方账号,对方账号,对方户名,借贷标志,交易金额,余额,币种", *(_second_of(rows)[::-1] if turned else _second_of(rows)), ""])
    _complete(client, case, preview(client, case, text.encode()))
    assert counted(client, case)[0] == payments
    assert bool(asked(client, case)) == asks
