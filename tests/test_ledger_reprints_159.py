"""Counts and original support for independent synthetic movements."""
import hashlib
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import account_identity, db, same_side_pairs
from test_cases import exported, import_package
from test_cross_source_support import cold_reopen, register, withdraw

OWN = ("9901000000000101", "9901000000000226")
COLUMNS = "交易时间 本方账号 本方户名 对方账号 对方户名 借贷标志 交易金额 余额 币种 交易流水号 摘要 IP地址 商户名称".split()
NUMBERLESS = {1, 3, 5, 15, 17, 19}


def postings():
    """One signed ledger in cents. A receipt and payment share each of the first three dates."""
    day = datetime(2041, 1, 1)
    changes = [(day + timedelta(days=i), value) for i in range(3) for value in (90000 + i, -10000 - i)]
    changes.extend((day + timedelta(days=5), value) for value in (-12000, 12000))
    changes.extend((day + timedelta(days=12, hours=5 * i, seconds=7 * i + 7),
                    (1 if i % 2 == 0 else -1) * (3773 + 1131 * (i % 53))) for i in range(151))
    balance = 2_000_000
    result = []
    for i, (stamp, delta) in enumerate(changes):
        balance += delta
        other = f"99020000000{i % 6 + 10000}"
        result.append((stamp, other, delta, balance, "" if i in NUMBERLESS else f"SYN-L-{80130001 + 7919 * i}"))
    return result


def _price(cents):
    return f"{cents // 100}.{cents % 100:02}"


def carrier(label, truth, *, windows=False):
    form = "%Y%m%d%H%M%S" if label == "A" else "%Y-%m-%d %H:%M:%S"
    rows = [COLUMNS]
    for own in OWN:
        for i, (at, other, delta, balance, serial) in enumerate(truth):
            note = "代付" if label == "A" and not serial else "转账"
            rows.append([at.strftime(form), own, "合成甲", other, "合成乙", "贷" if delta > 0 else "借",
                         _price(abs(delta)), _price(balance), "CNY", serial,
                         note, f"192.0.2.{i % 10 + 1}", "合成商户"])
    end = "\r\n" if windows else "\n"
    return f"SYN-{label}.csv", (end.join(",".join(row) for row in rows) + end).encode("utf-8")


def _money(cents):
    return Decimal(_price(cents))


def _check_sources(case, truth, originals):
    """Check every printed occurrence, including two uploads of the very same bytes."""
    expected = Counter(hashlib.sha256(blob).hexdigest() for _, blob in originals)
    rows = db.q_raw("""
        select s.source_id, i.sha256, r.source_row, f.id, f.trade_time, f.self_account, f.payer_account,
               f.payee_account, f.amount, f.balance, f.currency, f.trade_no, coalesce(z.kept_id,f.id) as kept
          from flow_sources s
          join import_source_operations op on s.case_id=op.case_id and s.source_id=op.source_id and op.active
          join import_sources i on i.case_id=s.case_id and i.source_id=s.source_id
          join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
          join flows f on f.case_id=s.case_id and f.id=s.flow_id
          left join same_side_folds z on z.case_id=f.case_id and z.flow_id=f.id
         where s.case_id=? order by s.source_id,r.source_row""", [case])
    digests = {row["source_id"]: row["sha256"] for row in rows}
    assert Counter(digests.values()) == expected
    assert Counter((row["source_id"], row["source_row"]) for row in rows) == Counter(
        (source, offset + 2) for source in digests for offset in range(len(OWN) * len(truth)))
    kept = defaultdict(set)
    for row in rows:
        book, number = divmod(row["source_row"] - 2, len(truth))
        stamp, other, delta, balance, serial = truth[number]
        own = OWN[book]
        ends = (other, own) if delta > 0 else (own, other)
        assert (row["trade_time"], row["self_account"], row["payer_account"], row["payee_account"],
                row["amount"], row["balance"], row["currency"]) == (
                    stamp, own, *ends, _money(abs(delta)), _money(balance), "CNY")
        assert (row["trade_no"] or "") == serial
        kept[number].add(row["kept"])
    observed = {row["id"] for row in rows}
    assert {row["id"] for row in db.q_raw("select id from flows where case_id=?", [case])} == observed
    assert all(ids <= observed for ids in kept.values())
    # A missing posting and a repeat can cancel out in both the count and total.
    assert len(kept) == len(truth)
    assert {n: len(ids) for n, ids in kept.items() if len(ids) != 1} == {}
    assert len(set().union(*kept.values())) == len(truth)
    return sorted(observed)


