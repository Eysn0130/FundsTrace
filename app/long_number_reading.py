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
reads otherwise (``AFFECTED``) is asked for a new preview (``REPREVIEW``), and
a committed source records it under ``RECEIPT_KEY`` (importer.SOURCE_READINGS).
"""
from contextlib import contextmanager
from contextvars import ContextVar

POLICY = "xlsx-long-number-reading-v1"
SESSION_KEY = "_xlsx_long_number_reading"
RECEIPT_KEY = "xlsx_long_numbers"
VERSION = 1
REPREVIEW = "xlsx_long_number_repreview"
REPREVIEW_MESSAGE = "表格里超过 15 位的数值账号、卡号的读法已更新，旧预览中整行未计的记录现在计入。请按同一原件重新预览后确认。"
AFFECTED = "_xlsx_long_number_affected"

_USED = ContextVar("xlsx_long_number_reading", default=None)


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
    """The account text of a non-negative whole number of more than 15 digits, noting the reading's use."""
    holder = _USED.get()
    if holder is not None:
        holder[0] = True
    return str(integer) if integer < 2 ** 53 and integer % 10 else format(raw, ".14E")
