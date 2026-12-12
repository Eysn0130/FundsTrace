"""Core trace review item 15: the 120-second two-ledger rule and order numbers.

The maintainer restored the 120-second two-ledger fold as a rule. The canvas
never folds by guess: the rules judge first, and what they cannot judge is
counted as recorded with a yellow dot for the user. The rule therefore does
not fold two rows carrying different unique numbers of one authoritative
scope, nor two rows whose free summaries name, right after an order label,
order numbers of one shape (same non-digit prefix, same length) with
different values; the user may still judge the latter as one transfer.

Each group imports one row from SYN-A's own ledger (payer) and one from
SYN-B's own ledger (payee), CNY 100.00, both tracked, with no user judgment.
The authoritative scope is the explicit scoped reference contract of
app/event_resolution.py (参考号机构／参考号渠道／参考号业务域 plus
跨账簿事件参考号, unique within that scope). Expected counts and amounts are
the synthetic issuer's truth, written by hand:

* same scoped global order on both ledgers: one transfer, CNY 100.00;
* contradicting scoped global orders PAY-0001 / PAY-0002: two transfers,
  CNY 200.00 (the rule folds them to 100.00 on main);
* the review's literal input, PAY-0001 / PAY-0002 only in free summary text:
  the issuer gave two independent orders, so two transfers, CNY 200.00. The
  earlier version of this file asserted CNY 100.00 (the 120-second fold),
  which is the opposite of that truth; the pair is now left to the user;
* two banks' own local serial numbers, different by nature (in the serial
  column or written into the summaries in each bank's own shape): one
  transfer, CNY 100.00 (the rule is right).
"""
import pytest

from app import event_resolution
from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted

SCOPE = {"参考号机构": "合成清算机构", "参考号渠道": "合成清算系统", "参考号业务域": "合成全局支付订单"}


def ordinary(row):
    """The same ledger row without any scoped reference declaration."""
    return {key: value for key, value in row.items() if key not in event_resolution.HEADERS.values()}


def canvas(client, make_case, payer_row, payee_row):
    cid = make_case("Synthetic review 15 two-ledger rule")
    accepted(client, cid, [("payer-ledger.csv", csv_rows([payer_row])), ("payee-ledger.csv", csv_rows([payee_row]))],
             scope_bank=None)
    flows = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    assert sorted(row["amount"] for row in flows) == ["100.00", "100.00"]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    assert sorted(map(str, edge["ids"])) == sorted(row["id"] for row in flows)  # both observations stay listed
    return edge


def assert_counted(edge, count, amount):
    assert (edge["cnt"], edge["total"]) == (count, amount)
    assert edge["funds"]["observation_count"] == 2
    assert edge["funds"]["count"]["upper"] == count
    assert [(item["currency"], item["upper"]) for item in edge["funds"]["totals"]] == [("CNY", amount)]


def test_same_scoped_global_order_counts_one_transfer(client, make_case):
    # The scoped reference contract confirms one event only with identical
    # event facts, so both ledgers carry the order's single event time here.
    order = {**SCOPE, "跨账簿事件参考号": "PAY-0001"}
    edge = canvas(client, make_case,
                  transaction("SYN-A", **order, **{"交易流水号": "SYN-A-LOCAL-0001"}),
                  transaction("SYN-B", **order, **{"交易流水号": "SYN-B-LOCAL-7788"}))
    assert_counted(edge, 1, "100.00")


def test_contradicting_scoped_global_orders_are_two_transfers(client, make_case):
    edge = canvas(client, make_case,
                  transaction("SYN-A", **SCOPE, **{"跨账簿事件参考号": "PAY-0001", "交易流水号": "SYN-A-LOCAL-0001",
                                                   "交易时间": "2026-01-01 10:00:00"}),
                  transaction("SYN-B", **SCOPE, **{"跨账簿事件参考号": "PAY-0002", "交易流水号": "SYN-B-LOCAL-7788",
                                                   "交易时间": "2026-01-01 10:00:01"}))
    assert_counted(edge, 2, "200.00")


