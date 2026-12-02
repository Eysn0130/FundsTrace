"""Core trace review item 15: the 120-second two-ledger rule and order numbers.

The maintainer restored the 120-second two-ledger fold as a rule. It misjudges
only when the two rows carry unique numbers of the same authoritative scope and
those numbers contradict each other. Free summary text whose numbering
namespace cannot be established is not such evidence.

Each group imports one row from SYN-A's own ledger (payer) and one from
SYN-B's own ledger (payee), CNY 100.00, both tracked, with no user judgment.
The authoritative scope is the explicit scoped reference contract of
app/event_resolution.py (参考号机构／参考号渠道／参考号业务域 plus
跨账簿事件参考号, unique within that scope). Expected counts and amounts are
the synthetic issuer's truth, written by hand:

* same scoped global order on both ledgers: one transfer, CNY 100.00;
* contradicting scoped global orders PAY-0001 / PAY-0002: two transfers,
  CNY 200.00 (the rule folds them to 100.00 on main);
* the review's literal input, order numbers only in free summary text: the
  namespace is unknown, so the 120-second fold (CNY 100.00) is the rule;
* two banks' own local serial numbers, different by nature: one transfer,
  CNY 100.00 (the rule is right).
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


def test_order_numbers_only_in_free_summary_follow_the_120_second_rule(client, make_case):
    # The review's literal reproduction. Without a declared numbering scope the
    # fold stands; this guards the maintainer's ruling against over-fitting.
    edge = canvas(client, make_case,
                  ordinary(transaction("SYN-A", **{"摘要": "合成清算系统全局支付订单 PAY-0001",
                                                   "交易流水号": "SYN-A-LOCAL-0001", "交易时间": "2026-01-01 10:00:00"})),
                  ordinary(transaction("SYN-B", **{"摘要": "合成清算系统全局支付订单 PAY-0002",
                                                   "交易流水号": "SYN-B-LOCAL-7788", "交易时间": "2026-01-01 10:00:01"})))
    assert_counted(edge, 1, "100.00")


def test_two_banks_different_local_serials_still_fold_as_one_transfer(client, make_case):
    edge = canvas(client, make_case,
                  ordinary(transaction("SYN-A", **{"交易流水号": "SYN-BANK-A-0001", "交易时间": "2026-01-01 10:00:00"})),
                  ordinary(transaction("SYN-B", **{"交易流水号": "SYN-BANK-B-7788", "交易时间": "2026-01-01 10:00:01"})))
    assert_counted(edge, 1, "100.00")


def test_a_database_folded_under_the_previous_policy_is_recounted_at_startup(client, database, make_case):
    # v4 folded the contradicting orders by the 120-second rule; v5 does not.
    from app import analysis_snapshot, mirror_pairs
    edge = canvas(client, make_case,
                  transaction("SYN-A", **SCOPE, **{"跨账簿事件参考号": "PAY-0001", "交易流水号": "SYN-A-LOCAL-0001",
                                                   "交易时间": "2026-01-01 10:00:00"}),
                  transaction("SYN-B", **SCOPE, **{"跨账簿事件参考号": "PAY-0002", "交易流水号": "SYN-B-LOCAL-7788",
                                                   "交易时间": "2026-01-01 10:00:01"}))
    assert_counted(edge, 2, "200.00")
    cid = database.q_raw("select max(id) id from cases")[0]["id"]
    first, second = sorted(int(value) for value in edge["ids"])
    database.x("insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule) values (?,?,?,?,'120s'),(?,?,?,?,'120s')",
               [cid, first, first, second, cid, second, first, first])
    database.x("update mirror_state set policy='ledger-mirror-pairs-v4' where case_id=?", [cid])
    stale, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (stale["cnt"], stale["total"]) == (1, "100.00")
    before = analysis_snapshot.revision(cid)
    mirror_pairs.ensure()
    fresh, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert_counted(fresh, 2, "200.00")
    assert analysis_snapshot.revision(cid) != before
    assert database.q_raw("select policy from mirror_state where case_id=?", [cid])[0]["policy"] == "ledger-mirror-pairs-v5"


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
