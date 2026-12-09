"""Long account numbers stored as workbook numbers (F12; xlsx-long-number-reading-v1).

A workbook keeps 15 significant digits of a number typed into it, so a 16-digit
card number typed as a number ends in 0. Before this reading every whole number
of more than 15 digits in an account or card field held its row as
``unsafe_account_number``, its money never counted. Now (maintainer ruling of
2026-12-04, review of b57bdd9):

- a whole number below 2**53 that does not end in 0 was written by a program
  and is the full number, read as written;
- one ending in 0, or from 2**53, is read as the scientific notation of the 15
  digits it holds (``6.22200003333444E+15``), which no reader takes for a full
  number (account_keys reads it per record);
- a negative or fractional number still holds the row.

The reading is versioned on the prepared session (``SESSION_KEY``); parser
profiles are unchanged. A ready session prepared before it whose rows it now
reads otherwise is asked for a new preview (``REPREVIEW``; the import gate,
services.imports._READING_GATES, names every reading when several changed its
rows together), and every committed workbook source read by it records it
under ``RECEIPT_KEY`` (importer.SOURCE_READINGS, through
table_import.source_readings), whether or not it met a long number, as the
structure reading records itself.
"""
from contextlib import contextmanager
from contextvars import ContextVar

POLICY = "xlsx-long-number-reading-v1"
SESSION_KEY = "_xlsx_long_number_reading"
RECEIPT_KEY = "xlsx_long_numbers"
VERSION = 1
REPREVIEW = "xlsx_long_number_repreview"
REPREVIEW_MESSAGE = "表格里超过 15 位的数值账号、卡号的读法已更新，旧预览中整行未计的记录现在计入。请按同一原件重新预览后确认。"
WORKBOOK_ENCODINGS = frozenset({"xlsx", "xls"})


def applies(plan):
    """Whether the reading applies to a source: it holds a workbook (a sheet read from xlsx or xls)."""
    return any(member.get("encoding") in WORKBOOK_ENCODINGS for member in (plan or {}).get("members", ()))
AFFECTED = "_xlsx_long_number_affected"
# Set on a parsed plan: whether the parse read by this reading (its receipt).
PLAN_FLAG = "_xlsx_long_number_read"


def readings_of(plan):
    """The receipt of a parsed plan read by this reading: a workbook source, read with it on."""
    return {RECEIPT_KEY: POLICY} if plan.get(PLAN_FLAG) and applies(plan) else {}

_USED = ContextVar("xlsx_long_number_reading", default=None)
_ENABLED = ContextVar("xlsx_long_number_reading_enabled", default=True)
LABEL = "超过 15 位的数值账号、卡号的读法"


@contextmanager
def reading(enabled):
    """Apply this reading to the parse run inside the block (off: the former reading, the row held)."""
    token = _ENABLED.set(bool(enabled))
    try:
        yield
    finally:
        _ENABLED.reset(token)


def active():
    return _ENABLED.get()


@contextmanager
def recording():
    """Collect whether the parse inside the block read a long number; an outer block also hears of it."""
    outer, holder = _USED.get(), [False]
    token = _USED.set(holder)
    try:
        yield holder
    finally:
        _USED.reset(token)
        if outer is not None and holder[0]:
            outer[0] = True


def read(integer, raw):
    """The account text of a non-negative whole number of more than 15 digits, noting the reading's use;
    None under the former reading, which holds the row."""
    if not active():
        return None
    holder = _USED.get()
    if holder is not None:
        holder[0] = True
    return str(integer) if integer < 2 ** 53 and integer % 10 else format(raw, ".14E")
