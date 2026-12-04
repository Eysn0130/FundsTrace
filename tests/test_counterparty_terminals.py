"""Placeholder counterparties and destination terminals, through the public API (F14, F37).

A placeholder counterparty (``--``, ``/``, ``无``, all zeros) states that no
counterparty was given: it is no account, no graph node and no path hop. A
record with no counterparty is a terminal of its own account (a subtotal on the
own node); a record naming only a counterparty's name ends at a grey name leaf
under that own account. Expected values are computed by hand from the rows.
"""
from decimal import Decimal

import pytest

from test_automatic_table_import import preview
from test_cases import insert_flow
from test_feedback_import_api import complete

HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,摘要"
ZHANG, LI, WANG, WU, ZHAO = ("6222000011110001", "6222000022220002", "6222000033330003",
                             "6222000044440004", "6222000055550005")


def statement(*rows):
    return ("\n".join([HEADER, *(",".join(row) for row in rows)]) + "\n").encode()


def imported(client, cid, content, filename="statement.csv"):
    view = preview(client, cid, content, filename)
    assert view["automatic"] is True, view
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    return job


def flows(client, cid):
    return client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]


def track_all(client, cid):
    ids = [int(row["id"]) for row in flows(client, cid)]
    response = client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": ids})
    assert response.status_code == 200, response.text
    return ids


def graph(client, cid):
    response = client.get("/api/graph", params={"case_id": cid})
    assert response.status_code == 200, response.text
    return response.json()


def edge_money(edge):
    [total] = edge["amount_totals"]
    assert total["currency"] == "CNY"
    return Decimal(total["amount"])


def subtotal_lines(node):
    return {(item["kind"], item["direction"]): Decimal(item["amount_totals"][0]["amount"])
            for item in node.get("terminal_subtotals", [])}


@pytest.mark.parametrize("placeholder", ["--", "/", "无", "0000000000"])
def test_placeholder_counterparty_is_no_node_and_no_path(client, database, make_case, flow_row, placeholder):
    cid = make_case("SYN placeholder counterparty")
    # 王五 withdraws cash; 张三 deposits cash. Both ledgers print the placeholder.
    insert_flow(database, cid, flow_row, trade_no="SYN-W", trade_time="2026-03-01 09:00:00",
                payer_account=WANG, payer_name="王五", payee_account=placeholder, payee_name="",
                self_account=WANG, self_name="王五", amount="300.00", summary="ATM取现")
    insert_flow(database, cid, flow_row, trade_no="SYN-Z", trade_time="2026-03-01 10:00:00",
                payer_account=placeholder, payer_name=placeholder, payee_account=ZHANG, payee_name="张三",
                self_account=ZHANG, self_name="张三", amount="300.00", summary="现金存入")
    track_all(client, cid)
    value = graph(client, cid)
    assert {node["account"] for node in value["nodes"]} == {WANG, ZHANG}
    assert value["edges"] == []
    paths = client.post("/api/analysis/paths", json={"case_id": cid, "src": WANG, "dst": ZHANG})
    assert paths.status_code == 200, paths.text
    assert paths.json()["count"] == 0
    # The original cell stays readable.
    assert {row["raw_payee_account"] for row in flows(client, cid)} >= {placeholder}


def test_graph_edges_and_own_subtotals_add_up_to_the_statistics_total(client, make_case):
    cid = make_case("SYN t10 terminals")
    imported(client, cid, statement(
        ["2026-03-01 09:00:00", ZHANG, "张三", LI, "李四", "出", "100.00", "CNY", "转账"],
        ["2026-03-01 10:00:00", ZHANG, "张三", WANG, "王五", "进", "70.00", "CNY", "转账"],
        ["2026-03-01 11:00:00", ZHANG, "张三", "", "", "出", "80.00", "CNY", "ATM取现"],
        ["2026-03-01 12:00:00", ZHANG, "张三", "", "", "出", "10.00", "CNY", "手续费"],
        ["2026-03-01 13:00:00", ZHANG, "张三", "", "", "进", "5.00", "CNY", "利息"],
        ["2026-03-01 14:00:00", ZHANG, "张三", "", "美团", "出", "135.00", "CNY", "消费"],
    ))
    track_all(client, cid)
    value = graph(client, cid)
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "400.00"}]
    nodes = {node["account"]: node for node in value["nodes"]}
    [leaf] = [node for node in value["nodes"] if node.get("name_leaf")]
    assert (leaf["name"], leaf["name_leaf"]["own_account"]) == ("美团", ZHANG)
    assert {(edge["source"], edge["target"]): edge_money(edge) for edge in value["edges"]} == {
        (ZHANG, LI): Decimal("100.00"), (WANG, ZHANG): Decimal("70.00"), (ZHANG, leaf["account"]): Decimal("135.00")}
    assert subtotal_lines(nodes[ZHANG]) == {("cash", "out"): Decimal("80.00"), ("fee", "out"): Decimal("10.00"),
                                            ("interest", "in"): Decimal("5.00")}
    assert all(not node.get("terminal_subtotals") for account, node in nodes.items() if account != ZHANG)
    drawn = sum(map(edge_money, value["edges"])) + sum(subtotal_lines(nodes[ZHANG]).values())
    assert drawn == Decimal("400.00")


