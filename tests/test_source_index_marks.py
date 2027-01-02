"""A start keeps a source index that nothing changed and rebuilds every other one."""
import json
from pathlib import Path
import re

import pytest

from app import source_ledger
from app.services import import_answers, import_column_decision
from test_import_report import complete
from test_import_source_refresh import card_payload
from test_source_ledger_batch import complex_source
from test_source_ledger_scope_plan import card_sources, legacy_refresh_index

TABLES = ("source_ledger_index", "flow_source_cards")


def projection(database):
    return {table: database.q_raw(f"select * from {table} order by all") for table in TABLES}


def rebuilt(database):
    legacy_refresh_index(database.con())
    return projection(database)


@pytest.fixture
def reopen(database, monkeypatch):
    """Restart on the same file; returns the cases whose index was built again."""
    def start():
        built, refresh = [], source_ledger.refresh_index
        monkeypatch.setattr(source_ledger, "refresh_index",
                            lambda connection, case_id=None, source_id=None:
                            (built.append(case_id), refresh(connection, case_id, source_id)))
        with database._lock:
            database._con.close()
            database._con = None
            database.con()
        monkeypatch.setattr(source_ledger, "refresh_index", refresh)
        return built
    return start


@pytest.fixture
def imported(client, database, make_case):
    """Two cases: one with cards, an own-ledger entry and two imports; one with a single card."""
    cid, other = make_case("Synthetic marked index"), make_case("Synthetic other index")
    complete(client, cid, card_payload("000SYN-CARD-1"))
    complete(client, cid, complex_source()[0], "synthetic-second.zip")
    complete(client, other, card_payload("000SYN-CARD-2"))
    assert all(projection(database).values())
    return cid, other


def test_a_start_after_ordinary_imports_builds_nothing_again(client, database, imported, reopen):
    before = projection(database)
    assert reopen() == [] and reopen() == []
    assert projection(database) == before == rebuilt(database)


CHANGES = {
    "record-retired": "update import_records set disposition='cancelled' where case_id=?",
    "link-removed": "delete from flow_sources where case_id=? and source_row=1",
    "source-read-by-another-profile": "update import_sources set parser_version='SYN-unsupported' where case_id=?",
    "source-withdrawn": "update import_source_operations set active=false where case_id=?",
    "member-lost": "delete from import_members where case_id=?",
    "index-lost": "delete from source_ledger_index where case_id=?",
    "index-changed": "update source_ledger_index set counter_name='SYN-STALE' where case_id=?",
    "card-lost": "delete from flow_source_cards where case_id=?",
    "never-marked": "delete from source_index_marks where case_id=?",
}


@pytest.mark.parametrize("change", CHANGES)
def test_a_change_nothing_refreshed_is_rebuilt_for_that_case_alone(client, database, imported, reopen, change):
    cid, _other = imported
    database.x(CHANGES[change], [cid])
    # The event decisions rest on the reading profile too: its change has them derived again, and the index with them.
    assert reopen() == [cid] * (2 if change == "source-read-by-another-profile" else 1)
    current = projection(database)
    assert current == rebuilt(database)
    assert not any("SYN-STALE" in json.dumps(item, default=str) for item in current["source_ledger_index"])


def test_an_added_source_does_not_mark_an_index_that_was_already_stale(client, database, imported, reopen):
    cid, _other = imported
    database.x("delete from flow_sources where case_id=? and source_row=1", [cid])
    complete(client, cid, card_payload("000SYN-CARD-3"), "synthetic-third.csv")
    assert reopen() == [cid] and reopen() == []
    assert projection(database) == rebuilt(database)


def test_another_or_an_unknown_program_rebuilds_every_case(client, database, imported, reopen, monkeypatch):
    cid, other = imported
    monkeypatch.setattr(source_ledger, "_program", lambda: "synthetic-later-program")
    assert reopen() == [cid, other] and reopen() == []
    monkeypatch.setattr(source_ledger, "_program", lambda: None)
    assert reopen() == [cid, other] and reopen() == [cid, other]
    assert projection(database) == rebuilt(database)


def test_every_source_shape_reopens_to_the_full_rebuild(database, make_case, reopen):
    cid, foreign = card_sources(database, make_case)
    assert set(reopen()) == {cid, foreign} and reopen() == []
    assert projection(database) == rebuilt(database)


def test_a_deleted_case_leaves_no_mark(client, database, imported, reopen):
    cid, other = imported
    assert client.delete(f"/api/cases/{cid}").status_code == 200
    assert [item["case_id"] for item in database.q_raw("select case_id from source_index_marks")] == [other]
    assert reopen() == []


def test_no_statement_rewrites_the_details_of_a_stored_record():
    # The marks leave the text of import_records.details_json out (_index_facts): a statement that
    # changed it in place would leave an old index standing at every later start.
    statements = [(path.name, " ".join(match[0].split()))
                  for path in sorted((Path(__file__).resolve().parents[1] / "app").rglob("*.py"))
                  for match in re.finditer(r"update\s+import_records\b.*?\bwhere\b|(insert\s+or\s+replace|merge)\s+into\s+import_records\b",
                                           path.read_text(encoding="utf-8"), re.IGNORECASE | re.DOTALL)]
    assert len(statements) >= 3 and all(re.search(r"\bset disposition=", text) for name, text in statements if name != "import_answers.py")
    # One does, within the import that writes the row: the user's answers, which the index does not read (next test).
    assert {name for name, text in statements if "details_json" in text} == {"import_answers.py"}


def test_an_answer_written_into_a_row_changes_nothing_the_index_reads(database, imported, reopen):
    cid, _other = imported
    before = projection(database)
    row = database.q_raw("select source_id,member_path,source_row,details_json from import_records where case_id=? and disposition='imported' limit 1", [cid])[0]
    given = {"member_path": row["member_path"], "source_row": row["source_row"], "field": "date", "value": "earlier", "at": "2027-01-02T00:00:00Z"}
    import_answers.write(cid, row["source_id"], {import_column_decision.ROWS: [given]})
    after = database.q_raw("select details_json from import_records where case_id=? and source_id=? and source_row=?",
                           [cid, row["source_id"], row["source_row"]])[0]["details_json"]
    assert import_answers.FIELD in json.loads(after) and import_answers.FIELD not in json.loads(row["details_json"])
    assert projection(database) == before == rebuilt(database) and reopen() == []
