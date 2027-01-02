"""Second recheck of the two-ledger same-pair rules (main cd8c541).

All rows are synthetic; expected counts are worked by hand from the synthetic
issuer's truth.

1. Two CNY 100.00 payments P1 ("采购货款", no order number) and P2 ("订单号
   PAY0002") out of SYN-A's own ledger, received as Q1 ("订单号 PAY0001") and
   Q2 ("订单号 PAY0002") in SYN-B's own ledger. The truth is two transfers,
   P1-Q1 and P2-Q2: P2-Q1 name two orders of one shape. Swapping only the two
   rows of the receipt file must neither change the count (2 笔 200.00) nor
   the pairing, booked in the same second or 90 seconds apart. The
   excerpts count separately until both books close around the payments.
2. A pair the 120-second rule folded can be answered "two transfers" by the
   user, taken back with "same", and travels in the case package.
3. A verdict exported while its two records read as transfers between an
   account and itself is carried by the package and applies again once the
   account list is restored, in the original and the restored case.
4. A canvas whose only shown pair was told apart has no dot, and its
   workbook, HTML, PNG and PDF exports report nothing undecided.
5. An oversized group never suggests a pair whose scoped references differ.
6. Each listed pair names its two rows by local serial, balance and original
   file line.
"""
import itertools

import pytest

from mirror_order_evidence import bank_bookends, clearing_register
from test_cross_source_support import register
from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted
from test_ledger_mirror_pairs import listing
from test_mirror_free_text_orders import book, plain_bookends
from package_formats import layered

_names = itertools.count()
A, B = "SYN-A-0001", "SYN-B-0002"
REFERENCE_HEADERS = ("参考号机构", "参考号渠道", "参考号业务域", "跨账簿事件参考号")


def graph(client, cid):
    response = client.get("/api/graph", params={"case_id": cid})
    assert response.status_code == 200, response.text
    return response.json()


