"""After an upgrade, retained originals are re-read with the new reading (maintainer decision P5).

A synthetic upgrade stands in for a real one: interpretation generation 1
reads a negative amount with its stated direction as the absolute amount, a
row the current reading leaves unresolved. Rows are compared by original-row
identity (original digest, member, physical row). The previous revision stays
inspectable and one click restores it exactly, unless the case was written
since. Synthetic statements only.

The amount-sign reading (S0, #170) now reads that very row as a payment, so
these tests read as releases before it did (``former_amount_sign_reading``):
the synthetic upgrade still stands for a change of reading. Generation 3,
which brings the amount-sign reading itself, has its own test at the end.
"""
from decimal import Decimal
import json
from pathlib import Path
import threading
import time

import duckdb
import pytest

from app import table_amount_sign, table_import
from app.services import imports, upgrade_reread
from test_api_v1 import poll
from test_import_auto_resume import idle_thread, interrupted_commit
from test_mirror_pending_groups import decide
from test_mirror_verdict_durability import into, out

HEADER = "交易时间,本方账号,对方账号,交易金额,收付标志,币种\n"
ROWS = ("2026-03-01 10:00:00,000101,000202,100.00,收,CNY\n"
        "2026-03-01 11:00:00,000101,000303,-20.00,支,CNY\n"
        "2026-03-01 12:00:00,000101,000404,30.00,支,CNY\n")
BLOCKED = "升级后这个案件又有新的导入或认定，不能一键退回"
UPDATED_AGAIN = "程序在重读之后又更新过，上一修订不能一键退回"


def load(client, cid, text, name="statement.csv", mapping=None, *, mark_accounts=None):
    base = f"/api/v1/cases/{cid}"
    blob = text.encode() if isinstance(text, str) else text
    ready = client.post(base + "/imports/preview", files={"file": (name, blob)}).raise_for_status().json()
    if mapping:  # the user changes the mapping and previews again before confirming
        ready = client.post(base + f"/imports/{ready['import_id']}/preview", json={
            "mode": ready["mode"], "mapping": mapping(ready["mapping"])}).raise_for_status().json()
    submission = {"mode": ready["mode"], "mapping": ready["mapping"]}
    if mark_accounts is not None:
        submission["mark_accounts"] = mark_accounts
    if ready.get("layout_review"):
        submission["ready_revision"] = ready["layout_review"]["revision"]
    client.post(base + f"/imports/{ready['import_id']}/commit", json=submission).raise_for_status()
    job = poll(client, cid, ready["import_id"])
    assert job["stage"] == "done", job
    return ready["import_id"]


@pytest.fixture(autouse=True)
def _former_amount_sign(former_amount_sign_reading):
    """The reading these tests' synthetic upgrade stands beside (see the module note)."""


# The generation a synthetic upgrade brings, and the one after it.
NEXT = upgrade_reread.REREAD_GENERATION + 1


def upgrade(monkeypatch, generation=NEXT):
    real = table_import._amount_field

    def read_negative_as_absolute(row, candidates, name, issues):
        value = real(row, candidates, name, issues)
        return -value if name == "amount" and value is not None and value < 0 else value

    monkeypatch.setattr(table_import, "_amount_field", read_negative_as_absolute)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", generation)


def upgrade_amounts(monkeypatch, readings):
    """A synthetic upgrade that reads the given (field, amount) pairs differently, and nothing else."""
    real = table_import._amount_field

    def read(row, candidates, name, issues):
        value = real(row, candidates, name, issues)
        return readings.get((name, value), value)

    # Balances are read by the balance reading's own function since T3 (F11).
    real_balance = table_import._balance_field

    def read_balance(row, candidates, name, notes, issues=None):
        value = real_balance(row, candidates, name, notes, issues)
        return readings.get((name, value), value)

    monkeypatch.setattr(table_import, "_amount_field", read)
    monkeypatch.setattr(table_import, "_balance_field", read_balance)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", NEXT)


def tracked(database, cid):
    """The canvas references, by the original row each points at: every flow, counted or not."""
    return database.q_raw("""select distinct s.filename, r.source_row, t.canvas_id from tracked_flows t
        join flow_sources fs on fs.case_id=t.case_id and fs.flow_id=t.flow_id and fs.disposition in ('imported','duplicate')
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join import_source_operations o on o.case_id=fs.case_id and o.source_id=fs.source_id and o.active
        where t.case_id=? order by all""", [cid])


def facts(database, cid):
    """Everything a revision holds, as plain rows, for an exact comparison."""
    tables = {
        "flows": "select id,batch_id,cast(amount as varchar) amount,currency,payer_account,payee_account from flows where case_id=? order by id",
        "batches": "select id from batches where case_id=? order by id",
        "flow_sources": "select source_id,source_row,flow_id,disposition from flow_sources where case_id=? order by all",
        "records": "select source_id,record_no,disposition,reason_code from import_records where case_id=? order by all",
        "operations": "select source_id,batch_id,active from import_source_operations where case_id=? order by all",
        "sources": "select source_id,parser_version from import_sources where case_id=? order by all",
        "tracked": "select flow_id,canvas_id from tracked_flows where case_id=? order by all",
        "mains": "select account from main_accounts where case_id=? order by all",
    }
    return {name: database.q_raw(sql, [cid]) for name, sql in tables.items()}


def check_batch_switch(client, database, cid, live, retired, *, returned=False, read=None):
    """Only the current receipt can withdraw the single imported statement."""
    def registration():
        [row] = database.q_raw(
            """select o.source_id, b.id from import_source_operations o
               join batches b on b.case_id=o.case_id and b.id=o.batch_id where o.case_id=? and o.active""", [cid])
        assert (row["source_id"], str(row["id"])) == (live["source_id"], live["batch_id"])
        for saved in (live, retired):
            # Stay on the original interface. V1 also serializes optional fields.
            source = saved["source_id"]
            result = read(client, cid, source) if read else imports.progress(cid, source)["result"]
            assert result == saved

    registration()
    before = facts(database, cid)
    assert [r["source_id"] for r in before["operations"] if r["active"]] == [live["source_id"]]
    if not returned:
        [old] = [r for r in before["operations"] if r["source_id"] == retired["source_id"]]
        assert str(old["batch_id"]) == retired["batch_id"] and not old["active"]
        assert all(str(row["batch_id"]) == retired["batch_id"] and not row["active"]
                   for row in database.q_raw("select batch_id, active from evidence_sources where case_id=? and source_id=?",
                                             [cid, retired["source_id"]]))
    assert client.delete(f"/api/batches/{retired['batch_id']}", params={"case_id": cid}).status_code == 404
    for source in (retired["source_id"], live["source_id"]):
        response = client.delete(f"/api/v1/cases/{cid}/sources/{source}/operation",
                                 params={"expected_batch_id": retired["batch_id"]})
        # Return restores the original source table. The later receipt stays in history.
        expected = ((404, "import_not_found") if returned and source == retired["source_id"]
                    else (409, "source_operation_changed"))
        assert (response.status_code, response.json()["error"]["code"]) == expected
    registration()
    assert facts(database, cid) == before


def status(client, cid):
    response = client.get(f"/api/v1/cases/{cid}/reread")
    assert response.status_code == 200, response.text
    return response.json()


def revert_current(client, cid):
    """An immediate confirmation of the displayed revision, without retries."""
    current = status(client, cid)
    assert current["revert_available"] and current["revert_revision"]
    return client.post(f"/api/v1/cases/{cid}/reread/revert", json={"expected_revision": current["revert_revision"]})


def counted(client, cid):
    """The counted transfers: an unresolved row stays an observation outside them."""
    funds = client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["funds"]
    return funds["count"]["upper"], funds["totals"][0]["upper"]


@pytest.fixture
def old_case(client, database, make_case):
    cid = make_case("Synthetic case read by the old version")
    load(client, cid, HEADER + ROWS)
    flows = database.q_raw("select id from flows where case_id=? order by id", [cid])
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [row["id"] for row in flows]}).status_code == 200
    assert client.post("/api/main-accounts", json={"case_id": cid, "account": "000101", "name": "合成本方"}).status_code == 200
    assert counted(client, cid) == (2, "130.00")
    return cid


@pytest.mark.parametrize("partitioned", [False, True])
def test_an_upgrade_rereads_the_case_and_the_previous_revision_is_inspectable_and_restorable(
        client, database, old_case, monkeypatch, partitioned):
    if partitioned:
        monkeypatch.setattr(upgrade_reread, "_DIFF_ROWS", 1)
    cid = old_case
    before = facts(database, cid)
    references = tracked(database, cid)
    assert len(references) == 3  # the uncounted negative row is on the canvas too
    assert status(client, cid)["state"] == "none"
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    # The current revision counts the negative row under the new reading.
    assert counted(client, cid) == (3, "150.00")
    after = facts(database, cid)
    # Every row keeps its canvas reference (counted or not) and the marks stay, on the flows that now carry them.
    assert tracked(database, cid) == references and after["mains"] == before["mains"]
    current = status(client, cid)
    assert current["state"] == "current" and current["revert_available"] is True
    summary = current["summary"]
    assert (summary["added"], summary["removed"], summary["changed"], summary["other"], summary["total"]) == (1, 0, 0, 0, 1)
    assert summary["by_currency"] == [{"currency": "CNY", "added": 1, "removed": 0, "changed": 0,
                                        "added_amount": "20.00", "removed_amount": "0.00"}]
    [row] = summary["rows"]
    assert (row["filename"], row["member_path"], row["source_row"], row["change"], row["before"]) == (
        "statement.csv", "table.csv", 3, "added", None)
    assert len(row["original"]) == 12
    assert row["after"] == {"amount": "20.00", "currency": "CNY", "payer_account": "000101", "payee_account": "000303",
                            "trade_time": "2026-03-01 11:00:00", "balance": None}
    assert current["message"].startswith("本次升级改了 1 笔")
    # The re-read wrote its own receipt; the old one is untouched.
    sessions = imports.list_sessions(str(cid))["items"]
    assert [item["upgrade_reread"] for item in sessions].count(True) == 1

    reverted = revert_current(client, cid)
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["state"] == "reverted"
    assert facts(database, cid) == before
    assert counted(client, cid) == (2, "130.00")
    # A reverted generation is not re-read again on the next start, but can be reapplied.
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert facts(database, cid) == before
    reapplied = client.post(f"/api/v1/cases/{cid}/reread/apply")
    assert reapplied.status_code == 200, reapplied.text
    upgrade_reread.wait_idle()
    assert counted(client, cid) == (3, "150.00")
    assert status(client, cid)["state"] == "current"


def test_a_case_written_after_the_reread_cannot_be_reverted(client, database, old_case, monkeypatch):
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    confirmed = status(client, cid)["revert_revision"]
    load(client, cid, HEADER + "2026-03-02 09:00:00,000101,000505,7.00,支,CNY\n", "later.csv")
    current = status(client, cid)
    assert current["revert_available"] is False and current["revert_blocked"] == BLOCKED
    written = facts(database, cid)
    refused = client.post(f"/api/v1/cases/{cid}/reread/revert", json={"expected_revision": confirmed})
    assert refused.status_code == 409
    assert refused.json()["error"] == {"code": "reread_revert_blocked", "message": BLOCKED}
    assert facts(database, cid) == written


def test_a_reread_that_changes_nothing_leaves_no_revision(client, database, make_case, monkeypatch):
    def unnecessary_pairing():
        pytest.fail("an unchanged reading cannot need a migration map")

    monkeypatch.setattr(upgrade_reread, "_pair_flows", unnecessary_pairing)
    cid = make_case("Synthetic case without negative rows")
    load(client, cid, HEADER + "2026-03-01 10:00:00,000101,000202,100.00,收,CNY\n")
    before = facts(database, cid)
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert facts(database, cid) == before
    assert status(client, cid)["state"] == "none"
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_a_failed_reread_leaves_the_case_and_its_files_unchanged(client, database, old_case, monkeypatch):
    cid = old_case
    before = facts(database, cid)
    sessions = len(imports.list_sessions(str(cid))["items"])
    upgrade(monkeypatch)

    def broken(*args, **kwargs):
        raise RuntimeError("synthetic failure after the new source was written")

    monkeypatch.setattr(imports, "_withdraw_batch", broken)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
    assert facts(database, cid) == before
    assert len(imports.list_sessions(str(cid))["items"]) == sessions
    assert status(client, cid)["state"] == "failed"
    assert not list((upgrade_reread.revision_root() / str(cid)).glob("*")) if (upgrade_reread.revision_root() / str(cid)).exists() else True


def test_a_case_with_an_unfinished_import_waits_for_the_next_start(client, database, make_case, old_case, monkeypatch):
    cid = old_case
    other = make_case("Synthetic case with an import in flight")
    load(client, other, HEADER + ROWS)
    waiting = load(client, other, HEADER + "2026-03-02 09:00:00,000101,000505,7.00,支,CNY\n", "later.csv")
    database.x("update import_sessions set stage='importing',result_json=null where import_id=?", [waiting])
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 1}
    assert status(client, cid)["state"] == "current"
    assert status(client, other)["state"] == "waiting"  # read again at the next start


def test_rereads_and_reverts_stay_within_their_case(client, database, make_case, old_case, monkeypatch):
    cid = old_case
    other = make_case("Synthetic untouched case")
    load(client, other, HEADER + "2026-03-01 10:00:00,000101,000202,100.00,收,CNY\n")
    untouched = facts(database, other)
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert facts(database, other) == untouched
    confirmation = {"expected_revision": status(client, cid)["revert_revision"]}
    assert client.post(f"/api/v1/cases/{other}/reread/revert", json=confirmation).status_code == 409
    assert status(client, cid)["state"] == "current"
    assert client.post("/api/v1/cases/999999/reread/revert", json=confirmation).status_code == 404


def test_a_package_carries_the_current_revision_and_its_restored_case_is_not_reread(
        client, database, old_case, monkeypatch):
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    exported = client.get(f"/api/cases/{cid}/export")
    assert exported.status_code == 200, exported.text
    restored = client.post("/api/cases/import", files={"file": ("case.fundcase", exported.content)})
    assert restored.status_code == 200, restored.text
    copy = int(restored.json()["case_id"])
    assert counted(client, copy) == (3, "150.00")
    upgrade(monkeypatch, generation=NEXT + 1)
    assert upgrade_reread.run_pending()["reread"] == 1  # only the original case has retained originals
    assert status(client, copy)["state"] == "none"


def test_the_background_start_does_not_block_and_completes(client, old_case, monkeypatch):
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.start_background()
    upgrade_reread.wait_idle()
    assert status(client, cid)["state"] == "current"


def test_nothing_runs_while_every_source_is_read_as_this_version_reads_it(client, database, old_case, monkeypatch):
    before = facts(database, old_case)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", 0)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert facts(database, old_case) == before


