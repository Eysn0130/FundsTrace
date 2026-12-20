"""The other end's numbers a record's original row writes, for trace path one (D1 interface of 2026-12-17, §4b).

One function decides which complete external numbers a row writes, and the question, the dossier, the
evidence tools and the check all call it: what the question offers, what a tool reads and what the check
accepts can then never differ. A number leaves this module only as its place, ``(column, start, end)`` in
the cell's text as the original writes it; whoever needs the digits rereads the cell. Nothing here goes
into a binding or a receipt.

Which cells: the columns the import mapped to the other end (account, card, name, bank) or to free text
(summary, remarks, channel), and the columns it mapped to nothing. A column mapped to anything else (time,
amount, balance, serial number, the own account) is not read: a serial number there is no party.

Which runs: a run of at least ``account_keys.ACCOUNT_DIGITS`` digits, with account spelling separators only between
digits, standing alone (no letter, digit or decimal point against either end), whose shape
``account_keys.identifier_shape`` reads as an account or a card. A run written as a date
(yyyymmdd, yyyymmddhhmmss) or as a resident identity card number is not a number. The own account, its other spellings and its cards are not
external. A number written with holder names that cannot be one name is reused (``Number.reused``): it
stays in the list, so a row with one reused number still counts one, and the check refuses it.

The counterparty check is read-only. A user answer may keep a number out of the question but cannot
corroborate a matching row. Shadow ledger identities are not adopted aliases.
"""
from collections import defaultdict
from datetime import datetime
import re
from typing import NamedTuple
import unicodedata

from ... import account_identity, account_keys

# The import's fields of the other end, and of free text.
OTHER_END = frozenset({"counter_account", "counter_card", "counter_name", "counter_bank", "counter_bank_name",
                       "payer_account", "payer_name", "payer_card", "payer_bank",
                       "payee_account", "payee_name", "payee_card", "payee_bank"})
FREE_TEXT = frozenset({"summary", "remarks", "channel"})

# Match the original span, including repeated and wide separators, without
# normalizing its offsets. Only account_keys can validate the resulting key.
SEPARATORS = re.compile(r"[\s'＇－-]+")
_GROUPED = rf"[0-9０-９]+(?:{SEPARATORS.pattern}[0-9０-９]+)*"
_RUN = re.compile(rf"(?<![0-9０-９A-Za-zＡ-Ｚａ-ｚ.．]){_GROUPED}"
                  r"(?![0-9０-９A-Za-zＡ-Ｚａ-ｚ]|[.．][0-9０-９])")
# Consume a decimal's fractional digits here, before looking for the next
# spelling. Otherwise "1.01 6222 ..." would hide an alias behind "01".
_SPAN = re.compile(rf"(?P<digits>{_GROUPED})(?P<fraction>[.．][0-9０-９]+)?")
# A unit starts a possible monetary reading even when the rest cannot
# be parsed as a decimal. This is a boundary check, not an amount parser.
_AMOUNT = re.compile(r"(?<![0-9０-９.．])[+＋－-]?(?P<whole>[0-9０-９]+)"
                     r"(?:[.．][0-9０-９]+|\s*(?P<unit>[^\W\d_])|\s*[(（]\s*(?P<label>[^\W\d_])\s*[)）])")
_ACCOUNT_LABEL = re.compile(r"(?:[账帐]户?号|[账帐]户|卡号):?$")
# The same role statement that can support a number must also veto
# exclusion when an adjacent amount makes the end of that number unclear.
ROLE = {
    "out": re.compile(r"(?:转账给|转给|转至|汇给|收款(?:方|人)(?:账号|账户|卡号)?|收款(?:账号|账户|卡号)):?$"),
    "in": re.compile(r"(?:转自|来自|付款(?:方|人)(?:账号|账户|卡号)?|付款(?:账号|账户|卡号)):?$"),
}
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


def _alias_prefix(digits, own, before=0):
    """Even an irregular grouping can complete a known alias."""
    for item in own:
        alias = item.lstrip("0")
        # The short reading itself may be our alias. Dropping it as "own"
        # would erase the alternative in which more digits belong to it.
        if alias and before <= len(alias) < len(digits) and digits.startswith(alias):
            return True
    return False


def _possible_join(key, tail, own):
    """An alias or a card cut short by the split can veto a boundary.
    Shape alone never proves an identity."""
    digits = key.lstrip("0")
    before = max(0, len(digits) - tail)
    return (_alias_prefix(digits, own, before)
            or (not account_keys._CARD_DIGITS.match(digits[:before])
                and bool(account_keys._CARD_DIGITS.match(digits[:-1]))))


def _unit_boundary(text, end, unit):
    """A unit can end an amount, precede a mixed numeral or lead into
    a stated movement. A word such as 分红 or 元旦 is not a unit."""
    from ... import table_import

    if unit not in "元圆圓角分":
        # Even without a known major unit, a following minor amount
        # prevents a lookup from attaching the whole part to an account.
        numeral = False
        while end < len(text) and (text[end].isnumeric() or text[end].isspace()):
            numeral |= text[end].isnumeric()
            end += 1
        return numeral and text.startswith(("角", "分"), end)
    following = text[end:end + 1]
    return (not following.isalpha() or following.isnumeric() or following in "整正"
            or text.startswith(tuple(table_import._IN | table_import._OUT), end))


