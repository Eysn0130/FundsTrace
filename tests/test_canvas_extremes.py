"""The program's first and last payment answers, using synthetic source clocks."""
import re

import pytest

from app.services import canvas_answer, canvas_flows, case_database
from test_canvas_flows import _taken, book
from test_clock_range_projection_137 import DAY, HEADER, OWN, PEER
from test_cross_source_support import register
from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted
from test_table_structure_reading import lines


ORDERS = {"最早": "时间从早到晚", "最晚": "时间从晚到早"}


def answer(snap, mark, *, question=None, implicit=False, **filters):
    facts = canvas_flows.Facts(question=question or f"{mark}的一笔是哪笔？")
    if not implicit:
        filters["order"] = ORDERS[mark]
    reader, target = canvas_flows.Flows(facts, lambda *_: None), {"limit": 1, **filters}
    try:
        raw = reader.read(snap, target)
    except canvas_flows.Refused as error:
        # The payee also contains the exact summary. Confirm the original name
        # query once, with the same conditions, as the desktop tool requests.
        assert filters.get("payee") == "合成乙商贸" and '摘要写作“合成”' in str(error)
        raw = reader.read(snap, target)
    shown = canvas_answer.answer(facts, "[[R1]]")
    assert "ftrow:" not in raw and "](ftrow:" in shown
    assert len(set(canvas_flows.listed_flows(shown))) == 1
    return shown


def uncertain(text):
    assert "分不出先后" in text and "时间相同" not in text
    assert "最早的一笔**" not in text and "最晚的一笔**" not in text
    assert "按时间从" not in text


@pytest.mark.parametrize("reverse", [False, True])
def test_instants_compete_across_midnight_and_keep_their_original_links(client, make_case, reverse):
    cid = make_case("Synthetic UTC across dates")
    # 16:10Z precedes 17:10Z, despite the later local calendar date.
    left, right = "2026-07-06 00:10:00+08:00", "2026-07-05 17:10:00Z"
    files = [("left.csv", [("SYN-LEFT-11", left, "7.11")]), ("right.csv", [("SYN-RIGHT-22", right, "8.22")])]
    snap = _taken(client, cid, dict(reversed(files) if reverse else files))
    try:
        for mark, clock, name, amount in (("最早", left, "left.csv", "7.11"), ("最晚", right, "right.csv", "8.22")):
            shown = answer(snap, mark, implicit=reverse)
            assert f"**{mark}的一笔**：{clock}，SYN-A 付给 SYN-B CNY {amount}" in shown
            assert f"| {clock} |" in shown and f"{name} 第 2 行](ftrow:" in shown
            assert "另有 1 笔未列" in shown and "分不出先后" not in shown
            [flow] = set(canvas_flows.listed_flows(shown))
            assert case_database.query(snap, f"select trade_no from ledger_rows where flow_no={flow}").rows == (
                ("SYN-LEFT-11" if mark == "最早" else "SYN-RIGHT-22",),)
    finally:
        case_database.release(cid)


def test_utc_tie_and_one_microsecond_do_not_depend_on_the_first_displayed_row(client, make_case):
    cid = make_case("Synthetic fractional seconds")
    a, b, c = "2026-07-06T00:10:00.000000+0800", "2026-07-05 16:10:00Z", "2026-07-05 16:10:00.000001Z"
    snap = _taken(client, cid, {"tie.csv": [("SYN-A1", a, "1.11"), ("SYN-B2", b, "2.22")],
                                "next.csv": [("SYN-C3", c, "3.33")]})
    try:
        for mark in ORDERS:
            text = answer(snap, mark, file="tie.csv")
            assert f"**{mark}的有 2 笔，时间相同**" in text and f"{mark}的一笔**" not in text
            assert "tie.csv 第" in text and "next.csv" not in text and "另有 1 笔未列" in text
        assert f"**最早的有 2 笔，时间相同**，其中一笔：{a}" in answer(snap, "最早")
        assert f"**最晚的一笔**：{c}" in answer(snap, "最晚")
        assert f"**最早的一笔**：{b}" in answer(snap, "最早", at_least="2.22")
    finally:
        case_database.release(cid)


def test_a_named_payee_keeps_only_its_own_clocks(client, make_case):
    a, b = "2026-07-06 00:10:00+08:00", "2026-07-06 00:10:00+07:00"
    cid = book(client, make_case, [
        ("zones.csv", a, "出", "乙", "7.11", "CNY", "合成"),
        ("zones.csv", b, "出", "乙", "8.22", "CNY", "合成"),
        ("wall.csv", "2026-07-05 17:10:00", "出", "丁", "9.33", "CNY", "合成")])
    snap = case_database.snapshot(cid)
    try:
        for mark, clock in zip(ORDERS, (a, b)):
            uncertain(answer(snap, mark, implicit=True))
            named = answer(snap, mark, question=f"给合成乙商贸{mark}的一笔是哪笔？", payee="合成乙商贸")
            assert f"**{mark}的一笔**：{clock}" in named and "wall.csv" not in named
            wall = answer(snap, mark, file="wall.csv")
            assert f"**{mark}的一笔**：2026-07-05 17:10:00，" in wall and "zones.csv" not in wall
    finally:
        case_database.release(cid)


