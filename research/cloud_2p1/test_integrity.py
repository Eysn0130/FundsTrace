"""Additional challenge cases independent of the original denominators."""
from dataclasses import replace
import sqlite3

import pytest

from . import books, examples, pairing, receipts, tracing, windows


@pytest.mark.parametrize("field", ["amount", "owner", "peer", "currency", "serial", "ref", "stamp"])
def test_absent_field_keeps_both_observations_unlinked(field):
    result = pairing.check(((books.P,), (replace(books.Q, **{field: None}),)))
    assert len(result["scope"]) == 2
    assert result["pairs"] == []


@pytest.mark.parametrize("change", [
    {"balance": "NaN"}, {"balance": "12.345"}, {"balance": "Infinity"},
    {"stamp": "2026-03-05 10:00:3"}, {"stamp": "2026-3-5 10:00:03"},
])
def test_unknown_balance_is_different_from_invalid_input(change):
    assert not pairing.check(((books.P,), (replace(books.Q, **change),)))["pairs"]
    assert pairing.check(books.pairs()["p12"])["pairs"] == [(0, 1)]


@pytest.mark.parametrize("change", [
    {"serial": "SYN-TX-000000"}, {"ref": "SYN-REF-000000"}, {"serial": "0000-0000"},
    {"serial": "GENERIC-123456"},
])
def test_only_issued_synthetic_keys_can_support_the_research_fold(change):
    files = ((replace(books.P, **change),), (replace(books.Q, **change),))
    assert not pairing.check(files)["pairs"]


def test_an_impossible_or_unreadable_rival_must_not_be_excluded_by_reference_alone():
    rival = replace(books.Q, ref="SYN-REF-000002", serial="SYN-TX-000002")
    for mutation in ({"stamp": ""}, {"balance": "?"}, {"serial": "0000-0000"}, {"stamp": "2026-01-01"}):
        files = ((books.P,), (books.Q, replace(rival, **mutation)))
        assert not pairing.check(files)["pairs"]


@pytest.mark.parametrize("bad_time", ["2026-04-14 10:00:0", "2026-4-14 10:00:00", "2026-04-14", None])
def test_inexact_trace_clocks_cannot_ground_a_destination(bad_time):
    window = replace(windows.BASE, rows=(windows.X, replace(windows.Y, clock=bad_time), windows.Z))
    result = tracing.trace(window)
    assert result["shares"] is None and not result["draw"]


def test_zero_suffix_is_not_an_issued_holder():
    token = "SYN-B-0000"
    left, right = replace(books.P, peer=token), replace(books.Q, owner=token)
    assert not pairing.check(((left,), (right,)))["pairs"]
    window = replace(windows.BASE, rows=(windows.X, replace(windows.Y, peer=token), windows.Z))
    assert not tracing.trace(window)["draw"]


@pytest.mark.parametrize("mutation", [
    "update audit set status='verified', proof='{}'",
    "update audit set proof='{}'",
    "update audit set proof='not-json'",
    "insert into audit select case_id, source, domain, revision, digest, 'verified', '{}' from audit",
])
def test_audit_corruption_is_rejected_even_on_a_cold_read(tmp_path, mutation):
    db = tmp_path / "audit.db"
    store = receipts.Ledger(db)
    key = store.register("A", "source", "import", examples.statements()["i03"])
    assert store.apply("A", key)["status"] == "withheld"
    with sqlite3.connect(db) as con:
        con.execute(mutation)
    for action in ("get", "apply"):
        with pytest.raises(receipts.Stale):
            getattr(receipts.Ledger(db), action)("A", key)


def test_audit_does_not_serve_a_plausible_wrong_amount(tmp_path):
    db = tmp_path / "amount.db"
    store = receipts.Ledger(db)
    key = store.register("A", "source", "pair", books.pairs()["p01"])
    assert store.apply("A", key)["proof"]["totals"] == {"CNY": "12.34"}
    with sqlite3.connect(db) as con:
        con.execute("update audit set proof=replace(proof,'12.34','12.35')")
    with pytest.raises(receipts.Stale):
        receipts.Ledger(db).get("A", key)
