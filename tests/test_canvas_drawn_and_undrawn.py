"""Every counted payment stands on the canvas once: on a connection, in a subtotal of its account, or among those not drawn."""
import pytest

import canvas_money_reference as reference
from app import analysis_snapshot, counterparty_copies, db
from test_canvas_investigation import seed as insert
from test_canvas_money_reference import assert_windows
from test_counterparty_copies import C, D, OWN
from test_posting_prints import carried, load


def graph(client, case):
    return client.get("/api/graph", params={"case_id": case}).json()


def stands_once(client, database, case):
    """The canvas, its filtered view, its time window and its playback against an independent count of the records."""
    rows = reference.rows(database, case)
    want, drawn = reference.expected(rows), reference.drawn(graph(client, case))
    assert reference.differences(want, drawn) == []
    parts = [*drawn["edges"].values(), *(line for node in drawn["nodes"].values() for line in node["alone"].values()), drawn["undrawn"]]
    assert (sum(count for count, _ in parts), sum(sum(money.values()) for _, money in parts)) == (
        want["total"][0], sum(want["total"][1].values()))
    assert_windows(client, case, rows)
    # The earlier of the two records alone, then both.
    assert_windows(client, case, rows, until="2026-01-01T10:00:10")
    return want


NOBODY = {"payer_account": "", "payer_name": "", "payee_account": "", "payee_name": "", "self_account": ""}
BOTH_ENDS, PAYER_ONLY = {}, {"payee_account": "", "payee_name": ""}
OTHER_END = {"payer_account": "", "payer_name": "", "payee_account": "SYN-Z"}


@pytest.mark.parametrize("kept,other", [
    (NOBODY, NOBODY), (BOTH_ENDS, NOBODY), (NOBODY, BOTH_ENDS), (BOTH_ENDS, PAYER_ONLY), (PAYER_ONLY, BOTH_ENDS),
    (PAYER_ONLY, NOBODY), (NOBODY, PAYER_ONLY), (PAYER_ONLY, OTHER_END)], ids=[
    "neither names anybody", "kept names both, other nobody", "kept names nobody, other both", "kept names both, other the payer",
    "kept names the payer, other both", "kept names the payer, other nobody", "kept names nobody, other the payer", "each another end"])
def test_a_payment_of_two_records_stands_once_whatever_ends_they_name(client, database, make_case, kept, other):
    case = make_case("SYN shown")
    first, second, _ = insert(database, case, [kept, {**other, "trade_time": "2026-01-01 10:00:30"}, {}])
    database.x("insert into same_side_folds values (?,?,?),(?,?,?)", [case, first, first, case, second, first])
    assert stands_once(client, database, case)["total"][0] == 2


def test_a_payment_whose_prints_contradict_at_both_ends_is_not_drawn_and_counted_once(client, database, make_case):
    """Four files, each naming one end, that the user judged one payment: both ends are apart, so nothing can be drawn."""
    head = ["交易时间", "付款方账号", "付款方户名", "收款方账号", "收款方户名", "交易金额", "币种", "交易流水号"]
    case = int(make_case("SYN apart"))
    for upload in carried("csv", [(head, [["2026-03-01 11:00:00", *ends, "50.00", "CNY", "SYN-88"]]) for ends in (
            (OWN, "合成甲", "", ""), ("", "", C, "合成丙"), (D, "合成丁", "", ""), ("", "", "6222000000000202", "合成乙"))]):
        load(client, case, upload)
    while group := db.q_raw("select group_key,left_id,right_id from same_side_group_pairs where case_id=? and judged is null", [case]):
        said = client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
            "group_key": group[0]["group_key"], "member_ids": [str(group[0]["left_id"]), str(group[0]["right_id"])],
            "verdict": "same", "analysis_revision": analysis_snapshot.revision(case)})
        assert said.status_code == 200, said.text
    db.x("insert into tracked_flows(case_id,canvas_id,flow_id) select case_id,0,id from flows where case_id=? on conflict do nothing", [case])
    assert len(counterparty_copies.held_flows(case)) == 4
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 1
    assert graph(client, case)["undrawn"] == {"count": 1, "amount_totals": [{"currency": "CNY", "amount": "50.00"}]}
    stands_once(client, database, case)


def test_a_dot_keeps_its_line_where_the_payment_is_counted_on_a_connection(client, database, make_case):
    case = make_case("SYN dot")
    first, second, _ = insert(database, case, [BOTH_ENDS, {**PAYER_ONLY, "trade_time": "2026-01-01 10:00:30"}, {}])
    database.x("insert into same_side_folds values (?,?,?),(?,?,?)", [case, first, first, case, second, first])
    database.x("""insert into counterparty_copies(case_id,flow_id,side,account,name,source_id,record_no,held)
        values (?,?,'payee','','','SYN',1,'[["SYN-B","","SYN","1"],["SYN-C","","SYN","1"]]')""", [case, second])
    [node] = [node for node in graph(client, case)["nodes"] if node["account"] == "SYN-A"]
    [line] = node["terminal_subtotals"]
    assert (line["cnt"], line["amount_totals"], line["trace_anchors"]) == (0, [], [str(second)])
