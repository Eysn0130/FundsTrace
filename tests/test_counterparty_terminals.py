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


def typed(*rows):
    """The same statement with the bank's own transaction type in the last cell."""
    return ("\n".join([HEADER + ",交易类型", *(",".join(row) for row in rows)]) + "\n").encode()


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


# The ruled vocabulary: nothing, only zeros, or a listed word once whitespace,
# separators and brackets are gone. 张三 and 李四 never meet through one.
@pytest.mark.parametrize("placeholder", ["--", "/", "无", "0000000000", "0.00", "000-000-000", "暂无", "不详",
                                         "（无）", "N/A"])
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
    imported(client, cid, typed(
        ["2026-03-01 09:00:00", ZHANG, "张三", LI, "李四", "出", "100.00", "CNY", "转账", "转账"],
        ["2026-03-01 10:00:00", ZHANG, "张三", WANG, "王五", "进", "70.00", "CNY", "转账", "转账"],
        ["2026-03-01 11:00:00", ZHANG, "张三", "", "", "出", "80.00", "CNY", "ATM取现", "取现"],
        ["2026-03-01 12:00:00", ZHANG, "张三", "", "", "出", "10.00", "CNY", "手续费", "手续费"],
        ["2026-03-01 13:00:00", ZHANG, "张三", "", "", "进", "5.00", "CNY", "利息", "结息"],
        ["2026-03-01 14:00:00", ZHANG, "张三", "", "美团", "出", "135.00", "CNY", "消费", "消费"],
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
    # The account is empty before the receipt and after the three payments: the balances prove what they were paid from.
    imported(client, cid, ("\n".join([HEADER + ",交易类型,账户余额", *(",".join(row) for row in (
        ["2026-03-02 09:00:00", ZHANG, "张三", WU, "赵六", "进", "7.00", "CNY", "转入", "转账", "7.00"],
        ["2026-03-02 10:00:00", ZHANG, "张三", WU, "赵六", "出", "7.00", "CNY", "转账", "转账", "0.00"],
        ["2026-03-03 09:00:00", ZHANG, "张三", WANG, "王五", "进", "100.00", "CNY", "转入", "转账", "100.00"],
        ["2026-03-03 10:00:00", ZHANG, "张三", "", "", "出", "80.00", "CNY", "ATM取现", "ATM取款", "20.00"],
        ["2026-03-03 11:00:00", ZHANG, "张三", "", "美团", "出", "15.00", "CNY", "消费", "消费", "5.00"],
        ["2026-03-03 12:00:00", ZHANG, "张三", LI, "李四", "出", "5.00", "CNY", "转账", "转账", "0.00"],
        ["2026-03-04 09:00:00", ZHANG, "张三", WU, "赵六", "进", "3.00", "CNY", "转入", "转账", "3.00"],
    ))]) + "\n").encode())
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


def test_a_flow_with_no_displayable_endpoint_is_skipped_and_counted_when_tracked(client, database, make_case, flow_row):
    """B1, L6: placeholders at both ends leave nothing to draw; tracking draws the rest and counts them, the graph counts any already on it."""
    cid = make_case("SYN undrawn placeholders")
    kept = [insert_flow(database, cid, flow_row, trade_no=f"SYN-K{amount}", payer_account=ZHANG, payer_name="张三",
                        payee_account=LI, payee_name="李四", self_account=ZHANG, amount=amount)
            for amount in ("100.00", "30.00")]
    hidden = [insert_flow(database, cid, flow_row, trade_no=no, payer_account=payer, payer_name="", payee_account=payee,
                          payee_name="", self_account="", self_name="", amount=amount)
              for no, payer, payee, amount in (("SYN-H1", "--", "--", "12.00"), ("SYN-H2", "/", "无", "4.00"))]
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "146.00"}]
    # L6: one request with both kinds draws what can be drawn and counts the rest.
    response = client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [*kept, *hidden]})
    assert response.status_code == 200, response.text
    assert (response.json()["added"], response.json()["undrawable"]) == (2, {"count": 2, "reason": "no_displayable_account"})
    assert sorted(graph(client, cid)["tracked_ids"]) == sorted(kept)
    assert graph(client, cid)["undrawn"]["count"] == 0
    # Records put on the canvas before this check are still counted, not silently lost.
    for flow_id in hidden:
        database.x("insert into tracked_flows(case_id,flow_id,canvas_id) values (?,?,0)", [cid, flow_id])
    value = graph(client, cid)
    assert sum(map(edge_money, value["edges"])) == Decimal("130.00")
    assert value["undrawn"] == {"count": 2, "amount_totals": [{"currency": "CNY", "amount": "16.00"}]}


