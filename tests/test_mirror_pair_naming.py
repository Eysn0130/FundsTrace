"""Naming one pair of a pending same-pair group (open PR review 6 and 7).

All rows are synthetic; expected counts are worked by hand.

* Review 6: three CNY 100.00 rows on one SYN-A -> SYN-B edge, out of SYN-A's
  ledger at 09:00 and 09:30 and into SYN-B's at 10:00, each declaring a
  different reference of one scope. No pair can be suggested, yet the group
  is pending: the canvas marks the edge (asserted on this very graph response
  by tests/mirror_judgment_harness.mjs) and the user can still answer.
* Review 7: out at 09:00 "采购物料" and 09:30 "设备检修", in at 10:00
  "设备检修"; a synthetic voucher says 09:30 and 10:00 are one transfer.
  Naming that pair counts 2 笔 200.00 with the 09:30 payment folded with the
  10:00 receipt, never the 09:00 purchase.
* Review 7, large group: 33 rows out at 10:00 and 32 in at 10:10, 65 members
  over the 64-member limit. The ordinary graph lists the group (marked
  oversize), the whole-group request stays bounded, and pairs can be named.
"""
import json
import os
import re
from pathlib import Path
import subprocess

import pytest

from test_cross_source_support import register
from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted
from test_ledger_mirror_pairs import listing
from test_mirror_free_text_orders import book
from test_mirror_pending_groups import decide

ROOT = Path(__file__).resolve().parents[1]
A, B = "SYN-A-0001", "SYN-B-0002"
SCOPE = {"参考号机构": "合成清算机构", "参考号渠道": "合成清算系统", "参考号业务域": "合成全局支付订单"}


def tracked(client, cid):
    ids = [item["id"] for item in client.get(f"/api/v1/cases/{cid}/flows",
                                              params={"granularity": "observations", "page_size": 200}).json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    return client.get("/api/graph", params={"case_id": cid}).json()


def name_pair(client, cid, group, payer, payee, verdict, revision=None):
    revision = revision or client.get("/api/graph", params={"case_id": cid}).json()["analysis_revision"]
    return client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": [str(payer), str(payee)], "verdict": verdict,
        "analysis_revision": revision, "scope": "pair"})


def pairs(client, cid, group, **params):
    response = client.get(f"/api/v1/cases/{cid}/mirror-groups/{group['group_key']}/pairs", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def edge_of(graph):
    edge, = graph["edges"]
    return edge["cnt"], edge["total"]


def all_conflicting(client, make_case):
    cid = make_case("Synthetic review 6 conflicting references")
    row = lambda own, serial, clock, reference: transaction(own, **SCOPE, **{
        "跨账簿事件参考号": reference, "交易流水号": serial, "交易时间": f"2026-01-01 {clock}"})
    accepted(client, cid, [
        ("payer-ledger.csv", csv_rows([row("SYN-A", "SYN-P1", "09:00:00", "Y-001"), row("SYN-A", "SYN-P2", "09:30:00", "Y-002")])),
        ("payee-ledger.csv", csv_rows([row("SYN-B", "SYN-Q1", "10:00:00", "Y-003")]))], scope_bank=None)
    return cid, tracked(client, cid)


def test_review_6_a_group_without_suggested_pairs_still_marks_its_edge(client, make_case):
    cid, graph = all_conflicting(client, make_case)
    assert edge_of(graph) == (3, "300.00")
    group, = graph["mirror_pending"]
    assert group["score_same"] == 15 and group["facts"]["pairs"] == [] and group["oversize"] is False
    # The page's own dot code, on this very response.
    result = subprocess.run(["node", "--test", "--test-name-pattern=open PR review 6", str(ROOT / "tests/mirror_judgment_harness.mjs")],
                            cwd=ROOT, capture_output=True, text=True, timeout=90,
                            env={**os.environ, "FT_REVIEW6_GRAPH": json.dumps(graph)})
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"^ok \d+ - open PR review 6:", result.stdout, re.M), result.stdout
    # The modal offers the pairs with their rows, none suggested.
    page = pairs(client, cid, group)
    assert page["total"] == 2 and [item["suggested"] for item in page["items"]] == [False, False]
    assert all(item["reference_conflict"] for item in page["items"])
    # The second page still identifies physical rows within each member,
    # even though the archive has one shared record-number sequence.
    [second] = pairs(client, cid, group, offset=1, limit=1)["items"]
    assert second == page["items"][1]
    assert (second["payer"]["source_file"], second["payer"]["source_row"]) == ("payer-ledger.csv", 3)
    assert (second["payee"]["source_file"], second["payee"]["source_row"]) == ("payee-ledger.csv", 2)
    # The user may name a pair a voucher supports, as in a one-to-one group.
    by_time = {item["trade_time"][-8:]: item["id"] for item in listing(client, cid)["items"]}
    assert name_pair(client, cid, group, by_time["09:30:00"], by_time["10:00:00"], "same").status_code == 200
    judged = client.get("/api/graph", params={"case_id": cid}).json()
    assert edge_of(judged) == (2, "200.00") and judged["mirror_pending"] == []