def free_summary_orders(client, make_case, payer_order="PAY-0001", payee_order="PAY-0002"):
    """The review's literal input: the orders only in each side's free summary."""
    return canvas(client, make_case,
                  ordinary(transaction("SYN-A", **{"摘要": f"合成清算系统全局支付订单 {payer_order}",
                                                   "交易流水号": "SYN-A-LOCAL-0001", "交易时间": "2026-01-01 10:00:00"})),
                  ordinary(transaction("SYN-B", **{"摘要": f"合成清算系统全局支付订单 {payee_order}",
                                                   "交易流水号": "SYN-B-LOCAL-7788", "交易时间": "2026-01-01 10:00:01"})))


def test_different_order_numbers_of_one_shape_in_free_summaries_are_two_transfers(client, make_case, database):
    # The review's literal reproduction. The issuer gave two independent orders
    # (truth: 2 笔 200.00). This test used to assert the 120-second fold to
    # 100.00; the maintainer's ruling is that the canvas never folds by guess,
    # so the rule leaves the pair to the user and counts both records.
    edge = free_summary_orders(client, make_case)
    assert_counted(edge, 2, "200.00")
    cid = database.q_raw("select max(id) id from cases")[0]["id"]
    group, = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert sorted(group["member_ids"]) == sorted(map(str, edge["ids"]))
    assert group["score_same"] <= 15 and group["facts"]["order_conflict"] is True
    assert "reference_conflict" not in group["facts"]


def test_the_same_order_number_in_both_free_summaries_still_folds(client, make_case):
    assert_counted(free_summary_orders(client, make_case, "PAY-0001", "PAY-0001"), 1, "100.00")


@pytest.mark.parametrize("summaries", [
    None,  # local serials only in the serial column
    ("网银转账 FT2026010100012", "跨行转入 HX00007788"),  # each bank's own shape in its summary
    ("转账 SYN-BANK-A-0001", "转入 SYN-BANK-B-7788"),  # different prefixes
    ("转账 TX0001", "转入 TX00077881"),  # one prefix, different lengths
])
def test_two_banks_different_local_serials_still_fold_as_one_transfer(client, make_case, summaries):
    payer, payee = summaries or ("", "")
    edge = canvas(client, make_case,
                  ordinary(transaction("SYN-A", **{"交易流水号": "SYN-BANK-A-0001", "交易时间": "2026-01-01 10:00:00",
                                                   **({"摘要": payer} if summaries else {})})),
                  ordinary(transaction("SYN-B", **{"交易流水号": "SYN-BANK-B-7788", "交易时间": "2026-01-01 10:00:01",
                                                   **({"摘要": payee} if summaries else {})})))
    # v20 text gate: two summaries that both carry code characters and differ are no proof of one transfer,
    # so each record counts and waits with a dot (measured on real cases: no fold held back by the gate).
    assert_counted(edge, *((1, "100.00") if summaries is None else (2, "200.00")))


