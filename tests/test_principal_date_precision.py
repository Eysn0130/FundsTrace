"""A date-only own entry can fall anywhere in its day, including inside a narrower window."""
import json
import re

import pytest

from test_event_import import csv_rows, transaction, event_number
from test_principal_book_model import import_books


def entry(payer, payee, balance, stamp, ref):
    row = transaction("B", **{
        "付款账号": payer, "收款账号": payee, "交易金额": "100.00", "本笔交易后账面余额": balance,
        "交易时间": stamp, "交易流水号": f"SYN-B1-{ref}", "跨账簿事件参考号": event_number(ref)})
    del row["记账顺序号"]
    return row


def ledger(client, cid, competitor_out, competitor_in):
    return import_books(client, cid, [
        entry("X", "B", "100.00", "2026-01-01 09:05:00", "SOURCE"),
        entry("B", "Z", "0.00", "2026-01-01 09:15:00", "TARGET"),
        entry("B", "Y", "0.00", competitor_out, "COUT"),
        entry("W", "B", "100.00", competitor_in, "CIN")])


def body(cid, imported, network, start="2026-01-01T09:00:00"):
    source = imported["SYN-B1-SOURCE"]
    value = {"case_id": str(cid), "currency": "CNY", "start": start, "end": "2026-01-01T10:00:00",
             "source_flow_id": source["id"], "target_flow_ids": [imported["SYN-B1-TARGET"]["id"]]}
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
@pytest.mark.parametrize(("stamp", "status", "share"), [
    ("2026-01-01 00:00:01", "ok", [("100.00", "100.00", "100.00")]),
    # A written 00:00:00 may be a dropped time of day, so it competes as a date does.
    ("2026-01-01 00:00:00", "unknown", []),
])
def test_timed_entries_before_a_later_window_stay_outside_it_and_a_written_midnight_does_not(
        client, make_case, network, stamp, status, share):
    cid = make_case("Synthetic early competitors")
    imported = ledger(client, cid, stamp, stamp)
    value, snapshot, table_rows = analyse(client, body(cid, imported, network), network)
    assert value["status"] == status, value
    assert [(t["min"], t["max"], t["fifo"]) for t in value["targets"]] == share
    assert snapshot["targets"] == value["targets"] and table_rows == len(share)
    if status == "ok":
        assert value["ledger_count"] == 2
    else:
        assert value["reasons"] == ["boundary_date_precision_unknown"]


@pytest.mark.parametrize("network", [False, True])
@pytest.mark.parametrize(("credit_time", "status", "share"), [
    ("2026-01-01 00:00:01", "ok", [("100.00", "100.00", "100.00")]),
    # A written 00:00:00 may be a dropped time of day: only its date is known.
    ("2026-01-01 00:00:00", "unknown", []),
    ("2026-01-01", "unknown", []),
])
def test_a_timed_source_is_exact_and_a_date_or_written_midnight_is_not(client, make_case, network, credit_time, status, share):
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


def book(client, cid, entries):
    rows = []
    for ref, payer, payee, amount, balance, stamp in entries:
        rows.append({**entry(payer, payee, balance, stamp, ref), "交易金额": amount})
    return import_books(client, cid, rows)


def ask(client, cid, imported, network, start, end):
    source = imported["SYN-B1-SOURCE"]
    request = {"case_id": str(cid), "currency": "CNY", "start": start, "end": end,
               "source_flow_id": source["id"], "target_flow_ids": [imported["SYN-B1-TARGET"]["id"]],
               **({"accounts": [{"account": source["self_account"]}]} if network else {"account": source["self_account"]})}
    value, snapshot, table_rows = analyse(client, request, network)
    assert (snapshot["status"], snapshot["reasons"], snapshot["targets"]) == (
        value["status"], value["reasons"], value["targets"])
    assert table_rows == len(value["targets"])
    return value["status"], value["reasons"], [(t["min"], t["max"], t["fifo"]) for t in value["targets"]]


