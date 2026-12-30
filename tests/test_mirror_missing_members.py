"""A displaced user answer cannot return when its newer partner disappears."""
import pytest

from app import db, mirror_pairs as mirror
from test_funds_projection import flow


def _remember(cid, key, sequence, left, right, *, actor="user", verdict="same"):
    db.x("""insert into mirror_decisions(case_id,decision_id,seq,verdict,actor,basis_json,policy,created_at_utc)
        values (?,?,?,?,?,'{}','synthetic',timestamp '2044-01-01')""", [cid, key, sequence, verdict, actor])
    db.executemany("""insert into mirror_decision_members(case_id,decision_id,flow_id,side,source_id,source_row,
        sha256,parser_version) values (?,?,?,?,'',0,'','')""", [
        [cid, key, i, side] for side, ids in (("payer", left), ("payee", right)) for i in ids])


@pytest.mark.parametrize("missing", ["payer", "payee"])
def test_withdrawing_a_users_new_partner_does_not_reinstate_the_previous_one(database, make_case, missing):
    cid = make_case("SYN displaced user answer")
    for row in (1, 2, 5, 6):
        flow(db, cid, row)
    _remember(cid, "earlier", 1, [1], [2])
    _remember(cid, "unaffected", 2, [5], [6])
    a, b = (3, 2) if missing == "payer" else (1, 4)
    _remember(cid, "replacement", 3, [a], [b])
    assert mirror._user_paired(cid, {a, b} & {1, 2})
    assert mirror._same_answers(cid) == {(5, 6): "unaffected"}
    assert mirror.valid_decision_ids(cid) == ["unaffected"]
    assert mirror._standing(cid)[0] == {frozenset((5, 6)): ("same", "unaffected")}
    # The original is restored with exactly its previous role.
    flow(db, cid, 3 if missing == "payer" else 4)
    assert mirror._same_answers(cid) == {(5, 6): "unaffected", (a, b): "replacement"}
    assert mirror.valid_decision_ids(cid) == ["replacement", "unaffected"]


def test_an_old_whole_answer_cannot_rematch_just_the_remaining_two_records(database, make_case):
    cid = make_case("SYN absent members of a historical whole answer")
    for row in (1, 2):
        flow(db, cid, row)
    _remember(cid, "whole", 1, [1, 3], [2, 4])
    assert mirror._user_paired(cid, {1})
    assert mirror._same_answers(cid) == {}
    assert mirror.valid_decision_ids(cid) == []
    assert mirror._standing(cid)[0] == {}


def _seed_old_pair(cid, first, second):
    db.x("""insert into mirror_pairs(case_id,flow_id,kept_id,peer_id,rule)
        values (?,?,?,?,'judged'),(?,?,?,?,'judged')""",
        [cid, first, first, second, cid, second, first, first])


def _old_case(make_case):
    from app import analysis_snapshot
    cid = make_case("SYN old answer needs replay")
    # Consume the original six numbers just as insertion into the
    # old case did, including both numbers that have since left.
    db.q_raw("select nextval('flow_seq') from range(6)")
    for i in (1, 2):
        flow(db, cid, i, "100.01")
    for i in (5, 6):
        flow(db, cid, i, "17.23", "USD")
    # This gap cannot provide an automatic posting proof. Count the
    # previous two pairs only where the stored user statement still stands.
    db.x("""update flows set trade_time=trade_time + interval 2 day
            where case_id=? and id in (2,6)""", [cid])
    _remember(cid, "prior", 1, [1], [2])
    _remember(cid, "independent", 2, [5], [6])
    _remember(cid, "newer", 3, [1], [4])
    _seed_old_pair(cid, 1, 2)
    _seed_old_pair(cid, 5, 6)
    db.x("insert into mirror_state values (?,?)", [cid, "ledger-mirror-pairs-v38+62d3-day-1"])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    return cid


