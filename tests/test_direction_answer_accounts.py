"""Bulk balance votes count actual own accounts within a single physical table and currency."""
import json
from decimal import Decimal

import pytest

from app import source_ledger, table_amount_sign as sign, table_import
from app.services import import_answers
from test_confirmed_totals import read
from test_cross_source_support import withdraw
from test_mirror_pending_groups import export_import
from test_ownership_scope_207 import cold, receipt, sheet_bytes
from test_row_direction_answer import finished, settle, source, waited
from test_signed_amount_direction import _import
from test_table_structure_reading import lines


HEAD = ["账号", "交易时间", "摘要", "金额", "余额", "收支标志", "币种"]
OWN, OTHER = "6222020200012345678", "6222000000000034"
STEPS = [("货款", "-500.10", "8499.90"), ("转账", "120.40", "8620.30"),
         ("货款", "-300.35", "8319.95"), ("转账", "45.00", "8364.95")]
FOUR = [(3, OWN, "CNY"), (4, OTHER, "CNY"), (5, OWN, "USD"), (6, OTHER, "USD")]


def _table(books, reverse=False):
    rows = [[own, f"2026-{month:02d}-{day:02d} 10:00:00", memo, money, balance, "", unit]
            for day, (memo, money, balance) in enumerate(STEPS, 1) for month, own, unit in books]
    return lines(HEAD, *(rows[::-1] if reverse else rows))


def _review(client, case, src, member="table.csv"):
    items = read(client, f"/api/v1/cases/{case}/imports/{src}/review", member_path=member)["items"]
    assert len({i["source_row"] for i in items}) == len(items)
    return {item["source_row"]: item for item in items}


def _say(client, case, src, row, value, count=2, member="table.csv"):
    return client.post(f"/api/v1/cases/{case}/imports/{src}/answers", json={"accounts": count, "answers": [
        {"member_path": member, "source_row": row, "field": "direction", "value": value}]})