def test_review_6_the_whole_group_can_still_be_answered_separate(client, make_case):
    cid, graph = all_conflicting(client, make_case)
    group, = graph["mirror_pending"]
    assert decide(client, cid, group, "separate", graph["analysis_revision"]).status_code == 200
    judged = client.get("/api/graph", params={"case_id": cid}).json()
    assert edge_of(judged) == (3, "300.00") and judged["mirror_pending"] == []


def voucher_case(client, make_case):
    cid = make_case("Synthetic review 7 named pair")
    register(client, cid, book("payer.csv", A, B, "借", [("2026-01-02 09:00:00", "100.00", "900.00", "采购物料"),
                                                          ("2026-01-02 09:30:00", "100.00", "800.00", "设备检修")]))
    # Five days on: past the three-day rule (F35), so the user names the pair.
    register(client, cid, book("payee.csv", B, A, "贷", [("2026-01-07 10:00:00", "100.00", "600.00", "设备检修")]))
    graph = tracked(client, cid)
    by_summary = {}
    for item in listing(client, cid)["items"]:
        by_summary[(item["summary"], item["trade_time"][-8:])] = item["id"]
    return cid, graph, by_summary


def test_the_pair_left_after_naming_another_one_apart_still_waits(client, make_case):
    """voucher_case with the receipt the next day and both ledgers covering 25 December to 10 January
    (review of b57bdd9, medium 3): the user says 采购物料 and the receipt are two payments. 设备检修 and the
    receipt are then each other's only candidate within 3 days, but only because of that answer: they wait,
    with a dot. On b57bdd9 the three-day rule folded them."""
    cid = make_case("Synthetic review 7 named apart then near")
    register(client, cid, book("payer.csv", A, B, "借", [("2025-12-25 09:00:00", "1.00", "999.00", "手续费"),
                                                          ("2026-01-02 09:00:00", "100.00", "899.00", "采购物料"),
                                                          ("2026-01-02 09:30:00", "100.00", "799.00", "设备检修"),
                                                          ("2026-01-10 09:00:00", "2.00", "797.00", "手续费")]))
    register(client, cid, book("payee.csv", B, A, "贷", [("2025-12-25 09:00:00", "3.00", "503.00", "利息"),
                                                          ("2026-01-03 10:00:00", "100.00", "603.00", "设备检修"),
                                                          ("2026-01-10 09:00:00", "4.00", "607.00", "利息")]))
    graph = tracked(client, cid)
    [group] = graph["mirror_pending"]
    items = listing(client, cid)["items"]
    payee = next(item["id"] for item in items if item["summary"] == "设备检修" and item["self_account"] == B)
    payer = next(item["id"] for item in items if item["summary"] == "采购物料")
    assert name_pair(client, cid, group, payer, payee, "separate").status_code == 200
    after = client.get("/api/graph", params={"case_id": cid}).json()
    assert [item["mirror_role"] for item in listing(client, cid)["items"] if item["amount"] == "100.00"] == [None, None, None]
    assert len(after["mirror_pending"]) == 1


