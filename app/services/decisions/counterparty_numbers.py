"""The other end's numbers a record's original row writes, for trace path one (D1 interface of 2026-12-17, §4b).

One function decides which complete external numbers a row writes, and the question, the dossier, the
evidence tools and the check all call it: what the question offers, what a tool reads and what the check
accepts can then never differ. A number leaves this module only as its place, ``(column, start, end)`` in
the cell's text as the original writes it; whoever needs the digits rereads the cell. Nothing here goes
into a binding or a receipt.

Which cells: the columns the import mapped to the other end (account, card, name, bank) or to free text
(summary, remarks, channel), and the columns it mapped to nothing. A column mapped to anything else (time,
amount, balance, serial number, the own account) is not read: a serial number there is no party.

Which runs: a run of at least ``account_keys.ACCOUNT_DIGITS`` digits, spaces and hyphens only between
digits, standing alone (no letter, digit or decimal point against either end), whose shape
``account_keys.identifier_shape`` reads as an account or a card. A run written as a date
(yyyymmdd, yyyymmddhhmmss) or as a resident identity card number is not a number. The own account, its other spellings and its cards are not
external. A number written with holder names that cannot be one name is reused (``Number.reused``): it
stays in the list, so a row with one reused number still counts one, and the check refuses it.

Status in 0.2.1: not wired to any question and not used by any calibration; it is not part of this version's
frozen tool set or framework digest. Path one stays off until it is wired, and until the own keys here also
hold the other numbers of an adopted ledger identity (#342), with a test.
"""
from datetime import datetime
import re
import unicodedata
from typing import NamedTuple

from ... import account_identity, account_keys

# The import's fields of the other end, and of free text.
OTHER_END = frozenset({"counter_account", "counter_card", "counter_name", "counter_bank", "counter_bank_name",
                       "payer_account", "payer_name", "payer_card", "payer_bank",
                       "payee_account", "payee_name", "payee_card", "payee_bank"})
FREE_TEXT = frozenset({"summary", "remarks", "channel"})

_RUN = re.compile(r"(?<![0-9０-９A-Za-zＡ-Ｚａ-ｚ.．])[0-9０-９](?:[0-9０-９]|[ \-－](?=[0-9０-９]))*[0-9０-９]"
                  r"(?![0-9０-９A-Za-zＡ-Ｚａ-ｚ]|[.．][0-9０-９])")
_DATES = {8: "%Y%m%d", 14: "%Y%m%d%H%M%S"}
_NARROW = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_WIDE = "".join(chr(ord(character) + 0xFEE0) for character in _NARROW)


class Number(NamedTuple):
    """One complete external number of a row: its cell and its place in the cell's original text."""
    column: int
    start: int
    end: int
    kind: str  # "account" or "card"
    reused: bool


def _key(text):
    return account_keys.spelling_key(unicodedata.normalize("NFKC", text).strip())


def _dated(key):
    pattern = _DATES.get(len(key))
    if pattern is None or key[:2] not in {"19", "20"}:
        return False
    try:
        datetime.strptime(key, pattern)
    except ValueError:
        return False
    return True


_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)


def _identity_card(key):
    """Whether a run of digits is a resident identity card number: 18 digits with a valid birth date and check
    digit (an 'X' check is never a run), or the old 15 digits with a valid birth date. It names a person, not
    an account, and no money can be traced to it."""
    if len(key) == 18:
        check = "10X98765432"[sum(int(digit) * weight for digit, weight in zip(key, _ID_WEIGHTS)) % 11]
        return key[17] == check and _valid_day(key[6:14])
    return len(key) == 15 and _valid_day("19" + key[6:12])


def _valid_day(text):
    try:
        datetime.strptime(text, "%Y%m%d")
    except ValueError:
        return False
    return True


def runs(text):
    """The complete numbers written in one cell's text: ``[(start, end, kind, key)]``."""
    found = []
    for match in _RUN.finditer(text or ""):
        kind = account_keys.identifier_shape(match.group())
        key = _key(match.group())
        if kind and key and not _dated(key) and not _identity_card(key):
            found.append((match.start(), match.end(), kind, key))
    return found


def scanned(evidence, header_row):
    """Whether a column of one table area is read, by the import's mapping: a test on its column number. None
    when the area has no mapping at all: then no column's use is known (a serial number or a time could read as
    a number), and the row is not read."""
    mapped = {}
    for item in evidence:
        if item.get("header_row") == header_row and item.get("column_index") is not None:
            mapped.setdefault(int(item["column_index"]), set()).add(item.get("field"))
    if not mapped:
        return None
    return lambda column: (column not in mapped or bool(mapped[column] & (OTHER_END | FREE_TEXT)))