UNKNOWN = ("unknown", ["boundary_date_precision_unknown"], [])
BOUNDARY_DAYS = {
    # Start day: the date-only credit was spent at 10:00 and only the 11:00 credit reaches the target; the share is 0.
    "start_day_source": ([("SOURCE", "W", "B", "100.00", "100.00", "2026-01-01"),
                          ("T1", "B", "Y", "100.00", "0.00", "2026-01-01 10:00:00"),
                          ("T2", "V", "B", "100.00", "100.00", "2026-01-01 11:00:00"),
                          ("TARGET", "B", "Z", "100.00", "0.00", "2026-01-02 09:15:00")],
                         "2026-01-01T12:00:00", "2026-01-02T10:00:00", UNKNOWN),
    # Start day: the date-only credit may precede the 10:00 debit left outside the interval.
    "start_day_competitor": ([("EARLY", "W", "B", "100.00", "100.00", "2026-01-01"),
                              ("T1", "B", "Y", "100.00", "0.00", "2026-01-01 10:00:00"),
                              ("SOURCE", "X", "B", "100.00", "100.00", "2026-01-02 09:05:00"),
                              ("TARGET", "B", "Z", "100.00", "0.00", "2026-01-02 09:15:00")],
                             "2026-01-01T12:00:00", "2026-01-02T10:00:00", UNKNOWN),
    # End day: the date-only target may follow the 12:00 credit and 13:00 debit, which allows a share of 0.
    "end_day_target": ([("SOURCE", "X", "B", "100.00", "100.00", "2026-01-01 09:05:00"),
                        ("LATE-IN", "W", "B", "100.00", "200.00", "2026-01-02 12:00:00"),
                        ("LATE-OUT", "B", "Y", "100.00", "100.00", "2026-01-02 13:00:00"),
                        ("TARGET", "B", "Z", "100.00", "0.00", "2026-01-02")],
                       "2026-01-01T09:00:00", "2026-01-02T08:00:00", UNKNOWN),
    # End day: the date-only debit is funded by the 12:00 credit outside the interval, not an overdraft.
    "end_day_competitor": ([("SOURCE", "X", "B", "100.00", "100.00", "2026-01-01 09:05:00"),
                            ("TARGET", "B", "Z", "100.00", "0.00", "2026-01-01 09:15:00"),
                            ("LATE-IN", "W", "B", "50.00", "50.00", "2026-01-02 12:00:00"),
                            ("LATE-OUT", "B", "Y", "50.00", "0.00", "2026-01-02")],
                           "2026-01-01T09:00:00", "2026-01-02T08:00:00", UNKNOWN),
    # The timed entry before the start belongs to the start day; the end day's date-only debit is
    # alone on its day. The target takes 100 of 150: at least 50 from the source.
    "end_day_alone_after_early_time": ([("EARLY", "W", "B", "50.00", "50.00", "2026-01-01 00:00:01"),
                                               ("SOURCE", "X", "B", "100.00", "150.00", "2026-01-01 09:05:00"),
                                               ("TARGET", "B", "Z", "100.00", "50.00", "2026-01-01 09:15:00"),
                                               ("LATE-OUT", "B", "Y", "50.00", "0.00", "2026-01-02")],
                                              "2026-01-01T09:00:00", "2026-01-02T08:00:00",
                                              ("ok", [], [("50.00", "100.00", "50.00")])),
    # Written at 00:00:00, the early credit may be a dropped time of day inside the interval.
    "end_day_after_written_midnight": ([("EARLY", "W", "B", "50.00", "50.00", "2026-01-01 00:00:00"),
                                        ("SOURCE", "X", "B", "100.00", "150.00", "2026-01-01 09:05:00"),
                                        ("TARGET", "B", "Z", "100.00", "50.00", "2026-01-01 09:15:00"),
                                        ("LATE-OUT", "B", "Y", "50.00", "0.00", "2026-01-02")],
                                       "2026-01-01T09:00:00", "2026-01-02T08:00:00", UNKNOWN),
    # The entry before the start is a timed entry of the start day, where the date-only source
    # may fall before or after it; no other timed entry is on that day.
    "start_day_after_early_time": ([("EARLY", "W", "B", "50.00", "50.00", "2026-01-01 00:00:01"),
                                           ("SOURCE", "X", "B", "100.00", "150.00", "2026-01-01"),
                                           ("TARGET", "B", "Z", "100.00", "50.00", "2026-01-02 07:00:00")],
                                          "2026-01-01T09:00:00", "2026-01-02T08:00:00", UNKNOWN),
    # No timed entry shares the date-only day: days alone order the entries.
    "start_day_alone": ([("SOURCE", "W", "B", "100.00", "100.00", "2026-01-01"),
                         ("TARGET", "B", "Z", "100.00", "0.00", "2026-01-02 09:15:00")],
                        "2026-01-01T12:00:00", "2026-01-02T10:00:00", ("ok", [], [("100.00", "100.00", "100.00")])),
    # A date-only debit alone on a middle day takes the source money before the later credit arrives.
    "middle_day_alone": ([("SOURCE", "X", "B", "100.00", "100.00", "2026-01-01 09:05:00"),
                          ("MID-OUT", "B", "Y", "100.00", "0.00", "2026-01-02"),
                          ("LATE-IN", "W", "B", "100.00", "100.00", "2026-01-03 09:00:00"),
                          ("TARGET", "B", "Z", "100.00", "0.00", "2026-01-03 09:15:00")],
                         "2026-01-01T09:00:00", "2026-01-03T10:00:00", ("ok", [], [("0.00", "0.00", "0.00")])),
    "middle_day_shared": ([("SOURCE", "X", "B", "100.00", "100.00", "2026-01-01 09:05:00"),
                           ("MID-OUT", "B", "Y", "100.00", "0.00", "2026-01-02"),
                           ("MID-IN", "W", "B", "100.00", "100.00", "2026-01-02 09:00:00"),
                           ("TARGET", "B", "Z", "100.00", "0.00", "2026-01-03 09:15:00")],
                          "2026-01-01T09:00:00", "2026-01-03T10:00:00", UNKNOWN),
    # Explicit offsets are times of day: a zoned midnight before the interval stays outside it.
    "zoned_start_day": ([("EARLY", "W", "B", "100.00", "100.00", "2026-01-01T00:00:00Z"),
                         ("T1", "B", "Y", "100.00", "0.00", "2026-01-01T10:00:00Z"),
                         ("SOURCE", "X", "B", "100.00", "100.00", "2026-01-02T09:05:00Z"),
                         ("TARGET", "B", "Z", "100.00", "0.00", "2026-01-02T09:15:00Z")],
                        "2026-01-01T12:00:00Z", "2026-01-02T10:00:00Z", ("ok", [], [("100.00", "100.00", "100.00")])),
}


