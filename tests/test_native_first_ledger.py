"""The first card upgrade can share the final mirror pass with the first ledger read."""
import pytest

from app import account_identity, analysis_snapshot, comparison_keys, evidence_resolution, mirror_candidates, mirror_pairs, native
from test_ledger_identity import ACCOUNT, CARD, _book, _busy, _read, register

pytestmark = pytest.mark.skipif(native.core is None, reason="build the Rust ledger readers")


def _state(database, cid):
    tables = ("ledger_identities", "ledger_leg_folds", "ledger_identity_pairs", "ledger_identity_state",
              "same_side_group_members", "same_side_folds", "mirror_pairs", "mirror_group_members",
              "resolved_endpoints", "resolved_events", "event_members", "source_ledger_index",
              "resolution_state", "resolution_projection_versions", "own_transfers",
              "flows", "flow_sources", "import_records")
    return {name: database.q_raw(f"select * from {name} where case_id=? order by all", [cid]) for name in tables}


@pytest.mark.parametrize("failure", [False, True])
def test_initial_ledger_read_and_independent_full_rebuild_agree_even_after_rollback(
        client, make_case, database, monkeypatch, failure):
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", "on")
    cid = make_case("SYN initial ledger reading")
    register(client, cid, _book("account.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("bank-card.csv", "本方卡号", CARD, _busy()))
    joined, held, repeated = _read(cid)
    assert len(joined) == 1 and not held and repeated == {"records": 120, "legs": 60, "held": 0}
    original = _state(database, cid)
    assert original["resolution_state"] and original["resolution_projection_versions"]
    stamp = analysis_snapshot.revision(cid)
    with database.transaction():
        for name in ("ledger_identity_state", "ledger_identities", "ledger_identity_pairs", "ledger_leg_folds"):
            database.x(f"delete from {name} where case_id=?", [cid])
        database.x("update resolution_projection_versions set card_version='synthetic-old' where case_id=?", [cid])
        database.x("update resolution_state set revision='synthetic-old' where case_id=?", [cid])
    monkeypatch.setattr(account_identity, "_FIRST_ROWS", 1)
    monkeypatch.setattr(comparison_keys, "_MIN_ROWS", 1)
    monkeypatch.setattr(mirror_candidates, "_MIN_LEDGER", 1)
    read, mirror = account_identity.first_read, mirror_pairs.rebuild
    early, passes = [], []

    def first(case):
        early.append(case)
        result = read(case)
        if failure:
            database.x("update flows set amount=0 where case_id=?", [case])
            raise RuntimeError("synthetic interrupted early ledger read")
        return result

    def publish(case):
        passes.append(len(account_identity._marked(case)))
        return mirror(case)

    monkeypatch.setattr(account_identity, "first_read", first)
    monkeypatch.setattr(mirror_pairs, "rebuild", publish)
    with database._lock:
        assert account_identity.first_upgrade(cid)
        evidence_resolution.ensure_card_projection()
    assert account_identity.wait_idle(30)
    assert early == [cid]
    assert passes == ([2, 0, 2] if failure else [2])
    assert _state(database, cid) == original
    assert analysis_snapshot.revision(cid) != stamp
    with database._lock:
        assert not account_identity.first_upgrade(cid)


def test_any_prior_mirror_judgment_excludes_early_ledger_reading(database, make_case, monkeypatch):
    cid = make_case("SYN prior mirror judgment")
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", "on")
    monkeypatch.setattr(account_identity, "_FIRST_ROWS", 0)
    with database._lock:
        assert account_identity.first_upgrade(cid)
        database.x("""insert into mirror_decisions(case_id,decision_id,seq,verdict,actor,basis_json,policy,created_at_utc)
            values (?,'SYN-prior',1,'separate','user','{}','synthetic',timestamp '2030-04-01')""", [cid])
        assert not account_identity.first_upgrade(cid)


def test_the_lifecycle_probe_cannot_count_an_incomplete_comparison_as_success(database, make_case, monkeypatch):
    from benchmarks.large_ledger import _accepted_identity
    from benchmarks.runner import CorrectnessError
    monkeypatch.setenv("FUND_LEDGER_IDENTITY", "on")
    cid = make_case("SYN failed ledger measurements")
    assert account_identity.wait_idle(60)
    for policy, stamp, recheck in [
        (None, None, None), ("unread:memory", "0:None", None), ("unread:memory+again", "0:None", None),
        (account_identity.POLICY + "+taking-up", "0:None", None),
        (account_identity.POLICY, "0:None", "pending"), (account_identity.POLICY, None, None)]:
        database.x("delete from ledger_identity_state where case_id=?", [cid])
        if policy is not None:
            database.x("insert into ledger_identity_state(case_id,policy,print,recheck) values (?,?,?,?)",
                       [cid, policy, stamp, recheck])
        with pytest.raises(CorrectnessError, match="not accepted"):
            _accepted_identity(cid)
    database.x("update ledger_identity_state set print='0:None' where case_id=?", [cid])
    _accepted_identity(cid)
