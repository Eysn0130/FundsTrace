"""Two-hop timing reads the transit account's own entries at their recorded precision."""
import json
import re

import pytest

from test_event_import import csv_rows, transaction, event_number
from test_folder_evidence import accepted
from test_source_ledger import add_source
from test_trace_review import review
from test_trial_delayed_pair import split_scope


def run(client, case, source, target, *, minimum, window):
    params = {"algorithms": ["paths", "fast_flows"], "path_src": source, "path_dst": target, "path_order": "time",
              "ff_min_amount": minimum, "ff_tolerance": 0, "ff_window_minutes": window}
    response = client.post("/api/analysis/run", json={"case_id": case, "params": params})
    assert response.status_code == 200, response.text
    report = client.post("/api/analysis/report", json={"case_id": case, "params": params})
    assert report.status_code == 200, report.text
    html = report.content.decode("utf-8")
    snapshot = json.loads(re.search(
        r'<script type="application/json" id="funds-trace-report-data">(.*?)</script>', html, re.S).group(1))
    return response.json(), html, snapshot


def settled_ledgers():
    details = {"付款人开户行": "Synthetic Bank A", "收款人开户行": "Synthetic Bank B", "交易金额": "37.41",
               "参考号机构": "Synthetic Clearing", "参考号渠道": "Synthetic Payment",
               "参考号业务域": "Synthetic 2026 Transfers", "跨账簿事件参考号": "SYN-X1"}
    payer = transaction("SYN-A", **details)
    payer.update({"本方开户银行": "Synthetic Bank A", "交易时间": "2026-06-02 10:00:00", "交易流水号": "SYN-A1",
                  "本笔交易后账面余额": "962.59"})
    payee = transaction("SYN-B", **details)
    payee.update({"本方开户银行": "Synthetic Bank B", "交易时间": "2026-06-02 10:03:00", "交易流水号": "SYN-B1",
                  "本笔交易后账面余额": "1000.00", "记账顺序号": "2"})
    onward = {**payee, "付款账号": "SYN-B", "收款账号": "SYN-C", "付款人开户行": "Synthetic Bank B",
              "收款人开户行": "Synthetic Bank C", "交易时间": "2026-06-02 10:01:00", "交易流水号": "SYN-B0",
              "本笔交易后账面余额": "962.59", "记账顺序号": "1", "跨账簿事件参考号": "SYN-X0"}
    return ("payer.csv", csv_rows([payer])), ("payee.csv", csv_rows([onward, payee]))


def confirmed_delayed_case(client, make_case, monkeypatch, payee_first):
    """A paid B at 10:00, B's ledger credits it at 10:03 and pays C at 10:01; the transfer is confirmed."""
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    case = make_case("Synthetic delayed credit")
    for source in (reversed(settled_ledgers()) if payee_first else settled_ledgers()):
        accepted(client, case, [source], scope_bank=None)
    clearing = {"签发方": "Synthetic Clearing", "通道": "Synthetic Payment", "业务域": "Synthetic 2026 Transfers",
                "跨账簿参考号": "SYN-X1", "付款流水": "SYN-A1", "收款流水": "SYN-B1", "付款账号": "SYN-A",
                "收款账号": "SYN-B", "金额": "37.41", "币种": "CNY", "状态": "已完成且未冲正"}
    accepted(client, case, [("transfer-material.csv", csv_rows([clearing]))], scope_bank=None)
    add_source(client, case, split_scope(), name="independent-material.txt")
    api = f"/api/v1/cases/{case}"
    rows = {row["trade_no"]: row for row in client.get(api + "/flows?granularity=observations").json()["items"]}
    anchor = rows["SYN-A1"]["id"]
    current = review(client, case, anchor)["review"]
    assert current["pair"]["status"] == "confirmed", current["pair"]
    decided = client.post(api + "/review-model-trial",
                          json={"kind": "pair", "anchor_id": anchor, "review_token": current["token"]}).json()
    assert decided["receipt"]["status"] == "accepted", decided
    events = client.get(api + "/flows").json()["items"]
    assert len(events) == 2  # the confirmed transfer once, and the onward payment
    return case, rows


