"""Version and scope for verifying a principal paid again beside repeated returns.

This reading depends on actual posting evidence. The ordinary amount-sign
reading and earlier receipts keep their old identities. A prepared request
without this additional reading is compared on the old path before booking.
"""
from bisect import bisect_left
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar

# v4 also checks a numbered return on a two-ended statement and records
# the two originals needed to recognize a later print of either row.
# v6 tests every comparable clock and posting position, using whole
# printed intervals and a separately identified account book.
VERSION = 6
POLICY = f"return-interval-v{VERSION}"
PREVIOUS = "return-interval-v1"
RECEIPT_KEY = "return_interval"
PLAN_FLAG = "_read_return_interval"
REPREVIEW = "return_interval_repreview"
REPREVIEW_MESSAGE = "冲正和再次收付的核对结果与旧预览不同。请按同一原件重新预览后确认。"
LABEL = "冲正与再次收付的余额核对"
CONFLICT = "同一账卡的重复表区列出了相同的收付和冲正，但后续余额不一致。请核对此笔是否再次收付。"

_ACTIVE = ContextVar("read_return_interval", default=True)
_USED = ContextVar("return_interval_receipt", default=None)


def active():
    return _ACTIVE.get()


def version():
    """True selects the current reading. An integer pins an earlier one."""
    mark = active()
    return VERSION if mark is True else mark


def saved(version):
    if type(version) is not int or not 1 <= version <= VERSION:
        return False
    return True if version == VERSION else version


def policy(mark):
    if mark is True:
        return POLICY
    if type(mark) is int and 1 <= mark < VERSION:
        return f"return-interval-v{mark}"
    raise ValueError("unknown retry interval reading")


@contextmanager
def reading(enabled):
    if enabled is None:
        yield
        return
    token = _ACTIVE.set(True if enabled is True else saved(enabled))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


@contextmanager
def recording():
    flag = [False]
    token = _USED.set(flag)
    try:
        yield flag
    finally:
        _USED.reset(token)


def observed():
    flag = _USED.get()
    if flag is not None:
        flag[0] = active()


class Evidence:
    """Sparse extra evidence from the first pass of one table import (v3).

    The ordinary sign facts omit rows which could not be read at all, and
    retain only the selected account when the original names several. These
    cells can prevent a proof, never supply a posting or a boundary balance.
    """
    def __init__(self, hours):
        from . import table_import

        self.hours = hours
        self.gaps = []
        self._region = None
        self._source = table_import

    def observe(self, region, index, headings, row, candidates, mode, fact, disposition, details):
        source = self._source

        def numbers(field):
            return {value for item in candidates.get(field, ())
                    if (value := source._text(source._value(row, item)).strip())}

        if fact is None:
            if disposition == "unresolved":
                # A damaged amount, for example, does not damage an explicit
                # account on the same row. Missing identity remains a wildcard.
                accounts = ((numbers("payer_account") or {""}) | (numbers("payee_account") or {""})
                            if mode == "A" else numbers("self_account") or numbers("self_card") or {""})
                currency = source._asked_currency(row, candidates).get(source.table_amount_sign.CURRENCY_FIELD, "")
                self.gaps.append(((region[0], index), accounts, currency))
            return
        if "ends" in fact:
            return
        if region != self._region:
            from .services.import_posting_overlap import _OWN_BANK_HEADINGS

            self._region = region
            self._banks = [i for i, name in enumerate(headings) if source._norm(name) in _OWN_BANK_HEADINGS]
        if self._banks:
            fact["interval_banks"] = tuple(text for i in self._banks if i < len(row)
                                           and (text := source._text(row[i]).strip()))
        if source.identity_complement.CONFLICT_FIELD in details:
            alternatives = numbers("self_account") - {fact["own"]}
            if alternatives:
                fact["interval_alternatives"] = alternatives
        if "currency" in details.get("validation_issues", ""):
            fact["interval_currency_conflict"] = True


def _stamp(key, time, day, seconds, hours):
    """An ISO prefix covers the whole printed unit, including the last second."""
    if not time:
        return ""
    if day:
        hour = hours.get(key)
        return time[:10] if hour is None else f"{time[:10]} {hour:02d}"
    if time.endswith(":00") and not seconds:
        return time[:16]
    return time


def clock(f, hours):
    return _stamp((f["path"], f["row"]), None if f.get("utc") else f["time"],
                  f["midnight"], f.get("interval_seconds"), hours)


