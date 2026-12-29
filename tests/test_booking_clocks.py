"""Synthetic registration proofs for bank clocks and competing postings."""
from collections import defaultdict
from datetime import datetime, timedelta

import pytest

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


# Every row is a separate book. Dollar and yuan amounts use the same digits.
# Expected tuple = (distinct postings, unresolved pairs). Neither overlap
# nor a matching booking time alone establishes a payment.
CLOCKS = [
    (41, "same", "same", (1, 0)), (41, "same", "absent", (2, 1)),
    (41, "absent", "same", (2, 1)), (41, "other", "same", (2, 1)),
    (41, "same", "other", (2, 1)), (41, "other", "other", (2, 0)),
    (41, "absent", "absent", (2, 1)), (5400, "absent", "absent", (2, 0)),
    (86400, "same", "same", (2, 0)), (86399, "same", "same", (1, 0)),
    (0.137, "absent", "absent", (1, 0)), (41, "same", "same", (1, 0)),
    (41, "short", "sole", (2, 1)), (41, "different", "sole", (2, 0)),
    (41, "counter", "same", (2, 1)), (41, "batch", "same", (2, 1)),
]


def _ticked(index, variant):
    shift, serial, balance, _ = CLOCKS[index]
    own, peer = _id(80+index), _id(600+index)
    unit = "USD" if index == 11 else "CNY"
    entries = []
    amount = 3701 + (0 if index == 11 else index)
    # Two independent boundary observations in each file surround the
    # challenge. An isolated balance in a multirow sheet proves no movement.
    point = 100003+index+(variant if balance == "other" else 0)
    issued = 98760512376631 + index*39916801

    def identifier(position):
        if serial == "counter":
            return str(8800010100+position)
        if serial == "batch":
            return "877637461231931"
        if serial == "different" and not position:
            return f"SYN-Q{index}T{variant}"
        if serial == "short" and not position:
            return f"SYN-Q{index}"
        if serial == "absent" and not position:
            return ""
        return str(issued + 653189*position + (variant*10777 if position or serial == "other" else 0))

    for part in (-1, 0, 1):
        if part:
            delta = 400+index*4+variant*2+part
            end = None if balance == "sole" else point+(amount if part == -1 else delta)
            entries.append(_post(EPOCH + timedelta(days=part*5, seconds=variant), own, peer,
                                 delta, identifier(part), end, unit))
        else:
            ref = identifier(part)
            end = None if balance == "absent" else point
            entries.append(_post(EPOCH+timedelta(seconds=shift*variant), own, peer, -amount, ref, end, unit))
    return entries


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_offset_clocks(client, make_case, database, order):
    case = make_case("SYN offset")
    files = [_source(f"offset{side}", [row for i in range(len(CLOCKS)) for row in _ticked(i, side)]) for side in order]
    tickets = [register(client, case, source) for source in files]
    observed = _count(client, case)
    by_book = {r["own"]: (r["kept"], r["pending"]) for r in db.q_raw("""
        select f.self_account as own,count(distinct coalesce(s.kept_id,f.id)) as kept,count(distinct p.right_id) as pending
          from flows f left join same_side_folds s on f.case_id=s.case_id and f.id=s.flow_id
          left join same_side_group_pairs p on p.case_id=f.case_id and p.left_id=f.id and p.judged is null
         where f.case_id=? and f.amount>20 group by f.self_account""", [case])}
    actual = [by_book.get(_id(80+i)) for i in range(len(CLOCKS))]
    assert actual == [trial[-1] for trial in CLOCKS]
    totals = defaultdict(int)
    for i, (*_, (count, _)) in enumerate(CLOCKS):
        totals["USD" if i == 11 else "CNY"] += (3701+(0 if i == 11 else i))*count + 4*(401+4*i)
    assert observed == (4*len(CLOCKS)+sum(t[-1][0] for t in CLOCKS), {u: _cents(v) for u, v in totals.items()})
    cold_reopen(database)
    assert _count(client, case) == observed
    assert withdraw(client, case, tickets[0]) == 200
    _settled(case)
    assert not db.q_raw("select 1 from same_side_group_pairs where case_id=?", [case])


