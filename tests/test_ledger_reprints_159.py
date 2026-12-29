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


def _check_sources(case, truth, originals, *, descending=()):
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
    reverse = {hashlib.sha256(blob).hexdigest() for _, blob in descending}
    kept, members = defaultdict(set), defaultdict(set)
    for row in rows:
        book, number = divmod(row["source_row"] - 2, len(truth))
        if row["sha256"] in reverse:
            number = len(truth) - 1 - number
        members[number].add(row["id"])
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
    assert all(ids <= members[n] for n, ids in kept.items())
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


def _twice(serial):
    # The two debits share a time, amount and counterparty and both end at
    # exactly the same balance. The intervening refund requires BOTH.
    later = postings()[8:68]
    point = later[0][3] - later[0][2]
    return [(datetime(2040, 12, 1), later[0][1], delta, point + extra, ref)
            for delta, extra, ref in [(70003, 10001, "SYN-SEED"), (-10001, 0, serial),
                                      (10001, 10001, "SYN-RETURN"), (-10001, 0, serial)]] + later


@pytest.mark.parametrize("serial", ["", "SYN-BATCH-1"])
@pytest.mark.parametrize("descending", [False, True])
def test_returned_and_paid_again(client, make_case, database, serial, descending):
    case = make_case("SYN two identical debits")
    truth = _twice(serial)
    assert len(truth) == 64 and sum(abs(item[2]) for item in truth) == 1_908_655
    title, blob = carrier("A", truth)
    a = (title, blob.replace(b"20401201000000", b"2040-12-01"))
    b = carrier("B", truth[::-1] if descending else truth)

    def check(originals, cid=case):
        account_identity.ensure_all()
        assert account_identity.wait_idle(60) and account_identity.unread(int(cid)) is None
        _check_sources(cid, truth, originals, descending=[b] if descending else [])
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert (stats["flows"], stats["amount_totals"]) == (64, [{"currency": "CNY", "amount": "19086.55"}])

    first = register(client, case, a)
    check([a])
    register(client, case, b)
    check([a, b])
    if descending:
        cold_reopen(database)
        check([a, b])
        restored = import_package(client, exported(client, case)).raise_for_status().json()["case_id"]
        check([a, b], restored)
        assert withdraw(client, case, first) == 200
        check([b])
        register(client, case, a)
        check([b, a])


def test_matching_runs_needs_complete_agreeing_prints_and_an_outside_balance():
    from decimal import localcontext

    stamp = datetime(2041, 1, 1)

    def move(before, after, second=0):
        at = stamp + timedelta(seconds=second)
        return account_identity._Movement(_money(abs(after - before)), _money(after),
                                          1 if after > before else -1, at, at, "", (at, None))

    def read(left, right, *, opening=103, closing=109, last=13, reuse=False):
        rows, links = defaultdict(list), defaultdict(list)
        for n, seq in enumerate((left, right)):
            for i, leg in enumerate(seq):
                flow = 4 * n + (1 if i == 3 and reuse and n == 0 else i)
                if not links[flow]:
                    rows[leg].append((flow, OWN[n], "9902000000000013", OWN[n]))
                links[flow].append(((n, ""), last if n and i == 3 else 10 + i))
        return account_identity._matching_runs(rows.items(), opening, closing, links)

    a, b, c = move(103, 105), move(105, 103), move(105, 109)
    seq = [a, b, a, c]
    with localcontext() as ctx:
        ctx.prec = 1
        assert read(seq, seq[::-1]) == dict(enumerate([0, 1, 2, 3, 3, 2, 1, 0]))
        assert read(seq, seq, opening=None)
        assert read(seq, seq, closing=None)
        assert not read(seq, seq, opening=None, closing=None)
        assert not read(seq, seq, opening=102)
        assert not read(seq, seq, closing=110)
        assert not read(seq, seq, last=14)
        assert not read(seq, seq, reuse=True)
        assert not read(seq, seq[:2])
        assert not read(seq, [a, b, c, a])
        assert not read(seq, [a, b, a, c._replace(amount=_money(3))])
        assert not read([a, b, a], [a, b, a], closing=105)  # ambiguous orientation
        impossible = [a, b, a, move(105, 109, -1)]
        assert not read(impossible, impossible)


