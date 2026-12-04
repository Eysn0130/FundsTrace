"""HTML tables and Excel 2003 XML spreadsheets that were saved under a workbook name.

Online-banking exports often write an HTML table or SpreadsheetML into a
``.xls`` file. Both are read as text only: no script, style, link, entity,
formula or macro is evaluated. Each reader returns the sheet dictionaries of
the BIFF reader, so the ordinary table rules decide headers and values.
"""
import codecs
import datetime as dt
import hashlib
from html.parser import HTMLParser
import json
import re

_BOMS = ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16"))
_HTML_TAG = re.compile(r"<(?:!doctype\s+html|html|head|body|meta|title|table)\b", re.IGNORECASE)
_SPREADSHEET_NS = "urn:schemas-microsoft-com:office:spreadsheet"
_CHARSET = re.compile(rb"""charset\s*=\s*["']?\s*([A-Za-z0-9_.:-]{1,40})""", re.IGNORECASE)
_SPACE = re.compile(r"\s+")


def _head(raw, size=4096):
    for mark, encoding in _BOMS:
        if raw.startswith(mark):
            return raw[len(mark):size].decode(encoding.replace("-sig", ""), errors="ignore")
    return raw[:size].decode("latin-1")


def kind(raw):
    """'spreadsheetml', 'html' or None, from the leading bytes only."""
    head = _head(raw).lstrip()
    if head.startswith("<?xml") or head.startswith("<Workbook"):
        return "spreadsheetml" if _SPREADSHEET_NS in head else None
    if head.startswith("<") and _HTML_TAG.search(head):
        return "html"
    return None


def _error(message):
    from .table_import import TableImportError
    return TableImportError(message)


def _decode_html(raw):
    for mark, encoding in _BOMS:
        if raw.startswith(mark):
            candidates = (encoding,)
            break
    else:
        declared = _CHARSET.search(raw[:4096])
        candidates = ()
        if declared:
            try:
                name = codecs.lookup(declared[1].decode("ascii")).name
            except LookupError:
                name = None
            # GB2312/GBK pages are read with their strict GB18030 superset.
            candidates = ("gb18030",) if name in {"gb2312", "gbk", "gb18030", "hz"} else (name,) if name else ()
        candidates = candidates or ("utf-8", "gb18030")
    for encoding in candidates:
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    raise _error("HTML表格编码无法安全识别，文件未接纳")