def _pages(client, case):
    result = []
    for r in db.q_raw("select group_key from same_side_groups where case_id=? order by group_key", [case]):
        page = client.get(f"/api/v1/cases/{case}/same-side-groups/{r['group_key']}/pairs",
                          params={"limit": 20}).raise_for_status().json()
        assert page["total"] == len(page["items"])
        for item in page["items"]:
            assert item["relation"] == "clock"
            assert all(item[k]["amount"] == "37.01" and item[k]["currency"] == "CNY" for k in ("left", "right"))
            result.append((r["group_key"], item))
    return result


def _judge(client, case, pages, verdict, names):
    [answer] = [(group, [item[key]["id"] for key in ("left", "right")]) for group, item in pages
                if {item[key]["source_file"] for key in ("left", "right")} == set(names)]
    revision = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()["analysis_revision"]
    response = client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
        "group_key": answer[0], "member_ids": answer[1], "analysis_revision": revision, "verdict": verdict})
    assert response.status_code == 200, response.text


def test_a_competing_export_and_a_judgment_survive_reopen_restore_and_withdrawal(client, make_case, database):
    from test_cases import import_package

    case = make_case("SYN disputed clocks")
    a, b = (_source(f"pair{i}", _ticked(0, i)) for i in (0, 1))
    third = _ticked(0, 2)
    cells = third[1].split(",")
    cells[6] = ""
    third[1] = ",".join(cells)
    extra = _source("alternative", third)
    for source in (a, b):
        register(client, case, source)
    assert _count(client, case) == (5, {"CNY": "53.05"})
    assert not _pages(client, case)
    more = register(client, case, extra)
    assert _count(client, case) == (9, {"CNY": "135.15"})
    pages = _pages(client, case)
    assert len(pages) == 3 and all(item["judged"] is None for _, item in pages)
    assert {item[k]["source_file"] for _, item in pages for k in ("left", "right")} == {a[0], b[0], extra[0]}
    assert all(item[k]["source_row"] == 3 for _, item in pages for k in ("left", "right"))
    names = (a[0], b[0])
    _judge(client, case, pages, "separate", names)
    cold_reopen(database)
    assert withdraw(client, case, more) == 200
    assert _count(client, case) == (6, {"CNY": "90.06"})
    [(_, held)] = _pages(client, case)
    assert held["judged"] == "separate" and held["withdrawable"]
    exported = client.get(f"/api/cases/{case}/export").raise_for_status().content
    restored = import_package(client, exported).raise_for_status().json()["case_id"]
    assert _count(client, restored) == (6, {"CNY": "90.06"})
    _judge(client, restored, _pages(client, restored), "open", names)
    assert _count(client, restored) == (5, {"CNY": "53.05"})
    assert not _pages(client, restored)
    # Original case still has its own decision when the competitor returns.
    register(client, case, extra)
    assert _count(client, case) == (9, {"CNY": "135.15"})
    pages = _pages(client, case)
    assert len(pages) == 3 and sum(item["judged"] == "separate" for _, item in pages) == 1


def _distinctions(case, truth):
    actual = {row["own"]: (row["n"], row["pending"]) for row in db.q_raw("""
        select f.self_account as own, count(distinct coalesce(m.kept_id,f.id)) as n,
               count(distinct (p.left_id,p.right_id)) filter(where p.left_id is not null) as pending
          from flows f
          left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id
          left join same_side_group_pairs p on p.case_id=f.case_id and p.left_id=f.id and p.judged is null
         where f.case_id=? group by 1""", [case])}
    return {label: actual.get(key) for key, label in truth.items()}


