"""Strict canvas paths order each step on the transit account's ledger, like the whole-case analysis."""
import pytest

from test_analysis_ledger_clock import close_ledgers, compared_cell, confirmed_delayed_case, day_sources, plain, run
from test_cross_source_support import register
from test_event_import import csv_rows
from test_folder_evidence import accepted
from test_ledger_mirror_pairs import ledger, listing
from test_mirror_pending_groups import decide


def tracked(client, case, *, by_ledger=False):
    rows = client.get(f"/api/v1/cases/{case}/flows", params={"granularity": "observations"}).json()["items"]
    response = client.post("/api/track", json={"case_id": case, "flow_ids": [row["id"] for row in rows]})
    assert response.status_code == 200, response.text
    if by_ledger:
        # The serial is local to its own ledger.
        return {(row["raw_self_account"], row["trade_no"]): row for row in rows}
    return {row["trade_no"]: row for row in rows}


def strict(client, case, source, target, mode="chronological", **window):
    response = client.post("/api/canvas/investigation/paths", json={
        "case_id": case, "start_account": source, "end_account": target, "mode": mode, **window})
    assert response.status_code == 200, response.text
    return response.json()


def left_out(result):
    """Distinct consecutive pairs a strict search left open, and those it found debit first."""
    return (result["summary"]["excluded_unproved_order_step_count"], result["summary"]["excluded_reversed_order_step_count"])


def step_times(path):
    return [(step["first_time"], step["first_time_precision"], step["last_time"], step["last_time_precision"])
            for step in path["steps"]]


def checks(result):
    return [[(check["display_account"], check["credit_time"], check["credit_time_source"], check["debit_time"],
              check["debit_time_source"], check["order"]) for check in path["hop_checks"]] for path in result["paths"]]


@pytest.mark.parametrize("payee_first", [False, True])
def test_confirmed_delayed_credit_gives_no_strict_path_in_either_import_order(client, make_case, monkeypatch, payee_first):
    case, rows = confirmed_delayed_case(client, make_case, monkeypatch, payee_first)
    tracked(client, case)
    # B was credited at 10:03, after it paid C at 10:01: the relation exists, the strict order does not.
    result = strict(client, case, "SYN-A", "SYN-C")
    assert result["paths"] == [] and left_out(result) == (0, 1)
    # The whole-case analysis reaches the same conclusion from the same records.
    analysed, _, _ = run(client, case, "SYN-A", "SYN-C", minimum="37.41", window=5)
    [timed] = analysed["paths"]["paths"]
    assert (timed["temporal_status"], timed["hop_checks"][0]["order"]) == ("reversed", "debit_first")
    relation = strict(client, case, "SYN-A", "SYN-C", "topological")
    [path] = relation["paths"]
    assert path["display_accounts"] == ["SYN-A", "SYN-B", "SYN-C"] and "hop_checks" not in path
    # The confirmed transfer displays A's payment time whichever record was imported first.
    assert step_times(path) == [("2026-06-02 10:00:00", "time", "2026-06-02 10:00:00", "time"),
                                ("2026-06-02 10:01:00", "time", "2026-06-02 10:01:00", "time")]
    shown = {flow["id"]: (flow["trade_time"], flow["trade_time_precision"], flow["trade_time_entry_id"]) for flow in relation["flows"]}
    assert shown[path["steps"][0]["flow_ids"][0]] == ("2026-06-02 10:00:00", "time", rows["SYN-A1"]["id"])
    # Each original record keeps its own time in the evidence.
    [transfer] = [flow for flow in relation["flows"] if flow["id"] == path["steps"][0]["flow_ids"][0]]
    assert {item["flow_id"]: item["trade_time"] for item in transfer["provenance"]} == {
        rows["SYN-A1"]["id"]: "2026-06-02 10:00:00", rows["SYN-B1"]["id"]: "2026-06-02 10:03:00"}
    # The credit the order rests on is B's own record, and it reads back to its cell from either side.
    assert timed["hop_checks"][0]["credit_entry_id"] == rows["SYN-B1"]["id"]
    cell = compared_cell(client, case, rows["SYN-B1"]["id"])
    assert cell == ("payee.csv", 3, "SYN-B", "2026-06-02 10:03:00")
    [credit] = [item for item in transfer["provenance"] if item["flow_id"] == rows["SYN-B1"]["id"]]
    assert [(source["member_path"], source["member_row"]) for source in credit["sources"]] == [(cell[0], str(cell[1]))]


