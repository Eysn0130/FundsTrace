"""Order numbers named in free summaries (core trace review 15, v6).

Only a number right after an order label (订单, 订单号, 支付订单, 商户订单,
交易订单, 平台订单, ORDER, ORDER NO, ORDERID, ORDER_ID ...) is an order
number: one with a letter before its first digit, or at least 8 bare digits.
When both summaries name one in the same shape (same non-digit prefix, same
length) and the values differ, neither the 120-second rule nor the same-day
rule folds the pair: it counts as recorded with a yellow dot, a score of at
most 15 and the reason, and the user may still answer "same". A bank's own
serial, voucher, teller, log or slip numbers never block. All rows are
synthetic.

v20 (proof redesign): a summary is no positive evidence and two summaries that both carry code characters
(digits or Latin letters) and differ in any character are no proof of one transfer (text gate): such pairs
wait with a dot. The order reading above still decides the reason and score shown for two orders.
"""
from mirror_order_evidence import bank_bookends
from test_cross_source_support import register
from test_ledger_mirror_pairs import listing
from test_mirror_pending_groups import decide, name_pairs, refused_whole_same

import itertools

import pytest

_names = itertools.count()
A, B = "SYN-A-0001", "SYN-B-0002"
HEAD = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额,摘要,交易流水号"


def book(name, own, counter, flag, rows):
    """One own ledger: rows of (time, amount, balance, summary[, serial])."""
    lines = []
    for number, (stamp, amount, balance, summary, *serial) in enumerate(rows, 1):
        lines.append(f"{stamp},{own},{counter},{flag},{amount},{balance},{summary},"
                     f"{serial[0] if serial else f'{own}-LOCAL-{number:04d}'}")
    return name, (HEAD + "\n" + "\n".join(lines) + "\n").encode()


def case(client, make_case, payer_rows, payee_rows, *, payer=A, payee=B):
    cid = make_case(f"Synthetic free-text orders {next(_names)}")
    register(client, cid, book("payer.csv", payer, payee, "借", payer_rows))
    register(client, cid, book("payee.csv", payee, payer, "贷", payee_rows))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    return cid


def one_pair(client, make_case, payer_summary, payee_summary, *, payer_serial=None, payee_serial=None):
    """One transfer seen from both own ledgers, 30 seconds apart: the 120-second rule applies."""
    cid = case(client, make_case, [("2026-01-02 10:00:00", "100.00", "900.00", payer_summary, *filter(None, [payer_serial]))],
               [("2026-01-02 10:00:30", "100.00", "600.00", payee_summary, *filter(None, [payee_serial]))])
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    return cid, graph, edge


def plain_bookends(client, cid, initial, final):
    """Surround the target rows with neighbouring balances on the two original ledgers."""
    for own, sign, before, after in zip((A, B), ("借", "贷"), initial, final, strict=True):
        register(client, cid, book(f"{own}-coverage.csv", own, "SYN-Z", sign, [
            ("2026-01-02 09:00:00", "1.00", f"{before}.00", "前笔"),
            ("2026-01-02 11:00:00", "1.00", f"{after}.00", "后笔")]))


def assert_excerpts(client, cid, graph, edge):
    assert (edge["cnt"], edge["total"]) == (2, "200.00")
    [group] = graph["mirror_pending"]
    items = listing(client, cid)["items"]
    assert len(items) == 2 and set(group["member_ids"]) == {item["id"] for item in items}
    assert all(item["mirror_peer_id"] is None for item in items)


def assert_closed(client, cid, prior):
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [edge] = graph["edges"]
    assert set(edge["ids"]) == set(prior["ids"])
    assert (edge["cnt"], edge["total"]) == (1, "100.00") and graph["mirror_pending"] == []


# Each pair of summaries is one transfer as both banks wrote it: the very same cell, or a side with no code.
STILL_ONE = [
    ("货款 支付订单 PAY-0001", "货款 支付订单 PAY-0001"),  # same note and shared declared serial
    ("订单 PAY-0001", "转账"),  # only one side names an order (documented limit)
]

