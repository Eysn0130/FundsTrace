"""Synthetic registration proofs for clocks, complete books and overlapping booking dates."""
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

from app import account_identity, db
from test_cross_source_support import cold_reopen, register, withdraw

EPOCH = datetime(2040, 5, 31, 9, 10, 5)
FIELDS = "交易时间,本方账号,对方账号,借贷标志,交易金额,交易流水号,余额,币种"


def _id(index):
    return f"9902{index+601:012d}"


def _cents(n):
    return f"{n // 100}.{n % 100:02d}"


def _post(when, own, peer, delta, serial, end, currency="CNY"):
    return ",".join((str(when), own, peer, "贷" if delta > 0 else "借", _cents(abs(delta)), serial,
                     _cents(end) if end is not None else "", currency))


def _source(label, rows):
    return f"SYN-{label}.csv", ("\n".join([FIELDS, *rows]) + "\n").encode()


def _settled(case):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(case) is None


def _count(client, case):
    _settled(case)
    result = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    return result["flows"], {row["currency"]: row["amount"] for row in result["amount_totals"]}


# For the first three books the dates of the payments and receipts are shifted
# together. A shared date in the middle alone cannot prove that pair.
DAYS = [
    ((0, 3), (3, 6), ()), ((1, 8), (8, 15), ()), ((1, 10), (10, 19), ()),
    ((0, 4), (4,), ()), ((4,), (4, 8), ()), ((4,), (4,), (4,)),
    ((1, 4), (1, 4), (1, 4)), ((1, 18), (1,), (1,)), ((1,), (1, 18), (1,)),
]


def _day_book(index, side, days):
    book, other = _id(index * 2 + side), _id(index * 2 + 1 - side)
    balance, entries = 850_001, []
    for offset, day in enumerate([-43, *days, 45]):
        anchor = day in (-43, 45)
        delta = (231 + index * 2 + side) if anchor else (25103 + index) * (1 if side else -1)
        balance += delta
        entries.append(_post((EPOCH + timedelta(days=day)).date(), book,
                             _id(800) if anchor else other, delta, f"SYN-{side}-{index}-{offset}", balance))
    return entries


def test_overlapping_day(client, make_case, database):
    case = make_case("SYN day competition")
    originals = [_source(f"book{side}", [s for i, trial in enumerate(DAYS)
                                           for s in _day_book(i, side, trial[side])]) for side in range(2)]
    tickets = [register(client, case, source) for source in originals]
    expected = []
    amount = 0
    n = 0
    for i, (left, right, same) in enumerate(DAYS):
        remain = len(left) + len(right) - len(same)
        n += remain + 4
        amount += (25103 + i) * remain + 2 * (2 * 231 + 4 * i + 1)
        pending = 0 if same else remain
        expected.append(([(d, d) for d in same], pending))
    observed = _count(client, case)
    rows = db.q_raw("""select p.amount, p.trade_time paid, q.trade_time received
        from mirror_pairs z join flows p on p.case_id=z.case_id and p.id in (z.flow_id,z.kept_id)
            and p.self_account=p.payer_account
        join flows q on q.case_id=z.case_id and q.id in (z.flow_id,z.kept_id)
            and q.self_account=q.payee_account
        where z.case_id=? and z.flow_id<>z.kept_id and p.amount>100 order by p.amount,p.trade_time""", [case])
    joined, asked = defaultdict(list), defaultdict(int)
    for row in rows:
        joined[row["amount"]].append(tuple((row[key].date()-EPOCH.date()).days for key in ("paid", "received")))
    for row in db.q_raw("""select f.amount,count(distinct f.id) n from flows f join mirror_group_members m
                on f.case_id=m.case_id and f.id=m.flow_id join mirror_groups g on g.case_id=m.case_id and g.group_key=m.group_key
                where f.case_id=? and g.verdict is null and f.amount>100 group by f.amount""", [case]):
        asked[row["amount"]] = row["n"]
    comparison = [(joined[v], asked[v]) for v in (Decimal(_cents(25103 + i)) for i in range(len(DAYS)))]
    assert comparison == expected
    assert observed == (n, {"CNY": _cents(amount)})
    cold_reopen(database)
    assert _count(client, case) == observed
    assert withdraw(client, case, tickets[1]) == 200
    _settled(case)
    assert not db.q_raw("select 1 from mirror_pairs where case_id=? and flow_id<>kept_id", [case])


# In each example the receipt on day 5 may settle the earlier payment.
# Only the final record expressly names a different known ledger.
def test_unexplained_other_end(client, make_case):
    case = make_case("SYN intermediary")
    unexplained = ["", _id(901), _id(902), _id(100)]
    left, right = [], []
    for i, peer in enumerate(unexplained):
        rows = _day_book(i, 0, (-4 if i == 2 else 0, 5))
        parts = rows[1].split(",")
        parts[2] = peer
        rows[1] = ",".join(parts)
        left.extend(rows)
        right.extend(_day_book(i, 1, (5,)))
    # The known ledger is present under a separate name in this very case.
    right.extend(_day_book(50, 0, ()))
    register(client, case, _source("out", left))
    register(client, case, _source("in", right))
    observed = _count(client, case)
    paired = [str(r["amount"]) for r in db.q_raw("""select f.amount from flows f join mirror_pairs z
        on z.case_id=f.case_id and z.flow_id=f.id and z.flow_id<>z.kept_id
        where f.case_id=? order by f.amount""", [case])]
    assert paired == ["251.06"]
    assert observed[0] == 29


def test_a_chain_of_calendar_windows_stops_at_independent_evidence():
    from app.mirror_pairs import _day_challenges

    def entry(n, side):
        return dict(id=2*n + side, trade_time=EPOCH + timedelta(days=n*10), basis="unqualified")

    orphan = entry(0, 0)
    daily = [(entry(i, 0), entry(i, 1)) for i in range(1, 6)]
    paired = {r["id"] for p in daily for r in p}

    def veto(*, proved=0, reversal=False, displaced=False, blocked=()):
        rows = [row for pair in daily for row in pair]
        if not displaced:
            rows.append(orphan)
        return _day_challenges(daily, {"k": rows}, lambda r: "k", paired,
                               {orphan["id"]} if reversal else set(), set(blocked),
                               lambda a, b: a["id"] == proved)

    assert veto() == {2, 4, 6, 8, 10}
    assert veto(proved=6) == {2, 4}
    assert not veto(reversal=True)
    assert not veto(displaced=True)
    assert veto(displaced=True, blocked=[8], proved=6) == {8, 10}
    orphan["trade_time"] -= timedelta(days=1)
    assert not veto()
    orphan["basis"] = "utc"
    assert veto(proved=6) == {2, 4, 8, 10}