def compared_cell(client, case, entry_id):
    """The file, line, own account and written time of one original record, read back publicly."""
    items = client.get(f"/api/v1/cases/{case}/flows/{entry_id}/sources", params={"page_size": 200}).json()["items"]
    [cell] = [item for item in items if item["observation_flow_id"] == entry_id]
    [written] = json.loads(cell["record_details"]["source_time_evidence"])["values"]
    return cell["member_path"], cell["member_row"], cell["observation_account"], written["raw"]


@pytest.mark.parametrize("payee_first", [False, True])
def test_confirmed_delayed_credit_is_timed_on_the_transit_ledger(client, make_case, monkeypatch, payee_first):
    case, rows = confirmed_delayed_case(client, make_case, monkeypatch, payee_first)
    result, html, snapshot = run(client, case, rows["SYN-A1"]["payer_account"], rows["SYN-B0"]["payee_account"],
                                 minimum="37.41", window=5)
    # B paid C at 10:01 and was credited by A at 10:03: the onward payment is two minutes earlier.
    [path] = result["paths"]["paths"]
    assert [step["observation_amount"] for step in path["path"]] == ["37.41", "37.41"]
    assert (path["temporal_status"], path["continuous"]) == ("reversed", False)
    assert (path["start_time"], path["end_time"]) == ("2026-06-02 10:00:00", "2026-06-02 10:01:00")
    # The times the conclusion rests on are B's own credit and debit, and both are printed.
    [check] = path["hop_checks"]
    assert check["display_account"] == "SYN-B"
    assert (check["credit_time"], check["debit_time"], check["order"]) == (
        "2026-06-02 10:03:00", "2026-06-02 10:01:00", "debit_first")
    assert (check["credit_time_source"], check["debit_time_source"]) == ("own_ledger", "own_ledger")
    # The original records behind the two times are B's own, whichever record represents the event.
    assert (check["credit_entry_id"], check["debit_entry_id"]) == (rows["SYN-B1"]["id"], rows["SYN-B0"]["id"])
    # The historical fact IDs stay integers; the original record IDs are strings.
    assert isinstance(check["credit_id"], int) and isinstance(check["debit_id"], int)
    # credit_id/debit_id name the facts of the two steps; *_entry_id reads back to the compared cells.
    assert [str(check["credit_id"]), str(check["debit_id"])] == [str(step["id"]) for step in path["path"]]
    assert compared_cell(client, case, check["credit_entry_id"]) == ("payee.csv", 3, "SYN-B", "2026-06-02 10:03:00")
    assert compared_cell(client, case, check["debit_entry_id"]) == ("payee.csv", 2, "SYN-B", "2026-06-02 10:01:00")
    assert "SYN-B：入账 2026-06-02 10:03:00 → 出账 2026-06-02 10:01:00（先出后入）" in html
    assert result["fast_flows"]["pairs"] == [] and result["fast_flows"]["unassessed_observations"] == 0
    assert "（时序不连续）" in html and "（时序连续）" not in html
    assert snapshot["results"]["fast_flows"]["pairs"] == []
    assert snapshot["results"]["paths"]["paths"][0]["temporal_status"] == "reversed"


def day_ledger(credit_time, debit_time="2026-01-02 00:05:00", orders=None, split=False):
    def row(payer, payee, balance, stamp, ref, order):
        value = transaction("SYN-B", **{
            "付款账号": payer, "收款账号": payee, "交易金额": "100.00", "本笔交易后账面余额": balance,
            "交易时间": stamp, "交易流水号": f"SYN-B1-{ref}", "跨账簿事件参考号": event_number(ref), "记账顺序号": order})
        if order is None:
            del value["记账顺序号"]
        return value
    credit, debit = orders or (None, None)
    rows = [row("SYN-X", "SYN-B", "100.00", credit_time, "IN", credit),
            row("SYN-B", "SYN-Z", "0.00", debit_time, "OUT", debit)]
    # Two files of B's ledger each number their own entry: the numbers share no posting scope.
    return [csv_rows(rows[:1]), csv_rows(rows[1:])] if split else csv_rows(rows)


def day_sources(credit_time, orders=None, split=False):
    ledger = day_ledger(credit_time, orders=orders, split=split)
    return [("credit.csv", ledger[0]), ("debit.csv", ledger[1])] if split else [("ledger.csv", ledger)]


