"""A row whose question is registered is seen wherever undecided facts are: the
yellow dot, the case's groups to decide, and what the exports state.

``source_ledger.open_questions`` is the one list behind all of them. It holds the
rows that wait, the rows that count with their question, and the rows left out
with it, and drops a counted row once the counterparty's own ledger states the
same payment. All values are synthetic and worked by hand.
"""
import io

from openpyxl import load_workbook
import pytest

from app import source_ledger
from test_cross_source_support import withdraw
from test_export_pending_note import descriptions
from test_mirror_pending_groups import decide, export_import
from test_signed_amount_direction import _csv, _import, _records, _stats, _totals

OWN, PEER, THIRD = "0000WOWN", "0000WPEER", "0000WTHIRD"
STATED = ["交易时间", "本方账号", "对方账号", "交易金额", "收付标志", "交易币种", "交易状态"]
TWO_ENDED = ["交易时间", "付款人账号", "收款人账号", "交易金额", "交易币种", "交易流水号", "交易类型", "交易状态"]
# 处理中 names no outcome: the row counts and asks whether it moved money.
ASKING = ["2030-04-01 09:00:00", OWN, PEER, "100.00", "出", "CNY", "处理中"]


def _groups(client, case_id):
    """待认定组数 of the case page, which the case list repeats."""
    page = {item["currency"]: item["count"] for item in _stats(client, case_id)["undecided_groups"]}
    [listed] = [item for item in client.get("/api/v1/cases", params={"with_counts": True}).json()["items"]
                if str(item["id"]) == str(case_id)]
    assert {item["currency"]: item["count"] for item in listed["undecided_groups"]} == page
    return page


def _graph(client, case_id):
    ids = [int(row["id"]) for row in client.get(f"/api/v1/cases/{case_id}/flows", params={
        "granularity": "observations", "page_size": 100}).json()["items"]]
    if ids:
        assert client.post("/api/track", json={"case_id": case_id, "flow_ids": ids}).status_code == 200
    response = client.get("/api/graph", params={"case_id": case_id})
    assert response.status_code == 200, response.text
    return response.json()


def _dots(graph):
    return {(edge["source"], edge["target"]): edge["direction_question"]["ids"]
            for edge in graph["edges"] if edge.get("direction_question")}


def _note(client, case_id, flow_id):
    """What the dot opens: the record's own message."""
    review = client.get(f"/api/context/{flow_id}", params={"review": True, "x": 5, "case_id": case_id}).json()
    record = client.get(f"/api/context/{flow_id}/record/{flow_id}", params={"case_id": case_id},
                        headers={"X-FundsTrace-Review": review["review"]["token"]})
    assert record.status_code == 200, record.text
    return record.json().get("message") or ""


def test_a_counted_row_with_a_question_is_marked_and_counted_among_the_groups(client, make_case):
    case_id = make_case("Open question counted")
    _import(client, case_id, "own.csv", _csv(STATED, [
        ASKING, ["2030-04-01 10:00:00", OWN, THIRD, "5.00", "出", "CNY", "成功"]]))
    assert _totals(_stats(client, case_id)) == {"CNY": "105.00"}
    assert _groups(client, case_id) == {"CNY": 1}
    graph = _graph(client, case_id)
    [(edge, [flow_id])] = _dots(graph).items()
    assert edge == (OWN, PEER)
    note = _note(client, case_id, flow_id)
    assert "状态格第 7 列「处理中」" in note and "规则未能认定是否动账，待判定；本行已照常计入资金统计。" in note


def _withdraw(client, case_id, job):
    assert withdraw(client, case_id, job["result"]) == 200


