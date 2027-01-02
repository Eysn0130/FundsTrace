"""Thousands of equal records in one minute (a payroll, a till): which inflows start a step is read once for each moment."""
from datetime import datetime, time as clock_time, timedelta
from random import Random
import time

import pytest

from app.services import tracing

A, B, C = "SYN-A", "SYN-B", "SYN-C"
DAY = datetime(2026, 5, 19)


@pytest.fixture
def read(monkeypatch):
    """The two readings over given records of A's ledger, without a database."""
    def steps(rows):
        ledger = [{**row, "self_account": A} for row in rows]
        monkeypatch.setattr(tracing.scoped_flows, "found_of", lambda case_id, accounts, queries: [dict(row) for row in ledger])
        return tracing._possible_steps(1, {row["id"]: row for row in rows if row["payee_account"] == A}, [A, B])

    def last(rows):
        inflows = [{**row, "_precise_time": row["trade_time"]} for row in rows if row["payee_account"] == A]
        monkeypatch.setattr(tracing.scoped_flows, "found_of", lambda case_id, accounts, queries: [dict(row) for row in inflows])
        monkeypatch.setattr(tracing.db, "q", lambda sql, params: [dict(row) for row in inflows if row["id"] in params[1]])
        return set(tracing._last_inflows(1, [row for row in rows if row["payer_account"] == A]))
    return steps, last


def flow(number, stamp, way, currency="CNY"):
    payer, payee = (C, A) if way == "in" else (A, B)
    return {"id": number, "trade_time": stamp, "trade_time_utc": None, "currency": currency, "payer_account": payer, "payee_account": payee}


def stands(row):
    """The first and last moment of a record, as its minute or, without a time of day, its day."""
    at = row["trade_time"]
    if at.time() == clock_time.min:
        return at, datetime.combine(at.date(), clock_time.max)
    return at.replace(second=0), at.replace(second=59, microsecond=999_999)


def plain_steps(rows):
    """The rule of _possible_steps for one inflow after the other, each with all the records."""
    found, ordered = set(), sorted(rows, key=lambda row: (row["trade_time"], row["id"]))
    for credit in rows:
        if credit["payee_account"] != A:
            continue
        first, last = stands(credit)
        same = [row for row in ordered if row["currency"] == credit["currency"] and row["id"] != credit["id"]
                and row["trade_time"] >= datetime.combine(first.date(), clock_time.min) and stands(row)[1] >= first]
        closes = next((stands(row)[1] for row in same if row["payee_account"] == A and row["trade_time"] > last), datetime.max)
        if any(row["payer_account"] == A and row["trade_time"] <= closes for row in same):
            found.add(credit["id"])
    return found


def plain_last(rows):
    found, inflows = set(), [row for row in rows if row["payee_account"] == A]
    for payment in rows:
        if payment["payer_account"] != A:
            continue
        first, last = stands(payment)
        before = [row["trade_time"] for row in inflows if row["trade_time"] <= last and stands(row)[1] < first]
        start = datetime.combine(max(before).date(), clock_time.min) if before else datetime.min
        found |= {row["id"] for row in inflows if start <= row["trade_time"] <= last}
    return found


def test_the_answer_is_that_of_every_record_read_on_its_own(read):
    steps, last = read
    some = none = 0
    for seed in range(400):
        draw = Random(seed)
        rows = [flow(number, DAY + timedelta(days=draw.randint(0, 2), **({} if draw.random() < .15 else {
            "hours": 9, "minutes": draw.randint(0, 4), "seconds": draw.choice([0, 0, 20, 59])})),
            draw.choice(["in", "in", "out"]), draw.choice(["CNY", "CNY", "USD"])) for number in range(1, draw.randint(3, 14))]
        found = steps(rows)
        assert found == plain_steps(rows) and last(rows) == plain_last(rows), seed
        some, none = some + len(found), none + sum(row["payee_account"] == A for row in rows) - len(found)
    assert some > 200 and none > 200


@pytest.mark.parametrize("spread", [False, True])
@pytest.mark.parametrize("paid", [False, True])
def test_thousands_of_equal_records_take_seconds(read, spread, paid):
    steps, last = read
    at = lambda number: DAY + (timedelta(seconds=1 + 4 * number) if spread else timedelta(hours=10))
    rows = [flow(number, at(number), "in") for number in range(1, 20_001)]
    rows += [flow(20_000 + number, at(number), "out") for number in range(1, 5_001)] if paid else []
    start = time.perf_counter()
    found, before = steps(rows), last(rows)
    assert time.perf_counter() - start < 15
    assert bool(found) == bool(before) == paid
