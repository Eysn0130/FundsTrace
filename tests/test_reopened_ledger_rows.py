"""An import's original reversal decision and the current ledger answer are different facts."""
from datetime import datetime
from decimal import Decimal
import json

import pytest

from app import account_identity, reversal_support
from app.services import case_database as snapshots, case_database_review as review
from app.services.decisions import investigate
from test_canvas_payment_scope import turn
from test_canvas_query import binding, desktop  # noqa: F401
from test_case_database_drill import _lines, _tools
from test_cross_source_support import cold_reopen, funds
from test_mirror_pending_groups import export_import
from test_original_table import _bind, _review
from test_reversal_active_support import observations, projection, upload
from test_reversal_rivals_across_files import receipt
from test_shared_reversal_support import ledger, remove


def _cold(database, case):
    assert account_identity.wait_idle(30)
    snapshots.release()
    with database._lock:
        connection = database.con()
        cold_reopen(database)
        assert database._con is None
        assert database.con() is not connection
    return snapshots.snapshot(case)


def _check(client, database, case, rows, names, *, restored=False):
    # The existing source API independently checks every member, digest, availability
    # and direction, including two sources of the same observation.
    ids = observations(client, database, case, rows, names, restored=restored)
    snap = _cold(database, case)
    expected = {(name, index): key for name in names for index, key in enumerate(name, 1)}
    assert snap.rows["source_records"] == len(expected)
    assert snap.rows["ledger_rows"] == len(ids) == 3
    assert snapshots.query(snap, "select count(distinct flow_no),count(distinct fact_key) from ledger_rows").rows == ((3, 3),)
    actual = snapshots.query(snap, """select flow_no,trade_no,"time",payer_account,payee_account,way,amount,currency,
        source_id,record_no,sheet,src_row from ledger_rows order by "time" """).rows
    sources = {r["source_id"]: r["filename"][:-4] for r in database.q_raw(
        "select source_id,filename from import_sources where case_id=?", [case])}
    for key, line in zip("SPR", actual, strict=True):
        clock, own, peer = rows[key][:3]
        assert line[:8] == (int(ids[key]), rows[key][8], datetime.fromisoformat(clock),
                            *((peer, own, "入") if key == "R" else (own, peer, "出")), Decimal("7.19"), "CNY")
        source, number, member, physical = line[8:]
        assert (member, physical, expected[sources[source], number]) == ("table.csv", number + 1, key)
    positions = snapshots.query(snap, """select source_id,record_no,sheet,src_row,flow_no,disposition,reason_code,
        source_time,time_precision
        from source_records order by source_id,record_no""").rows
    for source, number, member, physical, flow, status, reason, clock, precision in positions:
        name = sources[source]
        key = expected.pop((name, number))
        assert (member, physical, str(flow)) == ("table.csv", number + 1, ids[key])
        assert (clock, precision) == ((None, None) if restored else (datetime.fromisoformat(rows[key][0]), "second"))
        assert (status, reason) == (("non_transaction", "reversal_pair") if "R" in name else ("imported", "transaction_valid"))
    assert not expected
    return snap, ids


def _read(tools, name, **args):
    text, evidence = tools["case_db_" + name].run(args)
    assert not evidence["cited"] and not evidence["numbers"].get("refused"), text
    return text


def _review_rows(snap, rows, ids, names, granted):
    tools = _tools(dict(case_id=snap.case_id, analysis_revision=snap.revision, record_ids=[ids[k] for k in granted]))
    assert "source_records" in _read(tools, "schema")
    group, = _lines(_read(tools, "summary", sql="select flow_no from ledger_rows", by="currency"))
    handle, currency, count, gross, transactions, total, supports, *_ = group.split(" | ")
    assert (currency, count, gross, transactions, total, supports) == (
        "CNY", "3", "21.57", "3", "21.57", str(sum(map(len, names))))
    details = _read(tools, "drill", handle=handle)
    columns = details.splitlines()[0].split(" | ")
    seen = set()
    for line in _lines(details):
        fields = dict(zip(columns, line.split(" | "), strict=True))
        key, = [k for k in ids if ids[k] == fields["flow_no"]]
        seen.add((fields["source_id"], fields["record_no"]))
        if key not in granted:
            assert fields["handle"] == "仅定位"
            continue
        original = json.loads(_read(tools, "drill", handle=fields["handle"]))
        assert (original["flow_no"], original["source_id"], original["record_no"], original["物理行"]) == (
            ids[key], fields["source_id"], fields["record_no"], int(fields["src_row"]))
        cells = original["列号、原表头、原值"]
        assert [1, "交易时间", rows[key][0]] in cells and [5, "交易金额", "7.19"] in cells and [8, "币种", "CNY"] in cells
        assert "账号" not in str(cells)
    assert len(seen) == int(supports)
    return tools, handle


