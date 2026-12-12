"""Read a selected grid rectangle from the exact bytes displayed in the desktop Agent."""
import csv
from decimal import Decimal, ROUND_HALF_UP
import io
import re
import zipfile

from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

MAX_BYTES = 8 * 1024 * 1024
MAX_TEXT = 3800
MAX_CELLS = 2048


def _selected(address):
    if not isinstance(address, str) or not re.fullmatch(r'(?:[A-Z]{1,3}[1-9]\d{0,6}(?::[A-Z]{1,3}[1-9]\d{0,6})?|[A-Z]{1,3}:[A-Z]{1,3}|[1-9]\d{0,6}:[1-9]\d{0,6})', address):
        raise ValueError('invalid selection')
    c1, r1, c2, r2 = range_boundaries(address)
    left, top, right, bottom = c1 or 1, r1 or 1, c2 or 16384, r2 or 1048576
    if not (1 <= left <= right <= 16384 and 1 <= top <= bottom <= 1048576):
        raise ValueError('invalid selection')
    return left, top, right, bottom


class DisplayUnavailable(ValueError):
    """The selected value cannot be reproduced with its visible format."""


def _number_text(raw, fmt, date1904):
    """Only reproduce formats checked against FortuneSheet's displayed text."""
    from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel

    value = Decimal(str(raw))
    if not value.is_finite():
        raise DisplayUnavailable()
    fmt = fmt or 'General'
    if fmt == ';;;':
        return ''
    literal = re.fullmatch(r'"([^"]*)"', fmt)
    if literal:
        if value < 0:
            raise DisplayUnavailable()
        return literal[1]
    if fmt.lower() == 'general':
        # SSF switches to significant-digit/scientific notation outside this
        # ordinary range. Do not replace that display with raw XML digits.
        if value and (abs(value) < Decimal('0.0001') or abs(value) >= 10**10
                      or len(value.normalize().as_tuple().digits) > 10):
            raise DisplayUnavailable()
        return format(value.normalize(), 'f') if value else '0'
    pattern = re.fullmatch(r'(0{1,16}|#,##0)(?:\.(0{1,8}))?(%)?', fmt)
    if pattern:
        places = len(pattern[2] or '')
        if places and pattern[1].startswith('00'):
            raise DisplayUnavailable()
        raw_value = abs(value) * (100 if pattern[3] else 1)
        quantum = Decimal(1).scaleb(-places)
        # Binary ties and long mantissas can disagree with the renderer.
        if len(raw_value.as_tuple().digits) > 14 or raw_value/quantum % 1 == Decimal('0.5'):
            raise DisplayUnavailable()
        rounded = raw_value.quantize(quantum, rounding=ROUND_HALF_UP)
        digits = format(rounded, (',' if ',' in pattern[1] else '') + f'.{places}f')
        if pattern[1].startswith('0'):
            integer, dot, fraction = digits.partition('.')
            digits = integer.zfill(len(pattern[1])) + dot + fraction
        negative = value < 0
        if negative and not rounded:
            if pattern[1] != '0' or pattern[3]:
                # The display engine treats padded, grouped and percentage masks
                # differently at negative zero. Leave these to a single-cell quote.
                raise DisplayUnavailable()
            negative = False
        return ('-' if negative else '') + digits + (pattern[3] or '')
    dates = {'yyyy-mm-dd': '%Y-%m-%d', 'mm/dd/yyyy': '%m/%d/%Y', 'dd/mm/yyyy': '%d/%m/%Y'}
    if fmt.lower() in dates and 61 <= value <= 2957000:
        return from_excel(float(value), CALENDAR_MAC_1904 if date1904 else CALENDAR_WINDOWS_1900).strftime(dates[fmt.lower()])
    raise DisplayUnavailable()


