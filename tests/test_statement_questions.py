"""Independent positions, postings and open questions for partial bank statements."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256

import pytest

from app import account_identity, db, same_side_pairs
from test_booking_clocks import EPOCH, _id, _post, _settled, _source
from test_cases import exported, import_package
from test_cross_source_support import cold_reopen, register, withdraw


def _ref(i, j):
    return str(735_297_131_945_310_029 + 137_991_348_883 * (i*100+j))


def _new(i, j):
    return EPOCH + timedelta(days=j*3, seconds=7100*i+17*j)


def _examples():
    books = [[], []]
    expected = {}

    def put(name, left, right, count, questions):
        books[0].extend(left)
        books[1].extend(right)
        expected[name] = (len(set(left+right)), count, questions)

    # The same full reference, a missing one, a contradiction, and a
    # reference used on an unrelated amount. An exact copy has two sources.
    for i, name in enumerate(("common", "blank", "varies", "other", "unit", "opposite", "daily",
                              "different moment", "independent", "counter", "party instead", "third", "plain"), 1):
        moment, n = _new(i, 0), 13255 + 19*i
        tag, peer = _ref(i, 0), _id(1500+i)
        first, later = _id(i*2), _id(i*2+1)
        if name in {"counter", "party instead", "independent", "plain"}:
            later = first
        a = "" if name == "blank" else tag
        b = {"blank": "", "varies": _ref(i, 1), "independent": _ref(i, 1),
             "counter": "17", "party instead": ""}.get(name, a)
        left = _post(moment, first, "" if name == "party instead" else peer, n, a, None)
        other_time = moment
        if name == "daily":
            other_time = moment.date()
        if name == "different moment":
            other_time += timedelta(minutes=3)
        right = _post(other_time, later, _id(1550) if name == "other" else peer,
                      -n if name == "opposite" else n, b, None, "USD" if name == "unit" else "CNY")
        extra = [_post(moment, _id(1501), peer, n+100, tag, None)] if name == "third" else []
        put(name, [left], [right, *extra], 1 if name == "plain" else 2+len(extra),
            int(name in {"common", "daily", "different moment", "counter", "party instead"}))

    for i, name in enumerate(("several", "clock", "wages", "rolling", "weak without proof",
                              "periodic", "currency order"), 40):
        cols = [[], []]
        for side in (0, 1):
            holder = _id(i*2+side)
            balance = 3149691
            for j in range(6):
                moment = _new(i, j)
                delta = 17000+29*i+j*104
                peer = _id(2027) if name in ("wages", "periodic") else _id(2000+j)
                serial = _ref(i, j) if name not in ("wages", "periodic", "weak without proof") else ""
                balance += delta
                if name == "clock" and side:
                    moment += timedelta(minutes=16, seconds=27)
                unit = ("USD", "CNY")[(side+j) % 2] if name == "currency order" else "CNY"
                cols[side].append(_post(moment, holder, peer, delta, serial,
                                        balance if name == "rolling" else None, unit))
                if name == "wages":
                    cols[side].append(_post(moment+timedelta(days=1, minutes=side+j), holder,
                                            _id(2800+side), -delta-side-3, "", None))
        put(name, *cols, 24 if name == "wages" else 12, 0 if name in ("wages", "currency order", "periodic") else 6)
    return books, expected


def _support(case, sources):
    """Prove the physical member and row, both endpoints and every stored value."""
    links = db.q_raw("""select l.source_id,r.source_row,s.sha256,f.id,f.trade_time,f.self_account,
              coalesce(f.payer_account,'') payer,coalesce(f.payee_account,'') payee,f.amount,
              f.balance,f.currency,coalesce(f.trade_no,'') serial
            from flow_sources l join import_source_operations op on op.case_id=l.case_id and op.source_id=l.source_id and op.active
              join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
              join import_sources s on s.case_id=l.case_id and s.source_id=l.source_id
              join flows f on f.case_id=l.case_id and f.id=l.flow_id
            where l.case_id=? order by l.source_id,r.source_row""", [case])
    copies = {r["source_id"]: r["sha256"] for r in links}
    order = [sha256(_source("SYN", sheet)[1]).hexdigest() for sheet in sources]
    sheets = dict(zip(order, sources))
    assert Counter(copies.values()) == Counter(order)
    assert Counter((r["source_id"], r["source_row"]) for r in links) == Counter(
        (src, 2+i) for src, key in copies.items() for i in range(len(sheets[key])))
    identities = defaultdict(set)
    for r in links:
        line = sheets[r["sha256"]][r["source_row"]-2]
        at, who, other, way, amount, ref, balance, currency = line.split(",")
        identities[line].add(r["id"])
        sender, receiver = (who, other) if way == "借" else (other, who)
        assert (r["self_account"], r["payer"], r["payee"], r["trade_time"], r["amount"],
                r["balance"], r["currency"], r["serial"]) == (
            who, sender, receiver, datetime.fromisoformat(at), Decimal(amount),
            Decimal(balance) if balance else None, currency, ref)
    assert all(len(v) == 1 for v in identities.values())
    assert len(set.union(*identities.values())) == len(identities)
    return {next(iter(values)): line for line, values in identities.items()}


def _inventory(client, case, sources):
    _settled(case)
    flows = db.q_raw("""select f.id,f.self_account own,coalesce(m.kept_id,f.id) kept
        from flows f left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id
        where f.case_id=?""", [case])
    originals = _support(case, sources)
    assert set(originals) == {row["id"] for row in flows}
    assert all(row["kept"] == row["id"] for row in flows)
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    totals = Counter()
    for line in set().union(*sources):
        cells = line.split(",")
        totals[cells[-1]] += Decimal(cells[4])
    assert {r["currency"]: Decimal(r["amount"]) for r in stats["amount_totals"]} == dict(totals)
    assert stats["flows"] == stats["funds"]["observation_count"] == len(originals)
    assert stats["funds"]["confirmed_event_count"] == 0
    assert stats["funds"]["count"] == {"lower": 0, "upper": len(originals)}
    return originals, {row["id"]: row["kept"] for row in flows}


def _check(client, case, books, expected, *, copies=()):
    originals, kept = _inventory(client, case, [*books, *copies])
    assert sum(map(len, books)) == 123 and len(originals) == 122
    by_owner = {_id(2*i+s): name for name, i in zip(expected, [*range(1, 14), *range(40, 47)], strict=True)
                for s in (0, 1)}
    by_owner[_id(1501)] = "third"
    ids = {key: by_owner[line.split(",")[1]] for key, line in originals.items()}
    asked = db.q_raw("""select left_id,right_id from same_side_group_pairs
                        where case_id=? and judged is null""", [case])
    assert all(ids[row["left_id"]] == ids[row["right_id"]] for row in asked)
    questions = Counter(ids[row["left_id"]] for row in asked)
    observations = Counter(ids.values())
    posted = Counter(ids[key] for key in set(kept.values()))
    assert {k: (observations[k], posted[k], questions[k]) for k in expected} == expected
    expected_pairs = set()
    for name, (_, _, due) in expected.items():
        if due:
            members = [[line for line in sheet if by_owner[line.split(",")[1]] == name] for sheet in books]
            assert len(members[0]) == len(members[1]) == due
            expected_pairs.update(frozenset(pair) for pair in zip(*members, strict=True))
    assert {frozenset((originals[row["left_id"]], originals[row["right_id"]])) for row in asked} == expected_pairs
    assert len(asked) == len(expected_pairs) == 29
    assert same_side_pairs.undecided_count(case) == 29
    return originals


@pytest.mark.parametrize("reverse", (False, True))
def test_weak_statement_evidence(client, database, make_case, reverse):
    case = int(make_case("SYN unresolved statements"))
    books, expected = _examples()
    order = (1, 0) if reverse else (0, 1)
    sources = [_source(str(i), books[i]) for i in order]
    first, second = [register(client, case, source) for source in sources]
    cold_reopen(database)
    _check(client, case, books, expected)
    duplicate = register(client, case, sources[0])
    _check(client, case, books, expected, copies=(books[order[0]],))
    restored = int(import_package(client, exported(client, case)).raise_for_status().json()["case_id"])
    _check(client, restored, books, expected, copies=(books[order[0]],))
    assert withdraw(client, case, first) == 200
    assert withdraw(client, case, first) == 404
    _check(client, case, books, expected)
    assert withdraw(client, case, duplicate) == 200
    _inventory(client, case, [books[order[1]]])
    assert not same_side_pairs.undecided_count(case)
    register(client, case, sources[0])
    cold_reopen(database)
    _check(client, case, books, expected)
    assert withdraw(client, case, second) == 200
    _inventory(client, case, [books[order[0]]])
    assert not same_side_pairs.undecided_count(case)


def test_two_complete_books_still_count_each_visit_once(client, database, make_case):
    """A question about an isolated match cannot overrule the two complete books."""
    from benchmarks import upgrade_books as proof
    case = int(make_case("SYN supported histories"))
    postings = proof._busy(60)
    for name, own in (("SYN-left.csv", proof.ACCOUNT), ("SYN-right.csv", proof.THIRD)):
        register(client, case, proof._export(name, postings, owns=(own,)))
        _settled(case)
    cold_reopen(database)
    _settled(case)
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert stats["funds"]["observation_count"] == 120
    assert stats["flows"] == 60
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": proof._total(postings)}]
    assert same_side_pairs.undecided_count(case) == 0
    rows = db.q_raw("""select f.id,f.self_account,f.trade_time,f.amount,f.currency,f.balance,
               f.payer_account,f.payee_account,f.trade_no,r.source_row,coalesce(m.kept_id,f.id) kept
          from flows f join flow_sources s on s.case_id=f.case_id and s.flow_id=f.id
          join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
          left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id where f.case_id=?""", [case])
    ids, kept = defaultdict(set), defaultdict(set)
    assert len(rows) == 120
    assert Counter((r["self_account"], r["source_row"]) for r in rows) == Counter(
        (own, n) for own in (proof.ACCOUNT, proof.THIRD) for n in range(2, 62))
    for row in rows:
        n = row["source_row"]-2
        at, peer, side, amount, balance, number = postings[n]
        own = row["self_account"]
        sender, receiver = (own, peer) if side == "借" else (peer, own)
        assert (row["trade_time"], row["amount"], row["currency"], row["balance"], row["payer_account"],
                row["payee_account"], row["trade_no"]) == (at, amount, "CNY", balance, sender, receiver, number)
        ids[n].add(row["id"])
        kept[n].add(row["kept"])
    assert all(len(kept[i]) == 1 and kept[i] < ids[i] for i in range(60))
    assert len(set().union(*kept.values())) == 60


def _pair(client, case):
    [group] = db.q_raw("select group_key from same_side_groups where case_id=?", [case])
    url = f"/api/v1/cases/{case}/same-side-groups/{group['group_key']}/pairs"
    page = client.get(url).raise_for_status().json()
    assert page["total"] == 1
    [item] = page["items"]
    assert item["relation"] == "statement"
    assert {item[s]["source_row"] for s in ("left", "right")} == {2}
    return group["group_key"], item


def _answer(client, case, verdict):
    key, pair = _pair(client, case)
    revision = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()["analysis_revision"]
    client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
        "group_key": key, "member_ids": [pair[side]["id"] for side in ("left", "right")],
        "analysis_revision": revision, "verdict": verdict}).raise_for_status()


@pytest.mark.parametrize("verdict", ["same", "separate"])
def test_an_answer_needs_the_original_positions(client, database, make_case, verdict):
    case = int(make_case("SYN isolated questions"))
    peer, number = _id(3333), _ref(23, 1)
    books = [[_post(EPOCH, _id(i), peer, -357, number, None, "USD")] for i in (51, 52)]
    sources = [_source(f"answer{i}", sheet) for i, sheet in enumerate(books)]
    first, second = [register(client, case, pair) for pair in sources]

    def check(cid, answer):
        _settled(cid)
        ids = _support(cid, books)
        assert len(ids) == 2
        key, pair = _pair(client, cid)
        assert {int(pair[s]["id"]) for s in ("left", "right")} == set(ids)
        assert pair["judged"] == answer and pair["withdrawable"] == bool(answer)
        assert same_side_pairs.undecided_count(cid) == int(not answer)
        # A provisional question cannot itself join either observation.
        # Once answered, each verdict belongs to this reader exclusively.
        proposal = dict.fromkeys(ids, min(ids))
        assert same_side_pairs.ledger_conflicts(cid, proposal) == ({min(ids)} if answer else set())
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert stats["flows"] == (1 if answer == "same" else 2)
        assert stats["amount_totals"] == [{"currency": "USD", "amount": "3.57" if answer == "same" else "7.14"}]

    check(case, None)
    proposal = {r["id"]: 1 for r in db.q_raw("select id from flows where case_id=?", [case])}
    with db.transaction():
        # A missing or stale mark never weakens an existing veto.
        db.x("update same_side_groups set policy='SYN previous' where case_id=?", [case])
        assert same_side_pairs.ledger_conflicts(case, proposal) == {1}
        db.x("update same_side_groups set policy=?,awaiting_ledger=null where case_id=?",
             [same_side_pairs.POLICY, case])
        assert same_side_pairs.ledger_conflicts(case, proposal) == {1}
        same_side_pairs.rebuild(case)
    check(case, None)
    # The same reference in a third, different payment is evidence
    # against treating it as a unique transaction number.
    third = [_post(EPOCH+timedelta(days=1), _id(53), peer, 961, "0"+number, None, "CNY")]
    rival = register(client, case, _source("third", third))
    _inventory(client, case, [*books, third])
    assert not same_side_pairs.undecided_count(case)
    assert withdraw(client, case, rival) == 200
    check(case, None)
    _answer(client, case, verdict)
    cold_reopen(database)
    check(case, verdict)
    restored = int(import_package(client, exported(client, case)).raise_for_status().json()["case_id"])
    check(restored, verdict)
    _answer(client, restored, "open")
    check(restored, None)
    assert withdraw(client, case, second) == 200
    assert withdraw(client, case, second) == 404
    _inventory(client, case, [books[0]])
    assert not same_side_pairs.undecided_count(case)
    register(client, case, sources[1])
    cold_reopen(database)
    check(case, verdict)
    assert withdraw(client, case, first) == 200
    _inventory(client, case, [books[1]])
    assert not same_side_pairs.undecided_count(case)


def test_partial_counters_keep_the_complete_review_product(client, make_case):
    case = int(make_case("SYN tied questions"))
    width = 70
    own, peer = _id(876), _id(877)
    sources = [[_post(EPOCH, own, peer, -113, str(j+1) if i else _ref(16, j), None)
                for j in range(width)] for i in range(2)]
    for i, sheet in enumerate(sources):
        register(client, case, _source(f"many{i}", sheet))
    originals, _ = _inventory(client, case, sources)
    assert len(originals) == 2*width
    [group] = db.q_raw("select group_key,oversize from same_side_groups where case_id=?", [case])
    assert group["oversize"]
    assert not db.q_raw("select 1 from same_side_group_pairs where case_id=?", [case])
    url = f"/api/v1/cases/{case}/same-side-groups/{group['group_key']}/pairs"
    pairs = set()
    for start in range(0, width*width, 64):
        page = client.get(url, params={"limit": 64, "offset": start}).raise_for_status().json()
        assert page["total"] == width*width
        assert len(page["items"]) == min(64, width*width-start)
        for item in page["items"]:
            assert item["relation"] == "statement" and item["judged"] is None
            matches = frozenset(originals[int(item[side]["id"])] for side in ("left", "right"))
            assert matches not in pairs
            pairs.add(matches)
    assert pairs == {frozenset((a, b)) for a in sources[0] for b in sources[1]}



def _two_columns(balance, change):
    """Two independently numbered account histories in a single export.

    Every day has exactly one slot. Calendar and repeated amounts alone
    give no authority. Own references and the running balance are facts
    of the original and are varied independently below.
    """
    from test_booking_clocks import FIELDS
    owners = _id(5100), _id(5101)
    data = [FIELDS + ",本方户名,对方户名,摘要"]
    expected = []
    for book, own in enumerate(owners):
        cash = 2_901_756
        for j in range(40):
            if book and change == "missing" and j == 39:
                break
            at = EPOCH + timedelta(days=2*j+1)
            delta = (-1 if j % 2 == 0 else 1) * (3147 + j*127 + (19 if j % 4 else 0))
            cash += delta
            peer = _id(5400 + (j*5) % 6)
            no = "" if change == "blank" else _ref(80, j)
            after = {"rolling": cash, "blank": None, "fixed": 11_304}[balance]
            note = "合成往来" if book and change == "memo" and j == 11 else "合成转账"
            data.append(_post(at, own, peer, delta, no, after) + ",合成本方,合成对手," + note)
            payer, payee = (own, peer) if delta < 0 else (peer, own)
            expected.append((at, own, payer, payee, Decimal(abs(delta))/100, no,
                             None if after is None else Decimal(after)/100, "CNY", note))
    return ("SYN-positions.csv", ("\n".join(data) + "\n").encode()), expected


def _two_histories(client, case, original, entries, proven):
    _settled(case)
    facts = db.q_raw("""select f.id,f.trade_time,f.self_account,f.payer_account,f.payee_account,
                  f.amount,coalesce(f.trade_no,'') number_,f.balance,f.currency,f.summary,
                  l.source_row,r.source_row physical_,s.sha256,coalesce(z.kept_id,f.id) kept
              from flow_sources l join import_source_operations o using(case_id,source_id)
              join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
              join import_sources s on s.case_id=l.case_id and s.source_id=l.source_id
              join flows f on f.case_id=l.case_id and f.id=l.flow_id
              left join fact_fold_members z on z.case_id=l.case_id and z.flow_id=l.flow_id
             where l.case_id=? and o.active order by l.source_row""", [case])
    positions = {row["id"]: i for i, row in enumerate(facts)}
    assert len(positions) == len(facts) == len(entries)
    digest = sha256(original[1]).hexdigest()
    columns = ("trade_time", "self_account", "payer_account", "payee_account",
               "amount", "number_", "balance", "currency", "summary")
    for i, row in enumerate(facts):
        assert (row["sha256"], row["source_row"], row["physical_"]) == (digest, i+1, i+2)
        assert tuple(row[k] for k in columns) == entries[i]
        kept = positions[row["kept"]]
        assert facts[kept]["kept"] == row["kept"]
        assert kept % 40 == i % 40
        if not proven:
            assert kept == i
    expected = entries[:40] if proven else entries
    assert len({r["kept"] for r in facts}) == len(expected)
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    total = sum(r[4] for r in expected)
    assert stats["flows"] == len(expected)
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": f"{total:.2f}"}]
    assert stats["funds"]["observation_count"] == len(entries)
    assert stats["funds"]["confirmed_event_count"] == 0
    assert stats["funds"]["count"] == {"lower": 0, "upper": len(expected)}
    pairs = db.q_raw("""select left_id,right_id,judged from same_side_group_pairs where case_id=?""", [case])
    asked = [] if proven else [(j, j+40) for j in range(len(entries)-40)]
    assert all(r["judged"] is None for r in pairs)
    assert sorted(tuple(sorted((positions[r["left_id"]], positions[r["right_id"]]))) for r in pairs) == asked
    assert same_side_pairs.undecided_count(case) == len(asked)


@pytest.mark.parametrize(("balance", "change", "proven"), [
    ("rolling", "numbers", True), ("rolling", "blank", False),
    ("fixed", "missing", False), ("blank", "memo", False),
    ("blank", "missing", False), ("fixed", "memo", False),
])
def test_daily_exports_need_independent_support(client, database, make_case, balance, change, proven):
    case = int(make_case("SYN daily register"))
    original, entries = _two_columns(balance, change)
    register(client, case, original)
    _two_histories(client, case, original, entries, proven)
    cold_reopen(database)
    _two_histories(client, case, original, entries, proven)


def test_shared_voucher_cannot_overrule_incompatible_holders(client, database, make_case):
    """A full number can describe a batch for two different holders.
    Use the declared name from each observation, never a display label.
    """
    from test_booking_clocks import FIELDS

    case = int(make_case("SYN named holders"))
    peer, no = _id(4099), _ref(77, 6)
    holders = {_id(4040): "合成远洋商贸", _id(4041): "合成河谷工场"}
    originals = {}
    for i, (who, name) in enumerate(holders.items()):
        line = _post(EPOCH, who, peer, -959, no, None, "USD")
        blob = (FIELDS + ",本方户名\n" + line + "," + name + "\n").encode()
        register(client, case, (f"SYN-named-{i}.csv", blob))
        originals[who] = sha256(blob).hexdigest()
    cold_reopen(database)
    _settled(case)
    rows = db.q_raw("""select f.id,f.self_account,f.self_name,f.payer_account,f.payee_account,
              f.trade_time,f.trade_no,f.amount,f.currency,r.source_row,s.sha256,z.kept_id
        from flows f join flow_sources l on l.case_id=f.case_id and l.flow_id=f.id
        join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
        join import_sources s on s.case_id=l.case_id and s.source_id=l.source_id
        join import_source_operations o on o.case_id=l.case_id and o.source_id=l.source_id and o.active
        left join fact_fold_members z on z.case_id=f.case_id and z.flow_id=f.id where f.case_id=?""", [case])
    assert len(rows) == len({r["id"] for r in rows}) == 2
    assert {r["self_account"] for r in rows} == holders.keys()
    for r in rows:
        who = r["self_account"]
        assert (r["source_row"], r["sha256"], r["self_name"], r["payer_account"], r["payee_account"],
                r["trade_time"], r["trade_no"], r["amount"], r["currency"], r["kept_id"]) == (
            2, originals[who], holders[who], who, peer, EPOCH, no, Decimal("9.59"), "USD", None)
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert stats["amount_totals"] == [{"currency": "USD", "amount": "19.18"}]
    assert stats["flows"] == stats["funds"]["observation_count"] == 2
    assert stats["funds"]["confirmed_event_count"] == 0
    assert not same_side_pairs.undecided_count(case)


def _common_movements(n, visits):
    series = {}
    for j in range(6):
        peer = _id(9000+j)
        movement = (j % 2 == 0, "CNY", 4200+37*j, False, _new(113, j), peer)
        entries = {}
        for i in range(n):
            own = _id(5000+i)
            entries[own] = [dict(own=own, peer=peer, owner_name="", named="", balance=None,
                                 documents=frozenset((1,)), id=1+5*(j*n+i)+k) for k in range(visits(i))]
        series[movement] = entries
    return series


@pytest.mark.parametrize("visits", [lambda i: 1, lambda i: 2, lambda i: 1 + i % 4])
def test_repeated_owners_page_every_competitor_once(visits):
    from app import statement_questions

    series = _common_movements(96, visits)
    blocks = list(statement_questions._varied(series))
    assert len(blocks) == len(series)
    assert all(a is b for a, b in blocks)
    sample = next(iter(series.values()))
    owners = {row["id"]: who for who, rows in sample.items() for row in rows}
    block = next(a for a, _ in blocks if a[0]["id"] in owners)
    assert Counter(r["id"] for r in block) == Counter(owners.keys())
    band = tuple(tuple(r["id"] for r in rows) for rows in sample.values())
    # A voucher may already cover one of the questions. It may also
    # connect an additional payment outside the comparison.
    external = max(owners) + 19
    links = {(band[0][0], band[-1][0]): "related", (band[0][0], external): "related"}
    rows = {fid: [{"identity": (fid,)}] for fid in [*owners, external]}
    [group] = same_side_pairs._with_links([], set(), links, rows, bands=[band])
    assert not group["movements"] and len(group["bands"]) == len(owners)
    for anchor in (None, band[-2][-1]):
        order = sorted(rows, key=lambda fid: (fid != anchor, fid))
        expected = []
        for i, a in enumerate(order):
            for b in order[i+1:]:
                reason = links.get(tuple(sorted((a, b))))
                if not reason and a in owners and b in owners and owners[a] != owners[b]:
                    reason = "statement"
                assert same_side_pairs._pair_relation(group, a, b) == reason
                if reason:
                    expected.append((a, b))
        for start in range(0, len(expected), 64):
            assert same_side_pairs._oversize_page(group, anchor, start, 64) == (
                len(expected), expected[start:start+64])
        assert same_side_pairs._oversize_page(group, anchor, len(expected), 64) == (len(expected), [])


def test_unrelated_visits_cannot_supply_the_missing_parties():
    from app import statement_questions

    series = _common_movements(17, lambda i: 2)
    for j, entries in enumerate(series.values()):
        for i, rows in enumerate(entries.values()):
            if i in (6, 7, 8) and j < i % 5:
                del rows[1:]
                rows[0]["owner_name"] = "合成其他持有人"
            for k, row in enumerate(rows):
                row["documents"] = frozenset((i+1,))
                if i < 6:
                    row["owner_name"] = "合成户主"
                if i in (10, 11, 12):
                    row["balance"] = 100+j
                if i in (13, 14, 15):
                    row["balance"] = 101+j+k
        if j < 2:
            del entries[_id(5016)]
    expected = Counter()
    for i in range(17):
        for j in range(i+1, 17):
            matches = []
            for key, entries in series.items():
                for a in entries.get(_id(5000+i), ()):
                    for b in entries.get(_id(5000+j), ()):
                        if a["owner_name"] and b["owner_name"] and a["owner_name"] != b["owner_name"]:
                            continue
                        if None not in (a["balance"], b["balance"]) and a["balance"] != b["balance"]:
                            continue
                        matches.append((key[-1], (a["id"], b["id"])))
            if len({peer for peer, _ in matches}) >= 5:
                expected.update(pair for _, pair in matches)
    for individual in (set(), {1, 6, 11}):
        found = Counter()
        for left, right in statement_questions._varied(series, individual=individual):
            for a in left:
                for b in right:
                    if left is right and a["own"] >= b["own"]:
                        continue
                    assert a["own"] != b["own"]
                    found[tuple(sorted((a["id"], b["id"])))] += 1
        assert found == expected


def test_many_accounts_keep_every_open_posting(client, database, make_case):
    case = int(make_case("SYN parallel statements"))
    n = 67
    sheet = [_post(_new(161, j), _id(6000+i), _id(8200+j), (1 if j % 2 else -1)*(613+j), "", None,
                   "CNY" if j < 4 else "USD") for i in range(n) for j in range(6)]
    source = register(client, case, _source("parallel", sheet))
    cold_reopen(database)
    originals, _ = _inventory(client, case, [sheet])
    assert len(originals) == n*6
    groups = db.q_raw("select group_key,oversize,settled from same_side_groups where case_id=?", [case])
    assert len(groups) == 6 and all(g["oversize"] and not g["settled"] for g in groups)
    assert not db.q_raw("select 1 from same_side_group_pairs where case_id=?", [case])
    seen = set()
    for group in groups:
        url = f"/api/v1/cases/{case}/same-side-groups/{group['group_key']}/pairs"
        members = sorted(row["flow_id"] for row in db.q_raw("""select flow_id from same_side_group_members
            where case_id=? and group_key=?""", [case, group["group_key"]]))
        assert len(members) == n and seen.isdisjoint(members)
        seen.update(members)
        assert len({originals[f].split(",")[1] for f in members}) == n
        assert len({originals[f].split(",")[2] for f in members}) == 1
        expected = [(a, b) for i, a in enumerate(members) for b in members[i+1:]]
        for start in (0, n-2, len(expected)-11):
            page = client.get(url, params={"limit": 64, "offset": start}).raise_for_status().json()
            assert page["total"] == len(expected)
            assert all(item["relation"] == "statement" and item["judged"] is None for item in page["items"])
            assert [(int(item["left"]["id"]), int(item["right"]["id"])) for item in page["items"]] == (
                expected[start:start+64])
    assert seen == set(originals)
    assert withdraw(client, case, source) == 200
    assert withdraw(client, case, source) == 404
    _settled(case)
    assert not same_side_pairs.undecided_count(case)
    for table in ("flows", "same_side_group_members", "same_side_groups", "same_side_group_pairs"):
        assert not db.q_raw(f"select 1 from {table} where case_id=?", [case])


def test_another_issued_column_can_rule_out_a_supplementary_question(client, database, make_case):
    """The second instruction is attached to its own row in the original.
    Never ignore it to match a shared reference or a short counter.
    """
    from test_booking_clocks import FIELDS

    case = int(make_case("SYN incompatible instructions"))
    files = []
    for i in range(2):
        lines = [FIELDS + ",指令编号"]
        for j in range(6):
            number = _ref(99, j) if j < 4 else ""
            serial = "23" if i and j in (1, 3) else number
            own = _id(1041+j*2+(i if j in (0, 2, 4) else 0))
            extra = "SYN-A3" if j in (2, 3) else f"SYN-A{i+1}"
            lines.append(_post(EPOCH, own, _id(6400+j), -(1602+j), serial, None) + "," + extra)
        files.append((f"SYN-instructions-{i}.csv", ("\n".join(lines)+"\n").encode()))
    uploads = [register(client, case, source) for source in files]

    def verify():
        _settled(case)
        originals = db.q_raw("""select r.source_row,s.sha256,f.id,f.amount,f.self_account,f.payer_account,
                 f.payee_account,f.currency,coalesce(f.trade_no,'') serial,c.literal,z.kept_id
            from flows f join flow_sources l on l.case_id=f.case_id and l.flow_id=f.id
            join import_source_operations op on op.case_id=l.case_id and op.source_id=l.source_id and op.active
            join import_sources s on s.case_id=l.case_id and s.source_id=l.source_id
            join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
            join source_number_cells c on c.case_id=l.case_id and c.source_id=l.source_id
                and c.member_path=r.member_path and c.source_row=r.source_row and c.heading='指令编号'
            left join fact_fold_members z on z.case_id=f.case_id and z.flow_id=f.id
            where f.case_id=?""", [case])
        files_by_hash = {sha256(data).hexdigest(): data.decode().splitlines() for _, data in files}
        assert Counter((r["sha256"], r["source_row"]) for r in originals) == Counter(
            (digest, pos) for digest in files_by_hash for pos in range(2, 8))
        members = defaultdict(set)
        for row in originals:
            cells = files_by_hash[row["sha256"]][row["source_row"]-1].split(",")
            assert (row["self_account"], row["payer_account"], row["payee_account"], row["amount"],
                    row["currency"], row["serial"], row["literal"], row["kept_id"]) == (
                cells[1], cells[1], cells[2], Decimal(cells[4]), "CNY", cells[5], cells[8], None)
            members[row["source_row"]].add(row["id"])
        assert len(set.union(*members.values())) == 12
        questions = db.q_raw("""select left_id,right_id,relation,judged from same_side_group_pairs
            where case_id=?""", [case])
        assert len(questions) == 2
        assert all(r["relation"] == "statement" and r["judged"] is None for r in questions)
        assert {frozenset((r["left_id"], r["right_id"])) for r in questions} == {
            frozenset(members[pos]) for pos in (4, 5)}
        stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
        assert stats["flows"] == 12 and stats["amount_totals"] == [{"currency": "CNY", "amount": "192.54"}]

    verify()
    cold_reopen(database)
    verify()
    assert withdraw(client, case, uploads[0]) == 200
    _settled(case)
    assert not same_side_pairs.undecided_count(case)
    register(client, case, files[0])
    verify()


def test_only_eligible_parties_count_towards_a_cross_owner_question():
    from app import statement_questions
    from app.services.import_posting_overlap import _number_reading

    first, second = _id(5000), _id(5001)
    for kind in ("scope", "missing", "instruction"):
        source = _common_movements(2, lambda i: 1)
        proof = {}
        for j, group in enumerate(source.values()):
            for i, who in enumerate((first, second)):
                if kind == "missing" and i and j >= 4:
                    continue
                n = i if j >= 4 else 0
                scope = ("SYN bank " + str(n)) if kind == "scope" else None
                vector = (("指令编号", _number_reading(f"SYN-I{n}")),)
                proof[group[who][0]["id"]] = scope, (vector,) if kind == "instruction" else ()
        statement_questions._supported(source, proof)
        assert not list(statement_questions._varied(source, evidence=proof))
        # The fifth eligible party is sufficient for review only.
        source = _common_movements(2, lambda i: 1)
        group = list(source.values())[4]
        proof[group[second][0]["id"]] = proof[group[first][0]["id"]]
        statement_questions._supported(source, proof)
        actual = list(statement_questions._varied(source, evidence=proof))
        assert len(actual) == 5
        assert {a[0]["peer"] for a, _ in actual} == {_id(9000+j) for j in range(5)}


def test_shared_subset_with_different_tail_balances():
    from app import statement_questions

    for together in (False, True):
        series = _common_movements(96, lambda i: 2)
        sample = next(iter(series))
        tail = (*sample[:-1], _id(9876))
        series[tail] = {
            owner: [dict(r, id=r["id"]+10000, peer=tail[-1], balance=i//2 if together else i)
                    for r in rows] for i, (owner, rows) in enumerate(series[sample].items())}
        blocks = list(statement_questions._varied(series))
        assert len(blocks) == 6 + (48 if together else 0)
        found = Counter()
        for left, right in blocks:
            for a in left:
                for b in right:
                    if left is right and a["own"] >= b["own"]:
                        continue
                    found[tuple(sorted((a["id"], b["id"])))] += 1
        expected = Counter()
        for entries in series.values():
            for i, visits in enumerate(entries.values()):
                for other in list(entries.values())[i+1:]:
                    for a in visits:
                        for b in other:
                            if a["balance"] == b["balance"]:
                                expected[a["id"], b["id"]] += 1
        assert found == expected
        assert len(found) == (109632 if together else 109440)


def test_streamed_questions_agree_with_explicit_positions_and_links():
    from app import statement_questions as q

    left, right = tuple(range(1, 70, 2)), tuple(range(2, 71, 2))
    complete = [(left[:4], right[:3])]
    existing = set(left[:4]+right[:3])
    # A complete comparison is partially repeated in an irregular block.
    # Reuse of a row in another reason is not a second copy of its pair.
    # Linked items include one question and one new, independent voucher.
    links = {(1, 8): "related", (5, 27): "related", (1, 76): "related"}
    known = {(a, b) for a in left for b in right if a % 7 != b % 7}
    extra = frozenset(left[:4]), frozenset(right[:3])
    possible = {frozenset((a, b)) for a, b in known}
    possible.update(frozenset((a, b)) for a in extra[0] for b in extra[1])
    possible.update(frozenset(pair) for pair in links)

    def blocks(focus=None):
        for x in range(7):
            a = tuple(f for f in left if f % 7 == x)
            b = tuple(f for f in right if f % 7 != x)
            if focus is None or focus in a or focus in b:
                yield a, b, True

    rows = {i: [{"identity": (i,)}] for i in [*left, *right, 76]}
    for limit in (1, 65536):
        prints, _, bands, wide = q._index(complete, existing, blocks, limit)
        [group] = same_side_pairs._with_links([], set(), links, rows, prints=prints, bands=bands, wide=wide)
        assert bool(group["wide"]) == (limit == 1)
        if wide:
            assert len(wide.later) == 70
            assert len(wide._near) == 0
        for anchor in (None, 1, 70, 33, 76):
            order = sorted(rows, key=lambda fid: (fid != anchor, fid))
            expected = [(a, b) for i, a in enumerate(order) for b in order[i+1:] if frozenset((a, b)) in possible]
            assert len(expected) == len(possible)
            for start in range(0, len(expected)+64, 64):
                assert same_side_pairs._oversize_page(group, anchor, start, 64) == (
                    len(expected), expected[start:start+64])
            for i, a in enumerate(order):
                for b in order[i+1:]:
                    reason = links.get(tuple(sorted((a, b))))
                    if not reason and frozenset((a, b)) in possible:
                        reason = "statement"
                    assert same_side_pairs._pair_relation(group, a, b) == reason


def test_irregular_overlap_through_the_group_api(client, database, make_case):
    """One differing balance per account. All other positions need
    review. Known but different endings cannot supply each other.
    """
    case = int(make_case("SYN irregular movements"))
    n = 67
    sheet = [_post(_new(161, j), _id(6200+i), _id(8500+j), (1 if j % 2 else -1)*(613+j), "",
                   30506+i if i % 6 == j else None, "CNY" if j < 4 else "USD")
             for i in range(n) for j in range(6)]
    register(client, case, _source("irregular", sheet))
    cold_reopen(database)
    originals, _ = _inventory(client, case, [sheet])
    assert len(originals) == len(sheet)
    assert not db.q_raw("select * from same_side_group_pairs where case_id=?", [case])
    groups, _ = same_side_pairs._groups(case)
    assert len(groups) == 6 and all(g.get("wide") for g in groups)
    group = groups[0]
    members = set(group["members"])
    assert len(members) == n
    peer = originals[next(iter(members))].split(",")[2]
    assert members == {f for f, line in originals.items() if line.split(",")[2] == peer}
    known = {f for f in members if originals[f].split(",")[6]}
    total = n*(n-1)//2 - len(known)*(len(known)-1)//2
    assert total > 0 and len(known) > 1
    key = group["key"]
    url = f"/api/v1/cases/{case}/same-side-groups/{key}/pairs"
    for anchor in (max(known), max(members - known)):
        order = sorted(members, key=lambda f: (f != anchor, f))
        expected = [tuple(sorted((a, b))) for i, a in enumerate(order) for b in order[i+1:]
                    if a not in known or b not in known]
        assert len(expected) == total
        for start in (0, 63, total-9):
            page = client.get(url, params={"offset": start, "anchor": anchor, "limit": 64}).raise_for_status().json()
            assert page["total"] == total and int(page["anchor"]) == anchor
            assert [(int(item["left"]["id"]), int(item["right"]["id"])) for item in page["items"]] == (
                expected[start:start+64])
            assert all(item["relation"] == "statement" and item["judged"] is None for item in page["items"])

    def decide(ids, verdict):
        revision = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()["analysis_revision"]
        return client.post(f"/api/v1/cases/{case}/same-side-decisions", json={
            "group_key": key, "member_ids": list(map(str, ids)), "analysis_revision": revision, "verdict": verdict})

    assert decide(sorted(known)[:2], "same").status_code == 422
    decide(expected[0], "separate").raise_for_status()
    cold_reopen(database)
    _inventory(client, case, [sheet])
    result = client.get(url, params={"anchor": anchor, "limit": 1}).raise_for_status().json()
    assert result["total"] == total
    [item] = result["items"]
    assert item["judged"] == "separate" and item["withdrawable"]
    assert tuple(int(item[side]["id"]) for side in ("left", "right")) == expected[0]
    decide(expected[0], "open").raise_for_status()
    _inventory(client, case, [sheet])
    result = client.get(url, params={"anchor": anchor, "limit": 1}).raise_for_status().json()
    assert result["total"] == total and result["items"][0]["judged"] is None


@pytest.mark.parametrize("verdict", ["same", "separate"])
def test_late_competing_number_suspends_the_old_match_without_losing_the_answer(
        client, database, make_case, verdict):
    case = int(make_case("SYN a decision and a later contradiction"))
    peer, serial = _id(3333), _ref(23, 1)
    left, right = (_post(EPOCH, _id(i), peer, -357, serial, None, "USD") for i in (51, 52))
    untouched = _post(EPOCH-timedelta(days=1), _id(80), _id(900), 714, _ref(40, 8), 1337, "CNY")
    books = [[left, untouched], [right]]
    late = [_post(EPOCH+timedelta(days=1), _id(53), peer, 961, "0"+serial, None, "CNY")]
    for i, sheet in enumerate(books):
        register(client, case, _source(f"evidence{i}", sheet))
    _settled(case)
    _answer(client, case, verdict)

    def fact(cid):
        [item] = same_side_pairs._decisions(cid)
        assert item["verdict"] == verdict and item["scope"] == "pair"
        return {frozenset(item["left"]), frozenset(item["right"])}

    def available(cid):
        _settled(cid)
        actual = _support(cid, books)
        by_line = {value: key for key, value in actual.items()}
        ids = {by_line[left], by_line[right]}
        _, item = _pair(client, cid)
        assert {int(item[end]["id"]) for end in ("left", "right")} == ids
        assert item["judged"] == verdict and item["withdrawable"]
        assert not same_side_pairs.undecided_count(cid)
        folds = db.q_raw("select flow_id,kept_id from fact_fold_members where case_id=?", [cid])
        if verdict == "same":
            # The representative has its own membership row.
            first = min(books, key=lambda sheet: sha256(_source("SYN", sheet)[1]).digest())
            kept = by_line[first[0]]
            assert Counter((r["flow_id"], r["kept_id"]) for r in folds) == Counter((i, kept) for i in ids)
        else:
            assert not folds
        stats = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()
        assert stats["flows"] == (2 if verdict == "same" else 3)
        assert {t["currency"]: t["amount"] for t in stats["amount_totals"]} == {
            "CNY": "7.14", "USD": "3.57" if verdict == "same" else "7.14"}

    original = fact(case)
    available(case)
    competitor = _source("refuted", late)
    register(client, case, competitor)
    cold_reopen(database)
    _inventory(client, case, [*books, late])
    restored = int(import_package(client, exported(client, case)).raise_for_status().json()["case_id"])
    for cid in (restored, case):
        _inventory(client, cid, [*books, late])
        assert not same_side_pairs.undecided_count(cid)
        assert fact(cid) == original
        [batch] = db.q_raw("""select o.batch_id from import_source_operations o
            join import_sources s using(case_id,source_id)
            where o.case_id=? and o.active and s.sha256=?""", [cid, sha256(competitor[1]).hexdigest()])
        assert withdraw(client, cid, batch) == 200
        assert withdraw(client, cid, batch) == 404
        cold_reopen(database)
        available(cid)
        assert fact(cid) == original
        _answer(client, cid, "open")
        _inventory(client, cid, books)
        assert same_side_pairs.undecided_count(cid) == 1