def _account_declaration(prefix, tail):
    """The label must cover the whole field (not e.g. 非付款账号).
    A following field needs its own boundary, amount label and value."""
    from ... import table_import

    label = re.split("[,;]", prefix)[-1]
    # Normalize assignments only for this boundary check. ROLE also
    # participates in the independent proof of a payment instruction.
    if label.endswith("="):
        label = label[:-1] + ":"
    if not (_ACCOUNT_LABEL.fullmatch(label) or any(role.fullmatch(label) for role in ROLE.values())):
        return False
    if not tail.strip():
        return True
    entry = re.match(r"(?:\s*[,;]|\s)([^,;:=]+)[:=]([^,;]+)", unicodedata.normalize("NFKC", tail))
    if not entry or table_import._norm(entry[1]) not in table_import._ALIASES["amount"]:
        return False
    # The independent amount need not be a bookable decimal. Check its
    # written extent without interpreting the value or moving either span.
    value = entry[2].strip()
    return (table_import._money_cell(table_import._plain_amount(value) or value)
            or bool(re.fullmatch(r"[+-]?\d+\s*[元圆圓](?:\s*\d+\s*角)?(?:\s*\d+\s*分)?", value)))


def _disputed_extensions(text, own):
    """An own spelling inside a longer run vetoes both readings unless
    the whole number stands alone or completes an explicit party label.
    Never require the rest of the cell to parse as a particular amount.
    """
    for span in _SPAN.finditer(text):
        key = _key(span["digits"])
        if not _alias_prefix(key.lstrip("0"), own):
            continue
        if not span["fraction"]:
            prefix = "".join(account_keys._unwrapped(text[:span.start()]).split())
            tail = text[span.end():]
            if (not prefix and not tail.strip()) or _account_declaration(prefix, tail):
                continue
        if _key(text) != key:
            yield span


def disputed_spelling(text, key, own):
    """Retain this source for rechecks without reporting a definite place."""
    return bool(text and any(_key(span["digits"]) == key for span in _disputed_extensions(text, own)))


def _amount_spans(text, *, account_column=False, own=()):
    """Yield the physical span to withhold and whether a number is unresolved.
    Never borrow fractional digits from the preceding amount."""
    if own:
        for span in _disputed_extensions(text, own):
            yield span.start(), span.end(), True
    previous = 0
    for match in _AMOUNT.finditer(text):
        start = last = match.start()
        # A minus can also separate groups, including after whitespace.
        if text[last] not in "+＋":
            while start > previous and (text[start - 1].isdigit() or SEPARATORS.fullmatch(text[start - 1])):
                start -= 1
            while start < last and not text[start].isdigit():
                start += 1
        whole = match["whole"]
        head = text[start:last].rstrip()
        key = _key(head + whole)
        unit = match["unit"] or match["label"]
        if unit and not _unit_boundary(text, match.end(), unit):
            continue
        previous = match.end()
        # Only an already complete number followed by a distinct amount
        # can be retained. A terminal group may itself hide a second number.
        if not key or len(key) < account_keys.ACCOUNT_DIGITS:
            yield last, match.end(), False
        elif start == last:
            prefix = "".join(account_keys._unwrapped(text[:start]).split())
            explicit = _ACCOUNT_LABEL.search(prefix) or any(pattern.search(prefix) for pattern in ROLE.values())
            yield start, match.end(), account_column or bool(explicit)
        elif (not text[last - 1].isspace() or not head[-1].isdigit() or not account_keys.identifier_shape(head)
              or len(whole) >= account_keys.ACCOUNT_DIGITS or _possible_join(key, len(whole), own)):
            yield start, match.end(), True
        else:
            yield last, match.end(), False


def ambiguous_amount(text, *, account_column, own=()):
    """A grouped span or an explicit account slot can hide a joined number."""
    return any(uncertain for _, _, uncertain in _amount_spans(text or "", account_column=account_column, own=own))


def runs(text, identity_cards=True, *, own=()):
    """The complete numbers written in one cell's text: ``[(start, end, kind, key)]``. ``identity_cards``
    False keeps runs shaped as identity card numbers (an account or card column's own value)."""
    found = []
    # Neither an amount nor a possible fragment of its adjoining account
    # is a complete number. Preserve the offsets of independent spans.
    masked = list(text or "")
    for start, end, _ in _amount_spans(text or "", own=own):
        masked[start:end] = "，" * (end - start)
    text = "".join(masked)
    for match in _RUN.finditer(text):
        # A visible tail of a masked account (or a piece of a longer serial) is not a complete number.
        left, right = match.span()
        while left and text[left - 1].isspace():
            left -= 1
        while right < len(text) and text[right].isspace():
            right += 1
        if any(c.isdigit() or c in "*＊…-－" for c in text[max(0, left - 1):left] + text[right:right + 1]):
            continue
        kind = account_keys.identifier_shape(match.group())
        key = _key(match.group())
        if kind and key and not _dated(key) and not (identity_cards and _identity_card(key)):
            found.append((match.start(), match.end(), kind, key))
    return found


