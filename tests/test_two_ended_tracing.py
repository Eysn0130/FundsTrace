"""Two-ended tables (payer and payee on every row, no own side), through the public API (F28).

The account on one end of at least 90% of the rows is the table's main
account, citing the column it was read from. Tracing reads that account's
records by endpoint: payer = account is its outflow, payee = account its
inflow. Expected values come from the four synthetic rows below.
"""
from test_automatic_table_import import preview
from test_feedback_import_api import complete

A, B, C, D, E = ("6222000010000001", "6222000020000002", "6222000030000003",
                 "6222000040000004", "6222000050000005")
HEADER = "交易时间,付款方账号,付款方户名,收款方账号,收款方户名,交易金额,交易币种,摘要"
ROWS = [
    ("2026-04-01 09:00:00", A, "甲", B, "乙", "100.00"),
    ("2026-04-01 10:00:00", B, "乙", C, "丙", "100.00"),
    ("2026-04-01 11:00:00", B, "乙", D, "丁", "30.00"),
    ("2026-04-01 12:00:00", E, "戊", B, "乙", "50.00"),
]


def two_ended(rows=ROWS):
    return ("\n".join([HEADER, *(",".join([*row, "CNY", "转账"]) for row in rows)]) + "\n").encode()


def imported(client, cid, content):
    view = preview(client, cid, content, "two-ended.csv")
    assert view["automatic"] is True and view["mode"] == "A", view
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    return job


def flow_ids(client, cid):
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    return {(row["raw_payer_account"], row["raw_payee_account"]): row["id"] for row in items}


def test_main_account_of_a_two_ended_table_is_found_and_cites_its_columns(client, make_case):
    cid = make_case("SYN two-ended main account")
    imported(client, cid, two_ended())
    detected = client.post("/api/main-accounts/auto", json={"case_id": cid})
    assert detected.status_code == 200, detected.text
    [found] = detected.json()["detected"]
    assert found["account"] == B and found["name"] == "乙"
    assert found["basis"] == {"rule": "endpoint_share", "rows": 4, "total": 4,
                              "columns": ["付款方账号", "收款方账号"]}
    assert {row["account"] for row in client.get("/api/main-accounts", params={"case_id": cid}).json()} == {B}


def test_mixed_two_ended_table_names_no_main_account(client, make_case):
    cid = make_case("SYN two-ended without a main account")
    imported(client, cid, two_ended([*ROWS[:2], ("2026-04-01 13:00:00", D, "丁", E, "戊", "9.00")]))
    detected = client.post("/api/main-accounts/auto", json={"case_id": cid})
    assert detected.status_code == 200, detected.text
    assert detected.json()["detected"] == []
    assert client.get("/api/main-accounts", params={"case_id": cid}).json() == []


def test_trace_of_a_two_ended_table_follows_the_main_account_endpoints(client, make_case):
    cid = make_case("SYN two-ended tracing")
    imported(client, cid, two_ended())
    marked = client.post("/api/main-accounts", json={"case_id": cid, "account": B})
    assert marked.status_code == 200, marked.text
    ids = flow_ids(client, cid)
    forward = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(ids[(A, B)])],
                                                   "direction": "target", "x": 1})
    assert forward.status_code == 200, forward.text
    [detail] = forward.json()["detail"]
    # The table prints no balances: an equal payment is then no proof of where the money went, and the step is asked.
    asked = ([], "pending", {"status": "pending", "rule": "equal_sum_alone"})
    assert (detail["picked_ids"], detail["reason"], detail["decision"]) == asked and detail["dot"]
    assert detail["candidate_ids"] == [ids[(B, C)]]
    assert detail["ordering"]["status"] == "ok"
    backward = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(ids[(B, C)])],
                                                    "direction": "source", "x": 1})
    assert backward.status_code == 200, backward.text
    [detail] = backward.json()["detail"]
    assert (detail["picked_ids"], detail["reason"], detail["decision"]) == asked and detail["dot"]
    assert detail["candidate_ids"] == [ids[(A, B)]]


def test_a_trace_that_picks_nothing_says_why(client, make_case):
    cid = make_case("SYN two-ended empty trace")
    imported(client, cid, two_ended())
    client.post("/api/main-accounts", json={"case_id": cid, "account": B})
    ids = flow_ids(client, cid)
    # E -> B is B's last record: nothing leaves B after it.
    traced = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(ids[(E, B)])],
                                                  "direction": "target", "x": 5})
    assert traced.status_code == 200, traced.text
    [detail] = traced.json()["detail"]
    assert (detail["picked"], detail["reason"]) == (0, "no_candidates")
    # C is no main account: its anchor is kept and not extended.
    traced = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(ids[(B, C)])],
                                                  "direction": "target", "x": 5})
    [detail] = traced.json()["detail"]
    assert (detail["picked"], detail["reason"]) == (0, "not_main")


def test_commit_names_the_main_account_of_a_table_without_an_own_column(client, make_case):
    """F29: the share rule runs on commit; the button only runs it again."""
    cid = make_case("SYN main account on commit")
    rows = [(f"2026-04-02 {hour:02d}:00:00", *((B, "乙", C, "丙") if hour % 2 else (A, "甲", B, "乙")), "10.00")
            for hour in range(19)]
    rows.append(("2026-04-02 20:00:00", D, "丁", E, "戊", "1.00"))
    job = imported(client, cid, two_ended(rows))
    basis = {"rule": "endpoint_share", "rows": 19, "total": 20, "columns": ["付款方账号", "收款方账号"]}
    assert job["result"]["main_detected"] == [{"account": B, "name": "乙", "basis": basis}]
    assert [row["account"] for row in client.get("/api/main-accounts", params={"case_id": cid}).json()] == [B]


def test_commit_keeps_the_own_column_choice_of_the_preview(client, make_case):
    """A table with an own column follows the preview's choice; declining marks nothing."""
    from test_counterparty_terminals import HEADER as OWN_HEADER
    cid = make_case("SYN declined own account")
    content = (OWN_HEADER + "\n" + "\n".join(
        f"2026-04-03 0{hour}:00:00,{B},乙,{C},丙,出,10.00,CNY,转账" for hour in range(1, 5)) + "\n").encode()
    view = preview(client, cid, content, "own.csv")
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["main_detected"] == []
    assert client.get("/api/main-accounts", params={"case_id": cid}).json() == []