def test_a_two_ended_table_with_placeholder_ends_is_never_drawn(client, make_case):
    """B1 through a real two-ended import: the placeholder rows stay in the statistics, never on the canvas."""
    cid = make_case("SYN two-ended placeholders")
    content = ("交易时间,付款方账号,付款方户名,收款方账号,收款方户名,交易金额,交易币种,摘要\n"
               f"2026-03-04 09:00:00,{ZHANG},张三,{LI},李四,100.00,CNY,转账\n"
               "2026-03-04 10:00:00,--,王五,--,赵六,12.00,CNY,现金\n"
               "2026-03-04 11:00:00,/,钱七,无,孙八,4.00,CNY,现金\n"
               # No account and no name: there is nobody it belongs to, so it waits (ruling of 2026-12-24).
               "2026-03-04 12:00:00,--,,无,,8.00,CNY,现金\n").encode()
    imported(client, cid, content, "two-ended.csv")
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": "116.00"}]
    rows = {row["amount"]: int(row["id"]) for row in flows(client, cid)}
    for amount in ("12.00", "4.00"):
        skipped = client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [rows[amount]]})
        assert skipped.status_code == 200, skipped.text
        assert (skipped.json()["added"], skipped.json()["undrawable"]["count"]) == (0, 1)
    state = client.put("/api/track/state", json={"case_id": cid, "canvas_id": 0, "expected_ids": [],
                                                 "desired_ids": [rows["100.00"], rows["12.00"]]})
    assert state.status_code == 200, state.text
    assert (state.json()["tracked_ids"], state.json()["undrawable"]["count"]) == ([rows["100.00"]], 1)
    value = graph(client, cid)
    assert [edge_money(edge) for edge in value["edges"]] == [Decimal("100.00")]
    assert value["undrawn"] == {"count": 0, "amount_totals": []}


def test_an_undecided_cash_deposit_carries_its_dot_on_its_own_subtotal_line(client, make_case):
    """Mid 4: a record with no counterparty has no edge to carry a dot. An
    undecided step from it marks its own node's subtotal line, and the
    tracking reply names that line."""
    cid = make_case("SYN dot on a subtotal line")
    imported(client, cid, typed(
        ["2026-03-04 09:00:00", ZHANG, "张三", "", "", "进", "100.00", "CNY", "现金存入", "现金存款"],
        ["2026-03-04 10:00:00", ZHANG, "张三", LI, "李四", "出", "100.00", "CNY", "转账", "转账"],
        ["2026-03-04 11:00:00", ZHANG, "张三", WANG, "王五", "出", "100.00", "CNY", "转账", "转账"],
    ))
    marked = client.post("/api/main-accounts", json={"case_id": cid, "account": ZHANG})
    assert marked.status_code == 200, marked.text
    [deposit] = [row for row in flows(client, cid) if not row["raw_payer_account"]]
    anchor = deposit["id"]
    traced = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor)], "direction": "target", "x": 5})
    assert traced.status_code == 200, traced.text
    [detail] = traced.json()["detail"]
    assert (detail["picked_ids"], detail["reason"]) == ([], "pending")
    assert detail["decision"] == {"status": "pending", "rule": "several_exact_amounts"}
    assert detail["dot"] == {"on": "subtotal", "account": ZHANG, "label": "存现"}
    value = graph(client, cid)
    assert value["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "several_exact_amounts",
                                       "subtotal": {"account": ZHANG, "label": "存现"}}]
    nodes = {node["account"]: node for node in value["nodes"]}
    [line] = nodes[ZHANG]["terminal_subtotals"]
    assert (line["label"], line["trace_anchors"]) == ("存现", [anchor])
    assert value["edges"] == []


def test_an_undecided_transfer_carries_its_dot_on_its_edge(client, make_case):
    cid = make_case("SYN dot on an edge")
    imported(client, cid, statement(
        ["2026-03-05 09:00:00", ZHANG, "张三", WU, "吴六", "进", "100.00", "CNY", "转入"],
        ["2026-03-05 10:00:00", ZHANG, "张三", LI, "李四", "出", "100.00", "CNY", "转账"],
        ["2026-03-05 11:00:00", ZHANG, "张三", WANG, "王五", "出", "100.00", "CNY", "转账"],
    ))
    marked = client.post("/api/main-accounts", json={"case_id": cid, "account": ZHANG})
    assert marked.status_code == 200, marked.text
    [inflow] = [row for row in flows(client, cid) if row["raw_payer_account"] == WU]
    traced = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(inflow["id"])], "direction": "target", "x": 5})
    assert traced.status_code == 200, traced.text
    [detail] = traced.json()["detail"]
    assert detail["dot"] == {"on": "edge"}
    nodes = {node["account"]: node for node in graph(client, cid)["nodes"]}
    assert not nodes[ZHANG].get("terminal_subtotals")


