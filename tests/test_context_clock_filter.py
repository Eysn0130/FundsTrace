"""Printed clocks in the legacy review, cut at source-wall microsecond precision."""
import pytest

from test_cross_source_support import cold_reopen, register
from test_mirror_pending_groups import export_import
from test_printed_clock_118 import DAY, HEAD, PAYMENT
from test_table_structure_reading import lines
from test_trace_review import review


def opened(client, case):
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").raise_for_status().json()["items"]
    assert len(rows) == 4
    card = review(client, case, rows[0]["id"], x=5)
    ids = [row["id"] for row in card["rows"]]
    assert sorted(ids) == sorted(row["id"] for row in rows)
    assert all(row["currency"] == "CNY" and row["amount"] == "12.34" for row in card["rows"])
    return {"case_id": case, "canvas_id": 0, "flow_ids": ids}, {"X-FundsTrace-Review": card["review"]["token"]}


def ask(client, scope, headers, start, end):
    return client.post("/api/context/window", headers=headers, json=dict(scope, start=start, end=end))


def test_hour_selection_keeps_four_originals_and_only_the_anchor_amount_after_replay(client, make_case, database):
    case = make_case("Synthetic printed hour")
    source = register(client, case, ("S370.csv", lines(HEAD, *[[DAY, "上午10时", *PAYMENT]] * 4)))
    cold_reopen(database)
    _, restored = export_import(client, case)

    def check(cid):
        scope, headers = opened(client, cid)
        ids = scope["flow_ids"]

        def cut(start, end):
            return ask(client, scope, headers, DAY + "T" + start if start else "",
                       DAY + "T" + end if end else "").raise_for_status().json()

        for start, end in [("10:00", "10:59:59.999999"), ("10:00", ""), ("", "10:59:59.999999")]:
            assert cut(start, end) == {"state": "resolved", "flow_ids": ids}
        for start, end in [("00:00", "00:59:59.999999"), ("11:00", ""), ("", "09:59:59.999999")]:
            assert cut(start, end) == {"state": "resolved", "flow_ids": []}
        for start, end in [("10:15", "10:45"), ("10:00", "10:59:59.999998"), ("10:00:00.000001", "")]:
            value = cut(start, end)
            assert value["state"] == "indeterminate" and "时刻精度不足" in value["message"]
            assert "flow_ids" not in value
        money = client.post("/api/context/summary", json=scope, headers=headers).raise_for_status().json()
        assert money["booked"]["forward"] == {
            "cnt": 1, "total": "12.34", "amount_totals": [{"currency": "CNY", "amount": "12.34"}]}
        return scope, headers

    scope, headers = check(case)
    check(restored)
    client.delete(f"/api/v1/cases/{case}/sources/{source['source_id']}/operation",
                  params={"expected_batch_id": source["batch_id"]}).raise_for_status()
    assert ask(client, scope, headers, DAY, DAY).status_code == 409
    check(restored)


@pytest.mark.parametrize("clock", ["14:32:15", "上午10时", None])
def test_contested_midnight_and_posting_clock_prove_only_the_day(client, make_case, clock):
    case = make_case("Synthetic competing clocks")
    if clock:
        data = lines(HEAD, *[["2026-05-01 00:00:00", clock, *PAYMENT]] * 4)
    else:
        data = lines(["记账日期", *HEAD[2:]], *[[f"2026-05-0{i} 10:00:00", *PAYMENT] for i in range(1, 5)])
    book = register(client, case, ("clock.csv", data))
    scope, headers = opened(client, case)
    day = "2026-05-01"
    first = str(book["rows"][2]["flow_id"])
    assert ask(client, scope, headers, day, day).json() == {
        "state": "resolved", "flow_ids": scope["flow_ids"] if clock else [first]}
    for minute in ("00:00", "10:00", "14:32"):
        result = ask(client, scope, headers, day + "T" + minute, day + "T" + minute + ":59.999999").json()
        assert result["state"] == "indeterminate" and "flow_ids" not in result
    # A cut through another day outside the card subset cannot invalidate this selection.
    if not clock:
        only_first = dict(scope, flow_ids=[first])
        assert ask(client, only_first, headers, day, "2026-05-02T10:30").json() == {
            "state": "resolved", "flow_ids": [first]}


