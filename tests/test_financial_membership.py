"""An operation may reuse membership, never endpoints, decisions or authorizations."""
from decimal import Decimal

import pytest

from app import account_identity, analytics, db, financial_membership as membership, native
from test_case_stats_coverage import shared_pair

pytestmark = pytest.mark.skipif(native.core is None, reason="build the native ledger")


def _rows(source, case):
    return db.q_raw(f"select * from {source} where case_id=? order by id", [case])


def _equal(case):
    for known, reference in ((db.case_source_flows(case), "source_effective_flows"),
                             (db.case_flows(case), "effective_flows"),
                             (db.ledger_keys(case), "ledger_key_flows")):
        assert _rows(known, case) == _rows(reference, case)


def _base(cid, ident):
    db.x("""insert into flows(case_id,id,trade_time,self_account,payer_account,payee_account,amount,currency)
        values(?,?,timestamp '1970-01-01','SYN0101','SYN0101','SYN-PEER',?,'USD')""",
        [cid, ident, Decimal("9999999999999999.99")])


@pytest.mark.parametrize("cancelled", [True, False])
def test_scope_holds_only_eligibility_and_does_not_cross_cases(client, make_case, monkeypatch, cancelled):
    main, other = make_case("SYN scoped"), make_case("SYN isolated")
    if cancelled:
        shared_pair(client, main, zero_witness=True)
        assert account_identity.wait_idle(90)
    _base(main, 2**53+3)
    _base(other, 2**53+5)
    monkeypatch.setattr(membership, "_MIN_ROWS", 1)
    with db.transaction():
        with membership.fixed(main):
            assert db.case_flows(main).startswith("scoped_case_rows")
            assert db.case_flows(other) == f"case_effective_flows({other})"
            _equal(main)
            _equal(other)
            # Identity derivation may change inside the scope. It must
            # be read anew, even though source membership remains fixed.
            db.x("insert into account_spellings values(?,'SYN0101','SYN-0101')", [main])
            _equal(main)
            assert _rows(db.ledger_keys(main), main)[-1]["self_account"] == "SYN-0101"
            with membership.fixed(other):
                assert db.case_flows(other).startswith("scoped_case_rows")
                assert not db.case_flows(main).startswith("scoped_case_rows")
                _equal(other)
            _equal(main)
        assert db.case_flows(main) == f"case_effective_flows({main})"
    assert membership._SCOPE.get() is None
    with db.read_snapshot(), membership.fixed(main):
        _equal(main)


def test_exception_resets_the_scope_and_the_denominator(make_case, monkeypatch):
    cid = make_case("SYN rollback")
    _base(cid, 1)
    monkeypatch.setattr(membership, "_MIN_ROWS", 1)
    with pytest.raises(RuntimeError, match="SYN abort"):
        with db.transaction(), membership.fixed(cid):
            _equal(cid)
            raise RuntimeError("SYN abort")
    assert membership._SCOPE.get() is None
    _base(cid, 2)
    with db.read_lock(), membership.fixed(cid):
        assert len(_rows(db.case_flows(cid), cid)) == 2
    assert membership._SCOPE.get() is None


def test_the_analysis_denominator_uses_the_same_cancellation_reading(client, make_case, monkeypatch):
    case = make_case("SYN reading all exclusions")
    shared_pair(client, case, zero_witness=True)
    assert account_identity.wait_idle(90)
    _base(case, 2**53 + 1)
    monkeypatch.setattr(membership, "_MIN_ROWS", 1)
    measured = analytics.run_all(case)
    assert measured["source_snapshot"]["import_coverage"]["excluded_flows"] == 1
    with monkeypatch.context() as old:
        old.setattr(native, "core", None)
        assert measured == analytics.run_all(case)
    monkeypatch.setattr(membership, "_MAX_EXCLUDED", 0)
    with db.read_lock(), membership.fixed(case):
        assert not db.case_flows(case).startswith("scoped_case_rows")
        _equal(case)


def test_source_only_facts_do_not_retain_live_account_keys_or_survive_copied_contexts(
        client, make_case, database, monkeypatch):
    from contextvars import copy_context
    from app import account_keys, own_transfers
    from test_own_account_transfers import A, BOOK, CARD, FLAGGED, _csv, _import
    case = make_case("SYN own direction shifts twice")
    _import(client, case, "book.csv", _csv(FLAGGED, BOOK))
    assert account_identity.wait_idle(60)
    monkeypatch.setattr(membership, "_MIN_ROWS", 1)

    def own():
        return database.q_raw("select direction,own from own_transfers where case_id=? order by direction", [case])

    with database.transaction() as connection:
        assert not own()
        with membership.fixed(case):
            copied = copy_context()
            assert membership.source_cache(case) == {}
            account_keys.refresh(case)
            database.x("insert into account_spellings values(?,?,?)", [case, CARD, A])
            assert own_transfers.refresh(connection, case)
            assert own() == [{"direction": "in", "own": True}, {"direction": "out", "own": True}]
            assert "raw_own_mentions" in membership.source_cache(case)
            database.x("delete from account_spellings where case_id=?", [case])
            assert own_transfers.refresh(connection, case) and not own()
            assert copied.run(membership.source_cache, case) is membership.source_cache(case)
        assert copied.run(membership.source_cache, case) is None
        assert copied.run(database.case_flows, case) == f"case_effective_flows({case})"
    assert membership.source_cache(case) is None