def _published(client, desktop, snap, ids, rows):
    for mark, order, key, line in (("最早", "时间从早到晚", "S", 2), ("最晚", "时间从晚到早", "R", 3)):
        owner = binding(client, {"case_id": snap.case_id, "analysis_revision": snap.revision})
        with turn(desktop, owner, 1, f"{mark}的一笔是哪笔？") as call:
            raw = call("case_db_summary", dict(order=order, limit=1, original=True))
            assert "ftrow:" not in raw
            text = call("case_db_answer", {"text": "[[R1]]"})
        assert f"**{mark}的一笔**：{rows[key][0]}" in text
        assert f"[SR.csv 第 {line} 行](ftrow:{ids[key]})" in text
        assert "交易金额 = 7.19" in text and "共 3 笔" in text and "21.57" in text
        opened = _review(client, *_bind(client, snap.case_id, ids[key]))
        table = opened["table"]
        assert (opened["filename"], opened["source_row"]) == ("SR.csv", line)
        assert table["rows"][table["anchor"] - table["offset"]]["values"] == rows[key]


@pytest.mark.parametrize("first,second", [("SR", "P"), ("P", "SR")])
def test_reopened_rows_through_publication_restore_and_withdrawal(client, database, make_case, desktop, first, second):
    case, rows = make_case(), ledger()
    first_doc = upload(client, case, rows, first)
    if first == "SR":
        assert funds(client, case) == (0, [])
        assert _cold(database, case).rows["ledger_rows"] == 0
    frozen = receipt(client, case, first_doc["source_id"]) if first == "SR" else None
    docs = {first: first_doc, second: upload(client, case, rows, second)}
    frozen = frozen or receipt(client, case, docs["SR"]["source_id"])
    try:
        snap, ids = _check(client, database, case, rows, docs)
        _review_rows(snap, rows, ids, docs, "SPR")
        _published(client, desktop, snap, ids, rows)
        _, restored = export_import(client, case)
        restored_snap, remapped = _check(client, database, restored, rows, docs, restored=True)
        restored_tools = _tools(dict(case_id=restored, analysis_revision=restored_snap.revision, record_ids=[remapped["S"]]))
        summary = _read(restored_tools, "summary", sql=f"select flow_no from ledger_rows where flow_no={remapped['S']}", by="currency")
        detail = _read(restored_tools, "drill", handle=_lines(summary)[0].split()[0])
        denied, evidence = restored_tools[review.DRILL_TOOL].run({"handle": _lines(detail)[0].split()[0]})
        assert evidence["numbers"]["refused"] and not evidence["cited"] and "列号、原表头、原值" not in denied
        snap = snapshots.snapshot(case)
        tools, handle = _review_rows(snap, rows, ids, docs, "S")
        remove(client, case, docs["P"])
        with pytest.raises(investigate.ReviewToolFailure, match="stale"):
            tools[review.DRILL_TOOL].run({"handle": handle})
        assert funds(client, case) == (0, [])
        closed = _cold(database, case)
        assert closed.rows["ledger_rows"] == 0 and closed.rows["source_records"] == 2
        links = projection(database, case)
        assert len(links) == 2 and all(r["paired"] for r in links)
        assert upload(client, case, rows, "P")["batch_id"] != docs["P"]["batch_id"]
        again, new = _check(client, database, case, rows, docs)
        assert all(new[k] == ids[k] for k in "SR")
        assert again.revision != snap.revision
        assert receipt(client, case, docs["SR"]["source_id"]) == frozen
    finally:
        snapshots.release()


def test_one_credit_two_positions(client, database, make_case):
    case, rows = make_case(), ledger()
    names = ["SR", "PR"]
    for name in names:
        upload(client, case, rows, name)
    try:
        snap, ids = _check(client, database, case, rows, names)
        _review_rows(snap, rows, ids, names, "SPR")
        credit = [x for x in projection(database, case) if str(x["flow_id"]) == ids["R"]]
        assert len(credit) == 2 and {x["disposition"] for x in credit} == {"imported", "duplicate"}
    finally:
        snapshots.release(case)


