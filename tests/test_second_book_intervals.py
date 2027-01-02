"""A possible second-book rival needs one instant. Proof needs every instant. Synthetic only."""
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json

from app import account_identity, table_time_formats, time_precision
from app.services.decisions import import_queue, second_book
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen, register, withdraw
from test_import_party_second_book import OWN, account, payments, table
from test_registered_second_book import OPEN, PROOF, ROWS, _proof, _support, _write_check


DAY = "2026-03-01 "


def _at(index, clock, party=None):
    _, original, amount, serial = ROWS[index]
    return (DAY + clock, original if party is None else party, amount, serial)


def _book(client, database, case, name, raw):
    book = register(client, case, (name + ".csv", raw), timeout=45)
    assert account_identity.wait_idle(30)
    cold_reopen(database)
    assert client.get(f"/api/v1/cases/{case}/sources/{book['source_id']}/file").raise_for_status().content == raw
    return book


def _remove(client, database, case, book):
    assert withdraw(client, case, book) == 200
    assert account_identity.wait_idle(30)
    cold_reopen(database)


def _query(client, case, rows):
    raw = table(rows)
    view = preview(client, case, raw, filename="query.csv")
    ready = view.get("ready_evidence") or view["layout_review"]
    assert view["table_summary"]["accepted"] == len(rows)
    scope = {"member_path": "table.csv", "header_row": 1, "region_last_row": len(rows) + 1,
             "preview_revision": ready["revision"], "source_sha256": sha256(raw).hexdigest()}
    region = import_queue._whole_region(case, view["import_id"], scope)
    assert region.rows == tuple(range(2, len(rows) + 2))
    return view, region


def _check(database, case, query, book, missing=()):
    view, region = query
    assert _proof(case, view) == ([] if missing else PROOF)
    partners = second_book.partners(case, region)
    # Distinguish source ordinals (2..5) from sheet rows (3..6) after the unit preamble.
    assert {i: (p.flow, p.source, p.record, p.account) for i, p in partners.items()} == {
        i: (int(book["rows"][i + 3]["flow_id"]), book["source_id"], i + 2, account(party))
        for i, (_, party, _, _) in enumerate(ROWS) if i not in missing}
    _write_check(database, case, region, supported=not missing)


def test_earlier_booked_minute_blocks_a_frozen_choice_until_withdrawn(client, database, make_case):
    case = int(make_case())
    book = _book(client, database, case, "four", _support())
    original = _query(client, case, ROWS)
    _check(database, case, original, book)
    rival = _support(rows=[_at(0, "08:05", 4)])
    extra = _book(client, database, case, "minute", rival)
    other = int(extra["rows"][3]["flow_id"])
    same = database.q_raw("""select id,trade_time,amount,currency,payer_account,payee_account
        from source_effective_flows where case_id=? and trade_no=? order by trade_time""", [case, ROWS[0][3]])
    assert [tuple(row.values()) for row in same] == [
        (other, datetime(2026, 3, 1, 8, 5), Decimal("100.00"), "CNY", OWN, account(4)),
        (int(book["rows"][3]["flow_id"]), datetime(2026, 3, 1, 8, 7, 13), Decimal("100.00"), "CNY", OWN, account(0))]
    assert time_precision.whole_minutes(case, {r["id"]: r["trade_time"] for r in same}) == {other}
    # 08:05:59.999999 + 120 s is still in. One microsecond later it is out.
    _check(database, case, original, book, (0,))
    for clock, blocked in (("08:07:00", True), ("08:07:59", True), ("08:07:59.999999", True), ("08:08:00", False)):
        query = _query(client, case, [_at(0, clock), *ROWS[1:]])
        _check(database, case, query, book, (0,) if blocked else ())
    _remove(client, database, case, extra)
    _check(database, case, original, book)
    again = _book(client, database, case, "minute-again", rival)
    assert again["source_id"] != extra["source_id"]
    _check(database, case, original, book, (0,))
    _remove(client, database, case, again)
    _check(database, case, original, book)


