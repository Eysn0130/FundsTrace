"""Indexed reading of a refresh's committed, explicit own-ledger steps.

The caller rechecks case instance, ledger generation and declared main
accounts after every lock handoff. Only raw evidence is retained. A
judgment, a verification or an authorization never comes from this cache.
"""
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta

from .money import money_cents

_ACTIVE = ContextVar("automatic_ledger_read", default=None)
_EPOCH = datetime(1970, 1, 1)
_US = timedelta(microseconds=1)
_DAY = timedelta(days=1)


def _us(at):
    return (at - _EPOCH) // _US if at is not None else None


def _text(at):
    return (_EPOCH + timedelta(microseconds=at)).isoformat(sep=" ") if at is not None else None


def _money(amount):
    if amount is None:
        return None
    base, cents = divmod(abs(amount), 100)
    return f"{'-' if amount < 0 else ''}{base}.{cents:02}"


@contextmanager
def reading(case_id, account, scope):
    token = _ACTIVE.set((case_id, account, scope))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def current(case_id, account=None):
    state = _ACTIVE.get()
    if state and case_id == state[0] and (account is None or account == state[1]):
        return state[2]
    return None


def remembered(scope, name, key, read, *, limit):
    pool = scope.setdefault(name, OrderedDict())
    if key in pool:
        pool.move_to_end(key)
        return pool[key]
    result = read()
    if name == "members":
        from .balance_chain import _MEMBER_BYTES
        size = getattr(result, "retained_bytes", 0)
        if size > _MEMBER_BYTES:
            return result
        remaining = _MEMBER_BYTES - sum(getattr(value, "retained_bytes", 0) for value in pool.values())
        while pool and remaining < size:
            _, expired = pool.popitem(last=False)
            remaining += getattr(expired, "retained_bytes", 0)
    pool[key] = result
    while len(pool) > limit:
        pool.popitem(last=False)
    return result


def time_evidence(scope, case_id, ids, read):
    locators = scope.setdefault("times", {})
    requested = set(map(int, ids))
    if not requested:
        return {}
    missing = requested.difference(locators)
    if missing:
        if not locators:
            missing.update(scope["book"].coarse() or ())
        if len(missing) + len(locators) > 98_304:
            locators.clear()
            missing.update(requested)
        fresh = read(case_id, missing)
        if len(missing) > 98_304:
            return {key: fresh[key] for key in requested if key in fresh}
        locators.update((key, fresh.get(key)) for key in missing)
    return {key: locators[key] for key in requested if locators[key] is not None}


class OwnLedger:
    """Same set, boundaries and ordering as ledger_navigation._ledger_records.
    Only automatic steps use these compact rows. A manual review always
    gets full display rows, and adoption rereads the actual original.
    """
    def __init__(self, book, case_id, account, anchor):
        self.book, self.case_id, self.account = book, case_id, account
        self.anchor, self.currency = anchor, anchor.get("currency") or ""
        self.others = self
        self.mixed = book.mixed(account, anchor.get("trade_time_utc") is not None, None, None)

    def records(self, kind, comparison, at, *, until=None, order="asc", limit=None, other_currency=False, full=False):
        start = _us(at)
        upper = _us(until)
        if comparison in ("<", "<="):
            low, high = upper, (start - 1 if start is not None and comparison == "<" else start)
        elif comparison in (">", ">="):
            low, high = (start + 1 if start is not None and comparison == ">" else start), upper
        else:
            raise ValueError("Unknown time comparison")
        rows = self.book.records(self.account, int(self.anchor["id"]), self.currency,
                                 {"any": 0, "in": 1, "out": 2}[kind], other_currency,
                                 (low, high, order == "desc", limit or None))
        result = []
        for key, clock, utc, cents, unit, payer, payee in rows:
            stamp = _text(clock)
            result.append({"id": key, "trade_time": stamp, "trade_time_utc": stamp if utc else None,
                           "amount": _money(cents), "currency": unit, "self_account": self.account,
                           "payer_account": payer, "payee_account": payee})
        return result

    def opposing(self, low, high, shown, amount):
        start = (low - _EPOCH) // _DAY - 2 if low is not None and low.year > 1 else None
        end = (high - _EPOCH) // _DAY + 2 if high is not None and high.year < 9999 else None
        magnitude = None if amount is None else money_cents(amount)
        return [{"id": key, "stamp": _text(stamp), "trade_time_utc": _text(stamp) if utc else None}
                for key, stamp, utc in self.book.opponents(self.account, self.currency, (start, end), magnitude,
                                                          list(map(int, shown)))]
