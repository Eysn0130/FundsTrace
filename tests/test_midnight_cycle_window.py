"""A cycle's span is an interval when a record proves only its day.

A date, or a 00:00:00 without an offset, lies somewhere in its day
(time_precision.of). The cycle window compares the span the records allow:
at most the window is a cycle, more than the window at least is none, and a
span that may fall either side is listed apart as a possible cycle with an
unknown time of day, never counted or reported as "no cycle". Synthetic
statements imported as CSV text and as workbook date-time cells.
"""
from datetime import datetime
import io
import json
import re

from openpyxl import Workbook
import pytest

from test_api_v1 import poll

A, B, C = "000101", "000202", "000303"
HEADER = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "币种"]


def statement(kind, hops):
    rows = [[stamp, payer, payee, "1000.00", "付", "CNY"] for stamp, payer, payee in hops]
    if kind == "csv":
        text = "\n".join(",".join(row) for row in [HEADER, *rows]) + "\n"
        return "cycle.csv", text.encode()
    book = Workbook()
    sheet = book.active
    sheet.append(HEADER)
    for stamp, *rest in rows:
        sheet.append([datetime.fromisoformat(stamp), *rest])
    stream = io.BytesIO()
    book.save(stream)
    return "cycle.xlsx", stream.getvalue()


def imported(client, make_case, kind, hops):
    cid = make_case("Synthetic midnight cycle")
    base = f"/api/v1/cases/{cid}"
    name, raw = statement(kind, hops)
    ready = client.post(base + "/imports/preview", files={"file": (name, raw)}).raise_for_status().json()
    submission = {"mode": ready["mode"], "mapping": ready["mapping"]}
    if ready.get("layout_review"):
        submission["ready_revision"] = ready["layout_review"]["revision"]
    client.post(base + "/imports/" + ready["import_id"] + "/commit", json=submission).raise_for_status()
    assert poll(client, cid, ready["import_id"])["result"]["ok"] == len(hops)
    return cid


def cycles(client, cid, days):
    response = client.post("/api/analysis/run", json={"case_id": cid, "params": {
        "algorithms": ["cycles"], "cycle_window_days": days}})
    assert response.status_code == 200, response.text
    return response.json()["cycles"]


def spans(items):
    return [(item["span_days"], item["span_days_min"], item["span_days_max"], item["temporal_status"]) for item in items]


# Last payment at a midnight of the next day: it lies in [04-16 00:00, 04-17 00:00),
# so the cycle spans at least 15 h (0.6 day) and less than 39 h (1.6 days).
LATE_MIDNIGHT = [("2033-04-15 09:00:00", A, B), ("2033-04-15 13:00:00", B, C), ("2033-04-16 00:00:00", C, A)]
# First payment at a midnight: the returns at 07:00 and 08:00 next day leave a
# span over 8 h (0.3 day) and at most 32 h (1.3 days).
EARLY_MIDNIGHT = [("2033-04-15 00:00:00", A, B), ("2033-04-16 07:00:00", B, C), ("2033-04-16 08:00:00", C, A)]


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
@pytest.mark.parametrize(("hops", "shortest", "longest"), [(LATE_MIDNIGHT, 0.6, 1.6), (EARLY_MIDNIGHT, 0.3, 1.3)])
def test_a_span_straddling_the_window_is_a_possible_cycle_only(client, make_case, kind, hops, shortest, longest):
    cid = imported(client, make_case, kind, hops)
    one_day = cycles(client, cid, 1)
    assert (one_day["count"], one_day["cycles"]) == (0, [])
    assert one_day["possible_count"] == 1
    [possible] = one_day["possible_cycles"]
    assert spans([possible]) == [(None, shortest, longest, "continuous")]
    assert possible["window_fit"] == "possible"
    assert possible["loop_names"][0] == possible["loop_names"][-1]
    assert [edge["observation_amount"] for edge in possible["edges"]] == ["1000.00"] * 3
    assert one_day["by_currency"][0]["possible_count"] == 1

    two_days = cycles(client, cid, 2)
    assert (two_days["count"], two_days["possible_count"], two_days["possible_cycles"]) == (1, 0, [])
    assert spans(two_days["cycles"]) == [(None, shortest, longest, "continuous")]
    assert two_days["cycles"][0]["window_fit"] == "within"


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_an_explicit_clock_keeps_an_exact_span(client, make_case, kind):
    cid = imported(client, make_case, kind, [*LATE_MIDNIGHT[:2], ("2033-04-16 23:00:00", C, A)])
    one_day = cycles(client, cid, 1)
    assert (one_day["count"], one_day["possible_count"]) == (0, 0)
    two_days = cycles(client, cid, 2)
    assert two_days["count"] == 1 and two_days["possible_count"] == 0
    assert spans(two_days["cycles"]) == [(1.6, 1.6, 1.6, "continuous")]  # 38 h


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_same_day_midnight_inside_the_window_is_a_cycle_of_unknown_order(client, make_case, kind):
    cid = imported(client, make_case, kind, [
        ("2033-04-15 09:00:00", A, B), ("2033-04-15 00:00:00", B, C), ("2033-04-15 10:00:00", C, A)])
    found = cycles(client, cid, 1)
    assert (found["count"], found["possible_count"]) == (1, 0)
    [cycle] = found["cycles"]
    # Every record lies within 04-15: under one day, at least the hour between 09:00 and 10:00.
    assert spans([cycle]) == [(None, 0.0, 1.0, "unknown")]
    assert cycle["continuous"] is None
    assert [check["order"] for check in cycle["hop_checks"]] == ["unknown", "unknown"]


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_midnight_more_than_the_window_away_is_no_cycle(client, make_case, kind):
    cid = imported(client, make_case, kind, [
        ("2033-04-15 09:00:00", A, B), ("2033-04-15 13:00:00", B, C), ("2033-04-18 00:00:00", C, A)])
    found = cycles(client, cid, 1)
    assert (found["count"], found["possible_count"]) == (0, 0)
    # 04-18 starts 63 h after 09:00 on 04-15: more than two days, under four.
    assert (cycles(client, cid, 2)["possible_count"], cycles(client, cid, 3)["possible_count"]) == (0, 1)
    assert cycles(client, cid, 4)["count"] == 1


def test_the_report_lists_possible_cycles_apart_and_never_says_none_found(client, make_case):
    cid = imported(client, make_case, "csv", LATE_MIDNIGHT)
    params = {"algorithms": ["cycles"], "cycle_window_days": 1}
    response = client.post("/api/analysis/report", json={"case_id": cid, "params": params})
    assert response.status_code == 200, response.text
    page = response.text
    snapshot = json.loads(re.search(r'<script type="application/json" id="funds-trace-report-data">(.*?)</script>',
                                    page, re.S).group(1))["results"]["cycles"]
    assert (snapshot["count"], snapshot["possible_count"]) == (0, 1)
    assert "未发现符合环路参数" not in page
    assert "可能成环（时刻未知）" in page
    assert "0.6–1.6 天" in page
