"""Bounded, read-only cell lookup in an already verified retained original.

No financial interpretation, classification, filesystem extraction or writes.
Coordinates and headers come from the frozen journal/receipt, not a new parse.
"""
import csv
from bisect import bisect_right
from collections import Counter
import datetime as dt
import hashlib
import io
import json
import posixpath
import re
import stat
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager
from itertools import islice, pairwise

from . import feedback_import, rar_archive, source_column_use, table_archive, table_import


MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_STYLES_BYTES = 32 * 1024 * 1024
MAX_CELL_CHARS = 16384


def _physical_heading(column):
    return f"原始第{column}列"


def fits_physical_review(rows):
    """Check a bounded, source-only table against the original-cell review budget."""
    size = 0
    for row in rows:
        for column, value in enumerate(row, 1):
            size += len(value.encode("utf-8")) + len(_physical_heading(column).encode("utf-8"))
            if len(value) > MAX_CELL_CHARS or size > MAX_PAGE_BYTES:
                return False
    return True


def _csv_records(wrapper, delimiter):
    budget = [0]

    def lines():
        while line := wrapper.readline(MAX_PAGE_BYTES + 1):
            budget[0] += len(line)
            if budget[0] > MAX_PAGE_BYTES:
                raise ValueError('原始记录内容较大，请另存原件查看')
            yield line

    for row in csv.reader(lines(), delimiter=delimiter, strict=True):
        yield row
        budget[0] = 0


