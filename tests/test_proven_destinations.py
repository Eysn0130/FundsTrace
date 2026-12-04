"""Tracing draws only proven destinations, through the public API (F31, P4).

A later outflow of exactly the anchor's amount, unique among the nearest
candidates, is the anchor's destination by rule; so is the unbroken run of
the nearest outflows whose sum is exactly the anchor's amount. Anything else
is not drawn: the anchor keeps a dot that opens the trace review. After an
import, destinations between main accounts are drawn without a click.
Expected values come from the synthetic rows of each test.
"""
from test_automatic_table_import import preview
from test_feedback_import_api import complete

HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,摘要"
A, B, C, D, E = ("6222000010000001", "6222000020000002", "6222000030000003",
                 "6222000040000004", "6222000050000005")
NAMES = {A: "甲", B: "乙", C: "丙", D: "丁", E: "戊"}


def statement(own, *rows):
    lines = [HEADER]
    for clock, counter, direction, amount in rows:
        lines.append(",".join([clock, own, NAMES[own], counter, NAMES.get(counter, ""), direction, amount, "CNY", "转账"]))
    return ("\n".join(lines) + "\n").encode()


def imported(client, cid, content, filename, *, mark_own=False):
    view = preview(client, cid, content, filename)
    assert view["automatic"] is True, view
    if not mark_own:
        job = complete(client, cid, view)
    else:
        # The own accounts the preview found become main accounts, as the UI does by default.
        base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
        response = client.post(base + "/commit", json={"mode": view["mode"], "mapping": view["mapping"]})
        assert response.status_code == 200, response.text
        job = wait(client, base)
    assert job["stage"] == "done", job
    return job


def wait(client, base):
    import time
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        result = client.get(base).json()
        if result["stage"] in ("done", "error"):
            return result
        time.sleep(.01)
    raise AssertionError("synthetic import timed out")


def rows_by(client, cid):
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    return {(row["raw_payer_account"], row["raw_payee_account"], row["amount"]): row["id"] for row in items}


def trace(client, cid, anchor, direction="target", x=5):
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(anchor)],
                                                     "direction": direction, "x": x})
    assert response.status_code == 200, response.text
    [detail] = response.json()["detail"]
    return detail


def graph(client, cid):
    response = client.get("/api/graph", params={"case_id": cid})
    assert response.status_code == 200, response.text
    return response.json()