def competitors(intervals, facts, endpoints, unlocated, evidence, subaccount):
    """Return physical anchors whose proposed interval is not isolated (v3).

    One invocation sees one workbook. Physical identity always includes the
    sheet, even when two accounts have postings on the same row number.
    Never extend a positive proof or match a pair by a shared serial.
    """
    from .account_keys import full_number, partial_number
    from .table_import import _ISO_CURRENCIES

    def key(f):
        return f["path"], f["row"]

    hours = evidence.hours if evidence is not None else {}

    # Only a *complete*, independently proved repetition of the same interval
    # can exempt its participants. A single similar cell or posting cannot.
    copies = defaultdict(set)
    accounts, card_books = set(), set()
    for left, run, right, signature in intervals:
        own = full_number(run[0]["own"])
        accounts.add(own)
        if run[0]["own"] == run[0]["card"]:
            card_books.add(own)
        for f in (*left, *run, *right):
            copies[key(f)].add(signature)

    # Cards can appear alone on the next sheet. An explicit different own
    # account, even on the same card, is never an alias of this one.
    cards = defaultdict(set)
    for f in facts:
        if f["card"] and f["own"] != f["card"] and (own := full_number(f["own"])) in accounts:
            cards[full_number(f["card"])].add(own)

    # Partition before applying the established search bound. A busy
    # sibling subaccount must not exhaust the allowance of this ledger.
    timeline = defaultdict(lambda: defaultdict(list))
    partials = {}

    def add(account, currency, stamp, position, sub="", card_only=False):
        account = full_number(account)
        for own in ({account} | cards[account] if card_only and account in cards else (account,)):
            mask = ""
            if own and own not in accounts:
                # A partial number can veto a compatible full number. It
                # cannot turn two books into one or identify a payment.
                if not (partial := partial_number(own)):
                    continue
                partials[own] = partial[2]
                mask, own = own, ""
            timeline[own, currency, len(stamp)][sub].append((stamp, position, mask))

    for f in facts:
        if f["sign"] == "0" and not f["reason"]:
            continue
        currency = ("" if f.get("open_currency") or f.get("interval_currency_conflict")
                    or f["reason"] in {"invalid_currency", "currency_unit_conflict"} else f["currency"])
        # _by_subaccount deliberately forgets a lone suffix on each sheet.
        # Compare the original suffixes here, without changing legacy pairing.
        stamp, sub = clock(f, hours), subaccount(f["card"])
        add(f["own"], currency, stamp, key(f), sub, f["own"] == f["card"])
        if f["card"] and f["own"] != f["card"] and full_number(f["card"]) in card_books:
            add(f["card"], currency, stamp, key(f), sub)
        for account in f.get("interval_alternatives", ()):
            add(account, currency, stamp, key(f))
    for e in endpoints:
        if not e.failed:
            position = e.path, e.row
            stamp = _stamp(position, None if e.zoned else e.time, (e.time or "").endswith(" 00:00:00"),
                           e.interval_seconds, hours)
            # Unlike the own-ledger facts, Ended has no open_currency flag.
            unit = e.currency if e.currency in _ISO_CURRENCIES else ""
            for account in set(e.ends):
                add(account, unit, stamp, position, card_only=True)
    if evidence is not None:
        for position, names, currency in evidence.gaps:
            for account in names:
                add(account, currency, "", position, card_only=True)
    elif unlocated:
        # Without the first pass's scope a missing row cannot be ruled out.
        return {key(run[0]) for _, run, _, _ in intervals}

    for books in timeline.values():
        for values in books.values():
            values.sort()

    def overlaps(left, run, right, signature):
        start, stop = clock(left[0], hours), clock(right[0], hours)
        own, unit, sub = full_number(run[0]["own"]), run[0]["currency"], subaccount(run[0]["card"])

        def competes(values, extent):
            first = bisect_left(values, (start[:extent],))
            last = bisect_left(values, (stop[:extent] + "~",))
            return last - first > 512 or any(
                signature not in copies.get(position, ()) and (not mask or own.isdigit() and partials[mask](own))
                for _, position, mask in values[first:last])

        for account in (own, ""):
            for currency in (unit, ""):
                for extent in (0, 10, 13, 16, 19, 26):
                    books = timeline.get((account, currency, extent))
                    if not books:
                        continue
                    relevant = (books.get(sub, ()), books.get("", ())) if sub else books.values()
                    if any(competes(values, extent) for values in relevant):
                        return True
        return False

    return {key(run[0]) for left, run, right, signature in intervals if overlaps(left, run, right, signature)}