def test_minute_includes_its_last_microsecond_even_in_a_lazy_snapshot(client, make_case, monkeypatch):
    cid = make_case("Synthetic printed minutes")
    monkeypatch.setattr(case_database, "LARGE", 0)
    minute = "2026-07-05 17:10"
    snap = _taken(client, cid, {
        "inside.csv": [("SYN-1", minute + ":30", "1.00"), ("SYN-2", minute, "2.00"),
                       ("SYN-3", minute + ":59.999999", "3.00")],
        "next.csv": [("SYN-4", "2026-07-05 17:11:00", "4.00")]})
    try:
        assert snap.unread
        for mark in ORDERS:
            text = answer(snap, mark, file="inside.csv")
            uncertain(text)
            assert f"| {minute} |" in text and f"{minute}:00" not in text
            assert "另有 2 笔未列" in text
        uncertain(answer(snap, "最早", at_most="2"))
        assert "**最晚的一笔**：2026-07-05 17:11:00，" in answer(snap, "最晚")
        assert f"**最早的一笔**：{minute}，" in answer(snap, "最早", clock_from="17:10", at_least="2", file="inside.csv",
                                                      at_most="2")
    finally:
        case_database.release(cid)


def test_printed_hour_keeps_its_bounds_and_the_window_guard(client, make_case):
    cid = make_case("Synthetic hours and points")
    register(client, cid, ("hours.csv", lines(HEADER, *[
        [DAY, value, OWN, PEER, "出", f"{i}.00"]
        for i, value in enumerate(("上午10时", "10:59:59.999999", "11:00:00", "09:59:59.999999"), 1)])))
    snap = case_database.snapshot(cid)
    try:
        for mark in ORDERS:
            text = answer(snap, mark, clock_from="10:00", clock_to="10:59")
            uncertain(text)
            assert "上午10时" in text and "00:00:00" not in text and "另有 1 笔未列" in text
        assert f"**最早的一笔**：{DAY} 上午10时，" in answer(snap, "最早", clock_from="10:00", at_least="1", at_most="1")
        assert f"**最早的一笔**：{DAY} 09:59:59.999999，" in answer(snap, "最早")
        assert f"**最晚的一笔**：{DAY} 11:00:00，" in answer(snap, "最晚")
        with pytest.raises(case_database.QueryError, match="时刻精度"):
            case_database.query(snap, 'select flow_no from ledger_rows order by "time" limit 1')
    finally:
        case_database.release(cid)


def test_two_originals_of_one_payment_are_not_two_tied_payments(client, make_case):
    cid = make_case("Synthetic original observations")
    accepted(client, cid, [
        ("payer.csv", csv_rows([transaction("SYN-A")])),
        ("payee.csv", csv_rows([transaction("SYN-B", 记账顺序号="2")])),
    ], scope_bank=None)
    snap = case_database.snapshot(cid)
    try:
        assert case_database.query(snap, "select count(*),count(distinct fact_key) from ledger_rows").rows == ((2, 1),)
        for mark in ORDERS:
            text = answer(snap, mark)
            assert f"**{mark}的一笔**：2026-01-01 10:00:00，" in text
            assert "时间相同" not in text and "笔未列" not in text
            assert re.search(r"CNY 100\.00.*第 2 行\]\(ftrow:", text)
    finally:
        case_database.release(cid)


def test_a_second_print_of_the_payment_can_straddle_a_competitor(client, make_case):
    from test_canvas_path_ledger_clock import judged_pair

    # One payment has a June 2 debit and a June 7 credit. A second
    # payment on June 2 lies between those two observations.
    cid, _, _ = judged_pair(client, make_case, False, "2026-06-02 10:01:00")
    snap = case_database.snapshot(cid)
    try:
        assert case_database.query(snap, "select count(*),count(distinct fact_key) from ledger_rows").rows == ((3, 2),)
        for mark, stamp in (("最早", "2026-06-02 10:01:00"), ("最晚", "2026-06-07 10:05:00")):
            text = answer(snap, mark)
            uncertain(text)
            assert "另有 1 笔未列" in text
            only = answer(snap, mark, file="payee.csv")
            assert f"**{mark}的一笔**：{stamp}" in only and "payer.csv" not in only
    finally:
        case_database.release(cid)


def test_only_exact_clocks_may_tie_and_other_overlaps_do_not_hide_them(client, make_case):
    cid = make_case("Synthetic competing minute and seconds")
    t = "2026-07-05 17:10"
    snap = _taken(client, cid, {
        "seconds.csv": [("SYN-S1", t + ":00", "4.00"), ("SYN-S2", t + ":00.000", "2.00")],
        "minutes.csv": [("SYN-M1", t, "1.00"), ("SYN-M2", t, "3.00")],
        "outside.csv": [("SYN-X", "2026-07-05 17:09:59.999999", "5.00")]})
    try:
        for mark in ORDERS:
            exact = answer(snap, mark, file="seconds.csv")
            assert f"**{mark}的有 2 笔，时间相同**" in exact
            uncertain(answer(snap, mark, file="minutes.csv"))
            uncertain(answer(snap, mark, at_most="4"))
        exact = answer(snap, "最早", at_least="2", at_most="2")
        assert f"**最早的一笔**：{t}:00.000，" in exact
        assert "**最早的一笔**：2026-07-05 17:09:59.999999，" in answer(snap, "最早")
        uncertain(answer(snap, "最晚"))
    finally:
        case_database.release(cid)
