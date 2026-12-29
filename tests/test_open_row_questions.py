"""A row whose question is registered is seen wherever undecided facts are: the
yellow dot, the case's groups to decide, and what the exports state.

``source_ledger.open_questions`` is the one list behind all of them. It holds the
rows that wait, the rows that count with their question, and the rows left out
with it, and drops a counted row once a record of the counterparty's own ledger
that asks nothing itself states the same payment. All values are synthetic and worked by hand.
"""
import io

from openpyxl import load_workbook
import pytest

from app import event_resolution, source_ledger
from test_cross_source_support import withdraw
from test_event_import import csv_rows, transaction
from test_export_pending_note import descriptions
from test_mirror_pending_groups import decide, export_import
from test_same_side_split_edges import _judge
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


def _two_ledgers(client, case_id, proof, received):
    """ASKING on the payer's book, the same payment ``received`` on the payee's; proved one by a reference both state,
    or by the user. The payee's import job and the two records, payer's first."""
    # The one balance has none before it: it cannot say whether the row moved.
    headers, cells = [*STATED, "余额"], []
    if proof == "shared reference":
        headers += ["参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号", "本方户名", "对方户名"]
        cells = ["SYN-BANK", "SYN-CLEAR", "SYN-PAY", "SYN-ORDER-1"]
    names = ["SYN-holder-OWN", "SYN-holder-PEER"] if cells else []
    _import(client, case_id, "own.csv", _csv(headers, [[*ASKING, "900.00", *cells, *names]]))
    assert _groups(client, case_id) == {"CNY": 1}
    [asked] = source_ledger.open_questions(case_id)
    _, peer = _import(client, case_id, "peer.csv", _csv(headers, [
        ["2030-04-01 09:00:20", PEER, OWN, "100.00", "进", "CNY", received, "600.00", *cells, *reversed(names)]]))
    [other] = {str(row["id"]) for row in client.get(f"/api/v1/cases/{case_id}/flows", params={
        "granularity": "observations"}).json()["items"]} - {asked["flow_id"]}
    return peer, [asked["flow_id"], other]


def _same(client, case_id):
    [group] = _graph(client, case_id)["mirror_pending"]
    assert decide(client, case_id, group, "same").status_code == 200


@pytest.mark.parametrize("proof", ["shared reference", "user"])
def test_the_counterpartys_own_ledger_answers_the_question(client, make_case, proof):
    """The payee's bank states the same payment: it moved, and which way. Nothing is left to ask."""
    case_id = make_case(f"Open question answered by the other ledger: {proof}")
    peer, flows = _two_ledgers(client, case_id, proof, "成功")
    if proof == "user":
        assert _groups(client, case_id) == {"CNY": 2} and len(_dots(_graph(client, case_id))) == 1
        _same(client, case_id)
    assert _totals(_stats(client, case_id)) == {"CNY": "100.00"}
    assert _groups(client, case_id) == {} and _dots(_graph(client, case_id)) == {}
    for flow_id in flows:
        assert "待判定" not in _note(client, case_id, flow_id)
        # Asked of one record alone, its counterpart still answers.
        assert source_ledger.open_questions(case_id, [flow_id]) == []
    # The answer goes with the ledger that gave it.
    _withdraw(client, case_id, peer)
    assert _groups(client, case_id) == {"CNY": 1}


@pytest.mark.parametrize("proof", ["shared reference", "user"])
def test_two_ledgers_that_both_ask_answer_nothing(client, make_case, proof):
    """Both banks write 处理中: one payment, still undecided, whichever of its records is shown."""
    case_id = make_case(f"Open question on both ledgers: {proof}")
    _, flows = _two_ledgers(client, case_id, proof, "处理中")
    if proof == "user":
        assert _groups(client, case_id) == {"CNY": 3}  # one possible pair, and two questions until it is judged
        _same(client, case_id)
    assert _totals(_stats(client, case_id)) == {"CNY": "100.00"}
    assert _groups(client, case_id) == {"CNY": 1}
    note = "1 条记录是否动账待判定，已照常计入"
    assert source_ledger.question_export_note(case_id) == source_ledger.question_export_note(case_id, flow_ids=flows[:1]) == note
    for flow_id in flows:
        [asked] = source_ledger.open_questions(case_id, [flow_id])
        assert asked["flow_id"] == flow_id
        assert "规则未能认定是否动账，待判定；本行已照常计入资金统计。" in _note(client, case_id, flow_id)
    assert {flow_id for ids in _dots(_graph(client, case_id)).values() for flow_id in ids} == set(flows)