def track_all(client, cid):
    ids = [item["id"] for item in client.get(f"/api/v1/cases/{cid}/flows",
                                              params={"granularity": "observations", "page_size": 200}).json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    return graph(client, cid)


def edges(value):
    return sorted((edge["cnt"], edge["total"]) for edge in value["edges"])


def pairing(client, cid, label):
    """The folded pairs, by each record's label."""
    items = {item["id"]: item for item in listing(client, cid)["items"]}
    return {frozenset((label(item), label(items[item["mirror_peer_id"]])))
            for item in items.values() if item["mirror_role"] == "kept"}


def assert_open_window(client, cid, count):
    value = track_all(client, cid)
    assert edges(value) == [(count, f"{100 * count}.00")]
    [pending] = value["mirror_pending"]
    items = listing(client, cid)["items"]
    assert len(items) == count and set(pending["member_ids"]) == {item["id"] for item in items}
    assert all(item["mirror_peer_id"] is None for item in items)


# 1. Receipt row order -------------------------------------------------------

PAYMENTS = [("P1", "采购货款", "900.00"), ("P2", "订单号 PAY0002", "800.00")]
RECEIPTS = [("Q1", "订单号 PAY0001", "1100.00"), ("Q2", "订单号 PAY0002", "1200.00")]
TRUTH = {frozenset(("P1", "Q1")), frozenset(("P2", "Q2"))}


def by_summary(payments, receipts):
    """A record's label by its side (whose own ledger it is) and its summary."""
    names = {(side, summary): name for side, records in (("payer", payments), ("payee", receipts))
             for name, summary, _ in records}
    side = lambda item: "payer" if item["self_account"] == item["payer_account"] else "payee"
    return lambda item: names[(side(item), item["summary"])]


def plain_ledgers(client, make_case, receipts_at, swapped, payments=PAYMENTS, receipts=RECEIPTS, *, numbered=True, scoped=False):
    """Write each reference in the order of its own ledger, including a permutation of the receipts."""
    cid = make_case(f"Synthetic receipt order {next(_names)}")
    paid = [("2026-01-02 10:00:00", "100.00", balance, summary, f"SYN-XFER-{name[1:]}" if numbered else f"SYN-A-LOCAL-{name}") for name, summary, balance in payments]
    got = [(f"2026-01-02 {receipts_at}", "100.00", balance, summary, f"SYN-XFER-{name[1:]}" if numbered else f"SYN-B-LOCAL-{name}") for name, summary, balance in receipts]
    a = book("payer.csv", A, B, "借", paid)
    b = book("payee.csv", B, A, "贷", got[::-1] if swapped else got)
    if scoped:
        register(client, cid, clearing_register((a, [1, 2]), (b, [2, 1] if swapped else [1, 2])))
    else:
        register(client, cid, a)
        register(client, cid, b)
    return cid, by_summary(payments, receipts)


def posting_tables(client, make_case, receipts_at, swapped):
    """Table exports declaring 记账顺序号 and the post-posting book balance."""
    cid = make_case(f"Synthetic receipt order table {next(_names)}")

    def rows(own, records, clock):
        result = []
        for order, (name, summary, balance) in enumerate(records, 1):
            row = transaction(own, **{"交易流水号": f"SYN-XFER-{name[1:]}", "交易时间": f"2026-01-02 {clock}",
                                      "本笔交易后账面余额": balance, "记账顺序号": str(order), "摘要": summary})
            result.append({key: value for key, value in row.items() if key not in REFERENCE_HEADERS})
        return result

    got = rows("SYN-B", RECEIPTS, receipts_at)
    accepted(client, cid, [("payer-ledger.csv", csv_rows(rows("SYN-A", PAYMENTS, "10:00:00"))),
                           ("payee-ledger.csv", csv_rows(got[::-1] if swapped else got))], scope_bank=None)
    return cid, by_summary(PAYMENTS, RECEIPTS)


@pytest.mark.parametrize("swapped", [False, True], ids=["receipts-in-order", "receipts-swapped"])
@pytest.mark.parametrize("receipts_at", ["10:00:00", "10:01:30"], ids=["same-second", "90-seconds"])
@pytest.mark.parametrize("build", [plain_ledgers, posting_tables], ids=["plain-ledger", "posting-order-table"])
def test_swapping_two_receipt_rows_changes_neither_count_nor_pairing(client, make_case, build, receipts_at, swapped):
    cid, label = build(client, make_case, receipts_at, swapped)
    if receipts_at == "10:00:00":  # One number and one second in both books tell the pairs (v44).
        assert edges(track_all(client, cid)) == [(2, "200.00")] and pairing(client, cid, label) == TRUTH
        return
    assert_open_window(client, cid, 4)
    # P2 and Q1 write different orders, but in their remarks: the parties fill those in themselves, and nothing
    # else tells the two assignments apart. The window waits, whichever way the receipts are printed.
    if build is posting_tables:
        bank_bookends(client, cid, "SYN-A", "SYN-B", "2026-01-02", (1000, 1000), (799, 1201))
    else:
        plain_bookends(client, cid, (1000, 1000), (799, 1201))
    value = track_all(client, cid)
    assert (4, "400.00") in edges(value) and [len(group["member_ids"]) for group in value["mirror_pending"]] == [4]


@pytest.mark.parametrize("first_receipt,second_payment", [
    ("订单号 PAY0001", "订单号 PAY0002"),
    ("本次付款指令编号：甲/一", "本次付款指令编号：乙/一"),
    ("订单号 PAY0001", ""),
    ("本次付款指令：状态已受理", "本次付款指令：状态已完成"),
])
def test_no_remark_rules_out_a_swap(first_receipt, second_payment):
    from datetime import datetime
    from app import mirror_pairs

    def row(index, serial, note=""):
        return {"id": index, "payer_account": A, "payee_account": B, "trade_no": serial, "summary": note}

    pairs = [(row(0, "BANK-901"), row(1, "BANK-901", first_receipt)),
             (row(2, "BANK-902", second_payment), row(3, "BANK-902"))]
    reach = {i: (datetime(2041, 3, 2, 10),) * 2 for i in range(6)}
    assert not mirror_pairs._only_matching(pairs, reach)
    # Only clocks do.
    assert mirror_pairs._only_matching(pairs, {**reach, 2: (datetime(2041, 3, 2, 11),) * 2, 3: (datetime(2041, 3, 2, 11),) * 2})


def distinct_orders(balances):
    """Four records naming order numbers of four different shapes: no pair
    contradicts and none shares a number, so only the posting order can tell
    which payment each receipt books."""
    payments = [("P1", "订单 PAY-0001", balances[0]), ("P2", "订单 ORD-0077", balances[1])]
    receipts = [("Q1", "订单 XY-12", balances[2]), ("Q2", "订单 ZZZ-9", balances[3])]
    return payments, receipts


@pytest.mark.parametrize("swapped", [False, True], ids=["receipts-in-order", "receipts-swapped"])
def test_scoped_references_identify_the_pairs_despite_the_posting_order(client, make_case, swapped):
    # Q2's balance shows it was booked before Q1; only P2 and Q2 name the same order.
    payments = [("P1", "采购货款", "900.00"), ("P2", "订单号 PAY0002", "800.00")]
    receipts = [("Q1", "转账", "1200.00"), ("Q2", "订单号 PAY0002", "1100.00")]
    cid, _ = plain_ledgers(client, make_case, "10:00:00", swapped, payments, receipts, numbered=False)
    assert_open_window(client, cid, 4)
    cid, label = plain_ledgers(client, make_case, "10:00:00", swapped, payments, receipts, numbered=False, scoped=True)
    value = track_all(client, cid)
    assert edges(value) == [(2, "200.00")] and value["mirror_pending"] == []
    assert pairing(client, cid, label) == TRUTH


@pytest.mark.parametrize("swapped", [False, True], ids=["receipts-in-order", "receipts-swapped"])
@pytest.mark.parametrize("receipts_at", ["10:00:00", "10:01:30"], ids=["same-second", "90-seconds"])
def test_balances_that_chain_give_each_ledger_its_posting_order(client, make_case, receipts_at, swapped):
    # A posting order alone proves no pairing: nothing closes the ledgers around the four, which wait with a dot.
    payments, receipts = distinct_orders(["900.00", "800.00", "1100.00", "1200.00"])
    cid, label = plain_ledgers(client, make_case, receipts_at, swapped, payments, receipts, numbered=False)
    value = track_all(client, cid)
    assert edges(value) == [(4, "400.00")] and value["mirror_pending"] != []


@pytest.mark.parametrize("swapped", [False, True], ids=["receipts-in-order", "receipts-swapped"])
def test_numbers_only_one_side_writes_never_tell_records_apart(client, make_case, swapped):
    # Same second, balances that do not chain. Each record names an order
    # number of a shape the other side never writes: like a number on one
    # side only (v6), it says nothing about which receipt books which
    # payment, so the four records fold as two interchangeable pairs (review
    # of 143a228, item 4; 143a228 left them to the user). v20: nothing
    # closes the ledgers around them, so four records wait.
    payments, receipts = distinct_orders(["900.00", "500.00", "1100.00", "1600.00"])
    cid, label = plain_ledgers(client, make_case, "10:00:00", swapped, payments, receipts, numbered=False)
    value = track_all(client, cid)
    assert edges(value) == [(4, "400.00")] and value["mirror_pending"] != []


# Review of 143a228, item 3: when the sides differ in size and clocks and
# numbers tie, the posting order only rules out crossing pairs. Several
# non-crossing ways to pair records that differ leave the group to the user.

def two_payments_one_receipt(client, make_case, payments, receipts):
    cid = make_case(f"Synthetic uneven tie {next(_names)}")
    register(client, cid, book("payer.csv", A, B, "借", payments))
    register(client, cid, book("payee.csv", B, A, "贷", receipts))
    return cid, track_all(client, cid)


def test_a_receipt_halfway_between_two_payments_is_left_to_the_user(client, make_case):
    cid, value = two_payments_one_receipt(client, make_case,
                                          [("2026-01-02 10:00:00", "100.00", "900.00", "转账"),
                                           ("2026-01-02 10:00:10", "100.00", "800.00", "转账")],
                                          [("2026-01-02 10:00:05", "100.00", "600.00", "转账")])
    assert edges(value) == [(3, "300.00")]
    [group] = value["mirror_pending"]
    assert (len(group["payer_ids"]), len(group["payee_ids"])) == (2, 1)


@pytest.mark.parametrize("balances, expected", [
    # Balances that chain give the two receipts a posting order: they differ,
    # and either could be the payment's: left to the user.
    (("600.00", "700.00"), [(3, "300.00")]),
    # Balances that do not chain leave the two receipts alike in every
    # respect the rules read, yet one ledger holds one record more than the
    # other in the window: the least gap is no evidence of which receipt has
    # no counterpart (P0-M, v19), so it is left to the user too.
    (("600.00", "900.00"), [(3, "300.00")]),
], ids=["posting-order-known", "interchangeable"])
def test_two_receipts_in_one_second_for_one_payment(client, make_case, balances, expected):
    cid, value = two_payments_one_receipt(client, make_case, [("2026-01-02 10:00:00", "100.00", "900.00", "转账")],
                                          [("2026-01-02 10:00:30", "100.00", balance, "转账") for balance in balances])
    assert edges(value) == expected
    assert len(value["mirror_pending"]) == 1


def test_a_date_only_payment_against_two_receipts_that_day_is_left_to_the_user(client, make_case):
    # 3 January is inside both ledgers' coverage; the payment has no clock.
    cid = make_case("Synthetic date only against two receipts")
    register(client, cid, book("payer.csv", A, B, "借", [("2026-01-01 09:00:00", "1.00", "999.00", "转账"),
                                                          ("2026-01-03", "100.00", "899.00", "转账"),
                                                          ("2026-01-04 10:00:00", "3.00", "896.00", "转账")]))
    register(client, cid, book("payee.csv", B, A, "贷", [("2026-01-01 09:30:00", "2.00", "502.00", "转账"),
                                                          ("2026-01-03 09:00:00", "100.00", "602.00", "转账"),
                                                          ("2026-01-03 15:00:00", "100.00", "702.00", "转账"),
                                                          ("2026-01-04 11:00:00", "4.00", "706.00", "转账")]))
    value = track_all(client, cid)
    # 1 + 100 + 3 + 2 + 100 + 100 + 4, every record as recorded, the edge marked.
    assert edges(value) == [(7, "310.00")]
    [group] = value["mirror_pending"]
    assert (len(group["payer_ids"]), len(group["payee_ids"])) == (1, 2)


def test_interchangeable_records_without_a_posting_order_or_shared_number_wait(client, make_case):
    # Two equal payments in one second without order numbers, received in one
    # second: either could be the counterpart. The rows do not prove a pairing.
    payments = [("P1", "转账", "900.00"), ("P2", "转账", "500.00")]
    receipts = [("Q1", "转账", "1100.00"), ("Q2", "转账", "1600.00")]
    cid, _ = plain_ledgers(client, make_case, "10:00:30", True, payments, receipts, numbered=False)
    value = track_all(client, cid)
    assert edges(value) == [(4, "400.00")] and len(value["mirror_pending"]) == 1
    assert pairing(client, cid, lambda item: item["id"]) == set()


# 2. A pair the rule folded can be told apart by the user ---------------------

def modal_groups(client, cid, anchor):
    response = client.get(f"/api/context/{anchor}", params={"case_id": cid, "review": True, "canvas_id": 0})
    assert response.status_code == 200, response.text
    return response.json()["mirror_groups"]


def rule_pair_case(client, make_case, *, scoped=True):
    """One CNY 100.00 transfer, booked 30 seconds apart, with or without a clearing reference."""
    cid = make_case(f"Synthetic rule pair {next(_names)}")
    a = book("payer.csv", A, B, "借", [("2026-01-02 10:00:00", "100.00", "900.00", "转账", "SYN-XFER-1")])
    b = book("payee.csv", B, A, "贷", [("2026-01-02 10:00:30", "100.00", "600.00", "转账", "SYN-XFER-1")])
    if not scoped:
        register(client, cid, a)
        register(client, cid, b)
        return cid
    register(client, cid, clearing_register((a, [1]), (b, [1])))
    value = track_all(client, cid)
    assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []
    roles = {item["mirror_role"]: item["id"] for item in listing(client, cid)["items"]}
    return cid, roles["kept"], roles["folded"]


def test_the_user_can_split_a_pair_the_rule_folded_and_take_it_back(client, make_case, database):
    from test_mirror_pending_groups import decide
    assert_open_window(client, rule_pair_case(client, make_case, scoped=False), 2)
    cid, kept, folded = rule_pair_case(client, make_case)
    # The modal shows the rule's answer for the anchor's pair.
    [group] = modal_groups(client, cid, kept)
    assert sorted(group["member_ids"], key=int) == sorted([kept, folded], key=int)
    assert (group["verdict"], group["facts"]["rule"], group["oversize"]) == ("same", "120s", False)
    split = decide(client, cid, group, "separate")
    assert split.status_code == 200, split.text
    value = graph(client, cid)
    assert edges(value) == [(2, "200.00")] and value["mirror_pending"] == []
    assert {item["mirror_role"] for item in listing(client, cid)["items"]} == {None}
    # The rules do not fold the two again when the case is rebuilt by a later import.
    register(client, cid, book("other.csv", A, "SYN-C-0003", "借", [("2026-01-03 09:00:00", "7.00", "893.00", "转账")]))
    assert edges(track_all(client, cid)) == [(1, "7.00"), (2, "200.00")]
    [answered] = modal_groups(client, cid, kept)
    assert answered["verdict"] == "separate"
    # Taken back by the user's own "same": one transfer again, both answers kept.
    assert decide(client, cid, answered, "same").status_code == 200
    assert edges(graph(client, cid)) == [(1, "100.00"), (1, "7.00")]
    assert [row["verdict"] for row in database.q_raw(
        "select verdict from mirror_decisions where case_id=? order by seq", [cid])] == ["separate", "same"]


@pytest.mark.parametrize("scoped,layer", [(False, 8), (True, 9)], ids=["closed-ledgers", "clearing-cells"])
def test_a_split_rule_pair_travels_in_the_case_package(client, make_case, scoped, layer):
    from test_mirror_pending_groups import decide, export_import, package_meta
    if scoped:
        # The clearing register also contributes portable number cells.
        cid, kept, _ = rule_pair_case(client, make_case)
    else:
        # Keep the original two files and the mirror-only package layer.
        cid = rule_pair_case(client, make_case, scoped=False)
        assert_open_window(client, cid, 2)
        plain_bookends(client, cid, (1000, 500), (899, 601))
        assert edges(graph(client, cid)) == [(1, "100.00")]
        [kept] = [item["id"] for item in listing(client, cid)["items"] if item["mirror_role"] == "kept"]
    [group] = modal_groups(client, cid, kept)
    assert (group["verdict"], group["facts"]["rule"]) == ("same", "120s")
    assert decide(client, cid, group, "separate").status_code == 200
    content, restored = export_import(client, cid)
    meta, names = package_meta(content)
    assert layered(meta) == layer and "mirror_decisions.parquet" in names
    assert edges(graph(client, restored)) == [(2, "200.00")]
    assert graph(client, restored)["mirror_pending"] == []
    assert edges(track_all(client, restored)) == ([(2, "200.00")] if scoped
                                                 else [(2, "2.00"), (2, "2.00"), (2, "200.00")])


def test_a_rule_pair_can_also_be_named_as_a_pair(client, make_case):
    cid, kept, folded = rule_pair_case(client, make_case)
    [group] = modal_groups(client, cid, kept)
    payer = group["payer_ids"][0]
    response = client.post(f"/api/v1/cases/{cid}/mirror-decisions", json={
        "group_key": group["group_key"], "member_ids": [payer, *({kept, folded} - {payer})], "verdict": "separate",
        "analysis_revision": graph(client, cid)["analysis_revision"], "scope": "pair"})
    assert response.status_code == 200, response.text
    assert edges(graph(client, cid)) == [(2, "200.00")]


# 4. A visible pair already told apart needs no dot and no export note -------

def test_a_pair_left_unique_by_an_answer_keeps_its_dot(client, make_case):
    """The case below with Q the next day and both ledgers covering 25 December to 10 January (review of
    b57bdd9, medium 3): told apart from P1, Q is P2's only candidate within 3 days only because of that
    answer. P2 and Q wait with a dot on the canvas; on b57bdd9 the three-day rule folded them."""
    cid = make_case("Synthetic visible pair told apart then near")
    register(client, cid, book("payer.csv", A, B, "借", [("2025-12-25 09:00:00", "1.00", "999.00", "手续费"),
                                                          ("2026-01-02 10:00:00", "100.00", "899.00", "转账"),
                                                          ("2026-01-02 10:30:00", "100.00", "799.00", "转账"),
                                                          ("2026-01-10 09:00:00", "2.00", "797.00", "手续费")]))
    register(client, cid, book("payee.csv", B, A, "贷", [("2025-12-25 09:00:00", "3.00", "503.00", "利息"),
                                                          ("2026-01-03 11:00:00", "100.00", "603.00", "转账"),
                                                          ("2026-01-10 09:00:00", "4.00", "607.00", "利息")]))
    from test_mirror_pair_naming import name_pair
    by_time = {item["trade_time"]: item["id"] for item in listing(client, cid)["items"] if item["amount"] == "100.00"}
    p1, p2, q = by_time["2026-01-02 10:00:00"], by_time["2026-01-02 10:30:00"], by_time["2026-01-03 11:00:00"]
    track_all(client, cid)
    [group] = graph(client, cid)["mirror_pending"]
    assert name_pair(client, cid, group, p1, q, "separate").status_code == 200
    [again] = graph(client, cid)["mirror_pending"]
    assert again["open_pairs"] == [[p2, q]]


def test_a_visible_pair_already_told_apart_is_not_reported_undecided(client, make_case):
    import io
    import openpyxl
    from test_export_pending_note import LINE, NOTE, descriptions, html_snapshot, view_scope
    from test_mirror_pair_naming import name_pair
    cid = make_case("Synthetic visible pair told apart")
    register(client, cid, book("payer.csv", A, B, "借", [("2026-01-02 10:00:00", "100.00", "900.00", "转账"),
                                                          ("2026-01-02 10:30:00", "100.00", "800.00", "转账")]))
    # Five days on (F35): told apart from P1, Q still waits with P2 instead of folding by the three-day rule.
    register(client, cid, book("payee.csv", B, A, "贷", [("2026-01-07 11:00:00", "100.00", "600.00", "转账")]))
    by_time = {item["trade_time"][-8:]: item["id"] for item in listing(client, cid)["items"]}
    p1, q = by_time["10:00:00"], by_time["11:00:00"]
    # P2 stays off the canvas: only P1 and Q are shown.
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [p1, q]}).status_code == 200
    [group] = graph(client, cid)["mirror_pending"]
    assert name_pair(client, cid, group, p1, q, "separate").status_code == 200
    value = graph(client, cid)
    assert edges(value) == [(2, "200.00")]
    # The only pair on the canvas carries the user's answer: no dot, no note.
    assert value["mirror_pending"] == []
    revision = value["analysis_revision"]
    book_ = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={
        "case_id": cid, "expected_revision": revision}).content))
    assert "同笔待认定" not in dict(list(book_["统计口径"].values)[1:])
    html = client.post("/api/export/graph.html", json=html_snapshot(cid, revision, [p1, q]))
    assert html.status_code == 200 and NOTE not in view_scope(html.text)
    assert descriptions(client, cid, [p1, q]) == (LINE, LINE)
    # The pair still open (P2 and Q) counts once P2 is on the canvas again.
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [by_time["10:30:00"]]}).status_code == 200
    [again] = graph(client, cid)["mirror_pending"]
    assert again["open_pairs"] == [[by_time["10:30:00"], q]]


