"""Unit statements inside record rows (R1; unit-statement-reading-v1).

Before this reading every cue a unit check found in a record row's cell (a
remark such as 账户余额不足以扣款, which names a balance and later 以) made the
whole table region's units unknown. Since this reading (maintainer ruling of 2026-12-10; the advisor's
conservative ruling on ebf339e) collecting unit statements and releasing
record-row cues share one feature test (unit_suspicion). A suspect cell of a
valid record row is released only as a pure narrative (WA), a remark whose
amounts are the row's own (WB), or one that only mentions a quantity (WC); every other suspect cell, and any suspect
cell of a line with no transaction or before the header, keeps the region's
former rule: converted where verified, otherwise held.

A prepared session records the version of this reading in its readings
(services.imports._READING_GATES under ``RECEIPT_KEY``; ``SESSION_KEY`` is
the stand-alone key the gate also accepts). A ready session prepared before
it whose rows it now reads otherwise is asked for a new preview
(``REPREVIEW``), and every committed table source read by it records it under
``RECEIPT_KEY`` (importer.SOURCE_READINGS, through table_import.source_readings).
"""
from contextlib import contextmanager
from contextvars import ContextVar

POLICY = "unit-statement-reading-v1"
SESSION_KEY = "_unit_statement_reading"
RECEIPT_KEY = "unit_statement"
VERSION = 1
REPREVIEW = "unit_statement_repreview"
REPREVIEW_MESSAGE = "表内备注等格子里计量说明的读法已更新，旧预览中的行现在读法不同。请按同一原件重新预览后确认。"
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
