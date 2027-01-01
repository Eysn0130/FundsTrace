"""Literal debit and credit keys printed in an ordinary direction heading."""
from functools import lru_cache
import re
from typing import NamedTuple
import unicodedata

from . import table_structure_reading


# The whole heading must name the direction. A remark, a balance side or a
# counterparty field quoting exactly the same words is no declaration.
_NAME = re.compile(
    r"(?:交易|资金|记账|收支|收付|借贷)?(?:借贷|收支|收付|进出)?(?:方向|标志|标识|标记)"
    r"|资金流向|收支类型|借贷方|出进标志|存取(?:标志|标识|方向)"
    r"|direction|debit/credit|credit/debit|dr/cr|cr/dr|d/c|c/d")
_KEY = r"(?:debit|credit|dbit|crdt|dr|cr|d|c|j)"
_SIDE = r"(?:借(?:方|记)?|贷(?:方|记)?|支出|收入|付款|收款|转出|转入|debit|credit)"
_ENTRY = re.compile(rf"({_KEY})[-:=]?({_SIDE})|({_SIDE})[-:=]?({_KEY})")
_DELIMITER = re.compile(r"[|/,;、]?")
_BRACKETS = {"(": ")", "[": "]", "【": "】", "<": ">"}
_KEYS = {"debit": "d", "dbit": "d", "dr": "d", "credit": "c", "crdt": "c", "cr": "c"}
_DEBITS = ("借", "借方", "借记", "支出", "付款", "转出", "debit")
# Keep the key in a joined cell (J转入, 借J, J人民币借) out of the generic
# code-and-word fallback. A letter inside a word or currency is not a key.
_JOINED = re.compile(r"(?<![a-z])([dcj])(?![a-z])")


class Claim(NamedTuple):
    """A letter has a printed meaning, no meaning here, or a word that opposes it."""
    direction: str | None
    opposed: str | None = None


class Legend(NamedTuple):
    """An empty book is a conflicting declaration. Never infer its keys from postings."""
    debit: str = ""
    credit: str = ""

    def claim(self, marker):
        """Read a normalized key, alone or beside the word it purports to abbreviate.

        None lets ordinary words take their own path. A foreign key stays
        open. Where the letter and word disagree F91 keeps both visible.
        """
        word = None
        if len(marker) == 1 and marker.isascii() and marker.isalpha():
            code = marker
        elif len(marker) <= 32 and (match := _ENTRY.fullmatch(re.sub(r"\s+", "", marker))):
            key, side = _parts(match)
            code = _KEYS.get(key, key)
            word = "out" if side in _DEBITS else "in"
        else:
            return None
        direction = "out" if code == self.debit else "in" if code == self.credit else None
        if word and direction and word != direction:
            return Claim(None, word)
        return Claim(direction)


def _parts(match):
    return (match[1], match[2]) if match[1] else (match[4], match[3])


def read(heading):
    """A closed list of assignments, in either order. None for an ordinary heading.

    D/C and J/D alone name no assignments. A single printed key explains only
    itself. The two established books are D debit / C credit and J 借 / D 贷.
    Opposite or repeated conflicting assignments require review.
    """
    if type(heading) is not str or not heading or len(heading) > 512:
        return None
    return _read(heading)


@lru_cache(maxsize=512)
def _read(heading):
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", heading)).lower()
    name = _NAME.match(text)
    if not name:
        return None
    body = text[name.end():]
    if body[:1] in _BRACKETS:
        if not body.endswith(_BRACKETS[body[0]]):
            return None
        body = body[1:-1]
    body = re.sub(r'“([dcj])”|"([dcj])"', lambda match: match[1] or match[2], body)
    entries = {}
    conflict = False
    offset = 0
    while item := _ENTRY.match(body, offset):
        key, side = _parts(item)
        code = _KEYS.get(key, key)
        role = "debit" if side in _DEBITS else "credit"
        # DR, CR and other established bank codes cannot mean their opposite.
        if key in _KEYS and (code == "d") != (role == "debit"):
            conflict = True
        if entries.setdefault(role, code) != code:
            conflict = True
        offset = _DELIMITER.match(body, item.end()).end()
        if item.end() < offset == len(body):
            return None
    if not entries or offset != len(body):
        return None
    if conflict:
        return Legend()
    book = Legend(**entries)
    if any((not book.debit or book.debit == debit) and (not book.credit or book.credit == credit)
           for debit, credit in (("d", "c"), ("j", "d"))):
        return book
    return Legend()


def enabled(version):
    """Only a validated reader mode can opt a physical column into this grammar."""
    if version is True:  # Session conversion uses True for the current version.
        version = table_structure_reading.VERSION
    return type(version) is int and 36 <= version <= table_structure_reading.VERSION


def for_reading(heading, version):
    return read(heading) if enabled(version) else None


def printed_letter(book, value):
    """A key beside other parts of a flag still belongs to the printed book.

    Check a compound flag with the stated word in the key's position. Only
    its direction comes from this check. Its currency, status and source
    evidence continue to be read from the untouched cell.
    """
    from .table_amount_sign import _FLAG_PARTS, compound_flag, flag_word

    if (claim := book.claim(value)) is not None:
        return claim
    parts = [part for part in _FLAG_PARTS.split(_JOINED.sub(r"|\1|", value)) if part]
    letters = [i for i, part in enumerate(parts) if len(part) == 1 and part.isascii() and part.isalpha()]
    if not letters:
        return None
    at = letters[0]
    if len(letters) > 1 or not (claim := book.claim(parts[at])).direction:
        return Claim(None)
    if len(parts) == 2 and (word := flag_word(parts[1 - at], beside=False)) and word != claim.direction:
        return Claim(None, word)
    parts[at] = "贷" if claim.direction == "in" else "借"
    combined = compound_flag("-".join(parts))
    return claim if combined and combined["direction"] == claim.direction else Claim(None)
