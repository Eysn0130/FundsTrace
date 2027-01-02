"""Unit statements inside record rows (R1; unit-statement-reading-v11).

Version 11 reads no currency from the letters of a number, and lets the currency a row
writes in the table's own column stand against a column no rule knows.
Version 10 preserves names beside currency labels and compares CNH as CNY.
Version 9 distinguishes wrapped party cells from independent currency instructions.
Version 8 scopes currency declarations, exceptions and exact numeric codes.
Version 7 retains amount-unit warnings beside an explicit currency caption.
Version 6 also checks short captions and label/value pairs between postings.
Version 5 checks a literal yuan amount or a standalone scale between payments
against the column scale. A conflicting row waits for a new reading.

Version 3 (the user's ruling of 2026-12-24): the amount is the unit. What a
transaction row writes outside its amount, currency and unit columns is a remark
and states no unit, whatever it says. Headings, those columns, totals, closing
notes and the text above the table do.

Versions 1 and 2 release a transaction's ordinary remark only when both narrative
readings rule out a scale: an explicit conversion, a caption, or a reference
to multiple rows requires a supported unit, column and scope.

A prepared session records the version of this reading in its readings
(services.imports._READING_GATES under ``RECEIPT_KEY``; ``SESSION_KEY`` is
the stand-alone key the gate also accepts). A ready session prepared before
it whose rows it now reads otherwise is asked for a new preview
(``REPREVIEW``), and every committed table source read by it records it under
``RECEIPT_KEY`` (importer.SOURCE_READINGS, through table_import.source_readings).
"""
from contextlib import contextmanager
from contextvars import ContextVar

LEGACY_POLICY = "unit-statement-reading-v1"
POLICY = "unit-statement-reading-v11"
# What each receipt was read by.
POLICIES = {1: LEGACY_POLICY, 2: "unit-statement-reading-v2", 3: "unit-statement-reading-v3",
            4: "unit-statement-reading-v4", 5: "unit-statement-reading-v5", 6: "unit-statement-reading-v6", 7: "unit-statement-reading-v7",
            8: "unit-statement-reading-v8", 9: "unit-statement-reading-v9", 10: "unit-statement-reading-v10",
            11: POLICY}
SESSION_KEY = "_unit_statement_reading"
RECEIPT_KEY = "unit_statement"
# The 2+1 question of a row a heading line keeps from the CNY default (version 4).
CURRENCY_QUESTION_FIELD = "currency_question"
CURRENCY_QUESTION_POLICY = "currency-question-v1"
VERSION = 11
REPREVIEW = "unit_statement_repreview"
REPREVIEW_MESSAGE = "表内计量说明和币种写法的读法已更新，旧预览中的行现在读法不同。请按同一原件重新预览后确认。"
LABEL = "表内计量说明和币种写法的读法"
# Set on a parsed plan: whether the parse read by this reading (its receipt).
PLAN_FLAG = "_unit_statement_read"

_VERSION = ContextVar("unit_statement_reading_version", default=VERSION)


def saved(value):
    """Only a registered session version can select a newer reading."""
    return value if type(value) is int and value in POLICIES else 0


def version():
    return _VERSION.get()


def readings_of(plan):
    """The receipt of a parsed plan read by this reading."""
    recorded = plan.get(PLAN_FLAG)
    if not recorded:
        return {}
    return {RECEIPT_KEY: POLICIES.get(recorded, LEGACY_POLICY)}


@contextmanager
def reading(enabled):
    """Apply this reading to the parse run inside the block (off: the former reading); None keeps the current one."""
    if enabled is None:
        yield
        return
    token = _VERSION.set(VERSION if enabled is True else saved(enabled))
    try:
        yield
    finally:
        _VERSION.reset(token)


def active():
    return bool(version())