@pytest.mark.parametrize(("credit_time", "orders", "split", "found", "excluded"), [
    ("2026-01-02", None, False, [], (1, 0)),
    # A number on one entry only, the same number twice, or numbers from two files compare nothing.
    ("2026-01-02", ("1", ""), False, [], (1, 0)),
    ("2026-01-02", ("1", "1"), False, [], (1, 0)),
    ("2026-01-02", ("1", "2"), True, [], (1, 0)),
    ("2026-01-02", ("1", "2"), False,
     [[("SYN-B", "2026-01-02", "own_ledger", "2026-01-02 00:05:00", "own_ledger", "credit_first")]], (0, 0)),
    ("2026-01-02", ("2", "1"), False, [], (0, 1)),
    # A written midnight may be a dropped time of day: it orders only as its date.
    ("2026-01-02 00:00:00", None, False, [], (1, 0)),
    ("2026-01-02 00:10:00", None, False, [], (0, 1)),
    ("2026-01-01", None, False,
     [[("SYN-B", "2026-01-01", "own_ledger", "2026-01-02 00:05:00", "own_ledger", "credit_first")]], (0, 0)),
])
def test_date_only_credit_is_a_strict_step_only_when_its_order_is_proved(client, make_case, credit_time, orders, split,
                                                                       found, excluded):
    case = make_case("Synthetic canvas date-only credit")
    accepted(client, case, day_sources(credit_time, orders=orders, split=split), scope_bank=None)
    tracked(client, case)
    result = strict(client, case, "SYN-X", "SYN-Z")
    assert checks(result) == found
    assert left_out(result) == excluded
    # The relation and its original amounts stay available without an order.
    relation = strict(client, case, "SYN-X", "SYN-Z", "topological")
    [path] = relation["paths"]
    assert [step["funds"]["totals"][0]["upper"] for step in path["steps"]] == ["100.00", "100.00"]
    # A record of no known time of day shows its date, not a stored midnight, wherever the dialog lists it.
    dated = credit_time[11:] in ("", "00:00:00")
    credit = (credit_time[:10], "date") if dated else (credit_time, "time")
    assert step_times(path) == [(*credit, *credit), ("2026-01-02 00:05:00", "time", "2026-01-02 00:05:00", "time")]
    assert sorted((flow["trade_time"], flow["trade_time_precision"]) for flow in relation["flows"]) == sorted([
        (credit_time[:10] + " 00:00:00" if dated else credit_time, credit[1]), ("2026-01-02 00:05:00", "time")])
    if found:
        assert step_times(result["paths"][0]) == step_times(path)
    # The whole-case analysis reaches the same order from the same records.
    analysed, _, _ = run(client, case, "SYN-X", "SYN-Z", minimum="100.00", window=1440)
    assert (analysed["paths"]["paths"][0]["temporal_status"] == "continuous") == bool(found)


@pytest.mark.parametrize("payee_first", [False, True])
def test_same_second_folded_transfer_is_one_strict_path_in_either_import_order(client, make_case, payee_first):
    case = make_case("Synthetic canvas same-second mirror")
    stamp = "2026-06-02 10:00:00"
    payer = ("payer.csv", csv_rows([plain("SYN-A", "SYN-A", "SYN-B", stamp, "SYN-B1", "58.93")]))
    payee = ("payee.csv", csv_rows([plain("SYN-B", "SYN-A", "SYN-B", stamp, "SYN-B1", "141.07", "1"),
                                    plain("SYN-B", "SYN-B", "SYN-C", stamp, "SYN-B2", "100.00", "2")]))
    for source in ((payee, payer) if payee_first else (payer, payee)):
        accepted(client, case, [source], scope_bank=None)
    rows = tracked(client, case, by_ledger=True)
    close_ledgers(client, case)
    result = strict(client, case, "SYN-A", "SYN-C")
    assert checks(result) == [[("SYN-B", stamp, "own_ledger", stamp, "own_ledger", "credit_first")]]
    [check] = result["paths"][0]["hop_checks"]
    assert (check["credit_entry_id"], check["debit_entry_id"]) == (rows["SYN-B", "SYN-B1"]["id"], rows["SYN-B", "SYN-B2"]["id"])