def test_distinct_prints_require_both_anchors_one_currency_and_no_reversal():
    from copy import deepcopy
    from decimal import localcontext

    from app.services.import_posting_overlap import _paid_again

    lines = [("贷", "10.00", "70.01"), ("借", "9.99", "60.02"), ("贷", "9.99", "70.01"),
             ("借", "9.99", "60.02"), ("贷", "0.03", "60.05")]
    rows = {}
    for pos, (kind, amount, balance) in enumerate(lines, 1):
        payer, payee = OWN if kind == "借" else OWN[::-1]
        rows[pos] = dict(trade_time="2041-01-01", self_account=OWN[0], payer_account=payer,
                         payee_account=payee, amount=amount, balance=balance, currency="CNY")
    plan = {"records": [dict(member_path="a", record_no=i, source_row=i + 1) for i in rows],
            "mapping_evidence": [dict(member_path="a", field="balance", column="余额")]}

    def proves(*, row=None, detail=None, held=(), index=3, record=None):
        data = deepcopy(plan)
        data["records"][index - 1].update(details=detail, **(record or {}))
        source = {**rows, index: {**rows[index], **(row or {})}}
        return _paid_again(data, source, [2, 4], held)

    with localcontext() as ctx:
        ctx.prec = 1
        assert proves()
        assert _paid_again(plan, {6 - n: r for n, r in rows.items()}, [2, 4], set())
        assert not _paid_again(plan, rows, [1, 3], set())
        assert not _paid_again(plan, rows, [3, 5], set())
        for value in ("USD", None, ""):
            assert not proves(row={"currency": value})
        for key, value in (("amount", "10.00"), ("balance", None), ("payer_account", OWN[0]),
                           ("trade_time", "2041-01-02"), ("trade_time_utc", "2041-01-01"),
                           ("self_account", OWN[1])):
            assert not proves(row={key: value})
        for index in range(1, 6):
            assert not proves(index=index, row={"balance": "70.02"})
            assert not proves(index=index, record={"member_path": "b"})
            assert not proves(index=index, record={"source_row": 100})
            assert not proves(index=index, detail={"source_book_kind": "liability"})
            assert not proves(index=index, detail={"reversal_role": "reversal"})
            assert not proves(held={index})
        plan["mapping_evidence"][0]["column"] = "可用余额"
        assert not proves()


def test_matching_a_paid_again_row_must_bind_the_right_visit_in_every_print():
    from app.services.import_posting_overlap import _key, _same_visits

    a, b = OWN

    def leg(own, peer, amount, after):
        return dict(trade_time="2040-01-01", amount=Decimal(amount), balance=Decimal(after),
                    currency="CNY", self_account=a, payer_account=own, payee_account=peer)

    rows = dict(enumerate([leg(b, a, "10", "20"), leg(a, b, "5", "15"), leg(b, a, "5", "20"),
                           leg(a, b, "5", "15"), leg(b, a, "7", "22")], 1))

    def links(*orders):
        history = defaultdict(list)
        for source, order in enumerate(orders):
            for n, fid in enumerate(order):
                if fid:
                    row = rows[fid]
                    history[_key(row)].append((fid, row, source, "", None, n + 3, False))
        return _same_visits([2, 4], rows, history)

    expected = {2: {2}, 4: {4}}
    empty = {2: set(), 4: set()}
    assert links([5, 4, 3, 2, 1]) == expected
    assert links([1, 2, 3, 4, 5], [5, 4, 3, 2, 1]) == expected
    assert links([1, 2, 3, 4, 5], [5, 2, 3, 4, 1]) == empty
    assert links([1, 2, 3, 2, 5]) == empty
    assert links([1, 2, 0, 3, 4, 5]) == empty
    assert links([1, 2, 3, 4, 5], [2, 4]) == empty


def test_case_comparison_uses_the_last_cent_even_under_low_precision(monkeypatch):
    from decimal import localcontext

    monkeypatch.setattr(account_identity, "_covered_balances", lambda case: set())
    from contextlib import nullcontext
    monkeypatch.setattr(account_identity.comparison_keys, "reading", lambda case: nullcontext())
    end = Decimal("845771243.73")
    start = Decimal("845771243.72")
    moment = datetime(2040, 1, 1)
    item = account_identity._Movement(Decimal("0.01"), end, 1, moment, moment, "SYN", (moment, None))

    def compared(*args, **kwargs):
        assert account_identity._before(item) == start
        return {}, {}, []

    monkeypatch.setattr(account_identity, "_joined", compared)
    monkeypatch.setattr(account_identity, "_leg_folds", compared)
    with localcontext() as ctx:
        ctx.prec = 5
        account_identity._compared(1)
        assert ctx.prec == 5