def test_a_source_whose_reading_label_alone_differs_is_relabelled_in_place(client, database, make_case):
    """Review 中1: imported before the readings were recorded, read alike now: no rewrite, no revision."""
    cid = make_case("Synthetic case read before the table structure reading")
    load(client, cid, HEADER + ROWS)
    [source] = database.q_raw("select source_id,parser_version,readings_json from import_sources where case_id=?", [cid])
    assert json.loads(source["readings_json"]) == upgrade_reread.current_readings(source["parser_version"]) != {}
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    # As an import from before the reading label and before re-reading.
    [session] = database.q_raw("select request_json from import_sessions where import_id=?", [source["source_id"]])
    request = json.loads(session["request_json"])
    request.pop(imports.GENERATION_KEY)
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), source["source_id"]])
    database.x("update import_sources set readings_json=null where source_id=?", [source["source_id"]])
    before = facts(database, cid)
    records = database.q("select count(*) n from import_records where case_id=?", [cid])[0]["n"]
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert (current["state"], current["summary"], current["revert_available"]) == ("none", None, False)
    assert database.q("select count(*) n from import_records where case_id=?", [cid])[0]["n"] == records
    assert facts(database, cid) == before  # the same registration, records and flows
    [after] = database.q_raw("select readings_json from import_sources where source_id=?", [source["source_id"]])
    assert json.loads(after["readings_json"]) == upgrade_reread.current_readings(source["parser_version"])
    [session] = database.q_raw("select request_json from import_sessions where import_id=?", [source["source_id"]])
    assert json.loads(session["request_json"])[imports.GENERATION_KEY] == upgrade_reread.REREAD_GENERATION
    assert not upgrade_reread.revision_root().exists() or not any(upgrade_reread.revision_root().rglob("*.parquet"))
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_every_recorded_reading_is_one_a_profile_records_now():
    """A reading added to importer.SOURCE_READINGS says which profiles record it (current_readings),
    or is one a source records only when its rows needed it (the T3 balance, balance meaning and
    long-number readings, and a family table's decoding: ``_data_readings``), never both."""
    from app import importer, table_archive, table_import
    recorded = {}
    for profile in {*table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES}:
        for name, version in upgrade_reread.current_readings(profile, amount_sign=True).items():
            recorded.setdefault(name, set()).add(version)
    data = upgrade_reread._data_readings()
    assert not recorded.keys() & data.keys()
    assert recorded.keys() | data.keys() == importer.SOURCE_READINGS.keys()
    assert all(versions <= importer.SOURCE_READINGS[name] for name, versions in recorded.items())
    assert all(any(current(version) for version in importer.SOURCE_READINGS[name]) for name, current in data.items())


def test_a_source_the_new_reading_maps_differently_waits_for_review(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic case mapped by hand")
    # The user left the currency column unmapped when confirming the old reading.
    load(client, cid, HEADER + ROWS, mapping=lambda mapping: {k: v for k, v in mapping.items() if k != "currency"})
    before = facts(database, cid)
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert facts(database, cid) == before
    current = status(client, cid)
    assert current["state"] == "none"
    [waiting] = current["needs_review"]
    assert (waiting["filename"], waiting["reason"]) == ("statement.csv", "reread_needs_review")


def test_after_a_further_update_the_previous_revision_is_not_restored(client, database, old_case, monkeypatch):
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    written = facts(database, cid)
    confirmed = status(client, cid)["revert_revision"]
    monkeypatch.setattr(imports, "_code_identity", "synthetic-later-version")
    current = status(client, cid)
    assert current["revert_available"] is False and current["revert_blocked"] == UPDATED_AGAIN
    refused = client.post(f"/api/v1/cases/{cid}/reread/revert", json={"expected_revision": confirmed})
    assert refused.status_code == 409
    assert refused.json()["error"] == {"code": "reread_revert_blocked", "message": UPDATED_AGAIN}
    assert facts(database, cid) == written


def test_the_reread_waits_for_interrupted_imports_redone_at_start(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic case with an interrupted old-reading import")
    iid = interrupted_commit(database, monkeypatch, cid, (HEADER + ROWS).encode())
    upgrade(monkeypatch)
    # Same code: the redo runs the frozen request, read under the old generation.
    assert imports.recover_interrupted()["resumed"] == 1
    upgrade_reread.start_background()
    upgrade_reread.wait_idle()
    assert poll(client, cid, iid)["stage"] == "done"
    # The case was re-read once the redo had finished, not left waiting for the next start.
    [row] = database.q_raw("select generation,state from case_rereads where case_id=?", [cid])
    assert (row["generation"], row["state"]) == (NEXT, "none")  # the synthetic redo already read the new way
    assert counted(client, cid) == (3, "150.00")


def mirror_case(client, make_case):
    cid = make_case("Synthetic two-ledger case with a verdict")
    load(client, cid, *reversed(out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"),
                                    ("2026-01-03", "100.00", "899.00"))))
    load(client, cid, *reversed(into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"),
                                     ("2026-01-03 15:00:00", "100.00", "602.00"))))
    flows = [int(item["id"]) for item in client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": flows}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    return cid


def pending(client, cid):
    return len(client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"])


def test_a_verdict_on_unchanged_facts_survives_the_reread(client, database, make_case, monkeypatch):
    cid = mirror_case(client, make_case)
    load(client, cid, HEADER + ROWS)
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert current["state"] == "current" and current["summary"]["total"] == 1
    assert current["summary"]["verdicts_to_confirm"] == 0
    assert pending(client, cid) == 0
    assert len(tracked(database, cid)) == 4


def test_a_verdict_on_a_changed_fact_goes_back_to_the_user(client, database, make_case, monkeypatch):
    cid = mirror_case(client, make_case)
    # Both sides now read 100.10, their balances agreeing: still one candidate pair, a changed fact.
    upgrade_amounts(monkeypatch, {("amount", Decimal("100.00")): Decimal("100.10"),
                                  ("balance", Decimal("899.00")): Decimal("898.90"),
                                  ("balance", Decimal("602.00")): Decimal("602.10")})
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert current["state"] == "current" and current["summary"]["changed"] == 2
    assert current["summary"]["verdicts_to_confirm"] == 2
    assert "其中 2 笔原有认定需重新确认" in current["message"]
    assert pending(client, cid) == 1
    assert revert_current(client, cid).status_code == 200
    assert pending(client, cid) == 0


def test_a_same_side_verdict_survives_the_reread(client, database, make_case, monkeypatch):
    from test_same_side_pending import A2, C2, REVIEW_FILES, _decide, _flows, _graph, _import, _named, _numbered, _sources

    def open_pairs():
        """The pending same-side pairs among the three numbered files, by original row."""
        rows = {str(item["id"]): tuple(sorted({_named(source) for source in _sources(client, cid, item["id"])}))
                for item in _flows(client, cid)}
        rows = {key: value for key, value in rows.items() if value and value[0][0] in REVIEW_FILES}
        graph = _graph(client, cid, list(rows))
        return sorted(sorted(tuple(sorted((rows[str(left)], rows[str(right)]))) for left, right in group["open_pairs"])
                      for group in graph.get("same_side_pending", []))

    cid = make_case("Synthetic case with a same-side verdict")
    for name in ("A.csv", "B.csv", "C.csv"):
        _import(client, cid, name, _numbered(REVIEW_FILES[name]))
    load(client, cid, HEADER + ROWS)
    unjudged = open_pairs()
    assert _decide(client, cid, [A2[0], C2[0]], "separate").status_code == 200
    judged = open_pairs()
    assert judged != unjudged
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert current["state"] == "current" and current["needs_review"] == []
    assert len(current["summary"]["rows"]) == 1  # only the negative row changed; all four files were read again
    assert database.q("select count(*) n from import_sessions where case_id=? and request_json like '%_upgrade_reread%'",
                      [cid])[0]["n"] == 4
    assert open_pairs() == judged


def test_an_original_a_fresh_upload_would_not_preview_alike_waits_for_review(client, database, old_case, monkeypatch):
    cid = old_case
    [session] = database.q_raw("select import_id,request_json from import_sessions where case_id=?", [cid])
    # Previewed in an intake trial: a plain upload of the same bytes takes other inputs.
    request = {**json.loads(session["request_json"]), imports._NARRATIVE_DECISIONS: True}
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), session["import_id"]])
    before = facts(database, cid)
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert facts(database, cid) == before
    [waiting] = status(client, cid)["needs_review"]
    assert waiting["reason"] == "reread_needs_review"


def test_on_the_desktop_the_reread_begins_after_the_workbench_first_screen(client, old_case, monkeypatch):
    cid = old_case
    monkeypatch.setattr(imports, "_activity", {"page": None, "expected": False, "done": set()})
    monkeypatch.setattr(imports, "_FIRST_SCREEN_LIMIT", 30.0)
    imports.expect_first_screen()
    upgrade(monkeypatch)
    upgrade_reread.start_background()
    time.sleep(1.0)
    # Pending before the first screen (review M5): the notice keeps waiting for it.
    assert status(client, cid)["state"] == "pending" and counted(client, cid) == (2, "130.00")
    for path in ("/", "/api/cases", "/api/stats"):
        imports.note_request(path)
        imports.note_response(path)
    upgrade_reread.wait_idle()
    assert status(client, cid)["state"] == "current"


# A process that imports with the old reading, one stopped inside its re-read's
# write, and a further start: the case is as before and nothing is left behind.
# It ends as the program does, by db.close(): an import leaves a worker reading the ledger's
# identities, and the engine refuses to close a connection a thread is using.
STOPPED = r"""
import asyncio,io,json,os,sys
from fastapi import UploadFile
from app import db,table_import
from app.api.models import CommitRequest
from app.services import imports,upgrade_reread
db._start_ckpt=lambda:None
step=os.environ['STEP']
if step=='import':
    cid=db.q("insert into cases(name) values ('Synthetic re-read stop') returning id")[0]['id']
    preview=asyncio.run(imports.upload(str(cid),UploadFile(file=io.BytesIO(os.environ['ROWS'].encode()),filename='statement.csv')))
    imports.commit(str(cid),preview['import_id'],CommitRequest(mode=preview['mode'],mapping=preview['mapping'],mark_accounts=[]))
    imports.wait_resumed()
    import time
    for _ in range(2000):
        if imports.progress(str(cid),preview['import_id'])['stage'] in ('done','error'): break
        time.sleep(.005)
elif step in ('reread','restart'):
    real=table_import._amount_field
    def absolute(row,candidates,name,issues):
        value=real(row,candidates,name,issues)
        return -value if name=='amount' and value is not None and value<0 else value
    table_import._amount_field=absolute
    upgrade_reread.REREAD_GENERATION+=1
    if step=='reread':
        real_withdraw=imports._withdraw_batch
        def withdraw(*args,**kwargs):
            real_withdraw(*args,**kwargs)
            os._exit(77)
        imports._withdraw_batch=withdraw
    upgrade_reread.run_pending()
else:
    upgrade_reread.REREAD_GENERATION+=1  # the version that stopped inside its re-read starts again
    upgrade_reread._start=lambda *args: False  # what the start marks, before its worker reads anything
    upgrade_reread.start_background()
facts={'flows':db.q_raw("select cast(amount as varchar) a from flows order by all"),
       'sessions':[row['import_id'] for row in db.q_raw("select import_id from import_sessions order by created_at")],
       'files':sorted(path.name for path in imports._directory().iterdir()),
       'queued':db.q_raw('select count(*) n from import_file_gc')[0]['n'],
       'revisions':sorted(str(path.relative_to(upgrade_reread.revision_root())) for path in upgrade_reread.revision_root().rglob('*'))
                   if upgrade_reread.revision_root().exists() else [],
       'state':[row['state'] for row in db.q_raw('select state from case_rereads')]}
print(json.dumps(facts))
db.close()
"""


