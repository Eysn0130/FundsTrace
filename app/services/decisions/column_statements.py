"""The statements of a case that may speak about a column of numbers (``column_facts``), read-only.

Only days the program itself proves whole are handed over (``balance_chain.closed_spans``): the row that would refute
an answer may be the one that is missing. A row of the list whose number has no whole statement on its day is left
out of the comparison and counted, never taken as missing there. Nothing calls this module yet.
"""
from datetime import datetime, time
from typing import NamedTuple

from ... import balance_chain, db, scoped_flows


class Read(NamedTuple):
    rows: list          # the rows of the list whose number has a whole statement on that day
    left_out: int       # the others
    statements: dict    # number or book -> [(day, other party's number or "", amount, way)], whole days only


def _whole_days(case_id, currency, wanted):
    """Of (number, day) pairs those on which the number's ledger is closed and gapless."""
    wanted = sorted(wanted)
    spans = [(number, currency, datetime.combine(day, time.min), datetime.combine(day, time.max)) for number, day in wanted]
    return {pair for pair, whole in zip(wanted, balance_chain.closed_spans(case_id, spans)) if whole} if spans else set()


def _records(case_id, accounts, currency, days):
    """Every record of the case that names one of the accounts on one of the days."""
    return db.q_raw(f"""select id,self_account,payer_account,payee_account,amount,cast(trade_time as date) as day
        from {scoped_flows.of(case_id, accounts)} where currency=? and trade_time is not null
          and cast(trade_time as date) in (select unnest(?::date[])) order by id""", [currency, days])


def _lines(records, whole):
    """The statement lines of the whole days. A transfer of a book to itself moves nothing there and is left out."""
    statements = {number: [] for number, _ in whole}
    for row in records:
        own = row["self_account"]
        if (own, row["day"]) in whole and row["payer_account"] != row["payee_account"]:
            way = "out" if row["payer_account"] == own else "in" if row["payee_account"] == own else None
            if way:
                other = row["payee_account" if way == "out" else "payer_account"] or ""
                statements[own].append((row["day"], other, row["amount"], way))
    return statements


def read(case_id, currency, rows, *, others=False, without=()):
    """The whole statements about ``rows``, each (day, number, amount, way) with a ``date`` and a ``Decimal``.

    With ``others`` also those of the books that name a listed number on one of the days. ``without`` holds the
    accounts that are not to speak, as the book the column stands in. ``column_facts.party`` takes the rows returned
    here; ``listed`` takes the whole list, since a book beside it may speak for a number that has no statement."""
    numbers = sorted({row[1] for row in rows if row[1]} - set(without))
    days = sorted({row[0] for row in rows})
    records = _records(case_id, numbers, currency, days) if numbers else []
    listed = set(numbers)
    wanted = {(row[1], row[0]) for row in rows if row[1] in listed}
    if others:
        wanted |= {(row["self_account"], row["day"]) for row in records
                   if row["self_account"] and row["self_account"] not in listed and row["self_account"] not in without}
    whole = _whole_days(case_id, currency, wanted)
    beside = sorted({number for number, _ in whole} - listed)
    if beside:  # A book beside the list is read whole too: its rows with other parties may contradict.
        known = {row["id"] for row in records}
        records = [*records, *(row for row in _records(case_id, beside, currency, days) if row["id"] not in known)]
    kept = [row for row in rows if (row[1], row[0]) in whole]
    return Read(kept, len(rows) - len(kept), _lines(records, whole))
