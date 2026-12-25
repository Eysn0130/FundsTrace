"""Synthetic public lifecycle of the independently versioned table cancellation rule."""
import datetime as dt

import pytest

from app import table_archive, table_import
from app.services import import_posting_overlap, imports
from test_archive_profile_upgrade import frozen_preview, report, source, transaction
from test_automatic_table_import import preview
from test_feedback_import_api import complete

pytestmark = pytest.mark.usefixtures("records_read_alone")


def paired_source():
    return source([
        transaction("SYN-WITNESS", "SYN-WITNESS", "1.00", **{"交易余额": "100.00", "商户名称": "Synthetic merchant"}),
        transaction("SYN-PAIR", "SYN-PAIR", "10.00", **{"交易时间": "2026-01-01 10:01:00", "交易余额": "90.00", "商户名称": "Synthetic merchant"}),
        transaction("SYN-PAIR", "SYN-PAIR", "-10.00", **{"交易时间": "2026-01-01 10:02:00", "交易余额": "100.00", "摘要说明": "冲正", "商户名称": "Synthetic merchant"}),
    ])


def import_version(client, cid, content, monkeypatch, profile):
    view = frozen_preview(client, cid, content, monkeypatch, profile)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    return view, job


def count(database, table, cid):
    return database.q_raw(f"select count(*) n from {table} where case_id=?", [cid])[0]["n"]


def coverage(client, cid):
    return client.get(f"/api/v1/cases/{cid}/stats").json()["import_coverage"]


def assert_second_interpretation_pending(record, basis=import_posting_overlap.BASIS):
    """One physical row is one payment: its other interpretation is kept, never added."""
    assert (record["disposition"], record["reason_code"], record["flow_id"]) == ("unresolved", "conflicting_field", None)
    assert record["details"]["counterparty_basis"] == basis
    assert record["details"]["financial_effect"] == "undetermined"


def manual_preview(client, cid, payload, field):
    view = preview(client, cid, payload)
    mapping = {**view["mapping"], "summary": field}
    response = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/preview",
                           json={"mode": view["mode"], "mapping": mapping})
    assert response.status_code == 200, response.text
    return response.json()