# One transfer as two banks may write it, each with its own numbers: since v20 nothing proves the two
# coded notes one transfer, so the pair waits with a dot (measured on real cases: the gate held back none).
GATED = [
    ("转账 FT2601021000567", "转账 FT2601021000568"),
    ("网银转账 HX202601020001", "网银转账 HX202601020002"),
    ("跨行 TX0000123401", "跨行 TX0000123402"),
    ("IBPS20260102000001", "IBPS20260102000002"),
    ("凭证No.00012345", "凭证No.00012346"),
    ("柜员A0012", "柜员A0345"),
    ("B20260101", "B20260102"),
    ("流水号 FT2601021000567", "流水号:FT2601021000568"),
    ("交易单号 0000001234567890", "交易单号 0000001234567891"),
    ("凭证号 PZ00000001 日志号 RZ00000001 传票号 CP00000001", "凭证号 PZ00000002 日志号 RZ00000002 传票号 CP00000002"),
    ("订单 PAY-0001", "流水号 PAY-0002"),  # an order label on one side only
    ("订单 PAY-0001", "订单 PAY-00002"),  # different lengths: the rule cannot tell (documented limit)
    ("订单 京东0001", "订单 京东0002"),  # a Chinese prefix: the rule cannot tell (documented limit)
    ("订单 1234567", "订单 1234568"),  # bare numbers under 8 digits are no order numbers
    ("支付订单 20260101", "支付订单 20260102"),  # eight digits reading as a date are no order numbers
    ("订单号 19991231", "订单号 20000101"),
]

# Each pair names two different orders of one shape: the rule leaves it to the user.
TWO_ORDERS = [
    ("合成清算系统全局支付订单 PAY-0001", "合成清算系统全局支付订单 PAY-0002"),
    ("订单号 PAY0001", "订单号：PAY0002"),
    ("商户订单号:2026010222001400001234", "平台订单 2026010222001400001235"),
    ("ORDER NO.PAY-0001", "order_id pay-0002"),
    ("订单 ＰＡＹ－０００１", "订单 pay-0002"),
    ("订单号码 PAY0001", "订单号码：PAY0002"),  # 订单号码 is a label like 订单号
    ("订单#PAY0001", "订单 # PAY0002"),  # '#' may stand between label and number
    ("订单＃PAY0001", "订单号#PAY0002"),
    ("支付订单 202601011", "支付订单 202601012"),  # nine or more bare digits are still order numbers
    ("支付订单 20261301", "支付订单 20261302"),  # eight digits that are no date (month 13)
]


@pytest.mark.parametrize("payer_summary,payee_summary", STILL_ONE)
def test_one_transfer_still_folds(client, make_case, payer_summary, payee_summary):
    cid, graph, edge = one_pair(client, make_case, payer_summary, payee_summary,
                                payer_serial="SYN-W2-001", payee_serial="SYN-W2-001")
    assert_excerpts(client, cid, graph, edge)
    plain_bookends(client, cid, (1000, 500), (899, 601))
    assert_closed(client, cid, edge)


@pytest.mark.parametrize("payer_summary,payee_summary", GATED)
def test_two_coded_notes_that_differ_wait(client, make_case, payer_summary, payee_summary):
    _, graph, edge = one_pair(client, make_case, payer_summary, payee_summary)
    assert (edge["cnt"], edge["total"]) == (2, "200.00")
    group, = graph["mirror_pending"]
    assert sorted(group["member_ids"], key=int) == sorted(map(str, edge["ids"]), key=int)


@pytest.mark.parametrize("payer_summary,payee_summary", TWO_ORDERS)
def test_two_orders_count_as_recorded_with_the_reason(client, make_case, payer_summary, payee_summary):
    _, graph, edge = one_pair(client, make_case, payer_summary, payee_summary)
    assert (edge["cnt"], edge["total"]) == (2, "200.00")
    group, = graph["mirror_pending"]
    assert group["facts"]["order_conflict"] is True and group["score_same"] <= 15
    assert sorted(group["member_ids"], key=int) == sorted(map(str, edge["ids"]), key=int)