@pytest.mark.parametrize("proof", ["shared reference", "user"])
def test_the_counterpartys_own_ledger_answers_the_question(client, make_case, proof):
    """The payee's bank states the same payment: it moved, and which way. Nothing is left to ask."""
    case_id = make_case(f"Open question answered by the other ledger: {proof}")
    # The one balance has none before it: it cannot say whether the row moved.
    headers, cells = [*STATED, "余额"], []
    if proof == "shared reference":
        headers += ["参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号", "本方户名", "对方户名"]
        cells = ["SYN-BANK", "SYN-CLEAR", "SYN-PAY", "SYN-ORDER-1"]
    _import(client, case_id, "own.csv", _csv(headers, [[*ASKING, "900.00", *cells, *(["SYN-holder-OWN", "SYN-holder-PEER"] if cells else [])]]))
    assert _groups(client, case_id) == {"CNY": 1}
    _, peer = _import(client, case_id, "peer.csv", _csv(headers, [
        ["2030-04-01 09:00:20", PEER, OWN, "100.00", "进", "CNY", "成功", "600.00", *cells, *(["SYN-holder-PEER", "SYN-holder-OWN"] if cells else [])]]))
    if proof == "user":
        graph = _graph(client, case_id)
        assert _groups(client, case_id) == {"CNY": 2} and len(_dots(graph)) == 1
        [group] = graph["mirror_pending"]
        assert decide(client, case_id, group, "same").status_code == 200
    assert _totals(_stats(client, case_id)) == {"CNY": "100.00"}
    graph = _graph(client, case_id)
    assert _groups(client, case_id) == {} and _dots(graph) == {}
    for flow_id in (flow_id for edge in graph["edges"] for flow_id in edge["ids"]):
        assert "待判定" not in _note(client, case_id, flow_id)
    # The answer goes with the ledger that gave it.
    _withdraw(client, case_id, peer)
    assert _groups(client, case_id) == {"CNY": 1}


def test_a_waiting_row_counts_once_beside_its_dot(client, make_case):
    case_id = make_case("Open question waiting")
    _import(client, case_id, "own.csv", _csv(STATED, [
        ["2030-02-01 09:00:00", OWN, PEER, "-100.00", "收", "CNY", "成功"]]))
    assert _totals(_stats(client, case_id)) == {} and _groups(client, case_id) == {"CNY": 1}
    [(edge, [flow_id])] = _dots(_graph(client, case_id)).items()
    assert edge == (PEER, OWN)
    assert "规则未能认定收付方向，待判定；本行未计入资金统计。" in _note(client, case_id, flow_id)


def test_a_waiting_row_beside_counted_money_still_shows_its_dot(client, make_case):
    """One relation carries a counted payment and a row that waits: the dot is on that relation."""
    case_id = make_case("Open question on a money relation")
    _import(client, case_id, "own.csv", _csv(STATED, [
        ["2030-02-01 09:00:00", OWN, PEER, "-100.00", "收", "CNY", "成功"],
        ["2030-02-02 09:00:00", OWN, PEER, "30.00", "收", "CNY", "成功"]]))
    graph = _graph(client, case_id)
    [edge] = graph["edges"]
    assert (edge["source"], edge["target"], edge["total"], edge.get("kind")) == (PEER, OWN, "30.00", None)
    assert len(edge["direction_question"]["ids"]) == 1


def test_a_row_left_out_with_its_question_is_counted_though_it_has_no_record(client, make_case):
    case_id = make_case("Open question left out")
    view, _ = _import(client, case_id, "holds.csv", _csv(TWO_ENDED, [
        ["2026-01-05 10:00:00", OWN, PEER, "100.00", "CNY", "SYN-HOLD", "预授权冻结", "成功"],
        ["2026-01-05 10:05:00", OWN, PEER, "61.00", "CNY", "SYN-CAP", "解冻转支付", "成功"]]))
    assert _records(client, case_id, view)[2]["reason_code"] == "limit_change"
    assert _totals(_stats(client, case_id)) == {"CNY": "61.00"}
    assert sum(_groups(client, case_id).values()) == 1
    graph = _graph(client, case_id)
    assert _dots(graph) == {}
    png, _ = descriptions(client, case_id, [flow_id for edge in graph["edges"] for flow_id in edge["ids"]])
    assert "另有 本案 1 条原行是否动账未能认定，均待判定，未计入资金统计" in png


