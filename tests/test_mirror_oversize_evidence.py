"""Large and small rule components require the same independent evidence.

A local serial alone cannot prove two excerpts. The synthetic clearing
issuer witnesses each transfer except for explicitly missing references.
Local row labels Pnnn/Qnnn identify the two observations independently
of import order. In a dense block a missing reference is not made up
from a summary, the nearest clock, or a declared posting order. Each unproved
record counts separately. The v8 startup control includes a crossed pairing.
"""
import itertools

import pytest

from mirror_order_evidence import clearing_file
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
    def label(item):
        serial = item["trade_no"]
        if serial.startswith("SYN-XFER-"):
            prefix = "SYN-A-P" if item["raw_self_account"].startswith("SYN-A") else "SYN-B-Q"
            return prefix + serial.removeprefix("SYN-XFER-")
        return serial
    found = {label(item): item for item in items}
    assert len(found) == len(items)
    return found


def folded_pairs(client, cid):
    """Each folded pair as {payer row label, payee row label}."""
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


def assert_unproved(client, cid, size):
    count, totals, folded = stats(client, cid)
    assert (count["upper"], totals, folded) == (size, [{"currency": "CNY", "amount": f"{100 * size}.00"}], 0)
    original = flows(client, cid)
    assert len(original) == size
    assert all(item["mirror_peer_id"] is None for item in original.values())
    return original


def witnessed_case(client, make_case, payments, receipts, *, unwitnessed):
    """Keep both bank exports intact, and separately check the issuer's own register.

    The register describes posting times, amounts and ledger identities but does not
    claim one bank event time. Each issued reference follows its posting through
    any input permutation. The excerpts alone never prove those references.
    """
    original = build(client, make_case, payments, receipts)
    assert_unproved(client, original, len(payments) + len(receipts))
    cid = make_case(f"Synthetic clearing register {next(_names)}")
    rows, references = [], []
    for own, peer, side, records in (("SYN-A", "SYN-B", "借", payments), ("SYN-B", "SYN-A", "贷", receipts)):
        for serial, clock, balance, summary, order in records:
            rows.append({"本方账号": own, "对方账号": peer, "借贷标志": side, "交易时间": clock, "交易金额": "100.00",
                         "交易币种": "CNY", "本笔交易后账面余额": balance, "记账顺序号": str(order),
                         "交易流水号": serial, "摘要": summary})
            references.append(None if order in unwitnessed else order)
    accepted(client, cid, [clearing_file(("register.csv", csv_rows(rows)), references)], scope_bank=None)
    return cid


# 1. Shared order numbers in a component of 66 ------------------------------

def orders_case(order, size=33, missing=(2,)):
    def summary(n):
        return "采购货款" if n in missing else f"订单号 PAY{n:05d}"
    payments = [(f"SYN-A-P{n:03d}" if n in missing else f"SYN-XFER-{n:03d}", f"2026-01-02 10:00:{n - 1:02d}", f"{10000 - 100 * n}.00", summary(n), n)
                for n in range(1, size + 1)]
    receipts = [(f"SYN-B-Q{n:03d}" if n in missing else f"SYN-XFER-{n:03d}", f"2026-01-02 10:01:{n - 1:02d}", f"{1000 + 100 * n}.00", summary(n), n)
                for n in range(1, size + 1)]
    if order == "reversed":
        payments, receipts = payments[::-1], receipts[::-1]
    elif order == "receipts-swapped":
        receipts[1], receipts[2] = receipts[2], receipts[1]
    return payments, receipts


def test_bank_event_conflicts_still_block_a_clearing_reference(client, make_case):
    from app import event_resolution

    # A bank event has one instant. These two statements supply complete
    # bank identities but disagree by 60 seconds for each declared event.
    cid = make_case("Synthetic incompatible bank event clocks")
    payments, receipts = orders_case("in-order", size=3, missing=())
    members = [clearing_file((name, csv_rows(ledger(own, records))), [1, 2, 3])
               for name, own, records in (("a.csv", "SYN-A", payments), ("b.csv", "SYN-B", receipts))]
    accepted(client, cid, members, scope_bank=None)
    assert event_resolution.summary(cid)["conflict_entries"] == 6
    assert_unproved(client, cid, 6)
    # The clearing register's missing bank details do not confer proof either.
    without = witnessed_case(client, make_case, payments, receipts, unwitnessed={1, 2, 3})
    assert_unproved(client, without, 6)


