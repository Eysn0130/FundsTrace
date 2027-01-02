"""A second-book clock belongs to one physical transaction cell. Synthetic originals only."""
from contextlib import contextmanager
from hashlib import sha256
import json

import pytest

from app import table_import, table_time_formats
from app.services.decisions import second_book
from test_ownership_scope_207 import cold, receipt, sheet_bytes
from test_second_book_intervals import (DAY, PROOF, ROWS, _at, _book, _check, _proof, _query, _remove, _support,
                                        _write_check)
from test_signed_amount_direction import _import


@contextmanager
def _changed_record(database, case, source, ordinal, change):
    """Vary only a synthetic journal. Restore the exact record even when the assertion fails."""
    where = " where case_id=? and source_id=? and record_no=?"
    params = [case, source, ordinal]
    fields = "member_path,source_row,record_key,details_json"
    [old] = database.q_raw("select " + fields + " from import_records" + where, params)
    updated = old.copy()
    notes = json.loads(old["details_json"])
    clock = json.loads(notes["source_time_evidence"])
    change(updated, notes, clock)
    notes["source_time_evidence"] = json.dumps(clock)
    assert table_time_formats.validate_source_time_evidence(notes["source_time_evidence"])
    updated["details_json"] = json.dumps(notes)
    sql = "update import_records set member_path=?,source_row=?,record_key=?,details_json=?" + where
    database.x(sql, [*updated.values(), *params])
    try:
        yield
    finally:
        database.x(sql, [*old.values(), *params])


def _refused(database, case, query):
    view, region = query
    assert second_book.partners(case, region) is None
    assert not _proof(case, view)
    _write_check(database, case, region, supported=False)


@pytest.mark.parametrize("reverse", [False, True])
def test_a_rival_minute_cannot_borrow_seconds_from_a_summary_or_another_row(client, database, make_case, reverse):
    case = int(make_case())
    # Both the summary on R3 and the next transaction on R4 really print :00.
    # Only R3's own time is a minute. Reverse both columns and arrival order.
    lines = [line.split(",") for line in _support(rows=[
        _at(0, "08:05", 4), _at(1, "08:05:00", 5)]).decode().splitlines()]
    exact = DAY + "08:05:00"
    lines[2][-1] = lines[3][-1] = exact
    if reverse:
        for row in lines[1:]:
            row[0], row[-1] = row[-1], row[0]
    time, summary = (10, 1) if reverse else (1, 10)
    raw = "".join(",".join(line) + "\n" for line in lines).encode()
    if reverse:
        rival = _book(client, database, case, "rival", raw)
    book = _book(client, database, case, "four", _support())
    query = _query(client, case, ROWS)
    if not reverse:
        _check(database, case, query, book)
        rival = _book(client, database, case, "rival", raw)
    assert rival["rows"][3]["record_no"] == 2 and rival["rows"][4]["flow_id"]
    _check(database, case, query, book, (0,))
    edge = _query(client, case, [_at(0, "08:07:59.999999"), *ROWS[1:]])
    _check(database, case, edge, book, (0,))
    _check(database, case, _query(client, case, [_at(0, "08:08:00"), *ROWS[1:]]), book)

    for row, column, label in ((3, summary, "交易时间"), (3, summary, "摘要"),
                               (4, time, "交易时间"), (4, summary, "摘要")):
        def borrow(record, notes, clock):
            [cell] = clock["values"]
            assert (record["source_row"], cell["column_index"], cell["raw"]) == (3, time, DAY + "08:05")
            cell.update(column_index=column, column=label, raw=exact, wall_clock=exact)
            # Even a consistent replacement key and printed row cannot move ordinal 2.
            notes["source_row"] = str(row)
            record.update(source_row=row, record_key=table_import.record_key("table.csv", sha256(raw).hexdigest(), row))

        with _changed_record(database, case, rival["source_id"], 2, borrow):
            _refused(database, case, query)

    _check(database, case, query, book, (0,))
    _remove(client, database, case, rival)
    _check(database, case, query, book)
    lines[2][time - 1], lines[2][summary - 1] = exact, DAY + "08:05"
    precise = _book(client, database, case, "exact", "".join(",".join(line) + "\n" for line in lines).encode())
    _check(database, case, query, book)
    for stamp, missing in (("08:07:00", (0,)), ("08:07:00.000001", ())):
        _check(database, case, _query(client, case, [_at(0, stamp), *ROWS[1:]]), book, missing)
    _remove(client, database, case, precise)
    again = _book(client, database, case, "again", raw)
    assert again["source_id"] != rival["source_id"]
    _check(database, case, query, book, (0,))


