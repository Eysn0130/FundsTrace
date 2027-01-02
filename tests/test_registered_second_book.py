"""Registered observations must independently prove the preview's counter-account."""
import json

import pytest

from app import table_question_scope
from app.services import import_column_decision, imports
from app.services.cases import ServiceError
from app.services.decisions import import_assessed, import_queue, second_book
from test_automatic_table_import import preview
from test_confirmed_totals import read, shown
from test_cross_source_support import withdraw
from test_import_party_second_book import HEAD, OWN, account, payments, table
from test_ownership_scope_207 import cold, receipt, sheet_bytes
from test_signed_amount_direction import _import


ROWS = payments(2, 1, 1)
CLEAR = "单位：元"
OPEN = "单位：元 各数另行放大"
PROOF = [(("table.csv", 1, "C4"), {"rows": 4, "parties": 3, "silent": 0})]


def _support(note=CLEAR, rows=ROWS):
    return (note + "," * 9 + "\n" + HEAD.format("对方账号", "") + "".join(
        f"{stamp},{account(party)},合成{party},{OWN},合成甲,进,{amount},CNY,{number},转账\n"
        for stamp, party, amount, number in rows)).encode()


def _proof(case, view):
    questions, _ = import_queue.plan(case, view["import_id"], view)
    return [(key, scope["second_book"]) for _, key, _, scope, _ in questions if "second_book" in scope]


def test_registered_scale_is_not_proof(client, database, make_case):
    for note in (CLEAR, OPEN):
        case = int(make_case("Synthetic supporting book " + note))
        base = f"/api/v1/cases/{case}"
        raw = _support(note)
        _, job = _import(client, case, "support.csv", raw)
        source = job["result"]["source_id"]
        cold(database, case)
        assert receipt(client, case, source, raw)["ok"] == 4
        stats = read(client, base + "/stats")
        journal = read(client, base + f"/imports/{source}/review", member_path="table.csv")["items"]
        payments_in_book = [r for r in journal if r["flow_id"]]
        assert [r["source_row"] for r in payments_in_book] == [3, 4, 5, 6]
        for record, (stamp, party, amount, number) in zip(payments_in_book, ROWS, strict=True):
            entry = json.loads(record["details"]["source_ledger_evidence"])
            saved = entry["row"]
            assert (saved["trade_no"], saved["trade_time"], saved["amount"], saved["currency"]) == (
                number, stamp, amount, "CNY")
            assert (entry["direction"], saved["payer_account"], saved["payee_account"], saved["self_account"]) == (
                "in", OWN, account(party), account(party))
        marked = [r["source_row"] for r in journal if "table_question_scale" in r["details"]]
        assert marked == ([3, 4, 5, 6] if note == OPEN else [])
        assert stats["flows"] == 4 and stats["certainty"]["open"]["cnt"] == (4 if note == OPEN else 0)
        assert stats["certainty"]["open" if note == OPEN else "confirmed"] == {
            "cnt": 4, "amount_totals": [{"currency": "CNY", "amount": "406.00", "count": 4}]}
        view = preview(client, case, table(ROWS), filename="query.csv")
        assert view["table_summary"]["accepted"] == 4
        assert _proof(case, view) == ([] if note == OPEN else PROOF)
        if note == CLEAR:
            # The opposite placement of the same doubt must still withhold the preview's postings.
            query = (OPEN + "," * 9 + "\n").encode() + table(ROWS)
            uncertain = preview(client, case, query, filename="uncertain.csv")
            assert uncertain["table_summary"]["accepted"] == 4 and not _proof(case, uncertain)
            # Every instant in a printed minute must fit. An identical wall
            # clock bearing an offset is on a different time basis.
            for stamp, expected in (("08:05:13", PROOF), ("08:05:12", []), ("08:09", []), ("08:07:13+00:00", [])):
                shifted = table(ROWS).replace(b"08:07:13", stamp.encode(), 1)
                assert _proof(case, preview(client, case, shifted, filename="clock.csv")) == expected


def _region(case, view):
    questions, _ = import_queue.plan(case, view["import_id"], view)
    [scope] = [scope for _, key, _, scope, _ in questions if key == PROOF[0][0] and "second_book" in scope]
    return import_queue._whole_region(case, view["import_id"], scope)