def test_a_number_equal_to_the_rows_own_serial_is_no_order_number(client, make_case):
    # No order conflict is read (the numbers are the rows' own serials), but the two coded notes differ:
    # since v20 the pair waits (text gate), without an order conflict.
    _, graph, edge = one_pair(client, make_case, "订单 TN00000001", "订单 TN00000002",
                              payer_serial="TN00000001", payee_serial="TN00000002")
    assert (edge["cnt"], edge["total"]) == (2, "200.00")
    group, = graph["mirror_pending"]
    assert not group["facts"].get("order_conflict")


@pytest.mark.parametrize("payer,payee,generated", [("AC-10-001", "AC-20-002", True), ("ACCT10000001", "ACCT20000002", False)],
                         ids=["short", "full"])
def test_endpoint_account_numbers_are_no_order_numbers_even_when_resolved(client, database, make_case, payer, payee, generated):
    # Each side names the other's account after an order label. The typed
    # import resolves two short numbers to entity IDs, a full number to itself;
    # the raw account numbers as written are recognised as accounts, not as two orders.
    from app import event_resolution
    from test_event_import import csv_rows, transaction
    from test_folder_evidence import accepted
    rows = [transaction(own, **{"付款账号": payer, "收款账号": payee, "交易流水号": "SYN-W2-001",
                                "本笔交易后账面余额": balance, "摘要": f"订单 {other}"})
            for own, other, balance in ((payer, payee, "900.00"), (payee, payer, "100.00"))]
    rows = [{key: value for key, value in row.items() if key not in event_resolution.HEADERS.values()} for row in rows]
    cid = make_case(f"Synthetic free-text orders typed endpoints {payer}")
    accepted(client, cid, [("synthetic-typed.csv", csv_rows(rows))], scope_bank=None)
    resolved = database.q_raw("select payer_account,raw_payer_account,resolution_policy from effective_flows where case_id=?", [cid])
    assert {row["resolution_policy"] for row in resolved} == {"typed-account-evidence-v1"}
    assert all((row["payer_account"] != row["raw_payer_account"]) == generated for row in resolved)
    flows = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    assert_excerpts(client, cid, graph, edge)
    bank_bookends(client, cid, payer, payee, "2026-01-01", (1000, 0), (899, 101))
    assert_closed(client, cid, edge)


def test_serials_accounts_and_cards_of_the_pair_are_excluded_from_order_numbers():
    # Card numbers need a full bank feedback layout to appear; the exclusion
    # itself is checked on two synthetic candidate rows of one pair key.
    from app.mirror_pairs import _order_numbers
    base = {"payer_account": "fte_payer", "payee_account": "fte_payee", "raw_self_account": None, "self_card": None,
            "self_source_card": None, "payer_display_account": None, "payee_display_account": None,
            "self_display_account": None, "raw_payer_account": "ACCT10000001", "raw_payee_account": "ACCT20000002"}
    rows = [{**base, "id": 1, "trade_no": "TN00000001", "payer_card": "CARD00000001", "payee_card": None,
             "summary": "订单 TN00000001 订单 CARD00000009 订单 ACCT20000002 订单 PAY-0001"},
            {**base, "id": 2, "trade_no": "TN00000002", "payer_card": None, "payee_card": "CARD00000009",
             "summary": "订单 TN00000002 订单 CARD00000001 订单 ACCT10000001 订单 PAY-0002"}]
    found = _order_numbers(rows)
    assert {flow_id: dict(shapes) for flow_id, shapes in found.items()} == {
        1: {("PAY-", 8): {"PAY-0001"}}, 2: {("PAY-", 8): {"PAY-0002"}}}


def test_the_same_day_rule_does_not_fold_two_orders(client, make_case):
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