def test_only_the_original_transaction_role_can_prove_a_minute_at_the_lower_cut(client, database, make_case):
    case = int(make_case())
    raw = _support(rows=[_at(0, "08:05"), *ROWS[1:]]).decode().replace("摘要", "记账时间")
    raw = raw.replace(",转账\n", "," + DAY + "08:05:00\n", 1).replace(",转账\n", ",\n")
    book = _book(client, database, case, "independent", raw.encode())
    # A single partner must fit through 08:05:59.999999. One microsecond changes the answer.
    fits = _query(client, case, [_at(0, "08:03:59.999999"), *ROWS[1:]])
    outside = _query(client, case, [_at(0, "08:03:59.999998"), *ROWS[1:]])
    _check(database, case, fits, book)
    _check(database, case, outside, book, (0,))

    def promote(record, notes, clock):
        main, posting = sorted(clock["values"], key=lambda cell: cell["column_index"])
        assert main["role"] == "transaction" and posting["role"] == "posting"
        posting["role"] = "transaction"

    def wrong_header(record, notes, clock):
        ledger = json.loads(notes["source_ledger_evidence"])
        assert ledger["header_scope"] == 2
        notes["source_ledger_evidence"] = json.dumps({**ledger, "header_scope": 1})

    with _changed_record(database, case, book["source_id"], 2, promote):
        _refused(database, case, outside)
    with _changed_record(database, case, book["source_id"], 2, wrong_header):
        _refused(database, case, fits)
    _check(database, case, fits, book)
    _check(database, case, outside, book, (0,))


def test_matching_clock_in_another_member_does_not_move_the_booked_record(client, database, make_case):
    case = int(make_case())
    # The other sheet has the exact same clock at the same coordinate.
    # The queried sheet changes the clock column at the second header.
    other = [line.split(",") for line in _support(rows=[(ROWS[0][0], 8, "77.00", "SYN-OTHER-8")]).decode().splitlines()]
    lines = [line.split(",") for line in _support().decode().splitlines()]
    lines.insert(4, lines[1].copy())
    for row in lines[4:]:
        row[0], row[-1] = row[-1], row[0]
    raw = sheet_bytes([("另表", other), ("主表", lines)])
    _, job = _import(client, case, "regions.xlsx", raw)
    source = job["result"]["source_id"]
    cold(database, case)
    summary = receipt(client, case, source, raw)["table_summary"]
    assert summary["accepted"] == 5
    assert summary["documents"][1]["header_rows"] == [2, 5]
    first, second = summary["members"]
    query = _query(client, case, ROWS)
    view, region = query
    assert _proof(case, view) == PROOF
    assert [p.record for p in second_book.partners(case, region).values()] == [4, 5, 7, 8]
    _write_check(database, case, region, supported=True)

    def move(record, notes, clock):
        assert record["member_path"] == second["member_path"] and record["source_row"] == 3
        assert clock["values"][0]["raw"] == other[2][0]
        record.update(member_path=first["member_path"],
                      record_key=table_import.record_key(first["member_path"], first["sha256"], 3))
        notes["sheet"] = "另表"

    with _changed_record(database, case, source, 4, move):
        _refused(database, case, query)
    assert _proof(case, view) == PROOF
    _write_check(database, case, region, supported=True)


def test_split_date_and_clock_keep_their_own_precision(client, database, make_case):
    case = int(make_case())
    raw = _support(rows=[_at(0, "08:05"), _at(1, "09:05:00"), *ROWS[2:]]).decode()
    raw = raw.replace("交易时间", "交易日期,交易时间").replace(DAY, "2026-03-01,").replace("单位：元", "单位：元,")
    book = _book(client, database, case, "split", raw.encode())
    outside = [_at(0, "08:03:59.999998"), _at(1, "09:03:59.999998"), *ROWS[2:]]
    _check(database, case, _query(client, case, outside), book, (0,))
    _check(database, case, _query(client, case, [_at(0, "08:03:59.999999"), *outside[1:]]), book)