def compared(check):
    """The fields of a hop check that both the canvas and the whole-case analysis state."""
    return tuple(check[side + field] for side in ("credit", "debit")
                 for field in ("_time", "_time_precision", "_time_source", "_entry_id")) + (check["order"],)


def judged_pair(client, make_case, payee_first, onward, paid="2026-06-02 10:00:00", credited="2026-06-07 10:05:00"):
    """A pays B 41.07 at ``paid``; B's ledger credits it at ``credited`` and pays C at ``onward``.

    The two records of A paying B are 5 days apart (past the three-day rule,
    F35): no rule folds them and the user judges them one transfer.
    """
    case = make_case("Synthetic canvas judged pair")
    payer = ("payer.csv", csv_rows([plain("SYN-A", "SYN-A", "SYN-B", paid, "SYN-A1", "58.93")]))
    later = onward > credited
    payee = ("payee.csv", csv_rows([plain("SYN-B", "SYN-B", "SYN-C", onward, "SYN-B0", "58.93", "2" if later else "1"),
                                    plain("SYN-B", "SYN-A", "SYN-B", credited, "SYN-B1", "100.00",
                                          "1" if later else "2")]))
    for source in ((payee, payer) if payee_first else (payer, payee)):
        accepted(client, case, [source], scope_bank=None)
    rows = tracked(client, case)
    before = strict(client, case, "SYN-A", "SYN-C")
    graph = client.get("/api/graph", params={"case_id": case}).json()
    [group] = graph["mirror_pending"]
    decided = client.post(f"/api/v1/cases/{case}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": "same",
        "analysis_revision": graph["analysis_revision"]})
    assert decided.status_code == 200, decided.text
    return case, rows, before


@pytest.mark.parametrize("payee_first", [False, True])
def test_a_pair_judged_the_same_transfer_is_timed_at_the_payee_credit(client, make_case, payee_first):
    case, rows, before = judged_pair(client, make_case, payee_first, "2026-06-02 10:01:00")
    # Undecided: A's record of 10:00 is a separate observation and keeps its own time, marked as A's ledger.
    assert checks(before) == [[("SYN-B", "2026-06-02 10:00:00", "counterparty_ledger",
                                "2026-06-02 10:01:00", "own_ledger", "credit_first")]]
    # One transfer now: B's ledger credits it 5 days after B paid C.
    after = strict(client, case, "SYN-A", "SYN-C")
    assert after["paths"] == [] and left_out(after) == (0, 1)
    # A window ending before B's credit still holds the transfer through A's record, and B's own
    # credit outside the window still times it; the relation stays available.
    window = {"start": "2026-06-02 10:00:00", "end": "2026-06-02 10:02:00"}
    windowed = strict(client, case, "SYN-A", "SYN-C", **window)
    assert windowed["summary"]["selected_count"] == 2
    assert windowed["paths"] == [] and left_out(windowed) == (0, 1)
    [path] = strict(client, case, "SYN-A", "SYN-C", "topological", **window)["paths"]
    assert path["display_accounts"] == ["SYN-A", "SYN-B", "SYN-C"]
    analysed, _, _ = run(client, case, "SYN-A", "SYN-C", minimum="41.07", window=5)
    [path] = analysed["paths"]["paths"]
    [check] = path["hop_checks"]
    assert (path["temporal_status"], check["credit_time"], check["credit_time_source"], check["credit_entry_id"]) == (
        "reversed", "2026-06-07 10:05:00", "own_ledger", rows["SYN-B1"]["id"])
    assert analysed["fast_flows"]["pairs"] == []