def _check_replay(client, cid):
    from test_ledger_mirror_pairs import listing

    answer = listing(client, cid)
    assert answer["amount_totals"] == [{"currency": "CNY", "amount": "200.02"},
                                       {"currency": "USD", "amount": "17.23"}]
    assert answer["cnt"] == 3
    assert answer["funds"]["observation_count"] == 4
    seen = {int(row["id"]): row for row in answer["items"]}
    assert len(seen) == 4
    by_currency = {currency: [r for r in seen.values() if r["currency"] == currency]
                   for currency in ("CNY", "USD")}
    assert all(len(rows) == 2 for rows in by_currency.values())
    assert all(r.get("mirror_role") is None for r in by_currency["CNY"])
    for row in by_currency["USD"]:
        peer = seen[int(row["mirror_peer_id"])]
        assert peer["mirror_peer_id"] == row["id"] and peer["currency"] == "USD"
        assert {peer["mirror_role"], row["mirror_role"]} == {"kept", "folded"}
    assert mirror.valid_decision_ids(cid) == ["independent"]


def test_cold_upgrade_does_not_publish_the_old_pair_again(client, database, make_case, monkeypatch):
    from app import analysis_snapshot, case_packages
    from test_cross_source_support import cold_reopen

    cid = _old_case(make_case)
    previous = analysis_snapshot.revision(cid)
    cold_reopen(database)
    database.con()
    _check_replay(client, cid)
    changed = analysis_snapshot.revision(cid)
    assert previous != changed
    assert database.q_raw("select policy from mirror_state where case_id=?", [cid]) == [{"policy": mirror.POLICY}]
    with monkeypatch.context() as check:
        def again(*_):
            raise AssertionError("unexpected repeat of the completed replay")

        check.setattr(mirror, "rebuild", again)
        cold_reopen(database)
        database.con()
        assert analysis_snapshot.revision(cid) == changed
    _check_replay(client, cid)
    package, _ = case_packages.export_package(cid)
    restored = case_packages.import_package(package)["case_id"]
    _check_replay(client, restored)


def test_an_interrupted_replay_leaves_the_old_state_and_retries(database, make_case, monkeypatch):
    from app import analysis_snapshot

    cid = _old_case(make_case)
    old = analysis_snapshot.revision(cid)
    publish = mirror._publish_comparison

    class Stopped(Exception):
        pass

    def stop(*args):
        publish(*args)
        raise Stopped()

    with monkeypatch.context() as control:
        control.setattr(mirror, "_publish_comparison", stop)
        with pytest.raises(Stopped):
            mirror.ensure()
    assert analysis_snapshot.revision(cid) == old
    assert db.q_raw("select policy from mirror_state where case_id=?", [cid])[0]["policy"] == (
        "ledger-mirror-pairs-v38+62d3-day-1")
    assert db.q_raw("select count(*) n from mirror_pairs where case_id=?", [cid]) == [{"n": 4}]
    mirror.ensure()
    assert analysis_snapshot.revision(cid) != old
    assert db.q_raw("select flow_id from mirror_pairs where case_id=? order by flow_id", [cid]) == [
        {"flow_id": 5}, {"flow_id": 6}]


def test_a_package_must_not_reinstate_one_pair_of_an_old_exclusion(database, make_case):
    from app import analysis_snapshot, case_packages
    cid = make_case("SYN displaced corner")
    db.q_raw("select nextval('flow_seq') from range(6)")
    for i in (1, 2, 3, 4):
        flow(db, cid, i)
        db.x("update flows set summary=? where case_id=? and id=?", [f"observation-{i}", cid, i])
    _remember(cid, "entire", 1, [1, 3], [2, 4], verdict="separate")
    _remember(cid, "changed", 2, [1], [2])
    _remember(cid, "later", 3, [1], [6])
    with db.transaction():
        mirror.rebuild(cid)
        analysis_snapshot.invalidate(cid, refresh_source_index=False)

    def remaining(case):
        names = {r["id"]: int(r["summary"].split("-")[1]) for r in db.q_raw(
            "select id,summary from flows where case_id=?", [case])}
        return {tuple(sorted(names[i] for i in pair)): fact
                for pair, fact in mirror._standing(case)[0].items()}

    expected = {pair: ("separate", "entire") for pair in ((1, 4), (2, 3), (3, 4))}
    assert remaining(cid) == expected
    for _ in range(2):
        cid = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
        assert remaining(cid) == expected
        assert mirror._user_paired(cid, {r["id"] for r in db.q_raw(
            "select id from flows where case_id=? and summary='observation-1'", [cid])})