def stopped_run(tmp_path, step):
    import os
    import subprocess
    import sys
    env = {**os.environ, "FUND_DATA_DIR": str(tmp_path / "数据"), "MPLCONFIGDIR": str(tmp_path / "mpl"),
           "FUNDS_TRACE_LICENSE_SECRET": "synthetic-reread-key-not-for-use", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONUTF8": "1", "ROWS": HEADER + ROWS, "STEP": step}
    return subprocess.run([sys.executable, "-c", STOPPED], cwd=Path(__file__).resolve().parents[1], env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


def test_a_reread_stopped_twice_is_failed_and_not_started_again(tmp_path):
    imported = stopped_run(tmp_path, "import")
    assert imported.returncode == 0, imported.stdout + imported.stderr
    before = json.loads(imported.stdout)
    for _ in range(2):  # the first stop is tried again at the next start, which stops too
        stopped = stopped_run(tmp_path, "reread")
        assert stopped.returncode == 77, stopped.stdout + stopped.stderr
    started = stopped_run(tmp_path, "restart")
    assert started.returncode == 0, started.stdout + started.stderr
    after = json.loads(started.stdout)
    assert after["state"] == ["failed"] and after["flows"] == before["flows"] and after["sessions"] == before["sessions"]


def test_a_stop_inside_the_reread_write_leaves_the_case_as_it_was(tmp_path):
    def run(step):
        return stopped_run(tmp_path, step)

    imported = run("import")
    assert imported.returncode == 0, imported.stdout + imported.stderr
    before = json.loads(imported.stdout)
    assert len(before["sessions"]) == 1 and before["files"] == [before["sessions"][0] + ".csv"]
    stopped = run("reread")
    assert stopped.returncode == 77, stopped.stdout + stopped.stderr
    started = run("start")
    assert started.returncode == 0, started.stdout + started.stderr
    after = json.loads(started.stdout)
    assert {key: after[key] for key in ("flows", "sessions", "files", "queued", "revisions")} == {
        **{key: before[key] for key in ("flows", "sessions", "files")}, "queued": 0, "revisions": []}
    assert after["state"] == ["pending"]  # read again at the next start with the new reading


def test_overlap_with_another_source_is_held_as_a_fresh_upload_would_hold_it(client, database, make_case, monkeypatch):
    import io
    import threading
    from app.services import import_posting_overlap
    from app.services.import_posting_overlap import HOLD
    from test_cross_source_support import base_rows, csv_carrier, register, workbook_carrier
    rows = base_rows()
    settle = import_posting_overlap.held_rows

    def undecided(case, plan, *args, **kwargs):
        # A row whose numbers and balance are those of a registered one is that row (posting-identity-v14). Where the
        # overlap check leaves one open, it is held: here the first that meets another source.
        held = settle(case, plan, *args, **kwargs)
        return held | {1} if plan.get("_card_existing_postings", {}).pop(1, None) is not None else held

    monkeypatch.setattr(import_posting_overlap, "held_rows", undecided)
    cid = make_case("Synthetic case with two carriers")
    register(client, cid, csv_carrier(rows))
    name, blob = workbook_carrier(rows)
    held = register(client, cid, (name, blob))
    assert [held["rows"][n]["disposition"] for n in sorted(held["rows"])] == ["unresolved"] + ["duplicate"] * 3
    fresh_case = make_case("Synthetic case with the other carrier only")
    register(client, fresh_case, csv_carrier(rows))
    fresh = imports._upload_sync(threading.Event(), str(fresh_case), io.BytesIO(blob), name, "v1")
    fresh_hold = json.loads(database.q_raw("select request_json from import_sessions where import_id=?",
                                           [fresh["import_id"]])[0]["request_json"])[HOLD]
    assert (fresh["automatic"], fresh_hold) == (False, [1])
    seen, real = {}, imports._upload_sync

    def spy(*args, **kwargs):
        result = real(*args, **kwargs)
        request = json.loads(database.q_raw("select request_json from import_sessions where import_id=?",
                                            [result["import_id"]])[0]["request_json"])
        seen[args[3]] = (result["automatic"], request.get(HOLD), result["stats"])
        return result

    monkeypatch.setattr(imports, "_upload_sync", spy)
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert seen[name] == (False, fresh_hold, fresh["stats"])
    # As a fresh upload would, it waits for the user; nothing was written.
    assert [item["filename"] for item in status(client, cid)["needs_review"]] == [name]


def test_a_reread_commits_what_a_fresh_upload_into_the_case_without_its_old_source_would(
        client, database, make_case, monkeypatch):
    from app.services import import_posting_overlap
    excluded, real = [], import_posting_overlap.held_rows

    def spy(*args, **kwargs):
        if not kwargs.get("commit"):
            excluded.append((args[3]["filename"], frozenset(kwargs.get("excluded", ()))))
        return real(*args, **kwargs)

    monkeypatch.setattr(import_posting_overlap, "held_rows", spy)
    history, real_history = [], imports._bind_table_plan_history

    def history_spy(*args, **kwargs):
        if kwargs.get("excluded_sources"):
            history.append(frozenset(kwargs["excluded_sources"]))
        return real_history(*args, **kwargs)

    monkeypatch.setattr(imports, "_bind_table_plan_history", history_spy)
    other = HEADER + "2026-03-01 12:00:00,000101,000404,30.00,支,CNY\n"
    cid = make_case("Synthetic case read by the old version")
    old_other = load(client, cid, other, "other.csv")
    reread = load(client, cid, HEADER + ROWS)
    upgrade(monkeypatch)
    fresh_case = make_case("Synthetic case read by the new version")
    load(client, fresh_case, other, "other.csv")
    fresh = load(client, fresh_case, HEADER + ROWS)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert status(client, cid)["state"] == "current"
    assert counted(client, cid) == counted(client, fresh_case) == (3, "150.00")
    sessions = {item["filename"]: item for item in imports.list_sessions(str(cid))["items"]
                if item["upgrade_reread"]}
    expected = next(item for item in imports.list_sessions(str(fresh_case))["items"] if item["import_id"] == fresh)
    keys = ("ok", "rows_dup", "skipped", "total")
    assert {key: sessions["statement.csv"]["result"][key] for key in keys} == {key: expected["result"][key] for key in keys}
    money = "select cast(amount as varchar) a,currency,payer_account,payee_account from effective_flows where case_id=? order by all"
    assert database.q_raw(money, [cid]) == database.q_raw(money, [fresh_case])
    holds = "select source_row,disposition from import_records where case_id=? and source_id=? order by all"
    assert (database.q_raw(holds, [cid, sessions["statement.csv"]["import_id"]])
            == database.q_raw(holds, [fresh_case, fresh]))
    assert reread != sessions["statement.csv"]["import_id"]
    # Ordinary previews exclude nothing; each re-read preview excludes only the registration it replaces.
    assert excluded == [("other.csv", frozenset()), ("statement.csv", frozenset()), ("other.csv", frozenset()),
                        ("statement.csv", frozenset()), ("other.csv", frozenset({old_other})),
                        ("statement.csv", frozenset({reread}))]
    # The same-original history checks leave out the same registration, and nothing else: at each
    # preview, then again at the write, which meets the case as its preview did.
    assert history == [frozenset({old_other}), frozenset({reread}), frozenset({old_other}), frozenset({reread})]



# Review of 09cbdeb: every persisted fact counts, and what the user did is kept or handed back.
WIDE = "交易时间,本方账号,对方账号,对方户名,交易金额,收付标志,币种,余额\n"
WIDE_ROWS = ("2026-03-01 10:00:00,000101,000202,合成甲,100.00,收,CNY,600.00\n"
             "2026-03-01 12:00:00,000101,000404,合成乙,30.00,支,CNY,570.00\n")


def read_cells(monkeypatch, cells):
    """A synthetic upgrade that reads the given (column, cell text) differently, and nothing else."""
    real = table_import._value

    def value(row, candidate):
        found = real(row, candidate)
        return cells.get((candidate.get("index"), found), found) if isinstance(found, str) else found

    monkeypatch.setattr(table_import, "_value", value)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", NEXT)


@pytest.mark.parametrize("cells,kind", [({(0, "2026-03-01 12:00:00"): "2026-03-01 12:30:00"}, "changed"),
                                        ({(7, "570.00"): "571.00"}, "changed"), ({(3, "合成乙"): "合成丙"}, "display")],
                         ids=["time", "balance", "counterparty"])
def test_a_new_reading_of_any_persisted_fact_is_a_revision(client, database, make_case, monkeypatch, cells, kind):
    cid = make_case("Synthetic case with a wide statement")
    load(client, cid, WIDE + WIDE_ROWS)
    before = facts(database, cid)
    read_cells(monkeypatch, cells)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert current["state"] == "current", current
    summary = current["summary"]
    # A name is display information: shown apart, never a content change or in the currency lines (review L6).
    assert (summary["changed"], summary["display"], summary["total"]) == ((1, 0, 1) if kind == "changed" else (0, 1, 0))
    assert [row["change"] for row in summary["rows"]] == [kind]
    if kind == "display":
        assert summary["by_currency"] == [] and "1 个原行仅显示信息变化" in current["message"]
    assert revert_current(client, cid).status_code == 200
    assert facts(database, cid) == before


def test_a_new_reading_of_an_uncounted_row_is_a_revision(client, database, old_case, monkeypatch):
    cid = old_case
    real = table_import._amount_field

    def stated(row, candidates, name, issues):
        value = real(row, candidates, name, issues)
        if name == "amount" and value is not None and value < 0:
            issues.append("invalid_amount")  # still not counted, for another stated reason
            return None
        return value

    monkeypatch.setattr(table_import, "_amount_field", stated)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", NEXT)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    summary = status(client, cid)["summary"]
    assert (summary["added"], summary["removed"], summary["changed"], summary["other"]) == (0, 0, 0, 1)
    assert counted(client, cid) == (2, "130.00")


def test_a_verdict_whose_time_changed_goes_back_to_the_user(client, database, make_case, monkeypatch):
    cid = mirror_case(client, make_case)
    read_cells(monkeypatch, {(0, "2026-01-03 15:00:00"): "2026-01-03 15:05:00"})
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert current["summary"]["changed"] == 1 and current["summary"]["verdicts_to_confirm"] == 1
    assert pending(client, cid) == 1


def test_an_original_registered_twice_counts_each_new_flow_once(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic case with one original registered twice")
    load(client, cid, HEADER + ROWS)
    load(client, cid, HEADER + ROWS, "statement-again.csv")
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    summary = status(client, cid)["summary"]
    assert (summary["added"], summary["total"]) == (1, 1)
    assert summary["by_currency"][0]["added_amount"] == "20.00"
    assert counted(client, cid) == (3, "150.00")


def test_a_reread_keeps_the_material_label_and_advances_no_counter(client, database, old_case, monkeypatch):
    cid = old_case
    labels = database.q_raw("select material_name,group_id,file_no from import_materials where case_id=?", [cid])
    counters = database.q_raw("select * from material_day_counters order by all")
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    active = database.q_raw("""select m.material_name,m.group_id,m.file_no from import_materials m
        join import_source_operations o on o.case_id=m.case_id and o.source_id=m.source_id and o.active
        where m.case_id=?""", [cid])
    assert active == labels and database.q_raw("select * from material_day_counters order by all") == counters


def test_an_automatic_main_account_the_user_removed_stays_removed(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic case whose automatic main account was removed")
    load(client, cid, HEADER + ROWS)
    mains = database.q_raw("select account from main_accounts where case_id=?", [cid])
    assert mains, "the import marks its own account"
    for row in mains:
        assert client.request("DELETE", "/api/main-accounts", json={"case_id": cid, "account": row["account"]}).status_code == 200
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert database.q_raw("select account from main_accounts where case_id=?", [cid]) == []


def test_rows_the_write_holds_that_the_preview_did_not_leave_the_case_unwritten(client, database, old_case, monkeypatch):
    from app.services import import_posting_overlap
    cid = old_case
    before = facts(database, cid)
    real = import_posting_overlap.held_rows

    def holds_at_write(case, plan, rows, session, snapshot, *, commit=False, excluded=(), **options):
        found = real(case, plan, rows, session, snapshot, commit=commit, excluded=excluded, **options)
        if not commit:
            return found
        request = json.loads(database.q_raw("select request_json from import_sessions where import_id=?",
                                            [session["import_id"]])[0]["request_json"] or "{}")
        return found | {1} if request.get(imports.UPGRADE_REREAD_KEY) else found

    monkeypatch.setattr(import_posting_overlap, "held_rows", holds_at_write)
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
    assert facts(database, cid) == before
    current = status(client, cid)
    assert current["state"] == "review" and current["message"]
    [held] = current["needs_review"]
    assert (held["filename"], held["reason"], held["rows"]) == ("statement.csv", "reread_held_at_write", 1)
    assert "_affected_records" not in held
    assert upgrade_reread.has_pending_payment_review(cid)
    from test_cross_source_support import cold_reopen
    for again in (False, True):
        if again:
            cold_reopen(database)
        assert len(upgrade_reread.disputed_payments(cid)) == 1
        assert client.get(f"/api/cases/{cid}/export").status_code == 409



def test_apply_starts_only_where_a_reread_may_start_and_says_when_it_is_queued(client, database, old_case, monkeypatch):
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    refused = client.post(f"/api/v1/cases/{cid}/reread/apply")  # current: revert first
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "reread_apply_unavailable"
    assert revert_current(client, cid).status_code == 200
    busy = threading.Event()
    blocker = threading.Thread(target=busy.wait, args=(10,))
    monkeypatch.setattr(upgrade_reread, "_running", blocker)
    blocker.start()
    try:
        queued = client.post(f"/api/v1/cases/{cid}/reread/apply").json()
        assert (queued["state"], queued["queued"]) == ("pending", True)
    finally:
        busy.set()
        blocker.join()
        upgrade_reread._running = None  # the stand-in worker ended without its own check


def test_tracking_changed_after_the_reread_blocks_the_revert(client, database, old_case, monkeypatch):
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    flow = database.q_raw("select flow_id from tracked_flows where case_id=? limit 1", [cid])[0]["flow_id"]
    assert client.request("DELETE", "/api/track", json={"case_id": cid, "flow_ids": [flow]}).status_code == 200
    current = status(client, cid)
    assert current["revert_available"] is False and current["revert_blocked"] == BLOCKED


def test_a_revert_writes_no_reference_onto_a_canvas_deleted_since(client, database, old_case, monkeypatch):
    cid = old_case
    flows = [row["id"] for row in database.q_raw("select id from flows where case_id=?", [cid])]
    created = client.post("/api/canvases/from-flows", json={"case_id": cid, "name": "合成画布", "flow_ids": flows, "snapshot": {}})
    assert created.status_code == 200, created.text
    canvas = created.json()["canvas_id"]
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    database.x("delete from canvases where case_id=? and id=?", [cid, canvas])
    database.x("delete from tracked_flows where case_id=? and canvas_id=?", [cid, canvas])
    database.x("update case_rereads set tracked_digest=? where case_id=?", [upgrade_reread._tracked_digest(cid), cid])
    assert revert_current(client, cid).status_code == 200
    assert database.q("select count(*) n from tracked_flows where case_id=? and canvas_id=?", [cid, canvas])[0]["n"] == 0


def test_snapshots_are_deleted_by_registration_only(client, database, old_case, monkeypatch):
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    first = database.q_raw("select snapshot_dir from case_rereads where case_id=?", [cid])[0]["snapshot_dir"]
    upgrade(monkeypatch, generation=NEXT + 1)
    real = table_import._amount_field
    monkeypatch.setattr(table_import, "_amount_field", lambda row, candidates, name, issues: (
        Decimal("31.00") if name == "amount" and (value := real(row, candidates, name, issues)) == Decimal("30.00")
        else real(row, candidates, name, issues)))
    upgrade_reread.run_pending()
    second = database.q_raw("select snapshot_dir from case_rereads where case_id=?", [cid])[0]["snapshot_dir"]
    assert second != first and not Path(first).exists() and Path(second).exists()
    assert database.q("select count(*) n from reread_folder_gc")[0]["n"] == 0
    left = upgrade_reread.revision_root() / str(cid) / ("a" * 32)  # a revision a stop left
    left.mkdir()
    stray = upgrade_reread.revision_root() / str(cid) / ("b" * 32)
    stray.mkdir()
    database.x("insert into reread_folder_gc(path,registered_at) values (?,current_timestamp)", [str(left)])
    upgrade_reread.cleanup()
    assert not left.exists() and stray.exists()


def test_the_status_never_waits_for_a_write(client, database, old_case):
    holding, release = threading.Event(), threading.Event()

    def write():
        with database.transaction():
            holding.set()
            release.wait(10)

    writer = threading.Thread(target=write)
    writer.start()
    try:
        assert holding.wait(10)
        started = time.monotonic()
        assert status(client, old_case)["state"] == "none"
        assert time.monotonic() - started < 2.0
    finally:
        release.set()
        writer.join()


def test_a_preview_while_a_reread_holds_the_slot_says_so(client, make_case):
    cid = make_case()
    with imports._redo_preview(upgrade_reread.REREAD_BUSY):
        refused = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("a.csv", (HEADER + ROWS).encode())})
    assert refused.status_code == 409 and refused.json()["error"]["message"] == "正在自动重读升级后的原件，请稍后再预览"


def test_a_reread_shares_the_retained_original_instead_of_copying_it(client, database, old_case, monkeypatch):
    import os
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    [old, new] = database.q_raw("select import_id,suffix from import_sessions where case_id=? order by created_at", [cid])
    assert os.path.samefile(imports._path(old["import_id"], old["suffix"]), imports._path(new["import_id"], new["suffix"]))


def test_every_history_binding_leaves_out_only_the_replaced_registration(client, database, old_case, monkeypatch):
    cid = old_case
    [old] = database.q_raw("select import_id from import_sessions where case_id=?", [cid])
    seen = []
    for name in ("_bind_feedback_plan", "_bind_stored_cancellation_history", "_bind_archive_header_history",
                 "_bind_table_history"):
        real = getattr(imports, name)

        def spy(*args, _real=real, _name=name, **kwargs):
            excluded = args[-1] if args and isinstance(args[-1], frozenset) else kwargs.get("excluded", ())
            if excluded:
                seen.append((_name, frozenset(excluded)))
            return _real(*args, **kwargs)

        monkeypatch.setattr(imports, name, spy)
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert {name for name, _ in seen} >= {"_bind_feedback_plan", "_bind_stored_cancellation_history",
                                           "_bind_archive_header_history", "_bind_table_history"}
    assert {excluded for _, excluded in seen} == {frozenset({old["import_id"]})}


def test_a_case_too_large_for_one_package_member_waits_for_the_user(client, database, old_case, monkeypatch):
    cid = old_case
    before = facts(database, cid)
    monkeypatch.setattr(upgrade_reread, "PACKAGE_SAFE_RECORDS", 4)
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert facts(database, cid) == before
    current = status(client, cid)
    assert (current["state"], current["message"]) == ("deferred", "案件较大，待案件包分片功能上线后再重读")
    # Not without saying so (review L10): the answer is the reason it waits, nothing starts.
    refused = client.post(f"/api/v1/cases/{cid}/reread/apply")
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"] == {**refused.json()["error"], "code": "reread_deferred",
                                       "message": "案件较大，待案件包分片功能上线后再重读"}
    assert status(client, cid)["state"] == "deferred" and facts(database, cid) == before
    started = client.post(f"/api/v1/cases/{cid}/reread/apply", json={"force_large": True})  # 立即重读
    assert started.status_code == 200, started.text
    upgrade_reread.wait_idle()
    assert status(client, cid)["state"] == "current"


def test_the_reading_registry_is_pinned_to_the_generation():
    """Changing how an original is read without bumping REREAD_GENERATION fails here (P5)."""
    assert upgrade_reread.READINGS_PINNED == {upgrade_reread.REREAD_GENERATION: upgrade_reread.readings_digest()}, (
        "the readings changed: bump REREAD_GENERATION, say what it changed and pin the new digest")


def test_an_original_left_for_review_is_previewed_and_confirmed_in_its_place(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic case mapped by hand, reviewed")
    load(client, cid, HEADER + ROWS, mapping=lambda mapping: {k: v for k, v in mapping.items() if k != "currency"})
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    [item] = status(client, cid)["needs_review"]
    preview = client.post(f"/api/v1/cases/{cid}/reread/sources/{item['source_id']}/preview")
    assert preview.status_code == 200, preview.text
    view = preview.json()
    submission = {"mode": view["mode"], "mapping": view["mapping"]}
    if view.get("layout_review") or view.get("ready_evidence"):
        submission["ready_revision"] = (view.get("ready_evidence") or view["layout_review"])["revision"]
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    assert client.post(base + "/commit", json=submission).status_code == 200
    assert poll(client, cid, view["import_id"])["stage"] == "done"
    # Read as a fresh upload without the old registration, which went with the write.
    assert counted(client, cid) == (3, "150.00")
    assert database.q("select count(*) n from import_source_operations where case_id=? and active", [cid])[0]["n"] == 1
    assert status(client, cid)["needs_review"] == []
    missing = client.post(f"/api/v1/cases/{cid}/reread/sources/{item['source_id']}/preview")
    assert missing.status_code == 404


# Review of 09cbdeb..eb9511f: records keep their own registration, a reviewed original is the
# user's own import, every persisted fact counts, and the worker takes up what "apply" queues.
def mirror_members(database, cid):
    """The same-pair verdict members by original row, and whether each names an active registration."""
    return database.q_raw("""select d.verdict, m.side, s.filename, r.source_row, o.active,
               exists (select 1 from flows f where f.case_id=m.case_id and f.id=m.flow_id) present
        from mirror_decision_members m join mirror_decisions d on d.case_id=m.case_id and d.decision_id=m.decision_id
        join import_sources s on s.case_id=m.case_id and s.source_id=m.source_id
        join import_records r on r.case_id=m.case_id and r.source_id=m.source_id and r.record_no=m.source_row
        join import_source_operations o on o.case_id=m.case_id and o.source_id=m.source_id
        where m.case_id=? order by all""", [cid])


def test_an_original_registered_twice_keeps_a_verdict_on_both_sides_record_by_record(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic two-ledger case, the payer's original registered twice")
    payer = tuple(reversed(out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00"))))
    load(client, cid, *payer)
    load(client, cid, payer[0], "payer-again.csv")  # the same original, a second registration
    load(client, cid, *reversed(into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"),
                                     ("2026-01-03 15:00:00", "100.00", "602.00"))))
    load(client, cid, HEADER + ROWS)  # a row the upgrade reads anew: the re-read writes a revision
    flows = [int(item["id"]) for item in client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": flows}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    before = mirror_members(database, cid)
    assert {row["filename"] for row in before} == {"payer.csv", "payer-again.csv", "payee.csv"}
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    # Was: both records of the payer's flow moved onto one new record, a key conflict, and the re-read always failed.
    assert current["state"] == "current", current
    assert pending(client, cid) == 0  # the verdict stands on unchanged rows
    after = mirror_members(database, cid)
    assert [(row["verdict"], row["side"], row["filename"], row["source_row"]) for row in after] == [
        (row["verdict"], row["side"], row["filename"], row["source_row"]) for row in before]
    assert all(row["active"] and row["present"] for row in after)


# Review of ec995dc, high 1: the same, but the upgrade changes the pair's facts (100.00 -> 100.10, the
# balances following). The verdict goes back to the user; the payer's record kept two members of one
# row (one per registration), and clearing both onto the same key failed the whole re-read.
def test_an_original_registered_twice_whose_pair_facts_change_sends_the_verdict_back(
        client, database, make_case, monkeypatch):
    cid = make_case("Synthetic two-ledger case registered twice, facts changed")
    payer = tuple(reversed(out("payer.csv", ("2026-01-01 09:00:00", "1.00", "999.00"), ("2026-01-03", "100.00", "899.00"))))
    load(client, cid, *payer)
    load(client, cid, payer[0], "payer-again.csv")
    load(client, cid, *reversed(into("payee.csv", ("2026-01-01 09:30:00", "2.00", "502.00"),
                                     ("2026-01-03 15:00:00", "100.00", "602.00"))))
    flows = [int(item["id"]) for item in client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": flows}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "separate").status_code == 200
    upgrade_amounts(monkeypatch, {("amount", Decimal("100.00")): Decimal("100.10"),
                                  ("balance", Decimal("899.00")): Decimal("898.90"),
                                  ("balance", Decimal("602.00")): Decimal("602.10")})
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert current["state"] == "current", current
    assert current["summary"]["verdicts_to_confirm"] == 2
    assert pending(client, cid) == 1
    assert revert_current(client, cid).status_code == 200
    assert pending(client, cid) == 0


def review(client, cid, source_id):
    """Preview an original left for review; the submission confirms it as previewed."""
    preview = client.post(f"/api/v1/cases/{cid}/reread/sources/{source_id}/preview")
    assert preview.status_code == 200, preview.text
    view = preview.json()
    submission = {"mode": view["mode"], "mapping": view["mapping"]}
    if view.get("layout_review") or view.get("ready_evidence"):
        submission["ready_revision"] = (view.get("ready_evidence") or view["layout_review"])["revision"]
    return view, submission


def left_for_review(database, cid, filename):
    """An original whose earlier preview a plain upload would not repeat: the re-read leaves it to the user."""
    [session] = database.q_raw("select import_id,request_json from import_sessions where case_id=? and filename=?",
                               [cid, filename])
    request = {**json.loads(session["request_json"]), imports._NARRATIVE_DECISIONS: True}
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), session["import_id"]])
    return session["import_id"]


def test_a_reviewed_original_is_the_users_own_import_in_place_of_its_old_registration(
        client, database, make_case, monkeypatch):
    cid = mirror_case(client, make_case)
    load(client, cid, HEADER + ROWS)
    flows = [row["id"] for row in database.q_raw("select id from flows where case_id=?", [cid])]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": flows}).status_code == 200
    for row in database.q_raw("select account from main_accounts where case_id=?", [cid]):
        assert client.request("DELETE", "/api/main-accounts", json={"case_id": cid, "account": row["account"]}).status_code == 200
    payer, statement = left_for_review(database, cid, "payer.csv"), left_for_review(database, cid, "statement.csv")
    references, verdict = tracked(database, cid), mirror_members(database, cid)
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert {item["source_id"] for item in status(client, cid)["needs_review"]} == {payer, statement}

    view, submission = review(client, cid, payer)
    submission["mark_accounts"] = []  # the user unticks the ledger's own account
    # 1-2: listed like any upload, so "重新预览" opens it.
    listed = client.get(f"/api/v1/cases/{cid}/imports", params={"import_id": view["import_id"]}).json()["items"]
    assert [(item["stage"], item["upgrade_reread"]) for item in listed] == [("ready", False)]
    # 5: a start does not take the user's ready preview for a stopped re-read.
    upgrade_reread.cleanup()
    assert client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit", json=submission).status_code == 200
    assert poll(client, cid, view["import_id"])["stage"] == "done"
    # 4: canvas references and the verdict follow the original's rows to its new registration.
    assert tracked(database, cid) == references and pending(client, cid) == 0
    assert [(row["side"], row["filename"], row["source_row"]) for row in mirror_members(database, cid)] == [
        (row["side"], row["filename"], row["source_row"]) for row in verdict]
    assert all(row["active"] and row["present"] for row in mirror_members(database, cid))

    view, submission = review(client, cid, statement)
    # 3: confirmed with the user's main-account choice.
    submission["mark_accounts"] = ["000101"]
    assert client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit", json=submission).status_code == 200
    assert poll(client, cid, view["import_id"])["stage"] == "done"
    assert [row["account"] for row in database.q_raw("select account from main_accounts where case_id=?", [cid])] == ["000101"]
    assert counted(client, cid)[0] == 7  # four transfers of the two ledgers, three rows of the statement
    assert {(row["filename"], row["source_row"]) for row in tracked(database, cid)} >= {
        (row["filename"], row["source_row"]) for row in references}
    assert status(client, cid)["needs_review"] == []
    assert database.q("select count(*) n from import_source_operations where case_id=? and active", [cid])[0]["n"] == 3


def test_a_reviewed_original_meets_the_history_check_of_the_users_own_import(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic case mapped by hand, reviewed")
    load(client, cid, HEADER + ROWS, mapping=lambda mapping: {k: v for k, v in mapping.items() if k != "currency"})
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    [item] = status(client, cid)["needs_review"]
    view, submission = review(client, cid, item["source_id"])
    stored = json.loads(database.q_raw("select request_json from import_sessions where import_id=?",
                                       [view["import_id"]])[0]["request_json"])
    assert imports._HISTORY_ADMISSION in stored  # what the case's history decided when it was previewed
    # The history its confirmation covers is no longer what the case decides now.
    stored[imports._HISTORY_ADMISSION]["sha256"] = "0" * 64
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])
    before = facts(database, cid)
    client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit", json=submission)
    job = poll(client, cid, view["import_id"])
    assert (job["stage"], job["error_code"]) == ("error", "preview_history_changed")
    assert facts(database, cid) == before  # the old registration stays until a new preview is confirmed


def test_a_reviewed_original_interrupted_by_a_stop_is_redone_at_start(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic case mapped by hand, reviewed, stopped")
    load(client, cid, HEADER + ROWS, mapping=lambda mapping: {k: v for k, v in mapping.items() if k != "currency"})
    flows = [row["id"] for row in database.q_raw("select id from flows where case_id=?", [cid])]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": flows}).status_code == 200
    references = tracked(database, cid)
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    [item] = status(client, cid)["needs_review"]
    view, submission = review(client, cid, item["source_id"])
    with monkeypatch.context() as patch:
        patch.setattr(imports.threading, "Thread", idle_thread)
        assert client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit", json=submission).status_code == 200
    database.x("update import_sessions set owner_token='previous-process' where import_id=?", [view["import_id"]])
    upgrade_reread.cleanup()  # the re-read's own start-up cleanup leaves the user's import alone
    assert imports.recover_interrupted()["resumed"] == 1
    job = poll(client, cid, view["import_id"])
    assert (job["stage"], job["resumed_after_restart"]) == ("done", True)
    assert counted(client, cid) == (3, "150.00")
    assert tracked(database, cid) == references
    assert database.q("select count(*) n from import_source_operations where case_id=? and active", [cid])[0]["n"] == 1


NUMBERED = "序号,交易时间,本方账号,对方账号,交易金额,收付标志,币种\n"
NUMBERED_ROWS = ("1,2026-03-01 10:00:00,000101,000202,100.00,收,CNY\n"
                 "2,2026-03-01 12:00:00,000101,000404,30.00,支,CNY\n")


def test_a_new_reading_of_number_cells_alone_is_a_revision_equal_to_a_fresh_upload(
        client, database, make_case, monkeypatch):
    from app.services import import_posting_overlap
    cells = "select member_path,source_row,column_index,heading,literal,kind from source_number_cells where case_id=? order by all"
    cid = make_case("Synthetic case with row ordinals")
    load(client, cid, NUMBERED + NUMBERED_ROWS)
    before = database.q_raw(cells, [cid])
    assert before, "the ordinals are stored with the rows"
    real = import_posting_overlap.number_cells
    # The new reading stores ordinals zero-padded; nothing else is read differently
    # (the cells no heading names, which S1 passes beside them, included).
    monkeypatch.setattr(import_posting_overlap, "number_cells", lambda found, *unnamed: [
        (column, name, text.zfill(4) if kind == "ordinal" else text, kind)
        for column, name, text, kind in real(found, *unnamed)])
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", NEXT)
    fresh = make_case("Synthetic case read by the new version")
    load(client, fresh, NUMBERED + NUMBERED_ROWS)
    assert upgrade_reread.run_pending()["reread"] == 1
    current = status(client, cid)
    assert current["state"] == "current", current
    assert (current["summary"]["total"], current["summary"]["other"]) == (0, 2)
    active = """select member_path,source_row,column_index,heading,literal,kind from source_number_cells c
        where case_id=? and source_id in (select source_id from import_source_operations o where o.case_id=c.case_id and o.active)
        order by all"""
    assert database.q_raw(active, [cid]) == database.q_raw(active, [fresh]) != before


def test_a_case_applied_again_while_the_worker_runs_is_taken_up_in_the_same_run(client, database, make_case, monkeypatch):
    first, second = make_case("Synthetic case A"), make_case("Synthetic case B")
    for cid in (first, second):
        load(client, cid, HEADER + ROWS)
    upgrade(monkeypatch)
    real, calls = upgrade_reread.reread_case, []
    passed, resume = threading.Event(), threading.Event()

    def reread(case_id):
        calls.append(case_id)
        if case_id == first and calls.count(first) == 1:
            with database.transaction():  # a failure the user retries at once
                upgrade_reread._set(case_id, state="failed", generation=upgrade_reread.REREAD_GENERATION)
            return "failed"
        if case_id == second:
            passed.set()
            assert resume.wait(10)
        return real(case_id)

    monkeypatch.setattr(upgrade_reread, "reread_case", reread)
    assert upgrade_reread._start(upgrade_reread._drain)
    assert passed.wait(10)
    retried = client.post(f"/api/v1/cases/{first}/reread/apply").json()
    assert (retried["state"], retried["queued"]) == ("pending", True)
    resume.set()
    upgrade_reread.wait_idle()
    assert calls == [first, second, first]
    assert status(client, first)["state"] == status(client, second)["state"] == "current"


def test_an_apply_while_the_worker_is_stopping_is_never_lost(client, database, old_case, monkeypatch):
    cid = old_case
    upgrade(monkeypatch)
    with database.transaction():
        upgrade_reread._set(cid, state="failed", generation=upgrade_reread.REREAD_GENERATION)
    real, stopping, applied = upgrade_reread._due, threading.Event(), threading.Event()

    def due():
        found = real()
        if not found and not stopping.is_set():
            stopping.set()  # the worker found nothing due and is about to stop
            assert applied.wait(10)
        return found

    monkeypatch.setattr(upgrade_reread, "_due", due)
    assert upgrade_reread._start(upgrade_reread._drain)
    assert stopping.wait(10)
    queued = client.post(f"/api/v1/cases/{cid}/reread/apply").json()
    applied.set()
    assert queued["queued"] is True
    upgrade_reread.wait_idle()
    assert status(client, cid)["state"] == "current"


def test_a_failure_that_aborts_the_write_is_recorded_as_itself(client, database, old_case, monkeypatch):
    from app import diagnostics
    cid = old_case
    upgrade(monkeypatch)
    recorded = []
    monkeypatch.setattr(diagnostics, "record", lambda event, *, error=None, **fields: recorded.append(
        (fields.get("code"), type(error).__name__)))
    # A failure while executing (here a key conflict) aborts the whole transaction.
    monkeypatch.setattr(upgrade_reread, "_diff", lambda: database.x(
        "insert into cases(id,name) select id,name from cases where id=?", [cid]))
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
    current = database.q_raw("select state,summary_json from case_rereads where case_id=?", [cid])[0]
    # Not the aborted transaction's refusal to drop the comparison tables.
    assert (current["state"], json.loads(current["summary_json"])) == ("failed", {"error": "ConstraintException"})
    assert ("upgrade_reread_failed", "ConstraintException") in recorded


def test_a_snapshot_no_state_can_restore_is_deleted(client, database, old_case, monkeypatch):
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    snapshot = Path(database.q_raw("select snapshot_dir from case_rereads where case_id=?", [cid])[0]["snapshot_dir"])
    assert snapshot.exists()
    upgrade(monkeypatch, generation=NEXT + 1)
    withdraw = imports._withdraw_batch
    monkeypatch.setattr(imports, "_withdraw_batch", lambda *args: (_ for _ in ()).throw(RuntimeError("synthetic")))
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
    row = database.q_raw("select state,snapshot_dir from case_rereads where case_id=?", [cid])[0]
    assert (row["state"], row["snapshot_dir"]) == ("failed", None) and not snapshot.exists()
    monkeypatch.setattr(imports, "_withdraw_batch", withdraw)
    assert client.post(f"/api/v1/cases/{cid}/reread/apply").status_code == 200
    upgrade_reread.wait_idle()
    assert status(client, cid)["state"] == "none"  # the second generation reads nothing new
    folder = upgrade_reread.revision_root() / str(cid)
    assert not folder.exists() or not any(folder.iterdir())
    assert database.q("select count(*) n from reread_folder_gc")[0]["n"] == 0


def test_originals_beyond_the_parse_budget_are_parsed_at_the_write_and_read_alike(
        client, database, make_case, monkeypatch):
    import pathlib
    cid = make_case("Synthetic case of two originals")
    load(client, cid, HEADER + ROWS)
    load(client, cid, HEADER + "2026-03-02 10:00:00,000101,000505,-5.00,支,CNY\n", "later.csv")
    upgrade(monkeypatch)
    monkeypatch.setattr(upgrade_reread, "_PARSED_RECORDS", 3)  # the first original only
    parsed, real = [], imports._parse_committed

    def parse(session, request):
        parsed.append((session["filename"], database._lock._is_owned()))
        return real(session, request)

    monkeypatch.setattr(imports, "_parse_committed", parse)
    real_bytes = pathlib.Path.read_bytes
    monkeypatch.setattr(pathlib.Path, "read_bytes", lambda self: (_ for _ in ()).throw(AssertionError(self))
                        if self.suffix == ".parquet" else real_bytes(self))  # snapshot digests are streamed
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert parsed == [("statement.csv", False), ("later.csv", True)]
    assert status(client, cid)["summary"]["added"] == 2 and counted(client, cid) == (4, "155.00")


def test_rows_held_at_the_write_are_compared_by_original_row_not_by_number(client, database, old_case, monkeypatch):
    cid = old_case
    before = facts(database, cid)
    writing, real_run, real_amount = threading.local(), imports._run, table_import._amount_field

    def run(import_id, prepared=None):
        writing.active = True
        try:
            return real_run(import_id, prepared)
        finally:
            writing.active = False

    def amount(row, candidates, name, issues):
        value = real_amount(row, candidates, name, issues)
        if getattr(writing, "active", False) and name == "amount" and value is not None:
            if value < 0:
                return -value  # the write accepts the row its preview left for review...
            if value == Decimal("30.00"):
                issues.append("invalid_amount")  # ...and leaves another: as many rows, another one
                return None
        return value

    monkeypatch.setattr(imports, "_run", run)
    monkeypatch.setattr(table_import, "_amount_field", amount)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", NEXT)
    monkeypatch.setattr(upgrade_reread, "_PARSED_RECORDS", 0)  # every original is parsed at its write,
    monkeypatch.setattr(imports.import_preview_cache, "take", lambda key: None)  # read again there
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
    assert facts(database, cid) == before
    [held] = status(client, cid)["needs_review"]
    assert (held["reason"], held["rows"]) == ("reread_held_at_write", 1)


@pytest.mark.usefixtures("legacy_feedback_reader")
def test_a_feedback_package_holding_more_at_the_write_waits_for_review(client, database, make_case, monkeypatch):
    from test_feedback_import_api import archive, complete, preview, transaction
    cid = make_case("Synthetic feedback case")
    content = archive([transaction(), transaction(**{"交易流水号": "SYN-T2", "交易金额": "20.50"})])
    assert complete(client, cid, preview(client, cid, content))["stage"] == "done"
    before = facts(database, cid)
    writing, real_run, real_bind = threading.local(), imports._run, imports._bind_feedback_plan

    def run(import_id, prepared=None):
        writing.active = True
        try:
            return real_run(import_id, prepared)
        finally:
            writing.active = False

    def bind(case_id, parsed, excluded=()):
        real_bind(case_id, parsed, excluded)
        plan, rows = parsed[0].attrs.get("feedback_plan"), parsed[4]
        if excluded and getattr(writing, "active", False) and rows:
            # At the write, history decides one row the preview accepted (as an identity conflict would).
            record = next(record for record in plan["records"] if record["record_no"] == rows[0]["_source_row"])
            record.update(disposition="unresolved", reason_code="own_identity_conflict")
            rows[:] = rows[1:]

    monkeypatch.setattr(imports, "_run", run)
    monkeypatch.setattr(imports, "_bind_feedback_plan", bind)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", NEXT)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
    assert facts(database, cid) == before
    [held] = status(client, cid)["needs_review"]
    assert (held["reason"], held["rows"]) == ("reread_held_at_write", 1)


@pytest.mark.parametrize("name", ["..", "x" * 32, "a" * 31, "A" * 32, "a" * 32 + "/inner"])
def test_only_a_revision_folder_of_the_layout_is_ever_deleted(database, make_case, name):
    cid = make_case()
    root = upgrade_reread.revision_root()
    target = root / str(cid) / name if name != ".." else root / str(cid) / ".." / ("c" * 32)
    target.mkdir(parents=True, exist_ok=True)
    database.x("insert into reread_folder_gc(path,registered_at) values (?,current_timestamp)", [str(target)])
    upgrade_reread.cleanup()
    assert target.exists()
    assert database.q("select count(*) n from reread_folder_gc")[0]["n"] == 0


# Review of eb9511f..2d43ee8 (third round).
def other_carrier(text):
    """The same transactions in another original: the columns in another order."""
    lines = [line.split(",") for line in text.strip().split("\n")]
    return "\n".join(",".join([row[1], row[0], *row[2:]]) for row in lines) + "\n"


def attribution(database, cid):
    """Per flow, the active registrations that import it (by file and row) and how many link it."""
    return database.q_raw("""select fs.flow_id, list(s.filename || ':' || r.source_row order by s.filename)
               filter (where fs.disposition='imported') importing, count(*) links
        from flow_sources fs
        join import_source_operations o on o.case_id=fs.case_id and o.source_id=fs.source_id and o.active
        join import_sources s on s.case_id=fs.case_id and s.source_id=fs.source_id
        join import_records r on r.case_id=fs.case_id and r.source_id=fs.source_id and r.record_no=fs.source_row
        where fs.case_id=? group by fs.flow_id order by fs.flow_id""", [cid])


def test_a_second_carrier_left_out_keeps_the_flows_as_a_fresh_upload_would_own_them(
        client, database, make_case, monkeypatch):
    cid = make_case("Synthetic case with one statement in two carriers")
    load(client, cid, HEADER + ROWS)
    load(client, cid, other_carrier(HEADER + ROWS), "statement-carrier.csv")
    owned = attribution(database, cid)  # the two counted rows shared; each negative row an uncounted flow of its own
    assert all(len(row["importing"]) == 1 for row in owned) and sorted(row["links"] for row in owned) == [1, 1, 2, 2]
    left_for_review(database, cid, "statement-carrier.csv")  # not read again, as a PDF would not be
    before = facts(database, cid)
    # A generation that reads nothing differently: the withdrawn statement's flows stay with the
    # carrier, and that alone is no revision.
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", NEXT)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert status(client, cid)["state"] == "none" and facts(database, cid) == before
    # A generation that reads the statement's negative row anew: a revision, in which the flows the
    # carrier still holds are imported by the carrier, as a fresh upload after it would leave them.
    upgrade(monkeypatch, generation=NEXT + 1)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert current["state"] == "current" and (current["summary"]["added"], current["summary"]["other"]) == (1, 0)
    owned = attribution(database, cid)
    assert all(len(row["importing"]) == 1 for row in owned)
    shared = [row["importing"][0] for row in owned if row["links"] == 2]
    assert shared == ["statement-carrier.csv:2", "statement-carrier.csv:4"]
    assert sorted(row["importing"][0] for row in owned if row["links"] == 1) == ["statement-carrier.csv:3", "statement.csv:3"]


def retained(database, cid):
    [session] = database.q_raw("""select s.import_id,s.suffix from import_sessions s join import_source_operations o
        on o.case_id=s.case_id and o.source_id=s.import_id and o.active where s.case_id=?""", [cid])
    return session


def test_apply_with_no_original_left_to_read_settles_at_once(client, database, old_case, monkeypatch):
    """Review 中3: no registered original left (cleaned up after its retention), never left pending."""
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert revert_current(client, cid).status_code == 200
    session = retained(database, cid)
    imports._path(session["import_id"], session["suffix"]).unlink()
    database.x("update import_sessions set source_state='cleaned' where import_id=?", [session["import_id"]])
    applied = client.post(f"/api/v1/cases/{cid}/reread/apply").json()
    assert (applied["state"], applied["queued"], applied["needs_review"]) == ("none", False, [])
    row = database.q_raw("select generation,state from case_rereads where case_id=?", [cid])[0]
    assert (row["generation"], row["state"]) == (upgrade_reread.REREAD_GENERATION, "none")


def test_an_original_unreadable_for_now_is_listed_and_read_once_it_is_back(client, database, old_case, monkeypatch):
    """Review of 718ebbe: a moved original (or an unmounted volume) is never recorded as read."""
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert revert_current(client, cid).status_code == 200
    session = retained(database, cid)
    path = imports._path(session["import_id"], session["suffix"])
    moved = path.with_name(path.name + ".moved")
    path.rename(moved)
    applied = client.post(f"/api/v1/cases/{cid}/reread/apply").json()
    assert (applied["state"], applied["queued"]) == ("none", False)
    assert [(item["source_id"], item["reason"]) for item in applied["needs_review"]] == [(session["import_id"], "source_missing")]
    moved.rename(path)  # the original is back
    assert cid in upgrade_reread._due()
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert current["state"] == "current" and current["needs_review"] == []
    assert counted(client, cid) == (3, "150.00")


def test_a_case_queued_whose_original_went_meanwhile_is_settled_by_the_worker(client, database, old_case, monkeypatch):
    cid = old_case
    upgrade(monkeypatch)
    with database.transaction():
        upgrade_reread._set(cid, state="failed", generation=upgrade_reread.REREAD_GENERATION)
    real, gone = upgrade_reread._due, []

    def due():
        if not gone:  # the original goes after "apply" queued the case, before the worker reads it
            session = retained(database, cid)
            path = imports._path(session["import_id"], session["suffix"])
            path.rename(path.with_name(path.name + ".moved"))
            gone.append(path)
        return real()

    monkeypatch.setattr(upgrade_reread, "_due", due)
    assert client.post(f"/api/v1/cases/{cid}/reread/apply").json()["state"] == "pending"
    upgrade_reread.wait_idle()
    settled = status(client, cid)
    assert gone and settled["state"] == "none" and [item["reason"] for item in settled["needs_review"]] == ["source_missing"]
    # The case records this generation; the original is listed as unreadable under it.
    assert database.q_raw("select generation from case_rereads where case_id=?", [cid])[0]["generation"] == NEXT


def test_a_review_whose_originals_were_all_handled_says_so_and_finishes(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic case held at the write, then reviewed")
    load(client, cid, HEADER + ROWS)
    with database.transaction():
        [source] = database.q_raw("select import_id,filename from import_sessions where case_id=?", [cid])
        upgrade_reread._set(cid, state="review", generation=NEXT, review_json=json.dumps(
            [{"source_id": source["import_id"], "filename": source["filename"], "reason": "reread_held_at_write", "rows": 1}]))
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", NEXT)
    view, submission = review(client, cid, source["import_id"])
    assert client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit", json=submission).status_code == 200
    assert poll(client, cid, view["import_id"])["stage"] == "done"
    finished = status(client, cid)
    assert (finished["state"], finished["message"], finished["needs_review"]) == ("review", "待核原件已处理完", [])
    assert finished["rereadable"] == 0  # "完成重读" reads nothing more here
    done = client.post(f"/api/v1/cases/{cid}/reread/apply").json()  # 完成重读
    assert (done["state"], done["queued"]) == ("none", False)


def test_a_parse_whose_operation_context_fails_releases_its_staging(client, database, old_case, monkeypatch):
    import inspect
    from app import evidence_resolution
    cid = old_case
    upgrade(monkeypatch)
    real_context, real_close, closed = evidence_resolution.operation_context, imports._close_staging, []

    def context(parsed, digest):
        if any(frame.function == "_parse_committed" for frame in inspect.stack()):
            raise RuntimeError("synthetic failure binding the operation context")
        return real_context(parsed, digest)

    def close(parsed):
        if parsed is not None and any(frame.function == "_parse_committed" for frame in inspect.stack()):
            closed.append(parsed)
        return real_close(parsed)

    monkeypatch.setattr(evidence_resolution, "operation_context", context)
    monkeypatch.setattr(imports, "_close_staging", close)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
    [parsed] = closed
    plan = parsed[0].attrs.get("table_plan") or {}
    assert "_plan_store" not in plan and "_details_pool" not in plan  # released, not left to a later collection
    assert status(client, cid)["state"] == "failed"


# Review of 718ebbe..02730b0: an original unreadable under this generation never undoes the user's answer.
LATER = HEADER + "2026-03-02 10:00:00,000101,000505,-5.00,支,CNY\n"


def two_originals(client, database, make_case, name, later=LATER):
    """A case of two originals; the second one's retained original is moved away (returned: put it back)."""
    cid = make_case(name)
    load(client, cid, HEADER + ROWS)
    load(client, cid, later, "later.csv")
    [session] = database.q_raw("select import_id,suffix from import_sessions where case_id=? and filename='later.csv'", [cid])
    path = imports._path(session["import_id"], session["suffix"])
    moved = path.with_name(path.name + ".moved")
    path.rename(moved)
    return cid, session["import_id"], lambda: moved.rename(path)


def test_a_revert_made_while_an_original_was_unreadable_is_kept_when_it_is_back(client, database, make_case, monkeypatch):
    cid, later, put_back = two_originals(client, database, make_case, "Synthetic case reverted while one original is away")
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert current["state"] == "current" and [(item["source_id"], item["reason"]) for item in current["needs_review"]] == [
        (later, "source_missing")]
    assert revert_current(client, cid).status_code == 200
    reverted = facts(database, cid)
    put_back()
    assert upgrade_reread._due() == [] and upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert facts(database, cid) == reverted and status(client, cid)["state"] == "reverted"
    # The panel says the original is back; reading it again is the user's choice.
    assert [item["reason"] for item in status(client, cid)["needs_review"]] == ["source_restored"]


def test_a_failure_while_an_original_was_unreadable_waits_for_the_user_when_it_is_back(
        client, database, make_case, monkeypatch):
    cid, _, put_back = two_originals(client, database, make_case, "Synthetic case failed while one original is away")
    upgrade(monkeypatch)
    withdraw = imports._withdraw_batch
    monkeypatch.setattr(imports, "_withdraw_batch", lambda *args: (_ for _ in ()).throw(RuntimeError("synthetic")))
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
    monkeypatch.setattr(imports, "_withdraw_batch", withdraw)
    put_back()
    for _ in range(2):  # every later start
        assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert status(client, cid)["state"] == "failed"


def test_a_review_while_an_original_was_unreadable_waits_for_the_user_when_it_is_back(
        client, database, make_case, monkeypatch):
    from app.services import import_posting_overlap
    cid, _, put_back = two_originals(client, database, make_case, "Synthetic case held while one original is away")
    real = import_posting_overlap.held_rows

    def holds(case, plan, rows, session, snapshot, *, commit=False, excluded=(), **options):
        found = real(case, plan, rows, session, snapshot, commit=commit, excluded=excluded, **options)
        return found | {1} if commit and excluded else found

    monkeypatch.setattr(import_posting_overlap, "held_rows", holds)
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
    assert status(client, cid)["state"] == "review"
    monkeypatch.setattr(import_posting_overlap, "held_rows", real)
    put_back()
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert status(client, cid)["state"] == "review"


def test_a_finished_reread_reads_an_original_back_at_the_next_start_under_the_same_generation(
        client, database, make_case, monkeypatch):
    cid, later, put_back = two_originals(client, database, make_case, "Synthetic case read while one original is away")
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert counted(client, cid) == (3, "150.00")  # the later original keeps its old reading meanwhile
    # The case records this generation (it names what a revert would decline); the original is listed.
    assert database.q_raw("select generation from case_rereads where case_id=?", [cid])[0]["generation"] == NEXT
    put_back()
    assert upgrade_reread._due() == [cid]
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert (current["state"], current["generation"], current["needs_review"]) == ("current", NEXT, [])
    assert database.q_raw("select generation from case_rereads where case_id=?", [cid])[0]["generation"] == NEXT
    assert counted(client, cid) == (4, "155.00")
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_an_original_gone_for_good_is_not_read_again_at_every_start(client, database, make_case, monkeypatch):
    cid, later, _ = two_originals(client, database, make_case, "Synthetic case one of whose originals is gone")
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert database.q_raw("select generation from case_rereads where case_id=?", [cid])[0]["generation"] == NEXT
    for _ in range(3):
        assert upgrade_reread._due() == [] and upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert [item["reason"] for item in status(client, cid)["needs_review"]] == ["source_missing"]


def test_a_native_crash_is_recorded_at_the_next_start_without_paths():
    from app import diagnostics
    root = Path(diagnostics.__file__).resolve().parent  # the app package itself
    report = f"""Fatal Python error: Segmentation fault

Thread 0x0000000171f87000 (most recent call first):
  File "{root / 'services' / 'upgrade_reread.py'}", line 300 in _sample

Current thread 0x00000001f6d5c240 (most recent call first):
  File "{root / 'db.py'}", line 1039 in x
  File "{root / 'services' / 'upgrade_reread.py'}", line 342 in _diff
  File "/Users/syntheticholder/app/casefolder/x.py", line 5 in helper
  File "/opt/python/lib/python3.11/threading.py", line 975 in run
"""
    entry = diagnostics._crash_entry(report)
    assert (entry["event"], entry["code"]) == ("process_crashed", "segmentation_fault")
    # Only modules of the app package itself are named: a user's own "app" directory is not.
    assert entry["frames"] == [{"module": "app.db", "function": "x", "line": 1039},
                               {"module": "app.services.upgrade_reread", "function": "_diff", "line": 342},
                               {"module": "?", "function": "helper", "line": 5},
                               {"module": "?", "function": "run", "line": 975}]
    assert "syntheticholder" not in json.dumps(entry) and "casefolder" not in json.dumps(entry)


def test_the_start_records_what_faulthandler_left_and_removes_it(database):
    from app import diagnostics
    crash = diagnostics.path().with_name("crash.txt")
    crash.parent.mkdir(parents=True, exist_ok=True)
    crash.write_text('Fatal Python error: Aborted\n\nCurrent thread 0x1 (most recent call first):\n'
                     f'  File "{Path(diagnostics.__file__).resolve().parent / "db.py"}", line 7 in con\n', encoding="utf-8")
    diagnostics.watch_crashes()
    [line] = [json.loads(text) for text in diagnostics.path().read_text().splitlines() if "process_crashed" in text]
    assert (line["code"], line["frames"]) == ("aborted", [{"module": "app.db", "function": "con", "line": 7}])
    assert not crash.exists() or not crash.read_text().strip()


# Review of 02730b0..f075e50: a read of originals that came back is the same upgrade, with one revert point.
def start(monkeypatch):
    """A start as the program runs it: due cases marked before the first screen, then read."""
    upgrade_reread._mark_due()
    return upgrade_reread.run_pending()


def test_a_read_of_an_original_back_that_changes_nothing_keeps_the_revert(client, database, make_case, monkeypatch):
    cid, _, put_back = two_originals(client, database, make_case, "Synthetic case W1",
                                     later=HEADER + "2026-03-02 10:00:00,000101,000505,5.00,支,CNY\n")
    upgrade(monkeypatch)
    assert start(monkeypatch) == {"reread": 1, "skipped": 0}
    first = status(client, cid)
    assert first["state"] == "current" and first["revert_available"] is True
    snapshot = Path(database.q_raw("select snapshot_dir from case_rereads where case_id=?", [cid])[0]["snapshot_dir"])
    put_back()
    upgrade_reread._mark_due()
    marked = status(client, cid)
    # Marked apart: the state and the revert stay while it reads.
    assert (marked["state"], marked["restoring"], marked["revert_available"]) == ("current", True, True)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    after = status(client, cid)
    assert (after["state"], after["restoring"], after["revert_available"], after["needs_review"]) == ("current", False, True, [])
    assert snapshot.exists() and database.q_raw("select snapshot_dir from case_rereads where case_id=?", [cid])[0][
        "snapshot_dir"] == str(snapshot)


def test_a_read_of_an_original_back_joins_the_revision_and_a_revert_undoes_both(client, database, make_case, monkeypatch):
    cid, _, put_back = two_originals(client, database, make_case, "Synthetic case read in two passes")
    flows = [row["id"] for row in database.q_raw("select id from flows where case_id=?", [cid])]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": flows}).status_code == 200
    put_back()
    before, references = facts(database, cid), tracked(database, cid)
    [session] = database.q_raw("select import_id,suffix from import_sessions where case_id=? and filename='later.csv'", [cid])
    path = imports._path(session["import_id"], session["suffix"])
    path.rename(path.with_name(path.name + ".moved"))
    upgrade(monkeypatch)
    assert start(monkeypatch) == {"reread": 1, "skipped": 0}
    initial = status(client, cid)
    path.with_name(path.name + ".moved").rename(path)
    assert start(monkeypatch) == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert current["state"] == "current" and current["revert_available"] is True
    assert current["summary"]["restored"] is True and current["summary"]["added"] == 2
    assert "含恢复原件后的补读" in current["message"]
    assert counted(client, cid) == (4, "155.00")
    assert current["generation"] == initial["generation"]
    assert current["revert_revision"] != initial["revert_revision"]
    written = facts(database, cid), tracked(database, cid)
    refused = client.post(f"/api/v1/cases/{cid}/reread/revert",
                          json={"expected_revision": initial["revert_revision"]})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "reread_revision_changed"
    assert (facts(database, cid), tracked(database, cid)) == written
    assert revert_current(client, cid).status_code == 200
    # Both reads of this generation are undone, and the canvas references come back.
    assert facts(database, cid) == before and tracked(database, cid) == references
    assert counted(client, cid) == (2, "130.00")


def test_a_revert_while_originals_are_read_back_wins(client, database, make_case, monkeypatch):
    cid, _, put_back = two_originals(client, database, make_case, "Synthetic case reverted during a read back")
    upgrade(monkeypatch)
    assert start(monkeypatch) == {"reread": 1, "skipped": 0}
    put_back()
    upgrade_reread._mark_due()
    # The panel's revert works while the read back is due.
    assert revert_current(client, cid).status_code == 200
    reverted = facts(database, cid)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert status(client, cid)["state"] == "reverted" and facts(database, cid) == reverted


def test_a_relative_crash_frame_names_a_module_only_under_app():
    from app import diagnostics
    assert diagnostics._module("app/services/upgrade_reread.py") == "app.services.upgrade_reread"
    assert diagnostics._module("app\\db.py") == "app.db"
    for other in ("casefolder/app/x.py", "x.py", "app/../casefolder/x.py", "threading.py"):
        assert diagnostics._module(other) == "?", other


def test_a_read_back_finding_the_case_busy_leaves_no_mark_and_is_due_again(client, database, make_case, monkeypatch):
    cid, _, put_back = two_originals(client, database, make_case, "Synthetic case busy at its read back")
    upgrade(monkeypatch)
    assert start(monkeypatch) == {"reread": 1, "skipped": 0}
    put_back()
    upgrade_reread._mark_due()
    busy = upgrade_reread._busy
    monkeypatch.setattr(upgrade_reread, "_busy", lambda case_id, own=(): True)
    assert upgrade_reread.reread_case(cid) == "waiting"
    assert status(client, cid)["restoring"] is False and status(client, cid)["state"] == "current"
    monkeypatch.setattr(upgrade_reread, "_busy", busy)
    assert upgrade_reread._due() == [cid]


def test_a_former_source_without_the_duplicate_reading_is_read_again_once(client, database, old_case):
    """S1 with F44 (generation 2): a source committed before the duplicate reading was recorded (the
    former sources H1 names: posting_identity missing) is read again; read alike, it is relabelled in
    place, its rows, flows, canvas references and main accounts unchanged, and not read again."""
    cid = old_case
    [source] = database.q_raw("select source_id,parser_version,readings_json from import_sources where case_id=?", [cid])
    current = upgrade_reread.current_readings(source["parser_version"])
    assert json.loads(source["readings_json"]) == current and "posting_identity" in current
    # As committed by the generation before: no duplicate reading, generation 1.
    former = {name: version for name, version in current.items() if name != "posting_identity"}
    database.x("update import_sources set readings_json=? where source_id=?", [json.dumps(former), source["source_id"]])
    [session] = database.q_raw("select request_json from import_sessions where import_id=?", [source["source_id"]])
    request = {**json.loads(session["request_json"]), imports.GENERATION_KEY: 1}
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), source["source_id"]])
    database.x("update case_rereads set generation=1 where case_id=?", [cid])
    before = facts(database, cid)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert facts(database, cid) == before and counted(client, cid) == (2, "130.00")
    [after] = database.q_raw("select readings_json from import_sources where source_id=?", [source["source_id"]])
    assert json.loads(after["readings_json"]) == current
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_the_amount_sign_reading_reads_a_former_source_again_once(client, database, old_case, monkeypatch):
    """S0 with F44 (generation 3): a source committed under the former amount-sign reading (a negative
    with its stated direction a no-money observation, no amount_sign recorded) is read again by the
    amount-sign reading: the -20.00 支 row becomes the 20.00 payment it states, the source records the
    reading, and it is not read again."""
    cid = old_case
    [source] = database.q_raw("select source_id,parser_version,readings_json from import_sources where case_id=?", [cid])
    assert "amount_sign" not in json.loads(source["readings_json"])
    [session] = database.q_raw("select request_json from import_sessions where import_id=?", [source["source_id"]])
    request = {**json.loads(session["request_json"]), imports.GENERATION_KEY: 2}
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), source["source_id"]])
    database.x("update case_rereads set generation=2 where case_id=?", [cid])
    monkeypatch.setattr(imports, "AMOUNT_SIGN_READING", True)
    current = upgrade_reread.current_readings(source["parser_version"])
    assert current["amount_sign"] == table_amount_sign.READING
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert counted(client, cid) == (3, "150.00")
    # Read differently, the original is registered anew (the revision); the active registration records it.
    [after] = database.q_raw("""select s.readings_json from import_sources s join import_source_operations o
        on o.case_id=s.case_id and o.source_id=s.source_id and o.active where s.case_id=?""", [cid])
    assert json.loads(after["readings_json"]) == current
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