@pytest.mark.parametrize("payee_first", [False, True])
def test_a_judged_pair_credited_before_the_onward_payment_is_one_strict_step(client, make_case, payee_first):
    case, rows, before = judged_pair(client, make_case, payee_first, "2026-06-07 10:06:00")
    # Undecided: each record of A paying B is its own candidate, timed by the ledger that wrote it.
    assert sorted(checks(before)) == [
        [("SYN-B", "2026-06-02 10:00:00", "counterparty_ledger", "2026-06-07 10:06:00", "own_ledger", "credit_first")],
        [("SYN-B", "2026-06-07 10:05:00", "own_ledger", "2026-06-07 10:06:00", "own_ledger", "credit_first")]]
    # Judged one transfer: one step, timed at B's own credit of 10:05, not A's payment 5 days before.
    after = strict(client, case, "SYN-A", "SYN-C")
    [path] = after["paths"]
    expected = ("2026-06-07 10:05:00", "time", "own_ledger", rows["SYN-B1"]["id"],
                "2026-06-07 10:06:00", "time", "own_ledger", rows["SYN-B0"]["id"], "credit_first")
    assert [compared(check) for check in path["hop_checks"]] == [expected]
    # The step table shows the transfer at A's payment time: the hop check names B's own credit.
    assert step_times(path)[0] == ("2026-06-02 10:00:00", "time", "2026-06-02 10:00:00", "time")
    analysed, _, _ = run(client, case, "SYN-A", "SYN-C", minimum="41.07", window=5)
    [path] = analysed["paths"]["paths"]
    assert path["temporal_status"] == "continuous"
    assert [compared(check) for check in path["hop_checks"]] == [expected]
    [pair] = analysed["fast_flows"]["pairs"]
    assert (pair["in_flow"]["time"], pair["in_flow"]["time_source"], pair["max_delay_min"]) == (
        "2026-06-07 10:05:00", "own_ledger", 1.0)


@pytest.mark.parametrize("reverse_import", [False, True])
@pytest.mark.parametrize(("c_credit", "continuous"), [("10:02:30", True), ("10:03:30", False)])
def test_each_transit_account_of_a_ledger_network_is_timed_on_its_own_ledger(client, database, make_case,
                                                                            reverse_import, c_credit, continuous):
    """A pays B, B pays C and C pays D; A's, B's and C's ledgers each record their own side.

    Each transfer between two imported ledgers is folded into one fact, whose kept
    record is the earlier of its two records. B's credit and debit order the first step
    and C's the second, from the transit account's own records either way.
    """
    case = make_case("Synthetic canvas ledger network")
    day = "2026-06-02 "
    # C credits B's payment at 10:02:30, before paying D at 10:03:00, or at 10:03:30, after it.
    c_rows = [plain("SYN-C", "SYN-B", "SYN-C", day + c_credit, "SYN-B2", "141.07" if continuous else "100.00",
                    "1" if continuous else "2"),
              plain("SYN-C", "SYN-C", "SYN-D", day + "10:03:00", "SYN-C2", "100.00" if continuous else "58.93",
                    "2" if continuous else "1")]
    ledgers = [("a.csv", csv_rows([plain("SYN-A", "SYN-A", "SYN-B", day + "10:00:00", "SYN-B1", "58.93")])),
               ("b.csv", csv_rows([plain("SYN-B", "SYN-A", "SYN-B", day + "10:00:30", "SYN-B1", "141.07", "1"),
                                   plain("SYN-B", "SYN-B", "SYN-C", day + "10:02:00", "SYN-B2", "100.00", "2")])),
               ("c.csv", csv_rows(c_rows))]
    for source in (reversed(ledgers) if reverse_import else ledgers):
        accepted(client, case, [source], scope_bank=None)
    rows = tracked(client, case, by_ledger=True)
    close_ledgers(client, case, include_c=True)
    assert database.q_raw("select count(*) n from mirror_pairs where case_id=?", [case])[0]["n"] == 4
    expected = [("SYN-B", (day + "10:00:30", "time", "own_ledger", rows["SYN-B", "SYN-B1"]["id"],
                           day + "10:02:00", "time", "own_ledger", rows["SYN-B", "SYN-B2"]["id"], "credit_first")),
                ("SYN-C", (day + c_credit, "time", "own_ledger", rows["SYN-C", "SYN-B2"]["id"],
                           day + "10:03:00", "time", "own_ledger", rows["SYN-C", "SYN-C2"]["id"],
                           "credit_first" if continuous else "debit_first"))]
    analysed, _, _ = run(client, case, "SYN-A", "SYN-D", minimum="41.07", window=5)
    [path] = analysed["paths"]["paths"]
    assert path["temporal_status"] == ("continuous" if continuous else "reversed")
    assert [(check["display_account"], compared(check)) for check in path["hop_checks"]] == expected
    result = strict(client, case, "SYN-A", "SYN-D")
    assert left_out(result) == (0, 0 if continuous else 1)
    assert [[(check["display_account"], compared(check)) for check in path["hop_checks"]]
            for path in result["paths"]] == ([expected] if continuous else [])
    [path] = strict(client, case, "SYN-A", "SYN-D", "topological")["paths"]
    assert path["display_accounts"] == ["SYN-A", "SYN-B", "SYN-C", "SYN-D"]


