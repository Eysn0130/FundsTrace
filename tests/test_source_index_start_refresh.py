"""At start the source ledger index is rebuilt only for cases whose sources do not
match what their last rebuild stored (a marker per source: logic, schema and reading
versions and a fingerprint of the rows read). Each start here closes the database
and opens it again, as the program does."""
import pytest

from app import source_ledger
from test_source_ledger_scope_plan import card_sources, legacy_refresh_index

TABLES = ("source_ledger_index", "flow_source_cards")


def restart(database):
    with database._lock:
        if database._con is not None:
            database._con.close()
        database._con = None
        database.con()


def projection(database):
    return {table: database.q_raw(f"select * from {table} order by all") for table in TABLES}


@pytest.fixture
def refreshed(monkeypatch):
    calls, refresh = [], source_ledger.refresh_index

    def observe(connection, case_id=None, source_id=None):
        calls.append(case_id)
        return refresh(connection, case_id, source_id)

    monkeypatch.setattr(source_ledger, "refresh_index", observe)
    return calls


def assert_as_full(database):
    before = projection(database)
    legacy_refresh_index(database.con())
    assert projection(database) == before


def test_a_consistent_start_rebuilds_nothing(database, make_case, refreshed):
    cid, foreign = card_sources(database, make_case)
    restart(database)
    assert refreshed == [None]  # both cases stale: more than half, one complete rebuild
    refreshed.clear()
    restart(database)
    assert refreshed == []
    assert_as_full(database)


def test_a_write_the_index_did_not_follow_rebuilds_that_case_alone(database, make_case, refreshed):
    cid, foreign = card_sources(database, make_case)
    restart(database)
    refreshed.clear()
    # Records rewritten without a rebuild (as a re-read that defers it does).
    database.x("""update import_records set details_json=replace(details_json,'SYN-CA2','SYN-CA3')
        where case_id=?""", [cid])
    restart(database)
    assert refreshed == [cid]
    assert database.q_raw("select count(*) n from flow_source_cards where own_card='SYN-CA3'")[0]["n"]
    assert_as_full(database)


def test_a_new_logic_version_rebuilds_every_case(database, make_case, refreshed, monkeypatch):
    cid, foreign = card_sources(database, make_case)
    restart(database)
    refreshed.clear()
    monkeypatch.setattr(source_ledger, "INDEX_LOGIC_VERSION", source_ledger.INDEX_LOGIC_VERSION + 1)
    restart(database)
    assert refreshed == [None]
    refreshed.clear()
    restart(database)
    assert refreshed == []


def test_a_new_reading_generation_rebuilds_every_case(database, make_case, refreshed, monkeypatch):
    from app.services import upgrade_reread
    cid, foreign = card_sources(database, make_case)
    restart(database)
    refreshed.clear()
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION + 1)
    restart(database)
    assert refreshed == [None]


def test_an_updated_program_rebuilds_every_case(database, make_case, refreshed, monkeypatch):
    card_sources(database, make_case)
    restart(database)
    refreshed.clear()
    monkeypatch.setattr(source_ledger, "_program", "SYN-another-build")
    restart(database)
    assert refreshed == [None]
    refreshed.clear()
    restart(database)
    assert refreshed == []


def test_a_change_to_the_batches_alone_rebuilds_that_case(database, make_case, refreshed):
    """The index reads batches (whether a source's operation still stands) beside the
    source tables: a batch gone without any source write rebuilds its case."""
    cid, foreign = card_sources(database, make_case)
    restart(database)
    refreshed.clear()
    database.x("delete from batches where case_id=?", [cid])
    restart(database)
    assert refreshed == [cid]
    assert_as_full(database)


def test_more_than_half_stale_rebuilds_everything_at_once(database, make_case, refreshed):
    cid, foreign = card_sources(database, make_case)
    restart(database)
    refreshed.clear()
    for case in (cid, foreign):
        database.x("update import_records set details_json=details_json||' ' where case_id=?", [case])
    restart(database)
    assert refreshed == [None]
    assert_as_full(database)


def test_a_start_interrupted_mid_rebuild_rebuilds_again_at_the_next(database, make_case, refreshed, monkeypatch):
    cid, foreign = card_sources(database, make_case)
    cards = source_ledger.refresh_cards

    def fail_after_the_index(connection, case_id=None, source_id=None):
        raise RuntimeError("SYN interrupted start")  # the ledger index written, the cards not

    monkeypatch.setattr(source_ledger, "refresh_cards", fail_after_the_index)
    with pytest.raises(RuntimeError, match="SYN interrupted start"):
        restart(database)
    monkeypatch.setattr(source_ledger, "refresh_cards", cards)
    refreshed.clear()
    restart(database)
    assert refreshed == [None]
    refreshed.clear()
    restart(database)
    assert refreshed == []
    assert_as_full(database)


def test_index_rows_left_for_a_case_without_sources_are_removed(database, make_case, refreshed):
    cid, foreign = card_sources(database, make_case)
    restart(database)
    refreshed.clear()
    for table in ("flow_sources", "import_records", "import_members", "import_source_operations", "import_sources"):
        database.x(f"delete from {table} where case_id=?", [foreign])
    restart(database)
    assert refreshed == [foreign]
    assert not any(row["case_id"] == foreign for rows in projection(database).values() for row in rows)
    assert database.q_raw("select count(*) n from source_index_refreshes where case_id=?", [foreign])[0]["n"] == 0


def test_a_rebuild_cut_short_outside_a_transaction_leaves_its_case_stale(database, make_case, monkeypatch):
    """A caller that holds no transaction (analysis_snapshot.invalidate): a rebuild that fails half way
    leaves the case's index part deleted, and the next start must rebuild it."""
    cid, foreign = card_sources(database, make_case)
    restart(database)
    assert source_ledger.stale_cases(database.con())[0] == []

    def fail_after_the_index(connection, case_id=None, source_id=None):
        raise RuntimeError("SYN cut short")

    monkeypatch.setattr(source_ledger, "refresh_cards", fail_after_the_index)
    with pytest.raises(RuntimeError, match="SYN cut short"):
        source_ledger.refresh_index(database.con(), cid)
    assert source_ledger.stale_cases(database.con())[0] == [cid]


def test_a_deleted_case_leaves_no_marks(client, database, make_case):
    cid, foreign = card_sources(database, make_case)
    restart(database)
    assert client.delete(f"/api/cases/{foreign}").status_code == 200
    assert database.q_raw("select count(*) n from source_index_refreshes where case_id=?", [foreign])[0]["n"] == 0
