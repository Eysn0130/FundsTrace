"""An assistant and a ledger proof must cite the actual surviving answer."""
import pytest

from app import analysis_snapshot, db, ledger_proof, mirror_pairs as mirror, table_import
from app.services import case_database
from test_mirror_missing_members import _remember
from test_replaced_mirror_members import _book, _depart


def _rebound_card(make_case, card="SYN-CARD"):
    cid = make_case("SYN one card after two transfers of support")
    _remember(cid, "addressed", 1, [1], [2])
    for i in (1, 2):
        old, digest = _book(cid, i, i, "100.00", active=False)
        db.x("""update mirror_decision_members set source_id=?,source_row=1,sha256=?,parser_version=?
            where case_id=? and flow_id=?""", [old, digest, table_import.PROFILE, cid, i])
    with db.transaction():
        mirror.archive_restored_members(cid)
    for i in (3, 4):
        _book(cid, i, i, "100.00")
    db.x("update flows set payee_account=? where case_id=? and id=3", [card, cid])
    with db.transaction():
        mirror.rebuild(cid)
        analysis_snapshot.invalidate(cid, refresh_source_index=False)
    assert mirror.valid_decision_ids(cid) == ["addressed"]
    assert mirror.judged_readings(cid) == {(3, card): ("SYN-B", "addressed")}
    assert {row["flow_id"] for row in db.q_raw(
        "select flow_id from mirror_pairs where case_id=? and rule='decided_same'", [cid])} == {3, 4}
    return cid


def test_answer_reading_points_to_the_answer_on_the_reuploaded_row(database, make_case):
    cid = _rebound_card(make_case)
    reading = ledger_proof.readings(cid, [3])[3, "payee"]
    assert (reading.written, reading.ledger, reading.premise_ledger) == ("SYN-CARD", "SYN-B", "SYN-CARD")
    step, = reading.steps
    assert (step.code, step.source, step.where, step.count) == (
        "answer_read", "user", (("decision", "addressed"),), 1)


def _snapshot_pairs(cid):
    snap = case_database.build(cid)
    try:
        return snap.connection.execute("""select flow_no,kept_flow_no,basis,decided_by from pairs_known
            where kind='两侧账本同笔' order by flow_no""").fetchall()
    finally:
        snap.close()
        case_database.release(cid)


def test_assistant_cites_the_answer_that_applies_to_these_two_current_records(database, make_case):
    cid = _rebound_card(make_case)
    (flow, kept, basis, actor), = _snapshot_pairs(cid)
    assert {flow, kept} == {3, 4}
    assert (basis, actor) == ("addressed", "user")
    with db.transaction():
        _depart(cid, f"{3:032x}", 3)
        mirror.rebuild(cid)
        analysis_snapshot.invalidate(cid, refresh_source_index=False)
    assert not mirror.valid_decision_ids(cid)
    assert not _snapshot_pairs(cid)
    assert not mirror.judged_readings(cid)


def test_same_amount_and_account_but_a_new_source_of_the_reading(database, make_case):
    cid = _rebound_card(make_case)
    before = ledger_proof.readings(cid, [3])[3, "payee"]

    def replace():
        _remember(cid, "confirmed", 2, [3], [4])
        assert mirror.rebuild(cid)
        analysis_snapshot.invalidate(cid, refresh_source_index=False)
        reading = ledger_proof.readings(cid, [3])[3, "payee"]
        assert (reading.written, reading.ledger) == (before.written, before.ledger)
        assert reading.steps[0].where == (("decision", "confirmed"),)
        assert mirror.valid_decision_ids(cid) == ["confirmed"]

    with pytest.raises(RuntimeError, match="synthetic interruption"):
        with db.transaction():
            replace()
            raise RuntimeError("synthetic interruption")
    assert ledger_proof.readings(cid, [3])[3, "payee"] == before
    assert _snapshot_pairs(cid)[0][2:] == ("addressed", "user")
    with db.transaction():
        replace()
    assert _snapshot_pairs(cid)[0][2:] == ("confirmed", "user")


def test_an_answer_reading_a_masked_number_is_not_a_rule_given_by_the_digits(database, make_case):
    cid = _rebound_card(make_case, "123***456")
    reading = ledger_proof.readings(cid, [3])[3, "payee"]
    assert reading.ledger == "SYN-B" and reading.premise_ledger != reading.ledger
    step, = reading.steps
    assert (step.code, step.source, step.where) == ("answer_read", "user", (("decision", "addressed"),))


def test_an_old_database_recomputes_missing_decision_sources_just_once(database, make_case, monkeypatch):
    from test_cross_source_support import cold_reopen

    cid = _rebound_card(make_case)
    old = "ledger-mirror-pairs-v38+62d3-day-1-history-1"
    with db.transaction():
        db.x("delete from account_reading_decisions where case_id=?", [cid])
        db.x("delete from mirror_pair_decisions where case_id=?", [cid])
        db.x("update mirror_state set policy=? where case_id=?", [old, cid])
        db.x("update mirror_groups set policy=? where case_id=?", [old, cid])
    assert ledger_proof.readings(cid, [3])[3, "payee"].open == ledger_proof.NOT_RECORDED
    calls = []
    original = mirror.rebuild

    def count(case_id):
        calls.append(case_id)
        return original(case_id)

    monkeypatch.setattr(mirror, "rebuild", count)
    for _ in range(2):
        cold_reopen(database)
        assert ledger_proof.readings(cid, [3])[3, "payee"].steps[0].where == (("decision", "addressed"),)
        assert _snapshot_pairs(cid)[0][2:] == ("addressed", "user")
        assert db.q_raw("select policy from mirror_state where case_id=?", [cid]) == [{"policy": mirror.POLICY}]
        assert calls == [int(cid)]


def test_deleting_the_synthetic_case_removes_the_history_and_both_sources(client, database, make_case):
    cid = _rebound_card(make_case)
    tables = ("mirror_history_members", "mirror_pair_decisions", "account_reading_decisions")

    def counts():
        return [db.q_raw(f"select count(*) n from {table} where case_id=?", [cid])[0]["n"]
                for table in tables]

    assert counts() == [2, 1, 1]
    assert client.delete(f"/api/cases/{cid}").status_code == 200
    assert counts() == [0, 0, 0]
