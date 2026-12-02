"""Strict canvas paths order each step on the transit account's ledger, like the whole-case analysis."""
import pytest

from test_analysis_ledger_clock import confirmed_delayed_case, day_sources, plain, run
from test_event_import import csv_rows
from test_folder_evidence import accepted


def tracked(client, case):
    rows = client.get(f"/api/v1/cases/{case}/flows", params={"granularity": "observations"}).json()["items"]
    response = client.post("/api/track", json={"case_id": case, "flow_ids": [row["id"] for row in rows]})
    assert response.status_code == 200, response.text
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
    relation = strict(client, case, "SYN-A", "SYN-C", "topological")
    [path] = relation["paths"]
    assert path["display_accounts"] == ["SYN-A", "SYN-B", "SYN-C"] and "hop_checks" not in path
    # The confirmed transfer displays A's payment time whichever record was imported first.
    assert step_times(path) == [("2026-06-02 10:00:00", "time", "2026-06-02 10:00:00", "time"),
                                ("2026-06-02 10:01:00", "time", "2026-06-02 10:01:00", "time")]
    shown = {flow["id"]: (flow["trade_time"], flow["trade_time_precision"]) for flow in relation["flows"]}
    assert shown[path["steps"][0]["flow_ids"][0]] == ("2026-06-02 10:00:00", "time")
    # Each original record keeps its own time in the evidence.
    [transfer] = [flow for flow in relation["flows"] if flow["id"] == path["steps"][0]["flow_ids"][0]]
    assert {item["flow_id"]: item["trade_time"] for item in transfer["provenance"]} == {
        rows["SYN-A1"]["id"]: "2026-06-02 10:00:00", rows["SYN-B1"]["id"]: "2026-06-02 10:03:00"}