def _unknown_csv_delimiter(wrapper):
    """Resolve equivalent structural readings without materializing cell tables."""
    choices = []
    for delimiter in (',', '\t', ';', '|'):
        wrapper.seek(0)
        digest, width, multiple, valid = hashlib.sha256(), None, False, True
        try:
            for row in _csv_records(wrapper, delimiter):
                if width is None:
                    width = len(row)
                if row and any(value.strip() for value in row) and len(row) != width:
                    valid = False
                    break
                multiple = multiple or len(row) > 1
                digest.update(json.dumps(row, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n')
        except csv.Error:
            valid = False
        if valid:
            choices.append((delimiter, multiple, digest.digest()))
    if any(multiple for _, multiple, _ in choices):
        choices = [entry for entry in choices if entry[1]]
    distinct = {}
    for delimiter, _, digest in choices:
        distinct.setdefault(digest, delimiter)
    if len(distinct) != 1:
        raise ValueError('原始列结构不能唯一对应')
    return next(iter(distinct.values()))


def _balance_header_only(rows):
    if len(rows) < 2:
        return False
    labels = [table_import._norm(value) for value in rows[0]]
    own = [i for i, name in enumerate(labels, 1) if name in {"余额", "账面余额", "账户余额", "帐户余额"}]
    available = [i for i, name in enumerate(labels, 1) if name == "可用余额"]
    # Literal headings give positions even when the source body ends before
    # both fields. This is only a layout read of the unclassified source.
    if len(own) != 1 or len(available) != 1:
        return False
    first_balance = min(own[0], available[0])
    return all(1 < len(row) < first_balance for row in rows[1:])


def _layout_csv_delimiter(wrapper):
    """Find a unique small rectangular window after a possible one-cell note."""
    try:
        exact = _unknown_csv_delimiter(wrapper)
    except ValueError:
        exact = None
    if exact is not None:
        wrapper.seek(0)
        if any(len(row) > 1 for row in _csv_records(wrapper, exact)):
            return exact

    options = []
    for delimiter in (',', '\t', ';', '|'):
        wrapper.seek(0)
        try:
            if any(1 < len(left) == len(right) and any(left) and any(right)
                   for left, right in pairwise(islice(_csv_records(wrapper, delimiter), 32))):
                options.append(delimiter)
        except csv.Error:
            continue
    if len(options) > 1:
        raise ValueError('原始列分隔符存在歧义')
    if options:
        return options[0]

    for delimiter in (',', '\t', ';', '|'):
        wrapper.seek(0)
        try:
            sample = list(islice(_csv_records(wrapper, delimiter), 33))
        except csv.Error:
            continue
        if len(sample) <= 32 and _balance_header_only([row for row in sample if any(row)]):
            options.append(delimiter)
    if len(options) > 1:
        raise ValueError('原始列分隔符存在歧义')
    if options:
        return options[0]
    if exact is not None:
        return exact
    raise ValueError('原始列结构不能唯一对应')


@contextmanager
def _member(source, path, depth=0):
    """Follow only the registered exact member, including closed nested archives."""
    if depth > table_archive.MAX_DEPTH:
        raise ValueError('归档层级超出来源阅览范围')
    with rar_archive.open_archive(source) as archive:
        infos = archive.infolist()
        if len(infos) > table_archive.EVIDENCE_MAX_MEMBERS:
            raise ValueError('归档成员数超出来源阅览范围')
        seen, matches = set(), []
        for info in infos:
            name = table_archive._path(info.orig_filename)
            if name in seen or info.flag_bits & 1 or stat.S_IFMT(info.external_attr >> 16) == stat.S_IFLNK:
                raise ValueError('归档来源位置无法唯一核实')
            seen.add(name)
            if not info.is_dir() and (path == name or path.startswith(name + '/')):
                matches.append((name, info))
        if len(matches) != 1:
            raise ValueError('无法定位已登记的原始成员')
        name, info = matches[0]
        if not 0 <= info.file_size <= table_archive.MAX_MEMBER_BYTES:
            raise ValueError('归档成员超出来源阅览范围')
        with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode='w+b') as payload:
            size = 0
            with archive.open(info) as stream:
                while block := stream.read(min(1024 * 1024, table_archive.MAX_MEMBER_BYTES - size + 1)):
                    size += len(block)
                    if size > table_archive.MAX_MEMBER_BYTES:
                        raise ValueError('归档成员超出来源阅览范围')
                    payload.write(block)
            if size != info.file_size:
                raise ValueError('原始成员大小校验失败')
            payload.seek(0)
            if path == name:
                yield payload
            elif name.lower().endswith(('.zip', '.rar', '.7z')):
                with _member(payload, path[len(name) + 1:], depth + 1) as nested:
                    yield nested
            else:
                raise ValueError('无法定位已登记的原始成员')


_CSV_BLOCK = 128 * 1024
_CSV_MIN_POSITION = 1024


def _picked_csv(wrapper, delimiter, positions, check_width):
    """Return complete sparse rows or None for an ordinary full traversal.

    Decoding and delimiter selection belong to the same frozen reader. Rust
    checks the intervening record and field budgets and carries quote/CRLF
    state across blocks. The selected originals still use csv.reader. No
    result is returned before the complete selection is known to be valid.
    """
    from . import native
    if (not native.core or not positions or len(positions) > 8192 or MAX_PAGE_BYTES > 2 * 1024**2
            or any(type(i) is not int or not 0 < i < 2**63 for i in positions)
            or max(positions) < max(_CSV_MIN_POSITION, 8 * len(positions))):
        return None
    chosen = native.core.OriginalCsv(sorted(set(positions)), delimiter, MAX_PAGE_BYTES, csv.field_size_limit(),
                                      table_import.MAX_COLUMNS if check_width else 0)
    found, held = [], 0
    try:
        while True:
            block = wrapper.read(_CSV_BLOCK)
            response = chosen.feed(block, not block)
            if response is None:
                return None
            done, entries = response
            for number, text in entries:
                held += len(text)
                if held > 4 * MAX_PAGE_BYTES:
                    return None
                values = list(csv.reader([text], delimiter=delimiter, strict=True))
                if len(values) != 1:
                    return None
                found.append((number, values[0]))
            if done:
                return found
    except (csv.Error, UnicodeError):
        # Read-ahead may have crossed the last requested row. The streaming
        # reader is authoritative about exactly which errors are visible.
        return None


def _csv_selection(wrapper, delimiter, positions, check_width):
    chosen = _picked_csv(wrapper, delimiter, positions, check_width)
    if chosen is not None:
        yield from chosen
        return
    wrapper.seek(0)
    last = max(positions)
    for number, row in enumerate(_csv_records(wrapper, delimiter), 1):
        if check_width and number < last and len(row) > table_import.MAX_COLUMNS:
            raise ValueError("原始列数超出来源阅览范围")
        if number in positions:
            yield number, row
        if number >= last:
            break


@contextmanager
def csv_original_records(source, encoding, document, profile, *, for_layout=False, positions=None, check_width=False):
    """Reopen the frozen CSV layout and iterate its original logical rows."""
    if encoding not in {'utf-8-sig', 'utf-8', 'gb18030', 'gbk', 'utf-16'}:
        raise ValueError('来源编码未登记，无法读取原始单元格')
    csv.field_size_limit(max(csv.field_size_limit(), table_import.MAX_FIELD))
    wrapper = io.TextIOWrapper(source, encoding=encoding, newline='')
    try:
        header_row = document.get('header_row')
        expected = document.get('columns', [])
        choices = []
        delimiters = (',', '\t', ';', '|')
        if profile in table_import.PHYSICAL_CSV_SOURCE_PROFILES and 'csv_delimiter' in document:
            frozen = document['csv_delimiter']
            if frozen not in delimiters:
                raise ValueError('原件分隔符与登记不一致')
            delimiters = (frozen,)
        if (profile in (table_import.PREVIOUS_CSV_SOURCE_COLUMN_PROFILE, table_import.CSV_SOURCE_COLUMN_PROFILE)
                and not header_row and 'csv_delimiter' in document):
            choices = list(delimiters)
        elif header_row and expected:
            for delimiter in delimiters:
                wrapper.seek(0)
                try:
                    header = next(row for number, row in enumerate(_csv_records(wrapper, delimiter), 1) if number == header_row)
                except (csv.Error, StopIteration):
                    continue
                if table_import._columns(header, profile) == expected:
                    choices.append(delimiter)
        else:
            if for_layout:
                choices = [_layout_csv_delimiter(wrapper)]
            elif profile in table_import.SOURCE_CONTRACT_PROFILES:
                choices = [_unknown_csv_delimiter(wrapper)]
            elif profile in feedback_import.SUPPORTED_PROFILES:
                choices = [',']
            else:
                sample = wrapper.read(65536)
                try:
                    choices = [csv.Sniffer().sniff(sample, delimiters=',\t;|').delimiter]
                except csv.Error:
                    choices = [_unknown_csv_delimiter(wrapper)]
        if len(choices) != 1:
            raise ValueError('原始列结构不能与冻结表头唯一对应')
        wrapper.seek(0)
        yield (_csv_records(wrapper, choices[0]) if positions is None else
               _csv_selection(wrapper, choices[0], positions, check_width))
    finally:
        wrapper.detach()


def _csv_rows(source, encoding, document, wanted, profile, *, for_layout=False):
    from .services import book_scope
    if books := book_scope.active:
        return books.read_positions(source, wanted)
    result = {}
    with csv_original_records(source, encoding, document, profile, for_layout=for_layout, positions=wanted) as rows:
        for number, row in rows:
            if len(row) > table_import.MAX_COLUMNS or any(len(value) > table_import.MAX_FIELD for value in row):
                raise ValueError('原始单元格超出来源阅览范围')
            result[number] = row
    return result


class _Kinds(dict):
    """Cell kinds by (row, column), with the sheet's rendering of date cells beside them."""

    def __init__(self):
        super().__init__()
        self.shown = {}


def _xlsx_shown_dates(archive, workbook):
    """How this workbook's date cells read, by the import reader's own rule.

    Returns ``shown(style, serial text)``: the date, time or timestamp the import
    reads from a numeric cell whose style is a date format, else None. The style
    classes, the format of each style and the 1900/1904 epoch are openpyxl's,
    which the import reads with, so a row looked up again shows the value that
    was read: a clock time kept under a date-only format still shows, and under
    a date format 0.5 reads 12:00:00. Three cases keep the stored number: an
    elapsed-time format, a serial outside the calendar, and a negative serial
    (Excel shows no date for it). A stylesheet that is missing, oversized or
    unreadable converts nothing: the stored cells are still shown."""
    from openpyxl.styles.numbers import BUILTIN_FORMATS, BUILTIN_FORMATS_MAX_SIZE, is_datetime
    from openpyxl.styles.stylesheet import Stylesheet
    from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel
    try:
        if archive.getinfo('xl/styles.xml').file_size > MAX_STYLES_BYTES:
            raise ValueError('工作簿样式超出来源阅览范围')
        styles = Stylesheet.from_tree(ET.fromstring(archive.read('xl/styles.xml')))
        dates, elapsed = set(styles.date_formats), set(styles.timedelta_formats)
        # from_tree renumbers custom formats to 164 + their position in number_formats,
        # as ReadOnlyCell.number_format reads them; the file's own ids no longer apply.
        formats = [styles.number_formats[style.numFmtId - BUILTIN_FORMATS_MAX_SIZE] if style.numFmtId >= BUILTIN_FORMATS_MAX_SIZE
                   else BUILTIN_FORMATS.get(style.numFmtId, 'General') for style in styles.cell_styles]
    except Exception:
        return lambda style, text: None
    properties = workbook.find('{*}workbookPr')
    epoch = (CALENDAR_MAC_1904 if properties is not None and properties.attrib.get('date1904', '0').lower() in {'1', 'true'}
             else CALENDAR_WINDOWS_1900)

    def shown(style, text):
        if style not in dates or style in elapsed or style >= len(formats):
            return None
        try:
            serial = float(text) if any(mark in text for mark in '.eE') else int(text)
            # Excel shows no date for a negative serial; it stays the stored number.
            if serial < 0:
                return None
            value = from_excel(serial, epoch)
        except (ValueError, OverflowError):
            return None
        if table_import._shown_date_only(value, formats[style], is_datetime):
            value = value.date() if isinstance(value, dt.datetime) else value
        return _scalar(value)
    return shown


def _xlsx_rows(source, sheet_index, sheet_name, wanted, *, source_columns=None, value_budget=MAX_PAGE_BYTES, shown_dates=False):
    """Stream original XML scalars; never round-trip floats or execute formulas.

    The scalars are always the stored ones. With ``shown_dates`` the returned
    kinds also carry ``shown``: for each date cell, how the sheet shows it."""
    def metadata(archive, name):
        if archive.getinfo(name).file_size > MAX_PAGE_BYTES:
            raise ValueError('工作簿元数据超出来源阅览范围')
        return ET.fromstring(archive.read(name))

    with zipfile.ZipFile(source) as archive:
        infos = archive.infolist()
        if len(infos) > 2048 or sum(info.file_size for info in infos) > 300 * 1024 * 1024:
            raise ValueError('工作簿展开大小超出来源阅览范围')
        links = {item.attrib['Id']: item for item in metadata(archive, 'xl/_rels/workbook.xml.rels')}
        workbook = metadata(archive, 'xl/workbook.xml')
        shown = _xlsx_shown_dates(archive, workbook) if shown_dates else None
        sheets = [sheet for sheet in workbook.findall('.//{*}sheet')
                  if links[next(value for key, value in sheet.attrib.items() if key.endswith('}id'))].attrib.get('Type', '').endswith('/worksheet')]
        sheet = sheets[sheet_index - 1]
        if sheet_name and sheet.attrib['name'] != sheet_name:
            raise ValueError('工作表与冻结来源不一致')
        rid = next(value for key, value in sheet.attrib.items() if key.endswith('}id'))
        relation = links[rid]
        if relation.attrib.get('TargetMode') == 'External':
            raise ValueError('不读取外部工作表')
        target = relation.attrib['Target']
        path = posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'xl/' + target)
        if not path.startswith('xl/') or '\\' in path:
            raise ValueError('工作表来源位置无效')
        result, strings, kinds, size = {}, set(), _Kinds(), 0
        last_requested = max(wanted)
        number, previous_row, previous_column, parent = None, 0, 0, None
        with archive.open(path) as stream:
            for event, node in ET.iterparse(stream, events=('start', 'end')):
                tag = node.tag.rsplit('}', 1)[-1]
                if event == 'start':
                    if tag == 'sheetData':
                        parent = node
                    elif tag == 'row':
                        number = int(node.attrib.get('r', previous_row + 1))
                        if source_columns is not None and number <= previous_row:
                            raise ValueError('工作表物理行序不唯一')
                        if source_columns is not None and number > last_requested:
                            raise ValueError('物理行超出已登记的完整账段')
                        previous_row = number
                        previous_column = 0
                        if number in wanted:
                            result[number] = []
                    continue
                if tag == 'c':
                    if number in wanted:
                        cells = result[number]
                        column = previous_column + 1 if source_columns is not None else len(cells) + 1
                        if 'r' in node.attrib:
                            coordinate = re.fullmatch(r'([A-Z]+)([0-9]+)', node.attrib['r'])
                            if coordinate is None or (source_columns is not None and int(coordinate[2]) != number):
                                raise ValueError('工作表单元格坐标无效')
                            column = 0
                            for char in coordinate[1]:
                                column = column * 26 + ord(char) - 64
                        if not 1 <= column <= table_import.MAX_COLUMNS:
                            raise ValueError('原始列数超出来源阅览范围')
                        if source_columns is not None:
                            if column <= previous_column:
                                raise ValueError('工作表物理列序不唯一')
                            previous_column = column
                            if number != 1 and column not in source_columns:
                                node.clear()
                                continue
                        cells.extend([''] * (column - len(cells)))
                        formula, value = node.find('{*}f'), node.find('{*}v')
                        kind = node.attrib.get('t')
                        kinds[number, column] = 'formula' if formula is not None else {'s': 'text', 'str': 'text', 'inlineStr': 'text', 'd': 'date', 'b': 'boolean', 'e': 'error'}.get(kind, 'number')
                        if formula is not None:
                            if not formula.text:
                                raise ValueError('共享公式原文暂无法读取')
                            text = '=' + formula.text
                        elif kind == 'inlineStr':
                            inline = node.find('{*}is')
                            text = ''.join(n.text or '' for n in [*inline.findall('{*}t'), *inline.findall('{*}r/{*}t')]) if inline is not None else ''
                        elif kind == 's' and value is not None:
                            text = ('shared', int(value.text)); strings.add(text[1])
                        else:
                            text = value.text or '' if value is not None else ''
                            if shown is not None and text and kind in (None, 'n'):
                                date = shown(int(node.attrib.get('s', 0)), text)
                                if date is not None:
                                    kinds.shown[number, column] = date
                        if isinstance(text, str):
                            size += len(text.encode('utf-8'))
                            if len(text) > 16384 or size > value_budget:
                                raise ValueError('原始页内容较大，请另存原件查看')
                        cells[column - 1] = text
                    node.clear()
                elif tag == 'row':
                    node.clear()
                    if parent is not None:
                        parent.clear()
                    if source_columns is None and number >= last_requested:
                        break
        shared = {}
        if strings:
            last_string = max(strings)
            with archive.open('xl/sharedStrings.xml') as stream:
                index, root = 0, None
                for event, node in ET.iterparse(stream, events=('start', 'end')):
                    if event == 'start':
                        if root is None:
                            root = node
                        continue
                    if node.tag.rsplit('}', 1)[-1] != 'si':
                        continue
                    if index in strings:
                        text = ''.join(n.text or '' for n in [*node.findall('{*}t'), *node.findall('{*}r/{*}t')])
                        size += len(text.encode('utf-8'))
                        if len(text) > 16384 or size > value_budget:
                            raise ValueError('原始页内容较大，请另存原件查看')
                        shared[index] = text
                    node.clear()
                    if root is not None:
                        root.clear()
                    if index >= last_string:
                        break
                    index += 1
        return {number: [shared[value[1]] if isinstance(value, tuple) else value for value in result.get(number, [])] for number in wanted}, kinds