class _Tables(HTMLParser):
    """Collect every table's cells; a nested table never leaks into its parent cell."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.stack, self.skip = [], [], 0

    def _close_cell(self, table):
        if table["cell"] is not None:
            text, colspan, rowspan = table["cell"]
            table["row"].append((_SPACE.sub(" ", "".join(text).replace("\xa0", " ")).strip(), colspan, rowspan))
            table["cell"] = None

    def _close_row(self, table):
        self._close_cell(table)
        if table["row"] is not None:
            table["rows"].append(table["row"])
            table["row"] = None

    @staticmethod
    def _span(attributes, name, limit):
        try:
            value = int(dict(attributes).get(name) or 1)
        except ValueError:
            return 1
        return min(max(value, 1), limit)

    def handle_starttag(self, tag, attributes):
        from .table_import import MAX_COLUMNS, MAX_RECORDS
        if tag in {"script", "style"}:
            self.skip += 1
        elif tag == "table":
            table = {"rows": [], "row": None, "cell": None, "header": False}
            self.tables.append(table)
            self.stack.append(table)
        elif self.stack and tag == "tr":
            self._close_row(self.stack[-1])
            self.stack[-1]["row"] = []
        elif self.stack and tag in {"td", "th"}:
            table = self.stack[-1]
            self._close_cell(table)
            if table["row"] is None:
                table["row"] = []
            table["header"] |= tag == "th"
            table["cell"] = ([], self._span(attributes, "colspan", MAX_COLUMNS), self._span(attributes, "rowspan", MAX_RECORDS))
        elif self.stack and tag == "br" and self.stack[-1]["cell"] is not None:
            self.stack[-1]["cell"][0].append(" ")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.skip = max(self.skip - 1, 0)
        elif tag == "table" and self.stack:
            self._close_row(self.stack.pop())
        elif self.stack and tag == "tr":
            self._close_row(self.stack[-1])
        elif self.stack and tag in {"td", "th"}:
            self._close_cell(self.stack[-1])

    def handle_data(self, data):
        if not self.skip and self.stack and self.stack[-1]["cell"] is not None:
            self.stack[-1]["cell"][0].append(data)


def _grid(rows):
    """Place cells on their physical grid; spanned positions stay empty, as in a merged range."""
    from .table_import import MAX_COLUMNS
    occupied, grid = {}, []
    for index, cells in enumerate(rows):
        row, column = [], 0
        for text, colspan, rowspan in cells:
            while occupied.get((index, column)):
                row.append(None)
                column += 1
            row.append(text or None)
            row.extend([None] * (colspan - 1))
            for below in range(1, rowspan):
                for offset in range(colspan):
                    occupied[(index + below, column + offset)] = True
            column += colspan
            if column > MAX_COLUMNS:
                from .table_import import table_size_error
                raise table_size_error()
        while occupied.pop((index, len(row)), False):
            row.append(None)
        while row and row[-1] is None:
            row.pop()
        grid.append(row)
    return grid


def _sheet(raw, index, name, rows):
    from .table_import import _collect_rows
    rows = _collect_rows(rows)
    width = max((len(row) for row in rows), default=0)
    for row in rows:
        row.extend([None] * (width - len(row)))
    digest = hashlib.sha256(raw).hexdigest()
    return {"path": f"worksheets/{index:04d}", "name": name, "rows": rows,
            "sha256": hashlib.sha256(json.dumps([digest, index, name], ensure_ascii=False).encode()).hexdigest(),
            "size": 0, "encoding": "xls", "delimiter": ""}


def read_html(raw):
    """Read the first table that has a header: a <th> cell, or two rows of several filled cells."""
    parser = _Tables()
    try:
        parser.feed(_decode_html(raw))
        parser.close()
    except AssertionError:
        raise _error("HTML表格结构无法安全识别，文件未接纳") from None
    for table in parser.tables:
        while parser.stack:
            parser._close_row(parser.stack.pop())
        filled = sum(1 for cells in table["rows"] if sum(1 for text, _, _ in cells if text) >= 2)
        if table["header"] or filled >= 2:
            position = parser.tables.index(table) + 1
            # The name records which physical table of the page was read.
            return [_sheet(raw, 1, f"表格{position}", _grid(table["rows"]))]
    raise _error("网页文件中没有带表头的表格，文件未接纳")


_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def is_docx(raw):
    import io
    import zipfile
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            return "word/document.xml" in package.namelist()
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError):
        return False


def read_docx(raw):
    """Read the first table with a header from a Word document; nothing else in it is run or read."""
    import io
    import zipfile
    from xml.etree import ElementTree
    from .table_import import MAX_BYTES, MAX_COLUMNS, TableImportError
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            info = package.getinfo("word/document.xml")
            if info.flag_bits & 1 or not 0 <= info.file_size <= MAX_BYTES:
                raise _error("Word文档已加密或超出安全处理范围，文件未接纳")
            document = package.read(info)
    except TableImportError:
        raise
    except (zipfile.BadZipFile, KeyError, OSError, RuntimeError, ValueError):
        raise _error("Word文档结构损坏，文件未接纳") from None
    if re.search(rb"<!(?:DOCTYPE|ENTITY)", document[:65536], re.IGNORECASE):
        raise _error("Word文档含有实体声明，文件未接纳")
    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError:
        raise _error("Word文档结构损坏，文件未接纳") from None
    for position, table in enumerate(root.iter(f"{_WORD}tbl"), 1):
        cells_by_row = []
        for row in table.findall(f"{_WORD}tr"):
            cells = []
            for cell in row.findall(f"{_WORD}tc"):
                properties = cell.find(f"{_WORD}tcPr")
                span = properties.find(f"{_WORD}gridSpan") if properties is not None else None
                merge = properties.find(f"{_WORD}vMerge") if properties is not None else None
                try:
                    colspan = min(max(int(span.get(f"{_WORD}val")), 1), MAX_COLUMNS) if span is not None else 1
                except (TypeError, ValueError):
                    colspan = 1
                # A vertically merged continuation shows nothing of its own.
                continued = merge is not None and merge.get(f"{_WORD}val") != "restart"
                text = " ".join("".join(node.text or "" for node in paragraph.iter(f"{_WORD}t"))
                                for paragraph in cell.findall(f"{_WORD}p"))
                cells.append(("" if continued else _SPACE.sub(" ", text.replace("\xa0", " ")).strip(), colspan, 1))
            cells_by_row.append(cells)
        filled = sum(1 for cells in cells_by_row if sum(1 for text, _, _ in cells if text) >= 2)
        if filled >= 2:
            return [_sheet(raw, 1, f"表格{position}", _grid(cells_by_row))]
    raise _error("Word文档中没有带表头的表格，文件未接纳")


def _spreadsheet_value(cell, data, styles):
    from .table_import import _WorkbookValue
    from openpyxl.styles.numbers import is_datetime
    formula = cell.get(f"{{{_SPREADSHEET_NS}}}Formula") is not None
    if data is None:
        return _WorkbookValue(None, "General", True) if formula else None
    kind = data.get(f"{{{_SPREADSHEET_NS}}}Type", "String")
    text = "".join(data.itertext())
    fmt = styles.get(cell.get(f"{{{_SPREADSHEET_NS}}}StyleID"), "General")
    if kind == "String":
        return _WorkbookValue(text, fmt, True) if formula else (text if text != "" else None)
    if kind == "Number":
        try:
            number = float(text)
        except ValueError:
            return _WorkbookValue(text, fmt, formula, False, True)
        if number.is_integer() and abs(number) < 2 ** 53 and not re.search(r"[.eE]", text.strip()):
            number = int(number)
        return _WorkbookValue(number, fmt, formula)
    if kind == "DateTime":
        try:
            value = dt.datetime.fromisoformat(text.strip())
        except ValueError:
            return _WorkbookValue(text, fmt, formula, False, True)
        named_date = fmt in {"Short Date", "Medium Date", "Long Date"}
        date_only = value.time() == dt.time() and (named_date or is_datetime(fmt.lower()) == "date")
        return _WorkbookValue(value.date() if date_only else value, fmt, formula, date_only)
    # Boolean, Error and unknown types never become money, dates or identities.
    return _WorkbookValue(text, fmt, formula, False, True)


def read_spreadsheetml(raw):
    """Read the first worksheet of an Excel 2003 XML spreadsheet."""
    from xml.etree import ElementTree
    if re.search(rb"<!(?:DOCTYPE|ENTITY)", raw[:65536], re.IGNORECASE):
        raise _error("XML表格含有实体声明，文件未接纳")
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError:
        raise _error("XML表格结构损坏，文件未接纳") from None
    ns = f"{{{_SPREADSHEET_NS}}}"
    if root.tag != f"{ns}Workbook":
        raise _error("XML文件不是Excel工作簿，文件未接纳")
    styles = {}
    for style in root.iter(f"{ns}Style"):
        number = style.find(f"{ns}NumberFormat")
        if number is not None and number.get(f"{ns}Format"):
            styles[style.get(f"{ns}ID")] = number.get(f"{ns}Format")
    sheet = root.find(f"{ns}Worksheet")
    if sheet is None:
        raise _error("XML工作簿没有工作表，文件未接纳")
    table = sheet.find(f"{ns}Table")
    from .table_import import MAX_COLUMNS, MAX_RECORDS
    grid, occupied = [], {}

    def position(element, current, limit):
        index = element.get(f"{ns}Index")
        if index is None:
            return current
        if not index.isdigit() or not current <= int(index) - 1 < limit:
            raise _error("XML工作表行列位置无效，文件未接纳")
        return int(index) - 1

    for element in (table.findall(f"{ns}Row") if table is not None else ()):
        number = position(element, len(grid), MAX_RECORDS)
        grid.extend([] for _ in range(number - len(grid)))
        row, column = [], 0
        for cell in element.findall(f"{ns}Cell"):
            column = position(cell, column, MAX_COLUMNS)
            while occupied.get((number, column)) and column < MAX_COLUMNS:
                column += 1
            row.extend([None] * (column - len(row)))
            row.append(_spreadsheet_value(cell, cell.find(f"{ns}Data"), styles))
            across = int(cell.get(f"{ns}MergeAcross") or 0) if (cell.get(f"{ns}MergeAcross") or "0").isdigit() else 0
            down = int(cell.get(f"{ns}MergeDown") or 0) if (cell.get(f"{ns}MergeDown") or "0").isdigit() else 0
            for below in range(1, min(down, MAX_RECORDS) + 1):
                for offset in range(min(across, MAX_COLUMNS) + 1):
                    occupied[(number + below, column + offset)] = True
            row.extend([None] * min(across, MAX_COLUMNS))
            column += 1 + min(across, MAX_COLUMNS)
        while row and row[-1] is None:
            row.pop()
        grid.append(row)
    name = sheet.get(f"{ns}Name") or "Sheet1"
    return [_sheet(raw, 1, name, grid)]