def test_latest_preview_minute_extends_the_upper_scan_only_for_real_rivals(client, database, make_case):
    case = int(make_case())
    book = _book(client, database, case, "four", _support(rows=[*ROWS[:3], _at(3, "11:05:13")]))
    query = _query(client, case, [*ROWS[:3], _at(3, "11:05")])
    _, region = query
    assert not region.postings[5].seconds
    _check(database, case, query, book)
    # Same reference. Respect the exact cut, amount, currency, direction and UTC basis.
    control = _support(rows=[_at(3, "11:08:00", 4), _at(3, "11:07:13", 5), _at(3, "11:07:14", 6),
                             _at(3, "11:07:15", 7), _at(3, "11:07:16Z", 8)]).decode().splitlines()
    control[3] = control[3].replace("103.00", "103.01")
    control[4] = control[4].replace("CNY", "USD")
    control[5] = control[5].replace(",进,", ",出,")
    # The yuan preamble contradicts USD. Keep that refusal and also exercise
    # a real active USD payment by declaring currency on each line alone.
    conflict = preview(client, case, ("\n".join(control) + "\n").encode(), filename="conflict.csv")
    assert conflict["table_summary"]["reason_counts"]["currency_unit_conflict"] == 1
    distinct = _book(client, database, case, "distinct", ("\n".join(control[1:]) + "\n").encode())
    assert sum(bool(row["flow_id"]) for row in distinct["rows"].values()) == 5
    assert database.q_raw("select amount,currency from flows where case_id=? and self_account=?", [case, account(6)]) == [
        {"amount": Decimal("103.00"), "currency": "USD"}]
    _check(database, case, query, book)
    rival = _book(client, database, case, "later", _support(rows=[_at(3, "11:07:59.999999", 9)]))
    _check(database, case, query, book, (3,))
    # A standalone investigation must not silently read the preview minute as :00 either.
    assert second_book.count(case, region._replace(postings=None), 4).rows == (2, 3, 4)
    _remove(client, database, case, rival)
    _check(database, case, query, book)


def test_only_the_farthest_admissible_instant_can_prove_the_row(client, database, make_case):
    case = int(make_case())
    rows = [_at(0, "08:05"), _at(1, "09:07:13+08:00"), ROWS[2], _at(3, "11:07:00")]
    book = _book(client, database, case, "mixed", _support(rows=rows))
    # First and last pairs have a minute on opposite sides. The second compares UTC instants.
    good = [_at(0, "08:07:00"), _at(1, "01:09:13Z"), ROWS[2], _at(3, "11:05")]
    _check(database, case, _query(client, case, good), book)
    for index, clock, fits in (
            (0, "08:07:00.000001", False), (0, "08:03:59.999999", True), (0, "08:03:59.999998", False),
            (0, "08:06", True), (0, "08:07", False), (1, "01:09:13.000001Z", False),
            (1, "09:07:13", False), (1, "01:07:13", False), (3, "11:09", False)):
        changed = good.copy()
        changed[index] = _at(index, clock)
        _check(database, case, _query(client, case, changed), book, () if fits else (index,))


def test_only_verified_disjoint_hours_can_rule_out_a_day_marker(client, database, make_case):
    case = int(make_case())
    book = _book(client, database, case, "four", _support())
    query = _query(client, case, ROWS)
    # They all store the same midnight. The first hour overlaps. Both the
    # unqualified midnight and bare date are open. Only 15:00..15:59 is disjoint.
    markers = [_at(0, "08时", 5), _at(1, "00:00:00", 6), ("2026-03-01", 7, *ROWS[2][2:]), _at(3, "15时", 8)]
    extra = _book(client, database, case, "markers", _support(rows=markers))
    ids = [int(extra["rows"][n]["flow_id"]) for n in range(3, 7)]
    evidence = time_precision.evidence(case, ids)
    midnight = datetime(2026, 3, 1)
    assert [time_precision.bounded_hour(midnight, evidence[n]) for n in ids] == [8, None, None, 15]
    _check(database, case, query, book, (0, 1, 2))
    _remove(client, database, case, extra)
    _check(database, case, query, book)
    # The preview must not turn its own hour or bare midnight into a point.
    for clock in ("08时", "00:00:00"):
        uncertain = _query(client, case, [_at(0, clock), *ROWS[1:]])
        assert 2 not in uncertain[1].postings
        _check(database, case, uncertain, book, (0,))


