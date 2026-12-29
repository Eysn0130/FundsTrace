"""The automatic reader substitutes only the ranges the rule would read.

The oracle asks the existing SQL ledger for the rows, includes competitors
from other ledgers, then runs the very same public verification and undo.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from random import Random

import pytest

from app import analysis_snapshot, ledger_navigation as nav, native, trace_navigation, transaction_time
from app.services import trace_windows, tracing

pytestmark = pytest.mark.skipif(native.core is None, reason="build the Rust trace windows")
MAINS = ["A", "B", "C"]
START = datetime(2038, 12, 29, 13, 5, 2, 140300)


def _store(database, cid, rows):
    database.executemany("""insert into flows(case_id,id,payer_account,payee_account,self_account,
        currency,trade_time,trade_time_utc,amount,balance)
        values (?,?,?,?,?,?,?,?,?,?)""", [(cid, *row) for row in rows])
    database.executemany("insert into main_accounts(case_id,account) values (?,?)", [(cid, key) for key in MAINS])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)


@contextmanager
def _reader(cid, anchor):
    with trace_windows.drawing():
        current = trace_windows._binding(cid, MAINS)
        current["book"] = trace_windows._read(cid, MAINS)
        with trace_windows.automatic(cid, "A", anchor, "target"):
            assert trace_navigation.current(cid, "A") is current
            yield trace_navigation.OwnLedger(current["book"], cid, "A", anchor)
    assert trace_navigation.current(cid) is None


def _anchor(database, case):
    [row] = database.q("""select f.*,cast(trade_time as varchar) _precise_time from effective_flows_among(?,[1]) f""",
                       [case])
    return tracing._anchor(row)


def _keys(rows):
    return [(int(r["id"]), transaction_time.clock(r), transaction_time.basis(r), Decimal(r["amount"])
             if r.get("amount") is not None else None, r.get("currency"), r.get("payer_account"), r.get("payee_account"))
            for r in rows]


def _outcome(decision):
    return ({k: v for k, v in decision.items() if k not in ("rows", "candidates")},
            _keys(decision["rows"]), _keys(decision["candidates"]))


@pytest.mark.parametrize("seed", [16, 883])
def test_all_own_ranges_and_opposing_rows_match_even_when_the_account_is_large(database, make_case, seed):
    rng = Random(seed)
    case = make_case("SYN complete ledger")
    other = make_case("SYN unrelated")
    start = START
    rows = [(1, "X", "A", "A", "CNY", start, None, "100.00", "150.00")]
    for i in range(2, 354):
        their = rng.choice([None, "", "B", "C", "X", "Y", "Z"])
        payer, payee = rng.choice([("A", their), (their, "A"), ("B", "C"), ("A", "A")])
        owner = rng.choice(["A", payer, payee, None, "", "Q"])
        at = start + timedelta(seconds=rng.randrange(-150, 150))
        if i % 9 == 0:
            at = start
        rows.append((i, payer, payee, owner, rng.choice(["CNY", "CNY", "USD", None]),
                     at if i % 23 else None, at if i % 13 == 0 else None,
                     rng.choice(["5.00", "12.34", None]), None))
    _store(database, case, rows)
    _store(database, other, [(355, "A", "B", "A", "CNY", start, None, "5.00", None)])
    database.executemany("insert into same_side_folds values(?,?,?)", [(case, i, 1) for i in (1, 2, 3)])
    database.executemany("insert into mirror_pairs values(?,?,?,?,?)", [(case, 4, 4, 6, "mutual_group"),
                                                                        (case, 6, 4, 4, "mutual_group")])
    database.executemany("""insert into event_members(case_id,flow_id,event_id,status,reason)
        values(?,?,?,'confirmed','SYN')""", [(case, i, "SYN-event") for i in (1, 9, 11)])
    anchor = _anchor(database, case)
    with database.transaction(), nav.one_reading(), _reader(case, anchor) as index:
        for op, order, limit, other_unit in [(">=", "asc", None, False), ("<", "desc", 17, False),
                                            ("<=", "desc", None, True), (">", "asc", 1, True)]:
            params = dict(until=start + timedelta(seconds=95 if op.startswith(">") else -95),
                          order=order, limit=limit, other_currency=other_unit, full=True)
            for kind in ("in", "out", "any"):
                expected = nav._ledger_records(case, "A", anchor, kind, op, start, **params)
                actual = index.records(kind, op, start, **params)
                assert _keys(expected) == _keys(actual)
        for amount in (None, "5.00"):
            for start_date in (start, None):
                reported = nav._other_ledger_rows(case, "A", anchor, start_date, None, [1], amount)
                listed = index.opposing(start_date, None, [1], amount)
                assert {r["id"] for r in listed} == {r["id"] for r in reported}
        with trace_windows.automatic(case, "B", {"self_account": "B"}, "source"):
            assert trace_navigation.current(case, "B") is None


@pytest.mark.parametrize("change", [
    "exact", "several", "split", "nearby", "blank_other", "zone", "untimed", "other_currency",
    "reverse_competition", "same_second", "date_only", "later_boundary", "same_ledger_tie",
])
def test_every_automatic_outcome_matches_the_independent_reader(database, make_case, change):
    cid = make_case("SYN source of step")
    seconds = lambda s: START + timedelta(seconds=s)
    rows = [(1, "X", "A", "A", "CNY", START, None, 103, 103),
            (2, "A", "B", "A", "CNY", seconds(8), None, 103, 0),
            (3, "Y", "A", "A", "CNY", seconds(60), None, 10, 10)]
    if change == "several":
        rows.append((4, "A", "C", "A", "CNY", seconds(45), None, 103, None))
    if change == "split":
        rows[1] = (2, "A", "B", "A", "CNY", seconds(7), None, 43, 60)
        rows.append((4, "A", "C", "A", "CNY", seconds(10), None, 60, 0))
    if change in ("nearby", "blank_other", "untimed", "other_currency"):
        rows.append((4, "A", "Z", "" if change == "blank_other" else "Z",
                     "USD" if change == "other_currency" else "CNY", None if change == "untimed" else seconds(3),
                     None, 99, None))
    if change == "zone":
        rows.append((4, "A", "C", "A", "CNY", seconds(12), seconds(12), 36, None))
    if change == "reverse_competition":
        rows.append((4, "Z", "A", "A", "CNY", seconds(-9), None, 103, None))
    if change in ("same_second", "later_boundary", "date_only"):
        when = {"same_second": START, "later_boundary": seconds(60), "date_only": datetime(2038, 12, 29)}[change]
        rows[1] = (2, "A", "B", "A", "CNY", when, None, 103, 0)
    if change == "same_ledger_tie":
        rows.append((4, "B", "A", "A", "CNY", START, None, 5, None))
    _store(database, cid, rows)
    with database.transaction():
        question = _anchor(database, cid)
        reference = nav.proven(cid, "A", question, "target")
        with _reader(cid, question) as ledger:
            indexed = nav.proven(cid, "A", question, "target")
            assert _outcome(indexed) == _outcome(reference)
            if indexed["status"] == "proven" or tracing._barred(indexed):
                assert not ledger.book.impossible([1], nav.EXACT_SUM_LIMIT)
    if change in ("exact", "split"):
        assert reference["status"] == "proven"


@pytest.mark.parametrize("precision", [4, 28])
@pytest.mark.parametrize("amount", ["12345.67", "9999999999999999.99"])
def test_a_competing_record_survives_low_decimal_precision(database, make_case, amount, precision):
    from decimal import localcontext
    from app.money import money_cents
    cid = make_case("SYN opposing amounts are exact")
    rows = [
        (1, "X", "A", "A", "CNY", START, None, amount, amount),
        (2, "A", "B", "A", "CNY", START + timedelta(seconds=8), None, amount, "0.00"),
        (3, "Y", "A", "A", "CNY", START + timedelta(seconds=60), None, "10.00", "10.00"),
        (4, "Z", "A", "Z", "CNY", START - timedelta(hours=1), None, amount, None),
        (5, "W", "A", "W", "CNY", START - timedelta(hours=1), None,
         "12345.66" if amount == "12345.67" else "9999999999999999.98", None),
    ]
    _store(database, cid, rows)
    with database.transaction():
        question = _anchor(database, cid)
        control = nav.proven(cid, "A", question, "target")
        assert control["note"] == nav.OTHER_LEDGER and control["status"] != "proven"
        with _reader(cid, question) as ledger, localcontext() as ctx:
            ctx.prec = precision
            assert money_cents(amount) == int(amount.replace(".", ""))
            assert {int(r["id"]) for r in ledger.opposing(None, None, [1], amount)} == {4}
            assert _outcome(nav.proven(cid, "A", question, "target")) == _outcome(control)
