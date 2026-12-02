"""Core trace review item 11: conflicting source names on one resolved account.

One typed directory import (same institution on both endpoints) carries two
rows to the same resolved payee account 000SYN-B: payee name SYN-Anne for 10.25
and SYN-Zhou for 90.00, from the same payer. The account resolves to a single
entity whose node is already marked "多个来源户名". The edge detail name and the
Excel pending-account sheet must not attribute all 100.25 to one of the two
reported names. A fix may name the conflict, list the names, or split the
amount by reported name; each name shown alone must carry only its own rows.
"""
from decimal import Decimal
import io

import openpyxl
import pytest

from test_export_integrity import records
from test_import_report_endpoint_labels import directory

HEADERS = ["流水号", "交易时间", "付款账号", "付款户名", "付款开户行", "收款账号", "收款户名", "收款开户行", "金额", "币种"]
ROWS = [["SYN-R11-1", "2026-01-02 10:00:00", "000SYN-A", "SYN-Payer", "合成银行", "000SYN-B", "SYN-Anne", "合成银行", "10.25", "CNY"],
        ["SYN-R11-2", "2026-01-02 11:00:00", "000SYN-A", "SYN-Payer", "合成银行", "000SYN-B", "SYN-Zhou", "合成银行", "90.00", "CNY"]]
# Hand-derived from ROWS: each reported payee name and its own rows.
BY_NAME = {"SYN-Anne": (1, Decimal("10.25")), "SYN-Zhou": (1, Decimal("90.00"))}
TOTAL = Decimal("100.25")


def tracked(client, make_case):
    cid = make_case("Synthetic review 11 conflicting names")
    directory(client, cid, ROWS, HEADERS)
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert sorted(row["payee_name"] for row in flows) == ["SYN-Anne", "SYN-Zhou"]
    assert len({row["payee_account"] for row in flows}) == 1  # one resolved account entity
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    payee = next(node for node in graph["nodes"] if node.get("display_account") == "000SYN-B")
    assert payee["name"] == "多个来源户名"  # precondition: the node already shows the conflict
    return cid, graph, payee


def test_edge_detail_name_does_not_pick_one_reported_name(client, make_case):
    _, graph, payee = tracked(client, make_case)
    edge, = graph["edges"]
    assert edge["target"] == payee["account"] and edge["total"] == "100.25"
    # The edge detail (static/app.js showEdgeDrawer) prints edge.target_name as the payee.
    assert edge["target_name"] not in BY_NAME


def test_pending_sheet_does_not_assign_all_receipts_to_one_reported_name(client, make_case):
    cid, _, _ = tracked(client, make_case)
    response = client.get("/api/export/tracked.xlsx", params={"case_id": cid})
    assert response.status_code == 200, response.text
    pending = [row for row in records(openpyxl.load_workbook(io.BytesIO(response.content))["待调取账号"])
               if row["账号"] == "000SYN-B"]
    assert pending
    assert sum(Decimal(row["转入金额"]) for row in pending) == TOTAL
    for row in pending:
        if row["户名"] in BY_NAME:
            count, amount = BY_NAME[row["户名"]]
            assert (int(row["转入笔数"]), Decimal(row["转入金额"])) == (count, amount), row


def test_the_conflict_is_stated_and_single_rows_keep_their_reported_names(client, make_case):
    cid, graph, payee = tracked(client, make_case)
    edge, = graph["edges"]
    assert (edge["target_name"], edge["target_names"]) == ("多个来源户名", ["SYN-Anne", "SYN-Zhou"])
    assert (edge["source_name"], edge["source_names"]) == ("SYN-Payer", ["SYN-Payer"])
    # The time-window projection draws the same relation from the same rows.
    projected, = client.post("/api/canvas/investigation/time", json={"case_id": cid}).json()["edges"]
    assert (projected["target_name"], projected["target_names"]) == ("多个来源户名", ["SYN-Anne", "SYN-Zhou"])
    # A window holding one row shows that row's own name.
    single, = client.post("/api/canvas/investigation/time", json={
        "case_id": cid, "start": "2026-01-02T10:30:00", "end": "2026-01-02T11:30:00", "include_undated": False}).json()["edges"]
    assert (single["target_name"], single["total"]) == ("SYN-Zhou", "90.00")
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": cid}).content))
    row, = [item for item in records(book["待调取账号"]) if item["账号"] == "000SYN-B"]
    assert (row["户名"], row["转入笔数"], row["转入金额"]) == ("多个来源户名", "2", "100.25")
    assert "SYN-Anne、SYN-Zhou" in row["备注"]
    assert sorted((item["收款户名"], item["交易金额"]) for item in records(book["追踪流水"])) == [("SYN-Anne", "10.25"), ("SYN-Zhou", "90.00")]
