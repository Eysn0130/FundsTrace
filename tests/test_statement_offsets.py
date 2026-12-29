"""Independent synthetic statements with a single proven debit and its offset."""
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from itertools import product

import pytest

from app import account_identity, db, native, source_ledger, statement_offsets
from test_cases import exported, import_package
from test_cross_source_support import register, withdraw
from test_export_integrity import records, workbook
from test_ledger_witness import _absent, _open

HEAD = "交易时间,本方账号,对方账号,交易金额,收付标志,余额,交易币种,交易流水号,摘要"
A, B, C = "000SYNA", "000SYNB", "000SYNC"


def _source(name, rows):
    return name+".csv", ("\n".join([HEAD] + [",".join(r) for r in rows])+"\n").encode()


def _book():
    return [
        ("2040-09-09 11:02:09", A, C, "5.66", "进", "105.66", "CNY", "SYN-FF1", "转账"),
        ("2040-09-09 11:42:19", A, B, "16.03", "出", "89.63", "CNY", "SYN-ISSUE-BK9", "转账"),
        ("2040-09-09 11:42:36", A, B, "16.03", "进", "105.66", "CNY", "SYN-ISSUE-BK9", "转账冲正"),
        ("2040-09-09 12:02:09", A, C, "2.42", "出", "103.24", "CNY", "SYN-FF2", "转账")]


def _split():
    rows = _book()
    return [_source("SYN-start", rows[:2]), _source("SYN-end", rows[2:])]


def _settle(case):
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    assert account_identity.unread(case) is None


def _page(client, case, *, count, amount):
    _settle(case)
    url = f"/api/v1/cases/{case}"
    stats = client.get(url + "/stats").raise_for_status().json()
    assert stats["flows"] == count
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": amount}]
    assert stats["funds"]["observation_count"] == count
    assert stats["funds"]["count"] == {"lower": 0, "upper": count}
    assert stats["undecided_groups"] == []
    page = client.get(url + "/flows").raise_for_status().json()
    assert len(page["items"]) == len({item["id"] for item in page["items"]})
    return stats, sorted(page["items"], key=lambda item: item["trade_time"])


def _row(entry):
    return entry["trade_time"], entry["payer_account"], entry["payee_account"], entry["amount"], entry["currency"]


def _expected(row):
    stamp, owner, peer, amount, direction, _, unit, _, _ = row
    payer, payee = (owner, peer) if direction == "出" else (peer, owner)
    return stamp, payer, payee, amount, unit