def _xlsx_rows(raw, sheet, bounds):
    # Only material actually present in the displayed worksheet is enumerated.
    # Read original numeric XML strings. Binary floating point can round IDs,
    # long decimals and amounts before they ever reach the quotation.
    import posixpath
    import xml.etree.ElementTree as ET


    left, top, right, bottom = bounds
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos = archive.infolist()
        if len(infos) > 1024 or sum(i.file_size for i in infos) > 24 * 1024 * 1024:
            raise ValueError('workbook too large')
        book = ET.fromstring(archive.read('xl/workbook.xml'))
        rels = {node.get('Id'): node for node in ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))}
        date1904 = book.find('{*}workbookPr')
        date1904 = date1904 is not None and date1904.get('date1904') in ('1','true')
        sheets = [(n, rels[n.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id']])
                  for n in book.findall('.//{*}sheet')]
        sheets = [(n, rel) for n, rel in sheets if rel.get('Type','').endswith('/worksheet')]
        rel = next(rel for n, rel in sheets
                          if n.get('name') == sheet and n.get('state', 'visible') == 'visible')
        target = rel.get('Target', '')
        member = posixpath.normpath(target.lstrip('/') if target.startswith('/') else 'xl/' + target)
        if rel.get('TargetMode') == 'External' or not member.startswith('xl/'):
            raise ValueError('invalid sheet')
        # Some Excel formats intentionally suppress a value. Cached source
        # values are only quoted for ordinary, visibly rendered formats.
        styles = ET.fromstring(archive.read('xl/styles.xml')) if 'xl/styles.xml' in archive.namelist() else None
        from openpyxl.styles.numbers import BUILTIN_FORMATS
        masks = dict(BUILTIN_FORMATS)
        if styles is not None:
            masks.update({int(n.get('numFmtId')): n.get('formatCode','') for n in styles.findall('.//{*}numFmt')})
        formats = [int(n.get('numFmtId','0')) for n in styles.findall('./{*}cellXfs/{*}xf')] if styles is not None else []
        cells, shared_ids, hidden_columns = [], set(), []
        merged = []
        with archive.open(member) as stream:
            row = 0
            for _, element in ET.iterparse(stream):
                tag = element.tag.rsplit('}', 1)[-1]
                if tag == 'col' and (element.get('hidden') in ('1','true') or element.get('width')=='0'):
                    hidden_columns.append((int(element.get('min')), int(element.get('max'))))
                if tag == 'mergeCell':
                    merged.append(range_boundaries(element.attrib['ref']))
                    if len(merged)>8192:
                        raise DisplayUnavailable()
                if tag != 'row':
                    continue
                row = int(element.get('r', row+1))
                if top <= row <= bottom and element.get('hidden') not in ('1','true') and element.get('ht')!='0':
                    for cell in element.findall('{*}c'):
                        ref = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]*)', cell.get('r',''))
                        if not ref or int(ref[2]) != row:
                            continue
                        col = column_index_from_string(ref[1])
                        if not left <= col <= right or any(a <= col <= b for a,b in hidden_columns):
                            continue
                        style = int(cell.get('s','0'))
                        fmt = masks.get(formats[style], 'unknown') if 0 <= style < len(formats) else 'General'
                        kind = cell.get('t','n')
                        # A formula contributes only its saved result. No formula,
                        # external reference or format is evaluated here.
                        value = cell.findtext('{*}v', '')
                        if kind == 'inlineStr':
                            value = ''.join(n.text or '' for n in cell.findall('./{*}is/{*}t') + cell.findall('./{*}is/{*}r/{*}t'))
                        elif kind == 's' and value:
                            value = int(value)
                            shared_ids.add(value)
                        elif kind == 'b':
                            value = 'true' if value == '1' else 'false'
                        elif kind == 'n' and value:
                            value = _number_text(value,fmt,date1904)
                        elif kind == 'd':
                            raise DisplayUnavailable()
                        if value != '':
                            cells.append((row,col,kind,value))
                        if len(cells) > MAX_CELLS:
                            raise OverflowError('selection too large')
                element.clear()
        strings = {}
        if shared_ids:
            with archive.open('xl/sharedStrings.xml') as stream:
                index = 0
                for _, node in ET.iterparse(stream):
                    if node.tag.rsplit('}',1)[-1] == 'si':
                        if index in shared_ids:
                            strings[index] = ''.join(n.text or '' for n in node.findall('{*}t') + node.findall('./{*}r/{*}t'))
                        node.clear()
                        if len(strings) == len(shared_ids):
                            break
                        index += 1
        for box in merged:
            x1,y1,x2,y2 = box
            if max(left,x1)<=min(right,x2) and max(top,y1)<=min(bottom,y2):
                raise DisplayUnavailable()
        for r,c,kind,value in cells:
            yield r,c,strings[value] if kind == 's' else value