def multiple_accounts(text):
    """A long span may contain two complete numbers instead of one grouped card."""
    key = _key(text)
    return (sum(bool(account_keys.identifier_shape(part)) for part in SEPARATORS.split(text)) > 1
            or len(key) > 19 and any(account_keys.ACCOUNT_DIGITS <= i <= len(key) - account_keys.ACCOUNT_DIGITS
                                     for i in account_keys._splits(text)))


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
        for start, end, kind, key in runs(text, identity_cards=role != NUMBER_COLUMN, own=own):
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
    if not originals_only:
        # User resolutions can veto an external attribution. They cannot
        # corroborate it or replace the registered card or member proof.
        for row in db.q_raw("""select raw_account as alias, account from resolution_subject_aliases where case_id=?
                               union select account_number, entity_id from resolution_entities where case_id=?""",
                            [case_id, case_id]):
            left, right = (_key(v) or v for v in (row["alias"], row["account"]))
            if left and right and not {left, right}.intersection(conflicts | overlapping):
                links[left].add(right)
                links[right].add(left)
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


def disputed(case_id, keys):
    """Conflicting cards and shadow comparisons can veto a question, never establish a binding."""
    from ... import db

    rows = db.q_raw("""with shadow as (
        select member,ledger from ledger_identities where case_id=?
        except select member,ledger from standing_ledger_identities where case_id=?)
        select card from card_account_conflicts where case_id=?
        union select raw from account_spelling_matches where case_id=?
        union select endpoint_card from resolved_endpoints where case_id=? and card_state='conflict'
        union select member from shadow union select ledger from shadow""", [case_id] * 5)
    return any(_key(row["card"]) in keys for row in rows)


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


def reused(case_id, key, *, holder=""):
    """Whether the case writes the number with two holder names that cannot be one name."""
    names = sorted(_holders(case_id, key) | ({holder} if holder else set()))
    return any(account_identity.names_apart({one}, {other}) for index, one in enumerate(names)
               for other in names[index + 1:])


def external_numbers(case_id, record):
    """The complete external numbers the record's original row writes, by place. None when the row cannot
    be reread (no registered original, a stale place): then no question is asked."""
    from .evidence_pair import originals

    found = originals(case_id, [record], allow_document_header=True)
    if not found:
        return None
    return _from_original(case_id, found[int(record.id)], own_numbers(case_id, record))


def _from_original(case_id, original, own, *, holder=""):
    """Enumerate on the same physical read as the dossier and any check of the written holder."""
    from .. import trace_review

    entry, _cells, raw = original
    _document, evidence = trace_review._original_layout(case_id, entry)
    read = scanned(evidence, entry["header_scope"])
    if read is None:
        return None
    cells = [(column, value) for column, _heading, value in raw]
    if any(ambiguous_amount(text, account_column=role == NUMBER_COLUMN, own=own)
           for column, text in cells if (role := read(column)) and isinstance(text, str)):
        return None
    return numbers_in(cells, read, own, lambda key: reused(case_id, key, holder=holder))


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


def excludes_own(value, own):
    """Refuting an alias requires both the whole cell and every complete span."""
    from .. import trace_review

    if not own or account_keys.unusable_identifier(value) or ambiguous_amount(value, account_column=True, own=own):
        return False
    candidates = {value}
    for start, end, _, _ in runs(value, identity_cards=False, own=own):
        span = value[start:end]
        if multiple_accounts(span):
            return False
        candidates.add(span)
    return all(trace_review._identifier_match(candidate, alias) == "other" for candidate in candidates for alias in own)


def names_us(case_id, record, mirror):
    """What the other ledger's matching row writes as its other end: "us" (the record's own account or one
    of its spellings or cards), "blank" (nothing usable) or "other". "other" contradicts the claim.

    "us" supports the claim, so it rests on the originals alone: a number that is ours only through a
    user's answer is "blank", neither for nor against."""
    written = getattr(mirror, "counterpart", "") or ""
    if account_keys.unusable_identifier(written):
        return "blank"
    own = own_numbers(case_id, record)
    raw = written
    has_original = bool(getattr(mirror, "ends", ()))
    if has_original:
        from . import evidence_trace

        raw = evidence_trace._raw(mirror, "raw_payer_account" if mirror.way == "in" else "raw_payee_account")
    if written != getattr(record, "account", None) and _key(written) not in own:
        return "other" if all(excludes_own(value, own) for value in {written, raw}) else "blank"
    # The projection can say "us" solely because of a user's same-payment answer.
    if not _key(raw) or _key(raw) not in own_numbers(case_id, record, originals_only=True):
        return "blank"
    return "blank" if has_original and reused(case_id, _key(raw)) else "us"