def truth(size, missing=()):
    return {frozenset((f"SYN-A-P{n:03d}", f"SYN-B-Q{n:03d}")) for n in range(1, size + 1) if n not in missing}


@pytest.mark.parametrize("order", ["in-order", "reversed", "receipts-swapped"])
@pytest.mark.parametrize("size", [3, 33], ids=["6-members", "66-members"])
def test_a_shared_order_number_is_never_taken_by_a_record_naming_none(client, make_case, order, size):
    # Three payments and three receipts are the same case under 64 records.
    cid = witnessed_case(client, make_case, *orders_case(order, size), unwitnessed={2})
    value = track(client, cid, ["SYN-A-P003", "SYN-B-Q003"])
    assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []
    # P002 and Q002 have no shared serial and no bookends enclosing the window.
    value = track(client, cid, ["SYN-A-P002", "SYN-B-Q002"])
    assert edges(value) == [(2, "200.00")] and len(value["mirror_pending"]) == 1
    assert folded_pairs(client, cid) == truth(size, missing=(2,))
    value = track_all(client, cid)
    assert edges(value) == [(size + 1, f"{100 * (size + 1)}.00")] and len(value["mirror_pending"]) == 1
    count, totals, folded = stats(client, cid)
    assert (count["upper"], totals, folded) == (size + 1, [{"currency": "CNY", "amount": f"{100 * (size + 1)}.00"}], size - 1)


@pytest.mark.parametrize("order", ["in-order", "reversed"])
def test_two_pairs_without_numbers_keep_both_candidates_open(client, make_case, order):
    # Review of 4ec3ccf, low 3: P002/Q002 and P017/Q017 both name no order.
    cid = witnessed_case(client, make_case, *orders_case(order, missing=(2, 17)), unwitnessed={2, 17})
    for n in (2, 3, 16, 17, 18):
        value = track(client, cid, [f"SYN-A-P{n:03d}", f"SYN-B-Q{n:03d}"])
        if n in (2, 17):
            assert edges(value) == [(2, "200.00")] and len(value["mirror_pending"]) == 1
        else:
            assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []
    assert folded_pairs(client, cid) == truth(33, missing=(2, 17))


@pytest.mark.parametrize("size", [31, 34], ids=["62-members", "68-members"])
def test_date_only_payments_keep_the_receipt_naming_their_order(client, make_case, size):
    # Review of 4ec3ccf, low 3: payments with only a date, receipts on that
    # day one a second from 09:00; every pair names one unique order except
    # P002/Q002. 2 and 4 January keep 3 January inside both ledgers' coverage.
    def summary(n):
        return "采购货款" if n == 2 else f"订单号 PAY{n:05d}"
    payments = [("SYN-A-P000", "2026-01-02 09:00:00", "20000.00", "转账", 0)]
    payments += [(f"SYN-A-P{n:03d}" if n == 2 else f"SYN-XFER-{n:03d}", "2026-01-03", f"{10000 - 100 * n}.00", summary(n), n) for n in range(1, size + 1)]
    payments += [("SYN-A-P999", "2026-01-04 09:00:00", "1.00", "转账", size + 1)]
    receipts = [("SYN-B-Q000", "2026-01-02 09:30:00", "500.00", "转账", 0)]
    receipts += [(f"SYN-B-Q{n:03d}" if n == 2 else f"SYN-XFER-{n:03d}", f"2026-01-03 09:00:{n - 1:02d}", f"{1000 + 100 * n}.00", summary(n), n)
                 for n in range(1, size + 1)]
    receipts += [("SYN-B-Q999", "2026-01-04 09:30:00", "2.00", "转账", size + 1)]
    cid = witnessed_case(client, make_case, [(*row[:4], order) for order, row in enumerate(payments, 1)],
                         [(*row[:4], order) for order, row in enumerate(receipts, 1)],
                         unwitnessed={1, 3, size + 2})
    for n in (2, 3):
        value = track(client, cid, [f"SYN-A-P{n:03d}", f"SYN-B-Q{n:03d}"])
        # The unnumbered pair lies among more than six date-only records.
        if n == 2:
            assert edges(value) == [(2, "200.00")] and len(value["mirror_pending"]) == 1
        else:
            assert edges(value) == [(1, "100.00")] and value["mirror_pending"] == []
    assert folded_pairs(client, cid) == truth(size, missing=(2,))


