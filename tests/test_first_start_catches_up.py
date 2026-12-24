"""The first start on an earlier library, or after a package is restored, catches up every reading a later
version added, also where the source index is left as it stands (source_index_marks). Synthetic data only."""
import pytest

from test_mirror_pending_groups import export_import
from test_one_number_one_account import CARRIERS, LEFT, OWN, RIGHT, _book
from test_own_account_transfers import BOOK, FLAGGED, SHOP, _card_stated, _csv, _import, _sums
from test_source_index_marks import reopen  # noqa: F401 - the fixture

DERIVED = ("own_transfers", "source_ledger_index", "flow_source_cards", "resolved_endpoints", "account_spellings")


def _derived(database, cid):
    return ({table: database.q_raw(f"select * from {table} where case_id=? order by all", [cid]) for table in DERIVED},
            database.q_raw("select id,payer_account,payee_account,self_account,own_transfer from effective_flows"
                           " where case_id=? order by id", [cid]))


def _caught_up(client, database, cid):
    """The books' own columns: 1,050.01 in and 320.00 out of A, 300 and 50 of them inside it; OWN is one node."""
    assert _sums(client, cid) == (5, "1050.01", "320.00", {SHOP: ("1000.01", "20.00")})
    assert database.q_raw("""select t.direction,f.amount::varchar amount from own_transfers t
        join flows f on f.case_id=t.case_id and f.id=t.flow_id where t.case_id=? order by all""", [cid]) == [
        {"direction": "in", "amount": "50.00"}, {"direction": "out", "amount": "300.00"}]
    assert {row["entity_id"] for row in database.q_raw(
        "select distinct entity_id from resolved_endpoints where case_id=? and role<>'counter'", [cid])} == {OWN, LEFT, RIGHT}


# What a version before a reading leaves behind. The marks stand wherever the index itself is current.
EARLIER = {
    "no-moves": ("delete from own_transfers where case_id=?",),
    "no-moves-and-split-accounts": ("delete from own_transfers where case_id=?",
                                    "update resolution_projection_versions set card_version='' where case_id=?"),
    "no-marks-either": ("delete from own_transfers where case_id=?", "delete from source_index_marks where case_id=?",
                        "update resolution_projection_versions set card_version='' where case_id=?"),
}


@pytest.mark.parametrize("way", ["opened", "restored"])
def test_the_first_start_catches_up_accounts_and_moves_inside_one(
        client, database, make_case, monkeypatch, reopen, way):  # noqa: F811
    from app import event_resolution, evidence_resolution, source_ledger

    cid = make_case(f"SYN first start {way}")
    with monkeypatch.context() as earlier:
        earlier.setattr(evidence_resolution, "_whole_number", lambda number: False)
        _import(client, cid, "book.csv", _csv(FLAGGED, BOOK))
        _card_stated(client, cid)
        CARRIERS["folders"](client, cid, _book("a.csv", LEFT, 2, banks=("合成银行", "样例银行")),
                            _book("b.csv", RIGHT, 3, banks=("合成银行股份有限公司某支行", "样例银行")))
        assert len(database.q_raw("select distinct entity_id from resolved_endpoints where case_id=? and role='self'", [cid])) == 2
    database.x("update resolution_projection_versions set card_version='' where case_id=?", [cid])
    if way == "restored":
        _, cid = export_import(client, cid)
        _caught_up(client, database, cid)
        assert cid not in reopen()
    else:
        assert reopen() == []
    _caught_up(client, database, cid)
    found = _derived(database, cid)
    for earlier, statements in EARLIER.items():
        for statement in statements:
            database.x(statement, [cid])
        assert reopen() == ([cid] if earlier == "no-marks-either" else []), earlier
        assert _derived(database, cid) == found, earlier
    # Nothing was left out: a complete rebuild finds the same.
    with database.transaction():
        source_ledger.refresh_index(database.con(), cid)
        evidence_resolution.rebuild(cid)
        event_resolution.rebuild(cid, force_full=True)
    assert _derived(database, cid) == found