def test_another_candidate_on_the_canvas_keeps_the_dot_also_after_a_package_round_trip(client, make_case):
    """Ruling on the dot: putting another record the rule considered on the canvas (the ATM
    withdrawal of the same window) answers nothing about the deposit; the step is decided
    again, stays undecided and keeps its dot, before and after a package round trip."""
    cid = make_case("SYN dot stays")
    imported(client, cid, typed(
        ["2026-03-06 09:00:00", ZHANG, "张三", "", "", "进", "200.00", "CNY", "现金存入", "现金存款"],
        ["2026-03-06 10:00:00", ZHANG, "张三", LI, "李四", "出", "200.00", "CNY", "转账", "转账"],
        ["2026-03-06 11:00:00", ZHANG, "张三", WANG, "王五", "出", "200.00", "CNY", "转账", "转账"],
        ["2026-03-06 12:00:00", ZHANG, "张三", "", "", "出", "80.00", "CNY", "ATM取现", "取现"],
    ))
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": ZHANG}).status_code == 200

    def facts(case):
        rows = flows(client, case)
        deposit = next(row["id"] for row in rows if not row["raw_payer_account"])
        atm = next(row["id"] for row in rows if not row["raw_payee_account"])
        return deposit, atm

    deposit, atm = facts(cid)
    traced = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(deposit)], "direction": "target", "x": 2})
    assert traced.status_code == 200, traced.text
    assert traced.json()["detail"][0]["decision"] == {"status": "pending", "rule": "several_exact_amounts"}
    added = client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [int(atm)]})
    assert added.status_code == 200, added.text

    def dot(case):
        anchor, withdrawal = facts(case)
        value = graph(client, case)
        assert {str(key) for key in value["tracked_ids"]} == {anchor, withdrawal}
        nodes = {node["account"]: node for node in value["nodes"]}
        lines = {line["label"]: line.get("trace_anchors") for line in nodes[ZHANG]["terminal_subtotals"]}
        assert lines == {"取现": None, "存现": [anchor]}
        return value["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "several_exact_amounts",
                                           "subtotal": {"account": ZHANG, "label": "存现"}}]
    assert dot(cid)
    restored = client.post("/api/cases/import", files={"file": ("dot.fundcase", client.get(f"/api/cases/{cid}/export").content)})
    assert restored.status_code == 200, restored.text
    assert dot(restored.json()["case_id"])


@pytest.mark.parametrize("name", ["NA", "Na", "N.A."])
def test_a_name_that_could_be_real_is_a_counterparty_but_na_in_an_account_column_is_not(client, make_case, name):
    """L2: in a name column NA, Na and N.A. may be someone's name (a grey leaf); N/A is not; an account NA is no account."""
    cid = make_case(f"SYN name {name}")
    imported(client, cid, statement(
        ["2026-03-07 09:00:00", ZHANG, "张三", "", name, "出", "10.00", "CNY", "转账"],
        ["2026-03-07 10:00:00", ZHANG, "张三", "", "N/A", "出", "20.00", "CNY", "转账"],
        ["2026-03-07 11:00:00", ZHANG, "张三", "NA", "", "出", "30.00", "CNY", "转账"],
    ))
    track_all(client, cid)
    value = graph(client, cid)
    leaves = [node for node in value["nodes"] if node.get("name_leaf")]
    assert [leaf["name"] for leaf in leaves] == [name]
    assert [edge_money(edge) for edge in value["edges"]] == [Decimal("10.00")]
    nodes = {node["account"]: node for node in value["nodes"]}
    assert subtotal_lines(nodes[ZHANG]) == {("other", "out"): Decimal("50.00")}


# Final review of d8b2ce1 ---------------------------------------------------------

@pytest.mark.parametrize("marker", ["000000", "无", "--"])
def test_a_placeholder_counterparty_of_direction_unknown_records_is_no_account(client, make_case, marker):
    """High: two direction-unknown records of different own accounts give the same placeholder as counterparty;
    it names no entity, no registry account and joins nothing."""
    from test_account_registry import listing
    from test_folder_evidence import entities
    from test_native_bank_observations import upload_bytes
    from test_source_contract_68 import HEADERS
    from test_source_ledger import add_source
    from test_unknown_direction_source import unknown
    cid = make_case("SYN unknown direction placeholder")
    rows = [unknown(交易账号=own, 交易卡号=own + "-CARD", 交易对手账卡号=marker, 交易流水号=f"SYN-U-{own}", 凭证号=f"SYN-V-{own}")
            for own in ("SYN-U1", "SYN-U2")]
    raw, name = upload_bytes(rows, "csv", HEADERS)
    add_source(client, cid, raw, name)
    assert not any(marker in (item["account_number"], *item.get("cards", [])) for item in entities(client, cid)["entities"])
    assert marker not in {item["account"] for item in listing(client, cid)["items"]}
    items = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert len(items) == 2
    keys = [{row["payer_account"], row["payee_account"]} - {""} for row in items]
    assert not keys[0] & keys[1], "the placeholder joins unrelated records"