def _write_check(database, case, region, *, supported):
    # Only the proof boundary of the real write transaction, without staging a decision or calling a judge.
    check = import_assessed.check(case, region, "counter_account", 4, None)
    assert check.supported is supported
    entry = {"column": 4, "decision": {"proof": {"claim": import_assessed.CLAIM, "path": "counter_account__second_book"}}}
    if supported:
        with database.import_transaction():
            import_column_decision.check_party(case, [(entry, region)])
    else:
        with pytest.raises(ServiceError) as error, database.import_transaction():
            import_column_decision.check_party(case, [(entry, region)])
        assert (error.value.status, error.value.code) == (409, "preview_history_changed")


def test_only_a_distinct_settled_original_can_prove_the_same_payments(client, database, make_case):
    case = int(make_case())
    base = f"/api/v1/cases/{case}"
    _, pending = _import(client, case, "pending.csv", _support(OPEN))
    view = preview(client, case, table(ROWS), filename="query.csv")
    assert not _proof(case, view)
    clear = _support(CLEAR, reversed(ROWS))
    _, separate = _import(client, case, "separate.csv", clear)
    source = separate["result"]["source_id"]
    cold(database, case)
    assert receipt(client, case, source, clear)["rows_dup"] == 4
    assert shown(read(client, base + "/stats")["certainty"]) == (4, "406.00", 0, "0.00")
    assert _proof(case, view) == PROOF
    region = _region(case, view)
    found = second_book.partners(case, region)
    # The preamble occupies journal ordinal 1. Physical rows 6..3 of the
    # independent print correspond to journal records 5..2, in reverse order.
    assert {i: (p.source, p.record, p.account) for i, p in found.items()} == {
        i: (source, 5 - i, account(party)) for i, (_, party, _, _) in enumerate(ROWS)}
    _write_check(database, case, region, supported=True)
    assert withdraw(client, case, separate["result"]) == 200
    cold(database, case)
    assert shown(read(client, base + "/stats")["certainty"]) == (0, "0.00", 4, "406.00")
    assert not _proof(case, view)
    _write_check(database, case, region, supported=False)
    assert withdraw(client, case, pending["result"]) == 200
    cold(database, case)
    assert read(client, base + "/stats")["flows"] == 0
    assert not _proof(case, view)


def test_source_change_revokes_the_old_grant_and_only_fresh_checks_can_recover(client, database, make_case):
    case, other = int(make_case()), int(make_case("Other synthetic case"))
    raw = _support()
    _, job = _import(client, case, "support.csv", raw)
    source = job["result"]["source_id"]
    view = preview(client, case, table(ROWS), filename="query.csv")
    region = _region(case, view)
    session = import_queue._session_state(case, source)
    revision = import_queue._stored_revision(session)
    assert revision and import_queue._live(case, source, revision)
    assert client.get(f"/api/v1/cases/{other}/sources/{source}/file").status_code == 404
    assert not _proof(other, preview(client, other, table(ROWS), filename="other.csv"))
    _write_check(database, other, region, supported=False)
    path = imports._path(source, ".csv")
    saved = path.with_suffix(".saved")
    assert path.read_bytes() == raw and not saved.exists()
    path.rename(saved)
    try:
        changed = raw.replace(b"100.00", b"100.01", 1)
        assert raw != changed and len(raw) == len(changed)
        path.write_bytes(changed)
        assert not _proof(case, view)
        assert not import_queue._live(case, source, revision)
        _write_check(database, case, region, supported=False)
        path.unlink()
        assert not _proof(case, view)
        _write_check(database, case, region, supported=False)
    finally:
        saved.replace(path)
    cold(database, case)
    assert receipt(client, case, source, raw)["ok"] == 4
    assert not import_queue._live(case, source, revision)
    assert _proof(case, view) == PROOF
    _write_check(database, case, region, supported=True)
    assert shown(read(client, f"/api/v1/cases/{case}/stats")["certainty"]) == (4, "406.00", 0, "0.00")


def test_provisional_fifth_payment_cannot_disappear_as_an_objection(client, database, make_case):
    case = int(make_case())
    five = payments(2, 1, 1, 1)
    _import(client, case, "four.csv", _support())
    # The fifth number belongs to a different account. Four rows alone
    # would qualify this column if the fifth objection vanished.
    query = table(five)
    view = preview(client, case, query, filename="five.csv")
    assert _proof(case, view) == PROOF
    region = _region(case, view)
    stamp, _, amount, serial = five[4]
    _, fifth = _import(client, case, "fifth.csv", _support(OPEN, [(stamp, 9, amount, serial)]))
    cold(database, case)
    assert shown(read(client, f"/api/v1/cases/{case}/stats")["certainty"]) == (4, "406.00", 1, "104.00")
    assert not _proof(case, view)
    _write_check(database, case, region, supported=False)
    # A second candidate for that serial cannot make the objection
    # disappear by knocking both rows out of the unique matches.
    _import(client, case, "other.csv", _support(CLEAR, five[4:]))
    cold(database, case)
    assert read(client, f"/api/v1/cases/{case}/stats")["flows"] == 6
    assert not _proof(case, view)
    assert withdraw(client, case, fifth["result"]) == 200
    cold(database, case)
    assert _proof(case, view) == [(("table.csv", 1, "C4"), {"rows": 5, "parties": 4, "silent": 0})]
    _write_check(database, case, region, supported=True)