def test_review_7_the_user_names_the_pair_the_voucher_supports(client, make_case):
    cid, graph, rows = voucher_case(client, make_case)
    purchase, repair_out, repair_in = rows[("采购物料", "09:00:00")], rows[("设备检修", "09:30:00")], rows[("设备检修", "10:00:00")]
    assert edge_of(graph) == (3, "300.00")
    group, = graph["mirror_pending"]
    # The suggestion pairs by time: 09:00 with 10:00. The page shows both
    # candidate pairs with their rows, the suggestion first.
    page = pairs(client, cid, group)
    assert page["total"] == 2 and page["analysis_revision"] == graph["analysis_revision"]
    listed = [(item["payer"]["id"], item["payee"]["id"], item["suggested"]) for item in page["items"]]
    assert listed == [(purchase, repair_in, True), (repair_out, repair_in, False)]
    assert [(item["payer"]["trade_time"], item["payer"]["amount"], item["payer"]["summary"]) for item in page["items"]] == [
        ("2026-01-02 09:00:00", "100.00", "采购物料"), ("2026-01-02 09:30:00", "100.00", "设备检修")]
    assert page["items"][0]["payee"] == {"id": repair_in, "trade_time": "2026-01-07 10:00:00", "amount": "100.00",
                                         "currency": "CNY", "summary": "设备检修", "trade_no": "SYN-B-0002-LOCAL-0001",
                                         "balance": "600.00", "source_file": "payee.csv", "source_sheet": None, "source_row": 2}
    # Anchored at the 09:30 row, its pair comes first.
    assert pairs(client, cid, group, anchor=repair_out)["items"][0]["payer"]["id"] == repair_out
    assert name_pair(client, cid, group, repair_out, repair_in, "same", graph["analysis_revision"]).status_code == 200
    judged = client.get("/api/graph", params={"case_id": cid}).json()
    assert edge_of(judged) == (2, "200.00") and judged["mirror_pending"] == []
    roles = {item["id"]: item["mirror_role"] for item in listing(client, cid)["items"]}
    assert roles == {purchase: None, repair_out: "kept", repair_in: "folded"}


def test_review_7_a_named_pair_is_checked_against_case_revision_members_and_verdicts(client, make_case):
    cid, graph, rows = voucher_case(client, make_case)
    purchase, repair_out, repair_in = rows[("采购物料", "09:00:00")], rows[("设备检修", "09:30:00")], rows[("设备检修", "10:00:00")]
    group, = graph["mirror_pending"]
    revision = graph["analysis_revision"]
    other = make_case("Synthetic review 7 other case")
    assert name_pair(client, other, group, repair_out, repair_in, "same").status_code == 409  # another case
    assert name_pair(client, cid, group, repair_out, repair_in, "same", "0" * 32).status_code == 409  # stale revision
    refused(name_pair(client, cid, group, purchase, repair_out, "same", revision), 409, "mirror_pair_sides")  # two payers
    assert name_pair(client, cid, group, repair_out, "999999", "same", revision).status_code == 409  # not a member
    assert name_pair(client, cid, {"group_key": "f" * 32}, repair_out, repair_in, "same", revision).status_code == 409
    three = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": "same",
        "analysis_revision": revision, "scope": "pair"})
    refused(three, 422, "mirror_pair_sides")  # a pair names exactly two records
    # Told apart, the pair stays told apart: saying so again is refused.
    assert name_pair(client, cid, group, purchase, repair_in, "separate", revision).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    group, = graph["mirror_pending"]
    page = pairs(client, cid, group)
    assert {(item["payer"]["id"], item["judged"], item["suggested"]) for item in page["items"]} == {
        (purchase, "separate", False), (repair_out, None, True)}
    refused(name_pair(client, cid, group, purchase, repair_in, "separate", graph["analysis_revision"]), 409,
            "mirror_pair_already_judged")
    assert edge_of(graph) == (3, "300.00")


def refused(response, status, code):
    """v1 passes the reason of a refused pair through, so the modal can show it."""
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert error["code"] == code and error["message"] not in {"请求失败，请检查输入后重试", "请求参数无效，请检查案件、页码和必填字段"}


def test_review_7_a_named_pair_must_be_adjacent(client, make_case):
    # Out 01-01 and 01-09, in 01-05 and 01-13, each 4 days from the next (past the three-day rule, within
    # the 10-day window, F35): one chained group, but 01-01 and 01-13 are 12 days apart.
    cid = make_case("Synthetic review 7 distant pair")
    register(client, cid, book("payer.csv", A, B, "借", [("2026-01-01 10:00:00", "100.00", "900.00", "转账"),
                                                          ("2026-01-09 08:00:00", "100.00", "800.00", "转账")]))
    register(client, cid, book("payee.csv", B, A, "贷", [("2026-01-05 09:00:00", "100.00", "600.00", "转账"),
                                                          ("2026-01-13 07:00:00", "100.00", "700.00", "转账")]))
    graph = tracked(client, cid)
    group, = graph["mirror_pending"]
    by_time = {item["trade_time"][:16]: item["id"] for item in listing(client, cid)["items"]}
    assert pairs(client, cid, group)["total"] == 3
    refused(name_pair(client, cid, group, by_time["2026-01-01 10:00"], by_time["2026-01-13 07:00"], "same",
                      graph["analysis_revision"]), 409, "mirror_pair_not_adjacent")


