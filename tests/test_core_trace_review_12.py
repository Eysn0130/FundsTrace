"""Core trace review item 12: a source-ledger counterparty still needs its ledger.

Only SYN-A's own ledger is imported: one row labelled 进 (income), summary 退款,
CNY -100.05, counterparty 000SYN-R12-B. SYN-B never supplies its own ledger.
The canvas shows A, B and one source-ledger relation. The Excel pending-account
sheet must therefore list B and must not claim that every counterparty on the
graph already has its own ledger. The negative amount needs no admission into
effective-transaction totals for B to qualify.
"""
import csv
import io

import openpyxl
import pytest

from test_export_integrity import records
from test_source_contract_68 import HEADERS
from test_source_ledger import add_source

OWN, COUNTER = "000SYN-R12-A", "000SYN-R12-B"


REFUND = {"交易账号": OWN, "交易方户名": "SYN owner", "交易时间": "2037-02-03 09:00:00",
          "交易金额": "-100.05", "交易余额": "899.95", "收付标志": "进", "交易对手账卡号": COUNTER,
          "对手户名": "SYN counterparty", "交易流水号": "SYN-R12-1", "交易币种": "CNY",
          "交易是否成功": "成功", "交易类型": "退款", "摘要说明": "退款"}


def payload(*more):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
    writer.writerow(HEADERS)
    for values in (REFUND, *more):
        writer.writerow([values.get(header, "") for header in HEADERS])
    return stream.getvalue().encode("utf-8-sig")


def test_pending_sheet_lists_a_source_ledger_counterparty_without_its_own_ledger(client, make_case):
    cid = make_case("Synthetic review 12 source-ledger counterparty")
    add_source(client, cid, payload())
    page = client.get(f"/api/v1/cases/{cid}/flows").json()
    row, = page["items"]
    assert (row["amount"], row["self_account"]) == ("-100.05", OWN)
    assert row["source_ledger"]["source_direction"] == "进"
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"]]}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    # Precondition: the canvas shows both accounts and a source-ledger relation.
    assert {node["account"] for node in graph["nodes"]} == {OWN, COUNTER}
    edge, = graph["edges"]
    assert edge["kind"] == "source_ledger" and {edge["source"], edge["target"]} == {OWN, COUNTER}

    response = client.get("/api/export/tracked.xlsx", params={"case_id": cid})
    assert response.status_code == 200, response.text
    pending = records(openpyxl.load_workbook(io.BytesIO(response.content))["待调取账号"])
    assert not any("均已导入流水" in str(item.get("户名") or "") for item in pending)
    assert {item.get("账号") for item in pending} == {COUNTER}


def test_the_source_ledger_counterparty_row_keeps_the_sign_and_adds_no_money(client, make_case):
    cid = make_case("Synthetic review 12 source-ledger note")
    add_source(client, cid, payload())
    row, = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"]]}).status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": cid}).content))
    item, = records(book["待调取账号"])
    # No effective transaction: no currency, and no zero money invented for it.
    assert (item["户名"], item["币种"], item["转入笔数"], item["转出笔数"]) == ("SYN counterparty", None, "0", "0")
    assert (item["转入金额"], item["转出金额"], item["交易总额"]) == (None, None, None)  # empty cells
    assert "仅见来源记账，资金效果待核" in item["备注"] and "-100.05" in item["备注"] and "进" in item["备注"]
    assert f"本方账号 {OWN} 的账簿记为来源标注付款方" in item["备注"]  # an incoming row: the counterparty pays


def test_every_currency_row_of_an_account_mentions_its_source_ledger_rows(client, make_case):
    # The counterparty also pays the owner 20.00 CNY and 5.00 USD (ordinary
    # incoming rows), so it has one pending row per currency.
    cid = make_case("Synthetic review 12 two currencies")
    paid = lambda serial, clock, amount, currency, balance: {**REFUND, "交易流水号": serial, "交易时间": f"2037-02-03 {clock}",
                                                             "交易金额": amount, "交易币种": currency, "交易余额": balance,
                                                             "交易类型": "转账", "摘要说明": "转账"}
    add_source(client, cid, payload(paid("SYN-R12-2", "10:00:00", "20.00", "CNY", "919.95"), paid("SYN-R12-3", "11:00:00", "5.00", "USD", "5.00")))
    rows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert sorted(row["amount"] for row in rows) == ["-100.05", "20.00", "5.00"]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in rows]}).status_code == 200
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": cid}).content))
    pending = [item for item in records(book["待调取账号"]) if item["账号"] == COUNTER]
    assert sorted((item["币种"], item["转出金额"]) for item in pending) == [("CNY", "20.00"), ("USD", "5.00")]
    assert all("另见来源记账 1 条" in item["备注"] for item in pending)
