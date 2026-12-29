"""A statement without aliases still uses live folds and source eligibility."""
from datetime import datetime
from decimal import Decimal

import pytest

from app import account_identity, analysis_snapshot, comparison_keys, db, financial_membership, mirror_candidates, native

pytestmark = pytest.mark.skipif(native.core is None, reason="Build the native ledger comparison")


def _physical(case):
    for ident, own, left, right in [
        (100, "SYN-B", "SYN-B", "SYN-A"),
        (101, "SYN-B", "SYN-A", "SYN-B"),
        (102, "SYN-C", "SYN-C", "SYN-C"),
        (103, "SYN-A", "SYN-A", "SYN-B"),
        (104, "SYN-A", "SYN-A", "SYN-Y"),
        (105, "SYN-E", "SYN-E", None),
        (106, "SYN-E", "", "SYN-E"),
        (107, "SYN-E", "", ""),
    ]:
        db.x("""insert into flows(id,case_id,self_account,payer_account,payee_account,
                  amount,currency,trade_time,trade_no,balance)
                values (?,?,?,?,?,?,'CNY',?,?,?)""", [
            ident, case, own, left, right, Decimal("7.12"), datetime(2038, 11, 5, 13, 45),
            f"SYN-{ident}", Decimal("78065.34")])
    # A registered row with neither end stays out, even when all mappings are empty.
    db.x("insert into source_ledger_index(case_id,flow_id) values (?,107)", [case])


def _keys(case, *, fast=True):
    source = db.ledger_keys(case)
    assert (financial_membership.unmapped(case) is not None) == fast
    assert db.q_raw(f"select * from {source} order by id") == db.q_raw(
        "select * from ledger_key_flows where case_id=? order by id", [case])
    if fast:
        assert db.q_raw(f"select id from {source} order by id") == [{"id": i} for i in range(100, 107)]


def _mirror(case):
    keys = financial_membership.unmapped(case, mirror=True)
    assert keys
    fields = "id,case_id,amount,currency,self_name,payer_account,payee_account,self_account,raw_payer_account,raw_payee_account"
    assert db.q_raw(f"select {fields} from {keys} order by id") == db.q_raw(
        f"select {fields} from effective_flows where case_id=? order by id", [case])
    books = mirror_candidates.Roster(case, {})
    ordinary = db.q_raw("""select 1 from effective_flows where case_id=? and amount>0
          group by amount,currency having bool_or(self_account=payer_account) and bool_or(self_account=payee_account)
          and min(self_account)<>max(self_account) limit 1""", [case])
    assert books.may_meet() == bool(ordinary)
    assert mirror_candidates._probe({("SYN-A", "SYN-B"): ("A", "B")}, case)[1]


def test_direct_keys_keep_the_projection_and_recheck_every_mutable_lookup(database, make_case, monkeypatch):
    case = make_case("SYN empty mappings")
    foreign = make_case("SYN mapped elsewhere")
    monkeypatch.setattr(financial_membership, "_MIN_ROWS", 1)
    monkeypatch.setattr(mirror_candidates, "_MIN_LEDGER", 1)
    _physical(case)
    db.x("""insert into flow_sources(case_id,flow_id,source_id,source_row,disposition)
                 values (?,100,'SYN-source',1,'imported'),(?,105,'SYN-other',2,'imported'),
                        (?,107,'SYN-omitted',3,'imported')""", [case] * 3)
    db.x("insert into account_spellings values (?,'SYN-A','third')", [foreign])
    with db.transaction(), financial_membership.fixed(case):
        assert financial_membership.unmapped(foreign) is None
        _keys(case)
        assert account_identity._sources(case, ["SYN-A"]) == ["SYN-source"]
        assert account_identity._sources(case, ["SYN-E"]) == ["SYN-other"]
        _mirror(case)
        db.x("insert into ledger_identity_state(case_id,policy) values(?,?)", [case, account_identity.POLICY])
        db.x("insert into ledger_identities values(?,'SYN-B','SYN-A','synthetic')", [case])
        db.x("""insert into ledger_leg_folds(case_id,flow_id,leg,held,ledger,payer,payee)
                values (?,104,104,null,'SYN-A','SYN-A','SYN-D')""", [case])
        db.x("insert into own_transfers values (?,102,'unknown',true),(?,104,'in',false)", [case, case])
        _mirror(case)
        _keys(case)
        for table, sql in [
            ("account_spellings", "values (?,'SYN-A','SYN-A2')"),
            ("account_partials", "values (?,101,'SYN-A','SYN-M','synthetic')"),
            ("mirror_card_aliases", "values (?,'SYN-C','SYN-M','synthetic')"),
            ("resolved_endpoints", """(case_id,flow_id,role,entity_id,state,reason)
                                    values (?,103,'payer','SYN-M','confirmed','synthetic')"""),
        ]:
            db.x(f"insert into {table} {sql}", [case])
            _keys(case, fast=False)
            assert financial_membership.unmapped(case, mirror=True) is None
            db.x(f"delete from {table} where case_id=?", [case])
            _keys(case)
    assert financial_membership.unmapped(case) is None


def test_blanks_and_placeholders_keep_distinct_meanings(database, make_case, monkeypatch):
    case = make_case("SYN possible substitution")
    monkeypatch.setattr(financial_membership, "_MIN_ROWS", 1)
    _physical(case)
    for raw in ("0000", "０·0", "N / A", "暂无", "—", "00010", "none9", "", None):
        with db.transaction():
            db.x("update flows set payee_account=? where case_id=? and id=104", [raw, case])
            with financial_membership.fixed(case):
                _keys(case, fast=raw in ("00010", "none9", "", None))


def test_unmapped_comparison_expires_after_the_first_mapping(database, make_case, monkeypatch):
    case = make_case("SYN first spelling")
    _physical(case)
    monkeypatch.setattr(financial_membership, "_MIN_ROWS", 1)
    monkeypatch.setattr(comparison_keys, "_MIN_ROWS", 1)
    analysis_snapshot.invalidate(case, refresh_source_index=False)
    query = account_identity._OWN
    with comparison_keys.reading(case):
        with db.read_lock():
            held = comparison_keys.statement(query, [case])
            assert "scoped_source_rows" in held and "temp.main." not in held
            assert db.q_raw(held+" order by id", [case]) == db.q_raw(query+" order by id", [case])
        with db.transaction():
            db.x("insert into account_spellings values (?,'SYN-A','SYN-A2')", [case])
            analysis_snapshot.invalidate(case, refresh_source_index=False)
            assert comparison_keys.statement(query, [case]) == query
    assert comparison_keys._KEYS.get() is None
