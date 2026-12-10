"""Whether the whole original column bears out a column the first answers chose (import, 2+1).

A column that cleared the first-answer gate (import_columns) is a candidate.
`prove` answers whether the program can show, with no model, that the column
behaves as the field must; a caller adopts a candidate by itself only on an
answer of AUTO and otherwise leaves it for the user to confirm.

This first part fixes the call and answers `none` for every field. Planned,
once the import rules' whole-column reader (past the preview's row limits) is
on the main branch: a direction flag that agrees with the sign of each balance
step (`balance_sign_agreement`), and an own account or card that splits the
rows into groups whose balances each chain (`balance_group_chain`), each with
no row against it and with no other column of the table doing the same. An
own name and the counterparty's account and name have no such proof in one
table and stay `none`.
"""
from typing import NamedTuple

from . import import_columns


# Recorded with each proof; a change of what counts as proof changes it.
PROOF_VERSION = "import-proofs-v1"
AUTO, CONFIRM = "auto", "confirm_required"
NONE = "none"
KINDS = frozenset({"balance_sign_agreement", "balance_group_chain", NONE})
REASONS = frozenset({"not_provable_field", "proof_not_available"})
_PROVABLE = frozenset({"direction", "self_account"})
_BINDING = frozenset({"import_id", "revision", "member_path", "header_row", "readings"})


class Stale(Exception):
    """The binding no longer names the current preview of its import."""


class Unreadable(Exception):
    """The original the binding names cannot be read."""


class Proof(NamedTuple):
    """`kind` is one of KINDS; `admission` is AUTO only with a kind other than `none`.

    `reason` is a code of REASONS for `none`, else None. `counts` holds named
    non-negative row and group counts, never a cell's content.
    """
    kind: str
    admission: str
    reason: str | None
    counts: dict
    version: str


def prove(case_id, binding, field, column):
    """The program proof that physical `column` (from 1) of the bound table region carries `field`.

    `binding` is the dict the import rules' column reader returns and the
    write-back entry takes; `case_id` is the case's integer id. Reads only;
    calls no model. A call that names no field asked of the first answers, no
    bound region or no column is the caller's error (ValueError). Stale and
    Unreadable are for a binding that cannot be read as it stands; this first
    part reads nothing and raises neither.
    """
    if field not in import_columns.FIELDS:
        raise ValueError("no column proof for this field")
    if type(case_id) is not int or type(column) is not int or column < 1 or not isinstance(binding, dict) \
            or not _BINDING <= binding.keys():
        raise ValueError("a column proof needs a case, a bound table region and a physical column")
    reason = "proof_not_available" if field in _PROVABLE else "not_provable_field"
    return Proof(NONE, CONFIRM, reason, {}, PROOF_VERSION)
