"""A stored identity can lose or regain its last physical witness without a write."""
from contextlib import contextmanager

import pytest

from app import account_identity, analysis_snapshot, db, same_side_pairs
from app.services import imports
from benchmarks import upgrade_books as books
from test_cross_source_support import cold_reopen, register
from test_dual_statement_proof import _check, _settled, truth


@contextmanager
def _absent(case, source):
    session = imports._source_session(case, source["source_id"])
    retained = imports._path(session["import_id"], session["suffix"])
    aside = retained.with_suffix(".SYN-absent")
    assert retained.is_file() and not aside.exists()
    retained.rename(aside)
    try:
        yield
    finally:
        assert not retained.exists()
        aside.rename(retained)


def _pending(case, client):
    _settled(case)
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert (stats["flows"], same_side_pairs.undecided_count(case)) == (88, 44)
    assert stats["funds"]["count"] == {"lower": 0, "upper": 88}
    assert stats["funds"]["confirmed_event_count"] == 0
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "25626.00"}]
    for name in ("standing_ledger_identities", "standing_ledger_leg_folds", "same_side_folds"):
        assert not db.q_raw(f"select 1 from {name} where case_id=?", [case])
    pairs = db.q_raw("""select p.group_key,p.relation,p.judged,
                  a.source_row x,b.source_row y,f.amount,g.amount other_amount,
                  f.currency,g.currency other_unit
            from same_side_group_pairs p
            join flow_sources a on a.case_id=p.case_id and a.flow_id=p.left_id
            join flow_sources b on b.case_id=p.case_id and b.flow_id=p.right_id
            join flows f on f.case_id=p.case_id and f.id=p.left_id
            join flows g on g.case_id=p.case_id and g.id=p.right_id where p.case_id=?""", [case])
    assert len({row["group_key"] for row in pairs}) == 44
    assert sorted((*sorted([row["x"], row["y"]]), row["relation"], row["judged"], row["amount"],
                   row["other_amount"], row["currency"], row["other_unit"]) for row in pairs) == [
        (i, i+44, "statement", None, m[2], m[2], "CNY", "CNY") for i, m in enumerate(truth(), 1)]


def _open(database):
    if database._con is not None:
        cold_reopen(database)
    with db.read_lock():
        db.con()


def test_missing_original_on_first_reopen_and_its_return(client, database, make_case, monkeypatch):
    case = int(make_case("SYN unmounted statement"))
    first = books._exports(books._statement())[0]
    source = register(client, case, first)
    _check(case, client, [first])
    initial = analysis_snapshot.revision(case)
    comparisons = []
    compare = account_identity._compared

    def watch(cid):
        comparisons.append(cid)
        return compare(cid)

    monkeypatch.setattr(account_identity, "_compared", watch)
    with _absent(case, source):
        _open(database)
        _pending(case, client)
        missing = analysis_snapshot.revision(case)
        assert missing != initial
        _open(database)
        _pending(case, client)
        assert analysis_snapshot.revision(case) == missing
        assert comparisons == [case]
    _open(database)
    _check(case, client, [first], inspect_export=True)
    restored = analysis_snapshot.revision(case)
    assert restored != missing
    _open(database)
    _check(case, client, [first])
    assert analysis_snapshot.revision(case) == restored
    assert comparisons == [case, case]


