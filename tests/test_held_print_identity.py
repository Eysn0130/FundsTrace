"""A held ledger row can be one movement with different immutable source observations."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import io
from itertools import permutations

import pytest

from app import account_identity, case_reversals, event_resolution, reversal_support, source_ledger
from app import table_amount_sign, table_import
from test_cross_source_support import cold_reopen, register
from test_mirror_pending_groups import export_import
from test_reversal_rivals import HEAD
from test_reversal_rivals_across_files import receipt
from test_shared_reversal_support import ledger, remove
from test_signed_amount_direction import _csv


def _book(n, unit="CNY"):
    paid, waiting, back = ledger().values()
    for row in (paid, waiting, back):
        row[1:3] = [f"62004123000000{n:02}", f"62005432000000{n:02}"]
        row[7] = unit
        row[8] += str(n)
    return paid, waiting, back


def _register(client, case, name, rows, *, paired=True):
    raw = _csv(HEAD, rows)
    doc = register(client, case, (name, raw))
    assert account_identity.wait_idle(60)
    url = f"/api/v1/cases/{case}/sources/{doc['source_id']}/file"
    assert client.get(url).raise_for_status().content == raw
    assert len(doc["rows"]) == len(rows)
    if paired:
        for entry in doc["rows"].values():
            assert entry["reason_code"] == "reversal_pair" and "reversal_support" in entry["details"]
    return doc


def _totals(client, case, count, expected):
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert stats["flows"] == count
    assert sorted((row["currency"], row["amount"]) for row in stats["amount_totals"]) == sorted(expected)


def _pages():
    left, right = [], []
    for n, unit in enumerate(("CNY", "CNY", "USD"), 1):
        paid, waiting, back = _book(n, unit)
        for row in (paid, back):
            row[0] += "+00:00" if n == 2 else "+08:00"
        other = back.copy()
        if n == 1:
            # Keep all six digits of fractional precision across the day boundary.
            paid[0] = "2026-08-12 00:10:01+08:00"
            back[0] = "2026-08-12 00:20:01.123456+08:00"
            waiting[0] = "2026-08-11 16:15:01Z"
            other[0] = "2026-08-11 16:20:01.123456Z"
        elif n == 2:
            waiting[0] += "Z"
            other[0] = other[0][:-6] + "Z"
        else:
            waiting[0] += "+08:00"
            back[9] = "100.00"
        left.extend((paid, back))
        right.extend((waiting, other))
    return {"left.csv": left, "right.csv": right}


def _facts(row):
    clock, own, peer, way, amount, _, _, unit, number, balance = row
    stamp = datetime.fromisoformat(clock)
    return (own, number, unit, Decimal(amount), own if way == "出" else peer, peer if way == "出" else own,
            stamp.astimezone(timezone.utc).replace(tzinfo=None), stamp.replace(tzinfo=None), clock,
            "Z" if clock.endswith("Z") else clock[-6:], Decimal(balance) if balance else None)


def _check_prints(client, db, case, pages, *, restored=False, disputed=True):
    cold_reopen(db)
    url = f"/api/v1/cases/{case}"
    expected = {(name, pos): _facts(row) for name, rows in pages.items() for pos, row in enumerate(rows, 2)}
    hashes = {name: sha256(_csv(HEAD, rows)).hexdigest() for name, rows in pages.items()}
    links = db.q_raw("""select p.filename,r.source_row,s.flow_id,x.role,x.paired,
            f.self_account,f.trade_no,f.currency,f.amount,f.payer_account,f.payee_account,
            f.trade_time_utc,f.trade_time,f.trade_time_original,f.trade_time_offset,f.balance
        from import_records r join import_sources p using(case_id,source_id)
        join import_source_operations o using(case_id,source_id)
        join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        join flows f on f.case_id=s.case_id and f.id=s.flow_id
        join case_reversals x on x.case_id=r.case_id and x.source_id=r.source_id and x.record_no=r.record_no
        where r.case_id=? and o.active""", [case])
    assert len(links) == len(expected)
    stored, ids = {}, {}
    for link in links:
        position = link["filename"], link["source_row"]
        row = expected[position]
        assert tuple(link.values())[5:] == row
        assert link["paired"] is not disputed
        if disputed:
            assert link["role"] == "cited_rival"
        # Exact repeats may share storage. Different printed times and balances may not.
        assert stored.setdefault(row, link["flow_id"]) == link["flow_id"]
        ids[position] = link["flow_id"]
    assert ids.keys() == expected.keys() and len(set(ids.values())) == len(stored)
    page = client.get(url + "/flows", params={"granularity": "observations", "page_size": 100}).raise_for_status().json()
    assert {int(item["id"]) for item in page["items"]} == set(ids.values())
    for item in page["items"]:
        sources = client.get(f"{url}/flows/{item['id']}/sources").raise_for_status().json()["items"]
        places = {pos for pos, flow in ids.items() if flow == int(item["id"])}
        assert sorted((s["filename"], s["member_row"]) for s in sources) == sorted(places)
        for s in sources:
            assert s["source_available"] is not restored and s["sha256"] == hashes[s["filename"]]
            assert s["source_row"] == s["member_row"] - 1
            row = expected[s["filename"], s["member_row"]]
            assert (item["trade_time"], item["balance"]) == (row[8], None if row[-1] is None else str(row[-1]))
    effective = db.q_raw("""select f.self_account,f.trade_no,f.currency,f.amount,f.payer_account,
            f.payee_account,f.trade_time_utc from effective_flows f
        left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id
        where f.case_id=? and coalesce(m.kept_id,f.id)=f.id""", [case])
    # Each book has two different debits and one issued return. Both debits may be its original.
    movements = {row[:7] for row in expected.values()} if disputed else set()
    assert Counter(tuple(r.values()) for r in effective) == Counter(movements)
    assert len({q["fact"] for q in source_ledger.open_questions(case)}) == len(movements)
    _totals(client, case, 9 if disputed else 0, [("CNY", "43.14"), ("USD", "21.57")] if disputed else [])
    return ids


@pytest.mark.parametrize("first,second", [("left.csv", "right.csv"), ("right.csv", "left.csv")])
def test_shared_print_keeps_each_original_through_recovery(client, database, make_case, first, second):
    pages, case = _pages(), make_case()
    a = _register(client, case, first, pages[first])
    _totals(client, case, 0, [])
    frozen = receipt(client, case, a["source_id"])
    b = _register(client, case, second, pages[second])
    surviving = receipt(client, case, b["source_id"])
    ids = _check_prints(client, database, case, pages)
    assert len(set(ids.values())) == 12
    assert receipt(client, case, a["source_id"]) == frozen
    with database.transaction():
        event_resolution.rebuild(int(case), force_full=True, ledgers_read=True)
    assert _check_prints(client, database, case, pages) == ids
    _, restored = export_import(client, case)
    _check_prints(client, database, restored, pages, restored=True)
    remove(client, case, a)
    remaining = _check_prints(client, database, case, {second: pages[second]}, disputed=False)
    assert remaining == {pos: fid for pos, fid in ids.items() if pos[0] == second}
    added = _register(client, case, first, pages[first])
    assert added["batch_id"] != a["batch_id"]
    again = _check_prints(client, database, case, pages)
    assert remaining.items() <= again.items()
    assert receipt(client, case, b["source_id"]) == surviving
    if first == "left.csv":
        copy = _register(client, case, "again.csv", pages[first])
        repeated = _check_prints(client, database, case, {**pages, "again.csv": pages[first]})
        assert again.items() <= repeated.items()
        remove(client, case, copy)
        assert _check_prints(client, database, case, pages) == again


def _contrary():
    left, right = [], []
    for n in range(1, 12):
        paid, waiting, back = _book(n)
        paid[0] += "+08:00"
        back[0] += "+08:00"
        waiting[0] = "2026-08-12 01:15:01Z"
        other = back.copy()
        other[0] = "2026-08-12 01:20:01Z"
        if n == 1:
            other[8] = "SECOND80489732287"
        elif n == 2:
            other[0] = "2026-08-12 01:20:01.000001Z"
        elif n == 3:
            other[6] = "成功"
        elif n == 4:
            back[9], other[9] = "100.00", "100.01"
        elif n == 5:
            back[8] = other[8] = "8888"
        elif n == 6:
            back[8] = other[8] = ""
            back[9] = other[9] = "100.00"
        elif n == 7:
            waiting[7] = other[7] = "USD"
        elif n == 8:
            waiting[2] = other[2] = "6200400000000101"
        elif n == 9:
            waiting[0] = "2026-08-12 09:15:01"
            other[0] = "2026-08-12 09:20:01"
        else:
            # Even exact storage fields do not replace independent evidence.
            waiting[0] = "2026-08-12 09:15:01+08:00"
            other[0] = back[0]
            if n == 10:
                other[6] = "成功"
            else:
                back[8] = other[8] = ""
                back[9] = other[9] = "100.00"
        left.extend((paid, back))
        right.extend((waiting, other))
    return {"paid.csv": left, "waiting.csv": right}


@pytest.mark.parametrize("reverse", [False, True])
def test_a_different_or_unproved_return_never_creates_a_shared_claim(client, database, make_case, reverse):
    case, pages = make_case(), _contrary()
    for name in sorted(pages, reverse=reverse):
        _register(client, case, name, pages[name])
    cold_reopen(database)
    # No row has enough evidence to dispute the other file's own local exclusion.
    _totals(client, case, 0, [])
    assert not database.q_raw("select * from case_reversals where case_id=?", [case])
    assert not database.q_raw("select * from flow_sources where case_id=?", [case])


@pytest.mark.parametrize("reverse", [False, True])
def test_only_an_open_spelling_can_borrow_a_currency_for_a_reversal(client, database, make_case, reverse):
    # The same numbered debit on its own and in a statement that reverses it.
    # A named unit or a denial is still independent, whichever statement bears it.
    paired, single, counted = [], [], []
    for n, (long, short, excluded) in enumerate([
        ("CNY", "CNY", True), ("CNY", "USD", False), ("CNY", "非人民币", False), ("CNY", "XAU", False),
        ("CNY", "SYN-UNREAD", True), ("SYN-UNREAD", "CNY", True), ("非人民币", "CNY", False),
        ("XAU", "CNY", False), ("??", "CNY", False), ("CNY", "??", False),
    ], 1):
        paid, _, back = _book(n, long)
        paid[9], back[9] = "92.81", "100.00"
        copy = paid.copy()
        copy[7] = short
        if short == "??":
            copy[9] = ""  # The legacy punctuation marker has no complete balance witness.
        paired.extend((paid, back))
        single.append(copy)
        if not excluded:
            counted.append((copy[1], copy[8], short, Decimal("7.19")))
    pages = {"pair.csv": paired, "short.csv": single}
    case = make_case()
    for name in sorted(pages, reverse=reverse):
        doc = _register(client, case, name, pages[name], paired=False)
        if name == "pair.csv":
            for pos, row in enumerate(paired, 2):
                entry = doc["rows"][pos]
                assert entry["reason_code"] == "reversal_pair"
                assert ("reversal_support" in entry["details"]) == (row[7] == "CNY")
    cold_reopen(database)
    rows = database.q_raw("""select self_account,trade_no,currency,amount from effective_flows
                             where case_id=? order by self_account""", [case])
    assert [tuple(row.values()) for row in rows] == counted
    _totals(client, case, 7, [("USD", "7.19"), ("非人民币", "7.19"), ("XAU", "7.19"),
                              ("CNY", "21.57"), ("??", "7.19")])


def test_a_credit_already_supported_by_two_kinds_of_source_keeps_its_id(client, database, make_case):
    case, pages = make_case(), _pages()
    # This credit appears on its own first. It will also acquire a held
    # source under exactly the same ID before the second pair reopens.
    early = [pages["left.csv"][1]]
    credit = _register(client, case, "early.csv", early, paired=False)
    frozen = receipt(client, case, credit["source_id"])
    _register(client, case, "left.csv", pages["left.csv"])
    _totals(client, case, 0, [])
    _register(client, case, "right.csv", pages["right.csv"])
    ids = _check_prints(client, database, case, {**pages, "early.csv": early})
    assert str(ids["early.csv", 2]) == str(credit["rows"][2]["flow_id"])
    assert ids["early.csv", 2] == ids["left.csv", 3] != ids["right.csv", 3]
    assert receipt(client, case, credit["source_id"]) == frozen
    remove(client, case, credit)
    assert _check_prints(client, database, case, pages).items() < ids.items()


def test_a_blank_cannot_join_conflicting_balances_or_different_cards():
    def printed(pair, card, name):
        raw = _csv([*HEAD, "本方卡号"], [[*v, card] for v in pair])
        plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _source_name=name + ".csv",
                                  _structure_reading=True, _amount_sign=True)
        reader = reversal_support.Pairs()
        for r in plan["records"]:
            legs = reader.add(name, r["member_path"], sha256(raw).hexdigest(), r["source_row"], r["record_no"],
                              r["disposition"], r["reason_code"], r["details"])
        reader.finish()
        back = legs[1]
        assert back["card"] == card and back["print_key"]
        posting = table_amount_sign.read_posting(r["details"][table_amount_sign.POSTING_FIELD])
        return dict(posting, kept="reversal", reversal=True, support=back, sources={(name, back["member_path"])},
                    time=str(back["trade_time_utc"]))

    def count(items):
        # The grouping step combines the source sets of the prints it proves equal.
        kept, _ = case_reversals._once([dict(row, sources=set(row["sources"])) for row in items])
        return len(kept)

    pages = _pages()
    left, blank = pages["left.csv"][:2], pages["right.csv"][:2]
    other = [row.copy() for row in left]
    left[1][9], other[1][9] = "100.01", "100.00"
    card = "621000000000001_2"
    facts = [printed(pair, card, name) for pair, name in zip((left, blank, other), "abc")]
    for order in permutations(facts):
        assert count(order) == 3
    assert count(facts[:2]) == 1
    for alternative in ("621000000000001_3", "621000000000002_2", ""):
        assert count([facts[0], printed(blank, alternative, "d")]) == 2