# M2 of the review of 97af85f: the reread under the amount-sign reading the
# program now uses (not the former one the tests above stand beside). The
# -20.00 支 row is then the 20.00 payment it states: three payments, 150.00.
@pytest.fixture
def signed_case(client, database, make_case, monkeypatch):
    monkeypatch.setattr(imports, "AMOUNT_SIGN_READING", True)
    cid = make_case("Synthetic case read by the amount-sign reading")
    load(client, cid, HEADER + ROWS)
    assert counted(client, cid) == (3, "150.00")
    return cid


def test_under_the_amount_sign_reading_a_label_alone_is_relabelled_in_place(client, database, signed_case):
    cid = signed_case
    [source] = database.q_raw("select source_id,parser_version,readings_json from import_sources where case_id=?", [cid])
    current = upgrade_reread.current_readings(source["parser_version"])
    assert json.loads(source["readings_json"]) == current and current["amount_sign"] == table_amount_sign.READING
    [session] = database.q_raw("select request_json from import_sessions where import_id=?", [source["source_id"]])
    request = json.loads(session["request_json"])
    request.pop(imports.GENERATION_KEY)
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), source["source_id"]])
    database.x("update import_sources set readings_json=null where source_id=?", [source["source_id"]])
    before = facts(database, cid)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current_status = status(client, cid)
    assert (current_status["state"], current_status["summary"], current_status["revert_available"]) == ("none", None, False)
    assert facts(database, cid) == before and counted(client, cid) == (3, "150.00")
    [after] = database.q_raw("select readings_json from import_sources where source_id=?", [source["source_id"]])
    assert json.loads(after["readings_json"]) == current
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_under_the_amount_sign_reading_a_reread_is_reverted_exactly(client, database, signed_case, monkeypatch):
    cid = signed_case
    before = facts(database, cid)
    upgrade_amounts(monkeypatch, {("amount", Decimal("30.00")): Decimal("31.00")})
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert counted(client, cid) == (3, "151.00")
    current = status(client, cid)
    assert current["state"] == "current" and current["revert_available"] is True
    reverted = revert_current(client, cid)
    assert reverted.status_code == 200, reverted.text
    assert reverted.json()["state"] == "reverted"
    assert facts(database, cid) == before and counted(client, cid) == (3, "150.00")
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_a_ledger_imported_with_its_flags_the_wrong_way_round_is_corrected_and_reverted(
        client, database, make_case, monkeypatch):
    """Generation 26: a ledger committed by its written flags is read again by its balances."""
    monkeypatch.setattr(imports, "AMOUNT_SIGN_READING", True)
    rows = [("100.00", "支", "1100.00", "转账"), ("20.00", "收", "1080.00", "消费"), ("30.00", "收", "1050.00", "取现"),
            ("45.00", "收", "1005.00", "手续费"), ("55.00", "支", "1060.00", "转账"), ("12.00", "支", "1072.00", "转账"),
            *[(f"0.3{n}", "支", f"{1072 + Decimal(total):.2f}", "结息") for n, total in ((0, "0.30"), (1, "0.61"), (2, "0.93"))]]
    text = "交易时间,本方账号,对方账号,交易金额,收付标志,余额,币种,摘要\n" + "".join(
        f"2026-0{month}-01 10:00:00,000101,000202,{amount},{flag},{balance},CNY,{note}\n"
        for month, (amount, flag, balance, note) in enumerate(rows, 1))
    cid = make_case("Synthetic ledger with its flags the wrong way round")

    def sides():
        return database.q_raw("""select cast(amount as varchar) amount,payer_account payer from flows
            where case_id=? order by flows.amount""", [cid])

    with monkeypatch.context() as former:
        former.setattr(table_amount_sign, "flagged_books", lambda facts: [])
        former.setattr(table_amount_sign, "READING", "amount-sign-reading-v3")
        load(client, cid, text)
    before, wrong = facts(database, cid), sides()
    assert [row["payer"] for row in wrong] == [*["000101"] * 4, *["000202"] * 3, "000101", "000101"]
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert [row["payer"] for row in sides()] == [*["000202"] * 4, *["000101"] * 3, "000202", "000202"]
    assert counted(client, cid) == (9, "262.93")
    assert status(client, cid)["revert_available"] is True
    assert revert_current(client, cid).status_code == 200
    assert sides() == wrong and facts(database, cid) == before
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_a_minus_beside_a_flag_is_read_again_by_its_balance_and_reverted(client, database, make_case, monkeypatch):
    """Generation 26: 支 -20.00 that raised the balance was booked as a payment; it is a payment taken back."""
    monkeypatch.setattr(imports, "AMOUNT_SIGN_READING", True)
    rows = [("100.00", "收", "1100.00"), ("30.00", "支", "1070.00"), ("-20.00", "支", "1090.00"), ("45.00", "支", "1045.00")]
    text = "交易时间,本方账号,对方账号,交易金额,收付标志,余额,币种\n" + "".join(
        f"2026-03-0{day} 10:00:00,000101,000202,{amount},{flag},{balance},CNY\n"
        for day, (amount, flag, balance) in enumerate(rows, 1))
    cid = make_case("Synthetic minus beside a flag")

    def payer():
        return database.q_raw("select payer_account from flows where case_id=? and amount=20", [cid])[0]["payer_account"]

    with monkeypatch.context() as former:
        former.setattr(table_amount_sign, "flagged_books", lambda facts: [])
        former.setattr(table_amount_sign, "READING", "amount-sign-reading-v3")
        load(client, cid, text)
    before = facts(database, cid)
    assert payer() == "000101"
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert payer() == "000202"
    assert revert_current(client, cid).status_code == 200
    assert payer() == "000101" and facts(database, cid) == before


