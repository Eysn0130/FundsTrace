"""Ordinary statement structures read by rule (table-structure-reading-v1).

Maintainer rulings of 2026-12-04: what a statement states plainly is read by
rule, without further interpretation; what a rule cannot decide is left for a
decision and is never shown as a pending layout.

- F2: a cell beyond the header width that is blank on a data row is ignored.
  After the last transaction, a line of one or two text cells (a printed
  time, a page note) is a footer note, whatever its width.

The reading is versioned on the prepared session (``SESSION_KEY``). Parser
profiles are unchanged: a ready session prepared before this reading is asked
for a new preview when the reading changes its rows (``AFFECTED``).
"""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import re
import unicodedata


POLICY = "table-structure-reading-v1"
SESSION_KEY = "_table_structure_reading"
VERSION = 1
REPREVIEW = "table_structure_repreview"
REPREVIEW_MESSAGE = "表头、表尾和本方账号的读法已更新，旧预览中的行现在读法不同。请按同一原件重新预览后确认。"
AFFECTED = "_table_structure_affected"
DETAIL_FIELD = "table_structure_basis"
FOOTER_REASON = "footer_note"
FOOTER_TEXT = "表尾说明（打印时间、页码等）不计入资金统计"

_ACTIVE = ContextVar("table_structure_reading", default=False)


@contextmanager
def reading(enabled):
    """Apply this reading to the parse run inside the block."""
    token = _ACTIVE.set(bool(enabled))
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def active():
    return _ACTIVE.get()


def detail(notes):
    """The record detail naming what this reading did to the row."""
    return json.dumps({"policy": POLICY, **notes}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def plain(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))
