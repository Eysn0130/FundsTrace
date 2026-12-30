"""Open the existing catalog before P5, P6 or background identity work."""
from collections import Counter

import pytest
from fastapi.testclient import TestClient

from test_cross_source_support import cold_reopen
from test_source_ledger_scope_plan import card_sources, legacy_refresh_index


@pytest.mark.parametrize("change", ["cold", "changed", "warm", "projection", "unknown"])
def test_initial_revision_uses_only_current_opening_indexes(database, make_case, monkeypatch, change):
    from app import main, mirror_pairs, source_ledger
    from app.services import imports, upgrade_reread

    case, other = card_sources(database, make_case)

    def inventory():
        return {table: database.q_raw(f"select * from {table} order by 1,2,3,4,5")
                for table in ("source_ledger_index", "flow_source_cards")}

    def retire():
        database.x("update import_source_operations set active=false where case_id=? and source_id=?",
                   [case, f"{5:032x}"])

    if change == "changed":
        retire()
    legacy_refresh_index(database.con())
    expected = inventory()
    database.x("update import_source_operations set active=true where case_id=? and source_id=?", [case, f"{5:032x}"])
    database.x("delete from flow_source_cards where case_id=?", [case])
    database.x("delete from source_ledger_index where case_id=?", [case])
    database.x("delete from analysis_state where case_id in (?,?)", [case, other])
    database.x("insert into analysis_state(case_id,revision) values (?,'SYN-prior')", [other])

    rebuilt = Counter()
    refresh = source_ledger.refresh_index

    def rebuilding(connection, case_id=None, source_id=None):
        if source_id is None:
            rebuilt[case_id] += 1
        return refresh(connection, case_id, source_id)

    ensured = mirror_pairs.ensure

    def finishing():
        ensured()
        if change == "changed":
            # The source retired after catalog repair. Its card and
            # posting must leave the index before a generation exists.
            retire()
        if change == "projection":
            database.x("delete from flow_source_cards where case_id=?", [case])

    seen = []
    recovery = imports.recover_interrupted

    def before_recovery():
        state = database.q_raw("select case_id,revision from analysis_state where case_id in (?,?)", [case, other])
        seen.append((dict(row.values() for row in state), inventory(), rebuilt.copy()))
        return recovery()

    if change == "unknown":
        monkeypatch.setattr(source_ledger, "_program", lambda: None)
    monkeypatch.setattr(mirror_pairs, "ensure", finishing)
    monkeypatch.setattr(source_ledger, "refresh_index", rebuilding)
    monkeypatch.setattr(imports, "recover_interrupted", before_recovery)
    if change != "warm":
        cold_reopen(database)
    with TestClient(main.app):
        upgrade_reread.wait_idle(30)
        assert upgrade_reread._running is None
    [(states, current, calls)] = seen
    assert states[other] == "SYN-prior" and states[case]
    assert current == expected
    assert calls[case] == (2 if change in {"changed", "projection", "unknown"} else 1)


@pytest.mark.parametrize("moment", ["before", "after"])
def test_interrupted_first_generation_is_retried_without_a_stale_projection(
        database, make_case, monkeypatch, moment):
    from app import analysis_snapshot, main, source_ledger

    case, other = card_sources(database, make_case)
    database.x("delete from analysis_state where case_id in (?,?)", [case, other])
    database.x("insert into analysis_state(case_id,revision) values (?,'SYN-existing')", [other])
    database.x("delete from source_index_marks")
    legacy_refresh_index(database.con())
    expected = database.q_raw("select * from flow_source_cards order by all")
    assert expected
    database.x("delete from flow_source_cards")
    cold_reopen(database)
    revision = analysis_snapshot.invalidate
    attempts = []

    def crash(cid, **kw):
        if cid != case:
            return revision(cid, **kw)
        attempts.append(kw["refresh_source_index"])
        if moment == "after":
            revision(cid, **kw)
        raise RuntimeError("SYN first generation interrupted")

    def state():
        return {r["case_id"]: r["revision"] for r in database.q_raw(
            "select * from analysis_state where case_id in (?,?)", [case, other])}

    with monkeypatch.context() as fault:
        fault.setattr(analysis_snapshot, "invalidate", crash)
        with pytest.raises(RuntimeError, match="SYN first generation"):
            main._initial_revisions()
    assert attempts == [False]
    assert state() == {other: "SYN-existing"}
    assert database.q_raw("select * from flow_source_cards order by all") == expected
    database.x("delete from flow_source_cards where case_id=?", [case])
    cold_reopen(database)
    main._initial_revisions()
    first = state()
    assert first[case] and first[other] == "SYN-existing"
    assert database.q_raw("select * from flow_source_cards order by all") == expected
    with monkeypatch.context() as watch:
        watch.setattr(source_ledger, "refresh_index", lambda *a, **kw: pytest.fail("repeated index repair"))
        cold_reopen(database)
        main._initial_revisions()
        assert state() == first
        assert database.q_raw("select * from flow_source_cards order by all") == expected