def _check(client, case, originals):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
    truth = postings()
    assert len(truth) == 159 and sum(abs(item[2]) for item in truth) == 5_130_455
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    # One book establishes its postings, with no independent confirmation of an economic event.
    assert (stats["flows"], stats["funds"]["count"], stats["amount_totals"]) == (
        159, {"lower": 0, "upper": 159}, [{"currency": "CNY", "amount": "51304.55"}])
    assert same_side_pairs.undecided_count(int(case)) == 0
    [identity] = db.q_raw("select member,ledger from ledger_identities where case_id=?", [case])
    assert {identity["member"], identity["ledger"]} == set(OWN)
    assert db.q_raw("select verdict from ledger_identity_pairs where case_id=?", [case]) == [{"verdict": "same"}]
    observed = _check_sources(case, truth, originals)
    assert len(observed) == stats["funds"]["observation_count"]
    assert client.post("/api/track", json={"case_id": case, "flow_ids": observed}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()
    assert graph["ledgers_unread"] is None and not graph["same_side_pending"]
    assert {node["account"] for node in graph["nodes"]} == {identity["ledger"], *(item[1] for item in truth)}
    edges = defaultdict(list)
    for _, other, delta, *_ in truth:
        pair = (other, identity["ledger"]) if delta > 0 else (identity["ledger"], other)
        edges[pair].append(abs(delta))
    assert sorted((edge["source"], edge["target"], edge["cnt"], edge["total"]) for edge in graph["edges"]) == sorted(
        (a, b, len(items), _price(sum(items))) for (a, b), items in edges.items())


@pytest.mark.parametrize("order", ["AB", "BA"])
def test_book_reprints(client, make_case, database, order):
    case = make_case("SYN reprinted ledger")
    a, b = (carrier(which, postings()) for which in order)
    first = register(client, case, a)
    _check(client, case, [a])
    second = register(client, case, b)
    _check(client, case, [a, b])
    cold_reopen(database)
    _check(client, case, [a, b])
    again = carrier(order[1], postings(), windows=True)
    crlf = register(client, case, again)
    _check(client, case, [a, b, again])
    identical = register(client, case, a)
    _check(client, case, [a, b, again, a])
    restored = import_package(client, exported(client, case)).raise_for_status().json()["case_id"]
    _check(client, restored, [a, b, again, a])
    for source, remaining in ((first, [b, again, a]), (second, [again, a]), (identical, [again])):
        assert withdraw(client, case, source) == 200
        _check(client, case, remaining)
    assert withdraw(client, case, crlf) == 200
    cold_reopen(database)
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    for table in ("flows", "flow_sources", "same_side_folds", "ledger_identities", "ledger_leg_folds"):
        assert not db.q_raw(f"select 1 from {table} where case_id=?", [case])
    register(client, case, b)
    _check(client, case, [b])
    _check(client, restored, [a, b, again, a])


def test_balance_path_needs_one_continuous_visit_in_clock_order():
    from decimal import localcontext

    start = datetime(2041, 1, 1)

    def move(before, after, second=0):
        stamp = start + timedelta(seconds=second)
        return account_identity._Movement(_money(abs(after - before)), _money(after),
                                          1 if after > before else -1, stamp, stamp, "", (stamp, None))

    large = 10**17
    a, b = move(large, large + 1), move(large + 1, large + 3)
    with localcontext() as ctx:
        ctx.prec = 5
        assert account_identity._single_pass([b, a])
        for rest in ([move(large + 3, large)], [move(large, large + 3)], [move(large + 5, large + 3)],
                     [move(1, 2)], [move(1, 2), move(2, 1)], [a._replace(balance=None)]):
            assert not account_identity._single_pass([a, b, *rest])
    assert not account_identity._single_pass([move(1, 2, 7), move(2, 3, 4)])
    assert not account_identity._single_pass([move(1, 2), move(2, 1)])