def test_window_requires_current_review_and_comparable_bounds(client, make_case):
    case = make_case("Synthetic bound review")
    register(client, case, ("S370.csv", lines(HEAD, *[[DAY, "上午10时", *PAYMENT]] * 4)))
    scope, headers = opened(client, case)
    for patch in ({"case_id": make_case("Other case")}, {"canvas_id": 1}, {"flow_ids": ["9223372036854775807"]}):
        assert ask(client, dict(scope, **patch), headers, DAY, DAY).status_code == 409
    for start, end in ((DAY, DAY + "T12:00Z"), (DAY + "T12:00", DAY + "T10:00"),
                       ("", ""), ("invalid", ""), (DAY + "T10:00-00:00", "")):
        assert ask(client, scope, headers, start, end).status_code == 422
    for zone in ("Z", "+08:00"):
        result = ask(client, scope, headers, DAY + "T00:00" + zone, DAY + "T23:59:59.999999" + zone)
        assert result.status_code == 422 and result.json()["detail"]["code"] == "time_basis_incomparable"
    params = {"case_id": case, "canvas_id": 0}
    client.delete("/api/context/review", params=params, headers=headers).raise_for_status()
    assert ask(client, scope, headers, DAY, DAY).status_code == 409


def test_explicit_offset_keeps_both_clocks_and_the_exact_instant(client, make_case):
    # Same two files as test_partial_windows_keep_their_case_and_offset_domain.
    case = make_case("Synthetic offset")
    register(client, case, ("first.csv", lines(HEAD, [DAY, "上午10时", *PAYMENT])))
    offset = register(client, case, ("offset.csv", lines(
        ["交易时间", *HEAD[2:]], [DAY + "T10:32:43+08:00", *PAYMENT[:3], "4.00"])))
    anchor = str(offset["rows"][2]["flow_id"])
    card = review(client, case, anchor, x=5)
    scope = {"case_id": case, "flow_ids": [anchor]}
    headers = {"X-FundsTrace-Review": card["review"]["token"]}

    def cut(start, end):
        return ask(client, scope, headers, DAY + "T" + start, DAY + "T" + end).raise_for_status().json()

    for left, right in (("10:32:43", "10:32:43"), ("02:32:43Z", "10:32:43+08:00")):
        assert cut(left, right) == {"state": "resolved", "flow_ids": [anchor]}
    for left, right in (("02:32:43", "02:32:43"), ("10:32:43Z", "10:32:43Z"),
                        ("02:32:42Z", "02:32:42.999999Z"), ("02:32:43.000001Z", "02:32:44Z")):
        assert cut(left, right) == {"state": "resolved", "flow_ids": []}


def test_opaque_source_and_changed_membership_cannot_issue_a_false_empty_result(client, make_case):
    # The opaque packed clock from test_an_opaque_time_never_becomes_a_midnight_or_a_packed_hour.
    case = make_case("Synthetic opaque clock")
    book = register(client, case, ("opaque.csv", lines(HEAD, [DAY, "93005000", *PAYMENT])))
    anchor = str(book["rows"][2]["flow_id"])
    card = review(client, case, anchor)
    scope = {"case_id": case, "flow_ids": [anchor]}
    headers = {"X-FundsTrace-Review": card["review"]["token"]}
    for stamp in ("00:00", "09:30"):
        answer = ask(client, scope, headers, DAY + "T" + stamp, DAY + "T" + stamp + ":59.999999")
        assert answer.raise_for_status().json()["state"] == "indeterminate"
    client.post("/api/track", json=scope).raise_for_status()
    stale = ask(client, scope, headers, DAY, DAY)
    assert stale.status_code == 409 and "关系成员已更新" in stale.json()["detail"]
    reopened = review(client, case, anchor)
    headers = {"X-FundsTrace-Review": reopened["review"]["token"]}
    assert ask(client, scope, headers, DAY, DAY).json() == {"state": "resolved", "flow_ids": [anchor]}