def test_an_own_account_written_as_zeros_draws_no_loop_to_a_zero_counterparty(client, database, make_case, flow_row):
    """Low 2: own account 000000 paying a counterparty written 000000: no counterparty, no loop edge."""
    cid = make_case("SYN zero own account")
    flow_id = insert_flow(database, cid, flow_row, payer_account="000000", payer_name="合成本方", payee_account="000000",
                          payee_name="", self_account="000000", self_name="合成本方")
    row = database.q_raw("select payer_account,payee_account from effective_flows where id=?", [flow_id])[0]
    assert (row["payer_account"], row["payee_account"]) == ("000000", "")
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [flow_id]}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert [node["account"] for node in graph["nodes"]] == ["000000"] and graph["edges"] == []


KINDS = [
    # (type or channel, summary, kind): the bank's own column decides.
    ("取现", "", "cash"), ("现金支取", "房租", "cash"), ("柜面取款", "转账", "cash"),
    ("手续费", "", "fee"), ("ATM取款手续费", "", "fee"), ("结息", "", "interest"),
    # A payer's own words decide nothing.
    ("转账", "取现金", "other"), ("", "取现金", "other"), ("", "手续费", "other"), ("网银", "利息", "other"),
    ("柜面", "现金", "other"), ("转账", "还你利息和手续费", "other"),
    # A cash machine also makes transfers: its record says which.
    ("ATM", "取现", "cash"), ("自助设备", "现金存入", "cash"), ("ATM", "", "other"), ("ATM", "转账 取现金", "other"),
    ("ATM转账", "取现", "other"), ("ATM存款", "", "cash"), ("ATM存款", "房租还款", "cash"), ("ATM取款", "生活费", "cash"),
    ("CDM", "现金存款", "cash"),
    # It charges and pays interest too, and neither is cash taken out.
    ("ATM", "ATM跨行取款手续费", "other"), ("自助设备", "取款手续费", "other"), ("ATM", "存款利息", "other"),
    ("ATM", "取款手續費", "other"),
    ("自助渠道", "还你现金", "other"), ("手机银行自助", "现金", "other"),
    # Named after cash or a charge, and neither.
    ("非现金", "", "other"), ("非现金交易", "取现", "other"), ("现金理财", "", "other"), ("现金增利赎回", "", "other"),
    ("现金贷", "", "other"), ("取现还款", "", "other"), ("现金管理", "", "other"), ("转账取款", "", "other"), ("费用报销", "", "other"), (None, None, "other"),
]


def test_only_the_banks_own_column_names_a_record_without_a_counterparty(database):
    from app import counterparty

    query = "select " + counterparty.sql_terminal_kind("summary", "channel") + (
        " kind from (select ?::varchar channel,?::varchar summary)")
    assert [(channel, summary, database.q(query, [channel, summary])[0]["kind"]) for channel, summary, _ in KINDS] == KINDS


def test_a_remark_moves_no_money_and_names_no_kind(client, make_case):
    """One statement with and without remarks: the same records, amounts and directions."""
    def lines(remarks):
        cid = make_case(f"SYN remark {bool(remarks)}")
        imported(client, cid, typed(*(
            [f"2026-03-05 {hour:02}:00:00", ZHANG, "张三", "", "", way, amount, "CNY", remark if remarks else "", kind]
            for hour, (way, amount, remark, kind) in enumerate((
                ("出", "80.00", "取现金", "转账"), ("出", "30.00", "手续费", "转账"), ("进", "9.00", "利息", "转账"),
                ("出", "50.00", "货款", "取现")), 9))))
        track_all(client, cid)
        [node] = graph(client, cid)["nodes"]
        shown = {item["label"]: (item["cnt"], item["amount_totals"][0]["amount"]) for item in node["terminal_subtotals"]}
        return shown, client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"]
    expected = ({"取现": (1, "50.00"), "无对手方支出": (2, "110.00"), "无对手方收入": (1, "9.00")},
                [{"currency": "CNY", "amount": "169.00"}])
    assert lines(True) == lines(False) == expected