@pytest.mark.parametrize("rollback", [False, True])
def test_upgrade_without_original_does_not_certify_either_count(client, database, make_case, monkeypatch, rollback):
    case = int(make_case("SYN disputed initial count"))
    first = books._exports(books._statement())[0]
    source = register(client, case, first)
    _check(case, client, [first])
    with _absent(case, source):
        with db.transaction():
            db.x("update ledger_identity_state set policy='ledger-identity-v2+62d3-listing-3' where case_id=?", [case])
            db.x("update same_side_state set policy='same-side-pending-v10+62d3-print-1' where case_id=?", [case])
        if rollback:
            with monkeypatch.context() as fault:
                rebuild = same_side_pairs.rebuild

                def interrupted(cid):
                    rebuild(cid)
                    raise RuntimeError("SYN loss before publish")

                fault.setattr(same_side_pairs, "rebuild", interrupted)
                with pytest.raises(RuntimeError, match="SYN loss before publish"):
                    _open(database)
                assert database._con is None
                check = db.duckdb.connect(str(database.DB_PATH), read_only=True)
                try:
                    assert check.execute("""select s.policy,i.policy from same_side_state s
                              join ledger_identity_state i using(case_id) where s.case_id=?""", [case]).fetchone() == (
                        "same-side-pending-v10+62d3-print-1", "ledger-identity-v2+62d3-listing-3")
                    assert check.execute("select count(*) from flow_sources where case_id=?", [case]).fetchone() == (88,)
                finally:
                    check.close()
        _open(database)
        _pending(case, client)
    _open(database)
    _check(case, client, [first])


@pytest.mark.parametrize("flapping", [False, True])
def test_original_changes_between_storage_and_publication(client, database, make_case, monkeypatch, flapping):
    case = int(make_case("SYN publication gap"))
    first = books._exports(books._statement())[0]
    register(client, case, first)
    _check(case, client, [first])
    with db.transaction():
        db.x("update ledger_identity_state set recheck='pending' where case_id=?", [case])
        # Rebuild from a stale policy so there is a separate publication.
        db.x("update ledger_identity_state set policy='SYN earlier reader' where case_id=?", [case])
    available = [True]
    publish = account_identity._taking_up
    observed = []

    def changed(cid):
        observed.append(cid)
        if len(observed) == 1 or flapping:
            available[0] = not available[0]
        return publish(cid)

    with monkeypatch.context() as fault:
        fault.setattr(imports, "source_is_available", lambda *_: available[0])
        fault.setattr(account_identity, "_taking_up", changed)
        account_identity.ensure_all()
        assert account_identity.wait_idle(60)
        assert observed == [case, case]
        assert not db.q_raw("select 1 from standing_ledger_identities where case_id=?", [case])
        if flapping:
            assert account_identity.unread(case) == "failed"
            assert not db.q_raw("select 1 from standing_ledger_leg_folds where case_id=?", [case])
        else:
            _pending(case, client)
    _open(database)
    _check(case, client, [first])


def test_statement_retention_changes_do_not_consume_an_open_reread_revert(
        client, database, make_case, monkeypatch, former_amount_sign_reading):
    from decimal import Decimal
    from app.services import upgrade_reread
    from test_upgrade_reread import HEADER, ROWS, counted, load, revert_current, status, upgrade

    case = int(make_case("SYN ledger witness and reread"))
    source = register(client, case, books._exports(books._statement())[0])
    load(client, case, HEADER + ROWS)
    _settled(case)
    before = counted(client, case)
    assert before == (46, "12943.00")
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    _settled(case)
    after = counted(client, case)
    assert after == (before[0]+1, format(Decimal(before[1])+20, ".2f"))
    assert status(client, case)["revert_available"]
    active, = db.q_raw("""select s.source_id from import_sources s
           join import_source_operations op using(case_id,source_id)
           join import_sources old on s.case_id=old.case_id and s.sha256=old.sha256 and s.size_bytes=old.size_bytes
           where s.case_id=? and op.active and old.source_id=?""", [case, source["source_id"]])
    # A replaced registration retains its old file for revert. Only
    # the active registration can provide a current statement witness.
    if active["source_id"] != source["source_id"]:
        with _absent(case, source):
            _open(database)
            _settled(case)
            assert same_side_pairs.undecided_count(case) == 0
            assert counted(client, case) == after
    with _absent(case, active):
        _open(database)
        _settled(case)
        assert same_side_pairs.undecided_count(case) == 44
        assert counted(client, case) == (after[0]+44, format(Decimal(after[1])+12813, ".2f"))
        assert status(client, case)["revert_available"]
    _open(database)
    _settled(case)
    assert counted(client, case) == after
    assert revert_current(client, case).status_code == 200
    _settled(case)
    assert status(client, case)["state"] == "reverted"
    assert counted(client, case) == before
    assert same_side_pairs.undecided_count(case) == 0