def untrack(client, case, rows, *names):
    response = client.request("DELETE", "/api/track", json={"case_id": case, "flow_ids": [rows[name]["id"] for name in names]})
    assert response.status_code == 200, response.text


def shown_times(result):
    """Each evidence fact's displayed time and the original record it is taken from."""
    return {flow["id"]: (flow["trade_time"], flow["trade_time_entry_id"], flow["original_ids"]) for flow in result["flows"]}


@pytest.mark.parametrize("payee_first", [False, True])
@pytest.mark.parametrize("mode", ["chronological", "topological"])
def test_displayed_times_come_from_records_the_canvas_and_window_hold(client, make_case, payee_first, mode):
    # A paid B at 09:58, B's ledger credited it 5 days later at 10:01 (judged the same transfer), and B paid
    # C at 10:06 that day.
    case, rows, _ = judged_pair(client, make_case, payee_first, "2026-06-07 10:06:00",
                                paid="2026-06-02 09:58:00", credited="2026-06-07 10:01:00")
    a1, b1 = (rows[name]["id"] for name in ("SYN-A1", "SYN-B1"))
    # Both records held: the transfer shows A's payment record.
    [path] = strict(client, case, "SYN-A", "SYN-C", mode)["paths"]
    assert step_times(path)[0] == ("2026-06-02 09:58:00", "time", "2026-06-02 09:58:00", "time")
    # A window from 10:00 holds only B's record: it shows B's credit, which the evidence lists.
    window = {"start": "2026-06-07 10:00:00", "end": "2026-06-07 10:10:00"}
    windowed = strict(client, case, "SYN-A", "SYN-C", mode, **window)
    [path] = windowed["paths"]
    assert step_times(path)[0] == ("2026-06-07 10:01:00", "time", "2026-06-07 10:01:00", "time")
    transfer = path["steps"][0]["flow_ids"][0]
    assert shown_times(windowed)[transfer] == ("2026-06-07 10:01:00", b1, [b1])
    timeline = client.post("/api/canvas/investigation/time", json={"case_id": case, **window}).json()
    assert {flow["trade_time"] for flow in timeline["flows"] if flow["id"] == transfer} == {"2026-06-07 10:01:00"}
    if mode == "chronological":
        [check] = path["hop_checks"]
        assert (check["credit_entry_id"], check["credit_entry_in_scope"], check["debit_entry_in_scope"]) == (b1, True, True)
        assert "credit_entry_provenance" not in check
    # With A's record off the canvas, B's credit is again the only record held.
    untrack(client, case, rows, "SYN-A1")
    [path] = strict(client, case, "SYN-A", "SYN-C", mode)["paths"]
    assert step_times(path)[0] == ("2026-06-07 10:01:00", "time", "2026-06-07 10:01:00", "time")
    assert shown_times(strict(client, case, "SYN-A", "SYN-C", mode))[b1] == ("2026-06-07 10:01:00", b1, [b1])
    assert a1 not in {flow_id for flow in windowed["flows"] for flow_id in flow["original_ids"]}


