from decimal import Decimal

import pytest

from app import account_identity, db
from app.services import upgrade_reread
from test_cross_source_support import cold_reopen
from test_upgrade_reread import HEADER, counted, facts, load, status, upgrade_amounts


@pytest.mark.parametrize("replace", [True, False])
def test_another_payment_of_the_same_amount_cannot_hide_a_lost_row(
        client, make_case, database, monkeypatch, former_amount_sign_reading, replace):
    case = make_case("SYN different payment")
    original = HEADER + ("2040-09-10 10:01:00,000101,000201,210.00,收,CNY\n"
                         "2040-09-10 10:05:00,000101,000202,42.31,支,CNY\n"
                         "2040-09-10 11:04:00,000101,000203,-42.31,支,CNY\n")
    source = load(client, case, original)
    account_identity.ensure_all()
    assert account_identity.wait_idle(60)
    assert counted(client, case) == (2, "252.31")
    [before] = db.q_raw("select id from flows where case_id=? and amount=42.31", [case])
    assert client.post("/api/track", json={"case_id": case, "flow_ids": [before["id"]]}).status_code == 200
    snapshot = facts(database, case)
    # In the candidate reading the second payment waits, the third is new.
    changes = {("amount", Decimal("42.31")): Decimal("-42.31")}
    if replace:
        changes["amount", Decimal("-42.31")] = Decimal("42.31")
        monkeypatch.setattr(upgrade_reread, "_DIFF_ROWS", 1)
    upgrade_amounts(monkeypatch, changes)
    result = upgrade_reread.run_pending()
    current = status(client, case)
    assert result == {"reread": 0, "skipped": 1}
    assert current["state"] == "review"
    assert [(item["source_id"], item["reason"], item["rows"]) for item in current["needs_review"]] == [
        (source, "reread_loses_payments", 1)]
    assert "已入账" in current["message"]
    assert not current["revert_available"]
    assert facts(database, case) == snapshot
    cold_reopen(database)
    assert counted(client, case) == (2, "252.31")
    assert facts(database, case) == snapshot
    assert status(client, case)["state"] == "review"


def test_a_surplus_copy_or_another_member_cannot_replace_a_missing_observation(database, monkeypatch):
    # Two files share their original digest. One is replaced. The other
    # stays active and can have its links changed by the new registration.
    monkeypatch.setattr(upgrade_reread, "_DIFF_ROWS", 2)
    with db.transaction():
        db.x("""create temp table reread_sources as
            select 'x' old_source, 'y' new_source union all select 'z', 'z'""")
        db.x("""create temp table reread_before as
            select source_id, filename, 'digest' original, member_path, 'sha' as member, source_row, 42 flow_id, true counted
              from (values ('x','x.csv','a',4), ('x','x.csv','a',4), ('x','x.csv','b',4),
                           ('z','z.csv','a',8), ('z','z.csv','a',9)) v(source_id,filename,member_path,source_row)""")
        db.x("""create temp table reread_after as
            select source_id, 'digest' original, member_path, 'sha' as member, source_row, flow_id, flow_id is not null counted
              from (values ('y','a',4,101), ('y','a',4,null), ('y','c',4,103), ('y','a',8,104),
                           ('z','a',4,105), ('z','b',4,106), ('z','a',9,107)) v(source_id,member_path,source_row,flow_id)""")
        try:
            assert upgrade_reread._lost_payments() == [
                {"source_id": "x", "filename": "x.csv", "reason": "reread_loses_payments", "rows": 2},
                {"source_id": "z", "filename": "z.csv", "reason": "reread_loses_payments", "rows": 1},
            ]
        finally:
            upgrade_reread._drop_temp()
