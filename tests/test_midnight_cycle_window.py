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
    rows = [[stamp, payer, payee, *(amount or ["1000.00"]), "付", "CNY"] for stamp, payer, payee, *amount in hops]
    if kind == "csv":
        text = "\n".join(",".join(row) for row in [HEADER, *rows]) + "\n"
        return "cycle.csv", text.encode()
    book = Workbook()
    sheet = book.active
    sheet.append(HEADER)
    for stamp, *rest in rows:
        # An explicit offset stays text: a workbook date-time cell carries none.
        sheet.append([stamp if "+" in stamp else datetime.fromisoformat(stamp), *rest])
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


def cycles(client, cid, days, **limits):
    response = client.post("/api/analysis/run", json={"case_id": cid, "params": {
        "algorithms": ["cycles"], "cycle_window_days": days, **limits}})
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
def test_an_offset_midnight_is_an_exact_instant(client, make_case, kind):
    cid = imported(client, make_case, kind, [(stamp.replace(" ", "T") + "+08:00", payer, payee)
                                             for stamp, payer, payee in LATE_MIDNIGHT])
    found = cycles(client, cid, 1)
    assert (found["count"], found["possible_count"]) == (1, 0)
    # 09:00 to the next midnight, both at +08:00: exactly 15 h.
    assert spans(found["cycles"]) == [(0.6, 0.6, 0.6, "continuous")]
    assert found["cycles"][0]["start_time"].endswith("Z") and found["time_basis"] == "utc"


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


D = "000404"


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_definite_cycle_dropped_by_the_display_limit_is_never_listed_as_possible(client, make_case, kind):
    # A-B closes within two hours (return 50 of 100), and again from B over a
    # date-only 04-02 payment, which only possibly fits one day. C-D returns
    # in full, ranks first and takes the single display place.
    cid = imported(client, make_case, kind, [
        ("2033-04-01 10:00:00", A, B, "100.00"), ("2033-04-01 12:00:00", B, A, "50.00"),
        ("2033-04-02", A, B, "10.00"), ("2033-04-05 10:00:00", C, D, "100.00"), ("2033-04-05 11:00:00", D, C, "100.00")])
    full = cycles(client, cid, 1)
    assert sorted(item["accounts"][0] for item in full["cycles"]) == [A, C]
    assert full["possible_cycles"] == []
    limited = cycles(client, cid, 1, cycle_max=1)
    assert [(item["accounts"], item["window_fit"]) for item in limited["cycles"]] == [([C, D], "within")]
    assert (limited["possible_count"], limited["possible_cycles"]) == (0, [])
    assert limited["search"]["result_limited"] is True and limited["truncated"] is True


def _brute_force(flows, window, max_len=4):
    """Every simple cycle, with no proved reversal, classified by the span its records allow."""
    from datetime import timedelta

    def when(flow):
        start = datetime.fromisoformat(flow["trade_time"])
        return start, start + timedelta(days=1) if flow["_day_only"] else start

    def later(left, right):
        (a, _), (b, _) = when(left), when(right)
        if left["_day_only"] or right["_day_only"]:
            return a.date() > b.date()
        return a > b

    found = {}

    def extend(path):
        last = path[-1]
        for flow in flows:
            if flow["payer_account"] != last["payee_account"] or flow in path or later(last, flow):
                continue
            accounts = [item["payer_account"] for item in path]
            if flow["payee_account"] == path[0]["payer_account"]:
                if later(path[0], flow):
                    continue
                spans = [when(item) for item in [*path, flow]]
                shortest = max(max(a for a, _ in spans) - min(b for _, b in spans), timedelta(0))
                longest = max(b for _, b in spans) - min(a for a, _ in spans)
                if shortest <= window:
                    nodes = [*accounts, flow["payer_account"]]
                    key = tuple(nodes[nodes.index(min(nodes)):] + nodes[:nodes.index(min(nodes))])
                    found[key] = found.get(key) or longest <= window
            elif flow["payee_account"] not in accounts and len(path) + 1 < max_len:
                extend([*path, flow])

    for flow in flows:
        extend([flow])
    return {key for key, definite in found.items() if definite}, {key for key, definite in found.items() if not definite}


def test_bounded_cycle_lists_match_a_brute_force_under_small_display_limits():
    import random
    from datetime import timedelta
    from decimal import Decimal

    from app import analytics

    rng = random.Random(20261204)
    for trial in range(400):
        flows, accounts = [], rng.choice(["ABC", "ABCD"])
        for number in range(rng.randint(5, 12)):
            payer, payee = rng.sample(accounts, 2)
            midnight = rng.random() < 0.35
            stamp = f"2033-04-{rng.randint(1, 3):02d} " + ("00:00:00" if midnight else f"{rng.randint(1, 23):02d}:00:00")
            flows.append({"id": number + 1, "payer_account": payer, "payee_account": payee, "payer_name": "",
                          "payee_name": "", "amount": Decimal(rng.choice(["10.00", "50.00", "100.00"])),
                          "currency": "CNY", "trade_time": stamp, "trade_time_utc": None, "_day_only": midnight})
        definite, possible = _brute_force(flows, timedelta(days=1))

        def keys(items):
            return [tuple(item["accounts"][item["accounts"].index(min(item["accounts"])):]
                          + item["accounts"][:item["accounts"].index(min(item["accounts"]))]) for item in items]

        for limit in (1, 2, 3, 100):
            result = analytics._find_cycles(flows, 4, limit, Decimal(0), 1, 10 ** 6, 300, None)
            shown, apart = keys(result["cycles"]), keys(result["possible_cycles"])
            context = (trial, limit, flows)
            assert set(shown) <= definite and set(apart) <= possible, context
            assert len(shown) == len(set(shown)) == min(limit, len(definite)), context
            if not definite:
                assert len(apart) == min(limit, len(possible)), context
            if limit == 100:
                assert (set(shown), set(apart)) == (definite, possible), context


def test_a_cycle_without_holder_names_lists_the_account_numbers():
    from decimal import Decimal

    from app import analytics

    flows = [{"id": number + 1, "payer_account": payer, "payee_account": payee, "payer_name": "",
              "payee_name": "", "amount": Decimal("100.00"), "currency": "CNY",
              "trade_time": f"2033-04-01 {hour:02d}:00:00", "trade_time_utc": None, "_day_only": False}
             for number, (payer, payee, hour) in enumerate((("SYN-A", "SYN-B", 9), ("SYN-B", "SYN-C", 10),
                                                            ("SYN-C", "SYN-A", 11)))]
    result = analytics._find_cycles(flows, 4, 30, Decimal(0), 1, 10 ** 6, 300, None)
    assert result["count"] == 1
    cycle = result["cycles"][0]
    assert cycle["accounts_names"] == cycle["accounts"]
