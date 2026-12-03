"""A user's same-pair verdict stands while its two records stand (open PR review 4).

SYN-A's own ledger pays SYN-B 100.00 at 10:00:00 and SYN-B's own ledger
receives it at 10:00:01, both declaring the scoped reference ORDER-01. The
stated facts differ by a second, so the reference confirms no event and the
user judges the two records one transfer: 1 笔 100.00. An unrelated ledger
of SYN-C later reuses ORDER-01 in the same scope for SYN-C -> SYN-D 1.00 at
18:00, never put on the canvas. The new reference conflict is shown on its
own (the case event summary), but it says nothing about whether the two
judged records are one transfer: the verdict keeps standing, in this case,
in a package exported during the conflict, and after the unrelated batch is
withdrawn. Expected counts are the synthetic issuer's truth, by hand.
"""
from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted
from test_mirror_pending_groups import decide, export_import, package_meta

ORDER = {"参考号机构": "合成清算机构", "参考号渠道": "合成清算系统", "参考号业务域": "合成全局支付订单",
         "跨账簿事件参考号": "ORDER-01"}


def edge_count(client, cid):
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [edge] = graph["edges"]
    return edge["cnt"], edge["total"], len(graph["mirror_pending"])


def judged_case(client, make_case):
    cid = make_case("Synthetic verdict with a reused reference")
    accepted(client, cid, [
        ("payer-ledger.csv", csv_rows([transaction("SYN-A", **ORDER, **{"交易流水号": "SYN-A-LOCAL-0001",
                                                                          "交易时间": "2026-01-01 10:00:00"})])),
        ("payee-ledger.csv", csv_rows([transaction("SYN-B", **ORDER, **{"交易流水号": "SYN-B-LOCAL-0002",
                                                                          "交易时间": "2026-01-01 10:00:01"})]))],
        scope_bank=None)
    ids = [row["id"] for row in client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]]
    assert len(ids) == 2
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    assert edge_count(client, cid) == (2, "200.00", 1)
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert edge_count(client, cid) == (1, "100.00", 0)
    _, result = accepted(client, cid, [("unrelated-ledger.csv", csv_rows([transaction(
        "SYN-C", **ORDER, **{"付款账号": "SYN-C", "收款账号": "SYN-D", "交易金额": "1.00", "本笔交易后账面余额": "9.00",
                             "交易流水号": "SYN-C-LOCAL-0003", "交易时间": "2026-01-01 18:00:00"})]))], scope_bank=None)
    return cid, result["batch_id"]


def withdraw(client, cid, batch_id):
    assert client.delete(f"/api/batches/{batch_id}", params={"case_id": cid}).status_code == 200


def reused(cid):
    from app import event_resolution
    return sorted(row["reason"] for row in event_resolution.members(cid))


def test_an_unrelated_reuse_of_the_reference_leaves_the_verdict_standing(client, make_case):
    cid, batch = judged_case(client, make_case)
    # The new conflict is reported on its own...
    assert reused(cid) == ["reference_reused"] * 3
    # ...and the verdict on the two present records still counts them once.
    assert edge_count(client, cid) == (1, "100.00", 0)
    withdraw(client, cid, batch)
    assert reused(cid) == ["conflicting_event_facts"] * 2
    assert edge_count(client, cid) == (1, "100.00", 0)


def test_a_package_exported_during_the_conflict_carries_the_verdict(client, make_case):
    cid, batch = judged_case(client, make_case)
    content, restored = export_import(client, cid)
    meta, names = package_meta(content)
    assert meta["format"] == 8 and {"mirror_decisions.parquet", "mirror_decision_members.parquet"} <= names
    assert edge_count(client, restored) == (1, "100.00", 0)
    # The restored case withdraws the same unrelated batch: still one transfer,
    # and nothing is asked again.
    # The unrelated import is the later batch, with its single row.
    later = max(client.get("/api/batches", params={"case_id": restored}).json(), key=lambda row: row["id"])
    assert later["rows_imported"] == 1
    withdraw(client, restored, later["id"])
    assert edge_count(client, restored) == (1, "100.00", 0)
    assert reused(restored) == ["conflicting_event_facts"] * 2


def test_a_verdict_dropped_under_the_previous_policy_is_restored_at_startup(client, database, make_case):
    # ledger-mirror-pairs-v6 read a fact only while its records could enter a
    # pending group, so the reused reference dropped the verdict: 2 笔 200.00.
    from app import analysis_snapshot, mirror_pairs
    cid, _ = judged_case(client, make_case)
    database.x("delete from mirror_pairs where case_id=?", [cid])
    database.x("update mirror_state set policy='ledger-mirror-pairs-v6' where case_id=?", [cid])
    assert edge_count(client, cid) == (2, "200.00", 0)
    before = analysis_snapshot.revision(cid)
    mirror_pairs.ensure()
    assert edge_count(client, cid) == (1, "100.00", 0)
    assert analysis_snapshot.revision(cid) != before
