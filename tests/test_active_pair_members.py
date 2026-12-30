"""The pair reader must project the original cells, endpoints and live ledger keys together."""
from decimal import Decimal

import pytest

from app import account_identity, db, financial_membership, mirror_pairs, native
from test_mirror_pair_pages import synthetic_group
from test_unmapped_ledger import _physical


def _observed(case_id, ids, monkeypatch, *, direct=True):
    chosen = []
    read = db.q_raw

    def capture(sql, params=None):
        if "f.self_source_card,f.payer_display_account" in sql:
            chosen.append(("unmapped_pair_rows" in sql, params))
        return read(sql, params)

    with monkeypatch.context() as control:
        control.setattr(native, "core", None)
        expected = mirror_pairs._member_rows(case_id, ids)
    with monkeypatch.context() as record:
        record.setattr(db, "q_raw", capture)
        actual = mirror_pairs._member_rows(case_id, ids)
    assert actual == expected
    assert chosen == [(direct and bool(native.core), [case_id, sorted(ids), min(ids), max(ids)])]
    return actual


def test_pair_keys_and_source_cells_under_live_changes(database, make_case, monkeypatch):
    case, other = map(int, [make_case("SYN pair members"), make_case("SYN foreign mappings")])
    _physical(case)
    ids = {100, 102, 104, 105, 106, 107}
    db.x("insert into account_spellings values (?,'SYN-A','SYN-M')", [other])
    with db.transaction():
        rows = _observed(case, ids, monkeypatch)
        assert set(rows) == ids - {107}
        assert (rows[105]["payee_account"], rows[106]["payer_account"]) == (None, "")
        assert rows[100]["payer_display_account"] == rows[100]["raw_payer_account"] == "SYN-B"
        assert rows[104]["amount"] == Decimal("7.12") and rows[104]["balance"] == Decimal("78065.34")
        db.x("insert into ledger_identity_state(case_id,policy) values(?,?)", [case, account_identity.POLICY])
        db.x("insert into ledger_identities values(?,'SYN-B','SYN-A','synthetic')", [case])
        db.x("""insert into ledger_leg_folds(case_id,flow_id,leg,held,ledger,payer,payee)
                values (?,104,104,null,'SYN-A','SYN-A','SYN-D')""", [case])
        db.x("insert into own_transfers values (?,102,'unknown',true),(?,104,'in',false)", [case, case])
        live = _observed(case, ids, monkeypatch)
        assert live[100]["payer_account"] == "SYN-A" and live[100]["payee_account"] == ""
        assert live[100]["payer_display_account"] == "SYN-B"
        assert live[102]["payer_account"] == live[102]["payee_account"] == ""
        assert (live[104]["payer_account"], live[104]["payee_account"]) == ("SYN-A", "SYN-D")
        assert live[104]["payee_display_account"] == "SYN-Y"
        db.x("insert into statement_reversal_links values (?,104,105),(?,105,104)", [case, case])
        assert set(_observed(case, ids, monkeypatch)) == ids - {104, 105, 107}
        db.x("delete from statement_reversal_links where case_id=?", [case])
        assert _observed(case, ids, monkeypatch) == live
        db.x("update flows set payee_account='0-0' where case_id=? and id=101", [case])
        assert _observed(case, ids, monkeypatch) == live
        assert _observed(case, ids | {101}, monkeypatch, direct=False)[101]["payee_display_account"] == "0-0"
        for table, values in [
                ("account_spellings", "values (?,'SYN-A','SYN-M')"),
                ("account_partials", "values (?,100,'SYN-A','SYN-M','synthetic')"),
                ("mirror_card_aliases", "values (?,'SYN-C','SYN-M','synthetic')"),
                ("resolved_endpoints", "(case_id,flow_id,role,entity_id,state,reason) "
                                       "values (?,100,'payer','SYN-M','confirmed','synthetic')"),
                ("flow_source_cards", "values (?,100,'payer','SYN-B','SYN-CARD')"),
                ("import_records", "values (?,'SYN',1,'SYN.csv',1,'SYN1','cancelled','SYN','{}')")]:
            db.x(f"insert into {table} {values}", [case])
            _observed(case, ids, monkeypatch, direct=False)
            db.x(f"delete from {table} where case_id=?", [case])
        assert _observed(case, ids, monkeypatch) == live
        monkeypatch.setattr(financial_membership, "_MAX_EXCLUDED", len(ids) - 1)
        assert _observed(case, ids, monkeypatch, direct=False) == live


@pytest.mark.parametrize("private", [False, True])
def test_anchor_uses_current_ledger_and_all_member_evidence(database, make_case, monkeypatch, private):
    cid = int(synthetic_group(database, make_case, 3))
    key = db.q_raw("select group_key from mirror_groups where case_id=? order by group_key", [cid])[0]["group_key"]
    with db.read_snapshot() if private else db.read_lock():
        ids = {m["flow_id"] for m in db.q_raw(
            "select flow_id from mirror_group_members where case_id=? and group_key=?", [cid, key])}
        _observed(cid, ids, monkeypatch)
        for anchor, offset in ((None, 0), (max(ids), 1), (min(ids), 2)):
            with monkeypatch.context() as control:
                control.setattr(native, "core", None)
                expected = mirror_pairs.pair_page(cid, key, offset, 5, anchor)
            assert mirror_pairs.pair_page(cid, key, offset, 5, anchor) == expected
