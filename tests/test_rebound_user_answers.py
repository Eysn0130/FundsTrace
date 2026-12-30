"""A decision rebound by original position still needs the new facts checked."""
from decimal import Decimal

import pytest

from app import db, mirror_pairs as mirror
from app.services import upgrade_reread
from test_cross_source_support import cold_reopen, withdraw
from test_mirror_pending_groups import decide, pending, upper
from test_mirror_verdict_durability import into, out
from test_upgrade_reread import facts, load, revert_current, status, upgrade, upgrade_amounts


def _observations(cid, changed=False):
    # One live link per posting in these two books. The withdrawn copy's
    # receipt is history and cannot be used as the source of a live answer.
    rows = db.q_raw("""select s.filename,r.source_row,f.amount,f.balance,f.currency,
            f.payer_account,f.payee_account,f.self_account
        from flows f join flow_sources l on l.case_id=f.case_id and l.flow_id=f.id
        join import_sources s on s.case_id=l.case_id and s.source_id=l.source_id
        join import_source_operations o on o.case_id=s.case_id and o.source_id=s.source_id and o.active
        join import_records r on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
        where f.case_id=? order by s.filename,r.source_row""", [cid])
    a, b = "SYN-A-0001", "SYN-B-0002"
    hundred = Decimal("100.10" if changed else "100.00")
    assert [tuple(row.values()) for row in rows] == [
        ("payee.csv", 2, Decimal("2.00"), Decimal("502.00"), "CNY", a, b, b),
        ("payee.csv", 3, hundred, Decimal("502.00") + hundred, "CNY", a, b, b),
        ("payer.csv", 2, Decimal("1.00"), Decimal("999.00"), "CNY", a, b, a),
        ("payer.csv", 3, hundred, Decimal("999.00") - hundred, "CNY", a, b, a),
    ]


@pytest.mark.parametrize("changed", [True, False])
def test_reread_follows_the_actual_rows_of_a_previously_rebound_answer(
        client, database, make_case, former_amount_sign_reading, monkeypatch, changed):
    cid = make_case("SYN both books withdrawn and registered again")
    books = (out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"),
                 ("2026-01-03", "100.00", "899.00")),
             into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"),
                  ("2026-01-03 15:00:00", "100.00", "602.00")))
    for name, content in books:
        load(client, cid, content, name)
    question, = pending(client, cid)["mirror_pending"]
    assert decide(client, cid, question, "same").status_code == 200
    key, = mirror.valid_decision_ids(cid)
    assert upper(client, cid) == (3, "103.00", 1)
    sources = db.q_raw("""select batch_id from import_source_operations
        where case_id=? and active order by batch_id""", [cid])
    assert len(sources) == 2
    for source in reversed(sources):
        assert withdraw(client, cid, source) == 200
        assert not mirror.valid_decision_ids(cid)
    assert not db.q_raw("select id from flows where case_id=?", [cid])
    for name, content in reversed(books):
        load(client, cid, content, name)
    assert mirror.valid_decision_ids(cid) == [key]
    _observations(cid)
    assert upper(client, cid) == (3, "103.00", 1)
    assert not pending(client, cid)["mirror_pending"]
    before = facts(database, cid)
    if changed:
        upgrade_amounts(monkeypatch, {("amount", Decimal("100.00")): Decimal("100.10"),
                                      ("balance", Decimal("899.00")): Decimal("898.90"),
                                      ("balance", Decimal("602.00")): Decimal("602.10")})
    else:
        upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    if not changed:
        # A no-op has no new revision to undo. Verify the old state,
        # its source links and the absence of a second pass after reopen.
        assert current["state"] == "none"
        assert not current["revert_available"]
        assert facts(database, cid) == before
        cold_reopen(database)
        assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
        _observations(cid)
        assert facts(database, cid) == before
        assert upper(client, cid) == (3, "103.00", 1)
        assert mirror.valid_decision_ids(cid) == [key]
        return
    assert current["state"] == "current"
    _observations(cid, changed)
    assert (upper(client, cid), len(mirror.valid_decision_ids(cid)),
            current["summary"]["verdicts_to_confirm"]) == ((4, "203.20", 0), 0, 2)
    assert len(client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]) == 1
    cold_reopen(database)
    assert upper(client, cid) == (4, "203.20", 0)
    assert not mirror.valid_decision_ids(cid)
    assert revert_current(client, cid).status_code == 200
    assert facts(database, cid) == before
    _observations(cid)
    assert upper(client, cid) == (3, "103.00", 1)
    assert mirror.valid_decision_ids(cid) == [key]