def _check(client, database, case, raw, *, reversed_units=(), answered=(), separate=False, package=False):
    """Independent signed cells and physical coordinates, including every dependent and each opener."""
    cold(database, case)
    src = source(database, case)
    records = _review(client, case, src)
    rows = [line.split(",") for line in raw.decode().splitlines()[1:]]
    size = len(rows) // 4
    booked = database.q_raw("""select r.source_row,f.self_account,f.currency,f.payer_account,f.payee_account,
            f.amount,f.balance,f.trade_time from import_records r join flow_sources l
            on l.case_id=r.case_id and l.source_id=r.source_id and l.source_row=r.record_no
            join flows f on f.case_id=l.case_id and f.id=l.flow_id where r.case_id=? and r.source_id=? order by r.source_row""",
                            [case, src])
    assert [p["source_row"] for p in booked] == sorted(records) == list(range(2, len(rows) + 2))
    for n, ((own, stamp, _, signed, balance, _, unit), posting) in enumerate(zip(rows, booked, strict=True), 2):
        anchor = 2 + (n - 2) % size + (size if separate else 0)
        dependent = not separate or n >= 2 + size
        money = Decimal(signed)
        incoming = (money > 0) != (unit in reversed_units and dependent)
        assert (posting["self_account"], posting["currency"], posting["amount"], posting["balance"]) == (
            own, unit, abs(money), Decimal(balance))
        assert str(posting["trade_time"]) == stamp
        assert (posting["payer_account"], posting["payee_account"]) == (("", own) if incoming else (own, ""))
        details = records[n]["details"]
        follows = str(anchor) if n > anchor and unit not in answered else None
        assert details.get(sign.DIRECTION_ASKED_BY) == follows
        given = n == anchor and unit in answered
        asking = not dependent or n == anchor and not given
        assert (sign.ANSWER in details, sign.QUESTION in details) == (given, asking)
        choice = records[n].get("row_direction")
        if package or not (asking or given):
            assert choice is None
        else:
            assert choice["answered"] == given
            assert choice["direction"] == (("in" if incoming else "out") if given else None)
            assert choice.get("accounts") == (None if separate else 2)

    # An answer changes direction and account certainty, never the gross case amount.
    units = ["CNY", "USD"]
    stats = read(client, f"/api/v1/cases/{case}/stats")
    gross = "965.85" if separate else "1931.70"
    assert stats["flows"] == stats["certainty"]["confirmed"]["cnt"] == len(rows)
    assert stats["amount_totals"] == [{"currency": unit, "amount": gross} for unit in units]
    assert stats["certainty"]["open"]["cnt"] == 0
    assert stats["undecided_groups"] == [{"currency": unit, "count": 2 - int(unit in answered) if separate else 2}
                                         for unit in units if separate or unit not in answered]
    totals = {}
    for unit in units:
        before = ("165.40", "800.45")
        totals[unit] = (("300.35", "665.50") if separate else before[::-1]) if unit in reversed_units else before
    for account in ([OWN] if separate else [OWN, OTHER]):
        profile = read(client, "/api/account-registry/profile", case_id=case, account=account)
        assert profile["currency_totals"] == [{"currency": c, "in_amt": totals[c][0], "out_amt": totals[c][1]} for c in units]
        open_counts = [(c, 4, "965.85") if c not in answered else (c, 1, "500.10") for c in units if separate or c not in answered]
        assert profile["certainty"]["open"] == {"cnt": sum(n for _, n, _ in open_counts), "amount_totals": [
            {"currency": c, "amount": amount, "count": count} for c, count, amount in open_counts]}
        assert profile["certainty"]["confirmed"] == {"cnt": len(answered) * (3 if separate else 4), "amount_totals": [
            {"currency": c, "amount": ("465.75" if separate else "965.85") if c in answered else "0.00"} for c in units]}
    if not package:
        job = receipt(client, case, src, raw)
        assert job["table_summary"]["currency_direction_totals"] == {
            c: {way: format(Decimal(amount) * (1 if separate else 2), ".2f")
                for way, amount in zip(("in", "out"), totals[c])} for c in units}
        return job


def test_two_currencies_of_one_account_are_not_a_bulk_choice(client, database, make_case):
    case = int(make_case("Synthetic one account, two currencies"))
    raw = _table([(3, OWN, "CNY"), (4, OWN, "USD")])
    _, job = _import(client, case, "two.csv", raw)
    src = job["result"]["source_id"]
    before = _check(client, database, case, raw, separate=True)
    for row, way in ((2, "in"), (4, "out"), (5, "out")):
        for count in (3, 2):
            reply = _say(client, case, src, row, way, count)
            assert reply.status_code == 409 and reply.json()["error"]["code"] == "row_direction_settled"
    assert source(database, case) == src
    assert _check(client, database, case, raw, separate=True) == before
    settle(client, database, case, "out", row=4)
    _check(client, database, case, raw, separate=True, reversed_units={"CNY"}, answered={"CNY"})
    settle(client, database, case, None, row=4)
    assert _check(client, database, case, raw, separate=True)["batch_id"] == before["batch_id"]


