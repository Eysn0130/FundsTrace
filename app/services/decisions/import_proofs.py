"""Whether the whole original column bears out a column the first answers chose (import, 2+1).

A column that cleared the first-answer gate (import_columns) is a candidate.
The import adopts it by itself only when the program can show, on every row of
the original column and with no model, that the column behaves as the field
must: a direction flag agrees with the sign of each balance step
(`balance_sign_agreement`); an own account or card splits the rows into groups
whose balances each chain (`balance_group_chain`). One row against it is no
proof. An own name and the counterparty's account and name have no such proof
in one table, so they are always `none` and wait for the user's confirmation.

The two proofs read whole columns through the import rules' column reader,
past the preview's row limits. Until that reader is on the main branch nothing
is provable here: every answer is `none`, the import shows the column as a
suggestion to confirm and adopts nothing by itself.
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

    `counts` holds row and group counts and, for `none`, a `reason` code; never
    a cell's content.
    """
    kind: str
    admission: str
    counts: dict
    version: str


def prove(case_id, binding, field, column):
    """The program proof that physical `column` (from 1) of the bound table region carries `field`.

    `binding` is the one the import rules' column reader returns and the
    write-back entry takes. Reads only; calls no model. Raises Stale or
    Unreadable for a binding that cannot be read as it stands; any other
    outcome is a Proof.
    """
    if field not in import_columns.FIELDS:
        raise ValueError("no column proof for this field")
    if type(case_id) is not int or type(column) is not int or column < 1 or not isinstance(binding, dict) \
            or not _BINDING <= binding.keys():
        raise ValueError("a column proof needs a case, a bound table region and a physical column")
    reason = "proof_not_available" if field in _PROVABLE else "not_provable_field"
    return Proof(NONE, CONFIRM, {"reason": reason}, PROOF_VERSION)
