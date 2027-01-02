"""The last microsecond of a recorded day or minute is still inside the interval."""
from datetime import datetime, timedelta

import pytest

from app import interval_walk
from app.services import import_reprints


@pytest.mark.parametrize("year", [2031, 9999])
def test_last_day_and_minute_keep_opposite_postings_on_their_own_clock(year, database, make_case):
    cid = int(make_case())
    date = f"{year}-12-31 "
    plan = {"records": [{"member_path": "one.csv"}] * 2}
    incoming = {"trade_time": date + "23:59:59.999999", "amount": "1.00", "currency": "CNY",
                "self_account": "SYN-A", "payer_account": "SYN-B", "payee_account": "SYN-A"}
    for clock in ("00:00:00", "23:59:00", "23:58:00"):
        paid = dict(incoming, trade_time=date + clock, payer_account="SYN-A", payee_account="SYN-B")
        for other in (incoming, dict(incoming, currency="USD"), dict(incoming, trade_time_utc=incoming["trade_time"])):
            actual = import_reprints._turned_back(cid, plan, {1: paid, 2: other}, [1])
            assert actual == ({1} if other is incoming and clock != "23:58:00" else set())
    if year < 9999:
        after = dict(incoming, trade_time=f"{year + 1}-01-01 00:00:00")
        for clock in ("00:00:00", "23:59:00"):
            assert not import_reprints._turned_back(cid, plan, {1: dict(paid, trade_time=date + clock), 2: after}, [1])


def test_last_calendar_day_and_first_and_last_minutes_can_be_queried_together(database, make_case):
    cid = int(make_case())
    start = datetime(9999, 12, 31)
    windows = [interval_walk.span(start, True), interval_walk.span(start, False),
               interval_walk.span(datetime.max, False)]
    keys = {("SYN-A", "CNY", False, lo, hi) for lo, hi in windows}
    assert len(keys) == 3 and set(interval_walk.read(cid, keys)) == keys
    assert windows[1] == (start, start + timedelta(minutes=1))