def test_the_same_day_rule_waits_on_one_order_written_differently_on_both_sides(client, make_case):
    # v20: the order is read only for the reason; the two coded notes differ, so the lone pair of the day
    # is no proof of one transfer (text gate) and waits.
    cid = case(client, make_case,
               [("2026-01-01", "1.00", "999.00", "期初"), ("2026-01-03", "100.00", "899.00", "支付订单 PAY-0001"),
                ("2026-01-05", "2.00", "897.00", "期末")],
               [("2026-01-01 08:00:00", "3.00", "503.00", "期初"), ("2026-01-03 15:00:00", "100.00", "603.00", "订单PAY-0001已付"),
                ("2026-01-05 08:00:00", "4.00", "607.00", "期末")])
    rows = [item for item in listing(client, cid)["items"] if item["amount"] == "100.00"]
    assert [item["mirror_role"] for item in rows] == [None, None]


def test_the_user_may_still_judge_two_orders_as_one_transfer(client, make_case):
    cid, graph, edge = one_pair(client, make_case, "支付订单 PAY-0001", "支付订单 PAY-0002")
    assert (edge["cnt"], edge["total"]) == (2, "200.00")
    group, = graph["mirror_pending"]
    assert len(group["facts"]["pairs"]) == 1  # one payer, one payee: the pair is shown, the answer is the user's
    assert decide(client, cid, group, "same").status_code == 200
    edge, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (edge["cnt"], edge["total"]) == (1, "100.00")


def test_unlabelled_bank_serials_of_one_bank_wait_pair_by_pair(client, make_case):
    # The review's counterexample to a shape-only rule: one bank, two
    # accounts, two transfers a day, each side writing its own FT serial.
    # v20: the coded notes differ, so no proof of either pair: 4 records, each window waits.
    cid = case(client, make_case,
               [("2026-01-02 10:00:00", "100.00", "900.00", "转账 FT2601021000001"),
                ("2026-01-02 15:00:00", "100.00", "800.00", "转账 FT2601021000003")],
               [("2026-01-02 10:00:30", "100.00", "600.00", "转账 FT2601021000002"),
                ("2026-01-02 15:00:20", "100.00", "700.00", "转账 FT2601021000004")])
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (4, "400.00") and len(graph["mirror_pending"]) >= 1


def test_a_batch_naming_different_orders_stays_the_users_to_answer(client, make_case):
    # The same two transfers with every pair naming different orders: the rule
    # cannot fold them, so 4 笔 400.00 with a yellow dot. A summary is no
    # scoped reference: "same batch" stays available and states the time
    # matching, 2 笔 200.00.
    cid = case(client, make_case,
               [("2026-01-02 10:00:00", "100.00", "900.00", "订单 FT2601021000001"),
                ("2026-01-02 15:00:00", "100.00", "800.00", "订单 FT2601021000003")],
               [("2026-01-02 10:00:30", "100.00", "600.00", "订单 FT2601021000002"),
                ("2026-01-02 15:00:20", "100.00", "700.00", "订单 FT2601021000004")])
    by_id = {item["id"]: item["trade_time"][-8:] for item in listing(client, cid)["items"]}
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (4, "400.00")
    group, = graph["mirror_pending"]
    assert group["facts"]["order_conflict"] is True and group["score_same"] <= 15 and group["facts"]["pair_count"] == 2
    shown = sorted(sorted(by_id[pair[side]] for side in ("kept", "folded")) for pair in group["facts"]["pairs"])
    assert shown == [["10:00:00", "10:00:30"], ["15:00:00", "15:00:20"]]
    assert decide(client, cid, group, "same").status_code == 200
    judged = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = judged["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "200.00") and judged["mirror_pending"] == []


def test_a_batch_prefers_pairs_without_different_orders_when_that_costs_no_pair(client, make_case):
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


def test_a_batch_where_every_pair_names_different_orders_keeps_its_matching(client, make_case):
    # P1 (PAY-1001) and P2 (PAY-1003) against Q1 (PAY-1002): no pair is free
    # of different orders, so the batch keeps its maximum matching. Two
    # against one leaves a payer unpaired, so "same batch" is refused and the
    # user names the pair; different orders never take that answer away.
    cid = case(client, make_case,
               [("2026-01-02 10:00:00", "100.00", "900.00", "订单 PAY-1001"), ("2026-01-02 10:30:00", "100.00", "800.00", "订单 PAY-1003")],
               [("2026-01-02 10:10:00", "100.00", "600.00", "订单 PAY-1002")])
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    group, = graph["mirror_pending"]
    assert group["facts"]["pair_count"] == 1 and group["facts"]["order_conflict"] is True and group["score_same"] <= 15
    refused_whole_same(decide(client, cid, group, "same", graph["analysis_revision"]))
    name_pairs(client, cid, group["facts"]["pairs"])
    edge, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "200.00")


