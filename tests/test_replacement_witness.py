"""Identity authority follows the active registration, separate from the rollback copy."""
from collections import Counter
from datetime import datetime
from decimal import Decimal

from app import db, same_side_pairs
from app.services import upgrade_reread
from benchmarks import upgrade_books as books
from test_cross_source_support import register
from test_dual_statement_proof import _settled
from test_ledger_publication import _positions
from test_ledger_witness import _open
from test_statement_retained import _replacement
from test_upgrade_reread import HEADER, ROWS, load, revert_current, status, upgrade


def test_reread_and_revert_with_different_retained_contents(
        client, database, make_case, monkeypatch, former_amount_sign_reading):
    case = int(make_case("SYN replacement and previous registration"))
    original = books._exports(books._statement())[0]
    old = register(client, case, original)
    load(client, case, HEADER + ROWS)

    def check(upload, *, upgraded, intact):
        _settled(case)
        links = _positions(case, upload)
        effective = 44 if intact else 88
        copies = Counter(r["kept"] for r in links)
        assert len(copies) == effective and set(copies.values()) == {2 if intact else 1}
        assert same_side_pairs.undecided_count(case) == (0 if intact else 44)
        # Check the unrelated source independently, including its three
        # distinct roles under the previous and the new reading.
        expected = [(10, "000202", "000101", "100.00"),
                    (11, "000101", "000303", "20.00" if upgraded else "-20.00"),
                    (12, "000101", "000404", "30.00")]
        rows = db.q_raw("""select l.source_row,r.source_row printed,f.trade_time,f.self_account,
                     f.payer_account,f.payee_account,f.amount,f.currency
              from flows f join flow_sources l on l.case_id=f.case_id and l.flow_id=f.id
              join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
              join import_source_operations o on o.case_id=l.case_id and o.source_id=l.source_id and o.active
              where f.case_id=? and l.source_id<>? order by f.trade_time""", [case, upload["source_id"]])
        assert [tuple(r.values()) for r in rows] == [
            (i, i+1, datetime(2026, 3, 1, h), "000101", payer, payee, Decimal(value), "CNY")
            for i, (h, payer, payee, value) in enumerate(expected, 1)]
        # The older signed observation has no financial effect. Retain
        # its physical row through both the upgrade and its rollback.
        payments = [Decimal(row[-1]) for row in expected if Decimal(row[-1]) > 0]
        view = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
        n = effective + len(payments)
        assert (view["flows"], view["funds"]["observation_count"]) == (n, 88 + len(payments))
        assert view["funds"]["count"] == {"lower": 0, "upper": n}
        total = Decimal("12813.00" if intact else "25626.00") + sum(payments)
        assert view["amount_totals"] == [{"currency": "CNY", "amount": format(total, ".2f")}]
        return links

    check(old, upgraded=False, intact=True)
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    _settled(case)
    [active] = db.q_raw("""select s.source_id from import_sources s
        join import_source_operations op using(case_id,source_id)
        join import_sources prior on prior.case_id=s.case_id and prior.sha256=s.sha256 and prior.size_bytes=s.size_bytes
        where s.case_id=? and op.active and prior.source_id=?""", [case, old["source_id"]])
    assert active["source_id"] != old["source_id"]
    posted = check(active, upgraded=True, intact=True)
    with _replacement(case, old, original[1]):
        _open(database)
        assert check(active, upgraded=True, intact=True) == posted
    with _replacement(case, active, original[1]):
        _open(database)
        held = check(active, upgraded=True, intact=False)
        assert [r["id"] for r in held] == [r["id"] for r in posted]
        assert status(client, case)["revert_available"]
    _open(database)
    assert check(active, upgraded=True, intact=True) == posted
    assert revert_current(client, case).status_code == 200
    _settled(case)
    assert status(client, case)["state"] == "reverted"
    check(old, upgraded=False, intact=True)


def test_committed_registration_is_recovered_once_even_when_the_content_changed(
        client, database, make_case, monkeypatch):
    from app.services import imports
    from test_dual_statement_proof import _check
    from test_ledger_publication import _check_screen

    case = int(make_case("SYN already committed"))
    original = books._exports(books._statement())[0]
    upload = register(client, case, original)
    sid = upload["source_id"]
    _check(case, client, [original], inspect_export=True)

    def receipt():
        [row] = db.q_raw("select result_json from import_sessions where case_id=? and import_id=?", [case, sid])
        return row["result_json"]

    def operation():
        return db.q_raw("""select o.source_id,o.active,o.batch_id,b.id from import_source_operations o
            join batches b on b.case_id=o.case_id and b.id=o.batch_id where o.case_id=?""", [case])

    announced = receipt()
    registered = operation()
    assert announced and len(registered) == 1 and registered[0]["active"]
    positions = _positions(case, upload)
    with db.transaction():
        db.x("update import_sessions set stage='importing',owner_token='SYN-old-worker' where case_id=? and import_id=?",
             [case, sid])
    work = []
    run = imports._run

    def worker(*args, **kw):
        work.append(True)
        return run(*args, **kw)

    monkeypatch.setattr(imports, "_run", worker)
    with _replacement(case, upload, original[1]):
        for turn in range(2):
            _open(database)
            assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
            current = imports.progress(str(case), sid)
            assert current["stage"] == "done" and current["result"]["source_id"] == sid
            assert receipt() == announced and operation() == registered
            _settled(case)
            _check_screen(client, case, upload, pending=None, questions=44, exported=turn == 0)
    _open(database)
    _check(case, client, [original], inspect_export=True)
    assert _positions(case, upload) == positions
    assert receipt() == announced and operation() == registered and not work