@pytest.mark.parametrize("payee_first", [False, True])
def test_a_transit_record_off_the_canvas_returns_with_its_evidence(client, make_case, payee_first):
    case, rows, _ = judged_pair(client, make_case, payee_first, "2026-06-07 10:06:00",
                                paid="2026-06-02 09:58:00", credited="2026-06-07 10:01:00")
    a1, b1, b0 = (rows[name]["id"] for name in ("SYN-A1", "SYN-B1", "SYN-B0"))
    # Only A's payment record and B's onward payment are on the canvas.
    untrack(client, case, rows, "SYN-B1")
    result = strict(client, case, "SYN-A", "SYN-C")
    [path] = result["paths"]
    [check] = path["hop_checks"]
    # B's own credit of 10:01 still times the step, and its record comes back with the check.
    assert compared(check) == ("2026-06-07 10:01:00", "time", "own_ledger", b1,
                               "2026-06-07 10:06:00", "time", "own_ledger", b0, "credit_first")
    assert (check["credit_entry_in_scope"], check["debit_entry_in_scope"]) == (False, True)
    evidence = check["credit_entry_provenance"]
    assert (evidence["flow_id"], evidence["trade_time"]) == (b1, "2026-06-07 10:01:00")
    assert [(source["member_path"], source["source_row"]) for source in evidence["sources"]] == [("payee.csv", "2")]
    assert {flow_id for flow in result["flows"] for flow_id in flow["original_ids"]} == {a1, b0}
    # The step shows the record the canvas holds: A's payment.
    assert step_times(path)[0] == ("2026-06-02 09:58:00", "time", "2026-06-02 09:58:00", "time")
    assert shown_times(result)[a1] == ("2026-06-02 09:58:00", a1, [a1])


def test_left_out_steps_are_counted_only_when_they_could_reach_the_end(client, make_case):
    """B is credited by X three times and pays the dead end C twice between them, then pays Z."""
    case = make_case("Synthetic canvas dead ends")

    def row(payer, payee, minute, ref, amount, balance, order):
        return {**plain("SYN-B", payer, payee, f"2026-06-02 10:{minute:02d}:00", ref, balance, order), "交易金额": amount}
    accepted(client, case, [("ledger.csv", csv_rows([
        row("SYN-X", "SYN-B", 0, "SYN-B-IN1", "100.00", "100.00", "1"),
        row("SYN-B", "SYN-C", 1, "SYN-B-DEAD1", "50.00", "50.00", "2"),
        row("SYN-X", "SYN-B", 2, "SYN-B-IN2", "100.00", "150.00", "3"),
        row("SYN-B", "SYN-C", 3, "SYN-B-DEAD2", "50.00", "100.00", "4"),
        row("SYN-B", "SYN-Z", 4, "SYN-B-OUT", "100.00", "0.00", "5"),
        row("SYN-X", "SYN-B", 5, "SYN-B-IN3", "100.00", "100.00", "6")]))], scope_bank=None)
    tracked(client, case)
    result = strict(client, case, "SYN-X", "SYN-Z")
    assert len(result["paths"]) == 2 and result["complete"] is True
    # Credits after a payment to C are not counted: C cannot reach Z. Only 10:05 after 10:04 to Z is.
    assert left_out(result) == (0, 1) and result["summary"]["excluded_order_counts_complete"] is True
    limited = client.post("/api/canvas/investigation/paths", json={
        "case_id": case, "start_account": "SYN-X", "end_account": "SYN-Z", "mode": "chronological", "max_paths": 1}).json()
    assert limited["truncation_reason"] == "result_limit"
    assert limited["summary"]["excluded_order_counts_complete"] is False