def test_v2_upgrade_keeps_facts_and_receipt_but_excludes_effective_original(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic table cancellation upgrade")
    _, content = paired_source()
    old, old_job = import_version(client, cid, content, monkeypatch, table_archive.REFERENCE_PROFILE)
    before = database.q_raw("select * from flows where case_id=? order by id", [cid])
    assert len(before) == 2 and count(database, "effective_flows", cid) == 2
    view = preview(client, cid, content, "synthetic.zip")
    assert view["table_summary"]["cancelled"] == 2
    assert view["table_summary"]["effective_added"] is None
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    assert (job["result"]["ok"], job["result"]["rows_dup"]) == (0, 1)
    assert job["result"]["table_summary"]["effective_added"] == 0
    assert job["result"]["table_summary"]["excluded_flows"] == 1
    assert database.q_raw("select * from flows where case_id=? order by id limit ?", [cid, len(before)]) == before
    assert count(database, "flows", cid) == 3
    assert count(database, "effective_flows", cid) == 1
    assert client.get(f"/api/v1/cases/{cid}/imports/{old['import_id']}").json()["result"] == old_job["result"]
    assert [r["disposition"] for r in report(client, cid, view)["items"]] == ["duplicate", "cancelled", "cancelled"]
    assert coverage(client, cid)["cancelled_records"] == 2
    assert coverage(client, cid)["financial_interpretation_complete"]


def test_fresh_pair_repeat_and_old_reimport_never_add_effective_money(client, database, make_case, monkeypatch):
    cid, other = make_case("Synthetic fresh table pair"), make_case("Synthetic table other case")
    _, content = paired_source()
    first = complete(client, cid, preview(client, cid, content, "synthetic.zip"))
    assert first["stage"] == "done"
    assert first["result"]["ok"] == first["result"]["table_summary"]["effective_added"] == 1
    assert count(database, "flows", cid) == 3 and count(database, "effective_flows", cid) == 1
    _, old = import_version(client, cid, content, monkeypatch, table_archive.REFERENCE_PROFILE)
    assert old["result"]["ok"] == 1 and old["result"]["table_summary"]["effective_added"] == 0
    assert old["result"]["table_summary"]["excluded_flows"] == 2
    assert count(database, "flows", cid) == 4 and count(database, "effective_flows", cid) == 1
    repeated = complete(client, cid, preview(client, cid, content, "repeat.zip"))
    assert repeated["result"]["ok"] == repeated["result"]["table_summary"]["effective_added"] == 0
    assert count(database, "flows", cid) == 4 and count(database, "effective_flows", cid) == 1
    import_version(client, other, content, monkeypatch, table_archive.REFERENCE_PROFILE)
    assert count(database, "effective_flows", other) == 2
    assert client.get(f"/api/v1/cases/{other}/imports/{first['import_id']}").status_code == 404


def test_repeat_ignores_cancellation_proofs_from_another_member(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic unrelated cancellation proofs")
    _, paired = paired_source()
    first = complete(client, cid, preview(client, cid, paired, "first.zip"))
    assert first["result"]["table_summary"]["cancelled"] == 2
    _, other = source([transaction("SYN-OTHER", "SYN-OTHER", "12.00")])
    assert complete(client, cid, preview(client, cid, other, "other.zip"))["result"]["ok"] == 1
    bind = imports._bind_stored_cancellation_history
    scans = []

    def observe(case_id, plan, rows, *args):
        scans.append(0)
        def measured():
            for row in rows:
                scans[-1] += 1
                yield row
        return bind(case_id, plan, measured(), *args)

    monkeypatch.setattr(imports, "_bind_stored_cancellation_history", observe)
    repeated = complete(client, cid, preview(client, cid, other, "repeat.zip"))
    assert repeated["stage"] == "done"
    assert (repeated["result"]["ok"], repeated["result"]["rows_dup"]) == (0, 1)
    assert count(database, "effective_flows", cid) == 2
    assert scans == [0, 0]


def test_repeat_reads_only_the_three_proof_positions_in_a_shared_member(client, database, make_case, monkeypatch):
    from test_table_cancellations import round_trip, source as archive, transaction as posting

    cid = make_case("Synthetic cancellation lookup")
    rows = round_trip() + [posting(**{"交易账号": f"SYN-OTHER-{i}", "交易流水号": f"SYN-ID-{i}"})
                           for i in range(20)]
    _, content = archive(rows)
    first = complete(client, cid, preview(client, cid, content, "first.zip"))
    assert first["stage"] == "done"
    assert first["result"]["table_summary"]["cancelled"] == 2
    observed = []
    read = imports._cancellation_history_batches

    def observe(case_id, positions, excluded, fields):
        # An empty first page cannot terminate the search. Neither the
        # digest nor the row number alone identifies a physical occurrence.
        digest = next(iter(positions))[0]
        unrelated = [(digest, 10000 + i) for i in range(4095)] + [("0" * 64, 5)]
        for batch in read(case_id, [*unrelated, *positions], excluded, fields):
            observed.extend(row[9] for row in batch)
            yield batch

    monkeypatch.setattr(imports, "_cancellation_history_batches", observe)
    view = preview(client, cid, content, "again.zip")
    assert sorted(observed) == [2, 3, 4]
    observed.clear()
    job = complete(client, cid, view)
    assert job["stage"] == "done"
    assert sorted(observed) == [2, 3, 4]
    assert job["result"]["ok"] == 0
    assert count(database, "effective_flows", cid) == 21


def test_conflicting_historical_manual_facts_revoke_pair_and_remain_a_gap(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic historical table mapping conflict")
    payload, content = paired_source()
    manual = manual_preview(client, cid, payload, "商户名称")
    assert complete(client, cid, manual)["stage"] == "done"
    before = database.q_raw("select * from flows where case_id=? order by id", [cid])
    effective = count(database, "effective_flows", cid)
    view = frozen_preview(client, cid, content, monkeypatch, table_archive.CANCELLATION_PROFILE)
    # The witness is the registered physical row read with another summary.
    # The frozen v3 writer added it as a second 1.00 payment; it now stays
    # pending beside the registered flow.
    assert view["table_summary"]["cancelled"] == 0 and view["table_summary"]["unresolved"] == 3
    assert view["table_summary"]["reason_counts"]["cancellation_historical_conflict"] == 2
    assert view["table_summary"]["reason_counts"]["conflicting_field"] == 1
    assert complete(client, cid, view)["stage"] == "done"
    assert database.q_raw("select * from flows where case_id=? order by id", [cid]) == before
    assert count(database, "effective_flows", cid) == effective
    assert_second_interpretation_pending(report(client, cid, view)["items"][0])
    assert not coverage(client, cid)["financial_interpretation_complete"]
    import_version(client, cid, content, monkeypatch, table_archive.REFERENCE_PROFILE)
    assert database.q_raw("select * from flows where case_id=? order by id", [cid]) == before
    assert coverage(client, cid)["unresolved_records"] >= 2


@pytest.mark.parametrize("profile,expected_gaps,expected_flows", [
    ("funds-trace-table-v5", 2, 2),
    ("funds-trace-table-v6", 3, 2),
    ("funds-trace-table-v7", 3, 2),
])
def test_manual_conflict_after_v3_is_disclosed_without_hiding_competing_facts(
        client, database, make_case, monkeypatch, profile, expected_gaps, expected_flows):
    cid = make_case("Synthetic later table mapping conflict")
    payload, content = paired_source()
    import_version(client, cid, content, monkeypatch, table_archive.CANCELLATION_PROFILE)
    with monkeypatch.context() as frozen:
        frozen.setattr(imports, "TABLE_PROFILE", profile)
        manual = manual_preview(client, cid, payload, "商户名称")
    assert complete(client, cid, manual)["stage"] == "done"
    # v6 retains the original witness by its own version rule instead of
    # adding a second interpretation of that payment. v5 used to add it as a
    # third flow; the posting guard now keeps it pending as well.
    assert_second_interpretation_pending(report(client, cid, manual)["items"][0], (
        import_posting_overlap.BASIS if profile == "funds-trace-table-v5" else table_import.HISTORY_CONFLICT_BASIS))
    assert count(database, "flows", cid) == expected_flows
    assert count(database, "effective_flows", cid) == count(database, "flows", cid)
    current = coverage(client, cid)
    assert current["unresolved_records"] == expected_gaps and not current["financial_interpretation_complete"]
    repeated = frozen_preview(client, cid, content, monkeypatch, table_archive.CANCELLATION_PROFILE)
    assert repeated["table_summary"]["cancelled"] == 0
    assert complete(client, cid, repeated)["stage"] == "done"
    assert coverage(client, cid)["unresolved_records"] == expected_gaps


@pytest.mark.parametrize("reading", ["former", "current"])
@pytest.mark.parametrize("legacy_without_journal", [False, True])
def test_a_shared_flow_a_pair_took_back_is_effective_only_without_a_journal(client, database, make_case, monkeypatch,
                                                                              legacy_without_journal, reading):
    """former: a case imported the complete 32-column table alone before the
    amount-sign reading, which counted its 10.00 original as an ordinary flow
    (old cases are not replayed); the same payment alone is a second
    occurrence of that flow.

    current: the table alone now reads its SYN-PAIR rows as the ZIP does
    (review H1, 甲: format, not carrier): a pair, neither counted, so only
    the 1.00 witness is a flow.

    The payment alone prints the very posting the pair took back, with its
    number and balance 90.00: kept as a record, it counts nowhere
    (case_reversals). A source of before the journal has no row to compare,
    so its own flow stays effective."""
    cid = make_case("Synthetic shared flow occurrence")
    payload, content = paired_source()
    with monkeypatch.context() as former:
        if reading == "former":
            former.setattr(imports, "AMOUNT_SIGN_READING", False)
        assert complete(client, cid, preview(client, cid, payload))["stage"] == "done"
    # former: witness, original and the 冲正 row's no-money observation.
    assert count(database, "flows", cid) == (3 if reading == "former" else 1)
    other_payload, _ = source([transaction("SYN-PAIR", "SYN-PAIR", "10.00", **{
        "交易时间": "2026-01-01 10:01:00", "交易余额": "90.00", "商户名称": "Synthetic merchant"})])
    duplicate = complete(client, cid, preview(client, cid, other_payload))
    added = (1, 0) if reading == "former" else (0, 1)
    assert (duplicate["result"]["rows_dup"], duplicate["result"]["ok"]) == added
    if legacy_without_journal:
        legacy_source = duplicate["result"]["source_id"]
        database.x("delete from import_records where case_id=? and source_id=?", [cid, legacy_source])
        database.x("delete from import_members where case_id=? and source_id=?", [cid, legacy_source])
        database.x("update import_sources set row_kind='csv_record',parser_version='funds-trace-table-v4' where source_id=?",
                   [legacy_source])
    assert count(database, "flows", cid) == (3 if reading == "former" else 2)
    job = complete(client, cid, preview(client, cid, content, "synthetic.zip"))
    assert job["stage"] == "done" and job["result"]["table_summary"]["cancelled"] == 2
    assert job["result"]["table_summary"]["excluded_flows"] == (0 if reading == "former" else 2)
    assert sorted(str(row["amount"]) for row in database.q_raw(
        "select amount from effective_flows where case_id=?", [cid])) == (
            ["1.00", "10.00"] if legacy_without_journal and reading == "current" else ["1.00"])


@pytest.mark.parametrize("pair_first", [True, False])
def test_a_payment_another_file_took_back_counts_nowhere_in_either_order(client, database, make_case, pair_first):
    """The ZIP cancels the 10.00 payment; another file prints the payment alone, with its number and balance."""
    cid = make_case("Synthetic cancelled payment printed again")
    _, content = paired_source()
    alone, _ = source([transaction("SYN-PAIR", "SYN-PAIR", "10.00", **{
        "交易时间": "2026-01-01 10:01:00", "交易余额": "90.00", "商户名称": "Synthetic merchant"})])
    files = [(content, "synthetic.zip"), (alone, "alone.csv")]
    jobs = {name: complete(client, cid, preview(client, cid, blob, name))
            for blob, name in (files if pair_first else files[::-1])}
    counted = lambda: sorted(str(row["amount"]) for row in database.q_raw(
        "select amount from effective_flows where case_id=?", [cid]))
    assert counted() == ["1.00"]
    # Without the ZIP nothing says that it was taken back.
    receipt = jobs["synthetic.zip"]["result"]
    client.delete(f"/api/v1/cases/{cid}/sources/{receipt['source_id']}/operation",
                  params={"expected_batch_id": receipt["batch_id"]}).raise_for_status()
    assert counted() == ["10.00"]


def test_commit_rechecks_historical_facts_added_after_preview(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic table commit binding")
    payload, content = paired_source()
    view = frozen_preview(client, cid, content, monkeypatch, table_archive.CANCELLATION_PROFILE)
    assert view["table_summary"]["cancelled"] == 2
    assert complete(client, cid, manual_preview(client, cid, payload, "商户名称"))["stage"] == "done"
    before = database.q_raw("select * from flows where case_id=? order by id", [cid])
    result = complete(client, cid, view)
    assert result["stage"] == "done" and result["result"]["table_summary"]["cancelled"] == 0
    # Besides the revoked pair, the witness is now the registered physical
    # row under another summary: pending, not a second 1.00 payment.
    assert result["result"]["table_summary"]["unresolved"] == 3
    assert result["result"]["table_summary"]["reason_counts"]["cancellation_historical_conflict"] == 2
    assert result["result"]["table_summary"]["reason_counts"]["conflicting_field"] == 1
    assert_second_interpretation_pending(report(client, cid, view)["items"][0])
    assert database.q_raw("select * from flows where case_id=? order by id", [cid]) == before


def test_historical_flow_linked_to_negative_leg_revokes_the_pair(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic historical negative occurrence")
    payload, content = paired_source()
    # The older interpretation is a case imported before the amount-sign
    # reading: the table alone then counted its 10.00 original as a flow.
    # (Read today, the table alone pairs SYN-PAIR as the ZIP does, review H1
    # 甲, so no flow exists to link to the negative leg.)
    with monkeypatch.context() as former:
        former.setattr(imports, "AMOUNT_SIGN_READING", False)
        ordinary = preview(client, cid, payload)
        assert complete(client, cid, ordinary)["stage"] == "done"
    records = report(client, cid, ordinary)["items"]
    # Represent an older mapped interpretation that persisted positive money
    # for the physical negative occurrence. Its actual flow must remain intact.
    database.x("update import_records set source_row=?,record_key=? where source_id=? and record_no=2",
               [records[2]["source_row"], records[2]["record_key"], ordinary["import_id"]])
    before = database.q_raw("select * from flows where case_id=? order by id", [cid])
    view = preview(client, cid, content, "synthetic.zip")
    assert view["table_summary"]["cancelled"] == 0
    assert view["table_summary"]["reason_counts"]["cancellation_historical_conflict"] == 2
    assert complete(client, cid, view)["stage"] == "done"
    assert database.q_raw("select * from flows where case_id=? order by id", [cid]) == before
    # The stored flows stay; the original now read says 冲正 of the payment it names and the balance is back, so neither counts.
    assert [str(row["amount"]) for row in database.q_raw("select amount from effective_flows where case_id=?", [cid])] == ["1.00"]


def test_empty_own_name_hash_matches_the_frozen_actual_fact(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic unnamed owner pair")
    _, content = source([
        transaction("SYN-WITNESS", "SYN-WITNESS", "1.00", **{"交易余额": "100.00", "交易户名": ""}),
        transaction("SYN-PAIR", "SYN-PAIR", "10.00", **{"交易时间": "2026-01-01 10:01:00", "交易余额": "90.00", "交易户名": ""}),
        transaction("SYN-PAIR", "SYN-PAIR", "-10.00", **{"交易时间": "2026-01-01 10:02:00", "交易余额": "100.00", "摘要说明": "冲正", "交易户名": ""}),
    ])
    import_version(client, cid, content, monkeypatch, table_archive.REFERENCE_PROFILE)
    view = preview(client, cid, content, "synthetic.zip")
    assert view["table_summary"]["cancelled"] == 2
    assert complete(client, cid, view)["stage"] == "done"
    assert count(database, "flows", cid) == 3 and count(database, "effective_flows", cid) == 1


def test_journal_failure_rolls_back_exclusion_and_cancelled_original_is_retained(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic table cancellation rollback")
    _, content = paired_source()
    import_version(client, cid, content, monkeypatch, table_archive.REFERENCE_PROFILE)
    tables = ("flows", "batches", "import_sources", "flow_sources", "import_members", "import_records")
    before = {table: count(database, table, cid) for table in tables}
    view = preview(client, cid, content, "synthetic.zip")
    write = database.insert_dataframe

    def failure(table, frame, columns):
        result = write(table, frame, columns)
        if table == "import_records":
            raise RuntimeError("Synthetic failure after table cancellation journal")
        return result

    with monkeypatch.context() as failed:
        failed.setattr(database, "insert_dataframe", failure)
        assert complete(client, cid, view)["stage"] == "error"
    assert before == {table: count(database, table, cid) for table in tables}
    assert count(database, "effective_flows", cid) == 2
    assert complete(client, cid, view)["stage"] == "done"
    database.x("update import_sessions set expires_at=? where case_id=?", [dt.datetime(2020, 1, 1), cid])
    cleaned = client.post(f"/api/v1/cases/{cid}/imports/cleanup", json={"dry_run": False})
    assert cleaned.status_code == 200 and cleaned.json()["protected"] == 2 and cleaned.json()["deleted"] == 0
    assert client.get(f"/api/v1/cases/{cid}/sources/{view['import_id']}/file").content == content


def test_restart_redoes_an_interrupted_table_cancellation_write_once(client, database, make_case, monkeypatch):
    # Maintainer decision P6: the interrupted commit is redone once from its
    # retained original and books exactly what an uninterrupted import books.
    _, content = paired_source()
    reference = make_case("Synthetic table cancellation uninterrupted")
    expected = complete(client, reference, preview(client, reference, content, "synthetic.zip"))
    cid = make_case("Synthetic table cancellation restart")
    view = preview(client, cid, content, "synthetic.zip")
    original = imports._run
    with monkeypatch.context() as interrupted:
        interrupted.setattr(imports, "_run", lambda *_: None)
        response = client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit",
                               json={"mode": view["mode"], "mapping": view["mapping"]})
        assert response.status_code == 200
    assert count(database, "flows", cid) == 0
    database.x("update import_sessions set owner_token='synthetic-dead-owner' where import_id=?", [view["import_id"]])
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 1}
    assert original is imports._run
    deadline = dt.datetime.now() + dt.timedelta(seconds=20)
    while (job := client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}").json())["stage"] not in ("done", "error"):
        assert dt.datetime.now() < deadline, job
    assert job["stage"] == "done" and job["resumed_after_restart"] is True
    assert job["result"]["ok"] == expected["result"]["ok"]
    for table in ("flows", "import_records"):
        assert count(database, table, cid) == count(database, table, reference)
    assert imports.recover_interrupted() == {"recovered": 0, "resumed": 0}
    assert count(database, "flows", cid) == count(database, "flows", reference)