def _xls_rows(source, sheet_index, sheet_name, wanted, *, pdf=False):
    import olefile
    import xlrd
    from . import table_xls
    raw = source.read(table_import.MAX_BYTES + 1)
    if len(raw) > table_import.MAX_BYTES:
        raise ValueError('工作簿超出来源阅览范围')
    if not raw.startswith(table_xls.OLE_MAGIC):
        # An HTML table, Excel 2003 XML or OOXML saved under a BIFF name is
        # read back through the same reader that registered it.
        sheets = table_xls.read_workbook(raw, pdf=pdf)
        if not 1 <= sheet_index <= len(sheets) or sheet_name and sheets[sheet_index - 1]['name'] != sheet_name:
            raise ValueError('工作表与冻结来源不一致')
        result, kinds = {}, {}
        for number, row in enumerate(sheets[sheet_index - 1]['rows'], 1):
            if number in wanted:
                if any(isinstance(value, table_import._WorkbookValue) and value.formula for value in row):
                    raise ValueError('XLS公式原文暂无法读取')
                result[number] = [_scalar(table_import._raw(value)) for value in row]
                for column, value in enumerate(row, 1):
                    item = table_import._raw(value)
                    kinds[number, column] = ('boolean' if isinstance(item, bool) else 'error' if isinstance(value, table_import._WorkbookValue) and value.invalid_type
                                             else 'date' if isinstance(item, (dt.date, dt.time)) else 'number' if isinstance(item, (int, float)) else 'text')
            if number >= max(wanted):
                break
        return result, kinds
    with olefile.OleFileIO(io.BytesIO(raw), write_mode=False, raise_defects=olefile.DEFECT_INCORRECT) as container:
        paths = [p for p in container.listdir() if len(p) == 1 and p[0].casefold() in {'workbook', 'book'}]
        if len(paths) != 1 or container.get_size(paths[0]) > table_import.MAX_BYTES:
            raise ValueError('工作簿流不能唯一核实')
        metadata = table_xls._metadata(container.openstream(paths[0]).read())
    source_sheet = [sheet for sheet in metadata if sheet.worksheet][sheet_index - 1]
    if sheet_name and source_sheet.name != sheet_name:
        raise ValueError('工作表与冻结来源不一致')
    book = xlrd.open_workbook(file_contents=raw, formatting_info=True, on_demand=True, ragged_rows=True, logfile=io.StringIO())
    try:
        result, kinds = {}, {}
        for number, row in enumerate(table_xls._rows(book.sheet_by_name(source_sheet.name), book, source_sheet), 1):
            if number in wanted:
                # BIFF8 keeps no formula text this reader can show: a formula
                # cell shows the result the workbook stored, marked as a formula.
                result[number] = [_scalar(table_import._raw(value)) for value in row]
                for column, value in enumerate(row, 1):
                    raw = table_import._raw(value)
                    kinds[number, column] = ('formula' if isinstance(value, table_import._WorkbookValue) and value.formula
                                             else 'boolean' if isinstance(raw, bool) else 'error' if isinstance(value, table_import._WorkbookValue) and value.invalid_type
                                             else 'date' if isinstance(raw, (dt.date, dt.time)) else 'number' if isinstance(raw, (int, float)) else 'text')
            if number >= max(wanted):
                break
        return result, kinds
    finally:
        book.release_resources()