def test_strict_paths_do_not_need_the_analysis_routes(client, make_case, monkeypatch):
    """The analysis routes inject analytics.db_q and may fail to load; the canvas must not depend on them."""
    from app import analytics
    case = make_case("Synthetic canvas without analysis routes")
    accepted(client, case, day_sources("2026-01-02", orders=("1", "2")), scope_bank=None)
    tracked(client, case)
    monkeypatch.setattr(analytics, "db_q", None)
    assert checks(strict(client, case, "SYN-X", "SYN-Z")) == [
        [("SYN-B", "2026-01-02", "own_ledger", "2026-01-02 00:05:00", "own_ledger", "credit_first")]]


ZA, ZB, ZC = "SYN-A-0001", "SYN-B-0002", "SYN-C-0003"


@pytest.mark.parametrize(("credit", "excluded", "status"), [
    ("2026-01-02 11:10:00", (1, 0), "unknown"),     # B's credit names no zone: no common clock
    ("2026-01-07T11:10:00Z", (0, 1), "reversed"),   # B paid C at 09:05Z, 5 days before it was credited (F35: no rule fold)
])
def test_a_judged_pair_with_a_zoned_payment_is_ordered_on_the_payee_clock(client, make_case, credit, excluded, status):
    cid = make_case("Synthetic zoned judged pair")
    register(client, cid, ledger("payer.csv", [f"2026-01-02T09:00:00Z,{ZA},{ZB},借,100.00,900.00"]))
    register(client, cid, ledger("payee.csv", [f"2026-01-02T09:05:00Z,{ZB},{ZC},借,60.00,500.00",
                                               f"{credit},{ZB},{ZA},贷,100.00,600.00"]))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    result = strict(client, cid, ZA, ZC)
    assert result["paths"] == [] and left_out(result) == excluded
    [path] = strict(client, cid, ZA, ZC, "topological")["paths"]
    assert path["display_accounts"] == [ZA, ZB, ZC]
    analysed, _, _ = run(client, cid, ZA, ZC, minimum="60.00", window=5)
    [timed] = analysed["paths"]["paths"]
    assert timed["temporal_status"] == status


@pytest.mark.parametrize("payee_first", [False, True])
def test_the_time_projection_shows_records_the_window_holds(client, make_case, monkeypatch, payee_first):
    case, rows = confirmed_delayed_case(client, make_case, monkeypatch, payee_first)
    tracked(client, case)
    a1, b1 = rows["SYN-A1"]["id"], rows["SYN-B1"]["id"]

    def projection(**window):
        response = client.post("/api/canvas/investigation/time", json={"case_id": case, **window})
        assert response.status_code == 200, response.text
        value = response.json()
        transfer = next(flow for flow in value["flows"] if b1 in flow["original_ids"])
        edge = next(edge for edge in value["edges"] if edge["source"] == transfer["source"] and edge["target"] == transfer["target"])
        return (transfer["trade_time"], transfer["trade_time_entry_id"], edge["tmin"], edge["tmax"],
                [item["time"] for item in value["timeline"]])
    # Both records held: the transfer shows A's payment, whichever record was imported first.
    assert projection() == ("2026-06-02 10:00:00", a1, "2026-06-02 10:00:00", "2026-06-02 10:00:00",
                            ["2026-06-02 10:00:00", "2026-06-02 10:01:00"])
    # A window from 10:01 holds only B's credit of the transfer: it shows that record.
    window = {"start": "2026-06-02 10:01:00", "end": "2026-06-02 10:05:00"}
    assert projection(**window) == ("2026-06-02 10:03:00", b1, "2026-06-02 10:03:00", "2026-06-02 10:03:00",
                                    ["2026-06-02 10:01:00", "2026-06-02 10:03:00"])


