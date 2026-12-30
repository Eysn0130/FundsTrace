"""No endpoint or eligibility may leak across a change in a comparison."""
import pytest

from app import account_identity, db, financial_membership, mirror_candidates, native
from test_unmapped_ledger import _physical


@pytest.mark.skipif(native.core is None, reason="requires the current compute module")
def test_sparse_entries_do_not_freeze_live_endpoints(make_case, monkeypatch):
    cid, other = (int(make_case(f"SYN mirror {i}")) for i in range(2))
    monkeypatch.setattr(financial_membership, "_MIN_ROWS", 1)
    monkeypatch.setattr(mirror_candidates, "_MIN_LEDGER", 1)
    rows = "id,amount,currency,self_name,self_account,payer_account,payee_account"

    def verify(*, direct, books=None):
        books = books or {}
        source, args, plan = mirror_candidates._probe_plan(books, cid)
        assert (plan == "not materialized") == direct
        with monkeypatch.context() as ctl:
            ctl.setattr(financial_membership, "unmapped", lambda *a, **kw: None)
            reference, params = mirror_candidates._probe(books, cid)
            expected = mirror_candidates._sparse(books, cid)
        actual = mirror_candidates._sparse(books, cid)
        assert actual[0] == expected[0]
        assert set(actual[1]) == set(expected[1])
        sql = f"select {rows} from {{}} f where case_id=? order by id"
        observations = db.q_raw(sql.format(source), [*args, cid])
        assert observations == db.q_raw(sql.format(reference), [*params, cid])
        assert [r["id"] for r in observations] == list(range(100, 107))

    with db.transaction():
        _physical(cid)
        # A reused number in another unit remains in scope, even with
        # no opposite movement of this amount and a missing endpoint.
        db.x("update flows set trade_no='SYN-OUTSIDE',currency='USD',amount=17.01 where case_id=? and id=105", [cid])
        db.x("update flows set trade_no=' SYN-OUTSIDE ' where case_id=? and id=104", [cid])
        db.x("insert into account_spellings values (?,'SYN-B','SYN-Y')", [other])
        with financial_membership.fixed(cid):
            verify(direct=True)
            ids, _ = mirror_candidates._sparse({}, cid)
            assert {104, 105} <= set(ids) and 107 not in ids
            verify(direct=False, books={("SYN-A", "SYN-B"): ("SYN-F", "SYN-G")})
            db.x("insert into ledger_identity_state(case_id,policy) values(?,?)", [cid, account_identity.POLICY])
            for table, values in [
                ("ledger_identities", "values (?,'SYN-B','SYN-A','synthetic')"),
                ("ledger_leg_folds", """(case_id,flow_id,leg,held,ledger,payer,payee)
                    values (?,104,104,null,'SYN-A','SYN-A','SYN-D')"""),
                ("own_transfers", "values (?,102,'unknown',true)"),
                ("account_spellings", "values (?,'SYN-A','SYN-F')"),
                ("account_partials", "values (?,104,'SYN-Y','SYN-F','synthetic')"),
                ("resolved_endpoints", """(case_id,flow_id,role,entity_id,state,reason)
                                      values (?,103,'payer','SYN-M','confirmed','synthetic')"""),
                ("mirror_card_aliases", "values (?,'SYN-Y','SYN-K','SYN-D')"),
                ("flow_source_cards", "values (?,103,'payer','SYN-A','SYN-Y')"),
            ]:
                db.x(f"insert into {table} {values}", [cid])
                verify(direct=False)
                db.x(f"delete from {table} where case_id=?", [cid])
                verify(direct=True)
            monkeypatch.setattr(mirror_candidates, "_MAX_SPARSE", 1)
            assert mirror_candidates._sparse({}, cid) is None
        assert mirror_candidates._probe_plan({}, cid)[2] == "materialized"