def review_pair(client, make_case, payer_summary, payee_summary):
    """Open PR review 5's literal input: 10:00:00 out of SYN-A's ledger, 10:01:30
    into SYN-B's, local serials SYN-L01 / SYN-R02, no scoped reference."""
    cid = case(client, make_case, [("2026-01-02 10:00:00", "100.00", "50.00", payer_summary, "SYN-L01")],
               [("2026-01-02 10:01:30", "100.00", "200.00", payee_summary, "SYN-R02")])
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    return cid, graph, edge


@pytest.mark.parametrize("verdict,expected", [("same", (1, "100.00")), ("separate", (2, "200.00"))])
def test_review_5_different_summary_orders_can_be_judged_either_way(client, make_case, verdict, expected):
    cid, graph, edge = review_pair(client, make_case, "订单号：PAY0001", "订单号：PAY0002")
    assert (edge["cnt"], edge["total"]) == (2, "200.00")
    group, = graph["mirror_pending"]
    assert group["score_same"] <= 15 and group["facts"]["order_conflict"] is True
    response = decide(client, cid, group, verdict, graph["analysis_revision"])
    assert response.status_code == 200, response.text
    judged = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = judged["edges"]
    assert (edge["cnt"], edge["total"]) == expected and judged["mirror_pending"] == []


@pytest.mark.parametrize("payer_summary,payee_summary", [
    ("订单号：PAY0001", "订单号：PAY0001"),  # the same order on both sides
    ("转账", "转账"),  # only the local serials differ
])
def test_review_5_matching_summaries_without_a_shared_serial_wait(client, make_case, payer_summary, payee_summary):
    _, graph, edge = review_pair(client, make_case, payer_summary, payee_summary)
    assert (edge["cnt"], edge["total"]) == (2, "200.00")
    [group] = graph["mirror_pending"]
    assert sorted(group["member_ids"], key=int) == sorted(map(str, edge["ids"]), key=int)
    assert not group["facts"].get("order_conflict")


def test_review_5_an_undeclared_payment_number_column_is_not_compared(client, make_case):
    # Each bank numbers its own side of one transfer, so two ledgers' own
    # "支付编号" differ by nature. The column declares no issuer or numbering
    # scope and maps to no field; only the scoped reference contract makes two
    # numbers comparable (tests/test_core_trace_review_15.py).
    cid = make_case(f"Synthetic free-text orders {next(_names)}")
    head = HEAD + ",支付编号"
    register(client, cid, ("payer.csv", f"{head}\n2026-01-02 10:00:00,{A},{B},借,100.00,50.00,转账,SYN-L01,PAY0001\n".encode()))
    register(client, cid, ("payee.csv", f"{head}\n2026-01-02 10:01:30,{B},{A},贷,100.00,200.00,转账,SYN-L01,PAY0002\n".encode()))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    assert_excerpts(client, cid, graph, edge)
    plain_bookends(client, cid, (150, 100), (49, 201))
    assert_closed(client, cid, edge)