@pytest.mark.parametrize("reverse", [False, True])
def test_only_the_selected_currency_changes_and_returns(client, database, make_case, reverse):
    case = int(make_case("Synthetic two own accounts, two currencies"))
    raw = _table(FOUR, reverse)
    _, job = _import(client, case, "four.csv", raw)
    src = job["result"]["source_id"]
    initial = _check(client, database, case, raw)
    lead, opposite = (4, "out") if reverse else (2, "in")
    offered = _review(client, case, src)[lead]["row_direction"]["accounts"]
    assert _say(client, case, src, lead, opposite, 4).status_code == 409

    def apply(row, way):
        old = source(database, case)
        result = _say(client, case, old, row, way, offered).raise_for_status().json()
        assert finished(client, database, case, result["import_id"]) != old
        assert _say(client, case, old, row, way).status_code == 404

    apply(lead, opposite)
    turned = _check(client, database, case, raw, reversed_units={"CNY"}, answered={"CNY"})
    assert turned["batch_id"] == initial["batch_id"]
    if not reverse:
        _, other = export_import(client, case)
        other = int(other)
        _check(client, database, other, raw, reversed_units={"CNY"}, answered={"CNY"}, package=True)
        assert _say(client, other, source(database, case), lead, None).status_code == 404
        assert _say(client, other, source(database, other), lead, None).status_code == 404
        apply(lead + 1, "out")
        _check(client, database, case, raw, answered={"CNY"})
    apply(lead, None)
    restored = _check(client, database, case, raw)
    assert restored["batch_id"] == initial["batch_id"]
    assert withdraw(client, case, restored) == 200
    cold(database, case)
    final = read(client, f"/api/v1/cases/{case}/stats")
    assert final["flows"] == 0 and final["amount_totals"] == [] and not source_ledger.open_questions(case)
    assert not database.q_raw("select source_id from import_source_operations where case_id=? and active", [case])
    if not reverse:
        _check(client, database, other, raw, reversed_units={"CNY"}, answered={"CNY"}, package=True)


def test_same_count_different_anchors_and_replacement_rollback(client, database, make_case, monkeypatch):
    case = int(make_case("Synthetic stale direction question"))
    raw = _table(FOUR)
    _, job = _import(client, case, "groups.csv", raw)
    src = job["result"]["source_id"]
    before = _check(client, database, case, raw)
    original = _review(client, case, src)[3]
    flow_id = int(original["flow_id"])
    [flow] = database.q_raw("select * from flows where case_id=? and id=?", [case, flow_id])
    [record] = database.q_raw("select details_json from import_records where case_id=? and source_id=? and source_row=3", [case, src])

    def substitute(account):
        # Even a self-consistent replacement posting and identity cell cannot replace the original account.
        changed = {**flow, "self_account": account, "payer_account": account}
        details = {**json.loads(record["details_json"]), "flow_sha256": table_import.flow_digest(changed)}
        with database.transaction():
            database.x("update flows set self_account=?,payer_account=? where case_id=? and id=?", [account, account, case, flow_id])
            database.x("update import_identity_cells set account_value=? where case_id=? and source_id=? and record_no=? and side='self'",
                       [account, case, src, original["record_no"]])
            database.x("update import_records set details_json=? where case_id=? and source_id=? and source_row=3",
                       [json.dumps(details, ensure_ascii=False) if account != OTHER else record["details_json"], case, src])

    try:
        substitute("6222000000000042")
        refusal = _say(client, case, src, 2, "in")
        assert refusal.status_code == 409 and refusal.json()["error"]["code"] == "row_direction_settled"
        substitute(OWN)
        review = _review(client, case, src)
        assert all("accounts" not in review[n]["row_direction"] for n in (2, 3))
        assert _say(client, case, src, 2, "in").status_code == 409
    finally:
        substitute(OTHER)

    write = import_answers.write

    def move_currency(cid, new, request):
        # A failure after insertion must roll back even the old batch's withdrawal.
        write(cid, new, request)
        database.x("""update flows set currency='USD' where case_id=? and id=(
            select l.flow_id from flow_sources l join import_records r
            on r.case_id=l.case_id and r.source_id=l.source_id and r.record_no=l.source_row
            where r.case_id=? and r.source_id=? and r.source_row=3)""", [cid, cid, new])

    with monkeypatch.context() as broken:
        broken.setattr(import_answers, "write", move_currency)
        started = _say(client, case, src, 2, "in").raise_for_status().json()
        assert waited(database, started["import_id"]) == {"stage": "error", "error_code": "row_direction_unread"}
    assert _check(client, database, case, raw) == before
    assert database.q_raw("select source_id from import_source_operations where case_id=? and active", [case]) == [{"source_id": src}]


