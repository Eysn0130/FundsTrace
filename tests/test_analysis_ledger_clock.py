"""Two-hop timing reads the transit account's own entries at their recorded precision."""
import json
import re

import pytest

from test_event_import import csv_rows, transaction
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


@pytest.mark.parametrize("payee_first", [False, True])
def test_confirmed_delayed_credit_is_timed_on_the_transit_ledger(client, make_case, monkeypatch, payee_first):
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

    result, html, snapshot = run(client, case, rows["SYN-A1"]["payer_account"], rows["SYN-B0"]["payee_account"],
                                 minimum="37.41", window=5)
    # B paid C at 10:01 and was credited by A at 10:03: the onward payment is two minutes earlier.
    [path] = result["paths"]["paths"]
    assert [step["observation_amount"] for step in path["path"]] == ["37.41", "37.41"]
    assert (path["temporal_status"], path["continuous"]) == ("reversed", False)
    assert (path["start_time"], path["end_time"]) == ("2026-06-02 10:00:00", "2026-06-02 10:01:00")
    assert result["fast_flows"]["pairs"] == []
    assert "（时序不连续）" in html and "（时序连续）" not in html
    assert snapshot["results"]["fast_flows"]["pairs"] == []
    assert snapshot["results"]["paths"]["paths"][0]["temporal_status"] == "reversed"


def day_ledger(credit_time, debit_time="2026-01-02 00:05:00"):
    def row(payer, payee, balance, stamp, ref):
        value = transaction("SYN-B", **{
            "付款账号": payer, "收款账号": payee, "交易金额": "100.00", "本笔交易后账面余额": balance,
            "交易时间": stamp, "交易流水号": f"SYN-B-{ref}", "跨账簿事件参考号": ref})
        del value["记账顺序号"]
        return value
    return csv_rows([row("SYN-X", "SYN-B", "100.00", credit_time, "IN"),
                     row("SYN-B", "SYN-Z", "0.00", debit_time, "OUT")])


@pytest.mark.parametrize(("credit_time", "status", "delay"), [
    ("2026-01-02", "unknown", None),               # any time that day, before or after 00:05
    ("2026-01-02 00:00:00", "continuous", 5.0),    # an explicit midnight is an exact time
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
    # Only the date-only credit lacks the time of day a minute window needs.
    assert result["fast_flows"]["unassessed_observations"] == int(len(credit_time) == 10)


def test_report_lists_every_outgoing_leg_of_a_split(client, make_case):
    case = make_case("Synthetic six-way split")

    def row(payer, payee, amount, balance, minute, order):
        return transaction("SYN-B", **{
            "付款账号": payer, "收款账号": payee, "交易金额": amount, "本笔交易后账面余额": balance,
            "交易时间": f"2026-01-01 10:{minute:02d}:00", "交易流水号": f"SYN-B-{order}",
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
    assert table.count("0.00–10.00") == 6 and "0.00–60.00" in table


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
        {**row("SYN-B", "SYN-A", "SYN-B", "2026-06-02 10:01:30", "SYN-B1", "100.00"), "记账顺序号": "2"}]))
    for source in ((payee, payer) if payee_first else (payer, payee)):
        accepted(client, case, [source], scope_bank=None)
    assert database.q_raw("select count(*) n from mirror_pairs where case_id=?", [case])[0]["n"] == 2
    result, html, _ = run(client, case, "SYN-A", "SYN-C", minimum="41.07", window=5)
    [path] = result["paths"]["paths"]
    # B's own ledger credits A's payment at 10:01:30, after it paid C at 10:01:00.
    assert (path["temporal_status"], path["continuous"]) == ("reversed", False)
    assert (path["start_time"], path["end_time"]) == ("2026-06-02 10:00:00", "2026-06-02 10:01:00")
    assert result["fast_flows"]["pairs"] == []
    assert "（时序不连续）" in html
