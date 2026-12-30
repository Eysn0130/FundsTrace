"""Check each printed position in reverse file order, including every clock rival."""
from collections import Counter
from datetime import timedelta
from decimal import Decimal
from itertools import combinations, islice

from app import db, same_side_pairs
from test_booking_clocks import EPOCH, _burst, _count, _id, _source
from test_cross_source_support import cold_reopen, register, withdraw


RUNS = ((260, 0), (600, 0), (300, 1))


def _truth(uploads):
    positions = {}
    for source, side in uploads.items():
        row = 0
        for family, (size, tick) in enumerate(RUNS):
            for x in range(size):
                row += 1
                second = 41*side + x*tick
                # All physical positions in each burst are different
                # payments. The two continuous prints share 259 seconds.
                key = (family, second, 0 if tick else x)
                positions[source, row] = (key, side)
    return positions


def _check_sources(case, uploads):
    wanted = _truth(uploads)
    postings, rivals, visits = {}, {0: {}, 1: {}, 2: {}}, Counter()
    records = db.q_raw("""select l.source_id,l.source_row,r.source_row printed,r.disposition,
          f.id, f.trade_time, f.self_account, f.payer_account, f.payee_account, f.amount, f.currency,
          f.balance, coalesce(m.kept_id,f.id) kept
        from flow_sources l join import_source_operations o using(case_id,source_id)
        join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
        join flows f on f.id=l.flow_id and f.case_id=l.case_id
        left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id
        where l.case_id=? and o.active""", [case])
    assert len(records) == len(wanted)
    for r in records:
        key, side = wanted.pop((r["source_id"], r["source_row"]))
        family, second, _ = key
        assert r["disposition"] in ("imported", "duplicate")
        assert r["printed"] == r["source_row"] + 1
        assert (r["trade_time"], r["self_account"], r["payer_account"], r["payee_account"],
                r["amount"], r["currency"], r["balance"]) == (
            EPOCH+timedelta(seconds=second), _id(1650+family), _id(1650+family), _id(1700+family),
            Decimal("12.34"), "CNY", None)
        assert postings.setdefault(key, r["kept"]) == r["kept"]
        visits[r["kept"]] += 1
        if family < 2 or second < 41 or second >= 300:
            rivals[family][r["id"]] = side
    assert not wanted and len(set(postings.values())) == len(postings)
    assert Counter(visits.values()) == (Counter({1: 1802, 2: 259}) if len(uploads) == 2 else Counter({1: 1160}))
    return rivals


def _all_pages(case, rivals):
    groups, rows = same_side_pairs._groups(case)
    assert len(groups) == len(rivals)
    compared = 0
    for family, width in enumerate((260, 600, 41)):
        sides = rivals[family]
        assert Counter(sides.values()) == Counter({0: width, 1: width})
        [group] = [g for g in groups if set(g["members"]) == sides.keys()]
        # Reorder one interior member. Count complete source-by-source
        # competition with no pair list or reliance on production signatures.
        anchor = sorted(sides)[width + 1]
        ordered = sorted(sides, key=lambda k: (k != anchor, k))
        expected = ((x, y) for x, y in combinations(ordered, 2) if sides[x] != sides[y])
        page_size = 997
        for offset in range(0, width*width + page_size, page_size):
            total, page = same_side_pairs._oversize_page(group, anchor, offset, page_size)
            assert total == width*width
            assert page == list(islice(expected, page_size))
            assert all(same_side_pairs._pair_relation(group, a, b, rows) == "clock" for a, b in page)
            compared += len(page)
        assert next(expected, None) is None
    assert compared == 429281


def test_reverse_import_owns_every_source_and_every_pending_clock_pair(client, database, make_case):
    case = int(make_case("SYN dense positions"))
    uploads = {}
    for side in (1, 0):
        lines = [line for i, (n, step) in enumerate(RUNS) for line in _burst(i, n, step, side*41)]
        added = register(client, case, _source(f"dense{side}", lines))
        uploads[added["source_id"]] = side
    assert _count(client, case) == (2061, {"CNY": "25432.74"})
    cold_reopen(database)
    assert _count(client, case) == (2061, {"CNY": "25432.74"})
    _all_pages(case, _check_sources(case, uploads))
    assert withdraw(client, case, added) == 200
    uploads.pop(added["source_id"])
    cold_reopen(database)
    assert _count(client, case) == (1160, {"CNY": "14314.40"})
    _check_sources(case, uploads)
    assert same_side_pairs.undecided_count(case) == 0