def _xls_rows(raw, sheet, bounds):
    import xlrd
    left,top,right,bottom = bounds
    book = xlrd.open_workbook(file_contents=raw, formatting_info=True, on_demand=True, ragged_rows=True, logfile=io.StringIO())
    try:
        tab = book.sheet_by_name(sheet)
        if any(max(left,clo+1)<=min(right,chi) and max(top,rlo+1)<=min(bottom,rhi)
               for rlo,rhi,clo,chi in tab.merged_cells):
            raise DisplayUnavailable()
        if tab.visibility:
            raise ValueError('hidden sheet')
        for r in range(top-1, min(bottom, tab.nrows)):
            if getattr(tab.rowinfo_map.get(r), 'hidden', False):
                continue
            for c in range(left-1, min(right,tab.row_len(r))):
                if getattr(tab.colinfo_map.get(c), 'hidden', False):
                    continue
                cell = tab.cell(r,c)
                fmt = book.format_map[book.xf_list[cell.xf_index].format_key].format_str
                if cell.ctype in (xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_DATE):
                    value = _number_text(cell.value,fmt,book.datemode==1)
                elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                    value = 'true' if cell.value else 'false'
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    value = xlrd.error_text_from_code.get(cell.value, '#ERROR')
                else:
                    value = cell.value
                yield r+1,c+1,value
    finally:
        book.release_resources()


def _delimited_cells(text, delimiter, bounds):
    # Papa Parse chooses one record terminator for the whole preview. Check
    # record boundaries after CSV unquoting so embedded newlines stay literal.
    left, top, right, bottom = bounds
    stream = io.StringIO(text, newline='')
    ending = None
    for r, row in enumerate(csv.reader(stream, delimiter=delimiter, strict=True), 1):
        end = stream.tell()
        if text[end-1:end] in ('\n', '\r'):
            separator = '\r\n' if text[end-2:end] == '\r\n' else text[end-1]
            if ending is not None and ending != separator:
                raise DisplayUnavailable()
            ending = separator
        if top <= r <= bottom:
            for c, value in enumerate(row[left-1:right], left):
                yield r, c, value


def quote_cells(raw, kind, sheet, address):
    if len(raw) > MAX_BYTES or not sheet or len(sheet) > 128 or kind not in ('xls','xlsx','csv','tsv'):
        raise ValueError('invalid workbook')
    bounds = _selected(address)
    if kind in ('csv','tsv'):
        if sheet != kind.upper():
            raise ValueError('invalid sheet')
        encoding = 'utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig'
        values = _delimited_cells(raw.decode(encoding), ',' if kind == 'csv' else '\t', bounds)
    else:
        values = (_xlsx_rows if kind=='xlsx' else _xls_rows)(raw,sheet,bounds)
    parts, used = [], 0
    for count, (r,c,value) in enumerate(values):
        if count >= MAX_CELLS:
            raise OverflowError('selection too large')
        if value is None or value == '':
            continue
        line = f'{get_column_letter(c)}{r} = {value}'
        if used + len(line) > MAX_TEXT:
            raise OverflowError('selection too large')
        used += len(line)+1
        parts.append(line)
    return '\n'.join(parts)