def test_incompatible_evidence_is_not_an_offer(client, database, make_case):
    case = int(make_case("Synthetic independent balance evidence"))
    raw = _table(FOUR)
    _, job = _import(client, case, "four.csv", raw)
    src = job["result"]["source_id"]
    [record] = database.q_raw("select details_json from import_records where case_id=? and source_id=? and source_row=3", [case, src])
    details = json.loads(record["details_json"])
    asked = json.loads(details[sign.QUESTION])
    updates = [
        {"sign_convention": sign.RUNNING_CONVENTION}, {"direction_basis": sign.RUNNING_BASIS},
        {"contract_sha256": "0" * 64}, {"source_account_column": "另一列"}, {"source_row": "4"},
        {sign.QUESTION: json.dumps({**asked, "table": 2})},
        {sign.QUESTION: json.dumps({**asked, "reason": sign.DEBT_REASON})},
        {sign.QUESTION: json.dumps({**asked, "rules": ["column"]})},
        {sign.QUESTION: json.dumps({**asked, "cells": [{**asked["cells"][0], "column": 7}]})},
    ]
    sql = "update import_records set details_json=? where case_id=? and source_id=? and source_row=3"
    try:
        for change in updates:
            database.x(sql, [json.dumps({**details, **change}, ensure_ascii=False), case, src])
            review = _review(client, case, src)
            assert all("accounts" not in review[n]["row_direction"] for n in (2, 3)), change
            assert all(review[n]["row_direction"]["accounts"] == 2 for n in (4, 5)), change
            assert _say(client, case, src, 2, "in").status_code == 409
    finally:
        database.x(sql, [record["details_json"], case, src])
    # A second journal occurrence without a link must not disappear from the ambiguity check.
    database.x("""insert into import_records select * replace (99 as record_no) from import_records
        where case_id=? and source_id=? and source_row=3""", [case, src])
    try:
        items = read(client, f"/api/v1/cases/{case}/imports/{src}/review", member_path="table.csv")["items"]
        assert [r["source_row"] for r in items if r.get("row_direction", {}).get("accounts")] == [4, 5]
        assert _say(client, case, src, 2, "in").status_code == 409
    finally:
        database.x("delete from import_records where case_id=? and source_id=? and record_no=99", [case, src])
    _check(client, database, case, raw)


def test_overriding_the_lead_keeps_the_other_two_together(client, database, make_case):
    case = int(make_case("Synthetic override after a group vote"))
    books = [*FOUR[:2], (5, "6222000000000042", "CNY")]
    raw = _table(books)
    _, job = _import(client, case, "three.csv", raw)
    src = job["result"]["source_id"]
    assert _review(client, case, src)[2]["row_direction"]["accounts"] == 3
    said = _say(client, case, src, 2, "in", 3).raise_for_status().json()
    finished(client, database, case, said["import_id"])
    current = settle(client, database, case, "out", row=2)
    cold(database, case)
    review = _review(client, case, current)
    assert review[2]["row_direction"] == {"direction": "out", "answered": True}
    assert [review[n]["row_direction"] for n in (3, 4)] == [{"direction": "in", "answered": True, "accounts": 2}] * 2
    assert _say(client, case, current, 3, None, 3).status_code == 409
    undo = _say(client, case, current, 4, None).raise_for_status().json()
    final = finished(client, database, case, undo["import_id"])
    cold(database, case)
    review = _review(client, case, final)
    assert review[2]["row_direction"] == {"direction": "out", "answered": True}
    assert [review[n]["row_direction"] for n in (3, 4)] == [{"direction": None, "answered": False, "accounts": 2}] * 2
    for n in range(5, 14):
        anchor = 2 + (n - 2) % 3
        assert review[n]["details"].get(sign.DIRECTION_ASKED_BY) == (None if anchor == 2 else str(anchor))
    assert receipt(client, case, final, raw)["table_summary"]["currency_direction_totals"] == {
        "CNY": {"in": "496.20", "out": "2401.35"}}


