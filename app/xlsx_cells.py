"""Rows and shared strings of an XLSX workbook, read by the Rust module where it is switched on (native.py).

openpyxl defines every value. The Rust module splits the rows of a sheet into cells and settles
text, blanks and numbers no date format shows; a date, a formula or a cell in pieces comes back
here with its XML and is read by openpyxl's own ``parse_cell``. What stands around the rows is
read by openpyxl too, so a damaged sheet fails as it does without the module. Where the module
declines, openpyxl reads the sheet and the rows already given out are passed over.
"""
import io
from xml.etree.ElementTree import fromstring

import openpyxl
from openpyxl.cell.read_only import ReadOnlyCell
from openpyxl.cell.text import Text
from openpyxl.packaging.relationship import get_dependents, get_rels_path
from openpyxl.reader.excel import ExcelReader
from openpyxl.worksheet._read_only import ReadOnlyWorksheet
from openpyxl.worksheet._reader import WorkSheetParser
from openpyxl.xml.constants import SHARED_STRINGS

from . import native

_native = native.module


class _Sheet(ReadOnlyWorksheet):
    """A sheet whose stated dimensions are not looked for: without them openpyxl reads all its rows once more."""

    def _get_size(self):
        pass


class _Reader(ExcelReader):
    def read_strings(self):
        table = self.package.find(SHARED_STRINGS)
        if table is not None:
            try:
                with self.archive.open(table.PartName[1:]) as source:
                    self.shared_strings = _native.shared_strings(source.read, fromstring, _joined_string)
                    return
            except _native.Declined:
                pass
        super().read_strings()

    def read_worksheets(self):
        """What ExcelReader.read_worksheets does for a read-only workbook, with sheets of ``_Sheet``."""
        for sheet, relation in self.parser.find_sheets():
            if relation.target not in self.valid_files:
                continue
            if "chartsheet" in relation.Type:
                self.read_chartsheet(sheet, relation)
                continue
            relations = get_rels_path(relation.target)
            if relations in self.valid_files:
                get_dependents(self.archive, relations)
            found = _Sheet(self.wb, sheet.name, relation.target, self.shared_strings)
            found.sheet_state = sheet.state
            self.wb._sheets.append(found)


def _joined_string(xml):
    return Text.from_tree(fromstring(xml)[0]).content.replace("x005F_", "")


def load(raw):
    """The workbook as ``load_workbook(read_only=True, keep_links=False)`` opens it."""
    if _native is None:
        return openpyxl.load_workbook(io.BytesIO(raw), read_only=True, keep_links=False)
    reader = _Reader(io.BytesIO(raw), read_only=True, keep_links=False)
    reader.read()
    return reader.wb


def rows(sheet, value, number):
    """Lists of ``value(row, index, cell)`` for the cells of ``sheet.iter_rows()``.

    ``value`` leaves text and blanks as they are and makes a plain number ``number(value, format)``:
    the Rust module does these two without asking.
    """
    try:
        yield from _either_rows(sheet, value, number)
        return
    except Exception as error:
        failed = error
    try:
        if _native is not None:
            # openpyxl reads every sheet that states no dimensions when it opens the workbook, so damage in any of
            # them is what it reports. Not within the handler: an error raised there would name the first as its
            # context, and a damaged file would not be taken for one.
            for found in sheet.parent.worksheets:
                ReadOnlyWorksheet._get_size(found)
        raise failed
    finally:
        # The error holds this frame and, through its callers, the rows read so far.
        del failed


def _either_rows(sheet, value, number):
    given = 0
    if _native is not None:
        try:
            for row in _rows(sheet, value, number):
                given += 1
                yield row
            return
        except _native.Declined:
            pass
        ReadOnlyWorksheet._get_size(sheet)
        sheet.reset_dimensions()
    for row_no, cells in enumerate(sheet.iter_rows(values_only=False), 1):
        if row_no > given:
            yield [value(row_no, index, cell) for index, cell in enumerate(cells)]


def _rows(sheet, value, number):
    book = sheet.parent

    def parser(source):
        return WorkSheetParser(source, sheet._shared_strings, data_only=book.data_only, epoch=book.epoch,
                               date_formats=book._date_formats, timedelta_formats=book._timedelta_formats)

    def surroundings(xml):
        """openpyxl reads a sheet without its rows; whatever it finds wrong, it reports itself in the sheet."""
        try:
            parser(io.BytesIO(xml)).parse_dimensions()
            strange = next(parser(io.BytesIO(xml)).parse(), None) is not None
        except Exception as error:
            raise _native.Declined("openpyxl refuses the sheet around its rows") from error
        if strange:
            raise _native.Declined("rows outside the sheet data")

    # One parser for the sheet: a shared formula is stated once and used by later cells.
    cells = parser(None)

    def other(row_no, index, xml):
        return value(row_no, index, ReadOnlyCell(sheet, **cells.parse_cell(fromstring(xml)[0])))

    def number_format(style):
        """The format of a plain number; None sends it to openpyxl, which fails where a cell uses an undefined format."""
        try:
            return None if style in book._date_formats else ReadOnlyCell(sheet, 1, 1, None, style_id=style).number_format
        except IndexError:
            return None

    formats = [number_format(style) for style in range(len(book._cell_styles))]
    with sheet._get_source() as source:
        found = _native.Worksheet(source.read, sheet._shared_strings, formats, number, other)
        surroundings(found.before())
        yield from found
        surroundings(found.without_rows())