def test_recheck_the_original_clock_before_excluding_an_exact_zero_second(client, database, make_case):
    case = int(make_case())
    book = _book(client, database, case, "four", _support())
    query = _query(client, case, ROWS)
    extra = _book(client, database, case, "minute", _support(rows=[_at(0, "08:05", 4)]))
    _check(database, case, query, book, (0,))
    # Two individually valid journal entries can have the same stored stamp.
    # Only the first agrees with the original. Adding :00 would remove a rival.
    where = " where case_id=? and source_id=? and member_path='table.csv' and record_no=2 and source_row=3"
    params = [case, extra["source_id"]]
    [record] = database.q_raw("select details_json from import_records" + where, params)
    before = record["details_json"]
    details = json.loads(before)
    clock = json.loads(details["source_time_evidence"])
    [cell] = clock["values"]
    assert cell["raw"] == DAY + "08:05"
    cell["raw"] = cell["wall_clock"] = DAY + "08:05:00"
    details["source_time_evidence"] = json.dumps(clock)
    assert table_time_formats.validate_source_time_evidence(details["source_time_evidence"])
    try:
        database.x("update import_records set details_json=?" + where, [json.dumps(details), *params])
        assert not _proof(case, query[0])
        _write_check(database, case, query[1], supported=False)
    finally:
        database.x("update import_records set details_json=?" + where, [before, *params])
    _remove(client, database, case, extra)
    _book(client, database, case, "exact", _support(rows=[_at(0, "08:05:00", 4)]))
    _check(database, case, query, book)


def test_all_active_prints_of_a_single_flow_bound_its_possible_time(client, database, make_case):
    case = int(make_case())
    book = _book(client, database, case, "exact", _support(rows=[_at(0, "08:05:00"), *ROWS[1:]]))
    query = _query(client, case, [_at(0, "08:03:59.999998"), *ROWS[1:]])
    _check(database, case, query, book)
    # One flow, two prints. The second one leaves a maximum gap of 120.000001 s.
    copy = _book(client, database, case, "copy", _support(rows=[_at(0, "08:05")]))
    assert copy["rows"][3]["flow_id"] == book["rows"][3]["flow_id"]
    assert copy["rows"][3]["disposition"] == "duplicate"
    _check(database, case, query, book, (0,))
    # This is still one partner, not two rivals, when the whole minute fits.
    equal = _query(client, case, [_at(0, "08:03:59.999999"), *ROWS[1:]])
    assert _proof(case, equal[0]) == PROOF
    _write_check(database, case, equal[1], supported=True)
    _remove(client, database, case, copy)
    _check(database, case, query, book)


def test_possible_provisional_objection_cannot_vanish_beside_four_other_payments(client, database, make_case):
    case = int(make_case())
    book = _book(client, database, case, "four", _support())
    five = payments(2, 1, 1, 1)
    query = _query(client, case, five)
    _check(database, case, query, book)
    _, _, amount, serial = five[4]
    raw = _support(OPEN, [(DAY + "12:05", 9, amount, serial)])
    open_book = _book(client, database, case, "pending", raw)
    assert open_book["rows"][3]["flow_id"]
    assert not _proof(case, query[0])
    _write_check(database, case, query[1], supported=False)
    _remove(client, database, case, open_book)
    _check(database, case, query, book)