def test_two_rows_once_taken_for_a_reversal_by_their_number_count_again_and_are_reverted(
        client, database, make_case, monkeypatch):
    """Generation 27: 20.00 received and 20.00 paid on under one number are two postings."""
    monkeypatch.setattr(imports, "AMOUNT_SIGN_READING", True)
    text = "交易时间,本方账号,对方账号,交易金额,收付标志,币种,交易流水号\n" + "".join(
        f"2026-03-01 1{hour}:00:00,000101,000202,{amount},{flag},CNY,{number}\n"
        for hour, (amount, flag, number) in enumerate([("20.00", "收", "SYN-LONG-7"), ("20.00", "支", "SYN-LONG-7"),
                                                       ("5.00", "支", "SYN-LONG-8")]))
    cid = make_case("Synthetic number without evidence")
    with monkeypatch.context() as former:
        former.setattr(table_amount_sign, "_reversal_pairs", lambda facts, ledgers, taken=(), doubts=None, rivals=None: {
            (fact["path"], fact["row"]): 5 - fact["row"] for fact in facts if fact["number"] == "SYN-LONG-7"})
        former.setattr(table_amount_sign, "READING", "amount-sign-reading-v4")
        load(client, cid, text)
    before = facts(database, cid)
    assert counted(client, cid) == (1, "5.00")
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert counted(client, cid) == (3, "45.00")
    assert revert_current(client, cid).status_code == 200
    assert counted(client, cid) == (1, "5.00") and facts(database, cid) == before