def _scalar(value):
    if value is None:
        return ''
    if isinstance(value, dt.datetime):
        return value.isoformat(sep=' ')
    if isinstance(value, (dt.date, dt.time)):
        return value.isoformat()
    return str(value)


def read_cells(source, suffix, member, document, evidence, positions, profile, *, for_layout=False,
               physical_presence=False, shown_dates=False):
    if not positions:
        return {}
    # A frozen v185 table may carry a physical scope from the old reference
    # reader. Honor that geometry without running either old interpretation.
    source_header = (profile in table_import.CSV_REPORTED_HEADER_PROFILES
                     or profile == table_import.STANDALONE_ACCOUNT_FEEDBACK_PROFILE
                     or profile in table_import.reported_account_material.LISTING_RECEIPT_PROFILES
                     or profile == table_import.AMBIGUOUS_CSV_SOURCE_PROFILE
                     and member["role"] == "table" and source_column_use.SCOPE in document)
    by_position = source_header or profile in {table_import.table_tiered_headers.PROFILE, table_import.table_tiered_headers.GROUPED_PROFILE}
    parents = set(document.get('tier_parent_rows', ())) if by_position else set()
    headers = sorted({n for n in [document.get('header_row'), *document.get('header_rows', [])] if isinstance(n, int) and n > 0})
    selected_headers = {number: number if number in parents else
                        headers[index - 1] if (index := bisect_right(headers, number)) else None for number in positions}
    wanted = set(positions) | {number for number in selected_headers.values() if number is not None}
    path = member['member_path']
    workbook = member['encoding'] in {'xlsx', 'xls'}
    physical = path.rsplit('/worksheets/', 1)[0] if workbook and '/worksheets/' in path else path

    def read(stream):
        if workbook:
            match = re.search(r'(?:^|/)worksheets/([0-9]{4})$', path)
            if match is None:
                raise ValueError('工作表坐标未登记')
            if member['encoding'] == 'xlsx':
                return _xlsx_rows(stream, int(match[1]), document.get('sheet', ''), wanted, shown_dates=shown_dates)
            return _xls_rows(stream, int(match[1]), document.get('sheet', ''), wanted, pdf=physical == path)
        return _csv_rows(stream, member['encoding'], document, wanted, profile, for_layout=for_layout), {}

    if suffix in {'.zip', '.rar', '.7z'}:
        with _member(source, physical) as stream:
            rows, kinds = read(stream)
    else:
        rows, kinds = read(source)
    result, size = {}, 0
    bindings, named = {}, {}
    for entry in evidence:
        if not (field := entry.get('field')):
            continue
        if by_position:
            if not (column := entry.get('column_index')) or 'header_row' not in entry:
                continue
            rows_with_claims = [entry['header_row']]
            if 'parent_row' in entry:
                rows_with_claims.append(entry['parent_row'])
            for row in rows_with_claims:
                if field not in (fields := bindings.setdefault((row, column), [])):
                    fields.append(field)
            continue
        # A recorded role belongs to its own header region and physical column:
        # a same-named column of another region or an auxiliary member is not it.
        header_row, column = entry.get('header_row'), entry.get('column_index')
        if header_row is not None and column is not None:
            fields = bindings.setdefault((str(header_row), str(column)), [])
        elif header_row is None and column is None:
            fields = named.setdefault(entry.get('column'), [])
        else:
            continue
        if field not in fields:
            fields.append(field)
    # Historical name-only evidence identifies a column only in one recorded
    # header where its display label occurs exactly once. Positional evidence
    # wins whole: name-only entries (the feedback mapping fallback and its
    # status column) are only read for receipts that record no positions.
    if named and not bindings and not by_position and len(headers) == 1:
        labels = table_import._columns(rows.get(headers[0], []), profile)
        counts = Counter(labels)
        for index, label in enumerate(labels, 1):
            if counts[label] == 1 and label in named:
                bindings[str(headers[0]), str(index)] = named[label]
    for number in positions:
        if number not in rows:
            raise ValueError('原始行与已登记位置不一致')
        header_number = selected_headers[number]
        physical_bank_scope = profile in table_import.CSV_SHORT_HEADER_BANK_PROFILES
        physical_only = profile in {table_import.CSV_PHYSICAL_SOURCE_PROFILE, table_import.PREVIOUS_CSV_SOURCE_COLUMN_PROFILE,
                                    *table_import.CSV_COLUMN_USE_PROFILES}
        raw_header = rows.get(header_number, [])
        scope = document.get(source_column_use.SCOPE)
        source_aligned = source_header and scope and scope[0] == header_number < number <= scope[1] and len(rows[number]) == len(raw_header)
        raw_direction = (document.get(source_column_use.DIRECTION_COLUMN)
                         if profile in table_import.CSV_PHYSICAL_DIRECTION_COLUMN_PROFILES and scope
                         and scope[0] == header_number < number <= scope[1] and len(rows[number]) == len(raw_header)
                         and any(value.strip() for value in rows[number]) else None)
        # A complete-row-only reader held the short record precisely because
        # the gap was not proved optional. Keep its cells and table location,
        # without assigning the header's financial roles by array offset.
        incomplete_place = profile in {table_import.CSV_REPORTED_PLACE_TAIL_PROFILE,
                                       *table_import.CSV_TAIL_COMPLETE_ROW_PROFILES,
                                       *table_import.CSV_DIRECT_ORIGINAL_PROFILES} and len(rows[number]) != len(raw_header)
        names = table_import._columns(raw_header, profile)
        bank_roles = {}
        if physical_bank_scope and number != header_number and len(rows[number]) == len(raw_header) + 1:
            if bank_fields := table_import._short_header_bank_fields(raw_header):
                _, proved = table_import._short_header_bank_cells(rows[number], bank_fields, profile)
                bank_roles = {column: [role] for column, role in proved.values()}
        cells = []
        for index, value in enumerate(rows[number]):
            raw_position = physical_bank_scope or physical_only or incomplete_place or source_header and not source_aligned
            if source_aligned:
                header = raw_header[index]
            else:
                header = names[index] if index < len(names) and not raw_position else _physical_heading(index + 1)
            fields = bank_roles.get(index, []) if raw_position else bindings.get((str(header_number), str(index + 1)), [])
            if profile in {table_import.PREVIOUS_CSV_REPORTED_MARKER_HEADER_PROFILE,
                           table_import.CSV_REPORTED_MARKER_HEADER_PROFILE} and not value.strip():
                fields = [field for field in fields if field != "direction"]
            if index + 1 == raw_direction:
                header, fields = raw_header[index], ['direction']
            size += len(value.encode('utf-8')) + len(header.encode('utf-8'))
            if len(value) > MAX_CELL_CHARS or size > MAX_PAGE_BYTES:
                raise ValueError('原始页内容较大，请另存原件查看')
            position = (number, index + 1)
            cell = {'column': index + 1, 'header': header, 'value': value, 'fields': fields,
                    'kind': kinds.get(position, 'text')}
            if shown_dates and position in getattr(kinds, 'shown', ()):
                cell['shown'] = kinds.shown[position]
            if physical_presence:
                # XLSX has physical cell records even for explicitly empty cells.
                cell['present'] = member['encoding'] != 'xlsx' or position in kinds
                if header_number is not None and (source_aligned or not source_header and (
                        profile not in table_import.CSV_COLUMN_USE_PROFILES
                        or scope and scope[0] <= number <= scope[1])):
                    cell['header_row'] = header_number
            cells.append(cell)
        result[number] = cells
    return result


