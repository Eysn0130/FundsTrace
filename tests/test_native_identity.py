"""Neither a coincidence nor the escape for missing balance grants identity."""
from datetime import datetime, timedelta
from random import Random

import pytest

from app import account_identity, native

pytestmark = pytest.mark.skipif(native.core is None, reason="build the native ledger comparison")


def _store(database, cid, cells):
    rows = []
    for i, (key, amount, balance, serial, other, wall, utc, unit, incoming) in enumerate(cells):
        ends = (other, key) if incoming else (key, other)
        rows.append((cid, 9_007_199_254_740_993 + i, key, *ends, amount, balance, serial, wall, utc, unit))
    database.executemany("""insert into flows(case_id,id,self_account,payer_account,payee_account,amount,
        balance,trade_no,trade_time,trade_time_utc,currency) values(?,?,?,?,?,?,?,?,?,?,?)""", rows)


def test_missing_balance_renumbering_and_batch_legs_are_distinct(database, make_case):
    cid = make_case("SYN independent ledger movements")
    start = datetime(2026, 1, 1)
    rows = []
    for index in range(4):
        for owner, balance, serial in (("A", 40 + index, "original"), ("B", 40 + index, "other"),
                                       ("C", None, "original"), ("D", None, "original")):
            rows.append((owner, 10 + index, balance, serial, "SYN-X", start + timedelta(seconds=index), None, "CNY", True))
    for i in range(account_identity.PAIR_FAN + 1):
        rows.append((f"batch-{i}", "99", "20", "", "Y", start, None, "CNY", True))
    # One well-supported amount wins. The missing postings remain visible,
    # and are not added to what matched with a balance.
    for owner in ("A", "B"):
        rows.append((owner, "100.01", 0, "a", "Z", start, None, "CNY", True))
    _store(database, cid, rows)
    counts, faint, bare = account_identity._coinciding(cid)
    assert dict(counts) == {("A", "B"): 1, ("A", "C"): 4, ("A", "D"): 4, ("C", "D"): 4}
    assert faint == {("A", "C"), ("A", "D"), ("C", "D")}
    assert bare == {("C", "D")}
    assert (counts, faint, bare) == account_identity._reference_coinciding(cid)


@pytest.mark.parametrize("seed", [42, 510, 114, 7001])
def test_rust_candidate_pairs_match_exact_sql_with_partial_identity_and_missing_evidence(
        database, make_case, seed, monkeypatch):
    from app import financial_membership
    monkeypatch.setattr(financial_membership, "_MIN_ROWS", 1)
    cid = make_case("SYN ledger competition")
    rng = Random(seed)
    clocks = [datetime(1969, 12, 31, 23, 59, 59, 999999), datetime(2026, 12, 31), None]
    rows = []
    for _ in range(1635):
        rows.append((
            rng.choice(["a", "账户乙", "B", "D", "C", "D", "阿", "Z", "", None]),
            rng.choice(["1.00", "9999999999999999.99", "2.01", "0.00", "-6.99", None, "1.00"]),
            rng.choice([None, "0.00", "-12.01", "12.01", None, "100.00"]),
            rng.choice(["1A", "  1A", "1B  ", "2", "", " ", "\t", None]),
            rng.choice(["", " ", "Z", "C", "0000", "N/A", "无", "0０", "UNKNOWN", "NA", "SYN-P", None]),
            rng.choice(clocks), rng.choice(clocks + [None] * 8),
            rng.choice([None, "", "CNY", "USD", "USD", "CNY"]), bool(rng.getrandbits(1))))
    for _ in range(3):
        rng.shuffle(rows)
        rows += rows[:40]
    _store(database, cid, rows)
    with database.transaction():
        expected = account_identity._reference_coinciding(cid)
        actual = account_identity._coinciding(cid)
    assert actual == expected
    assert account_identity._coinciding(cid) == expected


