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
from package_formats import layered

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
    # Format 9: the ledgers' number cells travel too (same-side data,
    # registered for every table since review item 9), beside format 8's
    # same-pair tables over the same base format.
    assert layered(meta) == 9 and meta["base_format"] in range(2, 8)
    assert {"mirror_decisions.parquet", "mirror_decision_members.parquet", "source_number_cells.parquet"} <= names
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


# A "same" verdict joined two records on one payer/payee key through account
# evidence (a bank's account list tying each own account to its card). With
# that evidence withdrawn the answer still says whose the two cards are
# (mirror_cards), so the verdict stands on one relation, alone and in a
# package, and the evidence changes nothing when it returns. Synthetic only.
def account_joined_case(client, make_case):
    from test_folder_evidence import account, table, transaction as feedback
    cid = make_case("Synthetic verdict across account evidence")
    out = feedback(**{"交易账号": "SYN-A", "交易卡号": "SYN-CA", "交易对手账卡号": "SYN-CB", "对手开户银行": "Synthetic bank B",
                      "交易金额": "100.00", "交易时间": "2026-01-01 10:00:00"})
    into = feedback(**{"交易账号": "SYN-B", "交易卡号": "SYN-CB", "交易对手账卡号": "SYN-CA", "对手开户银行": "Synthetic bank A",
                       "收付标志": "入", "交易流水号": "SYN-T2", "交易金额": "100.00", "交易时间": "2026-01-06 10:10:00"})
    # Five days on: past the three-day rule (F35), so the pair waits for the user.
    manifest = ("manifest.csv", table("task", [{"请求单号": "SYN-REQUEST", "银行名称": "Synthetic bank A"},
                                               {"请求单号": "SYN-REQUEST", "银行名称": "Synthetic bank B"}]))
    accepted(client, cid, [("SYN-REQUEST/Synthetic bank A交易明细信息.csv", table("transaction", [out])),
                           ("SYN-REQUEST/Synthetic bank B交易明细信息.csv", table("transaction", [into])), manifest], scope_bank=None)
    ids = [row["id"] for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    accounts = [("accounts.csv", table("account", [account(card="SYN-CA", bank="Synthetic bank A"),
                                                   account(number="SYN-B", card="SYN-CB", bank="Synthetic bank B")]))]
    _, result = accepted(client, cid, accounts, scope_bank=None)
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    assert [(edge["cnt"], edge["total"]) for edge in graph["edges"]] == [(2, "200.00")]
    [group] = graph["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert relations(client, cid) == ([(1, "100.00")], 0)
    return cid, result["batch_id"], accounts


def relations(client, cid):
    response = client.get("/api/graph", params={"case_id": cid})
    assert response.status_code == 200, response.text
    graph = response.json()
    return sorted((edge["cnt"], edge["total"]) for edge in graph["edges"]), len(graph["mirror_pending"])


def stated_cards(cid):
    """What the user's answer says of the two cards, each for the one record it was given about (mirror_cards)."""
    from app import db
    return sorted(row["basis"] for row in db.q_raw("select basis from mirror_card_ends where case_id=?", [cid]))


CARDS_BY_ANSWER = [f"按用户认定同一笔，SYN-C{end} 认定为账号 SYN-{end}（认定）" for end in "AB"]


def test_a_same_verdict_stands_when_the_register_of_its_cards_is_withdrawn(client, make_case):
    """The answer that two records are one transfer also says whose the two cards are: without the register the transfer
    still stands on one relation and counts once (formerly two relations and twice 100.00)."""
    from app import mirror_pairs
    cid, batch, accounts = account_joined_case(client, make_case)
    withdraw(client, cid, batch)
    assert relations(client, cid) == ([(1, "100.00")], 0)
    assert stated_cards(cid) == CARDS_BY_ANSWER
    assert len(mirror_pairs.valid_decision_ids(cid)) == 1  # still standing
    accepted(client, cid, accounts, scope_bank=None)
    assert relations(client, cid) == ([(1, "100.00")], 0)


def test_a_package_exported_without_the_register_carries_the_verdict(client, make_case):
    cid, batch, accounts = account_joined_case(client, make_case)
    withdraw(client, cid, batch)
    content, restored = export_import(client, cid)
    meta, names = package_meta(content)
    assert layered(meta) == 8 and "mirror_decisions.parquet" in names
    assert relations(client, restored) == ([(1, "100.00")], 0)
    assert stated_cards(restored) == CARDS_BY_ANSWER
    accepted(client, restored, accounts, scope_bank=None)
    assert relations(client, restored) == ([(1, "100.00")], 0)


def test_a_previous_policy_database_with_a_verdict_and_no_register_upgrades(client, database, make_case):
    from app import mirror_pairs
    cid, batch, _ = account_joined_case(client, make_case)
    withdraw(client, cid, batch)
    database.x("update mirror_state set policy='ledger-mirror-pairs-v6' where case_id=?", [cid])
    mirror_pairs.ensure()
    assert database.q_raw("select policy from mirror_state where case_id=?", [cid])[0]["policy"] == mirror_pairs.POLICY
    assert relations(client, cid) == ([(1, "100.00")], 0)
    assert stated_cards(cid) == CARDS_BY_ANSWER