def test_unproved_pair_has_no_effect_or_readback(client, database, make_case, monkeypatch):
    case, rows = make_case(), ledger()
    with monkeypatch.context() as limited:
        limited.setattr(reversal_support, "reserve", lambda *_: None)
        doc = upload(client, case, rows, "SR")
    frozen = receipt(client, case, doc["source_id"])
    upload(client, case, rows, "P")
    try:
        snap = _cold(database, case)
        assert funds(client, case) == (1, [{"currency": "CNY", "amount": "7.19"}])
        assert snapshots.query(snap, "select trade_no from ledger_rows").rows == ((rows["P"][8],),)
        assert snapshots.query(snap, """select src_row,flow_no from source_records
            where disposition='non_transaction' and reason_code='reversal_pair' order by src_row""").rows == (
            (2, None), (3, None))
        assert receipt(client, case, doc["source_id"]) == frozen
        assert not database.q_raw("select 1 from reversal_readbacks where case_id=?", [case])
    finally:
        snapshots.release(case)


def test_a_link_alone_cannot_repair_an_incomplete_registration(client, database, make_case):
    case, rows = make_case(), ledger()
    source = upload(client, case, rows, "SR")["source_id"]
    upload(client, case, rows, "P")
    other = make_case("Synthetic unrelated case")
    snap = _cold(database, case)
    assert snap.rows["ledger_rows"] == 3
    snapshots.release(case)
    [saved] = database.q_raw("select details_json from import_records where source_id=? and record_no=1", [source])
    details = json.loads(saved["details_json"])
    # Corrupt one coordinate at a time in this synthetic database, keeping the
    # posting present. Never reuse a cached snapshot to test a damaged link.
    for table, column, where, bad in (
        ("import_source_operations", "active", "", False),
        ("import_members", "role", "", "attachment"),
        ("flow_sources", "disposition", "and source_row=1", "review"),
        ("flow_sources", "case_id", "and source_row=1", other),
        ("import_records", "source_row", "and record_no=1", 3),
        ("import_records", "member_path", "and record_no=1", "other.csv"),
        ("import_records", "record_key", "and record_no=1", "0" * 64),
        ("import_records", "details_json", "and record_no=1", json.dumps({**details, "source_time_evidence_limited": "1"})),
        ("import_records", "details_json", "and record_no=1", json.dumps({**details, "reversal_support": None})),
        ("case_reversals", "partner_record", "and record_no=1", 1),
        ("case_reversals", "record_no", "and record_no<>2", 99),
        ("case_reversals", "role", "and record_no=1", "unproved_return"),
        ("case_reversals", "flow_id", "and record_no=1", -1),
    ):
        clause = f"where source_id=? {where}"
        [old] = database.q_raw(f"select {column} from {table} {clause}", [source])
        sql = f"update {table} set {column}=? {clause}"
        database.x(sql, [bad, source])
        try:
            with pytest.raises(snapshots.SnapshotError) as error:
                snapshots.build(case)
            assert error.value.code == "ledger_incomplete", (table, column)
        finally:
            database.x(sql, [old[column], source])
    rebuilt = snapshots.build(case)
    try:
        assert rebuilt.rows["ledger_rows"] == 3
    finally:
        rebuilt.close()


def test_only_the_return_is_in_question_when_the_other_book_confirms_the_payment(client, database, make_case):
    from test_two_ended_reversal_167 import _originals, _upload, _csv

    case = make_case()
    paid, back = _originals()
    received = dict(paid, 本方账号="SYN-B", 交易流水号="SYN-CREDIT-4", 本笔交易后账面余额="210.01")
    _upload(client, case, [("pair.csv", _csv([paid, back]))])
    _upload(client, case, [("received.csv", _csv([received]))])
    try:
        snap = _cold(database, case)
        # The original two ledgers still have independent balances, despite
        # counting the confirmed transfer only once.
        payment, returned, receipt_row = snapshots.query(snap, """select sheet,src_row,way,trade_no,amount,balance,fact_key
            from ledger_rows order by sheet,src_row""").rows
        for item, member, line, way, row in (
            (payment, "pair.csv", 2, "出", paid),
            (returned, "pair.csv", 3, "入", back),
            (receipt_row, "received.csv", 2, "入", received),
        ):
            assert item[:-1] == (member, line, way, row["交易流水号"], Decimal("10.01"), Decimal(row["本笔交易后账面余额"]))
        assert payment[-1] == receipt_row[-1] != returned[-1]
        assert payment[-1] is not None and returned[-1] is not None
    finally:
        snapshots.release(case)
