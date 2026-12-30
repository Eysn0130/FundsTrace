"""A re-upload can be the current witness even with a different registration."""
import pytest

from app import db, mirror_pairs as mirror, table_import
from app.services import upgrade_reread as reread
from test_funds_projection import flow
from test_mirror_missing_members import _remember


def _book(cid, registration, row_id, amount, *, active=True):
    sid = f"{registration:032x}"
    digest = "b" * 64 if row_id % 2 else "c" * 64
    db.x("""insert into import_sources(source_id,case_id,filename,sha256,size_bytes,mode,mapping_json,sheet,parser_version)
        values (?,?,'SYN.csv',?,0,'B','{}','',?)""", [sid, cid, digest, table_import.PROFILE])
    db.x("insert into import_members values (?,?,'SYN.csv','table',?,0,'utf-8-sig',1)", [cid, sid, digest])
    db.x("insert into import_source_operations values (?,?,?,?)",
         [cid, sid, registration if active else None, active])
    db.x("""insert into import_records values (?,?,1,'SYN.csv',7,'SYN-key','imported','SYN-reason','{}')""", [cid, sid])
    if active:
        flow(db, cid, row_id, amount)
        db.x("insert into flow_sources values (?,?,1,?,'imported')", [cid, sid, row_id])
    return sid, digest


def _depart(cid, sid, number):
    db.x("delete from flow_sources where case_id=? and source_id=?", [cid, sid])
    db.x("update import_source_operations set active=false,batch_id=null where case_id=? and source_id=?",
         [cid, sid])
    db.x("delete from flows where case_id=? and id=?", [cid, number])


@pytest.mark.parametrize("archived", [False, True])
@pytest.mark.parametrize("changed", [True, False])
def test_replacing_both_current_holders_compares_the_rebound_pair(database, make_case, changed, archived):
    cid = make_case("SYN decisions after two reuploads")
    _remember(cid, "original", 1, [1], [2])
    present = []
    for i in (1, 2):
        sid, digest = _book(cid, i, i, "100.00", active=False)
        db.x("""update mirror_decision_members set source_id=?,source_row=1,sha256=?,parser_version=?
            where case_id=? and flow_id=?""", [sid, digest, table_import.PROFILE, cid, i])
    if archived:
        with db.transaction():
            mirror.archive_restored_members(cid)
        assert not db.q_raw("select 1 from mirror_decision_members where case_id=?", [cid])
    for i in (1, 2):
        present.append(_book(cid, i+2, i+2, "100.00")[0])
    assert mirror.valid_decision_ids(cid) == ["original"]
    assert set(mirror._decisions(cid)["original"]["sides"]) == {3, 4}
    with db.import_transaction():
        reread._hold(cid, dict(zip(present, (f"{5:032x}", f"{6:032x}"))))
        for i, sid in enumerate(present, 3):
            _depart(cid, sid, i)
            _book(cid, i+2, i+2, "100.10" if changed else "100.00")
        reread._follow(cid)
        reread._carry_over(cid)
        assert db.q_raw("select old_id,new_id,same_pair from reread_records order by old_id") == [
            {"old_id": i, "new_id": i+2, "same_pair": not changed} for i in (3, 4)]
        assert reread._lost_verdicts(cid) == (2 if changed else 0)
        reread.release_replacement()
    assert mirror.valid_decision_ids(cid) == ([] if changed else ["original"])
    assert set(mirror._decisions(cid)["original"]["sides"]) == (set() if changed else {5, 6})


@pytest.mark.parametrize("changed", [True, False])
def test_withdrawing_a_rival_after_reread_respects_the_actual_facts(database, make_case, changed):
    cid = make_case("SYN rivals in other containers")
    _remember(cid, "previous", 1, [1], [2])
    present, rivals = [], []
    for i in (1, 2):
        sid, digest = _book(cid, i, i, "100.00", active=False)
        db.x("""update mirror_decision_members set source_id=?,source_row=1,sha256=?,parser_version=?
            where case_id=? and flow_id=?""", [sid, digest, table_import.PROFILE, cid, i])
        present.append(_book(cid, i+2, i+2, "100.00")[0])
        rival = _book(cid, i+6, i+6, "100.00")[0]
        # Same member bytes, a different container outside the replacement.
        db.x("update import_sources set sha256=? where case_id=? and source_id=?",
             [f"{i+6:064x}", cid, rival])
        rivals.append(rival)
    assert not mirror.valid_decision_ids(cid)
    with db.import_transaction():
        reread._hold(cid, dict(zip(present, (f"{5:032x}", f"{6:032x}"))))
        for i, sid in enumerate(present, 3):
            _depart(cid, sid, i)
            _book(cid, i+2, i+2, "100.10" if changed else "100.00")
        reread._follow(cid)
        reread._carry_over(cid)
        assert db.q_raw("select old_id,new_id,same_pair from reread_records order by old_id") == [
            {"old_id": i, "new_id": i+2, "same_pair": not changed} for i in (3, 4)]
        assert reread._lost_verdicts(cid) == 0
        reread.release_replacement()
        assert not mirror.valid_decision_ids(cid)
        for i, sid in enumerate(rivals, 7):
            _depart(cid, sid, i)
        mirror.rebuild(cid)
    if not changed:
        assert mirror.valid_decision_ids(cid) == ["previous"]
        assert set(mirror._decisions(cid)["previous"]["sides"]) == {5, 6}
        return
    assert not mirror.valid_decision_ids(cid)
    assert not db.q_raw("select 1 from mirror_pairs where case_id=? and rule='decided_same'", [cid])
    assert db.q_raw("select id,amount::varchar n from flows where case_id=? order by id", [cid]) == [
        {"id": i, "n": "100.10"} for i in (5, 6)]


@pytest.mark.parametrize("original", [False, True])
@pytest.mark.parametrize("changed", [True, False])
def test_reread_compares_the_current_support_even_when_the_record_number_survived(
        database, make_case, original, changed):
    cid = make_case("SYN retained by another registration")
    _remember(cid, "first", 1, [1], [2])
    current = []
    for i in (1, 2):
        sid, digest = _book(cid, i, i, "100.00", active=original)
        db.x("""update mirror_decision_members set source_id=?,source_row=1,sha256=?,parser_version=?
            where case_id=? and flow_id=?""", [sid, digest, table_import.PROFILE, cid, i])
        current.append(sid if original else _book(cid, i+2, i, "100.00")[0])
    assert mirror.valid_decision_ids(cid) == ["first"]
    with db.import_transaction():
        reread._hold(cid, dict(zip(current, (f"{5:032x}", f"{6:032x}"))))
        for i, sid in enumerate(current, 1):
            _depart(cid, sid, i)
            _book(cid, i+4, i+4, "100.10" if changed else "100.00")
        reread._follow(cid)
        reread._carry_over(cid)
        assert db.q_raw("select old_id,new_id,same_pair from reread_records order by old_id") == [
            {"old_id": i, "new_id": i+4, "same_pair": not changed} for i in (1, 2)]
        assert reread._lost_verdicts(cid) == (2 if changed else 0)
        reread.release_replacement()
    assert mirror.valid_decision_ids(cid) == ([] if changed else ["first"])
    assert set(mirror._decisions(cid)["first"]["sides"]) == (set() if changed else {5, 6})