def test_review_7_a_group_over_the_limit_is_listed_and_answered_pair_by_pair(client, make_case):
    cid = make_case("Synthetic review 7 large group")
    register(client, cid, book("payer.csv", A, B, "借", [("2026-01-02 10:00:00", "100.00", f"{9900 - 100 * n}.00", "转账")
                                                          for n in range(33)]))
    register(client, cid, book("payee.csv", B, A, "贷", [("2026-01-02 10:10:00", "100.00", f"{100 + 100 * n}.00", "转账")
                                                          for n in range(32)]))
    graph = tracked(client, cid)
    assert edge_of(graph) == (65, "6500.00")
    group, = graph["mirror_pending"]
    assert group["oversize"] is True and len(group["member_ids"]) == 65
    # The whole-group request keeps its member limit.
    # The whole-group request is refused before its member list is read
    # against the per-request limit, pointing to scope "pair".
    refuses_whole_same(decide(client, cid, group, "separate", graph["analysis_revision"]))
    refuses_whole_same(decide(client, cid, group, "same", graph["analysis_revision"]))
    page = pairs(client, cid, group, limit=20)
    assert (page["total"], len(page["items"]), page["limit"]) == (33 * 32, 20, 20)
    assert sum(item["suggested"] for item in pairs(client, cid, group, limit=64)["items"]) == 32
    assert pairs(client, cid, group, offset=1050, limit=64)["items"].__len__() == 6
    first = page["items"][0]
    assert name_pair(client, cid, group, first["payer"]["id"], first["payee"]["id"], "same",
                     graph["analysis_revision"]).status_code == 200
    judged = client.get("/api/graph", params={"case_id": cid}).json()
    assert edge_of(judged) == (64, "6400.00")
    rest, = judged["mirror_pending"]
    assert rest["oversize"] is False and len(rest["member_ids"]) == 63


def refuses_whole_same(response):
    """A whole-group "same" the suggested pairs cannot state: 409, pointing to scope "pair"."""
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "mirror_pair_scope_required"
    assert "逐对认定" in error["message"] and 'scope: "pair"' in error["message"]


def test_review_7_an_uneven_group_is_never_answered_same_as_a_whole(client, make_case):
    # The interface offers no whole-group "same" here; an embedding host
    # calling v1 directly cannot do it either: the API would pick the 09:00
    # purchase as the counterpart.
    cid, graph, rows = voucher_case(client, make_case)
    group, = graph["mirror_pending"]
    refuses_whole_same(decide(client, cid, group, "same", graph["analysis_revision"]))
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert edge_of(graph) == (3, "300.00") and len(graph["mirror_pending"]) == 1
    assert decide(client, cid, group, "separate", graph["analysis_revision"]).status_code == 200


def test_review_6_a_group_without_suggested_pairs_points_to_naming_a_pair(client, make_case):
    cid, graph = all_conflicting(client, make_case)
    group, = graph["mirror_pending"]
    refuses_whole_same(decide(client, cid, group, "same", graph["analysis_revision"]))


def test_review_7_an_oversized_group_refuses_a_whole_answer_with_the_pair_hint(client, make_case):
    from app import mirror_pairs
    from app.services.cases import ServiceError
    cid = make_case("Synthetic review 7 large group whole answer")
    register(client, cid, book("payer.csv", A, B, "借", [("2026-01-02 10:00:00", "100.00", f"{9900 - 100 * n}.00", "转账")
                                                          for n in range(33)]))
    register(client, cid, book("payee.csv", B, A, "贷", [("2026-01-02 10:10:00", "100.00", f"{100 + 100 * n}.00", "转账")
                                                          for n in range(32)]))
    graph = tracked(client, cid)
    group, = graph["mirror_pending"]
    for verdict in ("same", "separate"):
        # Past the v1 member limit, so only a direct call reaches the check.
        with pytest.raises(ServiceError) as refused:
            mirror_pairs.decide(cid, group["group_key"], group["member_ids"], verdict, graph["analysis_revision"])
        assert refused.value.status == 409 and refused.value.code == "mirror_pair_scope_required"
        assert 'scope: "pair"' in refused.value.message
    assert edge_of(client.get("/api/graph", params={"case_id": cid}).json()) == (65, "6500.00")