@pytest.mark.parametrize(("credit_time", "status", "delay"), [
    ("2026-01-02", "unknown", None),               # any time that day, before or after 00:05
    ("2026-01-02 00:00:00", "unknown", None),      # a written midnight may be a dropped time of day
    ("2026-01-02 00:10:00", "reversed", None),
    ("2026-01-01", "continuous", None),            # the whole day precedes; no minute delay is known
])
def test_date_only_credit_gives_no_minute_delay_or_proved_order(client, make_case, credit_time, status, delay):
    case = make_case("Synthetic date-only credit")
    accepted(client, case, [("ledger.csv", day_ledger(credit_time))], scope_bank=None)
    result, html, snapshot = run(client, case, "SYN-X", "SYN-Z", minimum="100.00", window=1440)
    [path] = result["paths"]["paths"]
    # Topology and the original amounts stay; only the order is left open.
    assert [(step["from_display_account"], step["to_display_account"], step["observation_amount"])
            for step in path["path"]] == [("SYN-X", "SYN-B", "100.00"), ("SYN-B", "SYN-Z", "100.00")]
    assert path["temporal_status"] == status
    assert path["continuous"] == {"unknown": None, "continuous": True, "reversed": False}[status]
    pairs = result["fast_flows"]["pairs"]
    assert [pair["max_delay_min"] for pair in pairs] == ([delay] if delay is not None else [])
    assert snapshot["results"]["fast_flows"]["pairs"] == pairs
    label = {"unknown": "时序未确定", "continuous": "时序连续", "reversed": "时序不连续"}[status]
    assert f"（{label}）" in html
    # Only the credit with no known time of day (a date, or a written midnight) lacks what a minute window needs.
    unknown_time = int(credit_time[11:] in ("", "00:00:00"))
    assert result["fast_flows"]["unassessed_observations"] == unknown_time
    assert result["fast_flows"]["date_only_observations"] == unknown_time
    assert ("快进快出容差配对：1 条观察只写日期或零点" in html) == bool(unknown_time)
    assert "缺少本规则所需的有效金额或时间" not in html


def test_report_lists_every_outgoing_leg_of_a_split(client, make_case):
    case = make_case("Synthetic six-way split")

    def row(payer, payee, amount, balance, minute, order):
        return transaction("SYN-B", **{
            "付款账号": payer, "收款账号": payee, "交易金额": amount, "本笔交易后账面余额": balance,
            "交易时间": f"2026-01-01 10:{minute:02d}:00", "交易流水号": f"SYN-B1-{order}",
            "记账顺序号": str(order), "跨账簿事件参考号": f"SYN-S{order}"})
    rows = [row("SYN-X", "SYN-B", "60.00", "60.00", 0, 1)]
    rows += [row("SYN-B", f"SYN-T{index}", "10.00", f"{60 - 10 * index}.00", index, index + 1) for index in range(1, 7)]
    accepted(client, case, [("ledger.csv", csv_rows(rows))], scope_bank=None)
    params = {"algorithms": ["fast_flows"], "ff_min_amount": "60", "ff_tolerance": 0, "ff_window_minutes": 30}
    [pair] = client.post("/api/analysis/run", json={"case_id": case, "params": params}).json()["fast_flows"]["pairs"]
    assert len(pair["out_flows"]) == 6
    html = client.post("/api/analysis/report", json={"case_id": case, "params": params}).content.decode("utf-8")
    table = html[html.index("<h3>快进快出"):html.index("<script")]
    for index in range(1, 7):
        assert f"→ SYN-T{index}" in table
    assert pair["out_total"] == "60.00" and pair["diff"] == "0.00"
    assert table.count(">10.00") + table.count(" 10.00") == 6 and "60.00" in table and "待核" not in table and "–" not in table


def close_ledgers(client, case, *, include_c=False):
    """Check the original local serials, then enclose their clocks with independent postings.

    A, B and (in the three-hop case) C each start at 100.00. A pays 41.07,
    the transit accounts receive and spend 41.07 in either order. The two
    extra 0.01 debits per account go to a dead end outside the search window.
    """
    original = (5, "205.35", 2) if include_c else (3, "123.21", 1)
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert (stats["flows"], stats["amount_total"]) == original[:2]
    assert not stats["funds"].get("folded_observation_count", 0)
    witnesses = []
    for own in (["SYN-A", "SYN-B", "SYN-C"] if include_c else ["SYN-A", "SYN-B"]):
        closing = "58.92" if own == "SYN-A" else "99.99"
        for stamp, balance in [("09:00:00", "100.00"), ("11:00:00", closing)]:
            entry = plain(own, own, "SYN-Z", "2026-06-02 " + stamp, f"{own}-{stamp}", balance)
            witnesses.append({**entry, "交易金额": "0.01"})
    _, support = accepted(client, case, [("witnesses.csv", csv_rows(witnesses))], scope_bank=None)
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert (stats["flows"], stats["amount_total"]) == ((9, "123.27") if include_c else (6, "82.18"))
    assert stats["funds"]["folded_observation_count"] == original[2]
    return support["batch_id"]