@pytest.mark.parametrize("network", [False, True])
@pytest.mark.parametrize("name", BOUNDARY_DAYS)
def test_partly_covered_boundary_days_with_date_only_entries(client, make_case, network, name):
    entries, start, end, expected = BOUNDARY_DAYS[name]
    cid = make_case("Synthetic boundary day")
    assert ask(client, cid, book(client, cid, entries), network, start, end) == expected


@pytest.mark.parametrize("network", [False, True])
@pytest.mark.parametrize(("start", "end"), [
    ("2026-01-01T09:00:00", "9999-12-31T23:59:59"),
    ("0001-01-01T00:00:00", "2026-01-01T10:00:00"),
    ("0001-01-01T00:00:00", "9999-12-31T23:59:59.999999"),
])
def test_calendar_bounds_are_valid_interval_ends(client, make_case, network, start, end):
    """Four ordinary 2026 entries; only the query reaches the first or last day of the calendar."""
    cid = make_case("Synthetic calendar bounds")
    imported = ledger(client, cid, "2026-01-01 09:07:00", "2026-01-01 09:11:00")
    # The 09:07 debit spends the source before the 09:11 credit funds the target: a share of 0.
    assert ask(client, cid, imported, network, start, end) == ("ok", [], [("0.00", "0.00", "0.00")])


@pytest.mark.parametrize("network", [False, True])
@pytest.mark.parametrize(("start", "end"), [
    ("0001-01-01T00:00:00+08:00", "2026-01-02T10:00:00Z"),
    ("2026-01-01T00:00:00Z", "9999-12-31T23:59:59-08:00"),
])
def test_offset_calendar_bounds_beyond_utc_are_valid_interval_ends(client, make_case, network, start, end):
    """In UTC these bounds fall before the calendar's first day or after its last."""
    cid = make_case("Synthetic offset calendar bounds")
    imported = book(client, cid, [("SOURCE", "X", "B", "100.00", "100.00", "2026-01-02T09:05:00Z"),
                                  ("TARGET", "B", "Z", "100.00", "0.00", "2026-01-02T09:15:00Z")])
    assert ask(client, cid, imported, network, start, end) == ("ok", [], [("100.00", "100.00", "100.00")])