def _check(client, case, *, full=False, available=True, copies=(1, 1)):
    stats, items = _page(client, case, count=2, amount="8.08")
    rows = _book()
    assert list(map(_row, items)) == list(map(_expected, rows))
    assert list(map(_row, (v for v in items if not v.get("source_ledger")))) == [
        _expected(rows[0]), _expected(rows[3])]
    assert stats["source_ledger"] == {
        "count": 2, "paired_count": 2, "zero_count": 0, "unknown_effect_count": 0}
    assert source_ledger.question_counts(case)["possible_reversal"] == 0
    assert not source_ledger.reversal_suspects(case, [v["id"] for v in items])
    peer = {1: 2, 2: 1}
    sources = [Counter(), Counter()]
    for i, (row, item) in enumerate(zip(rows, items)):
        proof = item.get("source_ledger")
        if i in peer:
            assert (proof["economic_effect"], proof["economic_amount"], proof["source_row"],
                    proof["direction"], proof["source_direction"], proof["self_account"]) == (
                        "paired_cancellation", "0.00", 2 + i % 2, "out" if i == 1 else "in", row[4], A)
            assert items[peer[i]]["id"] in source_ledger.reversal_suspect_note(case, item["id"])
        if not full:
            continue
        url = f"/api/v1/cases/{case}/flows/{item['id']}/sources"
        links = client.get(url).raise_for_status().json()
        assert links["total"] == len(links["items"]) == copies[i//2]
        for position in links["items"]:
            assert (position["sha256"], position["member_row"], position["source_available"]) == (
                sha256(_split()[i//2][1]).hexdigest(), 2 + i % 2, available)
            sources[i//2][position["source_id"]] += 1
            assert (position["observation_flow_id"], position["observation_account"],
                    position["observation_amount"], position["observation_currency"],
                    position["observation_balance"]) == (item["id"], A, row[3], "CNY", row[5])
            details = position["record_details"]
            assert details.get("statement_reversal_peer") == (items[peer[i]]["id"] if i in peer else None)
            assert details.get("statement_reversal_policy") == (statement_offsets.POLICY if i in peer else None)
            assert details.get("reversal_role") == ("reversal" if i == 2 else None)
    if full:
        assert not sources[0].keys() & sources[1].keys()
        assert [sorted(c.values()) for c in sources] == [[2]*n for n in copies]
    return [item["id"] for item in items]


def _track(client, case, ids):
    client.post("/api/track", json={"case_id": str(case), "flow_ids": list(map(int, ids))}).raise_for_status()
    graph = client.get("/api/graph", params={"case_id": case}).raise_for_status().json()
    assert graph["ledgers_unread"] is None and not graph["same_side_pending"]
    assert Counter(str(i) for edge in graph["edges"] for i in edge["ids"]) == Counter(ids)
    for edge in graph["edges"]:
        [key] = edge["ids"]
        i = ids.index(str(key))
        _, payer, payee, price, unit = _expected(_book()[i])
        assert (edge["source"], edge["target"]) == (payer, payee)
        assert not edge.get("possible_reversal")
        if i in (1, 2):
            assert edge["kind"] == "source_ledger"
            assert not edge["amount_totals"]
        else:
            assert edge["amount_totals"] == [{"currency": unit, "amount": price}]
    book = workbook(client, str(case))
    raw = records(book["原始账簿观察"])
    assert Counter(str(item["原流水ID"]) for item in raw) == Counter(ids)
    for entry in raw:
        i = ids.index(str(entry["原流水ID"]))
        row = _book()[i]
        assert (str(entry["交易时间"]), entry["付款账号"], entry["收款账号"],
                Decimal(str(entry["观察金额"])), entry["币种"]) == (
            row[0], *_expected(row)[1:3], Decimal(row[3]), row[6])
        assert (entry["本方账号"], Decimal(str(entry["本方原余额"])), entry["原流水号"]) == (
            A, Decimal(row[5]), row[7])
    tracked = records(book["追踪流水"])
    assert Counter(str(item["流水ID"]) for item in tracked) == Counter(ids)
    for entry in tracked:
        i = ids.index(str(entry["流水ID"]))
        assert (entry["记录含义"], entry["资金影响"]) == (
            ("来源记账", "已匹配抵销") if i in (1, 2) else ("有效交易", "按资金统计"))
        assert Decimal(str(entry["交易金额"])) == Decimal(_book()[i][3])
    [counter] = [entry for entry in records(book["待调取账号"]) if entry["账号"] == B]
    assert "资金影响为零" in counter["备注"] and "待核" not in counter["备注"]


def test_same_file_keeps_the_two_non_transaction_rows(client, make_case):
    case = int(make_case("SYN intact"))
    journal = register(client, case, _source("SYN-whole", _book()))
    assert [v["disposition"] for _, v in sorted(journal["rows"].items())] == [
        "imported", "non_transaction", "non_transaction", "imported"]
    _, page = _page(client, case, count=2, amount="8.08")
    assert list(map(_row, page)) == [_expected(_book()[0]), _expected(_book()[3])]


@pytest.mark.parametrize("reverse", [False, True])
def test_both_orders_preserve_the_journals(client, make_case, database, monkeypatch, reverse):
    case = int(make_case("SYN return"))
    invoked = []
    if native.core:
        scan = native.core.returning_movements

        def witness(rows):
            hits = scan(rows)
            invoked.extend(hits)
            return hits
        monkeypatch.setattr(native.core, "returning_movements", witness)
    files = _split()
    for file in reversed(files) if reverse else files:
        register(client, case, file)
    ids = _check(client, case, full=True)
    if native.core:
        assert 2 in invoked
    _open(database)
    assert _check(client, case) == ids
    _track(client, case, ids)
    restored = int(import_package(client, exported(client, str(case))).raise_for_status().json()["case_id"])
    _check(client, restored, full=True, available=False)


def _no_proof(client, case, rows, total):
    stats, page = _page(client, case, count=len(rows), amount=total)
    assert Counter(map(_row, page)) == Counter(map(_expected, rows))
    assert all(not item.get("source_ledger") for item in page)
    assert stats["source_ledger"]["paired_count"] == 0
    assert not db.q_raw("select 1 from statement_reversal_links where case_id=?", [case])
    assert source_ledger.question_counts(case)["possible_reversal"] == 1


def _twice(client, case, source):
    from app import analysis_snapshot
    assert withdraw(client, case, source) == 200
    _settle(case)
    revision = analysis_snapshot.revision(case)
    assert withdraw(client, case, source) == 404
    _settle(case)
    assert revision == analysis_snapshot.revision(case)


def test_receipt_source_loss_copy_restoration_and_withdrawal(client, database, make_case, monkeypatch):
    from app.services import imports
    case = int(make_case("SYN interrupted report"))
    first, last = [register(client, case, file) for file in _split()]
    ids = _check(client, case)
    sid = first["source_id"]

    def receipt():
        [row] = db.q_raw("select result_json from import_sessions where case_id=? and import_id=?", [case, sid])
        return row["result_json"]

    original = receipt()
    assert original
    with db.transaction():
        db.x("update import_sessions set stage='importing',owner_token='SYN-former' where case_id=? and import_id=?",
             [case, sid])
    with _absent(case, first):
        for _ in range(2):
            _open(database)
            assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
            progress = imports.progress(str(case), sid)
            assert progress["stage"] == "done" and progress["result"]["source_id"] == sid
            assert receipt() == original
            _no_proof(client, case, _book(), "40.14")
    _open(database)
    assert _check(client, case) == ids
    with monkeypatch.context() as once:
        once.setattr(statement_offsets, "refresh", lambda *_: pytest.fail("repeat comparison without a change"))
        _open(database)
        assert _check(client, case) == ids
    duplicate = register(client, case, _split()[0])
    assert _check(client, case, full=True, copies=(2, 1)) == ids
    with _absent(case, first):
        _open(database)
        assert _check(client, case) == ids
    _twice(client, case, first)
    _check(client, case, full=True)
    _twice(client, case, duplicate)
    _no_proof(client, case, _book()[2:], "18.45")
    register(client, case, _split()[0])
    _check(client, case, full=True)
    _twice(client, case, last)
    _, page = _page(client, case, count=2, amount="21.69")
    assert list(map(_row, page)) == list(map(_expected, _book()[:2]))


def test_former_case_atomic_upgrade_and_rollback(client, database, make_case, monkeypatch):
    case = int(make_case("SYN prior registrations"))
    with monkeypatch.context() as prior:
        prior.setattr(statement_offsets, "refresh", lambda *_: False)
        for file in _split():
            register(client, case, file)
        _no_proof(client, case, _book(), "40.14")
    with monkeypatch.context() as fault:
        project = account_identity.retire_statement

        def failed(cid):
            project(cid)
            assert db.q_raw("select count(*) n from statement_reversal_links where case_id=?", [cid])[0]["n"] == 2
            raise RuntimeError("SYN interruption before publishing")

        fault.setattr(account_identity, "retire_statement", failed)
        with pytest.raises(RuntimeError, match="SYN interruption before publishing"):
            _open(database)
        assert database._con is None
        con = db.duckdb.connect(str(database.DB_PATH), read_only=True)
        try:
            for table in ("statement_reversal_links", "statement_reversal_marks", "statement_reversal_sources"):
                assert not con.execute(f"select * from {table} where case_id=?", [case]).fetchall()
            assert con.execute("select count(*) from effective_flows where case_id=?", [case]).fetchone() == (4,)
        finally:
            con.close()
    _open(database)
    _check(client, case, full=True)


@pytest.mark.parametrize("reason", ["exact", "spelling", "position", "day"])
def test_later_competing_row_remains_an_independent_payment(client, database, make_case, reason):
    case = int(make_case("SYN subsequent evidence"))
    for file in _split():
        register(client, case, file)
    current = _check(client, case)
    when = {"position": "11:42:26", "day": "00:00:00"}.get(reason, "13:08:06")
    serial = {"exact": "SYN-ISSUE-BK9", "spelling": "syn issue bk9"}.get(reason, "SYN-extra")
    stamp = "2040-09-09" if reason == "day" else "2040-09-09 " + when
    added = (stamp, A, B, "16.03", "出", "87.21", "CNY", serial, "转账")
    later = register(client, case, _source("SYN-later", [added]))
    expected = [*_book(), ("2040-09-09 " + when, *added[1:])]
    _no_proof(client, case, expected, "56.17")
    _open(database)
    _no_proof(client, case, expected, "56.17")
    _twice(client, case, later)
    assert _check(client, case) == current


def test_paged_returning_movements():
    rows = [(i, 1, i, delta, balance, i == 4) for i, (delta, balance) in enumerate(
        [(9, -6), (-7, -13), (5, -8), (-11, -19), (11, -8), (7, -1), (2, 1), (3, 4)])]
    examples = [(rows, [(2, 3, 4, 5)])]
    for i in range(1, 6):
        tied = rows.copy()
        tied[i] = (*rows[i][:2], rows[i+1][2], *rows[i][3:])
        examples.append((tied, []))
    for i, column in product(range(2, 6), (1, 2, 3, 4)):
        if i == 2 and column == 3:
            continue
        missing = rows.copy()
        missing[i] = (*rows[i][:column], 2 if column == 1 else None, *rows[i][column+1:])
        examples.append((missing, []))
    for sample, expected in examples:
        assert statement_offsets._reference([r[1:] for r in sample]) == ([4] if expected else [])
        for bits in product([False, True], repeat=len(sample)-1):
            ends = [0, *(i for i, cut in enumerate(bits, 1) if cut), len(sample)]
            pages = [sample[a:b] for a, b in zip(ends, ends[1:])]
            assert list(statement_offsets._windows(pages)) == expected
    for boundary in range(1, len(rows)):
        data = [(-1, 0, 1, None, None, False)] * (8192 - boundary) + rows
        assert list(statement_offsets._windows([data[:8192], data[8192:]])) == [(2, 3, 4, 5)]
    big = 999_999_999_999_999_999
    extreme = [(8, 2, 1, 1, 1, False), (9, 2, 2, -big, 1-big, False),
               (10, 2, 3, big, 1, True), (11, 2, 4, 1, 2, False)]
    assert list(statement_offsets._windows([extreme])) == [(8, 9, 10, 11)]


@pytest.mark.parametrize("change_proof", [False, True])
def test_reread_replacement_and_physical_witness_on_revert(client, database, make_case, monkeypatch, change_proof):
    from app.services import upgrade_reread
    from test_upgrade_reread import revert_current, status, upgrade_amounts
    case = int(make_case("SYN changed reading"))
    first, _ = [register(client, case, file) for file in _split()]
    original = _check(client, case)
    # Simulate two program readings. One breaks the debit's closing
    # balance by one cent. The other changes the following payment only.
    changes = ({("balance", Decimal("89.63")): Decimal("89.62")} if change_proof else {
        ("amount", Decimal("2.42")): Decimal("2.43"), ("balance", Decimal("103.24")): Decimal("103.23")})
    upgrade_amounts(monkeypatch, changes)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    _settle(case)
    assert status(client, case)["revert_available"]
    [active] = db.q_raw("""select s.source_id from import_sources s join import_source_operations op using(case_id,source_id)
          join import_sources old on s.case_id=old.case_id and s.sha256=old.sha256 and s.size_bytes=old.size_bytes
          where s.case_id=? and op.active and old.source_id=?""", [case, first["source_id"]])
    assert active["source_id"] != first["source_id"]
    if change_proof:
        _no_proof(client, case, _book(), "40.14")
    else:
        with _absent(case, first):
            _open(database)
            stats, _ = _page(client, case, count=2, amount="8.09")
            assert stats["source_ledger"]["paired_count"] == 2
        with _absent(case, active):
            _open(database)
            changed = _book()
            changed[3] = (*changed[3][:3], "2.43", *changed[3][4:])
            _no_proof(client, case, changed, "40.15")
        _open(database)
        _page(client, case, count=2, amount="8.09")
    assert status(client, case)["revert_available"]
    with _absent(case, first):
        revert_current(client, case).raise_for_status()
        _no_proof(client, case, _book(), "40.14")
        assert status(client, case)["state"] == "reverted"
    _open(database)
    assert _check(client, case, full=True) == original


def _contrasts():
    """Two valid returns and independent counterexamples with equal debits."""
    variants = ["short", "refund", "repeat", "mask", "zeros", "payer", "balance",
                "number", "summary", "time", "precision", "currency", "tie", "issued", "again"]
    for i, variant in enumerate(variants):
        book = [list(row) for row in _book()]
        for row in book:
            row[1] = f"SYN-{i+1}-A"
            row[7] += f"-{i+1}"
        adjustment = book[2]
        if variant in ("short", "mask", "zeros"):
            adjustment[7] = book[1][7] = {"short": "17", "mask": "SYN-***-BK9", "zeros": "0000"}[variant]
        elif variant == "refund":
            book[1][4], book[1][5], adjustment[4] = "进", "121.69", "出"
        elif variant == "repeat":
            adjustment[8] = "转账"
        elif variant == "payer":
            adjustment[2] = C
        elif variant == "balance":
            adjustment[5] = "105.65"
        elif variant == "number":
            adjustment[7] += "-other"
        elif variant == "summary":
            adjustment[8] = "转账冲正 原流水号 SYN-CONTRARY"
        elif variant == "time":
            adjustment[0] = "2040-09-10 11:42:36"
            book[3][0] = "2040-09-10 12:02:09"
        elif variant == "precision":
            book[1][0] = "2040-09-09 11:42"
        elif variant == "currency":
            adjustment[6] = "USD"
        elif variant == "tie":
            book[3][0] = adjustment[0]
        elif variant == "issued":
            # A second use of this same issued number has another amount
            # and lies outside the narrow time range.
            book[0][7] = adjustment[7]
        elif variant == "again":
            adjustment[8] = "转账"
            book[3][2:6] = [B, "16.03", "出", "89.63"]
        yield variant, book


def test_equal_value_counterexamples(client, make_case, database):
    case = int(make_case("SYN mixed movement"))
    cases = list(_contrasts())
    for name, side in (("SYN-previous", slice(2)), ("SYN-following", slice(2, 4))):
        source = register(client, case, _source(name, [row for _, book in cases for row in book[side]]))
        assert len(source["rows"]) == 2 * len(cases)
        assert {r["disposition"] for r in source["rows"].values()} == {"imported"}
    for _ in range(2):
        _open(database)
        _settle(case)
        stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
        page = client.get(f"/api/v1/cases/{case}/flows", params={"page_size": 100}).raise_for_status().json()
        actual = Counter((item["self_account"], *_row(item), bool(item.get("source_ledger"))) for item in page["items"])
        expected = Counter()
        totals = Counter()
        for variant, book in cases:
            for pos, row in enumerate(book):
                paired = variant in {"short", "refund"} and pos in (1, 2)
                if len(row[0]) == 16:
                    row[0] += ":00"
                expected[row[1], *_expected(row), paired] += 1
                if not paired:
                    totals[row[6]] += Decimal(row[3])
        assert actual == expected
        assert stats["source_ledger"]["paired_count"] == 4
        assert stats["flows"] == stats["funds"]["observation_count"] == len(cases)*4-4
        assert stats["amount_totals"] == [{"currency": unit, "amount": str(value)} for unit, value in sorted(totals.items())]


def test_loss_during_derivation_does_not_publish_an_unwitnessed_return(
        client, database, make_case, monkeypatch):
    from contextlib import ExitStack
    case = int(make_case("SYN moving source"))
    first, _ = [register(client, case, file) for file in _split()]
    _check(client, case)
    with _absent(case, first):
        _open(database)
        _no_proof(client, case, _book(), "40.14")
    with ExitStack() as lost, monkeypatch.context() as patch:
        project = account_identity.retire_statement
        moved = []

        def concurrent(cid):
            project(cid)
            if not moved:
                moved.append(cid)
                lost.enter_context(_absent(case, first))

        patch.setattr(account_identity, "retire_statement", concurrent)
        _open(database)
        assert moved == [case]
        _no_proof(client, case, _book(), "40.14")
    _open(database)
    _check(client, case)


@pytest.mark.parametrize("which", ["words", "unlocated"])
def test_competition_inside_original_evidence(client, make_case, which):
    case = int(make_case("SYN conflicting claims"))
    rows = _book()
    if which == "words":
        rows[2] = (*rows[2][:-1], "转账冲正 原流水号 SYN-ISSUE-BK9 原流水号 SYN-ANOTHER")
    for i in (0, 2):
        register(client, case, _source("SYN-" + str(i), rows[i:i+2]))
    expected = rows.copy()
    if which == "unlocated":
        other = ("2040-09-09 15:09:01", C, B, "3.19", "进", "7.19", "CNY", "SYN-extra", "转账")
        uncertain = ("2040-09-09 11:42:26", A, B, "16.03", "", "", "CNY", "SYN-ISSUE-BK9", "转账")
        later = register(client, case, _source("SYN-late", [other, uncertain]))
        assert later["rows"][3]["disposition"] == "unresolved"
        expected.append(other)
    _settle(case)
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert stats["flows"] == len(expected)
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "43.33" if which == "unlocated" else "40.14"}]
    assert stats["source_ledger"]["paired_count"] == 0
    current = db.q_raw("select * from source_effective_flows where case_id=?", [case])
    assert Counter((str(x["trade_time"]), x["payer_account"], x["payee_account"],
                    str(x["amount"]), x["currency"]) for x in current) == Counter(map(_expected, expected))


@pytest.mark.parametrize("answer", ["same", "separate"])
def test_rival_reappears_with_its_original_user_answer(client, database, make_case, answer):
    case = int(make_case("SYN held judgement"))
    for file in _split():
        register(client, case, file)
    ids = _check(client, case)
    rival = list(_book()[1])
    rival[7] = ""
    source = _source("SYN-rival", [rival])
    later = register(client, case, source)

    def read(current, expected):
        _settle(current)
        [item] = db.q_raw("select group_key from same_side_group_pairs where case_id=?", [current])
        url = f"/api/v1/cases/{current}/same-side-groups/{item['group_key']}/pairs"
        [pair] = client.get(url).raise_for_status().json()["items"]
        assert pair["judged"] == expected
        assert sorted(pair[side]["source_row"] for side in ("left", "right")) == [2, 3]
        stats = client.get(f"/api/v1/cases/{current}/stats").raise_for_status().json()
        assert stats["flows"] == (4 if expected == "same" else 5)
        assert stats["funds"]["observation_count"] == 5
        total = "40.14" if expected == "same" else "56.17"
        assert stats["amount_totals"] == [{"currency": "CNY", "amount": total}]
        assert not stats["source_ledger"]["paired_count"]
        return {"group_key": item["group_key"], "member_ids": [pair[k]["id"] for k in ("left", "right")],
                "analysis_revision": stats["analysis_revision"], "verdict": answer}

    client.post(f"/api/v1/cases/{case}/same-side-decisions", json=read(case, None)).raise_for_status()
    read(case, answer)
    _twice(client, case, later)
    assert _check(client, case) == ids
    _open(database)
    assert _check(client, case) == ids
    register(client, case, source)
    read(case, answer)
    restored = int(import_package(client, exported(client, str(case))).raise_for_status().json()["case_id"])
    read(restored, answer)
