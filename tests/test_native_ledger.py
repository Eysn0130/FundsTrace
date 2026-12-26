"""Each row's balance change against a plain rereading of its whole ledger, with the Rust module and without it."""
from datetime import datetime, timedelta
from decimal import localcontext
import os
import random
import time

import pytest

from app import native, source_ledger
from app.money import money_decimal

try:
    from app import _native as rust
except ImportError:
    if os.environ.get(native.SETTING) == "1":
        raise
    rust = None


@pytest.fixture(params=["python", pytest.param("rust", marks=pytest.mark.skipif(
    rust is None, reason="run scripts/build_native.py first"))])
def either(request, monkeypatch):
    monkeypatch.setattr(source_ledger, "_native", rust if request.param == "rust" else None)
    return request.param


def reread(target, group, *, unlocated=False):
    """The balance change as defined: every question asked of the whole ledger again."""
    e = target["evidence"]
    row = e["row"]
    result = {"status": "unknown", "difference": None, "before": None, "after": row["balance"],
              "basis": None, "reason": None, "source_id": target["source_id"], "previous_source_row": None}
    if e["direction"] == "unknown":
        return {**result, "reason": "direction_unknown"}
    if not e["source_currency"]:
        return {**result, "reason": "currency_unknown"}
    if row["balance"] is None:
        return {**result, "reason": "balance_missing"}
    if e["balance_before"] is not None:
        delta = money_decimal(row["balance"]) - money_decimal(e["balance_before"])
        return {**result, "status": "observed", "difference": format(delta, ".2f"),
                "before": e["balance_before"], "basis": "same_entry_source_balances"}
    if unlocated or any(item["evidence"]["kind"] == "context" for item in group):
        return {**result, "reason": "unlocated_source_record"}
    if not row["trade_time"] or any(not item["evidence"]["row"]["trade_time"] for item in group):
        return {**result, "reason": "unlocated_source_record"}
    if len({bool(item["evidence"]["row"]["trade_time_utc"]) for item in group}) != 1:
        return {**result, "reason": "time_basis_incomparable"}

    def clock(item):
        source = item["evidence"]["row"]
        return datetime.fromisoformat(source["trade_time_utc"] or source["trade_time"])
    stamp = clock(target)
    if len([item for item in group if clock(item) == stamp]) != 1:
        return {**result, "reason": "posting_order_unknown"}
    earlier = [item for item in group if clock(item) < stamp]
    if not earlier:
        return {**result, "reason": "no_preceding_source_balance"}
    latest = max(map(clock, earlier))
    previous = [item for item in earlier if clock(item) == latest]
    if len(previous) != 1:
        return {**result, "reason": "posting_order_unknown"}
    before = previous[0]["evidence"]["row"]["balance"]
    if before is None:
        return {**result, "reason": "preceding_balance_missing"}
    with localcontext() as context:
        context.prec = 50
        delta = money_decimal(row["balance"]) - money_decimal(before)
    return {**result, "status": "observed", "difference": format(delta, ".2f"), "before": before,
            "basis": "unique_preceding_source_time", "previous_source_row": previous[0]["source_row"]}


def posting(number, stamp, balance="1.00", *, utc=None, **evidence):
    return {"source_id": "SYN", "source_row": number, "evidence": {
        "kind": "financial", "direction": "in", "source_currency": "CNY", "balance_before": None, **evidence,
        "row": {"balance": balance, "trade_time": stamp, "trade_time_utc": utc}}}