# Whole-region reading for column statistics (services.import_column_values).
# Not bounded by the page budget above; bounded by the parse limits and, for a
# workbook's shared strings, by SHARED_STRING_BYTES (M4).
SHARED_STRING_BYTES = 64 * 1024 * 1024
# The text encodings a CSV member is registered under (csv_original_records).
CSV_ENCODINGS = frozenset({'utf-8-sig', 'utf-8', 'gb18030', 'gbk', 'utf-16'})


def _xlsx_shared_strings(archive, budget):
    if 'xl/sharedStrings.xml' not in archive.namelist():
        return []
    strings, size = [], 0
    with archive.open('xl/sharedStrings.xml') as stream:
        root = None
        for event, node in ET.iterparse(stream, events=('start', 'end')):
            if event == 'start':
                if root is None:
                    root = node
                continue
            if node.tag.rsplit('}', 1)[-1] != 'si':
                continue
            text = ''.join(n.text or '' for n in [*node.findall('{*}t'), *node.findall('{*}r/{*}t')])
            size += len(text.encode('utf-8'))
            if size > budget:
                raise ValueError('工作簿共享字符串超出整列读取范围')
            strings.append(text)
            node.clear()
            root.clear()
    return strings


def _xlsx_region(source, sheet_index, sheet_name, first, last, budget):
    """Stream one worksheet's rows ``first..last`` as {column: (kind, text)}; shared strings read once, bounded."""
    with zipfile.ZipFile(source) as archive:
        infos = archive.infolist()
        if len(infos) > 2048 or sum(info.file_size for info in infos) > 300 * 1024 * 1024:
            raise ValueError('工作簿展开大小超出来源阅览范围')

        def metadata(name):
            if archive.getinfo(name).file_size > MAX_PAGE_BYTES:
                raise ValueError('工作簿元数据超出来源阅览范围')
            return ET.fromstring(archive.read(name))
        links = {item.attrib['Id']: item for item in metadata('xl/_rels/workbook.xml.rels')}
        sheets = [sheet for sheet in metadata('xl/workbook.xml').findall('.//{*}sheet')
                  if links[next(value for key, value in sheet.attrib.items() if key.endswith('}id'))].attrib.get('Type', '').endswith('/worksheet')]
        sheet = sheets[sheet_index - 1]
        if sheet_name and sheet.attrib['name'] != sheet_name:
            raise ValueError('工作表与冻结来源不一致')
        relation = links[next(value for key, value in sheet.attrib.items() if key.endswith('}id'))]
        if relation.attrib.get('TargetMode') == 'External':
            raise ValueError('不读取外部工作表')
        target = relation.attrib['Target']
        path = posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'xl/' + target)
        if not path.startswith('xl/') or '\\' in path:
            raise ValueError('工作表来源位置无效')
        shared = _xlsx_shared_strings(archive, budget)
        kinds_of = {'s': 'text', 'str': 'text', 'inlineStr': 'text', 'd': 'date', 'b': 'boolean', 'e': 'error'}
        with archive.open(path) as stream:
            number, previous, cells, parent = None, 0, None, None
            for event, node in ET.iterparse(stream, events=('start', 'end')):
                tag = node.tag.rsplit('}', 1)[-1]
                if event == 'start':
                    if tag == 'sheetData':
                        parent = node
                    elif tag == 'row':
                        number = int(node.attrib.get('r', previous + 1))
                        previous = number
                        cells = {} if first <= number <= last else None
                    continue
                if tag == 'c' and cells is not None:
                    coordinate = re.fullmatch(r'([A-Z]+)([0-9]+)', node.attrib.get('r', ''))
                    column = len(cells) + 1
                    if coordinate is not None:
                        column = 0
                        for char in coordinate[1]:
                            column = column * 26 + ord(char) - 64
                    if not 1 <= column <= table_import.MAX_COLUMNS:
                        raise ValueError('原始列数超出来源阅览范围')
                    formula, value, kind = node.find('{*}f'), node.find('{*}v'), node.attrib.get('t')
                    if kind == 'inlineStr':
                        inline = node.find('{*}is')
                        text = ''.join(n.text or '' for n in [*inline.findall('{*}t'), *inline.findall('{*}r/{*}t')]) if inline is not None else ''
                    elif kind == 's' and value is not None:
                        position = int(value.text)
                        if not 0 <= position < len(shared):
                            raise ValueError('共享字符串位置无效')
                        text = shared[position]
                    else:
                        text = value.text or '' if value is not None else ''
                    cells[column] = ('formula' if formula is not None else kinds_of.get(kind, 'number'), text)
                    node.clear()
                elif tag == 'row':
                    if cells is not None:
                        yield number, cells
                    node.clear()
                    if parent is not None:
                        parent.clear()
                    if number is not None and number >= last:
                        return