def test_only_the_exactly_equal_later_outflow_is_drawn(client, make_case):
    cid = make_case("SYN proven destination")
    imported(client, cid, statement(A, ("2026-05-01 09:00:00", B, "进", "100.00"),
                                    ("2026-05-01 10:00:00", C, "出", "30.00"),
                                    ("2026-05-01 11:00:00", D, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor = ids[(B, A, "100.00")]
    detail = trace(client, cid, anchor)
    assert detail["picked_ids"] == [ids[(A, D, "100.00")]]
    assert detail["decision"] == {"status": "proven", "rule": "exact_amount"}
    value = graph(client, cid)
    assert {(edge["source"], edge["target"]) for edge in value["edges"]} == {(B, A), (A, D)}
    assert value["trace_pending"] == []


def test_two_equal_outflows_draw_nothing_and_mark_the_anchor(client, make_case):
    cid = make_case("SYN undecided destination")
    imported(client, cid, statement(A, ("2026-05-02 09:00:00", B, "进", "100.00"),
                                    ("2026-05-02 10:00:00", D, "出", "100.00"),
                                    ("2026-05-02 11:00:00", E, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor = ids[(B, A, "100.00")]
    detail = trace(client, cid, anchor)
    assert (detail["picked_ids"], detail["reason"]) == ([], "pending")
    assert detail["decision"] == {"status": "pending", "rule": "several_exact_amounts"}
    value = graph(client, cid)
    assert value["tracked_ids"] == [int(anchor)]
    assert value["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "several_exact_amounts"}]
    # The review the dot opens lists both candidates; the user's choice settles it.
    chosen = client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [int(ids[(A, E, "100.00")])]})
    assert chosen.status_code == 200, chosen.text
    assert graph(client, cid)["trace_pending"] == []


def test_an_unmatched_amount_is_not_drawn_and_marks_the_anchor(client, make_case):
    cid = make_case("SYN unproved destination")
    # 80 + 20 would be 100, but 50 more arrives between them.
    imported(client, cid, statement(A, ("2026-05-03 09:00:00", B, "进", "100.00"),
                                    ("2026-05-03 10:00:00", C, "出", "80.00"),
                                    ("2026-05-03 11:00:00", E, "进", "50.00"),
                                    ("2026-05-03 12:00:00", D, "出", "20.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor = ids[(B, A, "100.00")]
    detail = trace(client, cid, anchor)
    assert (detail["picked_ids"], detail["decision"]) == ([], {"status": "pending", "rule": "no_exact_amount"})
    assert graph(client, cid)["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "no_exact_amount"}]


def test_two_runs_that_both_sum_exactly_draw_nothing(client, make_case):
    """整进散出 only when the run is the one combination: 30+70 and 70+30 both make 100."""
    cid = make_case("SYN two exact runs")
    imported(client, cid, statement(A, ("2026-05-08 09:00:00", B, "进", "100.00"),
                                    ("2026-05-08 10:00:00", C, "出", "30.00"),
                                    ("2026-05-08 11:00:00", D, "出", "70.00"),
                                    ("2026-05-08 12:00:00", E, "出", "30.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor = ids[(B, A, "100.00")]
    detail = trace(client, cid, anchor)
    assert (detail["picked_ids"], detail["reason"]) == ([], "pending")
    assert detail["decision"] == {"status": "pending", "rule": "no_exact_amount"}
    assert graph(client, cid)["trace_pending"] == [{"anchor_id": anchor, "direction": "target", "reason": "no_exact_amount"}]


def test_a_run_longer_than_five_is_not_proven(client, make_case):
    """Six outflows of 10 after a 60 inflow: the run is longer than 整进散出 allows."""
    cid = make_case("SYN long run")
    imported(client, cid, statement(A, ("2026-05-09 09:00:00", B, "进", "60.00"),
                                    *((f"2026-05-09 1{index}:00:00", C, "出", "10.00") for index in range(6))), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    anchor = rows_by(client, cid)[(B, A, "60.00")]
    detail = trace(client, cid, anchor, x=6)
    assert (detail["picked_ids"], detail["decision"]) == ([], {"status": "pending", "rule": "no_exact_amount"})


def test_the_source_side_follows_the_same_rule(client, make_case):
    cid = make_case("SYN proven source")
    imported(client, cid, statement(A, ("2026-05-04 09:00:00", B, "进", "60.00"),
                                    ("2026-05-04 10:00:00", C, "进", "40.00"),
                                    ("2026-05-04 11:00:00", D, "出", "40.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    detail = trace(client, cid, ids[(A, D, "40.00")], direction="source")
    assert detail["picked_ids"] == [ids[(C, A, "40.00")]]


def test_destinations_between_main_accounts_are_drawn_after_import(client, make_case):
    cid = make_case("SYN main accounts chain")
    imported(client, cid, statement(B, ("2026-05-05 09:00:00", A, "进", "100.00"),
                                    ("2026-05-05 10:00:00", C, "出", "100.00")), "b.csv", mark_own=True)
    # C is not a main account yet: B's destination waits for the user.
    assert graph(client, cid)["tracked_ids"] == []
    imported(client, cid, statement(C, ("2026-05-05 10:00:00", B, "进", "100.00"),
                                    ("2026-05-05 11:00:00", D, "出", "30.00")), "c.csv", mark_own=True)
    value = graph(client, cid)
    assert {(edge["source"], edge["target"]) for edge in value["edges"]} == {(A, B), (B, C)}
    assert value["trace_pending"] == []
