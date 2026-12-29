"""The legacy per-account queries remain an independent enumeration."""
from datetime import datetime, timedelta
from random import Random

import pytest

from app import analysis_snapshot, native
from app.services import trace_windows, tracing

pytestmark = pytest.mark.skipif(native.core is None, reason="build the Rust automatic tracing reader")
MAINS = ["M1", "M2", "M3", "M4"]
BASE = 9_007_199_254_741_037


def _seed(database, case, foreign, seed):
    rng = Random(seed)
    keys = [*MAINS, "outside", "outside-2", None, ""]
    units = ["USD", "CNY", "CNY", None, "", "EUR"]
    start = datetime(1969, 12, 31, 0, 0)
    stamps = [start + timedelta(days=i, microseconds=value) for i in (-1, 0, 1, 2)
              for value in (0, 1, 59_999_999, 60_000_000, 60_000_001, 75_123_456, 86_399_999_999)]
    rows = []
    for index in range(281):
        payer, payee = rng.choice(keys), rng.choice(keys)
        self_account = rng.choice([payer, payee, payee, payer, "", None, "other"])
        stamp = rng.choice(stamps + [None, None])
        utc = rng.choice(stamps) if index % 11 == 0 else None
        spelling = rng.choice(stamps).isoformat() if index % 9 == 0 else None
        rows.append((foreign if index % 53 == 3 else case, BASE + index, index % 9, rng.choice(["01", "甲", "abc", None]),
                     stamp, utc, spelling, payer, payee, self_account, rng.choice(units),
                     rng.choice(["0.01", "9999999999999999.99", "-5.05", None, "122.10", "20.60"])))
    database.executemany("""insert into flows(case_id,id,batch_id,trade_no,trade_time,trade_time_utc,trade_time_original,
        payer_account,payee_account,self_account,currency,amount) values(?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    database.executemany("insert into same_side_folds values (?,?,?)",
                         [(case, BASE + k, BASE + 20) for k in (20, 21, 22)])
    database.executemany("insert into mirror_pairs values (?,?,?,?,?)",
                         [(case, BASE + k, BASE + 20, BASE + (60 - k), "SYN") for k in (20, 40)])


def _equal(case, batch, named, registered, limit, owe=False):
    expected, count = tracing._reference_anchors(case, batch, named, MAINS, registered, limit)
    actual, total = trace_windows.candidates(case, batch, named, MAINS, registered, limit, owe)
    assert total == count
    assert actual == ([] if owe and count > limit else expected)
    return [row["id"] for row in actual]


@pytest.mark.parametrize("seed", [7, 2011, 84])
def test_questions_include_all_last_credits_and_only_possible_currency_windows(database, make_case, seed):
    case, foreign = make_case("SYN primary"), make_case("SYN foreign")
    _seed(database, case, foreign, seed)
    analysis_snapshot.invalidate(case, refresh_source_index=False)
    with database.transaction():
        # Batch alone, one of several scopes, then a full refresh. Include a
        # member of a same-side group under a paired representative.
        narrow = _equal(case, 4, [], set(), 9999)
        _equal(case, 2, ["M1"], set(narrow), 9999)
        _equal(case, 7, ["M3"], set(), 1, owe=True)
        with trace_windows.drawing():
            done = set(_equal(case, 0, MAINS, set(), 5))
            _equal(case, 0, MAINS, done, 9999)
            _equal(case, 4, [], set(), 9999)
            _equal(case, 2, ["M1"], set(narrow), 9999)
            _equal(case, 0, MAINS, set(), 9999)


def test_unregistered_rows_are_read_again_when_the_ledger_or_main_set_changes(database, make_case, monkeypatch):
    case = make_case("SYN changes")
    database.executemany("""insert into flows(case_id,id,batch_id,trade_time,payer_account,payee_account,self_account,
        currency,amount) values (?,?,?,?,?,?,?,?,?)""", [
        (case, BASE, 20, "2026-01-01 00:00:00", "outside", "M1", "M1", "USD", "2.00"),
        (case, BASE + 1, 21, "2026-01-02 12:00:00", "M1", "M2", "M1", "USD", "2.00"),
    ])
    analysis_snapshot.invalidate(case, refresh_source_index=False)
    observed, original = [], trace_windows._read

    def collect(*args):
        observed.append(1)
        return original(*args)

    monkeypatch.setattr(trace_windows, "_read", collect)
    with trace_windows.drawing():
        assert _equal(case, 21, MAINS, set(), 5) == [BASE]
        assert _equal(case, 21, MAINS, {BASE}, 5) == []
        assert _equal(case, 21, MAINS, set(), 5) == [BASE]
        assert len(observed) == 1
        without = ["M1", "M3"]
        assert trace_windows.candidates(case, 21, without, without, set(), 5, False) == ([], 0)
        assert len(observed) == 2
        assert _equal(case, 21, MAINS, set(), 5) == [BASE]
        database.x("update flows set currency='EUR' where case_id=? and id=?", [case, BASE + 1])
        analysis_snapshot.invalidate(case, refresh_source_index=False)
        assert _equal(case, 21, MAINS, set(), 5) == []
        assert len(observed) == 4
    assert trace_windows._CURRENT.get() is None


def test_repeated_same_day_intervals_keep_older_credits_until_a_certain_prior_day():
    book = native.core.TraceWindows(MAINS)
    day = 86_400_000_000
    book.extend([(*row[:-1], 100, row[-1]) for row in [
        (1, "outside", "M1", "M1", "USD", -day - 1, None, None),
        (2, "outside", "M1", "M1", "USD", -day, None, None),
        (3, "outside", "M1", "M1", "USD", -1, None, None),
        (4, "outside", "M1", "M1", "EUR", 0, None, None),
        (5, "outside", "M1", "M1", "USD", 10, None, None),
        (6, "M1", "M2", "M1", "USD", 0, None, None),
        (7, "outside", "M3", "M3", "USD", 0, None, None),
        (8, "M3", "M1", "M3", "USD", 60_000_000, None, None),
    ]])
    # Include only the folded mate of the payment. An unrelated payment
    # made to this main must not qualify its own payer's account.
    book.folds([(6, 6), (9, 6)])
    book.seal()
    book.include([(9,)])
    assert set(book.questions([])) == {2, 3, 5}
    assert book.questions([]) == []


def test_amount_filter_can_never_hide_a_subset_or_a_missing_value():
    from itertools import combinations
    rng = Random(84)
    for sample in range(360):
        n = rng.randrange(1, 12)
        values = [rng.randrange(1, 480) for _ in range(n)]
        target = rng.randrange(1, 10_000)
        if sample % 2:
            target = sum(rng.sample(values, min(n, 1 + sample % 5)))
        book = native.core.TraceWindows(MAINS)
        book.extend([(1, "SYN", "M1", "M1", "CNY", 1, None, target, None)] + [
            (i+2, "M1", "M2" if i % 2 else "other", "M1", "CNY", 60_000_000 + i, None, amount, None)
            for i, amount in enumerate(values)])
        book.seal()
        possible = any(sum(subset) == target for size in range(1, 6) for subset in combinations(values, size))
        if possible:
            assert not book.impossible([1], 5)
        if target > sum(values):
            assert book.impossible([1], 5) == [1]
    for amount in (None, 0, -100, 100):
        book = native.core.TraceWindows(MAINS)
        book.extend([(1, "outside", "M1", "M1", "CNY", 1, None, 100, None),
                     (2, "M1", "M2", "M1", "CNY", 2, None, amount, None)])
        book.seal()
        assert not book.impossible([1], 5)


@pytest.mark.parametrize("event", [True, False])
def test_other_record_of_anchor_cannot_be_the_upper_bound(event):
    for linked in (False, True):
        book = native.core.TraceWindows(MAINS)
        book.extend([(1, "outside", "M1", "M1", "CNY", 1, None, 1000, None),
                     (2, "outside", "M1", "M1", "CNY", 65_000_000, None, 1000, None),
                     (3, "M1", "M2", "M1", "CNY", 121_000_000, None, 1000, None)])
        if linked:
            book.proofs(event, [(1, 1), (2, 1)])
        book.seal()
        assert book.impossible([1], 5) == ([] if linked else [1])


def test_empty_steps_keep_their_registration_reopen_after_a_change_and_respect_judgments(database, make_case):
    case = make_case("SYN sparse automatic steps")
    database.executemany("insert into main_accounts(case_id,account) values (?,?)",
                         [(case, name) for name in MAINS])
    database.executemany("""insert into flows(case_id,id,trade_time,payer_account,payee_account,self_account,currency,amount)
        values (?,?,?,?,?,?,?,?)""", [
        (case, 101, "2026-03-01 10:15:10", "X", "M1", "M1", "CNY", 100),
        (case, 102, "2026-03-01 10:16:10", "M1", "M2", "M1", "CNY", 45),
    ])
    analysis_snapshot.invalidate(case, refresh_source_index=False)
    with trace_windows.drawing():
        with database.transaction():
            assert tracing.between_mains(case, 0, MAINS) == {"added": [], "skipped": None, "remaining": 0}
            stored = database.q_raw("select anchor_id,drawn_ids,origin from trace_requests where case_id=?", [case])
            assert stored == [{"anchor_id": 101, "drawn_ids": "[]", "origin": "auto"}]
            assert trace_windows.unchanged(case, stored) == {101}
            database.x("update trace_requests set review_nonce='active' where case_id=?", [case])
            assert not trace_windows.unchanged(case, stored)
            database.x("update trace_requests set review_nonce=null where case_id=?", [case])
            tracing.record(case, 0, 101, "target", {"status": "pending", "rule": "order_unknown"})
            assert not trace_windows.unchanged(case, stored)
            database.x("delete from trace_pending where case_id=?", [case])
            database.x("""insert into trace_judgments values (?,101,'target',102,'{}','{}',current_timestamp,'dormant')""",
                       [case])
            assert not trace_windows.unchanged(case, stored)
            database.x("delete from trace_judgments where case_id=?", [case])
            database.x("delete from trace_requests where case_id=?", [case])
        with database.transaction():
            database.x("update flows set amount=100 where case_id=? and id=102", [case])
            analysis_snapshot.invalidate(case, refresh_source_index=False)
            assert tracing.between_mains(case, 0, MAINS)["added"] == [101, 102]
            assert not trace_windows.unchanged(case, stored)
        with database.transaction():
            assert trace_windows.mains(case) == MAINS
            database.x("delete from main_accounts where case_id=? and account='M1'", [case])
            assert trace_windows.mains(case) == MAINS[1:]