# 5. An oversized group drops contradicting pairs before suggesting any ------

def test_an_oversized_group_never_suggests_a_pair_whose_references_contradict(client, make_case):
    from test_mirror_pair_naming import SCOPE, pairs
    cid = make_case("Synthetic oversized contradicting references")
    row = lambda own, serial, clock, reference: {key: value for key, value in transaction(own, **SCOPE, **{
        "跨账簿事件参考号": reference, "交易流水号": serial, "交易时间": f"2026-01-01 {clock}"}).items()}
    accepted(client, cid, [
        ("payer-ledger.csv", csv_rows([row("SYN-A", f"SYN-P{n:02d}", "10:00:00", f"Y-P{n:02d}") for n in range(33)])),
        ("payee-ledger.csv", csv_rows([row("SYN-B", f"SYN-Q{n:02d}", "10:10:00", f"Y-Q{n:02d}") for n in range(32)]))],
        scope_bank=None)
    value = track_all(client, cid)
    assert edges(value) == [(65, "6500.00")]
    [group] = value["mirror_pending"]
    assert group["oversize"] is True
    assert (group["facts"]["pair_count"], group["facts"]["reference_conflict"], group["score_same"]) == (0, True, 15)
    page = pairs(client, cid, group, limit=64)
    assert page["total"] == 33 * 32
    assert not any(item["suggested"] for item in page["items"])
    assert all(item["reference_conflict"] for item in page["items"])