def test_two_claims_distinguish_counterparty_serial_and_missing_balances(database, make_case, monkeypatch):
    from itertools import product
    cid = make_case("SYN two claims with mixed evidence")
    rows, counts, faint, bare = [], {}, set(), set()
    start = datetime(2042, 1, 1)
    serials = [("R", "R"), ("", "S"), ("R", "S")]
    peers = [("SYN-P", "SYN-P"), ("0000", "SYN-P"), ("SYN-Q", "SYN-P")]
    for i, (s, p, absent) in enumerate(product(serials, peers, range(4))):
        pair = (f"A-{i}", f"B-{i}")
        for j in range(3):
            for side in (1, 0):
                at = start + timedelta(seconds=i * 3 + j)
                rows.append((pair[side], j + 5, None if absent & (1 << side) else 100 + j,
                             s[side], p[side], at, at if j else None, "CNY", True))
        if p[0] == "SYN-Q" or absent and s == ("R", "S"):
            continue
        counts[pair] = 3
        if absent or s == ("R", "S"):
            faint.add(pair)
        if absent == 3:
            bare.add(pair)
    _store(database, cid, rows)
    original = native.core.Coincidences
    pages = []

    class Reader:
        def __init__(self, *args):
            self.book = original(*args)

        def extend(self, page):
            pages.append(len(page))
            self.book.extend(page)

        def __getattr__(self, name):
            return getattr(self.book, name)

    monkeypatch.setattr(native.core, "Coincidences", Reader)
    expected = (counts, faint, bare)
    assert account_identity._reference_coinciding(cid) == expected
    assert account_identity._coinciding(cid) == expected
    assert sum(pages) == len(rows)


def test_invalid_ledger_page_cannot_publish_a_partial_witness():
    first = (1, None, 200, "CNY", -1, 300, "SYN-A", "serial", "SYN-对方")
    second = (*first[:6], "SYN-B", *first[7:])
    book = native.core.Coincidences(2, 3)
    with pytest.raises(TypeError):
        book.extend([first, (*second[:-1], 123)])
    with pytest.raises(ValueError, match="invalid ledger comparison"):
        book.extend([first, (*second[:2], 0, *second[3:])])
    book.extend((second,))
    assert book.seal() == 0 and book.compare([]) == []
    with pytest.raises(ValueError, match="invalid ledger comparison"):
        book.extend([first])
    limited = native.core.Coincidences(1, 3)
    limited.extend([first, second])
    assert limited.seal() == 1 and limited.compare([]) == []


def test_temporary_key_reading_expires_on_write_and_never_outlives_the_comparison(database, make_case, monkeypatch):
    from app import analysis_snapshot, comparison_keys
    cid = make_case("SYN projection lease")
    start = datetime(2036, 5, 6)
    _store(database, cid, [(x, 1, 0, "", "SYN-peer", start, None, "CNY", True) for x in ("A", "B", "C")])
    database.x("insert into account_spellings(case_id,raw,account) values (?,'B','A')", [cid])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    monkeypatch.setattr(comparison_keys, "_MIN_ROWS", 1)
    expected = account_identity._reference_coinciding(cid)
    with comparison_keys.reading(cid):
        with database.read_lock():
            query = account_identity._OWN
            assert comparison_keys.statement(query, [cid+1]) == query
            assert comparison_keys.statement(query, []) == query
            union = f"{query} union all {query}"
            assert comparison_keys.statement(union, [cid, cid+1]) == union
            assert comparison_keys.statement(union, [cid, cid]).count("temp.main.") == 2
            assert "temp.main." in comparison_keys.statement(account_identity._OWN, [cid])
            assert database.q_raw(comparison_keys.statement(account_identity._OWN, [cid])+" order by id", [cid]) == \
                database.q_raw(account_identity._OWN+" order by id", [cid])
        assert account_identity._coinciding(cid) == expected
        with database.transaction():
            database.x("delete from account_spellings where case_id=?", [cid])
            analysis_snapshot.invalidate(cid, refresh_source_index=False)
            assert comparison_keys.statement(account_identity._OWN, [cid]) == account_identity._OWN
        assert account_identity._coinciding(cid) == account_identity._reference_coinciding(cid)
    with pytest.raises(RuntimeError, match="SYN rollback"):
        with comparison_keys.reading(cid):
            raise RuntimeError("SYN rollback")
    assert not database.q_raw("select 1 from duckdb_tables() where temporary and starts_with(table_name,'_ledger_comparison_')")
    assert comparison_keys._KEYS.get() is None


def test_repeated_same_legs_match_the_original_join_and_fold_path(client, make_case, monkeypatch):
    from app import comparison_keys
    from test_ledger_identity import ACCOUNT, CARD, _book, _busy, _read, register
    cid = make_case("SYN physical comparison")
    register(client, cid, _book("a.csv", "本方账号", ACCOUNT, _busy()))
    register(client, cid, _book("c.csv", "本方卡号", CARD, _busy()))
    _read(cid)
    with monkeypatch.context() as legacy:
        legacy.setattr(native, "core", None)
        before = account_identity._compared(cid)
    monkeypatch.setattr(comparison_keys, "_MIN_ROWS", 1)
    assert before[0] and len(before[2]) == 120
    assert before == account_identity._compared(cid)