def test_one_unresolved_dependency_or_changed_observation_cannot_prove_the_column(client, database, make_case):
    case = int(make_case())
    _, job = _import(client, case, "control.csv", _support())
    source = job["result"]["source_id"]
    view = preview(client, case, table(ROWS), filename="query.csv")
    region = _region(case, view)
    # Alter a single synthetic journal entry, keeping its original file
    # intact. An unreadable question still withholds evidence.
    condition = " where case_id=? and source_id=? and record_no=3 and member_path='table.csv' and source_row=4"
    [original] = database.q_raw("select details_json from import_records" + condition, [case, source])
    text = original["details_json"]
    notes = json.loads(text)
    ledger = json.loads(notes["source_ledger_evidence"])

    def refuses(changes):
        updated = json.dumps({**notes, **changes}, ensure_ascii=False)
        database.x("update import_records set details_json=?" + condition, [updated, case, source])
        try:
            assert not import_assessed.check(case, region, "counter_account", 4, None).supported, changes.keys()
        finally:
            database.x("update import_records set details_json=?" + condition, [text, case, source])

    for key in (*sorted(table_question_scope.DETAILS), "amount_sign_question", "direction_asked_by", "currency_question"):
        refuses({key: "unresolved"})
    for field, value in (("amount", "101.01"), ("currency", "USD"), ("self_account", account(9)),
                         ("trade_no", "SYNB2026000178"), ("trade_time", "2026-03-01 09:07:14")):
        modified = {**ledger, "row": {**ledger["row"], field: value}}
        refuses({"source_ledger_evidence": json.dumps(modified)})
    refuses({"source_ledger_evidence": json.dumps({**ledger, "direction": "out"})})
    refuses({"source_ledger_evidence": None})
    refuses({"flow_sha256": "0" * 64})
    refuses({"source_time_evidence": "[]"})
    # Valid clock JSON from a different physical cell still cannot prove this payment.
    clock = json.loads(notes["source_time_evidence"])
    [value] = clock["values"]
    for changed in ({"column_index": 2}, {"raw": ROWS[0][0], "wall_clock": ROWS[0][0]}):
        refuses({"source_time_evidence": json.dumps({**clock, "values": [{**value, **changed}]})})
    refuses({"table_structure_basis": "{"})
    for field in ("trade_no", "currency", "self_account", "trade_time"):
        refuses({"table_structure_basis": json.dumps({"duplicate_support": {"not_adopted": [field]}})})
    assert _proof(case, view) == PROOF


def test_the_same_physical_rows_in_two_members_keep_their_own_scope(client, database, make_case):
    case = int(make_case("Separate worksheets"))
    later = [(stamp.replace("03-01", "03-02"), party, amount, number + "A") for stamp, party, amount, number in ROWS]

    def lines(note, rows):
        return [line.split(",") for line in _support(note, rows).decode().splitlines()]

    # A sheet name that happens to be a marker is ordinary data.
    raw = sheet_bytes([("待核", lines(OPEN, later)), ("table_question_scale", lines(CLEAR, ROWS))])
    _, job = _import(client, case, "members.xlsx", raw)
    source = job["result"]["source_id"]
    cold(database, case)
    assert receipt(client, case, source, raw)["ok"] == 8
    assert shown(read(client, f"/api/v1/cases/{case}/stats")["certainty"]) == (4, "406.00", 4, "406.00")
    clear = preview(client, case, table(ROWS), filename="clear.csv")
    assert _proof(case, clear) == PROOF
    partners = second_book.partners(case, _region(case, clear))
    journal = read(client, f"/api/v1/cases/{case}/imports/{source}/review", member_path="worksheets/0002")["items"]
    assert [(p.source, p.record) for _, p in sorted(partners.items())] == [
        (source, int(row["record_no"])) for row in journal if row["flow_id"]]
    assert not _proof(case, preview(client, case, table(later), filename="pending.csv"))