def test_a_utc_window_counts_each_unzoned_observation_it_cannot_compare(client, make_case):
    cid = make_case("Synthetic utc window count")
    register(client, cid, ledger("payer.csv", [f"2026-01-02T09:00:00Z,{ZA},{ZB},借,100.00,900.00"]))
    register(client, cid, ledger("payee.csv", [f"2026-01-02 11:10:00,{ZB},{ZA},贷,100.00,600.00"]))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    response = client.post("/api/canvas/investigation/time", json={
        "case_id": cid, "start": "2026-01-02T08:00:00Z", "end": "2026-01-02T12:00:00Z"})
    assert response.status_code == 200, response.text
    value = response.json()
    # One transfer; of its two observations the payee's names no zone and stays out of the UTC window.
    assert value["summary"]["time_incomparable_count"] == 1
    [flow] = value["flows"]
    assert (flow["trade_time_utc"], flow["original_ids"]) == ("2026-01-02T09:00:00Z", [flow["trade_time_entry_id"]])
    assert [item["time"] for item in value["timeline"]] == ["2026-01-02 09:00:00+00:00"]


def time_window(client, cid, **window):
    response = client.post("/api/canvas/investigation/time", json={"case_id": cid, **window})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("payee_first", [False, True])
def test_each_playback_frame_holds_exactly_the_transfers_timed_up_to_it(client, make_case, payee_first):
    """B's ledger credits A's payment at 10:00:00, A's ledger records it at 10:00:25, and B pays C at 10:00:10 between.

    (Since mirror pairs v31 a number proves the pair only when the receipt is booked at most 30 seconds before
    the payment; with the payment a minute after the receipt the two records count apart.)"""
    cid = make_case("Synthetic playback frames")
    payer = ledger("payer.csv", [f"2026-01-02 10:00:25,{ZA},{ZB},借,100.00,900.00"], numbered=True)
    payee = ledger("payee.csv", [f"2026-01-02 10:00:00,{ZB},{ZA},贷,100.00,600.00",
                                 f"2026-01-02 10:00:10,{ZB},{ZC},借,60.00,540.00"], numbered=True)
    for carrier in ((payee, payer) if payee_first else (payer, payee)):
        register(client, cid, carrier)
    records = {item["trade_time"]: item["id"] for item in listing(client, cid)["items"]}
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [int(key) for key in records.values()]}).status_code == 200
    base = time_window(client, cid)
    # The two records of A paying B fold into one transfer by the 120-second rule.
    assert base["transaction_count"] == 2
    # A point is when the cumulative window first holds a transfer: its earliest record.
    points = [(item["time"], item["funds"]["count"]["upper"]) for item in base["timeline"]]
    assert points == [("2026-01-02 10:00:00", 1), ("2026-01-02 10:00:10", 1)]
    held = 0
    for stamp, count in points:
        held += count
        frame = time_window(client, cid, end=stamp, include_undated=False)
        assert frame["transaction_count"] == held, stamp
    # The listed time still prefers the payer's record the window holds, and names it.
    def listed(value):
        return next((flow["trade_time"], flow["trade_time_entry_id"]) for flow in value["flows"] if flow["source"] != flow["target"]
                    and records["2026-01-02 10:00:00"] in flow["original_ids"])
    assert listed(base) == ("2026-01-02 10:00:25", records["2026-01-02 10:00:25"])
    assert listed(time_window(client, cid, end="2026-01-02 10:00:00", include_undated=False)) == (
        "2026-01-02 10:00:00", records["2026-01-02 10:00:00"])


@pytest.mark.parametrize("window", [{"start": "0001-01-01T00:00:00+08:00"}, {"end": "9999-12-31T23:59:59-08:00"},
                                    {"start": "0001-01-01T00:00:00+08:00", "end": "9999-12-31T23:59:59-08:00"}])
def test_offset_windows_past_the_calendar_in_utc_are_valid(client, make_case, window):
    cid = make_case("Synthetic canvas calendar bounds")
    register(client, cid, ledger("payer.csv", [f"2026-01-02T09:00:00Z,{ZA},{ZB},借,100.00,900.00"]))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    assert time_window(client, cid, **window)["transaction_count"] == 1
    for mode in ("topological", "chronological"):
        [path] = strict(client, cid, ZA, ZB, mode, **window)["paths"]
        assert path["display_accounts"] == [ZA, ZB]
