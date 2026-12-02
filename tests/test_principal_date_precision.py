"""A date-only own entry can fall anywhere in its day, including inside a narrower window."""
import json
import re

import pytest

from test_event_import import csv_rows, transaction
from test_principal_book_model import import_books


def entry(payer, payee, balance, stamp, ref):
    row = transaction("B", **{
        "付款账号": payer, "收款账号": payee, "交易金额": "100.00", "本笔交易后账面余额": balance,
        "交易时间": stamp, "交易流水号": f"SYN-B-{ref}", "跨账簿事件参考号": ref})
    del row["记账顺序号"]
    return row


def ledger(client, cid, competitor_out, competitor_in):
    return import_books(client, cid, [
        entry("X", "B", "100.00", "2026-01-01 09:05:00", "SOURCE"),
        entry("B", "Z", "0.00", "2026-01-01 09:15:00", "TARGET"),
        entry("B", "Y", "0.00", competitor_out, "COUT"),
        entry("W", "B", "100.00", competitor_in, "CIN")])


def body(cid, imported, network, start="2026-01-01T09:00:00"):
    source = imported["SYN-B-SOURCE"]
    value = {"case_id": str(cid), "currency": "CNY", "start": start, "end": "2026-01-01T10:00:00",
             "source_flow_id": source["id"], "target_flow_ids": [imported["SYN-B-TARGET"]["id"]]}
    return {**value, **({"accounts": [{"account": source["self_account"]}]} if network
                        else {"account": source["self_account"]})}


def analyse(client, request, network):
    url = "/api/analysis/principal" + ("/network" if network else "")
    response = client.post(url, json=request)
    assert response.status_code == 200, response.text
    value = response.json()
    exported = client.post(url + "/export", json={**request, "expected_revision": value["revision"]})
    assert exported.status_code == 200, exported.text
    snapshot = json.loads(re.search(r"<pre>(.*)</pre>", exported.text, re.S).group(1).replace("&quot;", '"'))
    table = re.findall(r"<tr><td>", exported.text)
    return value, snapshot, len(table)


@pytest.mark.parametrize("network", [False, True])
def test_same_day_date_only_competitors_keep_the_source_share_unknown(client, make_case, network):
    cid = make_case("Synthetic date-only competitors")
    imported = ledger(client, cid, "2026-01-01", "2026-01-01")
    value, snapshot, table_rows = analyse(client, body(cid, imported, network), network)
    # 09:07 out and 09:11 in is one ordering the same four balances allow; it gives 0.00.
    assert value["status"] == "unknown", value
    assert value["reasons"] == ["boundary_date_precision_unknown"]
    assert value["targets"] == [] and table_rows == 0
    assert snapshot["status"] == "unknown" and snapshot["targets"] == []
    assert snapshot["reasons"] == value["reasons"]
    # The narrow and the whole-day window read the same competing entries.
    whole_day, _, _ = analyse(client, body(cid, imported, network, "2026-01-01T00:00:00"), network)
    assert (whole_day["status"], whole_day["reasons"]) == (value["status"], value["reasons"])


@pytest.mark.parametrize("network", [False, True])
def test_completed_competitor_times_give_the_zero_share_the_date_only_rows_allow(client, make_case, network):
    cid = make_case("Synthetic timed competitors")
    imported = ledger(client, cid, "2026-01-01 09:07:00", "2026-01-01 09:11:00")
    value, snapshot, table_rows = analyse(client, body(cid, imported, network), network)
    assert value["status"] == "ok", value
    assert [(t["min"], t["max"], t["fifo"]) for t in value["targets"]] == [("0.00", "0.00", "0.00")]
    assert snapshot["targets"] == value["targets"] and table_rows == 1


@pytest.mark.parametrize("network", [False, True])
def test_explicit_midnight_entries_stay_outside_a_later_window(client, make_case, network):
    cid = make_case("Synthetic exact midnight")
    imported = ledger(client, cid, "2026-01-01 00:00:00", "2026-01-01 00:00:00")
    value, snapshot, table_rows = analyse(client, body(cid, imported, network), network)
    assert value["status"] == "ok", value
    assert value["ledger_count"] == 2
    assert [(t["min"], t["max"], t["fifo"]) for t in value["targets"]] == [("100.00", "100.00", "100.00")]
    assert snapshot["targets"] == value["targets"] and table_rows == 1


@pytest.mark.parametrize("network", [False, True])
@pytest.mark.parametrize(("credit_time", "status", "share"), [
    ("2026-01-01 00:00:00", "ok", [("100.00", "100.00", "100.00")]),
    ("2026-01-01", "unknown", []),
])
def test_explicit_midnight_source_is_exact_and_a_date_is_not(client, make_case, network, credit_time, status, share):
    cid = make_case("Synthetic midnight source")
    imported = import_books(client, cid, [
        entry("X", "B", "100.00", credit_time, "SOURCE"),
        entry("B", "Z", "0.00", "2026-01-01 09:15:00", "TARGET")])
    value, snapshot, _ = analyse(client, body(cid, imported, network, "2026-01-01T00:00:00"), network)
    assert value["status"] == status, value
    assert [(t["min"], t["max"], t["fifo"]) for t in value["targets"]] == share
    assert snapshot["targets"] == value["targets"]
    if status == "unknown":
        assert value["reasons"] == ["boundary_date_precision_unknown"]
