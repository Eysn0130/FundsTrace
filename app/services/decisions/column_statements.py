"""The statements of a case that may speak about a column of numbers (``column_rows``), read-only.

A number's own statement is handed over only where the program itself proves it whole (``balance_chain.closed_spans``)
for ``column_rows.NEAR`` days around the row: a second equal payment may be the one that is missing. What other books write
can only take a proof away, so they are read as they are. Nothing calls this module yet.
"""
from datetime import datetime, time, timedelta
from typing import NamedTuple

from ... import balance_chain, db, scoped_flows
from .column_rows import NEAR


class Read(NamedTuple):
    statements: dict    # number or book -> [(day, other party's number or "", amount, way)]
    whole: set          # the (number, day) pairs of the rows whose number has a whole statement around that day


def _around(day):
    return [day + timedelta(days=gap) for gap in range(-NEAR, NEAR + 1)]


def _whole(case_id, currency, wanted):
    """Of (number, day) pairs those around which the number's ledger is closed and gapless."""
    wanted = sorted(wanted)
    near = timedelta(days=NEAR)
    spans = [(number, currency, datetime.combine(day - near, time.min), datetime.combine(day + near, time.max)) for number, day in wanted]
    return {pair for pair, whole in zip(wanted, balance_chain.closed_spans(case_id, spans)) if whole} if spans else set()


def _records(case_id, accounts, currency, days):
    """Every record of the case that names one of the accounts on one of the days."""
    return db.q_raw(f"""select id,self_account,payer_account,payee_account,amount,cast(trade_time as date) as day
        from {scoped_flows.of(case_id, accounts)} where currency=? and trade_time is not null
          and cast(trade_time as date) in (select unnest(?::date[])) order by id""", [currency, days])


def _line(row):
    """(day, other party, amount, way) of a record as its own book has it; a transfer to itself moves nothing there."""
    own, payer, payee = row["self_account"], row["payer_account"], row["payee_account"]
    way = None if payer == payee else "out" if payer == own else "in" if payee == own else None
    return way and (row["day"], (payee if way == "out" else payer) or "", row["amount"], way)


def read(case_id, currency, rows, *, book=None):
    """The statements about ``rows``, each (day, number, amount, way) with a ``date`` and a ``Decimal``.

    With ``book``, the account the table belongs to, also every other book's rows that name it on those days. The
    book's own statement never speaks."""
    numbers = sorted({row[1] for row in rows if row[1] and row[1] != book})
    days = sorted({near for row in rows for near in _around(row[0])})
    whole = _whole(case_id, currency, {(row[1], row[0]) for row in rows if row[1] in set(numbers)})
    spoken = {number: set() for number, _ in whole}
    for number, day in whole:
        spoken[number].update(_around(day))
    statements = {number: [] for number in spoken}
    asked = sorted({*spoken, *([book] if book else ())})
    for row in _records(case_id, asked, currency, days) if asked else ():
        own, line = row["self_account"], _line(row)
        if not own or not line or own == book:
            continue
        if own in spoken:
            if row["day"] in spoken[own]:
                statements[own].append(line)
        elif book and own not in numbers and line[1] == book:
            statements.setdefault(own, []).append(line)
    return Read(statements, whole)
