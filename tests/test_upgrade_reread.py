"""After an upgrade, retained originals are re-read with the new reading (maintainer decision P5).

A synthetic upgrade stands in for a real one: interpretation generation 1
reads a negative amount with its stated direction as the absolute amount, a
row the current reading leaves unresolved. Rows are compared by original-row
identity (original digest, member, physical row). The previous revision stays
inspectable and one click restores it exactly, unless the case was written
since. Synthetic statements only.
"""
import pytest

from app import table_import
from app.services import imports, upgrade_reread
from test_api_v1 import poll

HEADER = "交易时间,本方账号,对方账号,交易金额,收付标志,币种\n"
ROWS = ("2026-03-01 10:00:00,000101,000202,100.00,收,CNY\n"
        "2026-03-01 11:00:00,000101,000303,-20.00,支,CNY\n"
        "2026-03-01 12:00:00,000101,000404,30.00,支,CNY\n")
BLOCKED = "升级后这个案件又有新的导入或认定，不能一键退回"


def load(client, cid, text, name="statement.csv"):
    base = f"/api/v1/cases/{cid}"
    ready = client.post(base + "/imports/preview", files={"file": (name, text.encode())}).raise_for_status().json()
    submission = {"mode": ready["mode"], "mapping": ready["mapping"]}
    if ready.get("layout_review"):
        submission["ready_revision"] = ready["layout_review"]["revision"]
    client.post(base + f"/imports/{ready['import_id']}/commit", json=submission).raise_for_status()
    job = poll(client, cid, ready["import_id"])
    assert job["stage"] == "done", job
    return ready["import_id"]


def upgrade(monkeypatch, generation=1):
    real = table_import._amount_field

    def read_negative_as_absolute(row, candidates, name, issues):
        value = real(row, candidates, name, issues)
        return -value if name == "amount" and value is not None and value < 0 else value

    monkeypatch.setattr(table_import, "_amount_field", read_negative_as_absolute)
    monkeypatch.setattr(upgrade_reread, "REREAD_GENERATION", generation)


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


def status(client, cid):
    response = client.get(f"/api/v1/cases/{cid}/reread")
    assert response.status_code == 200, response.text
    return response.json()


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


def test_an_upgrade_rereads_the_case_and_the_previous_revision_is_inspectable_and_restorable(
        client, database, old_case, monkeypatch):
    cid = old_case
    before = facts(database, cid)
    assert status(client, cid)["state"] == "none"
    upgrade(monkeypatch)
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    # The current revision counts the negative row under the new reading.
    assert counted(client, cid) == (3, "150.00")
    after = facts(database, cid)
    kept = {row["id"] for row in before["flows"]} & {row["id"] for row in after["flows"]}
    assert len(kept) == 2  # the unchanged rows keep their flows, references and marks
    assert {row["flow_id"] for row in after["tracked"]} >= kept and after["mains"] == before["mains"]
    current = status(client, cid)
    assert current["state"] == "current" and current["revert_available"] is True
    summary = current["summary"]
    assert (summary["added"], summary["removed"], summary["changed"], summary["total"]) == (1, 0, 0, 1)
    assert summary["by_currency"] == [{"currency": "CNY", "added": 1, "removed": 0, "changed": 0,
                                        "added_amount": "20.00", "removed_amount": "0.00"}]
    [row] = summary["rows"]
    assert (row["member_path"], row["source_row"], row["change"], row["before"]) == ("table.csv", 3, "added", None)
    assert row["after"] == {"amount": "20.00", "currency": "CNY", "payer_account": "000101", "payee_account": "000303"}
    assert current["message"].startswith("本次升级改了 1 笔")
    # The re-read wrote its own receipt; the old one is untouched.
    sessions = imports.list_sessions(str(cid))["items"]
    assert [item["upgrade_reread"] for item in sessions].count(True) == 1

    reverted = client.post(f"/api/v1/cases/{cid}/reread/revert")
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
    load(client, cid, HEADER + "2026-03-02 09:00:00,000101,000505,7.00,支,CNY\n", "later.csv")
    current = status(client, cid)
    assert current["revert_available"] is False and current["revert_blocked"] == BLOCKED
    written = facts(database, cid)
    refused = client.post(f"/api/v1/cases/{cid}/reread/revert")
    assert refused.status_code == 409
    assert refused.json()["error"] == {"code": "reread_revert_blocked", "message": BLOCKED}
    assert facts(database, cid) == written


def test_a_reread_that_changes_nothing_leaves_no_revision(client, database, make_case, monkeypatch):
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
    assert status(client, other)["state"] == "pending"


def test_rereads_and_reverts_stay_within_their_case(client, database, make_case, old_case, monkeypatch):
    cid = old_case
    other = make_case("Synthetic untouched case")
    load(client, other, HEADER + "2026-03-01 10:00:00,000101,000202,100.00,收,CNY\n")
    untouched = facts(database, other)
    upgrade(monkeypatch)
    upgrade_reread.run_pending()
    assert facts(database, other) == untouched
    assert client.post(f"/api/v1/cases/{other}/reread/revert").status_code == 409
    assert status(client, cid)["state"] == "current"
    assert client.post("/api/v1/cases/999999/reread/revert").status_code == 404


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
    upgrade(monkeypatch, generation=2)
    assert upgrade_reread.run_pending()["reread"] == 1  # only the original case has retained originals
    assert status(client, copy)["state"] == "none"


def test_the_background_start_does_not_block_and_completes(client, old_case, monkeypatch):
    cid = old_case
    upgrade(monkeypatch)
    upgrade_reread.start_background()
    upgrade_reread.wait_idle()
    assert status(client, cid)["state"] == "current"


def test_nothing_runs_while_the_generation_is_zero(client, database, old_case):
    before = facts(database, old_case)
    assert upgrade_reread.REREAD_GENERATION == 0
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert facts(database, old_case) == before
