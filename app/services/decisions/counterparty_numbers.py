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
frozen tool set or framework digest. Path one stays off until it is wired. Which identity card numbers are
left out (by shape, or only next to words such as 身份证 or 证件) is the advisor's to confirm before wiring.
"""
from collections import defaultdict
from datetime import datetime
import re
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
    return account_keys.spelling_key(text)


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
# The provinces' codes that open a resident identity card number.
_REGIONS = frozenset({"11", "12", "13", "14", "15", "21", "22", "23", "31", "32", "33", "34", "35", "36", "37",
                      "41", "42", "43", "44", "45", "46", "50", "51", "52", "53", "54", "61", "62", "63", "64", "65",
                      "71", "81", "82"})


def _identity_card(key):
    """Whether a run of digits reads as a resident identity card number: a province's code, then a birth date
    (18 digits: a year from 1900 to this year, and the check digit; an 'X' check is never a run; the old 15
    digits: a date of the 1900s). It names a person, not an account. Read only outside the account and card
    columns (``numbers_in``), where a number of that shape is far likelier a card number than an account."""
    if key[:2] not in _REGIONS:
        return False
    if len(key) == 18:
        check = "10X98765432"[sum(int(digit) * weight for digit, weight in zip(key, _ID_WEIGHTS)) % 11]
        return key[17] == check and 1900 <= int(key[6:10]) <= datetime.now().year and _valid_day(key[6:14])
    return len(key) == 15 and _valid_day("19" + key[6:12])


def _valid_day(text):
    try:
        datetime.strptime(text, "%Y%m%d")
    except ValueError:
        return False
    return True


def runs(text, identity_cards=True):
    """The complete numbers written in one cell's text: ``[(start, end, kind, key)]``. ``identity_cards``
    False keeps runs shaped as identity card numbers (an account or card column's own value)."""
    found = []
    for match in _RUN.finditer(text or ""):
        kind = account_keys.identifier_shape(match.group())
        key = _key(match.group())
        if kind and key and not _dated(key) and not (identity_cards and _identity_card(key)):
            found.append((match.start(), match.end(), kind, key))
    return found


NUMBER_COLUMN, TEXT_COLUMN = "number", "text"
_NUMBER_FIELDS = frozenset(field for field in OTHER_END if field.endswith(("_account", "_card")))


def scanned(evidence, header_row):
    """How a column of one table area is read, by the import's mapping: NUMBER_COLUMN (mapped to the other
    end's account or card), TEXT_COLUMN (the other end's name or bank, free text, or unmapped) or None (not
    read). None for the whole area when it has no mapping at all: then no column's use is known (a serial
    number or a time could read as a number), and the row is not read."""
    mapped = {}
    for item in evidence:
        if item.get("header_row") == header_row and item.get("column_index") is not None:
            mapped.setdefault(int(item["column_index"]), set()).add(item.get("field"))
    if not mapped:
        return None

    def read(column):
        fields = mapped.get(column)
        if fields is None:
            return TEXT_COLUMN
        return NUMBER_COLUMN if fields & _NUMBER_FIELDS else TEXT_COLUMN if fields & (OTHER_END | FREE_TEXT) else None
    return read


def numbers_in(cells, read, own, reused=lambda _key: False):
    """The external numbers of a row's cells ``[(column, text)]``: those of the columns ``read`` admits,
    without the keys in ``own``, each marked ``reused`` as the given test says."""
    found = []
    for column, text in cells:
        role = read(column)
        if not role or not isinstance(text, str):
            continue
        for start, end, kind, key in runs(text, identity_cards=role != NUMBER_COLUMN):
            if key not in own:
                found.append(Number(column, start, end, kind, bool(reused(key))))
    return tuple(found)


# --- reading the case ------------------------------------------------------------

def _books(case_id):
    from ... import db

    return {row["self_account"] for row in db.q_raw(
        f"select distinct self_account from {db.case_flows(case_id)} where self_account<>''")}


def _relations(case_id, *, originals_only=False, books=None):
    """Read the current book's links, keeping their basis until after conflicts are checked.

    A card may name a member, not the representative of its book. Only standing identities
    participate: the comparison tables can still contain the result of a withdrawn export.
    """
    from ... import db

    rows = db.q_raw("""select a.card,a.account,case when exists(
            select 1 from card_account_bindings b where b.case_id=a.case_id and b.card=a.card
            and b.account=a.account) then 'binding' else 'answer' end basis
        from card_account_aliases a where a.case_id=?
        union all select member,ledger,'member' from standing_ledger_identities where case_id=?
        union all select card,null,'conflict' from card_account_conflicts where case_id=?
        union all select raw,null,'conflict' from account_spelling_matches where case_id=?
        union all select distinct endpoint_account,entity_id,'binding' from resolved_endpoints
            where case_id=? and state='resolved' and endpoint_account<>''
        union all select distinct endpoint_card,entity_id,
            case when card_state='conflict' then 'conflict' else 'binding' end
            from resolved_endpoints where case_id=? and endpoint_card<>'' and (
                card_state='conflict' or (card_state='confirmed' and state='resolved')
                or (role='self' and state='card_only' and coalesce(endpoint_account,'')=''))""",
                    [case_id] * 6)
    # An export naming only its own card supplies that key directly. Keep opaque entity IDs
    # intact while following membership, without using a representative display number.
    pairs = [(_key(row["card"]) or row["card"], _key(row["account"]) or row["account"], row["basis"])
             for row in rows]
    targets = defaultdict(set)
    conflicts, answered = set(), set()
    for card, account, basis in pairs:
        if basis == "conflict":
            conflicts.add(card)
        else:
            targets[card].add(account)
            if basis == "answer":
                answered.add(card)
    conflicts.update(card for card, accounts in targets.items() if len(accounts) > 1)

    # A card that also keys a live book cannot bridge that book to the one that names it
    # as a card. Keep the incoming links to its book for other, unambiguous numbers.
    if books is None:
        books = _books(case_id) if targets else ()
    overlapping = targets.keys() & {_key(book) or book for book in books}
    links = defaultdict(set)
    for card, account, basis in pairs:
        if not card or not account or card in conflicts or account in conflicts or card in overlapping:
            continue
        # An answer alone must not be recovered through a standing comparison of that card.
        # Other cards answered on the same account do not revoke its independent evidence.
        if originals_only and (basis == "answer" or basis == "member" and (card in answered or account in answered)):
            continue
        links[card].add(account)
        links[account].add(card)
    return links, conflicts | overlapping


def _related(written, links, conflicts):
    """Follow aliases and membership together, regardless of enumeration order."""
    reached = {_key(value) or value for value in written if value} - conflicts
    pending = list(reached)
    while pending:
        for value in links[pending.pop()]:
            if value not in reached:
                reached.add(value)
                pending.append(value)
    return reached


def own_numbers(case_id, record, *, originals_only=False):
    """Numbers of the record's book. An answer can exclude a number from a question, never prove it."""
    from ... import db

    with db.read_lock():
        found = db.q_raw("""select self_account,raw_self_account from effective_flows
                            where case_id=? and id=?""", [case_id, int(record.id)])
        if not found:
            return frozenset()
        [row] = found
        written = [row["raw_self_account"]]
        if not originals_only:
            written.append(row["self_account"])
        links, conflicts = _relations(case_id, originals_only=originals_only)
        related = _related(written, links, conflicts)
    return frozenset(filter(None, map(_key, related - conflicts)))


def _holders(case_id, key):
    """The holder names written with a number, as either end, across the case."""
    from ... import db

    # A first sieve in SQL: full-width letters and digits made narrow (as NFKC does), then letters and digits
    # only; any number with a character beyond ASCII passes too (NFKC reads ① or Ⅱ as digits and letters the
    # sieve would drop). Stored numbers keep their original writing; the key decides.
    sieve = lambda column: (f"(regexp_replace(translate({column},'{_WIDE}','{_NARROW}'),'[^0-9A-Za-z]','','g')=?"
                            f" or regexp_matches({column},'[^\\x00-\\x7f]'))")
    # Projected accounts alone would lose the names attached to a member or to a disputed card.
    rows = db.q_raw(f"""with holders as (
            select unnest([payer_account,raw_payer_account,payer_card,payee_account,raw_payee_account,
                           payee_card,self_account,raw_self_account,self_card,self_source_card]) a,
                   unnest([payer_name,payer_name,payer_name,payee_name,payee_name,
                           payee_name,self_name,self_name,self_name,self_name]) n
            from {db.case_flows(case_id)})
        select distinct a,n from holders where a is not null and n<>'' and {sieve('a')}""", [key])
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
    with db.read_lock():
        accounts = _books(case_id)
        links, conflicts = _relations(case_id, books=accounts)
    if key in conflicts:
        raise ValueError("number_ambiguous")
    related = _related([key], links, conflicts)
    named = {account for account in accounts if (_key(account) or account) in related}
    if len(named) > 1:
        raise ValueError("number_ambiguous")
    return next(iter(named), None)


def names_us(case_id, record, mirror):
    """What the other ledger's matching row writes as its other end: "us" (the record's own account or one
    of its spellings or cards), "blank" (nothing usable) or "other". "other" contradicts the claim.

    "us" supports the claim, so it rests on the originals alone: a number that is ours only through a
    user's answer is "blank", neither for nor against."""
    written = getattr(mirror, "counterpart", "") or ""
    if account_keys.unusable_identifier(written):
        return "blank"
    key = _key(written)
    if written != getattr(record, "account", None) and (not key or key not in own_numbers(case_id, record)):
        return "other"
    has_original = bool(getattr(mirror, "ends", ()))
    if has_original:
        from . import evidence_trace

        # The displayed counterparty may be our account only because a user identified the payment.
        field = {"in": "raw_payer_account", "out": "raw_payee_account"}.get(mirror.way)
        key = _key(evidence_trace._raw(mirror, field)) if field else None
    if not key or key not in own_numbers(case_id, record, originals_only=True):
        return "blank"
    # Even the right digits cannot corroborate a row naming a different holder.
    return "blank" if has_original and reused(case_id, key) else "us"
