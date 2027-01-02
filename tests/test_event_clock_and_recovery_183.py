"""A shared reference cannot contradict its observations or outlive a lost projection."""
from io import BytesIO
from zipfile import ZipFile

import pytest

from app import account_identity, event_resolution as events
from test_cross_source_support import cold_reopen
from test_event_import import csv_rows
from test_incremental_ledger_113 import book, branches, get, paths, payment, withdraw  # noqa: F401
from test_mirror_pending_groups import export_import


def _totals(client, case, *expected):
    amounts = [dict(currency=code, amount=amount) for code, amount in expected]
    stats = get(client, case, "stats")
    assert stats["amount_totals"] == get(client, case, "flows")["amount_totals"] == amounts
    return stats


@pytest.mark.parametrize("reverse", [False, True])
def test_explicit_reference_cannot_override_disjoint_printed_hours(client, make_case, database, paths, reverse):
    cid = make_case("Hour ranges in opposite ledgers")
    left, right = payment(1)
    left["交易时间"] = "2026-02-01 15时"
    right["交易时间"] = "2026-02-01 09时"
    control = payment(2, "0.03", "USD", payer="SYN-C", payee="SYN-D")
    pair = [("payer.csv", csv_rows([left])), ("payee.csv", csv_rows([right]))]
    if reverse:
        pair.reverse()
    receipts = [book(client, cid, pair[0], ("control.csv", csv_rows(control))), book(client, cid, pair[1])]
    for (name, data), receipt in zip(pair, receipts, strict=True):
        original = client.get(
            f"/api/v1/cases/{cid}/sources/{receipt['source_id']}/file").raise_for_status()
        with ZipFile(BytesIO(original.content)) as saved:
            assert saved.read(name) == data

    def check(case):
        report = _totals(client, case, ("CNY", "20.02"), ("USD", "0.03"))
        assert report["flows"] == 3 and report["event_summary"]["confirmed_events"] == 1
        assert report["event_summary"]["conflict_entries"] == 2
        for hour, entry in [(9, right), (15, left)]:
            start = f"2026-02-01 {hour:02d}:"
            found = client.get(f"/api/v1/cases/{case}/flows", params={
                "time_from": start + "00:00", "time_to": start + "59:59.999999"}).raise_for_status().json()
            [row] = found["items"]
            assert found["cnt"] == 1 and found["amount_totals"] == [{"currency": "CNY", "amount": "10.01"}]
            assert row["event_state"] == "conflict" and row["undecided"] and row["trade_no"] == entry["交易流水号"]

    assert "delta" in branches(paths, cid)
    check(cid)
    cold_reopen(database)
    check(cid)
    _, restored = export_import(client, cid)
    cold_reopen(database)
    assert account_identity.wait_idle(30)
    check(restored)
    withdraw(client, cid, receipts[1])
    _totals(client, cid, ("CNY", "10.01"), ("USD", "0.03"))
    assert events.summary(cid)["conflict_entries"] == 0


def test_same_printed_hour_can_still_prove_the_pair(client, make_case):
    cid = make_case("Agreement in two statements")
    pair = payment(1)
    for row in pair:
        row["交易时间"] = "2026-02-01 15时"
    book(client, cid, ("both.csv", csv_rows(pair)))
    stats = _totals(client, cid, ("CNY", "10.01"))
    assert stats["flows"] == stats["event_summary"]["confirmed_events"] == 1


@pytest.mark.parametrize("lost", ["marker", "all"])
def test_missing_marker_recovers_only_the_damaged_case(client, make_case, database, paths, lost):
    a, b = make_case("Lost event marker"), make_case("Untouched sibling")
    for cid, amount in ((a, "10.01"), (b, "10.02")):
        book(client, cid, ("both.csv", csv_rows(payment(2, amount))))
    before = events.summary(a)
    with database.transaction():
        database.x("delete from event_projection_cache_state where case_id=?", [a])
        if lost == "marker":
            database.x("update resolved_events set amount=10.02 where case_id=?", [a])
        else:
            for table in ("event_observation_cache", "event_state", "event_members", "resolved_events"):
                database.x(f"delete from {table} where case_id=?", [a])
    for expected in (["full"], []):
        paths.clear()
        cold_reopen(database)
        _totals(client, a, ("CNY", "10.01"))
        _totals(client, b, ("CNY", "10.02"))
        assert events.summary(a) == before
        assert branches(paths, a) == expected and not branches(paths, b)


def test_a_previously_absent_veto_is_checked_on_first_read(client, make_case, database, paths):
    cid = make_case("Returned supporting print")
    pair = payment(1)
    source = book(client, cid, ("three.csv", csv_rows([*pair, dict(pair[0], 交易金额="unreadable")])))
    keys = [cid, source["source_id"]]
    sql = "update import_records set disposition=? where case_id=? and source_id=? and record_no=3"
    assert events.summary(cid)["unresolved_reference_observations"] == 1
    with database.transaction():
        database.x(sql, ["removed", *keys])
        events.rebuild(cid, ledgers_read=True, changed_sources=[source["source_id"]])
    assert events.summary(cid)["confirmed_events"] == 1
    with database.transaction():
        database.x(sql, ["unresolved", *keys])
    paths.clear()
    cold_reopen(database)
    stats = _totals(client, cid, ("CNY", "20.02"))
    assert stats["flows"] == 2 and stats["event_summary"]["confirmed_events"] == 0
    assert branches(paths, cid) == ["full"]