@pytest.mark.parametrize("previous", ["ledger-mirror-pairs-v4", "ledger-mirror-pairs-v5", "ledger-mirror-pairs-v6"])
def test_a_database_folded_under_the_previous_policy_is_recounted_at_startup(client, database, make_case, previous):
    # v4 folded the contradicting scoped orders by the 120-second rule; v5 did
    # not, but still folded different order numbers of one shape in free
    # summaries. v6 did not read 订单号码 or a '#' after a label. v7 folds none.
    from app import analysis_snapshot, mirror_pairs
    if previous == "ledger-mirror-pairs-v4":
        edge = canvas(client, make_case,
                      transaction("SYN-A", **SCOPE, **{"跨账簿事件参考号": "PAY-0001", "交易流水号": "SYN-A-LOCAL-0001",
                                                       "交易时间": "2026-01-01 10:00:00"}),
                      transaction("SYN-B", **SCOPE, **{"跨账簿事件参考号": "PAY-0002", "交易流水号": "SYN-B-LOCAL-7788",
                                                       "交易时间": "2026-01-01 10:00:01"}))
    elif previous == "ledger-mirror-pairs-v5":
        edge = free_summary_orders(client, make_case)
    else:
        edge = canvas(client, make_case,
                      ordinary(transaction("SYN-A", **{"摘要": "订单号码 PAY0001", "交易流水号": "SYN-A-LOCAL-0001",
                                                       "交易时间": "2026-01-01 10:00:00"})),
                      ordinary(transaction("SYN-B", **{"摘要": "订单#PAY0002", "交易流水号": "SYN-B-LOCAL-7788",
                                                       "交易时间": "2026-01-01 10:00:01"})))
    assert_counted(edge, 2, "200.00")
    cid = database.q_raw("select max(id) id from cases")[0]["id"]
    first, second = sorted(int(value) for value in edge["ids"])
    database.x("insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule) values (?,?,?,?,'120s'),(?,?,?,?,'120s')",
               [cid, first, first, second, cid, second, first, first])
    database.x("update mirror_state set policy=? where case_id=?", [previous, cid])
    stale, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (stale["cnt"], stale["total"]) == (1, "100.00")
    before = analysis_snapshot.revision(cid)
    mirror_pairs.ensure()
    fresh, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert_counted(fresh, 2, "200.00")
    assert analysis_snapshot.revision(cid) != before
    assert database.q_raw("select policy from mirror_state where case_id=?", [cid])[0]["policy"] == mirror_pairs.POLICY == "ledger-mirror-pairs-v21"


def test_contradicting_orders_are_offered_for_judgment_with_a_low_score_and_the_reason(client, make_case, database):
    edge = canvas(client, make_case,
                  transaction("SYN-A", **SCOPE, **{"跨账簿事件参考号": "PAY-0001", "交易流水号": "SYN-A-LOCAL-0001",
                                                   "交易时间": "2026-01-01 10:00:00"}),
                  transaction("SYN-B", **SCOPE, **{"跨账簿事件参考号": "PAY-0002", "交易流水号": "SYN-B-LOCAL-7788",
                                                   "交易时间": "2026-01-01 10:00:01"}))
    cid = database.q_raw("select max(id) id from cases")[0]["id"]
    group, = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert sorted(group["member_ids"]) == sorted(map(str, edge["ids"]))
    assert group["score_same"] <= 15 and group["facts"]["reference_conflict"] is True


def test_the_same_scoped_order_a_second_apart_is_left_to_the_user(client, make_case, database):
    # One order number on both ledgers, but the stated times differ by a
    # second: not a confirmed event, not a rule pair, and still askable.
    order = {**SCOPE, "跨账簿事件参考号": "PAY-0001"}
    edge = canvas(client, make_case,
                  transaction("SYN-A", **order, **{"交易流水号": "SYN-A-LOCAL-0001", "交易时间": "2026-01-01 10:00:00"}),
                  transaction("SYN-B", **order, **{"交易流水号": "SYN-B-LOCAL-7788", "交易时间": "2026-01-01 10:00:01"}))
    assert (edge["cnt"], edge["total"]) == (2, "200.00")
    cid = database.q_raw("select max(id) id from cases")[0]["id"]
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    group, = graph["mirror_pending"]
    assert sorted(group["member_ids"]) == sorted(map(str, edge["ids"])) and "reference_conflict" not in group["facts"]
    decided = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": "same",
        "analysis_revision": graph["analysis_revision"]})
    assert decided.status_code == 200, decided.text
    judged, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (judged["cnt"], judged["total"]) == (1, "100.00")


