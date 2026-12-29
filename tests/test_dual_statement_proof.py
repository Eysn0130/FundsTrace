"""A synthetic statement, its physical rows and the limits of a complete run."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from hashlib import sha256

import pytest

from app import account_identity, db, listed_books, same_side_pairs
from benchmarks import upgrade_books as books
from test_cases import exported, import_package
from test_cross_source_support import cold_reopen, register, withdraw
from test_export_integrity import records, workbook


def truth():
    """Independent signed cents, including the two visits to 22400.00."""
    result, current = [], 2_000_000
    for i in range(44):
        if i < 8:
            day = i // 2 if i < 6 else 5
            stamp = datetime(2025, 12, 20) + timedelta(days=day)
            move = (-120 if i == 6 else 120) if i >= 6 else (-100 - day if i % 2 else 900 + day)
        else:
            cycle = i - 8
            stamp = datetime(2026, 1, 2, 10, 0, 7) + timedelta(seconds=18007 * cycle)
            price = 37 + 13 * cycle
            move = -price if cycle % 2 else price + 5 * (cycle % 4 == 0)
        current += 100 * move
        serial = "" if i in (1, 3, 5, 15, 17, 19) else "SYN-R-" + str(71003 + 7919 * i)
        result.append((stamp, 1 if move > 0 else -1, Decimal(abs(move)), Decimal(current)/100,
                       "CNY", books.COUNTERS[i % 6], serial))
    assert sum(v[2] for v in result) == 12813 and result[-1][3] == 22211
    return result


def test_order_complete_in_both_directions():
    original = truth()
    assert [(at, peer, "借" if way == -1 else "贷", amount, balance, ref)
            for at, way, amount, balance, _, peer, ref in original] == books._statement()
    with localcontext() as ctx:
        ctx.prec = 3
        assert listed_books._complete(original)
        assert listed_books._complete(original[::-1])
    for modified in (
        [*original[:1], *original[2:]],
        [*original[:3], original[2], *original[3:]],
        [*original[:6], original[7], original[6], *original[8:]],
        [(*v[:5], "SYN wages", v[-1]) if v[1] > 0 else v for v in original],
        [(*v[:-1], "-") for v in original],
        [(*v[:-1], "SYN one batch") for v in original],
        [(*v[:4], "USD" if i == 17 else "CNY", *v[5:]) for i, v in enumerate(original)],
        [(*v[:3], Decimal("0.00"), *v[4:]) for v in original],
        [(v[0].replace(hour=0, minute=0, second=0), *v[1:]) for v in original],
        [(*v[:3], v[3]+Decimal("0.01") if i == 19 else v[3], *v[4:]) for i, v in enumerate(original)],
    ):
        assert not listed_books._complete(modified)


def _check(case, client, originals, *, inspect_export=False, long=False):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    assert account_identity.unread(int(case)) is None
    expected = truth()
    if long:
        expected = [(*v[:-1], "SYN-R-" + str(7100300017 + 77919011*i) if v[-1] else "")
                    for i, v in enumerate(expected)]
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert (stats["flows"], stats["funds"]["count"], stats["amount_totals"]) == (
        44, {"lower": 0, "upper": 44}, [{"currency":"CNY", "amount":"12813.00"}])
    assert same_side_pairs.undecided_count(int(case)) == 0
    [ledger] = db.q_raw("select member,ledger from ledger_identities where case_id=?", [case])
    assert set(ledger.values()) == {books.ACCOUNT, books.THIRD}
    data = db.q_raw("""select s.source_id,s.sha256,r.source_row,f.id,f.trade_time,f.payer_account,f.payee_account,
                     f.amount, f.balance, f.currency, f.self_account, f.trade_no, coalesce(m.kept_id,f.id) kept
                 from flow_sources l join import_source_operations op using(case_id,source_id)
                 join import_sources s using(case_id,source_id)
                 join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
                 join flows f on f.case_id=l.case_id and f.id=l.flow_id
                 left join fact_fold_members m on m.case_id=l.case_id and m.flow_id=l.flow_id
                 where l.case_id=? and op.active""", [case])
    original = {v["source_id"]:v["sha256"] for v in data}
    assert Counter(original.values()) == Counter(sha256(payload).hexdigest() for _,payload in originals)
    assert Counter((v["source_id"], v["source_row"]) for v in data) == Counter(
        (key, row) for key in original for row in range(2,90))
    observations, keep, used = {}, {}, defaultdict(set)
    for item in data:
        section, i = divmod(item["source_row"] - 2, 44)
        at, way, amount, balance, unit, peer, ref = expected[i]
        own = (books.ACCOUNT, books.THIRD)[section]
        ends = (own, peer) if way < 0 else (peer, own)
        assert (item["trade_time"], item["self_account"], item["payer_account"], item["payee_account"],
                item["amount"], item["balance"], item["currency"], item["trade_no"] or "") == (
                    at, own, *ends, amount, balance, unit, ref)
        assert observations.setdefault(item["id"], (i, own, *ends)) == (i, own, *ends)
        assert keep.setdefault(item["kept"], i) == i
        used[i].add(item["id"])
    assert len(observations) == stats["funds"]["observation_count"]
    assert sorted(keep.values()) == list(range(44))
    assert all(key in used[i] for key, i in keep.items())
    assert set(observations) == {x["id"] for x in db.q_raw("select id from flows where case_id=?", [case])}
    if not inspect_export:
        return
    client.post("/api/track", json={"case_id": case, "flow_ids": sorted(observations)}).raise_for_status()
    graph = client.get("/api/graph", params={"case_id":case}).raise_for_status().json()
    assert graph["ledgers_unread"] is None and not graph["same_side_pending"]
    own = ledger["ledger"]
    edges = defaultdict(list)
    for _, way, amount, _, _, peer, _ in expected:
        edges[(own, peer) if way < 0 else (peer, own)].append(amount)
    assert {v["account"] for v in graph["nodes"]} == {own, *books.COUNTERS}
    assert sorted((v["source"], v["target"], v["cnt"], Decimal(v["total"])) for v in graph["edges"]) == sorted(
        (a, b, len(amounts), sum(amounts)) for (a,b),amounts in edges.items())
    book = workbook(client, case)
    raw = records(book["原始账簿观察"])
    assert Counter(int(row["原流水ID"]) for row in raw) == Counter(observations.keys())
    for item in raw:
        i, member, payer, payee = observations[int(item["原流水ID"])]
        at, _, price, balance, unit, _, ref = expected[i]
        assert (item["本方账号"], item["付款账号"], item["收款账号"], item["币种"],
                Decimal(str(item["观察金额"])), Decimal(str(item["本方原余额"])), item["原流水号"] or "") == (
                    member, payer, payee, unit, price, balance, ref)
        assert str(item["交易时间"]) == str(at)
    effective = records(book["追踪流水"])
    assert Counter(int(row["流水ID"]) for row in effective) == Counter(keep.keys())
    for item in effective:
        i = keep[int(item["流水ID"])]
        at, way, price, _, unit, peer, _ = expected[i]
        assert (str(item["交易时间"]), item["币种"], Decimal(str(item["交易金额"]))) == (str(at), unit, price)
        assert (item["付款账号"], item["收款账号"]) == ((own, peer) if way < 0 else (peer, own))


@pytest.mark.parametrize("long", [False, True])
def test_two_numbers_all_positions_and_views(client, make_case, database, long):
    case = make_case()
    a, b, c = books._exports(books.extended() if long else books._statement())
    first = register(client, case, c)
    _check(case, client, [c], long=long)
    second = register(client, case, a)
    third = register(client, case, b)
    _check(case, client, [c, a, b], long=long, inspect_export=True)
    cold_reopen(database)
    _check(case, client, [c, a, b], long=long)
    restored = import_package(client, exported(client, case)).raise_for_status().json()["case_id"]
    _check(restored, client, [c, a, b], long=long, inspect_export=True)
    assert withdraw(client, case, second) == 200
    _check(case, client, [c, b], long=long)
    assert withdraw(client, case, first) == 200
    _check(case, client, [b], long=long)
    assert withdraw(client, case, third) == 200
    assert not db.q_raw("select 1 from flow_sources where case_id=?", [case])
    register(client, case, a)
    _check(case, client, [a], long=long, inspect_export=True)


def _extra(serial):
    return ("SYN-later.csv", ("交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,币种,交易流水号\n"
                              f"2026-06-04 14:12:17,6226000102300011,合成甲,6226000102300012,合成乙,贷,17.51,831.77,CNY,{serial}\n").encode())


def test_late_use_of_same_reference_by_another_ledger(client, make_case, database, monkeypatch):
    from app.services import imports

    case = int(make_case())
    first = books._exports(books._statement())[0]
    register(client, case, first)
    _check(case, client, [first])
    with monkeypatch.context() as missing:
        missing.setattr(imports, "source_is_available", lambda *args: False)
        joined, _, folds = account_identity._compared(case)
        assert not joined and not folds
    # The additional posting also bears the very first printed reference,
    # under another own number on an unrelated amount and day. Its actual
    # amount must remain in the total, even while the older proof is open.
    later = register(client, case, _extra("SYN-R-71003"))
    for _ in range(2):
        account_identity.ensure_all()
        assert account_identity.wait_idle(60) and account_identity.unread(case) is None
        stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
        assert stats["funds"]["observation_count"] == 89
        assert stats["flows"] == 89
        assert same_side_pairs.undecided_count(case) == 44
        pending = db.q_raw("""select p.group_key,u.source_row first_,v.source_row second_,relation,judged
                from same_side_group_pairs p
                join flow_sources a on a.case_id=p.case_id and a.flow_id=p.left_id
                join flow_sources b on b.case_id=p.case_id and b.flow_id=p.right_id
                join import_records u on u.case_id=p.case_id and u.source_id=a.source_id and u.record_no=a.source_row
                join import_records v on v.case_id=p.case_id and v.source_id=b.source_id and v.record_no=b.source_row
                where p.case_id=?""", [case])
        assert len({row["group_key"] for row in pending}) == 44
        assert sorted((*sorted((row["first_"], row["second_"])), row["relation"], row["judged"])
                      for row in pending) == [(i, i+44, "statement", None) for i in range(2, 46)]
        assert stats["amount_totals"] == [{"currency":"CNY", "amount":"25643.51"}]
        assert not db.q_raw("select member from ledger_identities where case_id=?", [case])
        cold_reopen(database)
    assert withdraw(client, case, later) == 200
    _check(case, client, [first])


def _settled(case):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    assert account_identity.unread(int(case)) is None


def _answer(client, case, verdict, expect=None):
    _settled(case)
    key, = db.q_raw("""select p.group_key from same_side_group_pairs p
               join flow_sources a on a.case_id=p.case_id and a.flow_id=p.left_id
               join flow_sources b on b.case_id=p.case_id and b.flow_id=p.right_id
               where p.case_id=? and least(a.source_row,b.source_row)=1
                  and greatest(a.source_row,b.source_row)=45""", [case])
    group = key["group_key"]
    page = client.get(f"/api/v1/cases/{case}/same-side-groups/{group}/pairs").raise_for_status().json()
    [pair] = page["items"]
    assert pair["relation"] == "statement" and pair["judged"] == expect
    assert pair["withdrawable"] is (expect is not None)
    assert sorted(pair[k]["source_row"] for k in ("left", "right")) == [2, 46]
    assert all(pair[k]["amount"] == "900.00" and pair[k]["currency"] == "CNY" for k in ("left", "right"))
    if verdict is not None:
        revision = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()["analysis_revision"]
        response = client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
            "group_key": group, "member_ids": [pair[k]["id"] for k in ("left", "right")],
            "analysis_revision": revision, "verdict": verdict})
        assert response.status_code == 200


@pytest.mark.parametrize("verdict", ["separate", "same"])
def test_statement_decision_restore_and_revocation(client, make_case, database, verdict):
    case = int(make_case())
    first = books._exports(books._statement())[0]
    extra = _extra("ＳＹＮ－Ｒ－７１００３")
    later = register(client, case, extra)
    register(client, case, first)
    _answer(client, case, verdict)
    cold_reopen(database)
    _answer(client, case, None, verdict)
    assert withdraw(client, case, later) == 200
    _answer(client, case, None, verdict)
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    expected = (87, "24726.00") if verdict == "same" else (88, "25626.00")
    assert (stats["flows"], stats["amount_totals"][0]["amount"]) == expected
    assert same_side_pairs.undecided_count(case) == 43
    restored = int(import_package(client, exported(client, case)).raise_for_status().json()["case_id"])
    _answer(client, restored, "open", verdict)
    _check(restored, client, [first])
    _answer(client, case, None, verdict)
    register(client, case, extra)
    _answer(client, case, None, verdict)