def test_a_database_paired_under_v8_is_recounted_at_startup(client, make_case, database):
    from app import analysis_snapshot, mirror_pairs
    cid = witnessed_case(client, make_case, *orders_case("in-order", missing=()), unwitnessed=set())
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
    assert database.q_raw("select policy from mirror_state where case_id=?", [cid])[0]["policy"] == "ledger-mirror-pairs-v100"


# 2. One second, posting order declared --------------------------------------

def burst(size, reverse):
    payments = [(f"SYN-A-P{n:03d}", "2026-01-02 10:00:00", f"{10000 - 100 * n}.00", "转账", n) for n in range(1, size + 1)]
    receipts = [(f"SYN-B-Q{n:03d}", "2026-01-02 10:00:00", f"{1000 + 100 * n}.00", "转账", n) for n in range(1, size + 1)]
    return (payments[::-1] if reverse in ("payments", "both") else payments,
            receipts[::-1] if reverse in ("receipts", "both") else receipts)


@pytest.mark.parametrize("reverse", ["none", "payments", "receipts", "both"])
@pytest.mark.parametrize("size", [32, 33], ids=["64-members", "66-members"])
def test_one_second_bursts_are_not_proved_by_posting_order(client, make_case, size, reverse):
    cid = build(client, make_case, *burst(size, reverse))
    for n in (1, 2, size):
        value = track(client, cid, [f"SYN-A-P{n:03d}", f"SYN-B-Q{n:03d}"])
        assert edges(value) == [(2, "200.00")] and len(value["mirror_pending"]) == 1
    assert folded_pairs(client, cid) == set()
    value = track_all(client, cid)
    assert edges(value) == [(2 * size, f"{200 * size}.00")]
    [group] = value["mirror_pending"]
    assert len(group["payer_ids"]) == len(group["payee_ids"]) == size


# 3. Dense blocks with or without shared serials (review of 4ec3ccf, 中1) --

def book_case(client, make_case, payments, receipts, *, scoped=False):
    """Plain own-ledger CSVs: (time, balance, serial).

    Short numbers: a register keeps nodes of its own for them, where a full number is one account in both."""
    from test_cross_source_support import register
    from test_mirror_free_text_orders import book
    cid = make_case(f"Synthetic dense block {next(_names)}")
    # Thousands of rows a side take longer than the shared helper's default
    # wait on a slow runner; the wait only bounds a stuck import.
    a = book("payer.csv", "SYN-A-01", "SYN-B-02", "借",
             [(clock, "100.00", balance, "转账", serial) for clock, balance, serial in payments])
    b = book("payee.csv", "SYN-B-02", "SYN-A-01", "贷",
             [(clock, "100.00", balance, "转账", serial) for clock, balance, serial in receipts])
    register(client, cid, clearing_file(a, range(len(payments))) if scoped else a, timeout=300)
    register(client, cid, clearing_file(b, range(len(receipts))) if scoped else b, timeout=300)
    return cid


def at(seconds):
    from datetime import datetime, timedelta
    return (datetime(2026, 1, 2, 8) + timedelta(seconds=seconds)).strftime("%Y-%m-%d %H:%M:%S")


