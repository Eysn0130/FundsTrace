"""Pair pages of a pending group are produced on demand (review of 4ec3ccf, 中2).

docs/money-contract.md (逐对认定): a group's adjacent payer/payee pairs are
listed with the pairs holding the anchor first, then the suggested pairs,
then the rest by time. Pages are now cut from each payer's adjacent time
range instead of a list of every pair. Synthetic groups (written straight to
a disposable database: timed records of two time bases, date-only records,
pairs told apart) are paged at every offset with several anchors, and each
page must be the slice of the full list sorted as documented.
"""
from datetime import datetime, timedelta
import random

import pytest

from app import mirror_pairs

START = datetime(2026, 1, 3, 9)


def synthetic_group(database, make_case, seed):
    rng = random.Random(seed)
    cid = make_case(f"Synthetic pair pages {seed}")
    rows = []
    # The payee's records lie 5 days after the payer's: past the three-day rule, within the
    # 10-day window (F35), so every record waits in a group.
    for side, count, days in (("SYN-A", rng.randint(2, 12), 0), ("SYN-B", rng.randint(2, 12), 5)):
        for n in range(count):
            kind, start = rng.random(), START + timedelta(days=days)
            stamp = start.replace(hour=0) if kind < 0.2 else start + timedelta(minutes=rng.choice((15, 20, 30, 45, 600)),
                                                                                    seconds=rng.randrange(0, 600, 150))
            rows.append((side, stamp, stamp - timedelta(hours=8) if 0.2 <= kind < 0.35 else None, n))
    for flow_id, (own, stamp, utc, n) in enumerate(rows, 1):
        database.x("""insert into flows(id,case_id,trade_time,trade_time_utc,payer_account,payee_account,self_account,
                amount,balance,currency,summary,trade_no) values (?,?,?,?,'SYN-A','SYN-B',?,100,?,'CNY',?,?)""",
                   [flow_id, cid, stamp, utc, own, 1000 + flow_id, rng.choice(("转账", "订单号 PAY0001", "订单号 PAY0002")),
                    f"{own}-{n}"])
    # Coverage on 2 and 4 January (7 and 9 for the payee) keeps the records' days inside both ledgers.
    for flow_id, own, day in ((900, "SYN-A", 2), (901, "SYN-B", 7), (902, "SYN-A", 4), (903, "SYN-B", 9)):
        database.x("""insert into flows(id,case_id,trade_time,payer_account,payee_account,self_account,amount,currency,trade_no)
                values (?,?,?,'SYN-A','SYN-B',?,?,'CNY',?)""", [flow_id, cid, datetime(2026, 1, day, 12), own, flow_id, f"x{flow_id}"])
    with database.transaction():
        mirror_pairs.rebuild(cid)
    # One adjacent pair told apart, when there is one to tell.
    groups = database.q_raw("select group_key from mirror_groups where case_id=? order by group_key", [cid])
    if groups and (pairs := reference(cid, groups[0]["group_key"], None)):
        from app import analysis_snapshot
        payer, payee, _, _ = pairs[rng.randrange(len(pairs))]
        mirror_pairs.decide(cid, groups[0]["group_key"], [int(payer), int(payee)], "separate",
                            analysis_snapshot.revision(cid), scope="pair")
    return cid


def reference(cid, group_key, anchor):
    found = mirror_pairs._group_pairs(cid, group_key)
    suggested = found.suggested()
    pairs = [(payer, payee) for payer in found.payers for payee in found.payees
             if mirror_pairs._adjacent(payer, payee, found.dated)]
    pairs.sort(key=lambda pair: (anchor not in (pair[0]["id"], pair[1]["id"]), (pair[0]["id"], pair[1]["id"]) not in suggested,
                                 pair[0]["trade_time"], pair[0].get("_order", ()), pair[0]["id"],
                                 pair[1]["trade_time"], pair[1].get("_order", ()), pair[1]["id"]))
    return [(str(payer["id"]), str(payee["id"]), (payer["id"], payee["id"]) in suggested,
             "separate" if frozenset((payer["id"], payee["id"])) in found.apart else None) for payer, payee in pairs]


@pytest.mark.parametrize("seed", range(12))
def test_every_page_is_a_slice_of_the_documented_order(database, make_case, seed):
    cid = synthetic_group(database, make_case, seed)
    groups = database.q_raw("select group_key from mirror_groups where case_id=?", [cid])
    assert groups, seed
    for group in groups:
        members = [row["flow_id"] for row in database.q_raw(
            "select flow_id from mirror_group_members where case_id=? and group_key=?", [cid, group["group_key"]])]
        for anchor in (None, members[0], members[-1], 999):
            expected = reference(cid, group["group_key"], anchor)
            for limit in (1, 3, 7):
                listed = []
                for offset in range(0, len(expected) + 2 * limit, limit):
                    page = mirror_pairs.pair_page(cid, group["group_key"], offset, limit, anchor)
                    assert page["total"] == len(expected), (seed, anchor)
                    listed += [(item["payer"]["id"], item["payee"]["id"], item["suggested"], item["judged"])
                               for item in page["items"]]
                assert listed == expected, (seed, anchor, limit)


def test_a_named_pair_is_found_without_listing_the_group(database, make_case, monkeypatch):
    cid = synthetic_group(database, make_case, 3)
    [group, *_] = database.q_raw("select group_key from mirror_groups where case_id=?", [cid])
    found = mirror_pairs._group_pairs(cid, group["group_key"])
    calls = [0]
    original = found.partners
    monkeypatch.setattr(found, "partners", lambda payer: calls.__setitem__(0, calls[0] + 1) or original(payer))
    for payer in found.payers:
        for payee in found.payees:
            item = found.find(payer["id"], payee["id"])
            assert (item is not None) == mirror_pairs._adjacent(payer, payee, found.dated)
    assert found.find(found.payees[0]["id"], found.payers[0]["id"]) is None  # sides swapped
    assert calls[0] == 0
