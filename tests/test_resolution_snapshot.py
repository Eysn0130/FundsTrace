"""A resolution revision identifies the stored projection; no copy of it is kept."""
import json
import weakref

import pytest

from app import evidence_resolution as e
from test_folder_evidence import accepted, account, complete, preview, table, transaction
from test_import_chunk_transactions import snapshot

COLUMNS = {"resolution_entities": ("entity_id", "kind", "account_number", "display_account", "bank", "details_json"),
           "resolved_endpoints": e._ENDPOINT_COLUMNS}


def test_a_revision_keeps_its_summary_and_no_copy_of_the_case(client, database, make_case):
    cid = make_case("Synthetic stored revision")
    accepted(client, cid, [("tx.csv", table("transaction", [transaction()]))])
    [stored] = database.q_raw("select revision,summary_json,decisions_json from resolution_revisions where case_id=?", [cid])
    summary = json.loads(stored["summary_json"])
    assert summary.pop("revision") == stored["revision"] == e._stored_revision(cid, summary)
    assert summary["entities"] == 2 and stored["decisions_json"] == ""
    assert not list(database.DATA_DIR.glob("fundstrace-resolution-*"))


def test_a_revision_ignores_the_order_of_writing_and_sees_every_field(client, database, make_case):
    cid = make_case("Synthetic revision fields")
    accepted(client, cid, [("tx.csv", table("transaction", [
        transaction(**{"交易流水号": f"SYN-{index}", "交易对手账卡号": f"SYN-B{index}"}) for index in range(3)]))])
    summary = {"synthetic": True}
    before = e._stored_revision(cid, summary)
    assert e._stored_revision(cid, {"synthetic": False}) != before
    for name, columns in COLUMNS.items():
        rows = database.q_raw(f"select * from {name} where case_id=? order by all desc", [cid])
        written = list(rows[0])

        def write(changed):
            database.x(f"delete from {name} where case_id=?", [cid])
            database.executemany(f"insert into {name}({','.join(written)}) values ({','.join('?' for _ in written)})",
                                 [list(row.values()) for row in changed])

        write(rows)
        assert e._stored_revision(cid, summary) == before
        write(rows[1:])
        assert e._stored_revision(cid, summary) != before
        # The entity columns repeat what its details state, so only the key and the details are folded.
        for column in ("entity_id", "details_json") if name == "resolution_entities" else columns:
            write([{**rows[0], column: 10**15 if column == "flow_id" else rows[0][column] + "x"}, *rows[1:]])
            assert e._stored_revision(cid, summary) != before, column
        # Values that trade places between two rows are another projection.
        column = "details_json" if name == "resolution_entities" else "entity_id"
        other = next(row for row in rows if row[column] != rows[0][column])
        write([{**row, column: other[column] if row is rows[0] else rows[0][column] if row is other else row[column]} for row in rows])
        assert e._stored_revision(cid, summary) != before
        write(rows)
        assert e._stored_revision(cid, summary) == before


@pytest.mark.parametrize("statement", ["insert into resolution_revisions", "insert into resolution_state"])
def test_a_failed_revision_preserves_the_previous_case(client, database, make_case, monkeypatch, statement):
    cid = make_case("Synthetic revision rollback")
    accepted(client, cid, [("old.csv", table("transaction", [transaction(**{"交易流水号": "SYN-OLD"})]))])
    before = snapshot(database, cid)
    view = preview(client, cid, [("new.csv", table("transaction", [transaction(**{"交易流水号": "SYN-NEW"})]))])
    execute = database.x

    def failing(sql, params=None):
        if sql.startswith(statement):
            database.con().execute("select * from synthetic_missing_relation")
        return execute(sql, params)

    with monkeypatch.context() as patch:
        patch.setattr(database, "x", failing)
        result = complete(client, cid, view)
    assert result["stage"] == "error" and result["result"] is None, result
    assert snapshot(database, cid) == before


def test_the_same_projection_has_the_same_revision_after_a_withdrawal(client, database, make_case):
    cid = make_case("Synthetic repeated revision")
    members = [("tx.csv", table("transaction", [transaction()]))]
    accepted(client, cid, members)
    before = database.q_raw("select * from resolution_revisions where case_id=?", [cid])
    _, repeated = accepted(client, cid, members)
    assert repeated["ok"] == 0
    assert database.q_raw("select * from resolution_revisions where case_id=?", [cid]) == before
    _, declared = accepted(client, cid, [("accounts.csv", table("account", [account(number="SYN-OTHER")]))])
    assert database.q_raw("select count(*) n from resolution_revisions where case_id=?", [cid]) == [{"n": 2}]
    assert client.delete(f"/api/batches/{declared['batch_id']}", params={"case_id": cid}).status_code == 200
    assert database.q_raw("select revision from resolution_state where case_id=?", [cid]) == [{"revision": before[0]["revision"]}]


def test_projection_write_releases_previous_endpoint_batches(client, database, make_case, monkeypatch):
    class Endpoint(dict):
        pass
    compute, insert = e._compute, database.insert_dataframe
    references, written, retained_counts = [], 0, []

    def observed_compute(*args, **kwargs):
        entities, endpoints, conflicts, unresolved = compute(*args, **kwargs)
        if kwargs.get("collect_endpoints", True):
            endpoints = [Endpoint(item) for item in endpoints]
            references.extend(weakref.ref(item) for item in endpoints)
        return entities, endpoints, conflicts, unresolved

    def bounded_insert(table_name, frame, columns):
        nonlocal written
        if table_name == "resolved_endpoints":
            retained_counts.append(sum(reference() is not None for reference in references[:written]))
            assert retained_counts[-1] == 0, "Already persisted endpoint dictionaries remain live"
            written += len(frame)
        return insert(table_name, frame, columns)

    monkeypatch.setattr(e, "WRITE_CHUNK", 2)
    monkeypatch.setattr(e, "_compute", observed_compute)
    monkeypatch.setattr(database, "insert_dataframe", bounded_insert)
    cid = make_case("Synthetic consumed endpoint projection")
    result = complete(client, cid, preview(client, cid, [("tx.csv", table("transaction", [
        transaction(**{"交易流水号": f"SYN-CONSUMED-{index}"}) for index in range(5)]))]))
    assert retained_counts and not any(retained_counts), f"Persisted endpoint dictionaries still alive: {retained_counts}"
    assert result["stage"] == "done", result.get("error")
    assert written == 15 and len(references) == 15
    assert all(reference() is None for reference in references)
    assert database.q_raw("select count(*) n from resolved_endpoints where case_id=?", [cid]) == [{"n": 15}]
