"""The v20 window groups and the crossing check scale with the records, not with their pairs (measurement
of 12-10: a large real case ran out of memory and time in rebuild). Synthetic only.

Each sweep is checked against the pairwise definition it replaces on random rows, and one relation of
several thousand records is judged reading each record's reach a few times, not once per pair."""
import random
from datetime import datetime, timedelta

from app import mirror_pairs
from test_cross_source_support import register
from test_mirror_second_review import NAMES, book


def _rows(rng, count, side, dated):
    start = datetime(2041, 3, 1, 8, 0, 0)
    found = []
    for index in range(count):
        stamp = start + timedelta(seconds=rng.randrange(0, 3 * 86400))
        flow_id = side * 100000 + index
        if rng.random() < .1:
            stamp = datetime.combine(stamp.date(), datetime.min.time())
            dated.add(flow_id)
        found.append({"id": flow_id, "basis": "unqualified", "trade_time": stamp, "trade_time_utc": None})
    return found


def _components(union, rows):
    return sorted(sorted(row["id"] for row in rows if union.find(row["id"]) == root)
                  for root in {union.find(row["id"]) for row in rows})


def test_the_sweep_links_exactly_the_records_that_may_meet():
    rng = random.Random(20261210)
    for _ in range(40):
        dated = set()
        payers = _rows(rng, rng.randrange(1, 60), 1, dated)
        payees = _rows(rng, rng.randrange(1, 60), 2, dated)
        brute = mirror_pairs._Union([row["id"] for row in (*payers, *payees)])
        for payer in payers:
            for payee in payees:
                if mirror_pairs._may_meet(payer, payee, dated):
                    brute.union(payer["id"], payee["id"])
        every = [*payers, *payees]
        assert _components(mirror_pairs._linked(payers, payees, dated), every) == _components(brute, every)


def test_the_crossing_check_agrees_with_every_two_pairs():
    rng = random.Random(7)
    base = datetime(2041, 3, 1)
    for _ in range(300):
        pairs = []
        for _ in range(rng.randrange(1, 12)):
            spans = []
            for _ in range(2):
                low = base + timedelta(seconds=rng.randrange(0, 400))
                spans.append((low, low + timedelta(seconds=rng.choice([0, 0, 0, 100]))))
            pairs.append(tuple(spans))
        brute = any(a[1] < c[0] and b[0] > d[1] or c[1] < a[0] and d[0] > b[1]
                    for index, (a, b) in enumerate(pairs) for c, d in pairs[index + 1:])
        assert mirror_pairs._crossing(pairs) == brute, pairs


A, B = "SYN-A-0001", "SYN-B-0002"


def _ledger(own, peer, sign, count, skip):
    start = datetime(2041, 3, 1, 8, 0, 0)
    return [[(start + timedelta(seconds=40 * index + (30 if own == B else 0))).strftime("%Y-%m-%d %H:%M:%S"),
             own, NAMES[own], peer, NAMES[peer], sign, f"{(100, 200, 300)[index % 3]:.2f}", "", "CNY",
             f"SYN-{own[-4:]}-{index:06d}", "转账", "转账"]
            for index in range(count) if not (skip and index % 10 == 0)]


def test_a_relation_of_thousands_of_records_rebuilds_in_linear_steps(client, make_case, monkeypatch):
    """3,000 payments every 40 seconds, receipts 30 seconds later with every tenth missing: one window
    chain per amount broken only where a receipt is missing; most chains have unequal counts. Each record's reach is read a few
    times (pairwise linking read it 5.4 million times here)."""
    cid = make_case("SYN thousands")
    register(client, cid, book("a.csv", _ledger(A, B, "借", 3000, False)), timeout=600)
    register(client, cid, book("b.csv", _ledger(B, A, "贷", 3000, True)), timeout=600)
    steps = [0]
    original = mirror_pairs._reach

    def counted(row, dated):
        steps[0] += 1
        return original(row, dated)
    monkeypatch.setattr(mirror_pairs, "_reach", counted)
    reasons = []
    found = mirror_pairs.proved(cid, reasons=reasons)
    assert steps[0] <= 10 * 5700
    assert len(found) < 100 and "counts_unequal" in {reason for reason, _ in reasons}