def test_under_the_amount_sign_reading_a_source_mapped_by_hand_waits_for_review(
        client, database, make_case, monkeypatch):
    monkeypatch.setattr(imports, "AMOUNT_SIGN_READING", True)
    cid = make_case("Synthetic signed case mapped by hand")
    load(client, cid, HEADER + ROWS, mapping=lambda mapping: {k: v for k, v in mapping.items() if k != "currency"})
    before = facts(database, cid)
    upgrade_amounts(monkeypatch, {("amount", Decimal("30.00")): Decimal("31.00")})
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert facts(database, cid) == before
    current = status(client, cid)
    assert current["state"] == "none"
    [waiting] = current["needs_review"]
    assert (waiting["filename"], waiting["reason"]) == ("statement.csv", "reread_needs_review")


# Integration run of #193: a stand-in left as the startup redo's worker (one with no join, or one whose
# wait fails) never stops the re-read's background worker; it waits only for a real thread.
@pytest.mark.parametrize("worker", ["no-join", "failing", "unstarted"])
def test_the_re_read_runs_whatever_stands_in_for_the_redo_worker(client, database, old_case, monkeypatch, worker):
    if worker == "no-join":
        stand_in = type("Idle", (), {"start": lambda self: None})()
    elif worker == "failing":
        stand_in = type("Broken", (threading.Thread,), {"join": lambda self, timeout=None: 1 / 0})()
        monkeypatch.setattr(imports, "wait_resumed", lambda timeout=None: 1 / 0)
    else:
        stand_in = threading.Thread(target=lambda: None)
    monkeypatch.setattr(imports, "_resume_worker", stand_in)
    imports.wait_resumed() if worker != "failing" else None
    upgrade(monkeypatch)
    assert upgrade_reread.start_background() is True
    upgrade_reread.wait_idle(60)
    assert upgrade_reread._running is None
    assert status(client, old_case)["state"] == "current"