# 6. Each listed pair names its rows so a voucher can be matched -------------

def test_each_listed_pair_shows_serial_balance_and_source_line(client, make_case):
    from test_mirror_pair_naming import large_group, pairs
    cid, _, group = large_group(client, make_case, "Synthetic distinguishable pairs")
    page = pairs(client, cid, group, limit=20)
    rows = [item[side] for item in page["items"] for side in ("payer", "payee")]
    for row in rows:
        own = "SYN-A-0001" if row["source_file"] == "payer.csv" else "SYN-B-0002"
        number = row["source_row"] - 1  # one header line, then the n-th record
        assert row["trade_no"] == f"{own}-LOCAL-{number:04d}"
        assert row["balance"] == (f"{9900 - 100 * (number - 1)}.00" if own == "SYN-A-0001" else f"{100 + 100 * (number - 1)}.00")
    # Twenty pairs, twenty different visible descriptions.
    shown = {tuple((item[side]["trade_no"], item[side]["balance"], item[side]["source_file"], item[side]["source_row"])
                   for side in ("payer", "payee")) for item in page["items"]}
    assert len(shown) == 20


# 3. A verdict outlives a spell as a same-account transfer -------------------

def same_bank_case(client, make_case):
    """SYN-A pays SYN-B CNY 100.00 by card, both accounts at one synthetic
    bank, whose account list ties SYN-A to card SYN-CA and SYN-B to SYN-CB.
    The user judges the two records one transfer: 1 笔 100.00."""
    from test_folder_evidence import account, table, transaction as feedback
    from test_mirror_pending_groups import decide
    cid = make_case(f"Synthetic same-bank verdict {next(_names)}")
    bank = "Synthetic bank"
    out = feedback(**{"交易账号": "SYN-A", "交易卡号": "SYN-CA", "交易对手账卡号": "SYN-CB", "对手开户银行": bank,
                      "交易金额": "100.00", "交易时间": "2026-01-01 10:00:00"})
    into = feedback(**{"交易账号": "SYN-B", "交易卡号": "SYN-CB", "交易对手账卡号": "SYN-CA", "对手开户银行": bank,
                       "收付标志": "入", "交易流水号": "SYN-T2", "交易金额": "100.00", "交易时间": "2026-01-06 10:10:00"})
    accepted(client, cid, [(f"SYN-REQUEST/{bank}交易明细信息.csv", table("transaction", [out, into])),
                           ("manifest.csv", table("task", [{"请求单号": "SYN-REQUEST", "银行名称": bank}]))], scope_bank=None)
    ids = [row["id"] for row in client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    listing_ = lambda pairs: [("accounts.csv", table("account", [account(number="SYN-A", card=pairs[0], bank=bank),
                                                                 account(number="SYN-B", card=pairs[1], bank=bank)]))]
    _, original = accepted(client, cid, listing_(("SYN-CA", "SYN-CB")), scope_bank=None)
    value = graph(client, cid)
    assert edges(value) == [(2, "200.00")]
    [group] = value["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    assert edges(graph(client, cid)) == [(1, "100.00")]
    return cid, original["batch_id"], listing_


def latest_batch(client, cid):
    return max(client.get("/api/batches", params={"case_id": cid}).json(), key=lambda row: row["id"])["id"]


def test_a_package_exported_while_the_records_read_as_own_transfers_keeps_the_verdict(client, make_case):
    from test_mirror_pending_groups import export_import, package_meta
    from test_mirror_verdict_reference_reuse import withdraw
    cid, original, listing_ = same_bank_case(client, make_case)
    withdraw(client, cid, original)
    # A corrected list swaps the two cards: each record now reads as a
    # transfer between the account and itself.
    accepted(client, cid, listing_(("SYN-CB", "SYN-CA")), scope_bank=None)
    looped = graph(client, cid)
    assert looped["mirror_pending"] == []
    assert sum(edge["cnt"] for edge in looped["edges"]) == 2
    content, restored = export_import(client, cid)
    meta, names = package_meta(content)
    assert layered(meta) == 8 and "mirror_decisions.parquet" in names
    track_all(client, restored)
    # In both cases the swap is withdrawn and the original list imported again.
    for case in (cid, restored):
        withdraw(client, case, latest_batch(client, case))
        accepted(client, case, listing_(("SYN-CA", "SYN-CB")), scope_bank=None)
        value = graph(client, case)
        assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []


# Policy upgrade --------------------------------------------------------------

def test_a_previous_policy_database_is_recounted_and_keeps_its_verdicts(client, make_case, database):
    from app import analysis_snapshot, mirror_pairs
    from test_mirror_pending_groups import decide
    # Under ledger-mirror-pairs-v7 the swapped receipts folded P1 with Q2 and left P2 and Q1 apart: 3 笔 300.00.
    cid, label = plain_ledgers(client, make_case, "10:00:00", True, scoped=True)
    assert edges(track_all(client, cid)) == [(2, "200.00")]
    ids = {label(item): int(item["id"]) for item in listing(client, cid)["items"]}
    database.x("delete from mirror_pairs where case_id=?", [cid])
    database.x("insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule) values (?,?,?,?,'120s'),(?,?,?,?,'120s')",
               [cid, ids["P1"], ids["P1"], ids["Q2"], cid, ids["Q2"], ids["P1"], ids["P1"]])
    # A second case answered by the user under v7: one transfer, 5 days apart (past the three-day rule, F35).
    judged = make_case("Synthetic v7 verdict")
    register(client, judged, book("payer.csv", A, B, "借", [("2026-01-02 10:00:00", "100.00", "900.00", "转账")]))
    register(client, judged, book("payee.csv", B, A, "贷", [("2026-01-07 10:10:00", "100.00", "600.00", "转账")]))
    [group] = track_all(client, judged)["mirror_pending"]
    assert decide(client, judged, group, "same").status_code == 200
    database.x("update mirror_state set policy='ledger-mirror-pairs-v7' where case_id in (?,?)", [cid, judged])
    assert edges(graph(client, cid)) == [(3, "300.00")]
    before = analysis_snapshot.revision(cid)
    mirror_pairs.ensure()
    assert edges(graph(client, cid)) == [(2, "200.00")] and pairing(client, cid, label) == TRUTH
    assert analysis_snapshot.revision(cid) != before
    assert edges(graph(client, judged)) == [(1, "100.00")]
    assert {row["policy"] for row in database.q_raw("select policy from mirror_state where case_id in (?,?)", [cid, judged])} == {
        "ledger-mirror-pairs-v101"}


# Review of 143a228, item 5: a verdict the rules worked around stays listed --

def test_a_two_transfers_verdict_leaves_its_window_to_the_user(client, make_case):
    from test_mirror_pending_groups import decide
    original = make_case("Synthetic verdict without clearing evidence")
    cid = make_case("Synthetic verdict beside a new rule pair")
    books = [book("payer.csv", A, B, "借", [("2026-01-02 10:00:00", "100.00", "900.00", "转账", "SYN-XFER-1"),
                                           ("2026-01-02 10:00:40", "100.00", "800.00", "转账", "SYN-XFER-2")]),
             book("payee.csv", B, A, "贷", [("2026-01-02 10:00:30", "100.00", "600.00", "转账", "SYN-XFER-1"),
                                           ("2026-01-02 10:01:00", "100.00", "700.00", "转账", "SYN-XFER-2")])]
    for member in books:
        register(client, original, member)
    assert_open_window(client, original, 4)
    register(client, cid, clearing_register((books[0], [1, 2]), (books[1], [1, 2])))
    assert edges(track_all(client, cid)) == [(2, "200.00")]
    times = {(item["raw_self_account"], item["trade_time"][-8:]): item["id"] for item in listing(client, cid)["items"]}
    p, p2 = times[(A, "10:00:00")], times[(A, "10:00:40")]
    q1, q2 = times[(B, "10:00:30")], times[(B, "10:01:00")]
    [rule] = modal_groups(client, cid, p)
    assert set(rule["member_ids"]) == {p, q1} and rule["facts"]["rule"] == "120s"
    assert decide(client, cid, rule, "separate").status_code == 200
    # Through v19 the rule then folded P1 with Q2 and P2 with Q1 around the answer. From v20 a window
    # holding a pair the user told apart has no proof of any other pairing: all four wait in one group,
    # and nothing is folded against the user's answer.
    [group] = modal_groups(client, cid, p)
    assert set(group["member_ids"]) == {p, p2, q1, q2} and group.get("verdict") is None
    roles = {item["id"]: item["mirror_role"] for item in listing(client, cid)["items"]}
    assert set(roles.values()) == {None}
    assert edges(graph(client, cid)) == [(4, "400.00")]


# Review of 143a228, performance: work grows with records, not their pairs --

def counting(monkeypatch, module, name):
    calls = [0]
    original = getattr(module, name)

    def counted(*args, **kwargs):
        calls[0] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, counted)
    return calls


def test_an_oversized_group_naming_orders_is_not_compared_pair_by_pair(client, make_case, database, monkeypatch):
    from datetime import datetime, timedelta
    from app import mirror_pairs
    cid = make_case("Synthetic oversized group with order numbers")
    start = datetime(2026, 1, 2, 8)
    stamp = lambda minutes: (start + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
    register(client, cid, book("payer.csv", A, B, "借", [(stamp(n), "100.00", f"{90000 - 100 * n}.00", f"订单号 PAY{n:07d}")
                                                          for n in range(100)]))
    register(client, cid, book("payee.csv", B, A, "贷", [(stamp(180 + n), "100.00", f"{100 + 100 * n}.00",
                                                           f"订单号 PAY{5000000 + n:07d}") for n in range(100)]))
    calls = counting(monkeypatch, mirror_pairs, "_numbers_contradict")
    with database.transaction():
        mirror_pairs.rebuild(cid)
    # 100 x 100 adjacent pairs, all naming different orders of one shape: far
    # fewer comparisons than pairs.
    assert calls[0] < 1000
    [group] = mirror_pairs.groups_for_rows(cid, [int(item["id"]) for item in listing(client, cid)["items"][:1]])
    assert group["oversize"] and group["facts"]["order_conflict"] is True and group["score_same"] <= 15


@pytest.mark.parametrize("chained, expected", [
    # Balances that chain give all 150 payments and 50 receipts a posting
    # order: which 50 payments the receipts book is a choice between records
    # that differ, left to the user as for 3 payments and 2 receipts above
    # (ledger-mirror-pairs-v9; v8 folded 50 by time order past 64 records).
    (True, (200, 0, 1)),
    # Equal balances give no order, yet the ledgers hold 150 and 50 records of
    # the window: which 100 payments have no counterpart is no rule's to say
    # (P0-M, v19), so it waits as one oversized group too.
    (False, (200, 0, 1)),
], ids=["posting-order-known", "interchangeable"])
def test_a_large_burst_is_matched_without_comparing_every_pair(client, make_case, database, monkeypatch, chained, expected):
    from app import mirror_pairs
    cid = make_case("Synthetic uneven burst")
    balance = lambda start, step, n: f"{start + step * n if chained else start}.00"
    register(client, cid, book("payer.csv", A, B, "借", [("2026-01-02 10:00:00", "100.00", balance(90000, -100, n), "转账")
                                                          for n in range(150)]))
    register(client, cid, book("payee.csv", B, A, "贷", [("2026-01-02 10:00:30", "100.00", balance(100, 100, n), "转账")
                                                          for n in range(50)]))
    calls = counting(monkeypatch, mirror_pairs, "_numbers_contradict")
    with database.transaction():
        mirror_pairs.rebuild(cid)
    assert calls[0] < 1000
    from test_ledger_mirror_pairs import stats
    count, totals, folded = stats(client, cid)
    upper, pairs, pending = expected
    assert (count["upper"], folded) == (upper, pairs)
    assert totals == [{"currency": "CNY", "amount": f"{100 * upper}.00"}]
    assert database.q_raw("select count(*) n from mirror_groups where case_id=? and oversize", [cid])[0]["n"] == pending


def test_the_canvas_reads_its_undecided_groups_in_a_fixed_number_of_queries(client, make_case, monkeypatch):
    from app import db, mirror_pairs
    cid = make_case("Synthetic many pending groups")
    amounts = [f"{100 + n}.00" for n in range(6)]
    # Each amount: a date-only payment on 3 January and a receipt that day at
    # 15:00; 3 January is the last covered day, so each pair waits for the user.
    register(client, cid, book("payer.csv", A, B, "借", [("2026-01-01 09:00:00", "1.00", "9999.00", "转账")]
                                + [("2026-01-03", amount, f"{9000 - n}.00", "转账") for n, amount in enumerate(amounts)]))
    register(client, cid, book("payee.csv", B, A, "贷", [("2026-01-01 09:30:00", "2.00", "502.00", "转账")]
                                + [("2026-01-03 15:00:00", amount, f"{600 + n}.00", "转账") for n, amount in enumerate(amounts)]))
    track_all(client, cid)
    calls = counting(monkeypatch, db, "q_raw")
    found = mirror_pairs.pending_on_canvas(cid, 0)
    assert len(found) == 6
    assert calls[0] <= 5


# Incremental review of 04a5b2b: the preferred pairings are found exactly ---

def ordered_case(client, make_case, payments, receipts, receipts_first):
    cid = make_case(f"Synthetic exact pairing {next(_names)}")
    files = [book("payer.csv", A, B, "借", payments), book("payee.csv", B, A, "贷", receipts)]
    for carrier in (files[::-1] if receipts_first else files):
        register(client, cid, carrier)
    return cid, track_all(client, cid)


@pytest.mark.parametrize("receipts_first", [False, True], ids=["payments-first", "receipts-first"])
def test_two_uncrossed_pairings_leaving_different_payments_are_left_to_the_user(client, make_case, receipts_first):
    # Two receipts in one second whose balances chain (600 then 700). Both
    # P(10:00:10)-600 with P(10:00:20)-700 and P(10:00:20)-600 with
    # P(10:00:30)-700 cross nothing and tie on seconds, yet leave a different
    # payment out: nothing is folded.
    cid, value = ordered_case(client, make_case,
                              [(f"2026-01-02 10:00:{second}", "100.00", f"{900 - n * 100}.00", "转账")
                               for n, second in enumerate(("10", "20", "30"))],
                              [("2026-01-02 10:00:20", "100.00", "600.00", "转账"),
                               ("2026-01-02 10:00:20", "100.00", "700.00", "转账")], receipts_first)
    assert edges(value) == [(5, "500.00")]
    [group] = value["mirror_pending"]
    assert (len(group["payer_ids"]), len(group["payee_ids"])) == (3, 2)


@pytest.mark.parametrize("receipts_first", [False, True], ids=["payments-first", "receipts-first"])
def test_two_payments_against_three_receipts_wait_whatever_pairing_crosses_nothing(client, make_case, receipts_first):
    # P1 names an order Q1 contradicts. P1-Q2 with P2-Q1 and P1-Q2 with P2-Q3
    # tie on seconds; only the second crosses no posting order: 3 笔 300.00
    # through v18. Two payments against three receipts in one window: from
    # v19 (P0-M) the rule folds none of them, all five wait with a dot; the
    # exact comparison of settle stays covered by test_mirror_settle_exhaustive.
    payments = [("2026-01-02 10:00:00", "100.00", "900.00", "订单号 PAY0001"), ("2026-01-02 10:00:20", "100.00", "800.00", "转账")]
    receipts = [("2026-01-02 10:00:10", "100.00", "600.00", "订单号 PAY0009"), ("2026-01-02 10:00:20", "100.00", "700.00", "转账"),
                ("2026-01-02 10:00:30", "100.00", "800.00", "转账")]
    cid, value = ordered_case(client, make_case, payments, receipts, receipts_first)
    assert edges(value) == [(5, "500.00")]
    [group] = value["mirror_pending"]
    assert (len(group["payer_ids"]), len(group["payee_ids"])) == (2, 3)
