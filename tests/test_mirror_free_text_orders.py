"""Order numbers written only in free summaries (core trace review 15, v6).

Two rows whose summaries carry order numbers of one shape (same non-digit
prefix with a letter, same length, with digits) and different values are two
orders by the issuer's own numbering: neither the 120-second rule nor the
same-day rule folds them. They count as recorded, carry the yellow dot and
are offered for judgment with the reason. Numbers of different shapes (each
bank's own local serial) never block a fold. All rows are synthetic.
"""
from test_cross_source_support import register
from test_ledger_mirror_pairs import listing
from test_mirror_pending_groups import decide

import itertools

import pytest

_names = itertools.count()
A, B = "SYN-A-0001", "SYN-B-0002"
HEAD = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额,摘要"


def book(name, own, counter, flag, rows):
    """One own ledger: rows of (time, amount, balance, summary)."""
    lines = [f"{stamp},{own},{counter},{flag},{amount},{balance},{summary}" for stamp, amount, balance, summary in rows]
    return name, (HEAD + "\n" + "\n".join(lines) + "\n").encode()


def case(client, make_case, payer_rows, payee_rows, *, payer=A, payee=B):
    cid = make_case(f"Synthetic free-text orders {next(_names)}")
    register(client, cid, book("payer.csv", payer, payee, "借", payer_rows))
    register(client, cid, book("payee.csv", payee, payer, "贷", payee_rows))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    return cid


def test_the_same_day_rule_does_not_fold_different_orders_of_one_shape(client, make_case):
    # Both ledgers span 01-01..01-05; the payer's row on the middle day has a
    # date only, which the same-day rule would fold with the payee's row.
    cid = case(client, make_case,
               [("2026-01-01", "1.00", "999.00", "期初"), ("2026-01-03", "100.00", "899.00", "支付订单 PAY-0001"),
                ("2026-01-05", "2.00", "897.00", "期末")],
               [("2026-01-01 08:00:00", "3.00", "503.00", "期初"), ("2026-01-03 15:00:00", "100.00", "603.00", "支付订单 PAY-0002"),
                ("2026-01-05 08:00:00", "4.00", "607.00", "期末")])
    rows = [item for item in listing(client, cid)["items"] if item["amount"] == "100.00"]
    assert [item["mirror_role"] for item in rows] == [None, None]
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    group, = graph["mirror_pending"]
    assert sorted(group["member_ids"], key=int) == sorted((str(item["id"]) for item in rows), key=int)
    assert group["facts"]["order_conflict"] is True and group["score_same"] <= 15
    edge, = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (6, "210.00")  # folded it would be 5 笔 110.00


def test_the_same_day_rule_still_folds_one_order_written_on_both_sides(client, make_case):
    cid = case(client, make_case,
               [("2026-01-01", "1.00", "999.00", "期初"), ("2026-01-03", "100.00", "899.00", "支付订单 PAY-0001"),
                ("2026-01-05", "2.00", "897.00", "期末")],
               [("2026-01-01 08:00:00", "3.00", "503.00", "期初"), ("2026-01-03 15:00:00", "100.00", "603.00", "订单PAY-0001已付"),
                ("2026-01-05 08:00:00", "4.00", "607.00", "期末")])
    rows = [item for item in listing(client, cid)["items"] if item["amount"] == "100.00"]
    assert sorted(item["mirror_role"] for item in rows) == ["folded", "kept"]


def test_endpoint_account_numbers_in_the_summaries_are_not_order_numbers(client, make_case):
    # Each side names the other's account, ACCT-1001 and ACCT-2002: one shape,
    # different values, but they are the two endpoints, not two orders.
    cid = case(client, make_case, [("2026-01-02 10:00:00", "100.00", "900.00", "转出至 ACCT-2002")],
               [("2026-01-02 10:00:30", "100.00", "600.00", "来自 acct-1001")], payer="ACCT-1001", payee="ACCT-2002")
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (1, "100.00") and graph["mirror_pending"] == []


