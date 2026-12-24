"""Write tables to one .xlsx without losing rows or text to the format's own limits.

A worksheet holds 1,048,576 rows and a cell 32,767 characters. pandas refuses a longer table outright, and
openpyxl cuts a longer cell without a word. Here a longer table continues on further sheets, each with the
heading, and a longer cell keeps its beginning and points to a sheet that holds the whole text.
"""
import contextlib
import os
import re

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.utils import get_column_letter

import pandas as pd

MAX_ROWS = 1_048_576   # the heading included
MAX_CELL = 32_767      # UTF-16 code units, as Excel counts them
LONG_TEXT_SHEET = "超长内容"
_CONTINUED = f"……（未完，全文见工作表「{LONG_TEXT_SHEET}」）"
_LONG_TEXT_COLUMNS = ["工作表", "单元格", "列名", "段号", "内容"]


# XML has no room for these characters; the format spells one _xHHHH_, and so text already reading _xHHHH_ (or made
# to by the spelling that follows it) with its first underscore spelled out.
_UNWRITABLE = r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]"
_SPELLED = re.compile(_UNWRITABLE + r"|_(?=x[0-9A-Fa-f]{4}(?:_|" + _UNWRITABLE + "))")
_UNIT = re.compile(r"_x[0-9A-Fa-f]{4}_|.", re.DOTALL)


def _spelled(text):
    return _SPELLED.sub(lambda match: f"_x{ord(match[0]):04X}_", text)


def _units(text):
    return len(text) if text.isascii() else len(text) + sum(character > "\uffff" for character in text)


def _pieces(text, limit):
    """Spelled ``text`` in consecutive pieces of at most ``limit`` UTF-16 units, no character or spelling cut."""
    start = used = 0
    for match in _UNIT.finditer(text):
        width = _units(match[0])
        if used + width > limit:
            yield text[start:match.start()]
            start, used = match.start(), 0
        used += width
    yield text[start:]


class TableWorkbook:
    """Within ``with``, ``add`` each table in sheet order; the file goes to ``stream`` at the end.

    Rows go to disk as they are written, so a large export does not hold every cell in memory."""

    def __init__(self, stream):
        self._stream = stream
        self._book = Workbook(write_only=True)
        self._long = []

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        try:
            if kind is None:
                self._save()
        finally:
            self._discard()

    def _discard(self):
        """Remove the row files a failed export would otherwise leave behind; a finished one has none."""
        for sheet in self._book.worksheets:
            writer = sheet._writer
            if writer is None or not os.path.exists(writer.out):
                continue
            # Closed first: Windows does not delete an open file.
            for part in (sheet._rows, writer):
                with contextlib.suppress(Exception):
                    part.close()
            writer.cleanup()

    def add(self, frame, name, *, spelled=False):
        """Write ``frame`` under ``name``; return the names of the sheets it took."""
        columns, size = list(frame.columns), MAX_ROWS - 1
        names = []
        for start in range(0, max(len(frame), 1), size):
            title = name if not names else f"{name}({len(names) + 1})"
            names.append(title)
            sheet = self._book.create_sheet(title)
            # A sheet written row by row otherwise leaves its extent out, and streaming readers go by it.
            extent = f"A1:{get_column_letter(max(len(columns), 1))}{min(len(frame) - start, size) + 1}"
            sheet.calculate_dimension = lambda extent=extent: extent
            sheet.append([self._text(sheet, str(column)) for column in columns])
            for number, row in enumerate(frame.iloc[start:start + size].itertuples(index=False, name=None), 2):
                sheet.append([self._cell(sheet, value, title, number, column, columns, spelled)
                              for column, value in enumerate(row, 1)])
        return names

    def _save(self):
        if self._long:
            # The pieces fit a cell, so this adds no further long text.
            self.add(pd.DataFrame(self._long, columns=_LONG_TEXT_COLUMNS), LONG_TEXT_SHEET, spelled=True)
        self._book.save(self._stream)

    @staticmethod
    def _text(sheet, value):
        # openpyxl otherwise interprets user strings beginning '=' as formulas
        # (and strings such as '#N/A' as errors). Preserve their literal value.
        cell = WriteOnlyCell(sheet, value)
        cell.data_type = "s"
        return cell

    def _cell(self, sheet, value, title, row, column, columns, spelled):
        if value is None or (not isinstance(value, str) and pd.isna(value)):
            return None
        if not isinstance(value, str):
            return value
        value = value if spelled else _spelled(value)
        if _units(value) > MAX_CELL:
            self._long += [(title, f"{get_column_letter(column)}{row}", str(columns[column - 1]), index, piece)
                           for index, piece in enumerate(_pieces(value, MAX_CELL), 1)]
            value = next(_pieces(value, MAX_CELL - _units(_CONTINUED))) + _CONTINUED
        return self._text(sheet, value)