@pytest.mark.parametrize("payee_first", [False, True])
def test_folded_two_ledger_transfer_is_timed_on_the_transit_ledger(client, database, make_case, payee_first):
    case = make_case("Synthetic mirrored credit")

    def row(own, payer, payee, stamp, ref, balance):
        value = transaction(own, **{"付款账号": payer, "收款账号": payee, "交易金额": "41.07", "交易时间": stamp,
                                    "交易流水号": ref, "本笔交易后账面余额": balance})
        for name in ("参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号"):
            del value[name]
        return value
    payer = ("payer.csv", csv_rows([row("SYN-A", "SYN-A", "SYN-B", "2026-06-02 10:00:00", "SYN-A1", "58.93")]))
    payee = ("payee.csv", csv_rows([
        {**row("SYN-B", "SYN-B", "SYN-C", "2026-06-02 10:01:00", "SYN-B0", "58.93"), "记账顺序号": "1"},
        {**row("SYN-B", "SYN-A", "SYN-B", "2026-06-02 10:01:30", "SYN-A1", "100.00"), "记账顺序号": "2"}]))
    for source in ((payee, payer) if payee_first else (payer, payee)):
        accepted(client, case, [source], scope_bank=None)
    batch = close_ledgers(client, case)
    assert database.q_raw("select count(*) n from mirror_pairs where case_id=?", [case])[0]["n"] == 2
    result, html, _ = run(client, case, "SYN-A", "SYN-C", minimum="41.07", window=5)
    [path] = result["paths"]["paths"]
    # B's own ledger credits A's payment at 10:01:30, after it paid C at 10:01:00.
    assert (path["temporal_status"], path["continuous"]) == ("reversed", False)
    assert (path["start_time"], path["end_time"]) == ("2026-06-02 10:00:00", "2026-06-02 10:01:00")
    assert result["fast_flows"]["pairs"] == []
    assert "（时序不连续）" in html
    assert client.delete(f"/api/batches/{batch}", params={"case_id": case}).status_code == 200
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert (stats["flows"], stats["amount_total"]) == (3, "123.21")
    assert not database.q_raw("select * from mirror_pairs where case_id=?", [case])


@pytest.mark.parametrize(("orders", "split", "status", "order"), [
    (("1", "2"), False, "continuous", "credit_first"),
    (("2", "1"), False, "reversed", "debit_first"),
    # A number on one entry only, the same number twice, or numbers from two files compare nothing.
    (("1", ""), False, "unknown", "unknown"),
    (("1", "1"), False, "unknown", "unknown"),
    (("1", "2"), True, "unknown", "unknown"),
])
def test_posting_order_on_one_ledger_orders_a_date_only_entry_within_its_day(client, make_case, orders, split, status, order):
    case = make_case("Synthetic ordered date-only credit")
    accepted(client, case, day_sources("2026-01-02", orders=orders, split=split), scope_bank=None)
    result, html, _ = run(client, case, "SYN-X", "SYN-Z", minimum="100.00", window=1440)
    [path] = result["paths"]["paths"]
    [check] = path["hop_checks"]
    assert (path["temporal_status"], check["order"]) == (status, order)
    assert (check["credit_time"], check["credit_time_precision"], check["debit_time"], check["debit_time_precision"]) == (
        "2026-01-02", "date", "2026-01-02 00:05:00", "time")
    assert "入账 2026-01-02（仅日期） → 出账 2026-01-02 00:05:00" in html
    # The order is known, the time of day is not: still no minute delay.
    assert result["fast_flows"]["pairs"] == []


def plain(own, payer, payee, stamp, ref, balance, order="1"):
    value = transaction(own, **{"付款账号": payer, "收款账号": payee, "交易金额": "41.07", "交易时间": stamp,
                                "交易流水号": ref, "本笔交易后账面余额": balance, "记账顺序号": order})
    for name in ("参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号"):
        del value[name]
    return value


