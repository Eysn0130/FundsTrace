"""Many windows of one ledger are answered from one reading of it, as each would be on its own."""
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
import random

import pytest

from app import balance_chain

OWN, KEY = "SYN-OWN", ("SYN-OWN", "CNY")
START = datetime(2026, 1, 1, 8)


def _ledger(rng, count, *, owed, flaws):
    """Records as a bank would write them, by minute, second or day, some at one time; then a few flaws."""
    balance, at, rows = Decimal(1000), START, []
    for number in range(count):
        at += timedelta(seconds=rng.choice([0, 0, 1, 20, 60, 5000, 90000]))
        amount, paying = Decimal(rng.choice([1, 1, 2, 3, 5, 8])), rng.random() < .5
        balance += amount * (-1 if paying != owed else 1)
        written = rng.choices(["second", "minute", "day"], [6, 4, 1])[0]
        rows.append(dict(id=number, amount=str(amount), balance=balance, trade_time=at, written=written, self_account=OWN, currency="CNY",
                         payer_account=OWN if paying else "SYN-OTHER", payee_account="SYN-OTHER" if paying else OWN))
    for _ in range(flaws):
        if not rows:
            break
        place = rng.randrange(len(rows))
        flaw = rng.choice(["missing", "missing", "unstated balance", "other balance", "no direction", "repeated"])
        if flaw == "missing":
            del rows[place]
        elif flaw == "unstated balance":
            rows[place]["balance"] = None
        elif flaw == "other balance":
            rows[place]["balance"] = Decimal(rng.randrange(900, 1100))
        elif flaw == "no direction":
            rows[place].update(payer_account="", payee_account="")
        else:
            rows.insert(place, {**rows[place], "id": count + _})
    for row in rows:
        if row["written"] == "day":
            row["trade_time"] = datetime.combine(row["trade_time"].date(), datetime.min.time())
        elif row["written"] == "minute":
            row["trade_time"] = row["trade_time"].replace(second=0)
    rng.shuffle(rows)  # A ledger's records of one time stand in no order of their own.
    return sorted(rows, key=lambda row: row["trade_time"])


def _reach(row):
    at = row["trade_time"]
    return at, at + {"second": timedelta(0), "minute": timedelta(seconds=59), "day": timedelta(hours=23, minutes=59, seconds=59)}[row["written"]]


def _case(seed):
    rng = random.Random(seed)
    owed = rng.random() < .3
    rows = _ledger(rng, rng.randrange(0, 40), owed=owed, flaws=rng.choice([0, 0, 1, 2, 5]))
    widths = {high - low for low, high in map(_reach, rows)}
    withheld = {row["id"] for row in rows if rng.random() < .02}
    index = ({KEY: ([row["trade_time"] for row in rows], rows)}, {(KEY, "own"): widths}, set(), withheld, _reach)
    times = [row["trade_time"] for row in rows] + [START]
    spans = []
    for _ in range(30):
        start, end = sorted(rng.choice(times) + timedelta(seconds=rng.choice([0, 0, 1, -1, 40])) for _ in range(2))
        spans.append((*KEY, start, end))
    gaps = [rng.choice(times) for _ in range(rng.choice([0, 0, 1, 3]))]
    unread = lambda number, low, high: any(low <= gap <= high for gap in gaps) and number % 3 > 0
    if rng.random() < .1:  # A ledger taken for the other kind.
        owed = not owed
    return spans, index, unread, {KEY} if owed else set()


def _answers(case):
    spans, index, unread, owed = case
    return balance_chain.broken_by_time(spans, index, unread, owed=owed)


def test_windows_of_one_ledger_answer_as_each_on_its_own(monkeypatch):
    kinds, followed = Counter(), balance_chain._Followed.whole
    for seed in range(400):
        case = _case(seed)
        given = []
        with monkeypatch.context() as patch:
            patch.setattr(balance_chain._Followed, "whole", lambda *asked: given.append(followed(*asked)) or given[-1])
            together = _answers(case)
        with monkeypatch.context() as patch:
            patch.setattr(balance_chain._Followed, "whole", lambda *_: False)
            assert together == _answers(case), seed
        kinds.update(together)
        kinds.update(f"followed {answer}" for answer in given)
    assert min(kinds[True], kinds[False], kinds["followed True"], kinds["followed False"]) > 200


def test_a_debt_read_as_money_held_lacks_a_row_in_each_window():
    """The balances rise with each payment out: kept as a debt they follow, kept as money held they do not."""
    rows = [dict(id=day, amount="5", trade_time=START + timedelta(days=day),
                 written="second", self_account=OWN, currency="CNY") for day in range(12)]
    balance = Decimal(1000)
    for row in rows:
        row["payer_account"], row["payee_account"] = (OWN, "SYN-OTHER") if row["id"] % 3 else ("SYN-OTHER", OWN)
        balance += 5 if row["id"] % 3 else -5
        row["balance"] = balance
    index = ({KEY: ([row["trade_time"] for row in rows], rows)}, {}, set(), set(), _reach)
    spans = [(*KEY, START + timedelta(days=3), START + timedelta(days=8))] * 3
    assert balance_chain.broken_by_time(spans, index, lambda *_: False, owed={KEY}) == [False] * 3
    assert balance_chain.broken_by_time(spans, index, lambda *_: False, owed=set()) == [True] * 3


def test_a_record_without_an_amount_stops_only_a_window_that_reaches_it():
    rows = [dict(id=day, amount="5", balance=Decimal(1000 - 5 * day), trade_time=START + timedelta(days=day), written="second",
                 self_account=OWN, currency="CNY", payer_account=OWN, payee_account="SYN-OTHER") for day in range(12)]
    rows[0]["amount"] = None  # As a package of an old case may hold.
    index = ({KEY: ([row["trade_time"] for row in rows], rows)}, {}, set(), set(), _reach)
    ask = lambda first: balance_chain.broken_by_time(
        [(*KEY, START + timedelta(days=first), START + timedelta(days=first + 5))] * 5, index, lambda *_: False, owed=set())
    assert ask(5) == [False] * 5
    with pytest.raises(TypeError):
        ask(1)


def test_a_row_missing_from_a_long_ledger_is_found_by_the_windows_around_it_alone():
    rows = _ledger(random.Random(1), 400, owed=False, flaws=0)
    for number, row in enumerate(rows):
        row.update(trade_time=START + timedelta(hours=number), written="second")
    balance = Decimal(1000)
    for row in rows:
        balance += Decimal(row["amount"]) * (-1 if row["payer_account"] == OWN else 1)
        row["balance"] = balance
    del rows[200]
    index = ({KEY: ([row["trade_time"] for row in rows], rows)}, {}, set(), set(), _reach)
    spans = [(*KEY, START + timedelta(hours=at), START + timedelta(hours=at + 20)) for at in range(0, 380, 5)]
    found = balance_chain.broken_by_time(spans, index, lambda *_: False, owed=set())
    assert found == [at - 1 <= 200 <= at + 21 for at in range(0, 380, 5)]


@pytest.mark.parametrize("steps,at,end", [
    ([(1, 2), (2, 3)], 1, 3), ([(2, 3), (1, 2)], 1, 3), ([(2, 3), (1, 2)], None, 3), ([(1, 2), (3, 4)], None, None),
    ([(1, 2)], 2, None), ([(1, 0), (0, 1)], 1, 1), ([(1, 0), (0, 1), (1, 0)], None, 0)])
def test_an_order_of_records_of_one_time_is_found_where_there_is_one(steps, at, end):
    assert balance_chain._walked([(Decimal(old), Decimal(new)) for old, new in steps], at) == end