@pytest.mark.parametrize("seed", range(40))
def test_balance_change_equals_rereading_the_ledger(either, seed):
    rng = random.Random(seed)
    base, rows = datetime(2024, 2, 28, 23, 59, 50), []
    zoned, spread = rng.random() < .3, rng.choice((5, 40, 100_000))
    for number in range(rng.randrange(1, 45)):
        stamp = base + timedelta(seconds=rng.randrange(spread), microseconds=rng.choice((0, 0, 0, 500_000, 1)))
        text = stamp.isoformat(sep=rng.choice(" T"))
        rows.append(posting(rng.choice((number, number, 3)), text, rng.choice((None, "0.00", "7.10", "7.10", "-3.55", "99999999999999.99")),
                            utc=text if zoned else None, direction=rng.choice(("in", "out", "in", "unknown")),
                            source_currency=rng.choice(("CNY", "CNY", "USD", None)),
                            balance_before=rng.choice((None, None, None, "4.00"))))
    if seed % 8 == 1:
        rng.choice(rows)["evidence"]["kind"] = "context"
    if seed % 8 == 2:
        rng.choice(rows)["evidence"]["row"]["trade_time"] = None
    if seed % 8 == 3:
        rng.choice(rows)["evidence"]["row"]["trade_time_utc"] = "2024-02-28 12:00:00"
    book = source_ledger.Book(rows)
    # Another copy of a held row, the same instant spelled otherwise, and a time no row holds.
    outside = [posting(900, rng.choice(rows)["evidence"]["row"]["trade_time"]), posting(901, "2024-02-28T23:59:50.000000"),
               posting(902, "2031-01-01 00:00:00")]
    for row in rows + outside:
        for unlocated in (False, True):
            expected = reread(row, rows, unlocated=unlocated)
            assert source_ledger._balance_change(row, book, unlocated=unlocated) == expected
            assert source_ledger._balance_change(row, rows, unlocated=unlocated) == expected
    for row in rows:
        assert book.at(row["source_row"]) is next(item for item in rows if item["source_row"] == row["source_row"])


@pytest.mark.parametrize("clocks", [
    [], ["2024-01-01 00:00:00"], ["2024-02-29 00:00:00", "2024-02-28 23:59:59.999999", "2024-03-01 00:00:00"],
    ["2024-01-01 00:00:00", "2024-01-01T00:00:00", "2024-01-01 00:00:01"],
    ["2024-01-01", "2024-01-01 00:00:00.5", "20240102T010203", "2024-01-01 00:00"],
    ["0001-01-01 00:00:00", "9999-12-31 23:59:59.999999"],
    ["2023-02-29 00:00:00"], ["1900-02-29 00:00:00"], ["2024-13-01 00:00:00"], ["2024-01-01 24:00:00"], ["2024-01-01 00:00:60"],
    ["0000-01-01 00:00:00"], ["2024-04-31 00:00:00"], ["２０２４-01-01 00:00:00"], [""], ["2024-01-01 00:00:00", None]])
def test_every_spelling_gives_the_defined_answer(either, clocks, monkeypatch):
    def answer(module):
        monkeypatch.setattr(source_ledger, "_native", module)
        try:
            return source_ledger.preceding_postings(clocks)
        except (TypeError, ValueError) as error:
            return type(error), str(error)
    chosen = source_ledger._native
    expected = answer(None)
    assert answer(chosen) == expected
    if isinstance(expected, list):
        stamps = [datetime.fromisoformat(clock) for clock in clocks]
        for stamp, found in zip(stamps, expected):
            latest = max((other for other in stamps if other < stamp), default=None)
            assert found == (source_ledger.ORDER_UNKNOWN if stamps.count(stamp) > 1 or stamps.count(latest) > 1
                             else source_ledger.NONE_BEFORE if latest is None else stamps.index(latest))


@pytest.mark.skipif(rust is None, reason="run scripts/build_native.py first")
@pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")
def test_refused_memory_is_declined():
    """One refused allocation while the answer is handed to Python leaves the input to Python, whatever PyO3 does."""
    memory = pytest.importorskip("_testcapi")
    clocks = [str(datetime(2024, 1, 1) + timedelta(seconds=number)) for number in range(2000)]
    refused = 0
    for start in range(0, 1500, 50):
        memory.set_nomemory(start, start + 1)
        try:
            rust.preceding_postings(clocks)
        except (rust.Declined, MemoryError):
            refused += 1
        finally:
            memory.remove_mem_hooks()
    assert refused


def test_a_ledger_of_100_000_rows_is_read_once(either, monkeypatch):
    base = datetime(2020, 1, 1)
    rows = [posting(number, str(base + timedelta(seconds=7 * number)), f"{number}.00") for number in range(100_000)]
    book, calls, ordered = source_ledger.Book(rows), [], source_ledger.preceding_postings
    monkeypatch.setattr(source_ledger, "preceding_postings", lambda clocks: calls.append(len(clocks)) or ordered(clocks))
    started = time.process_time()
    changes = [source_ledger._balance_change(row, book) for row in rows]
    assert time.process_time() - started < 30  # Rereading the ledger for each row takes hours.
    assert calls == [100_000]
    assert changes[0]["reason"] == "no_preceding_source_balance"
    assert all(change["difference"] == "1.00" and change["previous_source_row"] == number
               for number, change in enumerate(changes[1:]))
