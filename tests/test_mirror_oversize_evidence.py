"""Rule components over 64 records follow the same order of evidence as small ones.

docs/money-contract.md (两侧账本同一笔): among the maximum matchings of the
pairs a rule allows, pairs naming one number come first, then the nearest
clocks, then pairs crossing neither ledger's posting order; a choice left
between records that differ is left to the user. External review of main
a7a8b6d found a component of 66 records paired against that order. All rows
are synthetic; expected pairings are the synthetic issuer's truth.

1. 33 CNY 100.00 payments out of SYN-A's own ledger, one a second from
   10:00:00, each received 60 seconds later in SYN-B's own ledger. Both
   tables declare 记账顺序号 and balances that chain. Every pair names the
   same unique order number (订单号 PAY000nn) except P002/Q002, whose
   summaries only say 采购货款. Tracking only P003 and Q003 is one transfer:
   1 笔 100.00 with no dot, whatever the row order (both tables reversed,
   Q002/Q003 swapped). The whole case is 33 笔 3,300.00 either way. Three of
   each (under 64 records) are a control; a database paired under v8 is
   recounted at startup.
   Two pairs naming no order (P002/Q002, P017/Q017) keep their own
   counterparts, and so do 34 date-only payments against 34 receipts that
   day (review of 4ec3ccf, low 3).
2. 33 payments and 33 receipts all booked in one second, no order numbers,
   posting order declared and balances chaining: the k-th payment is the
   k-th receipt, whichever table is written in reverse (32 a side, the
   exact path, as a control).
3. Dense blocks naming no number (review of 4ec3ccf, 中1): one transfer a
   second for 2000 seconds received a minute later folds all 2000 pairs;
   501 alike payments and receipts in one second fold 501; with posting
   orders and one payment more, the block is left to the user.
"""
import itertools

import pytest

from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted
from test_ledger_mirror_pairs import stats
from test_mirror_recheck_fixes import REFERENCE_HEADERS, edges, graph, track_all

_names = itertools.count()


def ledger(own, records):
    """One own-ledger table: (serial, time, balance after, summary, 记账顺序号)."""
    rows = []
    for serial, clock, balance, summary, order in records:
        row = transaction(own, **{"交易流水号": serial, "交易时间": clock, "本笔交易后账面余额": balance,
                                  "记账顺序号": str(order), "摘要": summary})
        rows.append({key: value for key, value in row.items() if key not in REFERENCE_HEADERS})
    return rows


def build(client, make_case, payments, receipts):
    cid = make_case(f"Synthetic oversized evidence {next(_names)}")
    accepted(client, cid, [("payer-ledger.csv", csv_rows(ledger("SYN-A", payments))),
                           ("payee-ledger.csv", csv_rows(ledger("SYN-B", receipts)))], scope_bank=None)
    return cid


def flows(client, cid):
    items = []
    for page in itertools.count(1):
        batch = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 200, "page": page}).json()["items"]
        items += batch
        if len(batch) < 200:
            break
    found = {item["trade_no"]: item for item in items}
    assert len(found) == len(items)
    return found


def folded_pairs(client, cid):
    """Each folded pair as {payer serial, payee serial}."""
    items = flows(client, cid)
    serial = {item["id"]: number for number, item in items.items()}
    return {frozenset((number, serial[item["mirror_peer_id"]])) for number, item in items.items()
            if item["mirror_role"] == "kept"}


def track(client, cid, serials, items=None):
    """A fresh canvas showing only these records."""
    items = items or flows(client, cid)
    cleared = client.request("DELETE", "/api/track", json={"case_id": cid, "flow_ids": [item["id"] for item in items.values()]})
    assert cleared.status_code == 200, cleared.text
    response = client.post("/api/track", json={"case_id": cid, "flow_ids": [items[number]["id"] for number in serials]})
    assert response.status_code == 200, response.text
    return graph(client, cid)


# 1. Shared order numbers in a component of 66 ------------------------------

def orders_case(order, size=33, missing=(2,)):
    def summary(n):
        return "采购货款" if n in missing else f"订单号 PAY{n:05d}"
    payments = [(f"SYN-A-P{n:03d}", f"2026-01-02 10:00:{n - 1:02d}", f"{10000 - 100 * n}.00", summary(n), n)
                for n in range(1, size + 1)]
    receipts = [(f"SYN-B-Q{n:03d}", f"2026-01-02 10:01:{n - 1:02d}", f"{1000 + 100 * n}.00", summary(n), n)
                for n in range(1, size + 1)]
    if order == "reversed":
        payments, receipts = payments[::-1], receipts[::-1]
    elif order == "receipts-swapped":
        receipts[1], receipts[2] = receipts[2], receipts[1]
    return payments, receipts


def truth(size):
    return {frozenset((f"SYN-A-P{n:03d}", f"SYN-B-Q{n:03d}")) for n in range(1, size + 1)}