def test_one_name_under_two_own_accounts_draws_two_grey_leaves(client, make_case):
    cid = make_case("SYN name leaves per own account")
    imported(client, cid, statement(
        ["2026-03-02 09:00:00", ZHANG, "张三", "", "美团", "出", "12.00", "CNY", "消费"],
        ["2026-03-02 09:30:00", ZHANG, "张三", "", "美团", "出", "8.00", "CNY", "消费"],
    ), "zhang.csv")
    imported(client, cid, statement(
        ["2026-03-02 10:00:00", ZHAO, "赵六", "", "美团", "出", "7.00", "CNY", "消费"],
    ), "zhao.csv")
    track_all(client, cid)
    value = graph(client, cid)
    leaves = {node["name_leaf"]["own_account"]: node for node in value["nodes"] if node.get("name_leaf")}
    assert set(leaves) == {ZHANG, ZHAO}
    assert {node["name"] for node in leaves.values()} == {"美团"}
    assert leaves[ZHANG]["account"] != leaves[ZHAO]["account"]
    money = {(edge["source"], edge["target"]): edge_money(edge) for edge in value["edges"]}
    assert money == {(ZHANG, leaves[ZHANG]["account"]): Decimal("20.00"),
                     (ZHAO, leaves[ZHAO]["account"]): Decimal("7.00")}


def test_trace_from_an_inflow_reaches_cash_name_and_account_terminals(client, make_case):
    cid = make_case("SYN r3 terminals")
    imported(client, cid, statement(
        ["2026-03-03 09:00:00", ZHANG, "张三", WANG, "王五", "进", "100.00", "CNY", "转入"],
        ["2026-03-03 10:00:00", ZHANG, "张三", "", "", "出", "80.00", "CNY", "ATM取现"],
        ["2026-03-03 11:00:00", ZHANG, "张三", "", "美团", "出", "15.00", "CNY", "消费"],
        ["2026-03-03 12:00:00", ZHANG, "张三", LI, "李四", "出", "5.00", "CNY", "转账"],
    ))
    marked = client.post("/api/main-accounts", json={"case_id": cid, "account": ZHANG})
    assert marked.status_code == 200, marked.text
    rows = {row["amount"]: row for row in flows(client, cid)}
    anchor = int(rows["100.00"]["id"])
    traced = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [anchor], "direction": "target", "x": 5})
    assert traced.status_code == 200, traced.text
    [detail] = traced.json()["detail"]
    assert set(detail["picked_ids"]) == {rows[amount]["id"] for amount in ("80.00", "15.00", "5.00")}
    value = graph(client, cid)
    nodes = {node["account"]: node for node in value["nodes"]}
    [leaf] = [node for node in value["nodes"] if node.get("name_leaf")]
    outgoing = {edge["target"]: edge_money(edge) for edge in value["edges"] if edge["source"] == ZHANG}
    assert outgoing == {leaf["account"]: Decimal("15.00"), LI: Decimal("5.00")}
    assert subtotal_lines(nodes[ZHANG]) == {("cash", "out"): Decimal("80.00")}
    assert sum(outgoing.values()) + sum(subtotal_lines(nodes[ZHANG]).values()) == Decimal("100.00")
    # A path search ends at the same name leaf the canvas draws.
    paths = client.post("/api/analysis/paths", json={"case_id": cid, "src": WANG, "dst": "美团"})
    assert paths.status_code == 200, paths.text
    [path] = paths.json()["paths"]
    assert [(step["from"], step["to"]) for step in path["path"]] == [(WANG, ZHANG), (ZHANG, leaf["account"])]
