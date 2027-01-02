"""Core trace review item 14: one edge's explicit-offset rows keep instant order.

Three CNY rows on one SYN-A -> SYN-B edge, all dated 2026-01-02 with explicit
offsets: 09:00+08:00 (12.00, 01:00Z), 03:00+00:00 (8.00, 03:00Z) and
11:00+00:00 (4.00, 11:00Z). The graph edge already reports 01:00Z to 11:00Z.
The edge detail rows (real static/app.js, tests/core_trace_review_14_harness.mjs)
and the Excel "追踪流水" sheet must list them by absolute instant, ascending:
12.00, 8.00, 4.00. Expected order is derived by hand from the offsets above.
"""
import csv
import io
import json
import os
from pathlib import Path
import subprocess

import openpyxl
import pytest

from test_export_integrity import records
from test_folder_evidence import complete

ROOT = Path(__file__).resolve().parents[1]
SOURCE = [("2026-01-02T09:00:00+08:00", "12.00"), ("2026-01-02T03:00:00+00:00", "8.00"),
          ("2026-01-02T11:00:00+00:00", "4.00")]
BY_INSTANT = ["12.00", "8.00", "4.00"]


def tracked(client, make_case):
    cid = make_case("Synthetic review 14 explicit offsets")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["交易时间", "付款账号", "收款账号", "交易金额", "币种", "交易流水号"])
    for index, (stamp, amount) in enumerate(SOURCE):
        writer.writerow([stamp, "SYN-A", "SYN-B", amount, "CNY", f"SYN-R14-{index}"])
    view = client.post(f"/api/v1/cases/{cid}/imports/preview",
                       files={"file": ("zone.csv", stream.getvalue().encode("utf-8-sig"))}).json()
    assert complete(client, cid, view)["stage"] == "done"
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert {row["trade_time_basis"] for row in flows} == {"utc"}
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    edge, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    # Precondition: the edge itself already uses absolute instants.
    assert (edge["cnt"], edge["total"], edge["tmin"], edge["tmax"]) == (3, "24.00", "2026-01-02 01:00:00Z", "2026-01-02 11:00:00Z")
    return cid, edge


def test_excel_tracked_rows_follow_absolute_instant(client, make_case):
    cid, _ = tracked(client, make_case)
    response = client.get("/api/export/tracked.xlsx", params={"case_id": cid})
    assert response.status_code == 200, response.text
    rows = records(openpyxl.load_workbook(io.BytesIO(response.content))["追踪流水"])
    assert [row["交易金额"] for row in rows] == BY_INSTANT


def test_edge_detail_rows_follow_absolute_instant(client, make_case):
    cid, edge = tracked(client, make_case)
    # Exercise the drawer's tracked, revision-bound request. This case
    # has only the default canvas and fits on one page.
    params = {"case_id": cid, "canvas_id": 0, "ids": ",".join(map(str, edge["ids"])), "size": 500,
              "page": 1, "tracked": 1, "granularity": "events", "edge_order": True}
    page = client.get("/api/flows", params=params).raise_for_status().json()
    rows = page["rows"]
    assert (page["case_id"], page["canvas_id"], page["page"], page["total"]) == (cid, 0, 1, 3)
    assert page["analysis_revision"] and page["membership_digest"]
    assert [row["amount"] for row in rows] == BY_INSTANT
    # The harness presents a reversed response to check the client sort
    # independently of the server's pre-pagination order.
    page["rows"] = rows[::-1]
    result = subprocess.run(
        ["node", "--test", "--test-name-pattern=core trace review 14", str(ROOT / "tests/core_trace_review_14_harness.mjs")],
        cwd=ROOT, capture_output=True, text=True, timeout=90, env={**os.environ, "FT_REVIEW14_PAGE": json.dumps(page)})
    assert result.returncode == 0, result.stdout + result.stderr


def test_microseconds_decide_and_unqualified_rows_are_not_interleaved(client, make_case):
    """03:00:00.000001Z (reported 11:00:00.000001+08:00) precedes 03:00:00.000002Z; a wall-clock
    02:00:00 without a zone is not placed among instants it cannot be compared with."""
    cid = make_case("Synthetic review 14 mixed clocks")
    source = [("2026-01-02T03:00:00.000002+00:00", "2.00"), ("2026-01-02 02:00:00", "5.00"),
              ("2026-01-02T11:00:00.000001+08:00", "1.00"), ("2026-01-02 01:30:00", "6.00")]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["交易时间", "付款账号", "收款账号", "交易金额", "币种", "交易流水号"])
    for index, (stamp, amount) in enumerate(source):
        writer.writerow([stamp, "SYN-A", "SYN-B", amount, "CNY", f"SYN-R14M-{index}"])
    view = client.post(f"/api/v1/cases/{cid}/imports/preview",
                       files={"file": ("mixed.csv", stream.getvalue().encode("utf-8-sig"))}).json()
    assert complete(client, cid, view)["stage"] == "done"
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert sorted(row["trade_time_basis"] for row in flows) == ["unqualified", "unqualified", "utc", "utc"]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    edge, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert edge["time_basis"] == "mixed"
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": cid}).content))
    listed = records(book["追踪流水"])
    assert [row["交易金额"] for row in listed] == ["1.00", "2.00", "6.00", "5.00"]
    assert listed[0]["来源时间原文"] == "2026-01-02T11:00:00.000001+08:00"  # the reported text is kept
    # The observation sheet of the same workbook lists the same rows in the same order.
    assert [row["观察金额"] for row in records(book["原始账簿观察"])] == ["1.00", "2.00", "6.00", "5.00"]
    rows = client.get("/api/flows", params={"case_id": cid, "ids": ",".join(map(str, edge["ids"])),
                                            "size": 500, "granularity": "events"}).json()["rows"]
    result = subprocess.run(
        ["node", "--test", "--test-name-pattern=mixed clocks", str(ROOT / "tests/core_trace_review_14_harness.mjs")],
        cwd=ROOT, capture_output=True, text=True, timeout=90,
        env={**os.environ, "FT_REVIEW14_MIXED": json.dumps(rows), "TZ": "Pacific/Kiritimati"})
    assert result.returncode == 0, result.stdout + result.stderr