@pytest.mark.parametrize("received,groups", [("成功", {}), ("处理中", {"CNY": 1})])
@pytest.mark.parametrize("copy_kept", [None, False, True])
def test_a_confirmed_event_is_one_payment(client, database, make_case, received, groups, copy_kept):
    """Both books declare one clearing reference: one event. A copy of the payer's record, whichever of the two
    stands for them, belongs to it as well."""
    case_id = make_case(f"Open question on an event {received} {copy_kept}")
    for own, state in (("SYN-A", "处理中"), ("SYN-B", received)):
        _import(client, case_id, f"{own}.csv", csv_rows([transaction(own, 交易状态=state)]))
    assert event_resolution.summary(case_id)["confirmed_events"] == 1
    if copy_kept is not None:
        own_rows = "select id from flows where case_id=? and self_account='SYN-A' order by id"
        [payer] = [row["id"] for row in database.q_raw(own_rows, [case_id])]
        _import(client, case_id, "copy.csv", csv_rows([
            {**{key: value for key, value in transaction("SYN-A", 交易时间="2026-01-01 10:00:01").items() if "参考号" not in key},
             "交易状态": "处理中"}]))
        [copy] = [row["id"] for row in database.q_raw(own_rows, [case_id]) if row["id"] != payer]
        folded, kept = (payer, copy) if copy_kept else (copy, payer)
        # No import folds an event's record into a copy today; the reader does not depend on that.
        database.x("insert into same_side_folds(case_id,flow_id,kept_id) values (?,?,?)", [case_id, folded, kept])
    assert source_ledger.question_counts(source_ledger.open_questions(case_id)) == groups


def test_records_the_user_judged_one_are_one_question(client, make_case):
    """Two rows of one book that may be one payment: one question once they are, none once the payee's bank states it."""
    case_id = make_case("Open question on two rows judged one")
    headers = [*STATED, "支付唯一编号"]
    _import(client, case_id, "own.csv", _csv(headers, [[*ASKING, "SYN-1"], [*ASKING, "SYN-01"]]))
    assert _groups(client, case_id) == {"CNY": 3}
    _graph(client, case_id)
    _judge(client, case_id)
    assert _totals(_stats(client, case_id)) == {"CNY": "100.00"} and _groups(client, case_id) == {"CNY": 1}
    _import(client, case_id, "peer.csv", _csv(STATED, [["2030-04-01 09:00:20", PEER, OWN, "100.00", "进", "CNY", "成功"]]))
    _same(client, case_id)
    assert _totals(_stats(client, case_id)) == {"CNY": "100.00"} and _groups(client, case_id) == {}
    assert _dots(_graph(client, case_id)) == {}


def test_a_waiting_row_counts_once_beside_its_dot(client, make_case):
    case_id = make_case("Open question waiting")
    _import(client, case_id, "own.csv", _csv(STATED, [
        ["2030-02-01 09:00:00", OWN, PEER, "-100.00", "收", "CNY", "成功"]]))
    assert _totals(_stats(client, case_id)) == {} and _groups(client, case_id) == {"CNY": 1}
    [(edge, [flow_id])] = _dots(_graph(client, case_id)).items()
    assert edge == (PEER, OWN)
    assert "规则未能认定收付方向，待判定；本行未计入资金统计。" in _note(client, case_id, flow_id)


def test_a_row_whose_currency_is_open_counts_under_its_own_writing(client, make_case):
    """001 is some bank's own number for a currency. Ruling of 2026-12-24 (table-structure-reading-v14): the row
    counts, its currency open as written, and never joins the yuan total."""
    case_id = make_case("Open question on a currency")
    _import(client, case_id, "own.csv", _csv(STATED, [
        ["2030-02-01 09:00:00", OWN, PEER, "100.00", "出", "001", "成功"],
        ["2030-02-02 09:00:00", OWN, THIRD, "30.00", "出", "CNY", "成功"]]))
    assert _totals(_stats(client, case_id)) == {"001": "100.00", "CNY": "30.00"} and _groups(client, case_id) == {"001": 1}
    graph = _graph(client, case_id)
    [edge] = [edge for edge in graph["edges"] if edge.get("direction_question")]
    assert (edge["source"], edge["target"], edge["direction_question"]["count"]) == (OWN, PEER, 1)
    png, _ = descriptions(client, case_id, [flow_id for edge in graph["edges"] for flow_id in edge["ids"]])
    assert "1 条记录币种待判定，已照常计入" in png and "未计入资金统计" not in png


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