@pytest.mark.parametrize("size", [31, 2000], ids=["62-members", "4000-members"])
def test_one_transfer_a_second_received_a_minute_later_folds_every_pair(client, make_case, size):
    # 2000 a side: over 460,000 pairs within 120 seconds, past v9's first
    # listing limit; each payment is booked 60 seconds before its receipt.
    payments = [(at(n), f"{900000 - 100 * n}.00", f"SYN-XFER-{n:04d}") for n in range(size)]
    receipts = [(at(60 + n), f"{1000 + 100 * n}.00", f"SYN-XFER-{n:04d}") for n in range(size)]
    # Swapping any neighbouring receipts would give delays of 61 and 59
    # seconds with exactly the same two balances. Check every row first.
    original = book_case(client, make_case, payments, receipts)
    unpaired = assert_unproved(client, original, 2 * size)
    value = track(client, original, ["SYN-A-P0000", "SYN-B-Q0000"], unpaired)
    assert edges(value) == [(2, "200.00")] and len(value["mirror_pending"]) == 1
    cid = book_case(client, make_case, payments, receipts, scoped=True)
    count, totals, folded = stats(client, cid)
    assert (count["upper"], totals, folded) == (size, [{"currency": "CNY", "amount": f"{100 * size}.00"}], size)
    items = flows(client, cid)
    assert len(items) == 2 * size
    for n in range(size):
        p, q = items[f"SYN-A-P{n:04d}"], items[f"SYN-B-Q{n:04d}"]
        assert (p["mirror_peer_id"], q["mirror_peer_id"]) == (q["id"], p["id"])
    for n in (0, size // 2, size - 1):
        value = track(client, cid, [f"SYN-A-P{n:04d}", f"SYN-B-Q{n:04d}"], items)
        # The two source-local ledgers retain their own edge. The later
        # receipt names the edge that counts this transfer exactly once.
        assert edges(value) == [(0, "0.00"), (1, "100.00")] and value["mirror_pending"] == []
        [payment] = [edge for edge in value["edges"] if edge["cnt"]]
        [receipt] = [edge for edge in value["edges"] if edge.get("counted_elsewhere")]
        assert set(map(str, payment["ids"])) == {items[f"SYN-A-P{n:04d}"]["id"]}
        assert set(map(str, receipt["ids"])) == {items[f"SYN-B-Q{n:04d}"]["id"]}
        assert receipt["counted_elsewhere"] == 1
        assert receipt["counted_on"] == [{"source": payment["source"], "target": payment["target"]}]
        assert value["transaction_count"] == 1


@pytest.mark.parametrize("size, ordered, expected", [
    (32, False, (64, 0, 1)),
    # Equal records and equal counts do not prove one-to-one correspondence.
    (501, False, (1002, 0, 1)),
    # Balances chain on both sides, one record more on the payer's: which
    # payment is left over is a choice between records that differ.
    (501, True, (1001, 0, 1)),
], ids=["64-members", "1002-alike", "1001-ordered"])
def test_unnumbered_one_second_blocks_wait_even_when_the_records_are_alike(client, make_case, database, size, ordered, expected):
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
    assert all(item["mirror_peer_id"] is None for item in items.values())
    value = track(client, cid, ["SYN-A-P0000", "SYN-B-Q0000"], items)
    assert edges(value) == [(2, "200.00")] and len(value["mirror_pending"]) == 1


@pytest.mark.parametrize("paid, received", [(64, 64), (65, 64), (65, 65), (500, 499), (500, 500), (501, 500)],
                         ids=["4096-pairs", "4160-pairs", "4225-pairs", "999-members", "1000-members", "1001-members"])
def test_the_open_part_of_equal_payments_whether_or_not_their_pairs_are_listed(client, make_case, paid, received):
    """Past OPEN_PAIR_LIMIT (4,096) a group comes as its two sides, not pair by pair: the same sums either way."""
    cid = book_case(client, make_case, [(at(0), "900000.00", f"SYN-A-P{n:04d}") for n in range(paid)],
                    [(at(30), "1000.00", f"SYN-B-Q{n:04d}") for n in range(received)])
    value = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
    total, least = paid + received, max(paid, received)
    assert value["flows"] == total and value["amount_totals"] == [{"currency": "CNY", "amount": f"{total * 100}.00"}]
    split = value["certainty"]
    assert (split["confirmed"]["cnt"], split["confirmed"]["amount_totals"][0]["amount"]) == (least, f"{least * 100}.00")
    assert (split["open"]["cnt"], split["open"]["amount_totals"][0]["amount"]) == (total - least, f"{(total - least) * 100}.00")
