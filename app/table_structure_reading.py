"""Ordinary statement structures read by rule (table-structure-reading-v1).

Maintainer rulings of 2026-12-04: what a statement states plainly is read by
rule, without further interpretation; what a rule cannot decide is left for a
decision and is never shown as a pending layout.

- F2: a cell beyond the header width that is blank on a data row is ignored.
  After the last transaction, a line of one or two text cells (a printed
  time, a page note) is a footer note, whatever its width.
- F3: exactly one own account or card number written above the header is
  every row's own account, citing its source cell. Several or masked numbers
  are never chosen: the own-account mapping cell is left for a decision.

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


# F3 own account above the header ----------------------------------------

PENDING_FIELD = "pending_mapping"
OWN_ACCOUNT_BASIS = "own_account_above_header"
PENDING_OWN_ACCOUNT = "表头上方写有多个或遮蔽的本方账号、卡号，本方账号待选定"
_ACCOUNT_LABELS = ("本方账号", "本方帐号", "本方卡号", "客户账号", "客户帐号", "银行账号", "银行卡号", "交易账号",
                   "交易卡号", "账户号码", "帐户号码", "账号/卡号", "卡号/账号", "账户号", "帐户号", "账号", "帐号",
                   "卡号", "账户", "帐户")
_NAME_LABELS = ("账户名称", "帐户名称", "客户名称", "客户姓名", "账户名", "帐户名", "户名", "姓名")
_LABELLED = {kind: re.compile("(" + "|".join(sorted(labels, key=len, reverse=True)) + r")\s*:\s*([^\s,;|:]+)")
             for kind, labels in (("account", _ACCOUNT_LABELS), ("name", _NAME_LABELS))}
_BARE = {"account": frozenset(_ACCOUNT_LABELS), "name": frozenset(_NAME_LABELS)}
_ACCOUNT_VALUE = re.compile(r"[0-9A-Za-z*][0-9A-Za-z*\-]{3,63}")


def _account_value(value):
    return bool(_ACCOUNT_VALUE.fullmatch(value)) and sum(char.isdigit() for char in value) >= 4


def _name_value(value):
    return 0 < len(value) <= 40 and not any(char.isdigit() for char in value)


def _stated(rows, text, kind):
    """Each cell above the header that states a ``kind`` (account or name) by its label.

    A label counts only at the start of a cell or after a separator, so 对方账号
    and 查询账号 are not the own account. The value follows a colon in the same
    cell, or is the next written cell of a bare label.
    """
    valid = _account_value if kind == "account" else _name_value
    found = []
    for number, row in enumerate(rows, 1):
        cells = [unicodedata.normalize("NFKC", text(cell)).strip() for cell in row or ()]
        for column, cell in enumerate(cells, 1):
            for match in _LABELLED[kind].finditer(cell):
                start = match.start(1)
                if (start == 0 or cell[start - 1].isspace() or cell[start - 1] in ",;|") and valid(match[2]):
                    found.append({"row": number, "column": column, "value": match[2], "label": match[1]})
            label = cell.rstrip(":").strip()
            if label in _BARE[kind]:
                following = next(((index, value) for index, value in enumerate(cells[column:], column + 1) if value), None)
                if following and valid(following[1]):
                    found.append({"row": number, "column": following[0], "value": following[1], "label": label})
    return found


def own_account(rows, text):
    """The own account that the rows above a header state, or None without one.

    Exactly one unmasked number: {"status": "one", "account": cell, "name":
    cell or None}. Several numbers or a masked one are never chosen:
    {"status": "pending", "cells": [...]}.
    """
    cells = _stated(rows, text, "account")
    if not cells:
        return None
    numbers = {re.sub(r"-", "", cell["value"]) for cell in cells}
    if len(numbers) != 1 or "*" in next(iter(numbers)):
        return {"status": "pending", "cells": [{key: cell[key] for key in ("row", "column", "value")} for cell in cells]}
    names = _stated(rows, text, "name")
    return {"status": "one", "account": cells[0],
            "name": names[0] if len({cell["value"] for cell in names}) == 1 else None}


def cited(cell):
    """The own-account source as each record cites it."""
    return f"表头上方第{cell['row']}行第{cell['column']}列"