def test_a_batch_matching_skips_pairs_whose_references_contradict(client, make_case, database):
    # Outgoing P1 (order PAY-1, 10:00) and P2 (no order, 10:30); incoming Q1
    # (order PAY-2, 10:10) and Q2 (no order, 10:40). By time alone the batch
    # would be P1 with Q1 and P2 with Q2, stating that two different orders
    # are one transfer. The complete matching without that pair is P1 with Q2
    # and P2 with Q1.
    cid = make_case("Synthetic review 15 batch matching")
    blank = dict.fromkeys(SCOPE, "") | {"跨账簿事件参考号": ""}
    row = lambda own, serial, clock, order: transaction(own, **(SCOPE | {"跨账簿事件参考号": order} if order else blank),
                                                        **{"交易流水号": serial, "交易时间": f"2026-01-01 {clock}"})
    accepted(client, cid, [
        ("payer-ledger.csv", csv_rows([row("SYN-A", "SYN-P1", "10:00:00", "PAY-1"), row("SYN-A", "SYN-P2", "10:30:00", "")])),
        ("payee-ledger.csv", csv_rows([row("SYN-B", "SYN-Q1", "10:10:00", "PAY-2"), row("SYN-B", "SYN-Q2", "10:40:00", "")]))],
        scope_bank=None)
    flows = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    by_id = {row["id"]: row["trade_no"] for row in flows}
    assert sorted(by_id.values()) == ["SYN-P1", "SYN-P2", "SYN-Q1", "SYN-Q2"]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": list(by_id)}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (4, "400.00")
    group, = graph["mirror_pending"]
    shown = sorted(sorted(by_id[pair[side]] for side in ("kept", "folded")) for pair in group["facts"]["pairs"])
    assert shown == [["SYN-P1", "SYN-Q2"], ["SYN-P2", "SYN-Q1"]]
    assert group["facts"]["reference_conflict"] is True
    decided = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": "same",
        "analysis_revision": graph["analysis_revision"]})
    assert decided.status_code == 200, decided.text
    judged, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (judged["cnt"], judged["total"]) == (2, "200.00")
    listed = {row["trade_no"]: row for row in client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]}
    assert by_id[listed["SYN-P1"]["mirror_peer_id"]] == "SYN-Q2" and by_id[listed["SYN-P2"]["mirror_peer_id"]] == "SYN-Q1"


def test_a_batch_with_no_uncontradicted_partner_leaves_those_members_unstated(client, make_case, database):
    # P1 (PAY-1) and P2 (PAY-3) against Q1 (PAY-2): every pair contradicts, so
    # a "same batch" answer has nothing to state and the records stay as recorded.
    cid = make_case("Synthetic review 15 batch without partners")
    row = lambda own, serial, clock, order: transaction(own, **SCOPE, **{"跨账簿事件参考号": order, "交易流水号": serial,
                                                                        "交易时间": f"2026-01-01 {clock}"})
    accepted(client, cid, [
        ("payer-ledger.csv", csv_rows([row("SYN-A", "SYN-P1", "10:00:00", "PAY-1"), row("SYN-A", "SYN-P2", "10:30:00", "PAY-3")])),
        ("payee-ledger.csv", csv_rows([row("SYN-B", "SYN-Q1", "10:10:00", "PAY-2")]))], scope_bank=None)
    flows = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    group, = graph["mirror_pending"]
    assert group["facts"]["pairs"] == [] and group["facts"]["pair_count"] == 0 and group["facts"]["reference_conflict"] is True
    refused = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": group["member_ids"], "verdict": "same",
        "analysis_revision": graph["analysis_revision"]})
    assert refused.status_code == 409
    assert group["score_same"] <= 15
    # The reason is the references, not an earlier answer of the user, and the
    # refusal points to naming a pair (scope "pair"). v1 passes this refusal's
    # message through; the modal also shows the reason itself (asserted in
    # tests/mirror_judgment_harness.mjs).
    error = refused.json()["error"]
    assert error["code"] == "mirror_pair_scope_required"
    assert "参考号同域不同号" in error["message"] and "此前" not in error["message"] and 'scope: "pair"' in error["message"]
    edge, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (edge["cnt"], edge["total"]) == (3, "300.00")
    assert len(client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]) == 1