@pytest.mark.parametrize("payee_first", [False, True])
def test_same_second_folded_transfer_is_ordered_by_the_transit_ledger(client, database, make_case, payee_first):
    case = make_case("Synthetic same-second mirror")
    stamp = "2026-06-02 10:00:00"
    payer = ("payer.csv", csv_rows([plain("SYN-A", "SYN-A", "SYN-B", stamp, "SYN-A1", "58.93")]))
    payee = ("payee.csv", csv_rows([plain("SYN-B", "SYN-A", "SYN-B", stamp, "SYN-B1", "141.07", "1"),
                                    plain("SYN-B", "SYN-B", "SYN-C", stamp, "SYN-B2", "100.00", "2")]))
    for source in ((payee, payer) if payee_first else (payer, payee)):
        accepted(client, case, [source], scope_bank=None)
    close_ledgers(client, case)
    assert database.q_raw("select count(*) n from mirror_pairs where case_id=?", [case])[0]["n"] == 2
    result, _, _ = run(client, case, "SYN-A", "SYN-C", minimum="41.07", window=5)
    [path] = result["paths"]["paths"]
    # B's own ledger posts the credit as entry 1 and the onward payment as entry 2 of the same second.
    assert (path["temporal_status"], path["hop_checks"][0]["order"]) == ("continuous", "credit_first")
    [pair] = result["fast_flows"]["pairs"]
    assert (pair["max_delay_min"], pair["in_flow"]["time_source"]) == (0.0, "own_ledger")


def test_a_counterparty_record_keeps_its_time_and_says_whose_ledger_wrote_it(client, make_case):
    case = make_case("Synthetic counterparty time")
    accepted(client, case, [("payer.csv", csv_rows([
        plain("SYN-A", "SYN-A", "SYN-B", "2026-06-02 10:00:00", "SYN-A1", "58.93")]))], scope_bank=None)
    accepted(client, case, [("payee.csv", csv_rows([
        plain("SYN-B", "SYN-B", "SYN-C", "2026-06-02 10:01:00", "SYN-B0", "58.93", "1"),
        plain("SYN-B", "SYN-A", "SYN-B", "2026-06-07 10:05:00", "SYN-B1", "100.00", "2")]))], scope_bank=None)
    result, html, _ = run(client, case, "SYN-A", "SYN-C", minimum="41.07", window=5)
    # Two unmerged records of A paying B: A's at 10:00 and B's own 5 days later (past the three-day rule, F35).
    found = {(check["credit_time"], check["credit_time_source"]): (path["temporal_status"], check["order"])
             for path in result["paths"]["paths"] for check in path["hop_checks"]}
    assert found == {("2026-06-02 10:00:00", "counterparty_ledger"): ("continuous", "credit_first"),
                     ("2026-06-07 10:05:00", "own_ledger"): ("reversed", "debit_first")}
    assert all(check["debit_time_source"] == "own_ledger"
               for path in result["paths"]["paths"] for check in path["hop_checks"])
    [pair] = result["fast_flows"]["pairs"]
    assert (pair["in_flow"]["time"], pair["in_flow"]["time_source"], pair["max_delay_min"]) == (
        "2026-06-02 10:00:00", "counterparty_ledger", 1.0)
    assert [leg["time_source"] for leg in pair["out_flows"]] == ["own_ledger"]
    assert "入账 2026-06-02 10:00:00（时间取自对方账簿） → 出账 2026-06-02 10:01:00（先入后出）" in html
    assert "（入账时间取自对方账簿）" in html
    # B's own 10:05 credit found no later payment, but it was timed and examined.
    assert result["fast_flows"]["unassessed_observations"] == 0


def test_joined_records_naming_no_own_account_are_not_called_the_counterparty():
    from app import analytics
    entries = [{"id": "1", "self_account": ""}, {"id": "2", "self_account": None}]
    assert analytics._clock_source({"_ledger_entries": {}, "_entries": entries}, "SYN-B") == "unattributed"
    entries[0]["self_account"] = "SYN-A"
    assert analytics._clock_source({"_ledger_entries": {"SYN-A": entries[0]}, "_entries": entries}, "SYN-B") == "counterparty_ledger"
    assert analytics._clock_source({"_ledger_entries": {"SYN-A": entries[0]}, "_entries": entries}, "SYN-A") == "own_ledger"