def numbers_in(cells, read, own, reused=lambda _key: False):
    """The external numbers of a row's cells ``[(column, text)]``: those of the columns ``read`` admits,
    without the keys in ``own``, each marked ``reused`` as the given test says."""
    found = []
    for column, text in cells:
        if not read(column) or not isinstance(text, str):
            continue
        for start, end, kind, key in runs(text):
            if key not in own:
                found.append(Number(column, start, end, kind, bool(reused(key))))
    return tuple(found)


# --- reading the case ------------------------------------------------------------

def own_numbers(case_id, record):
    """The keys of the record's own account: its stored and original spellings, its cards and their accounts."""
    from ... import db

    found = db.q_raw("""select self_account,raw_self_account,self_card from effective_flows where case_id=? and id=?""",
                     [case_id, int(record.id)])
    written = {value for row in found for value in row.values() if value}
    keys = {key for key in map(_key, written) if key}
    if keys:
        aliases = db.q_raw("""select card,account from card_account_aliases where case_id=?""", [case_id])
        for row in aliases:
            pair = {_key(row["card"] or ""), _key(row["account"] or "")}
            if pair & keys:
                keys |= {key for key in pair if key}
    # Spellings of one number share its key (account_keys.spelling_key), so the keys cover them.
    # Pending (#342): the other numbers an adopted ledger identity holds as the same book join here, and so
    # in names_us; whichever of #342 and this module reaches main later adds them, with a test.
    return frozenset(keys)


def _holders(case_id, key):
    """The holder names written with a number, as either end, across the case."""
    from ... import db

    # A first sieve in SQL: full-width letters and digits made narrow (as NFKC does), then letters and digits
    # only; any number with a character beyond ASCII passes too (NFKC reads ① or Ⅱ as digits and letters the
    # sieve would drop). Stored numbers keep their original writing; the key decides.
    sieve = lambda column: (f"(regexp_replace(translate({column},'{_WIDE}','{_NARROW}'),'[^0-9A-Za-z]','','g')=?"
                            f" or regexp_matches({column},'[^\\x00-\\x7f]'))")
    rows = db.q_raw(f"""select payer_account a,payer_name n from effective_flows
                       where case_id=? and {sieve('payer_account')}
                       union all
                       select payee_account,payee_name from effective_flows
                       where case_id=? and {sieve('payee_account')}""",
                    [case_id, key, case_id, key])
    return {row["n"] for row in rows if row["n"] and _key(row["a"]) == key}


def reused(case_id, key):
    """Whether the case writes the number with two holder names that cannot be one name."""
    names = sorted(_holders(case_id, key))
    return any(account_identity.names_apart({one}, {other}) for index, one in enumerate(names)
               for other in names[index + 1:])


def external_numbers(case_id, record):
    """The complete external numbers the record's original row writes, by place. None when the row cannot
    be reread (no registered original, a stale place): then no question is asked."""
    from .. import trace_review
    from .evidence_pair import originals

    found = originals(case_id, [record], allow_document_header=True)
    if not found:
        return None
    entry, _cells, raw = found[int(record.id)]
    _document, evidence = trace_review._original_layout(case_id, entry)
    read = scanned(evidence, entry["header_scope"])
    if read is None:
        return None
    cells = [(column, value) for column, _heading, value in raw]
    own = own_numbers(case_id, record)
    return numbers_in(cells, read, own, lambda key: reused(case_id, key))


def ledger_key(case_id, number):
    """The own account of the case's ledger that books under ``number`` (its text as written), or None when
    the case holds no such ledger. Several ledgers under one number raise ValueError: the check refuses."""
    from ... import db

    key = _key(number or "")
    if not key:
        return None
    accounts = {row["self_account"] for row in db.q_raw(
        "select distinct self_account from effective_flows where case_id=? and self_account is not null", [case_id])}
    aliases = db.q_raw("select card,account from card_account_aliases where case_id=?", [case_id])
    named = {account for account in accounts if _key(account) == key}
    named |= {row["account"] for row in aliases if _key(row["card"] or "") == key and row["account"] in accounts}
    if len(named) > 1:
        raise ValueError("number_ambiguous")
    return next(iter(named), None)


def names_us(case_id, record, mirror):
    """What the other ledger's matching row writes as its other end: "us" (the record's own account or one
    of its spellings or cards), "blank" (nothing usable) or "other". "other" contradicts the claim."""
    written = getattr(mirror, "counterpart", "") or ""
    if account_keys.unusable_identifier(written):
        return "blank"
    key = _key(written)
    return "us" if key and key in own_numbers(case_id, record) else "other"