@pytest.mark.parametrize("order", ["in-order", "reversed", "receipts-swapped"])
@pytest.mark.parametrize("size", [3, 33], ids=["6-members", "66-members"])
def test_a_shared_order_number_is_never_taken_by_a_record_naming_none(client, make_case, order, size):
    # Three payments and three receipts are the same case under 64 records.
    cid = build(client, make_case, *orders_case(order, size))
    value = track(client, cid, ["SYN-A-P003", "SYN-B-Q003"])
    assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []
    # The two records without an order number are each other's counterpart.
    value = track(client, cid, ["SYN-A-P002", "SYN-B-Q002"])
    assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []
    assert folded_pairs(client, cid) == truth(size)
    value = track_all(client, cid)
    assert edges(value) == [(size, f"{100 * size}.00")] and value["mirror_pending"] == []
    count, totals, folded = stats(client, cid)
    assert (count["upper"], totals, folded) == (size, [{"currency": "CNY", "amount": f"{100 * size}.00"}], size)


@pytest.mark.parametrize("order", ["in-order", "reversed"])
def test_two_pairs_without_numbers_each_keep_their_counterpart(client, make_case, order):
    # Review of 4ec3ccf, low 3: P002/Q002 and P017/Q017 both name no order.
    cid = build(client, make_case, *orders_case(order, missing=(2, 17)))
    for n in (2, 3, 16, 17, 18):
        value = track(client, cid, [f"SYN-A-P{n:03d}", f"SYN-B-Q{n:03d}"])
        assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []
    assert folded_pairs(client, cid) == truth(33)


@pytest.mark.parametrize("size", [31, 34], ids=["62-members", "68-members"])
def test_date_only_payments_keep_the_receipt_naming_their_order(client, make_case, size):
    # Review of 4ec3ccf, low 3: payments with only a date, receipts on that
    # day one a second from 09:00; every pair names one unique order except
    # P002/Q002. 2 and 4 January keep 3 January inside both ledgers' coverage.
    def summary(n):
        return "采购货款" if n == 2 else f"订单号 PAY{n:05d}"
    payments = [("SYN-A-P000", "2026-01-02 09:00:00", "20000.00", "转账", 0)]
    payments += [(f"SYN-A-P{n:03d}", "2026-01-03", f"{10000 - 100 * n}.00", summary(n), n) for n in range(1, size + 1)]
    payments += [("SYN-A-P999", "2026-01-04 09:00:00", "1.00", "转账", size + 1)]
    receipts = [("SYN-B-Q000", "2026-01-02 09:30:00", "500.00", "转账", 0)]
    receipts += [(f"SYN-B-Q{n:03d}", f"2026-01-03 09:00:{n - 1:02d}", f"{1000 + 100 * n}.00", summary(n), n)
                 for n in range(1, size + 1)]
    receipts += [("SYN-B-Q999", "2026-01-04 09:30:00", "2.00", "转账", size + 1)]
    cid = build(client, make_case, [(*row[:4], order) for order, row in enumerate(payments, 1)],
                [(*row[:4], order) for order, row in enumerate(receipts, 1)])
    for n in (2, 3):
        value = track(client, cid, [f"SYN-A-P{n:03d}", f"SYN-B-Q{n:03d}"])
        assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []
    assert {pair for pair in folded_pairs(client, cid) if "SYN-A-P000" not in pair and "SYN-A-P999" not in pair} == truth(size)


def test_a_database_paired_under_v8_is_recounted_at_startup(client, make_case, database):
    from app import analysis_snapshot, mirror_pairs
    cid = build(client, make_case, *orders_case("in-order"))
    items = flows(client, cid)
    ids = {number: int(item["id"]) for number, item in items.items()}
    # v8 paired P002 with Q003 and P003 with Q002 (each payment the kept row).
    database.x("delete from mirror_pairs where case_id=? and (flow_id in (?,?,?,?))",
               [cid, ids["SYN-A-P002"], ids["SYN-A-P003"], ids["SYN-B-Q002"], ids["SYN-B-Q003"]])
    for payer, payee in (("SYN-A-P002", "SYN-B-Q003"), ("SYN-A-P003", "SYN-B-Q002")):
        database.x("insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule) values (?,?,?,?,'120s'),(?,?,?,?,'120s')",
                   [cid, ids[payer], ids[payer], ids[payee], cid, ids[payee], ids[payer], ids[payer]])
    database.x("update mirror_state set policy='ledger-mirror-pairs-v8' where case_id=?", [cid])
    assert edges(track(client, cid, ["SYN-A-P003", "SYN-B-Q003"])) == [(2, "200.00")]
    before = analysis_snapshot.revision(cid)
    mirror_pairs.ensure()
    assert edges(graph(client, cid)) == [(1, "100.00")] and folded_pairs(client, cid) == truth(33)
    assert analysis_snapshot.revision(cid) != before
    assert database.q_raw("select policy from mirror_state where case_id=?", [cid])[0]["policy"] == "ledger-mirror-pairs-v16"


# 2. One second, posting order declared --------------------------------------

