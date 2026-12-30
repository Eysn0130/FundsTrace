"""Previous-version comparisons that do and do not depend on answers."""
import pytest

from app import analysis_snapshot, db, mirror_pairs as mirror
from test_funds_projection import flow


PREVIOUS = "ledger-mirror-pairs-v38+62d3-day-1"


def _plain(make_case):
    cid = make_case("SYN pending group with no answers")
    for i in (1, 2):
        flow(db, cid, i)
    db.x("update flows set trade_time=trade_time + interval 5 day where case_id=? and id=2", [cid])
    with db.transaction():
        mirror.rebuild(cid)
        analysis_snapshot.invalidate(cid, refresh_source_index=False)
        db.x("update mirror_state set policy=? where case_id=?", [PREVIOUS, cid])
        db.x("update mirror_groups set policy=? where case_id=?", [PREVIOUS, cid])
    return cid


def _unchanged(cid):
    queries = ("select * exclude(policy) from mirror_groups", "select * from mirror_group_members",
               "select * from mirror_pairs", "select * from mirror_card_aliases")
    return ([db.q_raw(sql + " where case_id=? order by all", [cid]) for sql in queries],
            analysis_snapshot.revision(cid))


def test_exact_previous_policy_without_user_or_model_work_has_no_decisions_to_replay(
        database, make_case, monkeypatch):
    cid = _plain(make_case)
    assert db.q_raw("select count(*) n from mirror_groups where case_id=?", [cid]) == [{"n": 1}]
    before = _unchanged(cid)

    def repeated(*_):
        raise AssertionError("recomputing an unchanged case without decisions")

    with monkeypatch.context() as check:
        check.setattr(mirror, "rebuild", repeated)
        mirror.ensure()
        mirror.ensure()
    assert _unchanged(cid) == before
    for table in ("mirror_groups", "mirror_state"):
        assert db.q_raw(f"select distinct policy from {table} where case_id=?", [cid]) == [{"policy": mirror.POLICY}]
    with db.transaction():
        mirror.rebuild(cid)
    assert _unchanged(cid) == before


@pytest.mark.parametrize("change", [
    "inconsistent", "older", "dangling", "judged", "alias", "decided", "pair_source", "reading_source"])
def test_incomplete_or_older_evidence_requires_a_full_rebuild(database, make_case, monkeypatch, change):
    cid = _plain(make_case)
    if change == "inconsistent":
        db.x("update mirror_groups set policy='earlier' where case_id=?", [cid])
    elif change == "older":
        db.x("update mirror_state set policy='earlier' where case_id=?", [cid])
    elif change == "dangling":
        db.x("insert into mirror_decision_members values (?,'gone',1,'payer','',0,'','')", [cid])
    elif change == "judged":
        db.x("update mirror_groups set verdict='separate' where case_id=?", [cid])
    elif change == "pair_source":
        db.x("insert into mirror_pair_decisions values (?,1,2,'gone')", [cid])
    elif change == "reading_source":
        db.x("insert into account_reading_decisions values (?,1,'SYN-A','gone')", [cid])
    elif change == "alias":
        db.x("insert into mirror_card_aliases values (?,'SYN-card','SYN-account','gone')", [cid])
    else:
        db.x("insert into mirror_pairs values (?,2,1,1,'decided_same'),(?,1,1,2,'decided_same')", [cid, cid])
    called = []
    rebuild = mirror.rebuild

    def counted(case):
        called.append(case)
        return rebuild(case)

    monkeypatch.setattr(mirror, "rebuild", counted)
    mirror.ensure()
    mirror.ensure()
    assert called == [int(cid)]
    for table in ("mirror_pair_decisions", "account_reading_decisions"):
        assert not db.q_raw(f"select 1 from {table} where case_id=?", [cid])
