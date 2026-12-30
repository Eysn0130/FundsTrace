"""Tracing draws only proven destinations, through the public API (F31, P4).

A later outflow of exactly the anchor's amount, unique among the nearest
candidates, is the anchor's destination by rule; so is the unbroken run of
the nearest outflows whose sum is exactly the anchor's amount. Anything else
is not drawn: the anchor keeps a dot that opens the trace review. After an
import, destinations between main accounts are drawn without a click.
Expected values come from the synthetic rows of each test.
"""
from contextlib import contextmanager
from decimal import Decimal

import pytest

from test_automatic_table_import import preview
from test_feedback_import_api import complete

HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,摘要"
A, B, C, D, E = ("6222000010000001", "6222000020000002", "6222000030000003",
                 "6222000040000004", "6222000050000005")
NAMES = {A: "甲", B: "乙", C: "丙", D: "丁", E: "戊"}


def statement(own, *rows):
    """A book that writes no balance: nothing in it shows what paid for a payment."""
    numbered = any(len(row) == 5 for row in rows)
    lines = [HEADER + (",交易流水号" if numbered else "")]
    for clock, counter, direction, amount, *serial in rows:
        cells = [clock, own, NAMES[own], counter, NAMES.get(counter, ""), direction, amount, "CNY", "转账"]
        if numbered:
            cells.append(serial[0] if serial else "")
        lines.append(",".join(cells))
    return ("\n".join(lines) + "\n").encode()


def closed(own, *rows, held="0.00"):
    """``statement`` with the balance after each row. The day before the first, 0.13 came and left ``held``."""
    from datetime import date, timedelta
    before = date.fromisoformat(min(row[0] for row in rows)[:10]) - timedelta(days=1)
    rows = ((f"{before} 08:00:00", E, "进", "0.13"), *rows)
    balance, balances = Decimal(held) - Decimal("0.13"), ["余额"]
    for _, _, direction, amount, *_ in rows:
        balance += Decimal(amount) if direction == "进" else -Decimal(amount)
        balances.append(f"{balance:.2f}")
    return "".join(f"{line},{value}\n" for line, value in zip(statement(own, *rows).decode().splitlines(), balances, strict=True)).encode()


@contextmanager
def drawn_by_amount(monkeypatch):
    """A case traced before v38, when an equal amount was enough to draw. For what happens to a drawn payment whose
    file goes: a payment in a file of its own is not proved by the balances of another."""
    from app import ledger_navigation
    with monkeypatch.context() as former:
        former.setattr(ledger_navigation, "_by_balances", lambda case_id, account, anchor, decision, direction: decision)
        yield


def main_book(own, day):
    """Close both ledgers around B→C. A matching local serial alone cannot prove that step."""
    if own == B:
        rows = [(day + " 07:00:00", E, "进", "1.00"), (day + " 08:00:00", E, "出", "1.00"),
                (day + " 09:00:00", A, "进", "100.00"),
                (day + " 10:00:00", C, "出", "100.00", "SYN-BC-001"),
                (day + " 11:00:00", E, "进", "1.00")]
        balances = ("1.00", "0.00", "100.00", "0.00", "1.00")
    else:
        assert own == C
        rows = [(day + " 09:00:00", E, "出", "2.00"),
                (day + " 10:00:00", B, "进", "100.00", "SYN-BC-001"),
                (day + " 11:00:00", D, "出", "30.00")]
        balances = ("0.00", "100.00", "70.00")
    lines = statement(own, *rows).decode().splitlines()
    return "".join(f"{line},{value}\n" for line, value in zip(lines, ("余额", *balances), strict=True)).encode()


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
    deadline = time.monotonic() + 120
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


@pytest.mark.parametrize("book, decision", [
    # Nothing was there before the 100.00: it paid the whole of the next 100.00.
    (lambda: closed(A, ("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00")),
     {"status": "proven", "rule": "exact_amount"}),
    # 30.00 was there and 30.00 went first: 70.00 of the payment at least, not the whole of it.
    (lambda: closed(A, ("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 10:00:00", C, "出", "30.00"),
                    ("2026-05-01 11:00:00", D, "出", "100.00"), held="30.00"), {"status": "pending", "rule": "balance_share"}),
    # 100.00 was there: it may have paid all of it.
    (lambda: closed(A, ("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 11:00:00", D, "出", "100.00"), held="100.00"),
     {"status": "pending", "rule": "balance_share"}),
    # The book writes no balance.
    (lambda: statement(A, ("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 10:00:00", C, "出", "30.00"),
                       ("2026-05-01 11:00:00", D, "出", "100.00")), {"status": "pending", "rule": "equal_sum_alone"}),
])
def test_an_equal_later_outflow_is_drawn_where_the_balances_prove_it(client, make_case, book, decision):
    cid = make_case("SYN proven destination")
    imported(client, cid, book(), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor = ids[(B, A, "100.00")]
    detail = trace(client, cid, anchor)
    assert detail["decision"] == decision
    value, proven = graph(client, cid), decision["status"] == "proven"
    assert detail["picked_ids"] == ([ids[(A, D, "100.00")]] if proven else [])
    assert {(edge["source"], edge["target"]) for edge in value["edges"]} == ({(B, A), (A, D)} if proven else {(B, A)})
    # A range is an answer, without a dot; what no balance shows stays open.
    assert [dot["reason"] for dot in value["trace_pending"]] == (["equal_sum_alone"] if decision["rule"] == "equal_sum_alone" else [])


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
    pending = [{"anchor_id": anchor, "direction": "target", "reason": "several_exact_amounts"}]
    # A candidate put on the canvas from the table answers nothing about this
    # anchor: the step is decided again and stays undecided (ruling on the dot).
    other = client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [int(ids[(A, D, "100.00")])]})
    assert other.status_code == 200, other.text
    assert graph(client, cid)["trace_pending"] == pending
    # The user's choice in the review the dot opens, at this anchor, settles it.
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"})
    assert review.status_code == 200, review.text
    current = graph(client, cid)["tracked_ids"]
    chosen = client.put("/api/track/state", json={"case_id": cid, "canvas_id": 0, "expected_ids": current,
                                                  "desired_ids": [*current, int(ids[(A, E, "100.00")])],
                                                  "review_token": review.json()["review"]["token"]})
    assert chosen.status_code == 200, chosen.text
    assert graph(client, cid)["trace_pending"] == []