def test_back_and_forth_clocks(client, make_case):
    case = make_case("SYN boundaries")
    truth = {}
    expected = {}
    tables = [[], []]
    totals = defaultdict(int)
    early = EPOCH.replace(hour=23, minute=59, second=59)
    later = early + timedelta(seconds=1)

    def add(label, count, pending, *, start=EPOCH, end=None, real=True, balance=True, reverse=False,
            unit="CNY", different_party=False, returned="", zero=False, suffix=""):
        offset = len(truth)
        own = _id(300+offset)
        peer = _id(700+offset)
        truth[own] = label
        expected[label] = count, pending
        number = str(911771137634889 + offset * 7919713) if real else ""
        value = 2505 + offset
        after = (0 if zero else 77653+offset) if balance else None
        other = _id(900+offset) if different_party else peer
        when = end or start+timedelta(seconds=61)
        tables[0].append(_post(str(start)+suffix, own, peer, -value, number, after))
        tables[1].append(_post(str(when)+suffix, own, other, value if reverse else -value, number, after, unit))
        if returned:
            tables[0].append(_post(start+timedelta(seconds=25), own, peer, value, "", 77653+offset+value, returned))
            totals[returned] += value
        totals["CNY"] += value
        if count > (1+bool(returned)):
            totals[unit] += value

    add("late", 1, 0, start=early, end=later)
    add("near midnight", 2, 1, start=early, end=later, real=False, balance=False)
    add("date in the next statement", 2, 0, start=early, end=later.date())
    add("day without proof", 2, 0, start=early, end=later.date(), real=False, balance=False)
    add("offset", 1, 0, start=early, end=later, suffix="+00:00")
    add("boundary", 2, 1, end=EPOCH+timedelta(seconds=900), real=False, balance=False)
    add("outside", 2, 0, end=EPOCH+timedelta(seconds=901), real=False, balance=False)
    add("credit", 2, 0, reverse=True)
    add("unit", 2, 0, unit="USD")
    add("return", 3, 1, returned="CNY")
    add("other return", 2, 0, returned="USD")
    add("contradiction", 2, 1, different_party=True)
    add("different party", 2, 0, different_party=True, real=False)
    add("zero", 2, 1, zero=True)
    for index, table in enumerate(tables):
        register(client, case, _source(f"edge{index}", table))
    money = _count(client, case)
    actual = _distinctions(case, truth)
    changes = {k: v for k, v in actual.items() if v != expected[k]}
    assert not changes
    assert money == (sum(x[0] for x in expected.values()), {u: _cents(c) for u, c in totals.items()})


def _burst(index, size, step, shift):
    own = _id(1650 + index)
    cells = [_post(EPOCH+timedelta(seconds=shift+step*x), own, _id(1700+index), -1234, "", None)
             for x in range(size)]
    return cells


@pytest.mark.parametrize("runs,widths,count,money_expected", [
    ([(37, 0), (71, 1)], (37, 41), 186, "2295.24"),
    ([(260, 0), (600, 0), (300, 1)], (260, 600, 41), 2061, "25432.74"),
], ids=["small", "large"])
def test_dense_clock_review(client, make_case, database, runs, widths, count, money_expected):
    case = make_case("SYN clock runs")
    for side in (0, 1):
        rows = [line for i, (n, step) in enumerate(runs) for line in _burst(i, n, step, side*41)]
        register(client, case, _source(f"dense{side}", rows))
    money = _count(client, case)
    review = db.q_raw("""
        select f.self_account as own, min(g.group_key) as k, count(*) as members, min(g.flow_id) as first_id,
               count(distinct g.group_key) as groups
        from same_side_group_members g join flows f on f.case_id=g.case_id and f.id=g.flow_id
        where g.case_id=? group by 1 order by 1""", [case])
    assert money == (count, {"CNY": money_expected})
    assert [(r["members"], r["groups"]) for r in review] == [(2*n, 1) for n in widths]
    for item, width in zip(review, widths):
        url = f"/api/v1/cases/{case}/same-side-groups/{item['k']}/pairs"
        for offset, size in ((0, 20), (width*width-2, 2)):
            params = {"offset": offset, "limit": 20, "anchor": item["first_id"]}
            page = client.get(url, params=params).raise_for_status().json()
            assert page["total"] == width*width and len(page["items"]) == size
            for pair in page["items"]:
                assert pair["relation"] == "clock" and pair["judged"] is None
                assert pair["left"]["source_file"] != pair["right"]["source_file"]
                if not offset:
                    assert str(item["first_id"]) in (pair["left"]["id"], pair["right"]["id"])

    if widths[0] == 37:
        # Answer one dense group, keeping the other one open.
        group = review[0]["k"]
        ids = [str(r["flow_id"]) for r in db.q_raw("""
            select flow_id from same_side_group_members where case_id=? and group_key=? order by 1""", [case, group])]
        for verdict, expected in (("separate", "separate"), ("open", None)):
            revision = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()["analysis_revision"]
            client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
                "group_key": group, "verdict": verdict, "analysis_revision": revision,
                "member_ids": ids, "scope": "group"}).raise_for_status()
            cold_reopen(database)
            assert _count(client, case) == money
            for index, item in enumerate(review):
                url = f"/api/v1/cases/{case}/same-side-groups/{item['k']}/pairs"
                page = client.get(url).raise_for_status().json()
                assert page["total"] == widths[index]**2
                assert {pair["judged"] for pair in page["items"]} == {None if index else expected}