def large_group(client, make_case, name):
    cid = make_case(name)
    register(client, cid, book("payer.csv", A, B, "借", [("2026-01-02 10:00:00", "100.00", f"{9900 - 100 * n}.00", "转账")
                                                          for n in range(33)]))
    register(client, cid, book("payee.csv", B, A, "贷", [("2026-01-02 10:10:00", "100.00", f"{100 + 100 * n}.00", "转账")
                                                          for n in range(32)]))
    graph = tracked(client, cid)
    group, = graph["mirror_pending"]
    return cid, graph, group


def test_a_long_whole_group_request_is_validated_like_any_other(client, make_case):
    # Over the 64-member limit, a request still fails for what is wrong with
    # it; only a real oversized group is told to name pairs.
    cid, graph, group = large_group(client, make_case, "Synthetic review 7 long request")
    body = {"group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": "same",
            "analysis_revision": graph["analysis_revision"]}
    post = lambda case, payload: client.post(f"/api/v1/cases/{case}/mirror-decisions", json=payload)
    for broken in ({**body, "unexpected": 1}, {**body, "verdict": "maybe"}, {**body, "group_key": "G"},
                   {key: value for key, value in body.items() if key != "analysis_revision"},
                   {**body, "member_ids": [*body["member_ids"][:-1], "x"]}):
        assert post(cid, broken).status_code == 422, broken
    assert post(999999, body).status_code == 404
    refused(post(cid, {**body, "group_key": "f" * 32}), 409, "mirror_group_changed")
    refused(post(cid, {**body, "analysis_revision": "0" * 32}), 409, "analysis_revision_stale")
    refused(post(cid, body), 409, "mirror_pair_scope_required")


def test_a_stale_or_changed_request_names_its_reason(client, make_case):
    cid, graph, rows = voucher_case(client, make_case)
    group, = graph["mirror_pending"]
    repair_out, repair_in = rows[("设备检修", "09:30:00")], rows[("设备检修", "10:00:00")]
    refused(name_pair(client, cid, group, repair_out, repair_in, "same", "0" * 32), 409, "analysis_revision_stale")
    refused(name_pair(client, cid, group, repair_out, "999999", "same", graph["analysis_revision"]), 409, "mirror_group_changed")
    refused(decide(client, cid, {**group, "member_ids": group["member_ids"][:2]}, "separate", graph["analysis_revision"]),
            409, "mirror_group_changed")


def test_a_page_of_a_group_that_changed_names_the_reason(client, make_case):
    cid, _, _ = voucher_case(client, make_case)
    refused(client.get(f"/api/v1/cases/{cid}/mirror-groups/{'f' * 32}/pairs"), 409, "mirror_group_changed")


def test_whole_separate_can_be_corrected_one_pair_at_a_time_after_reopening(client, make_case):
    cid, graph, rows = voucher_case(client, make_case)
    [group] = graph["mirror_pending"]
    assert decide(client, cid, group, "separate", graph["analysis_revision"]).status_code == 200
    repair, receipt = rows["设备检修", "09:30:00"], rows["设备检修", "10:00:00"]
    ctx = client.get(f"/api/context/{repair}", params={"case_id": cid, "review": "true", "canvas_id": 0}).json()
    [current] = [item for item in ctx["mirror_groups"] if item["group_key"] == group["group_key"]]
    assert current["verdict"] == "separate"
    page = current["pair_page"]
    assert page["total"] == 2
    assert {item["judged"] for item in page["items"]} == {"separate"}
    assert page["items"][0]["payer"]["id"] == repair
    assert name_pair(client, cid, current, repair, receipt, "same", graph["analysis_revision"]).status_code == 409
    assert name_pair(client, cid, current, repair, receipt, "same", ctx["analysis_revision"]).status_code == 200
    assert edge_of(client.get("/api/graph", params={"case_id": cid}).json()) == (2, "200.00")
    peers = {r["id"]: r["mirror_peer_id"] for r in listing(client, cid)["items"]}
    assert peers[receipt] == repair and peers[repair] == receipt