def iter_region_rows(source, suffix, member, document, profile, first, last, *,
                     shared_string_bytes=SHARED_STRING_BYTES, positions=None):
    """Yield ``(row number, {column: (kind, text)})`` for every physical row ``first..last`` of one region.

    Read-only, in source order, with no interpretation: a CSV cell is
    ``("text", value)``; a workbook cell carries its stored type (number,
    date, boolean, error, formula or text). Rows absent from a workbook are
    not yielded. Raises ValueError (as read_cells) when the original cannot
    be read back as registered.
    """
    path = member['member_path']
    workbook = member['encoding'] in {'xlsx', 'xls'}
    physical = path.rsplit('/worksheets/', 1)[0] if workbook and '/worksheets/' in path else path

    def rows(stream):
        if member['encoding'] == 'xlsx':
            match = re.search(r'(?:^|/)worksheets/([0-9]{4})$', path)
            if match is None:
                raise ValueError('工作表坐标未登记')
            yield from _xlsx_region(stream, int(match[1]), document.get('sheet', ''), first, last, shared_string_bytes)
        elif member['encoding'] == 'xls':
            match = re.search(r'(?:^|/)worksheets/([0-9]{4})$', path)
            if match is None:
                raise ValueError('工作表坐标未登记')
            found, kinds = _xls_rows(stream, int(match[1]), document.get('sheet', ''), set(range(first, last + 1)),
                                     pdf=physical == path)
            for number in sorted(found):
                yield number, {column: (kinds.get((number, column), 'text'), value)
                               for column, value in enumerate(found[number], 1)}
        else:
            # The complete iterator consumes one further logical record
            # before noticing the end of the region. Check it in both paths.
            selected = ({n for n in positions if first <= n <= last} | {last + 1}
                        if first == 1 and positions is not None else None)
            with csv_original_records(stream, member['encoding'], document, profile,
                                      positions=selected, check_width=True) as records:
                for number, values in (records if selected is not None else enumerate(records, 1)):
                    if number > last:
                        break
                    if number >= first:
                        if len(values) > table_import.MAX_COLUMNS:
                            raise ValueError('原始列数超出来源阅览范围')
                        yield number, {column: ('text', value) for column, value in enumerate(values, 1)}

    if suffix in {'.zip', '.rar', '.7z'}:
        with _member(source, physical) as stream:
            yield from rows(stream)
    else:
        yield from rows(source)