def test_copies_of_one_row_are_one_question_and_go_with_their_import(client, make_case):
    """The same rows in a second export: one payment, one question, until the last copy is withdrawn."""
    case_id = make_case("Open question copies")
    rows = [ASKING, *([f"2030-04-01 {10 + n}:00:00", OWN, THIRD, f"{n + 3}.00", "出", "CNY", "成功"] for n in range(6))]
    _, first = _import(client, case_id, "first.csv", _csv(STATED, rows))
    _, second = _import(client, case_id, "second.csv", _csv(STATED, [
        *rows, ["2030-04-02 09:00:00", OWN, THIRD, "9.00", "出", "CNY", "成功"]]))
    assert _groups(client, case_id) == {"CNY": 1}
    for job, left in ((first, {"CNY": 1}), (second, {})):
        _withdraw(client, case_id, job)
        assert _groups(client, case_id) == left


def test_a_row_with_no_counterparty_carries_the_dot_on_its_subtotal_line(client, make_case):
    case_id = make_case("Open question without a counterparty")
    _import(client, case_id, "own.csv", _csv(STATED, [
        ["2030-04-01 09:00:00", OWN, "", "40.00", "出", "CNY", "处理中"],
        ["2030-04-01 10:00:00", OWN, "", "2.00", "出", "CNY", "成功"]]))
    graph = _graph(client, case_id)
    [node] = [node for node in graph["nodes"] if node["account"] == OWN]
    [line] = node["terminal_subtotals"]
    [asked] = source_ledger.open_questions(case_id)
    assert line["trace_anchors"] == [asked["flow_id"]] and _groups(client, case_id) == {"CNY": 1}


def test_every_export_states_what_waits_and_what_counts(client, make_case):
    case_id = make_case("Open question exports")
    _import(client, case_id, "own.csv", _csv(STATED, [
        ASKING, ["2030-04-02 09:00:00", OWN, PEER, "-7.00", "收", "CNY", "成功"]]))
    graph = _graph(client, case_id)
    note = "另有 1 条记录收付方向未能认定，均待判定，未计入资金统计；1 条记录是否动账待判定，已照常计入"
    for text in descriptions(client, case_id, [flow_id for edge in graph["edges"] for flow_id in edge["ids"]]):
        assert note in text
    book = load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case_id}).content))
    funds = [cell.value for cell in book["资金统计"][2]]
    assert dict(zip([cell.value for cell in book["资金统计"][1]], funds))["待认定组数"] == 2 == _groups(client, case_id)["CNY"]
    assert note in [row[1].value for row in book["统计口径"].iter_rows()]


def test_a_restored_package_keeps_the_same_questions(client, make_case):
    case_id = make_case("Open question package")
    _import(client, case_id, "own.csv", _csv(STATED, [
        ASKING, ["2030-04-02 09:00:00", OWN, THIRD, "-7.00", "收", "CNY", "成功"]]))
    _, restored = export_import(client, case_id)
    assert _groups(client, restored) == _groups(client, case_id) == {"CNY": 2}
    assert set(_dots(_graph(client, restored))) == {(OWN, PEER), (THIRD, OWN)}


@pytest.mark.parametrize("flow_ids", [None, []])
def test_no_question_reads_as_none(client, make_case, flow_ids):
    case_id = make_case("No open question")
    _import(client, case_id, "own.csv", _csv(STATED, [["2030-04-01 09:00:00", OWN, PEER, "1.00", "出", "CNY", "成功"]]))
    assert source_ledger.open_questions(case_id, flow_ids) == []
    assert _groups(client, case_id) == {} and _dots(_graph(client, case_id)) == {}