@pytest.mark.parametrize("headers,asking,settled,total", [
    (STATED, ["2030-02-01 09:00:00", OWN, PEER, "-100.00", "收", "CNY", "成功"],
     [[f"2030-04-01 {10 + n}:00:00", OWN, THIRD, f"{n + 3}.00", "出", "CNY", "成功"] for n in range(6)], "33.00"),
    (TWO_ENDED, ["2026-01-05 10:00:00", OWN, PEER, "100.00", "CNY", "SYN-HOLD", "预授权冻结", "成功"],
     [[f"2026-01-05 {10 + n}:05:00", OWN, PEER, f"{n + 61}.00", "CNY", f"SYN-CAP-{n}", "解冻转支付", "成功"] for n in range(6)], "381.00"),
], ids=["waits", "left out"])
def test_a_row_that_does_not_count_is_asked_about_in_every_export_that_holds_it(client, make_case, headers, asking, settled, total):
    """Nothing recognises two rows that are no counted record as one: each original row stands for itself."""
    case_id = make_case(f"Open question in two exports: {settled[0][0]}")
    _import(client, case_id, "first.csv", _csv(headers, [asking, *settled[:5]]))
    assert sum(_groups(client, case_id).values()) == 1
    _import(client, case_id, "second.csv", _csv(headers, [asking, *settled]))
    assert sum(_groups(client, case_id).values()) == 2
    assert _totals(_stats(client, case_id)) == {"CNY": total}


def test_a_possible_reversal_that_also_asks_says_both(client, make_case):
    case_id = make_case("Open question on a possible reversal")
    _import(client, case_id, "own.csv", _csv([*STATED, "摘要"], [
        [*ASKING, "冲正"], ["2030-04-01 10:00:00", OWN, THIRD, "5.00", "出", "CNY", "成功", "转账"]]))
    [asked] = source_ledger.open_questions(case_id)
    note = _note(client, case_id, asked["flow_id"])
    assert "规则未能认定是否动账，待判定；本行已照常计入资金统计。" in note and "可能为冲正，未能证明" in note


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
    note = "另有 1 条记录收付方向未能认定，其中收付方向未定的原行金额 7.00 CNY（1 条），均待判定，未计入资金统计；1 条记录是否动账待判定，已照常计入"
    for text in descriptions(client, case_id, [flow_id for edge in graph["edges"] for flow_id in edge["ids"]]):
        assert note in text
    book = load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case_id}).content))
    funds = [cell.value for cell in book["资金统计"][2]]
    assert dict(zip([cell.value for cell in book["资金统计"][1]], funds))["待认定组数"] == 2 == _groups(client, case_id)["CNY"]
    assert note in [row[1].value for row in book["统计口径"].iter_rows()]


@pytest.mark.parametrize("beside", [[], [["2030-04-02 09:00:00", OWN, THIRD, "9.00", "出", "CNY", "成功"]]], ids=["alone", "with money"])
def test_the_workbook_lists_a_currency_that_holds_only_rows_that_wait(client, make_case, beside):
    case_id = make_case(f"Open question in a currency of its own {len(beside)}")
    _import(client, case_id, "own.csv", _csv(STATED, [
        ["2030-02-01 09:00:00", OWN, PEER, "-100.00", "收", "USD", "成功"], *beside]))
    _graph(client, case_id)
    book = load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case_id}).content))
    head, *rows = book["资金统计"].iter_rows(values_only=True)
    keys = "币种", "交易笔数", "交易金额", "所选原分录数", "待认定组数"
    assert [tuple(dict(zip(head, row))[key] for key in keys) for row in rows] == [
        *([("CNY", 1, "9.00", 1, 0)] if beside else []), ("USD", 0, "0.00", 0, 1)]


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


def test_a_part_whose_account_nobody_can_tell_is_one_question_everywhere(client, make_case):
    """A line between two statements names an account beside an amount: whose the rows on either side are is not told
    (F89). They are held, and each side is one question of the case's groups and of the export's note."""
    case_id = make_case("Open question on an own account")
    head = ["交易时间", "对方账号", "交易金额", "收付标志", "币种", "余额"]
    text = "\n".join(",".join(row) for row in [
        ["账号：6222000000000000018", "", "", "", "", ""], head,
        ["2030-02-01 09:00:00", PEER, "10.00", "收", "CNY", "110.00"], ["2030-02-02 09:00:00", PEER, "20.00", "付", "CNY", "90.00"],
        ["账号：6222000000000000026", "", "9000.00", "", "", "90000.00"],
        ["2030-03-01 09:00:00", PEER, "30.00", "收", "CNY", "90030.00"], ["2030-03-02 09:00:00", PEER, "40.00", "付", "CNY", "89990.00"]])
    _import(client, case_id, "two.csv", text.encode())
    assert _totals(_stats(client, case_id)) == {}
    assert _groups(client, case_id) == {"": 2}
    assert source_ledger.question_export_note(int(case_id)) == "另有 本案 2 条原行本方账号未能认定，均待判定，未计入资金统计"