def burst(size, reverse):
    payments = [(f"SYN-A-P{n:03d}", "2026-01-02 10:00:00", f"{10000 - 100 * n}.00", "转账", n) for n in range(1, size + 1)]
    receipts = [(f"SYN-B-Q{n:03d}", "2026-01-02 10:00:00", f"{1000 + 100 * n}.00", "转账", n) for n in range(1, size + 1)]
    return (payments[::-1] if reverse in ("payments", "both") else payments,
            receipts[::-1] if reverse in ("receipts", "both") else receipts)


@pytest.mark.parametrize("reverse", ["none", "payments", "receipts", "both"])
@pytest.mark.parametrize("size", [32, 33], ids=["64-members", "66-members"])
def test_one_second_bursts_pair_by_posting_order(client, make_case, size, reverse):
    cid = build(client, make_case, *burst(size, reverse))
    for n in (1, 2, size):
        value = track(client, cid, [f"SYN-A-P{n:03d}", f"SYN-B-Q{n:03d}"])
        assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []
    assert folded_pairs(client, cid) == {frozenset((f"SYN-A-P{n:03d}", f"SYN-B-Q{n:03d}")) for n in range(1, size + 1)}
    value = track_all(client, cid)
    assert edges(value) == [(size, f"{100 * size}.00")] and value["mirror_pending"] == []


# 3. Dense blocks with nothing to compare but clocks (review of 4ec3ccf, 中1) --

def book_case(client, make_case, payments, receipts):
    """Plain own-ledger CSVs: (time, balance, serial)."""
    from test_cross_source_support import register
    from test_mirror_free_text_orders import book
    cid = make_case(f"Synthetic dense block {next(_names)}")
    # Thousands of rows a side take longer than the shared helper's default
    # wait on a slow runner; the wait only bounds a stuck import.
    register(client, cid, book("payer.csv", "SYN-A-0001", "SYN-B-0002", "借",
                               [(clock, "100.00", balance, "转账", serial) for clock, balance, serial in payments]), timeout=300)
    register(client, cid, book("payee.csv", "SYN-B-0002", "SYN-A-0001", "贷",
                               [(clock, "100.00", balance, "转账", serial) for clock, balance, serial in receipts]), timeout=300)
    return cid


def at(seconds):
    from datetime import datetime, timedelta
    return (datetime(2026, 1, 2, 8) + timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")


@pytest.mark.parametrize("size", [31, 2000], ids=["62-members", "4000-members"])
def test_one_transfer_a_second_received_a_minute_later_folds_every_pair(client, make_case, size):
    # 2000 a side: over 480,000 pairs within 120 seconds, past v9's first
    # listing limit; each payment is booked 60 seconds before its receipt.
    cid = book_case(client, make_case, [(at(n), f"{900000 - 100 * n}.00", f"SYN-A-P{n:04d}") for n in range(size)],
                    [(at(60 + n), f"{1000 + 100 * n}.00", f"SYN-B-Q{n:04d}") for n in range(size)])
    count, totals, folded = stats(client, cid)
    assert (count["upper"], totals, folded) == (size, [{"currency": "CNY", "amount": f"{100 * size}.00"}], size)
    items = flows(client, cid)
    for n in (0, size // 2, size - 1):
        value = track(client, cid, [f"SYN-A-P{n:04d}", f"SYN-B-Q{n:04d}"], items)
        assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []


@pytest.mark.parametrize("size, ordered, expected", [
    (32, False, (32, 32, 0)),
    # One posting place a side, its records alike: any pairing is the same.
    (501, False, (501, 501, 0)),
    # Balances chain on both sides, one record more on the payer's: which
    # payment is left over is a choice between records that differ.
    (501, True, (1001, 0, 1)),
], ids=["64-members", "1002-alike", "1001-ordered"])
def test_one_second_blocks_fold_when_the_records_are_alike(client, make_case, database, size, ordered, expected):
    receipts = size - 1 if ordered else size
    cid = book_case(client, make_case,
                    [(at(0), f"{900000 - 100 * n if ordered else 900000}.00", f"SYN-A-P{n:04d}") for n in range(size)],
                    [(at(30), f"{1000 + 100 * n if ordered else 1000}.00", f"SYN-B-Q{n:04d}") for n in range(receipts)])
    count, totals, folded = stats(client, cid)
    upper, pairs, pending = expected
    assert (count["upper"], folded) == (upper, pairs)
    assert totals == [{"currency": "CNY", "amount": f"{100 * upper}.00"}]
    assert database.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [cid])[0]["n"] == pending
    items = flows(client, cid)
    payer = items["SYN-A-P0000"]
    serial = {item["id"]: number for number, item in items.items()}
    if pairs:
        # The payment's own counterpart, whichever alike receipt that is.
        value = track(client, cid, ["SYN-A-P0000", serial[payer["mirror_peer_id"]]], items)
        assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []
    else:
        value = track(client, cid, ["SYN-A-P0000", "SYN-B-Q0000"], items)
        assert edges(value) == [(2, "200.00")] and len(value["mirror_pending"]) == 1