# Generation 6: the same-class identity reading (I1). A case imported under the
# former reading is read again by it: a row may turn pending (two first-tier own
# numbers that differ), a row without an own identity may be booked, and an
# original whose preview now maps another column waits for review unchanged.
def _imported_before_identity_reading(client, database, make_case, monkeypatch, name, text):
    from app import identity_complement
    cid = make_case(name)
    with monkeypatch.context() as former:
        former.setattr(identity_complement, "active", lambda: False)
        load(client, cid, text)
    for source in database.q_raw("select source_id from import_sources where case_id=?", [cid]):
        [session] = database.q_raw("select request_json from import_sessions where import_id=?", [source["source_id"]])
        request = {**json.loads(session["request_json"]), imports.GENERATION_KEY: 5}
        database.x("update import_sessions set request_json=? where import_id=?",
                   [json.dumps(request), source["source_id"]])
    database.x("update case_rereads set generation=5 where case_id=?", [cid])
    return cid


def _records(database, cid):
    return [(row["record_no"], row["disposition"], row["reason_code"]) for row in database.q_raw(
        """select r.record_no,r.disposition,r.reason_code from import_records r join import_source_operations o
           on o.case_id=r.case_id and o.source_id=r.source_id and o.active where r.case_id=? order by r.record_no""",
        [cid])]


def test_two_differing_first_tier_accounts_still_count_after_the_re_read(client, database, make_case, monkeypatch):
    text = ("交易时间,交易账号,本端账号,对方账号,交易金额,收付标志,币种\n"
            "2026-03-01 10:00:00,000101,000909,000202,100.00,收,CNY\n"
            "2026-03-01 11:00:00,000101,000101,000303,30.00,支,CNY\n")
    cid = _imported_before_identity_reading(client, database, make_case, monkeypatch, "Synthetic two own accounts", text)
    assert counted(client, cid) == (2, "130.00")
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    # Generation 6 alone turned the row with two own numbers pending; since
    # generation 35 it counts under the first heading and is only marked.
    assert counted(client, cid) == (2, "130.00")
    assert [reason for _no, _disposition, reason in _records(database, cid)] == ["transaction_valid", "transaction_valid"]
    assert status(client, cid)["revert_available"] is True


def test_generation_6_books_a_row_its_query_account_identifies(client, database, make_case, monkeypatch):
    text = ("交易时间,本方账号,查询账号,对方账号,交易金额,收付标志,币种\n"
            "2026-03-01 10:00:00,000101,000101,000202,100.00,收,CNY\n"
            "2026-03-01 11:00:00,,000101,000303,30.00,支,CNY\n")
    cid = _imported_before_identity_reading(client, database, make_case, monkeypatch, "Synthetic query account", text)
    assert counted(client, cid) == (1, "100.00")
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert counted(client, cid) == (2, "130.00")
    assert status(client, cid)["revert_available"] is True


def test_generation_6_leaves_an_original_mapped_otherwise_for_review(client, database, make_case, monkeypatch):
    text = ("交易时间,本方账号,查询卡号,对方账号,交易金额,收付标志,币种\n"
            "2026-03-01 10:00:00,000101,000777,000202,100.00,收,CNY\n"
            "2026-03-01 11:00:00,000101,000777,000303,30.00,支,CNY\n")
    cid = _imported_before_identity_reading(client, database, make_case, monkeypatch, "Synthetic query card", text)
    before = facts(database, cid)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert facts(database, cid) == before
    [waiting] = status(client, cid)["needs_review"]
    assert waiting["reason"] == "reread_needs_review"


def test_generation_nine_reads_6_7_and_8_together_without_rewriting_their_receipts(client, database, make_case, monkeypatch):
    """Synthetic earlier readers in one case. I1, I7 and R1 have independent source labels.
    The currency rule must also re-read generation 8, even though its source labels are current."""
    from app import identity_complement, same_ledger_repeat, unit_statement_reading
    from test_cross_source_support import cold_reopen, funds
    from test_default_currency import _aligned_block, _encode
    from test_identity_complement import HEAD, R2_ROWS, lines
    from test_note_unit_statement_form import astra_table
    from test_same_ledger_repeat import TWICE
    from test_table_currency_region_lifecycle import receipt

    cid = make_case("Synthetic generations 6 through 8")
    monkeypatch.setattr(imports, "AMOUNT_SIGN_READING", True)
    originals = {}
    for generation, name, payload in [
            (6, "SYN-I1.csv", lines(HEAD, *R2_ROWS)),
            (7, "SYN-I7.csv", TWICE),
            (7, "SYN-R1.csv", astra_table("可用余额以银行系统记录为准", "备注")),
            (8, "SYN-FX.csv", _encode(_aligned_block(), ".csv"))]:
        with monkeypatch.context() as old:
            old.setattr(upgrade_reread, "REREAD_GENERATION", generation)
            old.setattr(imports, "SOURCE_CURRENCY_INTERPRETATION_VERSION", 6)
            old.setattr(table_import, "_account_currency_row", lambda *args: False)
            # Generation 51: a currency in the flag column, here the one of the account block, is asked about too.
            old.setattr(table_import, "_flags_name_foreign", lambda *args, **kwargs: False)
            gates = dict(imports._READING_GATES)
            if generation < 8:
                old.setattr(unit_statement_reading, "version", lambda: 0)
                gates.pop(unit_statement_reading.RECEIPT_KEY)
            if generation < 7:
                gates.pop(same_ledger_repeat.RECEIPT_KEY)
            old.setattr(imports, "_READING_GATES", gates)
            source = load(client, cid, payload, name)
            originals[name] = source, receipt(client, cid, source)
    assert originals["SYN-I1.csv"][1]["readings"]["identity_complement"] == identity_complement.POLICY
    assert originals["SYN-I7.csv"][1]["readings"]["same_ledger_repeat"] == same_ledger_repeat.POLICY
    assert originals["SYN-FX.csv"][1]["readings"]["unit_statement"] == unit_statement_reading.POLICY
    assert {name for name, (_, result) in originals.items() if "unit_statement" in result["readings"]} == {"SYN-FX.csv"}
    assert funds(client, cid) == (7, [{"currency": "CNY", "amount": "1273.08"}])
    cold_reopen(database)
    candidates = upgrade_reread._eligible(cid)
    assert {entry["import_id"] for entry in candidates} == {source for source, _ in originals.values()}
    requests = [json.loads(entry["request_json"]) for entry in candidates]
    assert {request[imports.GENERATION_KEY] for request in requests} == {6, 7, 8}
    for request in requests:
        generation = request[imports.GENERATION_KEY]
        assert request[imports.SOURCE_CURRENCY_INTERPRETATION_KEY] == 6
        assert ("same_ledger_repeat" in request[imports.READINGS_KEY]) is (generation >= 7)
        assert ("unit_statement" in request[imports.READINGS_KEY]) is (generation >= 8)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    current = status(client, cid)
    assert current["state"] == "current" and current["generation"] == upgrade_reread.REREAD_GENERATION, current
    # The rows beside the dollar account block count as before, in no currency until someone says which (F91).
    assert not current["needs_review"], current
    assert (current["summary"]["added"], current["summary"]["changed"]) == (2, 2)
    assert {entry["currency"]: (entry["changed"], entry["added_amount"]) for entry in current["summary"]["by_currency"]} == {
        "": (2, "0.00"), "CNY": (0, "5.00")}
    cold_reopen(database)
    assert funds(client, cid) == (9, [{"currency": "", "amount": "3.08"}, {"currency": "CNY", "amount": "1275.00"}])
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    active = database.q_raw("""select s.filename,s.parser_version,s.readings_json from import_sources s
        join import_source_operations o using(case_id,source_id) where s.case_id=? and o.active""", [cid])
    assert {entry["filename"] for entry in active} == originals.keys()
    assert all(not upgrade_reread.read_otherwise(json.loads(row["readings_json"]), row["parser_version"]) for row in active)
    labels = {row["filename"]: json.loads(row["readings_json"]) for row in active}
    assert labels["SYN-I1.csv"]["identity_complement"] == identity_complement.POLICY
    assert labels["SYN-I7.csv"]["same_ledger_repeat"] == same_ledger_repeat.POLICY
    assert all(item["unit_statement"] == unit_statement_reading.POLICY for item in labels.values())
    for source, result in originals.values():
        assert receipt(client, cid, source) == result
    reverted = revert_current(client, cid)
    assert reverted.status_code == 200 and reverted.json()["state"] == "reverted", reverted.text
    assert funds(client, cid) == (7, [{"currency": "CNY", "amount": "1273.08"}])
    for source, result in originals.values():
        assert receipt(client, cid, source) == result
    restored = database.q_raw("""select s.source_id,s.readings_json from import_sources s
        join import_source_operations o using(case_id,source_id) where s.case_id=? and o.active""", [cid])
    assert {item["source_id"]: json.loads(item["readings_json"]) for item in restored} == {
        source: result["readings"] for source, result in originals.values()}