def test_opposite_provisional_directions_share_only_their_own_region(client, database, make_case):
    # Same headings three times. The second account's balance moves the opposite way on every date.
    def region(month):
        raw = _table([(month, OWN, "CNY"), (month + 1, OTHER, "CNY")])
        rows = [line.split(",") for line in raw.decode().splitlines()]
        for n, balance in zip((2, 4, 6, 8), ("9500.10", "9379.70", "9680.05", "9635.05")):
            rows[n][3], rows[n][4] = str(-Decimal(rows[n][3])), balance
        return rows

    case = int(make_case("Synthetic repeated headers"))
    raw = sheet_bytes([("合成甲", region(3) + region(5)), ("合成乙", region(7))])
    _, job = _import(client, case, "regions.xlsx", raw)
    first, second = "worksheets/0001", "worksheets/0002"
    src = job["result"]["source_id"]
    for path, anchors in ((first, [2, 3, 11, 12]), (second, [2, 3])):
        review = _review(client, case, src, path)
        assert [n for n in review if review[n].get("row_direction", {}).get("accounts") == 2] == anchors
    assert _say(client, case, src, 2, "in", 4, first).status_code == 409
    said = _say(client, case, src, 2, "in", 2, first).raise_for_status().json()
    current = finished(client, database, case, said["import_id"])
    cold(database, case)
    items = _review(client, case, current, first)
    assert [items[n]["row_direction"] for n in (2, 3)] == [
        {"direction": way, "answered": True, "accounts": 2} for way in ("in", "out")]
    assert all(sign.DIRECTION_ASKED_BY not in items[n]["details"] for n in range(4, 10))
    for review, start in ((items, 11), (_review(client, case, current, second), 2)):
        for n in range(start, start + 8):
            if n < start + 2:
                assert review[n]["row_direction"] == {"direction": None, "answered": False, "accounts": 2}
            else:
                assert review[n]["details"][sign.DIRECTION_ASKED_BY] == str(start + (n - start) % 2)
    for own, incoming, outgoing in ((OWN, "1131.25", "1766.30"), (OTHER, "1766.30", "1131.25")):
        profile = read(client, "/api/account-registry/profile", case_id=case, account=own)
        assert profile["currency_totals"] == [{"currency": "CNY", "in_amt": incoming, "out_amt": outgoing}]
    assert receipt(client, case, current, raw)["table_summary"]["currency_direction_totals"] == {
        "CNY": {"in": "2897.55", "out": "2897.55"}}
    undo = _say(client, case, current, 3, None, 2, first).raise_for_status().json()
    final = finished(client, database, case, undo["import_id"])
    cold(database, case)
    after = _review(client, case, final, first)
    assert all(after[n]["row_direction"]["accounts"] == 2 for n in (2, 3, 11, 12))
    assert receipt(client, case, final, raw)["batch_id"] == job["result"]["batch_id"]


def test_late_mutation_rejected_before_withdraw(client, database, make_case, monkeypatch):
    from app.services import imports

    case = int(make_case("Synthetic queued drift"))
    raw = _table(FOUR)
    _, job = _import(client, case, "queued.csv", raw)
    src = job["result"]["source_id"]
    initial = _check(client, database, case, raw)
    require = imports.require_replacement

    def late(session, request, **options):
        result = require(session, request, **options)
        if not options and session.get("stage") == "importing":
            # Move membership within the original transaction, after both HTTP checks.
            database.x("""update flow_sources set flow_id = (select id from flows where case_id=? and currency='USD'
                   and self_account='6222000000000034' and amount=500.10)
                   where case_id=? and source_id=? and source_row=2""", [case, case, src])
        return result

    with monkeypatch.context() as changed:
        changed.setattr(imports, "require_replacement", late)
        started = _say(client, case, src, 2, "in").raise_for_status().json()
        assert waited(database, started["import_id"]) == {"stage": "error", "error_code": "row_direction_settled"}
    assert _check(client, database, case, raw) == initial
