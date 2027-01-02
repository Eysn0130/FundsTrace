"""The ledgers of many main accounts are read by one query, with the answers of reading each on its own."""
from collections import defaultdict
from datetime import datetime, timedelta
from functools import lru_cache

import pytest

from app import db, ledger_navigation, scoped_flows, transaction_time
from app.services import tracing

from test_scoped_flows import _fill


@lru_cache
def _alone(case_id, account, mains):
    return _ledger(case_id, account, list(mains))


def _ledger(case_id, account, mains):
    """The records of one account's own ledger that arrive there or leave for another main account, asked for alone."""
    return ledger_navigation._query(f"""select f.id,f.payer_account,f.payee_account,f.currency,f.trade_time_utc,
            cast(trade_time as varchar) _clock
        from {scoped_flows.of(case_id, [account])} f where (self_account=? or coalesce(self_account,'')='')
          and (payee_account=? or payer_account=? and payee_account in (select unnest(?::varchar[])) and payee_account<>?)
          and payer_account is distinct from payee_account and trade_time is not null
        order by trade_time,id""", [account, account, account, mains, account])


def _clock(row):
    return transaction_time.clock({**row, "trade_time": row["_clock"]})


def _steps(case_id, credits, mains):
    """``_possible_steps`` by its rule, one account and one inflow after another."""
    found = set()
    for key, credit in credits.items():
        account, at = credit["payee_account"], transaction_time.clock(credit)
        if at is None:
            continue
        first, last = tracing._may_stand(at)
        closes = None
        for row in _alone(case_id, account, tuple(mains)):
            clock = _clock(row)
            if (row["currency"] != credit["currency"] or row["id"] == key or clock < datetime.combine(first.date(), datetime.min.time())
                    or tracing._may_stand(clock)[1] < first):
                continue
            if closes and clock > closes:
                break
            if row["payer_account"] == account:
                found.add(key)
                break
            if closes is None and clock > last:
                closes = tracing._may_stand(clock)[1]
    return found


def _inflows(case_id, payments):
    """``_last_inflows`` by its rule, one payment after another."""
    found = set()
    for paid in payments:
        at, account = transaction_time.clock(paid), paid["payer_account"]
        if at is None:
            continue
        first, last = tracing._may_stand(at)
        arrived = [(_clock(row), row["id"]) for row in _alone(case_id, account, (account,)) if row["payee_account"] == account]
        before = [clock for clock, _ in arrived if clock <= last and tracing._may_stand(clock)[1] < first]
        start = datetime.combine(max(before).date(), datetime.min.time()) if before else datetime.min
        found |= {key for clock, key in arrived if start <= clock <= last}
    return found


@pytest.mark.parametrize("seed", [3, 11])
@pytest.mark.parametrize("at_once", [1, 60, 200_000])
def test_ledgers_read_together_answer_as_each_read_alone(seed, at_once, monkeypatch, make_case):
    _alone.cache_clear()
    case_id = make_case(f"SYN together {seed} {at_once}")
    ids = _fill(case_id, seed)
    with db.transaction() as con:  # Some written with an offset, some to the day, some by nobody's book.
        con.execute("update flows set trade_time_utc=trade_time-interval 8 hour,"
                    "trade_time_original=strftime(trade_time,'%Y-%m-%dT%H:%M:%S')||'+08:00',trade_time_offset='+08:00' where case_id=? and id%7=0", [case_id])
        con.execute("update flows set trade_time=date_trunc('day',trade_time) where case_id=? and id%11=0", [case_id])
        con.execute("update flows set self_account='' where case_id=? and id%5=0", [case_id])
    rows = [tracing._anchor(row) for row in db.q("select f.*,cast(trade_time as varchar) _precise_time from effective_flows_among(?,?) f",
                                               [case_id, ids])]
    accounts = sorted({row[side] for row in rows for side in ("payer_account", "payee_account") if row[side]})
    mains = accounts[::2] + accounts[1::4]
    between = [row for row in rows if row["payer_account"] in mains and row["payer_account"] != row["payee_account"]]
    credits = {int(row["id"]): row for row in rows if row["payee_account"] in mains and row["payer_account"] != row["payee_account"]
               and row["self_account"] in (None, "", row["payee_account"])}
    monkeypatch.setattr(tracing, "LEDGERS_AT_ONCE", at_once)
    asked = []
    read = scoped_flows.found_of
    monkeypatch.setattr(scoped_flows, "found_of", lambda *given: asked.append(given[1]) or read(*given))

    steps = tracing._possible_steps(case_id, credits, mains)
    assert steps == _steps(case_id, credits, mains) and steps and len(steps) < len(credits)
    first = len(asked)
    assert sorted(account for group in asked for account in group) == sorted({row["payee_account"] for row in credits.values()})
    assert first == 1 if at_once > 1000 else first > 1

    last = tracing._last_inflows(case_id, between)
    assert set(last) == _inflows(case_id, between) and last
    whole = {int(row["id"]): row for row in rows}
    assert last == {key: whole[key] for key in last}


def test_hundreds_of_main_accounts_take_one_reading(monkeypatch, make_case):
    """A payment from each of 300 accounts to the next: no query for every account."""
    case_id, count = make_case("SYN many mains"), 300
    names = [f"62229{number:011d}" for number in range(count)]
    start = datetime(2026, 1, 1, 9)
    with db.transaction() as con:
        con.executemany("insert into flows(id,case_id,batch_id,trade_no,trade_time,payer_account,payee_account,amount,currency,self_account)"
                        " values (?,?,1,?,?,?,?,1,'CNY',?)",
                        [[case_id * 1000 + place + number, case_id, f"{place + number}", start + timedelta(hours=number),
                          names[number - 1], names[number], names[own]]
                         for number in range(1, count) for place, own in ((0, number), (500, number - 1))])
    asked = defaultdict(int)
    read = db.q_raw
    monkeypatch.setattr(db, "q_raw", lambda *given: asked.__setitem__("n", asked["n"] + 1) or read(*given))
    credits = {int(row["id"]): tracing._anchor(row) for row in db.q(
        "select f.*,cast(trade_time as varchar) _precise_time from effective_flows f where case_id=? and self_account=payee_account", [case_id])}
    steps = tracing._possible_steps(case_id, credits, names)
    assert len(credits) == count - 1 and len(steps) == count - 2  # The last account pays nobody.
    assert len(tracing._last_inflows(case_id, list(credits.values()))) == count - 2
    assert asked["n"] < 15


def test_ledgers_printed_by_card_number_are_counted_too(monkeypatch, make_case):
    """A record that writes an account's card belongs to its ledger, and to the size of the group that is read at once."""
    case_id, count = make_case("SYN mains by card"), 8
    names, cards = ([f"{head}{number:011d}" for number in range(count)] for head in ("62229", "62119"))
    with db.transaction() as con:
        con.executemany("insert into card_accounts(case_id,card,account) values (?,?,?)", [[case_id, *pair] for pair in zip(cards, names)])
        con.executemany("insert into flows(id,case_id,batch_id,trade_no,trade_time,payer_account,payee_account,amount,currency,self_account)"
                        " values (?,?,1,?,?,'0000000000009999',?,1,'CNY',?)",
                        [[case_id * 1000 + number * 10 + place, case_id, f"{number}-{place}", datetime(2026, 1, 1, 9, place), card, card]
                         for number, card in enumerate(cards) for place in range(10)])
    monkeypatch.setattr(tracing, "LEDGERS_AT_ONCE", 25)
    assert tracing._together(case_id, names) == [names[at:at + 2] for at in range(0, count, 2)]
    assert tracing._together(case_id, []) == []
