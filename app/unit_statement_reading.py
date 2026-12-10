"""Unit statements inside record rows (R1; unit-statement-reading-v1).

Before this reading every cue a unit check found in a record row's cell (a
remark such as 账户余额不足以扣款, which names a balance and later 以) made the
whole table region's units unknown. Since this reading (maintainer ruling of
2026-12-10, table_movement_units.collect):

- a cell of a valid transaction row that assigns no unit at all (no 单位 with
  a scale after it, no 以/按/为/是 with a unit term, no multiplier, divisor or
  cents) is no unit statement and withholds nothing;
- a cell naming only its own record (此笔, 该笔, 这笔, 本笔, 本行) with such an
  assignment withholds its own row;
- every other cue governs the region as before, whatever its wording.

The reading is versioned on the prepared session (``SESSION_KEY``); parser
profiles are unchanged. A ready session prepared before it whose rows it now
reads otherwise is asked for a new preview (``REPREVIEW``; the import gate,
services.imports._READING_GATES), and every committed table source read by it
records it under ``RECEIPT_KEY`` (importer.SOURCE_READINGS, through
table_import.source_readings).
"""
from contextlib import contextmanager
from contextvars import ContextVar

POLICY = "unit-statement-reading-v1"
SESSION_KEY = "_unit_statement_reading"
RECEIPT_KEY = "unit_statement"
VERSION = 1
REPREVIEW = "unit_statement_repreview"
REPREVIEW_MESSAGE = "表内备注等格子里计量说明的读法已更新，旧预览中整表单位待核的行现在读法不同。请按同一原件重新预览后确认。"
LABEL = "表内计量说明的读法"
# Set on a parsed plan: whether the parse read by this reading (its receipt).
PLAN_FLAG = "_unit_statement_read"

_ENABLED = ContextVar("unit_statement_reading_enabled", default=True)


def readings_of(plan):
    """The receipt of a parsed plan read by this reading."""
    return {RECEIPT_KEY: POLICY} if plan.get(PLAN_FLAG) else {}


@contextmanager
def reading(enabled):
    """Apply this reading to the parse run inside the block (off: the former reading); None keeps the current one."""
    if enabled is None:
        yield
        return
    token = _ENABLED.set(bool(enabled))
    try:
        yield
    finally:
        _ENABLED.reset(token)


def active():
    return _ENABLED.get()