@pytest.mark.parametrize(("credit_time", "orders", "split", "found", "excluded"), [
    ("2026-01-02", None, False, [], (1, 0)),
    # A number on one entry only, the same number twice, or numbers from two files compare nothing.
    ("2026-01-02", ("1", ""), False, [], (1, 0)),
    ("2026-01-02", ("1", "1"), False, [], (1, 0)),
    ("2026-01-02", ("1", "2"), True, [], (1, 0)),
    ("2026-01-02", ("1", "2"), False,
     [[("SYN-B", "2026-01-02", "own_ledger", "2026-01-02 00:05:00", "own_ledger", "credit_first")]], (0, 0)),
    ("2026-01-02", ("2", "1"), False, [], (0, 1)),
    ("2026-01-02 00:00:00", None, False,
     [[("SYN-B", "2026-01-02 00:00:00", "own_ledger", "2026-01-02 00:05:00", "own_ledger", "credit_first")]], (0, 0)),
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
    # A date-only record shows its date, not a stored midnight, wherever the dialog lists it.
    dated = len(credit_time) == 10
    credit = (credit_time, "date") if dated else (credit_time, "time")
    assert step_times(path) == [(*credit, *credit), ("2026-01-02 00:05:00", "time", "2026-01-02 00:05:00", "time")]
    assert sorted((flow["trade_time"], flow["trade_time_precision"]) for flow in relation["flows"]) == sorted([
        (credit_time + (" 00:00:00" if dated else ""), credit[1]), ("2026-01-02 00:05:00", "time")])
    if found:
        assert step_times(result["paths"][0]) == step_times(path)
    # The whole-case analysis reaches the same order from the same records.
    analysed, _, _ = run(client, case, "SYN-X", "SYN-Z", minimum="100.00", window=1440)
    assert (analysed["paths"]["paths"][0]["temporal_status"] == "continuous") == bool(found)


@pytest.mark.parametrize("payee_first", [False, True])
def test_same_second_folded_transfer_is_one_strict_path_in_either_import_order(client, make_case, payee_first):
    case = make_case("Synthetic canvas same-second mirror")
    stamp = "2026-06-02 10:00:00"
    payer = ("payer.csv", csv_rows([plain("SYN-A", "SYN-A", "SYN-B", stamp, "SYN-A1", "58.93")]))
    payee = ("payee.csv", csv_rows([plain("SYN-B", "SYN-A", "SYN-B", stamp, "SYN-B1", "141.07", "1"),
                                    plain("SYN-B", "SYN-B", "SYN-C", stamp, "SYN-B2", "100.00", "2")]))
    for source in ((payee, payer) if payee_first else (payer, payee)):
        accepted(client, case, [source], scope_bank=None)
    rows = tracked(client, case)
    result = strict(client, case, "SYN-A", "SYN-C")
    assert checks(result) == [[("SYN-B", stamp, "own_ledger", stamp, "own_ledger", "credit_first")]]
    [check] = result["paths"][0]["hop_checks"]
    assert (check["credit_entry_id"], check["debit_entry_id"]) == (rows["SYN-B1"]["id"], rows["SYN-B2"]["id"])


def compared(check):
    """The fields of a hop check that both the canvas and the whole-case analysis state."""
    return tuple(check[side + field] for side in ("credit", "debit")
                 for field in ("_time", "_time_precision", "_time_source", "_entry_id")) + (check["order"],)


def judged_pair(client, make_case, payee_first, onward):
    """A pays B 41.07 at 10:00; B's ledger credits it at 10:05 and pays C at ``onward``.

    The two records of A paying B are five minutes apart: no rule folds them and
    the user judges them one transfer.
    """
    case = make_case("Synthetic canvas judged pair")
    payer = ("payer.csv", csv_rows([plain("SYN-A", "SYN-A", "SYN-B", "2026-06-02 10:00:00", "SYN-A1", "58.93")]))
    later = onward > "2026-06-02 10:05:00"
    payee = ("payee.csv", csv_rows([plain("SYN-B", "SYN-B", "SYN-C", onward, "SYN-B0", "58.93", "2" if later else "1"),
                                    plain("SYN-B", "SYN-A", "SYN-B", "2026-06-02 10:05:00", "SYN-B1", "100.00",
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
    # One transfer now: B's ledger credits it at 10:05, four minutes after B paid C.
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
        "reversed", "2026-06-02 10:05:00", "own_ledger", rows["SYN-B1"]["id"])
    assert analysed["fast_flows"]["pairs"] == []


@pytest.mark.parametrize("payee_first", [False, True])
def test_a_judged_pair_credited_before_the_onward_payment_is_one_strict_step(client, make_case, payee_first):
    case, rows, before = judged_pair(client, make_case, payee_first, "2026-06-02 10:06:00")
    # Undecided: each record of A paying B is its own candidate, timed by the ledger that wrote it.
    assert sorted(checks(before)) == [
        [("SYN-B", "2026-06-02 10:00:00", "counterparty_ledger", "2026-06-02 10:06:00", "own_ledger", "credit_first")],
        [("SYN-B", "2026-06-02 10:05:00", "own_ledger", "2026-06-02 10:06:00", "own_ledger", "credit_first")]]
    # Judged one transfer: one step, timed at B's own credit of 10:05, not A's payment at 10:00.
    after = strict(client, case, "SYN-A", "SYN-C")
    [path] = after["paths"]
    expected = ("2026-06-02 10:05:00", "time", "own_ledger", rows["SYN-B1"]["id"],
                "2026-06-02 10:06:00", "time", "own_ledger", rows["SYN-B0"]["id"], "credit_first")
    assert [compared(check) for check in path["hop_checks"]] == [expected]
    # The step table shows the transfer at A's payment time: the hop check names B's own credit.
    assert step_times(path)[0] == ("2026-06-02 10:00:00", "time", "2026-06-02 10:00:00", "time")
    analysed, _, _ = run(client, case, "SYN-A", "SYN-C", minimum="41.07", window=5)
    [path] = analysed["paths"]["paths"]
    assert path["temporal_status"] == "continuous"
    assert [compared(check) for check in path["hop_checks"]] == [expected]
    [pair] = analysed["fast_flows"]["pairs"]
    assert (pair["in_flow"]["time"], pair["in_flow"]["time_source"], pair["max_delay_min"]) == (
        "2026-06-02 10:05:00", "own_ledger", 1.0)


@pytest.mark.parametrize("reverse_import", [False, True])
@pytest.mark.parametrize(("c_credit", "continuous"), [("10:02:30", True), ("10:03:30", False)])
def test_each_transit_account_of_a_ledger_network_is_timed_on_its_own_ledger(client, database, make_case,
                                                                            reverse_import, c_credit, continuous):
    """A pays B, B pays C and C pays D; A's, B's and C's ledgers each record their own side.

    Each transfer between two imported ledgers is folded into one fact, whose kept
    record depends on the import order. B's credit and debit order the first step
    and C's the second, from the transit account's own records either way.
    """
    case = make_case("Synthetic canvas ledger network")
    day = "2026-06-02 "
    # C credits B's payment at 10:02:30, before paying D at 10:03:00, or at 10:03:30, after it.
    c_rows = [plain("SYN-C", "SYN-B", "SYN-C", day + c_credit, "SYN-C1", "141.07" if continuous else "100.00",
                    "1" if continuous else "2"),
              plain("SYN-C", "SYN-C", "SYN-D", day + "10:03:00", "SYN-C2", "100.00" if continuous else "58.93",
                    "2" if continuous else "1")]
    ledgers = [("a.csv", csv_rows([plain("SYN-A", "SYN-A", "SYN-B", day + "10:00:00", "SYN-A1", "58.93")])),
               ("b.csv", csv_rows([plain("SYN-B", "SYN-A", "SYN-B", day + "10:00:30", "SYN-B1", "141.07", "1"),
                                   plain("SYN-B", "SYN-B", "SYN-C", day + "10:02:00", "SYN-B2", "100.00", "2")])),
               ("c.csv", csv_rows(c_rows))]
    for source in (reversed(ledgers) if reverse_import else ledgers):
        accepted(client, case, [source], scope_bank=None)
    assert database.q_raw("select count(*) n from mirror_pairs where case_id=?", [case])[0]["n"] == 4
    rows = tracked(client, case)
    expected = [("SYN-B", (day + "10:00:30", "time", "own_ledger", rows["SYN-B1"]["id"],
                           day + "10:02:00", "time", "own_ledger", rows["SYN-B2"]["id"], "credit_first")),
                ("SYN-C", (day + c_credit, "time", "own_ledger", rows["SYN-C1"]["id"],
                           day + "10:03:00", "time", "own_ledger", rows["SYN-C2"]["id"],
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
