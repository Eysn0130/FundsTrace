"""Comparison keys for account numbers written in different ways (F15).

A table may write one number as ``6222 0000 3333 4444``, ``6222-0000-3333-4444``,
``'6222000033334444`` or ``="6222000033334444"``. These are one account: the
comparison key keeps only its letters and digits. The key never replaces the
stored value: rows, display and source lookup keep the original spelling.

Only spellings that actually meet in a case are joined: when two or more
spellings of one key occur, each is read as the key (``account_spellings``),
so nodes, pairs and traces see one account. A spelling alone keeps its own
form, so an ordinary number is never rewritten. The table is derived from the
flows and card columns of the case and is rebuilt with the mirror pairs.
"""
import re
import unicodedata

from . import db

POLICY = "account-spelling-keys-v1"
_WRAPPED = re.compile(r'^="(.*)"$', re.S)
_DECORATION = re.compile(r"[\s\-']")
_KEY = re.compile(r"[0-9A-Za-z]*[0-9][0-9A-Za-z]*")


def spelling_key(value):
    """The letters-and-digits key of an account spelling, or None when it is not a plain number."""
    if not isinstance(value, str):
        return None
    text = unicodedata.normalize("NFKC", value).strip()
    wrapped = _WRAPPED.match(text)
    if wrapped:
        text = wrapped.group(1)
    key = _DECORATION.sub("", text)
    return key if key and _KEY.fullmatch(key) else None


def _spellings(case_id):
    rows = db.q_raw("""select distinct a raw from (
            select payer_account a from flows where case_id=?
            union all select payee_account from flows where case_id=?
            union all select self_account from flows where case_id=?
            union all select own_card from flow_source_cards where case_id=?
            union all select own_account from flow_source_cards where case_id=?)
        where coalesce(a,'')<>''""", [case_id] * 5)
    return {row["raw"] for row in rows}


def mapping(case_id):
    """``{spelling: key}`` for every spelling that shares its key with another spelling of the case."""
    raws = _spellings(case_id)
    groups = {}
    for raw in raws:
        key = spelling_key(raw)
        if key is not None and key != raw:
            groups.setdefault(key, set()).add(raw)
    found = {}
    for key, spelled in groups.items():
        if len(spelled) + (key in raws) > 1:
            found.update((raw, key) for raw in spelled)
    return found


def refresh(case_id):
    """Store the case's spelling map; True when it changed."""
    found = mapping(case_id)
    before = {row["raw"]: row["account"] for row in db.q_raw(
        "select raw,account from account_spellings where case_id=?", [case_id])}
    if before == found:
        return False
    db.x("delete from account_spellings where case_id=?", [case_id])
    if found:
        raws = sorted(found)
        db.x("""insert into account_spellings(case_id,raw,account)
                select ?,unnest(?::varchar[]),unnest(?::varchar[])""", [case_id, raws, [found[raw] for raw in raws]])
    return True
