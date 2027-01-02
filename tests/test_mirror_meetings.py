"""Questions that only a bank number, or time and amount, bring up come last: they take no fold and no question away (v53)."""
import pytest

from app import db
import test_mirror_three_day_window as window
from test_cross_source_support import register

HEAD = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额,交易流水号\n"
A, B, C, D, Z = "SYN-A-0001", "SYN-B-0002", "SYN-C-0003", "SYN-D-0004", "SYN-Z-0009"


def _book(name, own, flag, moves, numbers):
    """The ledger of window._chained, and beside each move its bank number."""
    rows = window._chained(own, flag, moves)
    return name, (HEAD + "\n".join(f"{row},{number}" for row, number in zip(rows, ["", *numbers, ""])) + "\n").encode()


def _settled(cid):
    named = {row["id"]: (row["self_account"], str(row["trade_time"])[:10]) for row in db.q_raw(
        "select id,self_account,trade_time from flows where case_id=? and amount=100", [cid])}
    folds = sorted((row["rule"], *sorted((named[row["flow_id"]], named[row["kept_id"]]))) for row in db.q_raw(
        "select rule,flow_id,kept_id from mirror_pairs where case_id=? and flow_id<>kept_id", [cid]))
    groups = sorted(sorted(named[int(value)] for value in row["members"].split(",")) for row in db.q_raw(
        """select string_agg(flow_id::varchar,',') members from mirror_group_members where case_id=? group by group_key""", [cid]))
    return folds, groups


@pytest.mark.parametrize("fourth", [False, True])
@pytest.mark.parametrize("booked", ["2026-01-03", "2026-01-07"])
def test_a_shared_number_takes_no_record_from_the_one_it_names(client, make_case, booked, fourth):
    """A names B, who books it days later. C holds a receipt of the amount half a minute after, under the same number."""
    cid = make_case("SYN number in a third book")
    register(client, cid, _book("a.csv", A, "借", [("2026-01-02 10:00:00", B, 10000)], ["SYN-X001"]))
    register(client, cid, _book("b.csv", B, "贷", [(f"{booked} 11:00:00", A, 10000)], ["SYN-X001"]))
    register(client, cid, _book("c.csv", C, "贷", [("2026-01-02 10:00:30", D if fourth else Z, 10000)], ["SYN-X001"]))
    if fourth:
        register(client, cid, _book("d.csv", D, "借", [("2026-01-02 10:00:20", C, 10000)], ["SYN-X001"]))
    folds, groups = _settled(cid)
    paid, received, other = (A, "2026-01-02"), (B, booked), (C, "2026-01-02")
    near = booked == "2026-01-03"
    assert folds == ([("120s", other, (D, "2026-01-02"))] if fourth else []) + ([("three_day", paid, received)] if near else [])
    assert groups == ([] if near else [[paid, received] if fourth else [paid, received, other]])


def test_a_second_pair_by_number_never_competes_with_a_fold(client, make_case):
    """A pays B, booked a day later; the same day both also write a clearing account beside another number."""
    cid = make_case("SYN clearing pair beside a fold")
    register(client, cid, _book("a.csv", A, "借", [("2026-01-02 10:00:00", B, 10000), ("2026-01-02 12:00:00", Z, 10000)],
                                ["SYN-X001", "SYN-X002"]))
    register(client, cid, _book("b.csv", B, "贷", [("2026-01-02 12:00:20", Z, 10000), ("2026-01-03 11:00:00", A, 10000)],
                                ["SYN-X002", "SYN-X001"]))
    assert _settled(cid) == ([("three_day", (A, "2026-01-02"), (B, "2026-01-03"))], [[(A, "2026-01-02"), (B, "2026-01-02")]])


def test_two_payments_and_two_receipts_of_one_second_get_no_crossed_suggestion(client, make_case):
    """Paired by their order in the books, 0001 would stand with 0002: their numbers say otherwise."""
    from test_mirror_unnamed_pending import track_all
    at = "2026-01-04 10:00:07"
    cid = make_case("SYN two by two")
    register(client, cid, _book("a.csv", A, "借", [(at, B, 10000), (at, B, 10000)], ["SYN-PAY-0001", "SYN-PAY-0002"]))
    register(client, cid, _book("b.csv", B, "贷", [(at, Z, 10000), (at, Z, 10000)], ["SYN-PAY-0002", "SYN-PAY-0001"]))
    graph = track_all(client, cid)
    [group] = [item for item in graph["mirror_pending"] if len(item["member_ids"]) == 4]
    assert group["facts"]["pairs"] == []
    answer = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={"group_key": group["group_key"],
        "member_ids": group["member_ids"], "verdict": "same", "analysis_revision": graph["analysis_revision"]})
    assert answer.status_code == 409, answer.text