@pytest.mark.parametrize("failure", [MemoryError, duckdb.OutOfMemoryException])
@pytest.mark.parametrize("nested", [False, True], ids=["follow", "nested-import"])
def test_memory_failure_keeps_the_case_and_retries_one_original_at_a_time(
        client, database, old_case, monkeypatch, failure, nested):
    cid = old_case
    before = facts(database, cid)
    upgrade(monkeypatch)
    database.x("set threads=3")
    # Trigger the intended first failure independently of the host's current load.
    monkeypatch.setattr(database, "_engine_memory", int(16 * 1024**3 * .8))
    monkeypatch.setattr(database.write_resources, "available_bytes", lambda: 8 * 1024**3)
    monkeypatch.setattr(database.write_resources, "idle_cpus", lambda: 8)
    prepare = upgrade_reread._prepare
    owner, operation = (imports, "_bind_table_plan") if nested else (upgrade_reread, "_follow")
    original = getattr(owner, operation)
    prepared, threads = [], []

    def observe_prepare(*args):
        result = prepare(*args)
        prepared.append(result[1] is not None)
        return result

    def limited(*args, **kwargs):
        if not nested or kwargs.get("commit"):
            threads.append(database.q_raw("select current_setting('threads') n")[0]["n"])
            if threads[-1] > 1:
                raise failure("synthetic memory pressure")
        return original(*args, **kwargs)

    monkeypatch.setattr(upgrade_reread, "_prepare", observe_prepare)
    monkeypatch.setattr(owner, operation, limited)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 1}
    failed = status(client, cid)
    assert failed["state"] == "failed" and "内存不足" in failed["message"]
    assert failed["summary"] is None and facts(database, cid) == before
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert client.post(f"/api/v1/cases/{cid}/reread/apply").status_code == 200
    upgrade_reread.wait_idle(30)
    assert status(client, cid)["state"] == "current"
    assert prepared == [True, False] and threads == [3, 1]
    assert database.q_raw("select current_setting('threads') n") == [{"n": 3}]
    assert counted(client, cid) == (3, "150.00")
    assert revert_current(client, cid).status_code == 200
    assert facts(database, cid) == before


def test_a_revert_shown_before_the_ledgers_were_read_still_reverts(client, database, make_case, monkeypatch):
    """The background reading of which numbers are one ledger moves the revision and writes nothing of the user's: a
    revert confirmed before it is taken (2026-12-24: it was refused as changed). Any other write still refuses it."""
    from app import account_identity, analysis_snapshot
    monkeypatch.setattr(account_identity, "read_later", lambda *a, **kw: None)
    cid = make_case("SYN revert beside the ledger reading")
    load(client, cid, HEADER + ROWS)
    before = facts(database, cid)
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    shown = status(client, cid)["revert_revision"]
    for _ in range(2):
        with database.transaction(), upgrade_reread.same_write(cid):
            analysis_snapshot.invalidate(cid, refresh_source_index=False)
    moved = status(client, cid)["revert_revision"]
    assert moved and moved != shown
    ask = lambda revision: client.post(f"/api/v1/cases/{cid}/reread/revert", json={"expected_revision": revision})
    assert ask("0" * 32).status_code == 409
    with database.transaction():
        held = analysis_snapshot.revision(cid)
        analysis_snapshot.invalidate(cid)
    assert ask(shown).status_code == ask(moved).status_code == 409
    database.x("update case_rereads set write_revision=? where case_id=?", [analysis_snapshot.revision(cid), cid])
    assert held == moved and ask(shown).status_code == 200
    assert facts(database, cid) == before


@pytest.mark.parametrize("marked", [False, True])
def test_replacement_withdrawals_share_one_rebuild_only_without_canvas_state(
        client, database, make_case, monkeypatch, marked):
    from app import event_resolution

    cid = make_case("SYN replacement projections")
    load(client, cid, HEADER + ROWS, mark_accounts=[])
    load(client, cid, HEADER + ROWS.replace("000101", "000505"), "SYN-second1.csv", mark_accounts=[])
    if marked:
        client.post("/api/main-accounts", json={"case_id": cid, "account": "000101"}).raise_for_status()
    before = facts(database, cid)
    assert counted(client, cid) == (4, "260.00")
    upgrade(monkeypatch)
    rebuild = event_resolution.rebuild
    sizes = []

    def record(case_id, *args, **kwargs):
        sizes.append(database.q_raw("select count(*) n from batches where case_id=?", [case_id])[0]["n"])
        return rebuild(case_id, *args, **kwargs)

    monkeypatch.setattr(event_resolution, "rebuild", record)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert sizes == ([1, 0, 1, 2] if marked else [0, 1, 2])
    assert counted(client, cid) == (6, "300.00")
    assert database.q_raw("select count(*) n from effective_flows where case_id=?", [cid]) == [{"n": 6}]
    revert_current(client, cid).raise_for_status()
    assert facts(database, cid) == before
    assert counted(client, cid) == (4, "260.00")


@pytest.mark.parametrize("serial", [False, True])
def test_coalesced_withdrawals_preserve_shared_rows_of_a_retained_third_batch(
        client, database, make_case, monkeypatch, serial):
    monkeypatch.setattr(upgrade_reread, "serial_write", lambda *a, **kw: serial)
    cid = make_case("SYN partial replacement")
    load(client, cid, HEADER + ROWS, mark_accounts=[])
    load(client, cid, HEADER + ROWS.replace("000101", "000505"), "SYN-second1.csv", mark_accounts=[])
    load(client, cid, other_carrier(HEADER + ROWS), "SYN-carrier.csv", mark_accounts=[])
    left_for_review(database, cid, "SYN-carrier.csv")
    before = facts(database, cid)
    called = []
    original = imports._withdraw_batch

    def withdraw(case_id, batch_id, **options):
        called.append(options.get("defer_projection", False))
        return original(case_id, batch_id, **options)

    monkeypatch.setattr(imports, "_withdraw_batch", withdraw)
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert called == [True, True]
    owned = attribution(database, cid)
    assert all(len(row["importing"]) == 1 for row in owned)
    assert sorted(row["importing"][0] for row in owned if row["links"] == 2) == [
        "SYN-carrier.csv:2", "SYN-carrier.csv:4"]
    assert counted(client, cid) == (6, "300.00")
    revert_current(client, cid).raise_for_status()
    assert facts(database, cid) == before


def test_saved_settlement_pair_keeps_the_intermediate_recheck(database, make_case, monkeypatch):
    from app.services import trial_pair_decision

    cid = make_case("SYN prior settlement")
    database.x("insert into resolved_events(case_id,event_id,evidence_json) values (?,?,?)",
               [cid, "SYN-old", json.dumps({"policy": trial_pair_decision.POLICY})])
    calls = []

    def withdraw(case_id, batch_id, *, defer_projection=False):
        calls.append((case_id, batch_id, defer_projection))

    monkeypatch.setattr(imports, "_withdraw_batch", withdraw)
    with database.transaction():
        upgrade_reread._withdraw_originals(cid, [11, 12])
    assert calls == [(cid, 11, False), (cid, 12, False)]


@pytest.mark.parametrize("fail_final", [False, True])
def test_serial_replacement_projects_final_events_inside_transaction(
        client, database, make_case, monkeypatch, fail_final):
    from app import event_resolution, evidence_resolution

    cid = make_case("SYN atomic final projection")
    load(client, cid, HEADER + ROWS, mark_accounts=[])
    load(client, cid, HEADER + ROWS.replace("000101", "000505"), "SYN-second1.csv", mark_accounts=[])
    before = facts(database, cid)
    old_count = counted(client, cid)
    upgrade(monkeypatch)
    monkeypatch.setattr(upgrade_reread, "serial_write", lambda *a, **kw: True)
    rebuild, resolve = event_resolution.rebuild, evidence_resolution.rebuild
    projections, identities = [], []

    def remember(case_id):
        assert case_id == cid
        count = database.q_raw("select count(*) n from batches where case_id=?", [cid])[0]["n"]
        summary = resolve(case_id)
        identities.append((count, summary))
        return summary

    def project(case_id, **kwargs):
        if kwargs.get("ledgers_read"):
            # The comparison of books in the background, started by an earlier import, is no part of the upgrade.
            return rebuild(case_id, **kwargs)
        projections.append((case_id, kwargs, database.q_raw(
            "select count(*) n from batches where case_id=?", [cid])[0]["n"]))
        result = rebuild(case_id, **kwargs)
        if fail_final:
            raise RuntimeError("SYN final projection rejected")
        return result

    monkeypatch.setattr(evidence_resolution, "rebuild", remember)
    monkeypatch.setattr(event_resolution, "rebuild", project)
    upgrade_reread.run_pending()
    assert projections == [(cid, {"force_full": True}, 2)]
    # The transient empty case has neither a reader nor a receipt.
    # Each replacement must still resolve the state of its own batch.
    assert [n for n, _ in identities] == [1, 2]
    if fail_final:
        assert status(client, cid)["state"] == "failed"
        assert facts(database, cid) == before
        assert counted(client, cid) == old_count
        return
    assert status(client, cid)["state"] == "current"
    assert counted(client, cid) == (6, "300.00")
    sessions = json.loads(upgrade_reread._row(cid)["summary_json"])["sessions"]
    for session, (_, expected) in zip(sessions, identities, strict=True):
        receipt = database.q_raw("select result_json from import_sessions where import_id=?", [session])[0]
        assert json.loads(receipt["result_json"])["resolution"] == expected
    monkeypatch.setattr(event_resolution, "rebuild", rebuild)
    revert_current(client, cid).raise_for_status()
    assert facts(database, cid) == before


def test_serial_replacement_keeps_unreplaced_reciprocal_bank_evidence(
        client, database, make_case, monkeypatch):
    from app import bank_posting_pairs, evidence_resolution
    from test_native31_projection import numeric_bank_entries, scoped_pair

    cid = make_case("SYN retained reciprocal postings")
    load(client, cid, scoped_pair(numeric_bank_entries()), "SYN-role.zip", mark_accounts=[])
    left_for_review(database, cid, "SYN-role.zip")
    load(client, cid, HEADER + ROWS, mark_accounts=[])
    load(client, cid, HEADER + ROWS.replace("000101", "000505"), "SYN-second1.csv", mark_accounts=[])
    old = facts(database, cid)
    assert counted(client, cid) == (7, "299.41")
    pair, = bank_posting_pairs.source_role_pairs(cid)
    assert pair["own_accounts"] == {"SYN-A", "SYN-B"}
    proof, = database.q_raw("select evidence_json from resolved_events where case_id=?", [cid])
    assert {s["difference"] for s in json.loads(proof["evidence_json"])["sides"]} == {"-37.41", "37.41"}

    upgrade(monkeypatch)
    monkeypatch.setattr(upgrade_reread, "serial_write", lambda *a, **kw: True)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    with database._lock:
        database._con.close()
        database._con = None
    assert counted(client, cid) == (9, "339.41")
    assert bank_posting_pairs.source_role_pairs(cid) == [pair]
    assert database.q_raw("select evidence_json from resolved_events where case_id=?", [cid]) == [proof]
    sessions = json.loads(upgrade_reread._row(cid)["summary_json"])["sessions"]
    assert len(sessions) == 2
    receipt, = database.q_raw("select result_json from import_sessions where import_id=?", [sessions[-1]])
    assert json.loads(receipt["result_json"])["resolution"] == evidence_resolution.summary(cid)
    revert_current(client, cid).raise_for_status()
    assert counted(client, cid) == (7, "299.41")
    assert facts(database, cid) == old
    assert database.q_raw("select evidence_json from resolved_events where case_id=?", [cid]) == [proof]


def test_failed_serial_append_creates_no_mapping_in_the_retained_revision(
        client, database, make_case, monkeypatch):
    from app import event_resolution

    cid = make_case("SYN retained snapshot")
    load(client, cid, HEADER + ROWS, mark_accounts=[])
    missing = []
    for i in (1, 2):
        token = load(client, cid, LATER.replace("000505", f"00060{i}"), f"SYN-later-{i}.csv", mark_accounts=[])
        original = imports._path(token, ".csv")
        away = original.with_name(original.name + ".moved")
        original.rename(away)
        missing.append((original, away))
    upgrade(monkeypatch)
    monkeypatch.setattr(upgrade_reread, "serial_write", lambda *a, **kw: True)
    assert start(monkeypatch)["reread"] == 1
    revision = upgrade_reread._row(cid)
    folder = Path(revision["snapshot_dir"])
    mappings = set(folder.glob("mapping-*.parquet"))
    assert folder / revision["mapping_file"] in mappings
    for original, away in missing:
        away.rename(original)
    before = facts(database, cid)
    rebuild = event_resolution.rebuild
    reached = []

    def fail_on_last(case_id, **kwargs):
        if database.q_raw("select count(*) n from batches where case_id=?", [case_id])[0]["n"] == 3:
            reached.append(case_id)
            raise RuntimeError("SYN failed appended projection")
        return rebuild(case_id, **kwargs)

    monkeypatch.setattr(event_resolution, "rebuild", fail_on_last)
    start(monkeypatch)
    assert reached == [cid]
    assert facts(database, cid) == before
    assert set(folder.glob("mapping-*.parquet")) == mappings
    assert upgrade_reread._row(cid)["mapping_file"] == revision["mapping_file"]


def test_a_source_read_alike_takes_its_identity_cells_in_place(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic case read alike")
    load(client, cid, HEADER + "2026-03-01 10:00:00,000101,000202,100.00,收,CNY\n")
    records = "select record_no,source_row,disposition,reason_code,details_json from import_records where case_id=?"
    before = database.q(records, [cid])
    # A case imported before the identity cells existed has none.
    database.x("delete from import_identity_cells where case_id=?", [cid])
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert status(client, cid)["state"] == "none"
    # Records stand as they were; the source now has its cells, as a fresh import has.
    assert database.q(records, [cid]) == before
    cells = database.q("select record_no,side,key_from from import_identity_cells where case_id=? order by record_no,side", [cid])
    assert cells and all(row["record_no"] == 1 for row in cells)


@pytest.mark.parametrize("folder", ["O'Brien", "数据目录"])
def test_identity_cells_survive_a_data_folder_with_a_quote_or_chinese(client, database, make_case, monkeypatch,
                                                                     tmp_path, folder):
    root = tmp_path / folder / "revisions"
    monkeypatch.setattr(upgrade_reread, "revision_root", lambda: root)
    cid = make_case("Synthetic case in an unusual folder")
    load(client, cid, HEADER + "2026-03-01 10:00:00,000101,000202,100.00,收,CNY\n")
    database.x("delete from import_identity_cells where case_id=?", [cid])
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    assert database.q("select count(*) n from import_identity_cells where case_id=?", [cid])[0]["n"] > 0
    # Nothing of the identity cells is left on disk.
    assert not list(root.rglob("identity-cells-*.parquet"))


def test_a_reread_and_its_revert_tell_the_2_plus_1_queue_after_they_committed(client, old_case, monkeypatch):
    from app import db
    from app.services.decisions import queue as decision_queue

    told = []

    class Queue:
        def source_changed(self, case_id):
            told.append((int(case_id), getattr(db._transaction_state, "depth", 0)))

        def feed(self, case_id):
            pass

    queue = Queue()
    decision_queue._queues.add(queue)
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert status(client, old_case)["state"] == "current"
    # The imports the re-read runs inside its own transaction tell nothing; the committed re-read tells once.
    assert told == [(old_case, 0)]
    confirmation = {"expected_revision": status(client, old_case)["revert_revision"]}
    assert client.post(f"/api/v1/cases/{old_case}/reread/revert", json=confirmation).status_code == 200
    assert told == [(old_case, 0), (old_case, 0)]
    # A revert that is refused tells nothing.
    assert client.post(f"/api/v1/cases/{old_case}/reread/revert", json=confirmation).status_code == 409
    assert len(told) == 2
    decision_queue._queues.discard(queue)