def test_every_oversize_page_combines_links_and_cell_evidence_exactly_once():
    from app import same_side_pairs
    from itertools import combinations

    members = list(range(81))
    signature = {k: k % 9 for k in members}
    relation = {(x, y): "possible" for x in range(9) for y in range(9) if (x+y) % 5 == 0}
    links = {frozenset((x, y)): "clock" for x, y in combinations(members, 2) if (x*y) % 13 == 1}
    group = dict(members=members, signature=signature, relation=relation, links=links)
    for anchor in (None, 29, 80):
        order = sorted(members, key=lambda x: (x != anchor, x))
        expected = [(x, y) for x, y in combinations(order, 2) if (x % 9 + y % 9) % 5 == 0 or (x*y) % 13 == 1]
        for offset in range(0, len(expected)+64, 17):
            total, rows = same_side_pairs._oversize_page(group, anchor, offset, 17)
            assert total == len(expected)
            assert rows == expected[offset:offset+17]


@pytest.mark.parametrize('order', [(0, 1), (1, 0)])
def test_two_payments_in_one_second_and_one_different_print(client, make_case, order):
    case = make_case("SYN clock twins")
    truth = {}
    tables = [[], []]
    for i, (in_first, same, late) in enumerate([(2, 1, 1), (1, 1, 1), (3, 1, 2), (1, 0, 2), (2, 0, 2), (2, 2, 1)]):
        own, peer = _id(1520+i), _id(1820+i)
        truth[own] = i

        def payment(seconds):
            return _post(EPOCH+timedelta(seconds=seconds), own, peer, -843, "", None)

        for target, n, m in ((tables[0], in_first, 0), (tables[1], same, late)):
            target.extend([payment(0)]*n + [payment(41)]*m + [payment(20400)])
    for side in order:
        register(client, case, _source(f"visit{side}", tables[side]))
    money = _count(client, case)
    paid = {r["own"]: (r["n"], r["questions"], r["near"]) for r in db.q_raw("""
        select f.self_account as own, count(distinct coalesce(m.kept_id,f.id)) as n,
               count(distinct (p.left_id,p.right_id)) filter(where p.left_id is not null) as questions,
               count(distinct (p.left_id,p.right_id)) filter(where a.trade_time<>b.trade_time) as near
          from flows f
          left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id
          left join same_side_group_pairs p on p.case_id=f.case_id and p.left_id=f.id and p.judged is null
          left join flows a on a.case_id=p.case_id and a.id=p.left_id
          left join flows b on b.case_id=p.case_id and b.id=p.right_id
         where f.case_id=? group by 1""", [case])}
    actual = [paid.get(key) for key in truth]
    assert money == (26, {"CNY": "219.18"})
    assert [(item[0], item[2]) for item in actual] == [(4, 1), (3, 0), (6, 4), (4, 2), (5, 4), (4, 0)]