def test_the_dot_goes_with_its_anchor_and_comes_back_with_it(client, make_case):
    """Ruling on the dot: removing the anchor removes its dot; the question is still open when it returns."""
    cid = make_case("SYN dot follows the anchor")
    imported(client, cid, statement(A, ("2026-05-02 09:00:00", B, "进", "100.00"),
                                    ("2026-05-02 10:00:00", D, "出", "100.00"),
                                    ("2026-05-02 11:00:00", E, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    assert trace(client, cid, anchor)["reason"] == "pending"
    removed = client.request("DELETE", "/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [int(anchor)]})
    assert removed.status_code == 200, removed.text
    assert graph(client, cid)["trace_pending"] == []
    assert client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [int(anchor)]}).status_code == 200
    assert [item["anchor_id"] for item in graph(client, cid)["trace_pending"]] == [anchor]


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
    # B's 60.00 could have paid D's 40.00 as well as C's 40.00: a range. Of E's 7.00 nothing else was left.
    imported(client, cid, closed(A, ("2026-05-04 09:00:00", B, "进", "60.00"),
                                 ("2026-05-04 10:00:00", C, "进", "40.00"),
                                 ("2026-05-04 11:00:00", D, "出", "40.00"), ("2026-05-04 12:00:00", D, "出", "60.00"),
                                 ("2026-05-04 13:00:00", E, "进", "7.00"), ("2026-05-04 14:00:00", D, "出", "7.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    detail = trace(client, cid, ids[(A, D, "40.00")], direction="source")
    assert (detail["picked_ids"], detail["decision"], detail["reason"]) == ([], {"status": "none", "rule": "balance_share"}, "range")
    assert graph(client, cid)["trace_pending"] == []
    assert trace(client, cid, ids[(A, D, "7.00")], direction="source")["picked_ids"] == [ids[(E, A, "7.00")]]


def test_destinations_between_main_accounts_are_drawn_after_import(client, make_case):
    cid = make_case("SYN main accounts chain")
    imported(client, cid, main_book(B, "2026-05-05"), "b.csv", mark_own=True)
    # C is not a main account yet: B's destination waits for the user.
    assert graph(client, cid)["tracked_ids"] == []
    imported(client, cid, main_book(C, "2026-05-05"), "c.csv", mark_own=True)
    value = graph(client, cid)
    assert {(edge["source"], edge["target"]) for edge in value["edges"]} == {(A, B), (B, C)}
    assert value["trace_pending"] == []


def mixed_statement(own, *rows):
    """A statement whose rows may name their own currency: (clock, counter, direction, amount[, currency])."""
    lines = [HEADER]
    for clock, counter, direction, amount, *currency in rows:
        lines.append(",".join([clock, own, NAMES[own], counter, NAMES.get(counter, ""), direction, amount,
                               (currency or ["CNY"])[0], "转账"]))
    return ("\n".join(lines) + "\n").encode()


def test_the_verdict_does_not_depend_on_how_many_records_are_shown(client, make_case):
    """Mid 1: the rule reads its own window (to the next inflow); N only limits what is listed."""
    cid = make_case("SYN window independent of N")
    imported(client, cid, closed(A, ("2026-05-11 09:00:00", B, "进", "100.00"),
                                    ("2026-05-11 10:00:00", C, "出", "30.00"),
                                    ("2026-05-11 11:00:00", D, "出", "70.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor = ids[(B, A, "100.00")]
    narrow, wide = trace(client, cid, anchor, x=1), trace(client, cid, anchor, x=5)
    assert narrow["decision"] == wide["decision"] == {"status": "proven", "rule": "exact_sum"}
    assert narrow["picked_ids"] == wide["picked_ids"] == [ids[(A, C, "30.00")], ids[(A, D, "70.00")]]
    assert narrow["candidate_ids"] == [ids[(A, C, "30.00")]]


@pytest.mark.parametrize("first", ["a.csv", "b.csv"])
def test_a_tie_the_sources_do_not_order_is_never_settled_by_import_order(client, make_case, first):
    """B2: 30 and 70 at one time from two files; 30+70 or 70+30 would be the run depending on IDs."""
    cid = make_case(f"SYN tie {first}")
    files = {"a.csv": statement(A, ("2026-05-12 09:00:00", B, "进", "100.00"),
                                ("2026-05-12 10:00:00", C, "出", "30.00"),
                                ("2026-05-12 11:00:00", E, "出", "30.00")),
             "b.csv": statement(A, ("2026-05-12 10:00:00", D, "出", "70.00"))}
    for name in (first, *(name for name in files if name != first)):
        imported(client, cid, files[name], name)
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    detail = trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert (detail["picked_ids"], detail["decision"]) == ([], {"status": "pending", "rule": "order_unknown"})


@pytest.mark.parametrize("first", ["a.csv", "b.csv"])
def test_a_tie_that_one_order_would_complete_is_never_settled_either(client, make_case, first):
    """B2: 30, then 40 and 70 at one time; 30+70 is the run only if 70 came first, which no source states."""
    cid = make_case(f"SYN partial tie {first}")
    files = {"a.csv": statement(A, ("2026-05-12 09:00:00", B, "进", "100.00"),
                                ("2026-05-12 10:00:00", C, "出", "30.00"),
                                ("2026-05-12 11:00:00", D, "出", "40.00")),
             "b.csv": statement(A, ("2026-05-12 11:00:00", E, "出", "70.00"))}
    for name in (first, *(name for name in files if name != first)):
        imported(client, cid, files[name], name)
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    detail = trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert (detail["picked_ids"], detail["decision"]) == ([], {"status": "pending", "rule": "order_unknown"})


@pytest.mark.parametrize(("second", "expected"), [("100.00", "reverse_ambiguous"), ("30.00", "no_exact_amount")])
def test_one_outflow_is_never_the_proven_destination_of_two_inflows(client, make_case, second, expected):
    """B3: 100 then 100 (or 30) arrive before one outflow of 100; neither inflow proves it alone."""
    cid = make_case(f"SYN two inflows {second}")
    imported(client, cid, statement(A, ("2026-05-13 09:00:00", B, "进", "100.00"),
                                    ("2026-05-13 09:30:00", E, "进", second),
                                    ("2026-05-13 10:00:00", D, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    first, later = ids[(B, A, "100.00")], ids[(E, A, second)]
    response = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(first), int(later)],
                                                     "direction": "target", "x": 5})
    assert response.status_code == 200, response.text
    decisions = {item["anchor_id"]: item["decision"] for item in response.json()["detail"]}
    assert decisions == {int(first): {"status": "pending", "rule": "window_empty"},
                         int(later): {"status": "pending", "rule": expected}}
    assert all(not item["picked_ids"] for item in response.json()["detail"])


def test_a_record_of_another_currency_breaks_the_run(client, make_case):
    """Low 5: 80+20 make the 100, but a USD outflow lies between the anchor and the run."""
    cid = make_case("SYN currency in the run")
    imported(client, cid, mixed_statement(A, ("2026-05-14 09:00:00", B, "进", "100.00"),
                                          ("2026-05-14 09:30:00", E, "出", "5.00", "USD"),
                                          ("2026-05-14 10:00:00", C, "出", "80.00"),
                                          ("2026-05-14 11:00:00", D, "出", "20.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    detail = trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert (detail["picked_ids"], detail["decision"]) == ([], {"status": "pending", "rule": "no_exact_amount"})


def test_automatic_tracing_never_puts_back_what_the_user_removed(client, make_case):
    """B4: the user took B→C off the default canvas; C's import may not draw it again."""
    cid = make_case("SYN removed stays removed")
    imported(client, cid, statement(B, ("2026-05-15 09:00:00", A, "进", "100.00"),
                                    ("2026-05-15 10:00:00", C, "出", "100.00")), "b.csv", mark_own=True)
    ids = rows_by(client, cid)
    inflow, outflow = int(ids[(A, B, "100.00")]), int(ids[(B, C, "100.00")])
    assert client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [inflow, outflow]}).status_code == 200
    removed = client.request("DELETE", "/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [outflow]})
    assert removed.status_code == 200, removed.text
    imported(client, cid, statement(C, ("2026-05-15 10:00:00", B, "进", "100.00"),
                                    ("2026-05-15 11:00:00", D, "出", "30.00")), "c.csv", mark_own=True)
    assert graph(client, cid)["tracked_ids"] == [inflow]


def test_withdrawing_a_batch_drops_its_dots_and_receipts_and_decides_again(client, database, make_case):
    """Mid 3: the dot named a withdrawn candidate; after the withdrawal the step is proven and shows no dot."""
    cid = make_case("SYN withdrawal re-decides")
    imported(client, cid, closed(A, ("2026-05-16 09:00:00", B, "进", "100.00"),
                                    ("2026-05-16 10:00:00", D, "出", "100.00")), "a.csv")
    competitor = imported(client, cid, statement(A, ("2026-05-16 10:30:00", E, "出", "100.00")), "e.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor = ids[(B, A, "100.00")]
    assert trace(client, cid, anchor)["decision"] == {"status": "pending", "rule": "several_exact_amounts"}
    assert [item["anchor_id"] for item in graph(client, cid)["trace_pending"]] == [anchor]
    withdrawn = client.delete(f"/api/batches/{competitor['result']['batch_id']}", params={"case_id": cid})
    assert withdrawn.status_code == 200, withdrawn.text
    assert graph(client, cid)["trace_pending"] == []
    assert database.q_raw("select count(*) n from trace_pending where case_id=?", [cid])[0]["n"] == 0
    # a2: a verified destination in a withdrawn batch takes its receipt with it.
    assert trace(client, cid, anchor)["picked_ids"] == [ids[(A, D, "100.00")]]
    assert database.q_raw("select count(*) n from trace_verifications where case_id=?", [cid])[0]["n"] == 1
    batch = database.q_raw("select batch_id from flows where id=?", [int(ids[(A, D, "100.00")])])[0]["batch_id"]
    assert client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code == 200
    assert database.q_raw("select count(*) n from trace_verifications where case_id=?", [cid])[0]["n"] == 0


def test_marking_a_main_account_draws_its_steps_and_an_unrelated_batch_changes_nothing(client, make_case):
    """Low 1, ruling on d1151cd: C marked by hand makes B's step provable and draws it, as an import
    would; an unrelated batch afterwards leaves the canvas as it is."""
    cid = make_case("SYN batch scoped")
    imported(client, cid, closed(B, ("2026-05-19 09:00:00", A, "进", "100.00"),
                                    ("2026-05-19 10:00:00", C, "出", "100.00")), "b.csv", mark_own=True)
    assert graph(client, cid)["tracked_ids"] == []
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": C}).status_code == 200
    drawn = sorted(graph(client, cid)["tracked_ids"])
    assert len(drawn) == 2
    imported(client, cid, statement(D, ("2026-05-19 12:00:00", E, "进", "5.00")), "d.csv", mark_own=True)
    assert sorted(graph(client, cid)["tracked_ids"]) == drawn


def test_a_batch_past_the_step_limit_is_owed_and_says_so(client, make_case):
    """Low 1 and M3, ruling on 88545dc: eleven inflows that could each start a step to a main account
    exceed the import's limit of ten; the import draws none of them and the receipt counts them; the
    background then draws them all."""
    import time
    cid = make_case("SYN step limit")
    imported(client, cid, statement(A, ("2026-05-20 08:00:00", E, "进", "1.00")), "a.csv", mark_own=True)
    rows = []
    for index in range(11):
        hour, minute = divmod(9 * 60 + index * 4, 60)
        rows += [(f"2026-05-21 {hour:02d}:{minute:02d}:00", E, "进", f"{index + 1}.00"),
                 (f"2026-05-21 {hour:02d}:{minute + 1:02d}:00", A, "出", f"{index + 1}.00")]
    job = imported(client, cid, closed(B, *rows), "b.csv", mark_own=True)
    assert job["result"]["trace_skipped"] == {"steps": 11, "limit": 10}
    deadline = time.monotonic() + 120
    while graph(client, cid)["trace_stale"]:
        assert time.monotonic() < deadline
        time.sleep(.2)
    assert len(graph(client, cid)["tracked_ids"]) == 22


def test_inflows_that_cannot_start_a_step_between_main_accounts_do_not_count(client, database, make_case):
    """M3: 250 inflows with no payment to a main account after them are no steps; the one that is is drawn."""
    cid = make_case("SYN possible steps")
    imported(client, cid, statement(A, ("2026-05-20 08:00:00", E, "进", "1.00")), "a.csv", mark_own=True)
    rows = [("2026-05-20 09:00:00", E, "进", "1000.00"), ("2026-05-20 09:30:00", A, "出", "1000.00")]
    rows += [(f"2026-05-21 {index // 60:02d}:{index % 60:02d}:00", E, "进", f"{index + 1}.00") for index in range(250)]
    job = imported(client, cid, closed(B, *rows), "b.csv", mark_own=True)
    assert "trace_skipped" not in job["result"]
    step = {row["id"] for row in database.q_raw("select id from flows where case_id=? and amount=1000", [cid])}
    assert set(graph(client, cid)["tracked_ids"]) == step and len(step) == 2


@pytest.mark.parametrize("order", [("b.csv", "c.csv"), ("c.csv", "b.csv")])
def test_steps_between_main_accounts_do_not_depend_on_import_order(client, make_case, order):
    cid = make_case(f"SYN main chain {'-'.join(order)}")
    files = {"b.csv": main_book(B, "2026-05-22"),
             "c.csv": main_book(C, "2026-05-22")}
    for name in order:
        imported(client, cid, files[name], name, mark_own=True)
    value = graph(client, cid)
    assert {(edge["source"], edge["target"]) for edge in value["edges"]} == {(A, B), (B, C)}
    assert value["trace_pending"] == []


def judge(client, cid, anchor, chosen):
    """The user adds ``chosen`` from the trace review opened at ``anchor``."""
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"})
    assert review.status_code == 200, review.text
    current = graph(client, cid)["tracked_ids"]
    response = client.put("/api/track/state", json={"case_id": cid, "canvas_id": 0, "expected_ids": current,
                                                    "desired_ids": sorted({*current, int(chosen)}),
                                                    "review_token": review.json()["review"]["token"]})
    assert response.status_code == 200, response.text


def judged_case(client, make_case, name):
    """100 in, then 100 out to D (a.csv) and 100 out to E (e.csv): undecided; the user chose E."""
    cid = make_case(name)
    imported(client, cid, statement(A, ("2026-05-23 09:00:00", B, "进", "100.00"),
                                    ("2026-05-23 10:00:00", D, "出", "100.00")), "a.csv")
    batch = imported(client, cid, statement(A, ("2026-05-23 11:00:00", E, "出", "100.00")), "e.csv")["result"]["batch_id"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor = ids[(B, A, "100.00")]
    assert trace(client, cid, anchor)["decision"] == {"status": "pending", "rule": "several_exact_amounts"}
    judge(client, cid, anchor, ids[(A, E, "100.00")])
    assert graph(client, cid)["trace_pending"] == []
    return cid, batch


def test_a_judgment_holds_when_the_step_is_traced_again(client, make_case):
    """Ruling on the dot: the user's judgment precedes the rule; tracing again draws the choice, no dot."""
    cid, _ = judged_case(client, make_case, "SYN judgment holds")
    ids = rows_by(client, cid)
    anchor, chosen = ids[(B, A, "100.00")], ids[(A, E, "100.00")]
    assert client.delete("/api/graph", params={"case_id": cid}).status_code == 200
    detail = trace(client, cid, anchor)
    assert (detail["picked_ids"], detail["decision"]) == ([chosen], {"status": "judged", "rule": "user_judgment"})
    value = graph(client, cid)
    assert ({str(key) for key in value["tracked_ids"]}, value["trace_pending"]) == ({anchor, chosen}, [])


def test_a_judgment_travels_with_the_case_package(client, make_case):
    cid, _ = judged_case(client, make_case, "SYN judgment travels")
    restored = client.post("/api/cases/import", files={"file": ("judged.fundcase", client.get(f"/api/cases/{cid}/export").content)})
    assert restored.status_code == 200, restored.text
    case = restored.json()["case_id"]
    ids = rows_by(client, case)
    anchor, chosen = ids[(B, A, "100.00")], ids[(A, E, "100.00")]
    assert graph(client, case)["trace_pending"] == []
    detail = trace(client, case, anchor)
    assert (detail["picked_ids"], detail["decision"]) == ([chosen], {"status": "judged", "rule": "user_judgment"})
    assert graph(client, case)["trace_pending"] == []


def test_a_judgment_whose_choice_was_withdrawn_sleeps_visibly(client, make_case):
    """The chosen record's batch is withdrawn: the dot comes back saying so, and the rule,
    which could now prove the other outflow, does not quietly take the judgment's place."""
    cid, batch = judged_case(client, make_case, "SYN judgment sleeps")
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    assert client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code == 200
    gone = [{"anchor_id": anchor, "direction": "target", "reason": "judgment_record_gone"}]
    assert graph(client, cid)["trace_pending"] == gone
    detail = trace(client, cid, anchor)
    assert (detail["picked_ids"], detail["decision"]) == ([], {"status": "pending", "rule": "judgment_record_gone"})
    assert graph(client, cid)["trace_pending"] == gone
    # The same record imported again is another record: the judgment does not wake by itself.
    imported(client, cid, statement(A, ("2026-05-23 11:00:00", E, "出", "100.00")), "e.csv")
    assert graph(client, cid)["trace_pending"] == gone
    # A new judgment answers it again.
    judge(client, cid, anchor, rows_by(client, cid)[(A, D, "100.00")])
    assert graph(client, cid)["trace_pending"] == []


def dated_statement(own, *rows):
    """A statement that states only the date of each record."""
    lines = [HEADER.replace("交易时间", "交易日期")]
    for day, counter, direction, amount in rows:
        lines.append(",".join([day, own, NAMES[own], counter, NAMES.get(counter, ""), direction, amount, "CNY", "转账"]))
    return ("\n".join(lines) + "\n").encode()


@pytest.mark.parametrize("dated_side", ["candidate", "boundary"])
def test_a_record_dated_on_the_boundary_day_is_never_placed_before_it(client, make_case, dated_side):
    """H1: a date-only record on the day of the window boundary may come before or after it."""
    cid = make_case(f"SYN dated {dated_side}")
    if dated_side == "candidate":
        imported(client, cid, statement(A, ("2026-04-30 10:00:00", B, "进", "100.00"),
                                        ("2026-05-01 10:00:00", E, "进", "50.00")), "timed.csv")
        imported(client, cid, dated_statement(A, ("2026-05-01", D, "出", "100.00")), "dated.csv")
    else:
        imported(client, cid, statement(A, ("2026-04-30 10:00:00", B, "进", "100.00"),
                                        ("2026-05-01 10:00:00", D, "出", "100.00")), "timed.csv")
        imported(client, cid, dated_statement(A, ("2026-05-01", E, "进", "50.00")), "dated.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    detail = trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert (detail["picked_ids"], detail["decision"]) == ([], {"status": "pending", "rule": "order_unknown"})


@pytest.mark.parametrize("dated_side", ["competitor", "edge"])
def test_a_dated_competitor_on_the_edge_day_counts_against_the_proof(client, make_case, dated_side):
    """H1, the reverse bound: an inflow that may follow the last outflow competes for the step."""
    cid = make_case(f"SYN dated reverse {dated_side}")
    if dated_side == "competitor":
        imported(client, cid, statement(A, ("2026-05-02 10:00:00", C, "出", "5.00"),
                                        ("2026-05-02 12:00:00", B, "进", "100.00"),
                                        ("2026-05-02 13:00:00", D, "出", "100.00")), "timed.csv")
        imported(client, cid, dated_statement(A, ("2026-05-02", E, "进", "100.00")), "dated.csv")
    else:
        imported(client, cid, statement(A, ("2026-05-02 09:00:00", E, "进", "100.00"),
                                        ("2026-05-02 12:00:00", B, "进", "100.00"),
                                        ("2026-05-02 13:00:00", D, "出", "100.00")), "timed.csv")
        imported(client, cid, dated_statement(A, ("2026-05-02", C, "出", "5.00")), "dated.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    detail = trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert detail["picked_ids"] == []
    assert detail["decision"]["status"] == "pending"


def test_steps_between_main_accounts_with_an_unfolded_mirror_do_not_depend_on_import_order(client, make_case):
    """H2: C's ledger records B's payment five minutes later, too far to fold. Until judged, that record may
    as well be a second payment of B, which B's ledger does not show, so B's step from A is not proven
    (second external review of 2026-12-10, item 1): in either import order it is not drawn by rule."""
    files = {"b.csv": statement(B, ("2026-05-24 09:00:00", A, "进", "100.00"), ("2026-05-24 10:00:00", C, "出", "100.00")),
             "c.csv": statement(C, ("2026-05-24 10:05:00", B, "进", "100.00"), ("2026-05-24 11:00:00", D, "出", "30.00"))}
    seen = []
    for order in (("b.csv", "c.csv"), ("c.csv", "b.csv")):
        cid = make_case(f"SYN unfolded mirror {'-'.join(order)}")
        for name in order:
            imported(client, cid, files[name], name, mark_own=True)
        value = graph(client, cid)
        names = {value: key for key, value in rows_by(client, cid).items()}
        seen.append((sorted(names.get(str(key)) for key in value["tracked_ids"]),
                     sorted((edge["source"], edge["target"]) for edge in value["edges"]),
                     sorted((names.get(str(item["anchor_id"])), item["reason"]) for item in value["trace_pending"])))
    # The step between the two main accounts is not drawn by rule in either order.
    assert seen == [([], [], []), ([], [], [])]


def facts(client, cid):
    """The canvas and its dots by original facts (payer, payee, amount), not IDs."""
    names = {value: key for key, value in rows_by(client, cid).items()}
    value = graph(client, cid)
    return (sorted(names[str(key)] for key in value["tracked_ids"]),
            sorted((names[item["anchor_id"]], item["reason"]) for item in value["trace_pending"]))


def test_a_withdrawn_destination_marks_its_anchor_and_returns_with_its_batch(client, make_case, monkeypatch):
    """M1 (a): the proven destination's batch is withdrawn, then imported again."""
    cid = make_case("SYN destination withdrawn")
    imported(client, cid, statement(A, ("2026-05-25 09:00:00", B, "进", "100.00")), "a.csv")
    destination = statement(A, ("2026-05-25 10:00:00", D, "出", "100.00"))
    batch = imported(client, cid, destination, "d.csv")["result"]["batch_id"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    with drawn_by_amount(monkeypatch):
        assert trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])["decision"]["status"] == "proven"
    assert facts(client, cid) == ([(A, D, "100.00"), (B, A, "100.00")], [])
    assert client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code == 200
    assert facts(client, cid) == ([(B, A, "100.00")], [((B, A, "100.00"), "destination_withdrawn")])
    imported(client, cid, destination, "d.csv")
    # No balance is written: back, it is the one equal amount, and open.
    assert facts(client, cid) == ([(B, A, "100.00")], [((B, A, "100.00"), "equal_sum_alone")])


def test_a_withdrawn_competitor_returns_with_its_dot(client, make_case):
    """M1 (b), Mid 2: the competitor's batch is withdrawn (the step is proven and drawn), then imported
    again: the canvas is exactly as before the withdrawal."""
    cid = make_case("SYN competitor withdrawn")
    imported(client, cid, closed(A, ("2026-05-26 09:00:00", B, "进", "100.00"),
                                    ("2026-05-26 10:00:00", D, "出", "100.00")), "a.csv")
    competitor = statement(A, ("2026-05-26 11:00:00", E, "出", "100.00"))
    batch = imported(client, cid, competitor, "e.csv")["result"]["batch_id"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    assert trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])["decision"]["rule"] == "several_exact_amounts"
    assert facts(client, cid) == ([(B, A, "100.00")], [((B, A, "100.00"), "several_exact_amounts")])
    assert client.delete(f"/api/batches/{batch}", params={"case_id": cid}).status_code == 200
    assert facts(client, cid) == ([(A, D, "100.00"), (B, A, "100.00")], [])
    imported(client, cid, competitor, "e.csv")
    assert facts(client, cid) == ([(B, A, "100.00")], [((B, A, "100.00"), "several_exact_amounts")])


def test_withdrawing_the_anchor_keeps_the_receipt_of_a_retained_record(client, database, make_case, monkeypatch):
    """L3: a verification belongs to its record's original row, not to the anchor that led to it."""
    cid = make_case("SYN receipt outlives its anchor")
    anchor_batch = imported(client, cid, statement(A, ("2026-05-27 09:00:00", B, "进", "100.00")), "a.csv")["result"]["batch_id"]
    imported(client, cid, statement(A, ("2026-05-27 10:00:00", D, "出", "100.00")), "d.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    with drawn_by_amount(monkeypatch):
        assert trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])["decision"]["status"] == "proven"
    count = "select count(*) n from trace_verifications where case_id=?"
    assert database.q_raw(count, [cid])[0]["n"] == 1
    assert client.delete(f"/api/batches/{anchor_batch}", params={"case_id": cid}).status_code == 200
    assert database.q_raw(count, [cid])[0]["n"] == 1
    # Its file was read again without the anchor's: the check stands on the record that has the row now.
    kept = rows_by(client, cid)[(A, D, "100.00")]
    from app.services import trace_review
    receipt = trace_review.stored_verification(cid, kept)
    assert (receipt["flow_id"], receipt["anchor_id"], receipt["business_status"]) == (str(kept), None, "verified")
    assert receipt["citation"]["source_id"] in {row["source_id"] for row in database.q_raw(
        "select source_id from import_sources where case_id=?", [cid])}
    # It still travels in a package, without the anchor that is gone.
    restored = client.post("/api/cases/import", files={"file": ("kept.fundcase", client.get(f"/api/cases/{cid}/export").content)})
    assert restored.status_code == 200, restored.text
    assert database.q_raw(count, [restored.json()["case_id"]])[0]["n"] == 1


def test_a_removal_marker_of_a_record_gone_does_not_raise_the_package_format(client, database, make_case):
    """L1: a removal marker alone raises the package to the trace_state layer; one of a record gone does not."""
    import io
    import json
    import zipfile
    cid = make_case("SYN stale marker")
    imported(client, cid, statement(A, ("2026-05-28 09:00:00", B, "进", "100.00")), "a.csv")
    database.x("insert into untracked_flows(case_id,canvas_id,flow_id) values (?,0,?)", [cid, 987654321])
    meta = json.loads(zipfile.ZipFile(io.BytesIO(client.get(f"/api/cases/{cid}/export").content)).read("meta.json"))
    assert "trace_state" not in meta.get("layers", [])
    anchor = int(rows_by(client, cid)[(B, A, "100.00")])
    assert client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [anchor]}).status_code == 200
    assert client.request("DELETE", "/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [anchor]}).status_code == 200
    meta = json.loads(zipfile.ZipFile(io.BytesIO(client.get(f"/api/cases/{cid}/export").content)).read("meta.json"))
    assert meta["layers"][-1] == "trace_state"


def test_too_many_unordered_records_are_order_unknown_and_say_why(client, make_case):
    """L4: thirty outflows at one time from two files, no source order; weighing every order is over budget."""
    cid = make_case("SYN tie budget")
    imported(client, cid, mixed_statement(A, ("2026-05-29 09:00:00", B, "进", "100.00"),
                                           *[("2026-05-29 10:00:00", D, "出", f"{index}.00") for index in range(1, 16)]), "a.csv")
    imported(client, cid, mixed_statement(A, *[("2026-05-29 10:00:00", E, "出", f"{index}.50") for index in range(1, 16)]), "b.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    detail = trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert (detail["picked_ids"], detail["decision"]) == (
        [], {"status": "pending", "rule": "order_unknown", "note": "tie_budget_exceeded"})


F = "6222000060000006"
NAMES[F] = "己"


@pytest.mark.parametrize("first", ["t.csv", "d.csv"])
def test_a_date_only_record_keeps_the_timed_order_of_its_day(client, make_case, first):
    """Mid 1 (the reviewer's case): 30+70 on 05-01 is the only run; E's 2.00 dated 05-02 may stand
    anywhere in that day, but the timed records keep their order, so no other run appears."""
    cid = make_case(f"SYN dated keeps order {first}")
    files = {"t.csv": closed(A, ("2026-05-01 09:00:00", B, "进", "100.00"), ("2026-05-01 10:00:00", C, "出", "30.00"),
                                ("2026-05-01 11:00:00", D, "出", "70.00"), ("2026-05-02 09:00:00", E, "出", "70.00"),
                                ("2026-05-02 10:00:00", F, "出", "5.00"), ("2026-05-02 11:00:00", B, "出", "30.00")),
             "d.csv": dated_statement(A, ("2026-05-02", E, "出", "2.00"))}
    for name in (first, *(name for name in files if name != first)):
        imported(client, cid, files[name], name)
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = {key: value for key, value in rows_by(client, cid).items()}
    detail = trace(client, cid, ids[(B, A, "100.00")])
    assert detail["decision"] == {"status": "proven", "rule": "exact_sum"}
    names = {value: key for key, value in ids.items()}
    assert sorted(names[item][1:] for item in detail["picked_ids"]) == [(C, "30.00"), (D, "70.00")]


def test_a_date_only_record_that_could_make_another_run_is_order_unknown(client, make_case):
    """Mid 1: a 70.00 dated 05-01 may come before D's 70.00 that day; 30+70 then has two meanings."""
    cid = make_case("SYN dated competes")
    imported(client, cid, statement(A, ("2026-04-30 10:00:00", B, "进", "100.00"), ("2026-05-01 10:00:00", C, "出", "30.00"),
                                    ("2026-05-01 11:00:00", D, "出", "70.00")), "t.csv")
    imported(client, cid, dated_statement(A, ("2026-05-01", E, "出", "70.00")), "d.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    detail = trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert (detail["picked_ids"], detail["decision"]) == ([], {"status": "pending", "rule": "order_unknown"})


@pytest.mark.parametrize("order", ["trace first", "import first"])
def test_the_canvas_does_not_depend_on_tracing_before_or_after_an_import(client, make_case, order):
    """Mid 2: a.csv proves D; e.csv brings a competitor. Traced before or after e.csv, the canvas is the
    current decision plus what the user did: the anchor with its dot, D not drawn."""
    cid = make_case(f"SYN timing {order}")
    imported(client, cid, closed(A, ("2026-05-30 09:00:00", B, "进", "100.00"),
                                    ("2026-05-30 10:00:00", D, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    competitor = statement(A, ("2026-05-30 11:00:00", E, "出", "100.00"))
    if order == "trace first":
        assert trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])["decision"]["status"] == "proven"
        imported(client, cid, competitor, "e.csv")
    else:
        imported(client, cid, competitor, "e.csv")
        trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert facts(client, cid) == ([(B, A, "100.00")], [((B, A, "100.00"), "several_exact_amounts")])


def test_a_record_the_user_put_on_the_canvas_stays_when_the_step_turns_undecided(client, make_case):
    """Mid 2: D was drawn by the rule, then put on the canvas by hand too; it stays."""
    cid = make_case("SYN affirmed")
    imported(client, cid, closed(A, ("2026-05-31 09:00:00", B, "进", "100.00"),
                                    ("2026-05-31 10:00:00", D, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    assert trace(client, cid, ids[(B, A, "100.00")])["decision"]["status"] == "proven"
    assert client.post("/api/track", json={"case_id": cid, "canvas_id": 0, "flow_ids": [int(ids[(A, D, "100.00")])]}).status_code == 200
    imported(client, cid, statement(A, ("2026-05-31 11:00:00", E, "出", "100.00")), "e.csv")
    assert facts(client, cid) == ([(A, D, "100.00"), (B, A, "100.00")], [((B, A, "100.00"), "several_exact_amounts")])


def test_an_inflow_of_another_currency_does_not_end_a_step_between_main_accounts(client, make_case):
    """Low 1: a USD inflow between B's CNY inflow and its CNY payment to A leaves the step possible."""
    cid = make_case("SYN currency in possible step")
    imported(client, cid, statement(A, ("2026-06-01 08:00:00", E, "进", "1.00")), "a.csv", mark_own=True)
    book = mixed_statement(B, ("2026-06-01 07:00:00", E, "进", "1.00"), ("2026-06-01 07:30:00", E, "出", "1.00"),
                           ("2026-06-01 09:00:00", E, "进", "100.00"), ("2026-06-01 09:10:00", E, "进", "7.00", "USD"),
                           ("2026-06-01 09:30:00", A, "出", "100.00")).decode().splitlines()
    balances = ("余额", "1.00", "0.00", "100.00", "7.00", "0.00")
    imported(client, cid, "".join(f"{line},{value}\n" for line, value in zip(book, balances, strict=True)).encode(), "b.csv", mark_own=True)
    ids = rows_by(client, cid)
    assert {str(key) for key in graph(client, cid)["tracked_ids"]} == {ids[(E, B, "100.00")], ids[(B, A, "100.00")]}


# Ruling A of the third review: the decision reads its own window only ----------------

def test_a_boundary_time_group_across_the_window_is_still_order_unknown(client, make_case):
    """The next inflow and an outflow share 10:00; the whole group belongs to the window's end."""
    cid = make_case("SYN boundary group")
    imported(client, cid, statement(A, ("2026-06-02 09:00:00", B, "进", "100.00"),
                                    ("2026-06-02 10:00:00", D, "出", "100.00")), "a.csv")
    imported(client, cid, statement(A, ("2026-06-02 10:00:00", E, "进", "50.00")), "b.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    detail = trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])
    assert (detail["picked_ids"], detail["decision"]) == ([], {"status": "pending", "rule": "order_unknown"})


def test_a_record_past_the_window_does_not_change_the_decision(client, database, make_case, flow_row):
    """A zoned record after the next inflow, or a batch there withdrawn, leaves the step as it was."""
    from test_cases import insert_flow
    cid = make_case("SYN past the window")
    imported(client, cid, closed(A, ("2026-06-03 09:00:00", B, "进", "100.00"),
                                    ("2026-06-03 10:00:00", D, "出", "100.00"),
                                    ("2026-06-03 11:00:00", E, "进", "40.00")), "a.csv")
    later = imported(client, cid, statement(A, ("2026-06-03 12:00:00", C, "出", "100.00")), "c.csv")["result"]["batch_id"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    proven = {"status": "proven", "rule": "exact_amount"}
    assert trace(client, cid, anchor)["decision"] == proven
    insert_flow(database, cid, flow_row, trade_no="SYN-ZONED", trade_time="2026-06-04 09:00:00",
                trade_time_utc="2026-06-04 01:00:00", payer_account=A, payer_name="甲", payee_account=C,
                payee_name="丙", self_account=A, self_name="甲", amount=5)
    assert trace(client, cid, anchor)["decision"] == proven
    assert client.delete(f"/api/batches/{later}", params={"case_id": cid}).status_code == 200
    assert trace(client, cid, anchor)["decision"] == proven


@pytest.mark.parametrize(("count", "rule"), [(200, "no_exact_amount"), (201, "window_limit")])
def test_only_the_records_in_the_window_count_toward_its_bound(client, make_case, count, rule):
    cid = make_case(f"SYN window bound {count}")
    rows = [("2026-06-05 08:00:00", B, "进", "100000.00")]
    rows += [(f"2026-06-05 {9 + index // 60:02d}:{index % 60:02d}:00", D, "出", f"{index + 1}.01") for index in range(count)]
    rows += [("2026-06-05 20:00:00", E, "进", "3.00")]
    rows += [(f"2026-06-06 {9 + index // 60:02d}:{index % 60:02d}:00", D, "出", f"{index + 1}.03") for index in range(50)]
    imported(client, cid, statement(A, *rows), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    from app import db
    anchor = db.q("select id from flows where case_id=? and payee_account=? and amount=100000", [cid, A])[0]["id"]
    assert trace(client, cid, anchor)["decision"] == {"status": "pending", "rule": rule}


@pytest.mark.parametrize("day", ["2026-05-01", "2026-05-02"])
def test_an_unordered_record_of_the_anchor_day_that_changes_nothing_leaves_the_one_equal_amount(client, make_case, day):
    """Mid 1 of the re-review: a date-only 3.00 on the anchor's day may come before or after it; either way D's 100 is
    the one equal amount. With no balance written that proves nothing."""
    cid = make_case(f"SYN anchor day {day}")
    imported(client, cid, dated_statement(A, ("2026-05-01", B, "进", "100.00"), (day, C, "出", "3.00"),
                                           ("2026-05-03", D, "出", "100.00")), "dated.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    assert trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])["decision"] == {"status": "pending", "rule": "equal_sum_alone"}


def test_an_unordered_record_of_the_anchor_day_that_changes_the_answer_is_order_unknown(client, make_case):
    cid = make_case("SYN anchor day matters")
    imported(client, cid, dated_statement(A, ("2026-05-01", B, "进", "100.00"), ("2026-05-01", C, "出", "100.00"),
                                           ("2026-05-03", D, "出", "100.00")), "dated.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    assert trace(client, cid, rows_by(client, cid)[(B, A, "100.00")])["decision"] == {"status": "pending", "rule": "order_unknown"}


def test_nothing_of_the_other_kind_after_the_anchor_is_nothing_to_decide(client, make_case):
    """Mid 2 of the re-review: a later inflow but no outflow at all: no dot, the basis is named."""
    cid = make_case("SYN nothing to spend")
    imported(client, cid, statement(A, ("2026-05-04 09:00:00", B, "进", "100.00"), ("2026-05-04 10:00:00", E, "进", "50.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    anchor = rows_by(client, cid)[(B, A, "100.00")]
    detail = trace(client, cid, anchor)
    assert (detail["decision"], detail["reason"]) == ({"status": "none", "rule": None}, "no_candidates")
    assert graph(client, cid)["trace_pending"] == []
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"}).json()
    assert review["review"]["trace_steps"][0]["basis"] == "no_record_after"
    # An outflow after the next inflow: there is something to decide, and the window is empty.
    imported(client, cid, statement(A, ("2026-05-04 11:00:00", D, "出", "100.00")), "d.csv")
    assert trace(client, cid, anchor)["decision"] == {"status": "pending", "rule": "window_empty"}