def test_order_numbers_are_compared_after_width_and_case_folding(client, make_case):
    cid = case(client, make_case, [("2026-01-02 10:00:00", "100.00", "900.00", "订单 ＰＡＹ－０００１")],
               [("2026-01-02 10:00:30", "100.00", "600.00", "订单 pay-0001")])
    edge, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (edge["cnt"], edge["total"]) == (1, "100.00")
    cid = case(client, make_case, [("2026-01-02 10:00:00", "100.00", "900.00", "订单 ＰＡＹ－０００１")],
               [("2026-01-02 10:00:30", "100.00", "600.00", "订单 pay-0002")])
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "200.00") and graph["mirror_pending"][0]["facts"]["order_conflict"] is True


def test_bare_digits_dates_and_amounts_never_form_an_order_shape(client, make_case):
    cid = case(client, make_case, [("2026-01-02 10:00:00", "100.00", "900.00", "流水 6222000011112222 2026-01-02 100.00")],
               [("2026-01-02 10:00:30", "100.00", "600.00", "流水 9555000033334444 2026-01-02 100.00")])
    edge, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (edge["cnt"], edge["total"]) == (1, "100.00")


def test_the_user_may_still_judge_different_orders_as_one_transfer(client, make_case):
    cid = case(client, make_case, [("2026-01-02 10:00:00", "100.00", "900.00", "支付订单 PAY-0001")],
               [("2026-01-02 10:00:30", "100.00", "600.00", "支付订单 PAY-0002")])
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "200.00")
    group, = graph["mirror_pending"]
    assert len(group["facts"]["pairs"]) == 1  # one payer, one payee: the pair is shown, the answer is the user's
    assert decide(client, cid, group, "same").status_code == 200
    edge, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (edge["cnt"], edge["total"]) == (1, "100.00")


def test_a_batch_matching_skips_pairs_whose_summary_orders_differ(client, make_case):
    # Outgoing P1 (PAY-1001, 10:00) and P2 (no order, 10:30); incoming Q1
    # (PAY-1002, 10:10) and Q2 (no order, 10:40). By time alone the batch
    # would state P1 with Q1; the complete matching without that pair is P1
    # with Q2 and P2 with Q1.
    cid = case(client, make_case,
               [("2026-01-02 10:00:00", "100.00", "900.00", "P1 支付订单 PAY-1001"), ("2026-01-02 10:30:00", "100.00", "800.00", "P2")],
               [("2026-01-02 10:10:00", "100.00", "600.00", "Q1 支付订单 PAY-1002"), ("2026-01-02 10:40:00", "100.00", "700.00", "Q2")])
    by_id = {item["id"]: item["summary"].split()[0] for item in listing(client, cid)["items"]}
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (4, "400.00")
    group, = graph["mirror_pending"]
    shown = sorted(sorted(by_id[pair[side]] for side in ("kept", "folded")) for pair in group["facts"]["pairs"])
    assert shown == [["P1", "Q2"], ["P2", "Q1"]]
    assert group["facts"]["order_conflict"] is True
    assert decide(client, cid, group, "same").status_code == 200
    edge, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "200.00")


def test_a_batch_without_an_uncontradicted_pair_explains_why(client, make_case):
    cid = case(client, make_case,
               [("2026-01-02 10:00:00", "100.00", "900.00", "订单 PAY-1001"), ("2026-01-02 10:30:00", "100.00", "800.00", "订单 PAY-1003")],
               [("2026-01-02 10:10:00", "100.00", "600.00", "订单 PAY-1002")])
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    group, = graph["mirror_pending"]
    assert group["facts"]["pairs"] == [] and group["facts"]["order_conflict"] is True and group["score_same"] <= 15
    assert decide(client, cid, group, "same", graph["analysis_revision"]).status_code == 409
    from fastapi import HTTPException
    from app import mirror_pairs
    with pytest.raises(HTTPException) as raised:
        mirror_pairs.decide(cid, group["group_key"], group["member_ids"], "same", graph["analysis_revision"])
    assert raised.value.status_code == 409 and "摘要单号不同" in raised.value.detail
    edge, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (edge["cnt"], edge["total"]) == (3, "300.00")
