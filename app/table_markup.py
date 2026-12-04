"""HTML tables, Excel 2003 XML spreadsheets and Word tables read as text tables.

Online-banking exports often write an HTML table or SpreadsheetML into a
``.xls`` file; assistance replies arrive as Word tables. All are read as text
only: no script, style, link, document type, entity, formula or macro is
evaluated. The XML formats are read by a streaming expat parser that refuses
any document type or entity declaration, whatever the encoding or position.
Merged cells cover only rows and columns that exist, and every document has
byte and cell budgets. Each reader returns the sheet dictionaries of the BIFF
reader, so the ordinary table rules decide headers and values.
"""
import codecs
import datetime as dt
from decimal import Decimal, InvalidOperation
import hashlib
from html.parser import HTMLParser
import json
import re
from xml.parsers import expat

_BOMS = ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16"))
_HTML_TAG = re.compile(r"<(?:!doctype\s+html|html|head|body|meta|title|table)\b", re.IGNORECASE)
_SPREADSHEET_NS = "urn:schemas-microsoft-com:office:spreadsheet"
_WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_CHARSET = re.compile(rb"""charset\s*=\s*["']?\s*([A-Za-z0-9_.:-]{1,40})""", re.IGNORECASE)
_SPACE = re.compile(r"\s+")
# A markup document is a whole page of text; these bound one document read.
MAX_MARKUP_BYTES = 32 * 1024 * 1024
MAX_CELLS = 4_000_000  # cells of every table read, merged placeholders and rows included
_CHUNK = 1024 * 1024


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


def _too_large():
    from .table_import import table_size_error
    return table_size_error()


class _Budget:
    def __init__(self):
        self.cells = 0

    def take(self, count):
        self.cells += count
        if self.cells > MAX_CELLS:
            raise _too_large()


class _Grid:
    """One table on its physical grid. A span covers only cells that actually exist."""

    def __init__(self, budget):
        self.rows, self.row, self.pending, self.budget = [], None, {}, budget

    def start_row(self):
        self.end_row()
        self.row = []
        self.budget.take(1)

    def _skip_covered(self):
        while self.pending.get(len(self.row)):
            self._pad(1)

    def _pad(self, count):
        from .table_import import MAX_COLUMNS
        if len(self.row) + count > MAX_COLUMNS:
            raise _too_large()
        self.budget.take(count)
        self.row.extend([None] * count)

    def fill_to(self, column):
        """Leave empty cells up to a declared column position."""
        if self.row is None:
            self.start_row()
        self._skip_covered()
        if column > len(self.row):
            self._pad(column - len(self.row))

    def cell(self, value, colspan=1, rowspan=1):
        from .table_import import MAX_COLUMNS
        if self.row is None:
            self.start_row()
        self._skip_covered()
        column = len(self.row)
        if column + colspan > MAX_COLUMNS:
            raise _too_large()
        self.budget.take(colspan)
        self.row.append(value)
        self.row.extend([None] * (colspan - 1))
        if rowspan > 1:
            # A counter per covered column, not a cell per covered row.
            for offset in range(colspan):
                self.pending[column + offset] = rowspan

    def end_row(self):
        from .table_import import MAX_RECORDS
        if self.row is None:
            return
        covered = [column for column, rows in self.pending.items() if rows and column >= len(self.row)]
        if covered:
            self._pad(max(covered) + 1 - len(self.row))
        for column in list(self.pending):
            self.pending[column] -= 1
            if self.pending[column] <= 0:
                del self.pending[column]
        while self.row and self.row[-1] is None:
            self.row.pop()
        if len(self.rows) >= MAX_RECORDS:
            raise _too_large()
        self.rows.append(self.row)
        self.row = None

    def close(self):
        self.end_row()
        return self.rows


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

    def __init__(self, budget):
        super().__init__(convert_charrefs=True)
        self.budget, self.tables, self.stack, self.skip = budget, [], [], 0

    def _close_cell(self, table):
        if table["cell"] is not None:
            text, colspan, rowspan = table["cell"]
            value = _SPACE.sub(" ", "".join(text).replace("\xa0", " ")).strip()
            table["grid"].cell(value or None, colspan, rowspan)
            table["cell"] = None

    def _close_row(self, table):
        self._close_cell(table)
        table["grid"].end_row()

    @staticmethod
    def _span(attributes, name):
        try:
            return max(int(dict(attributes).get(name) or 1), 1)
        except ValueError:
            return 1

    def handle_starttag(self, tag, attributes):
        if tag in {"script", "style"}:
            self.skip += 1
        elif tag == "table":
            table = {"grid": _Grid(self.budget), "cell": None, "header": False}
            self.tables.append(table)
            self.stack.append(table)
        elif self.stack and tag == "tr":
            self._close_row(self.stack[-1])
            self.stack[-1]["grid"].start_row()
        elif self.stack and tag in {"td", "th"}:
            table = self.stack[-1]
            self._close_cell(table)
            table["header"] |= tag == "th"
            table["cell"] = ([], self._span(attributes, "colspan"), self._span(attributes, "rowspan"))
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


def _sheet(raw, index, name, rows, reading):
    from .table_import import _collect_rows
    rows = _collect_rows(rows)
    width = max((len(row) for row in rows), default=0)
    for row in rows:
        row.extend([None] * (width - len(row)))
    digest = hashlib.sha256(raw).hexdigest()
    return {"path": f"worksheets/{index:04d}", "name": name, "rows": rows,
            "sha256": hashlib.sha256(json.dumps([digest, index, name], ensure_ascii=False).encode()).hexdigest(),
            "size": 0, "encoding": "xls", "delimiter": "", "reading": reading}


def _choose(tables, raw, reading, absent):
    """The first table whose header the ordinary rules recognise, else the first with a header."""
    from .table_import import VOUCHER_REFERENCE_PROFILE, _locate_header
    for position, rows, _ in tables:
        if rows and _locate_header(rows, VOUCHER_REFERENCE_PROFILE)[0] is not None:
            # The name records which physical table of the page was read.
            return [_sheet(raw, 1, f"表格{position}", rows, reading)]
    for position, rows, header in tables:
        if header or sum(1 for row in rows if sum(1 for value in row if value) >= 2) >= 2:
            return [_sheet(raw, 1, f"表格{position}", rows, reading)]
    raise _error(absent)


def read_html(raw):
    """Read the table of an HTML page; nothing on the page is run."""
    if len(raw) > MAX_MARKUP_BYTES:
        raise _too_large()
    budget = _Budget()
    parser = _Tables(budget)
    text = _decode_html(raw)
    try:
        for offset in range(0, len(text), _CHUNK):
            parser.feed(text[offset:offset + _CHUNK])
        parser.close()
    except AssertionError:
        raise _error("HTML表格结构无法安全识别，文件未接纳") from None
    while parser.stack:
        parser._close_row(parser.stack.pop())
    tables = [(position, table["grid"].rows, table["header"]) for position, table in enumerate(parser.tables, 1)]
    return _choose(tables, raw, "html", "网页文件中没有带表头的表格，文件未接纳")


class _Done(Exception):
    """The wanted part of an XML document has been read."""


def _parse_xml(raw, start, end, data):
    """Stream XML through expat; any document type or entity declaration is refused."""
    if len(raw) > MAX_MARKUP_BYTES:
        raise _too_large()
    parser = expat.ParserCreate(namespace_separator=" ")

    def forbid(*_):
        raise _error("XML文件含有文档类型或实体声明，文件未接纳")

    parser.StartDoctypeDeclHandler = forbid
    parser.EntityDeclHandler = forbid
    parser.UnparsedEntityDeclHandler = forbid
    parser.ExternalEntityRefHandler = forbid
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.buffer_text = True
    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, end, data
    try:
        for offset in range(0, len(raw), _CHUNK):
            parser.Parse(raw[offset:offset + _CHUNK], False)
        parser.Parse(b"", True)
    except _Done:
        pass
    except expat.ExpatError:
        raise _error("XML表格结构损坏，文件未接纳") from None


def _number(text):
    """Excel's number literal as exact decimal text: an integer stays an int for identity checks."""
    try:
        value = Decimal(text.strip())
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    if value == value.to_integral_value() and abs(value) < Decimal(10) ** 30:
        return int(value)
    return value


def _spreadsheet_value(state, text):
    from .table_import import _WorkbookValue
    from openpyxl.styles.numbers import is_datetime
    formula, kind, fmt = state["formula"], state["type"], state["format"]
    if kind is None:
        return _WorkbookValue(None, "General", True) if formula else None
    if kind == "String":
        return _WorkbookValue(text, fmt, True) if formula else (text if text != "" else None)
    if kind == "Number":
        number = _number(text)
        return _WorkbookValue(text, fmt, formula, False, True) if number is None else _WorkbookValue(number, fmt, formula)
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
    from .table_import import MAX_COLUMNS, MAX_RECORDS
    ns = _SPREADSHEET_NS + " "
    budget, grid = _Budget(), None
    styles = {}
    state = {"root": None, "style": None, "cell": None, "data": 0, "text": [], "name": "Sheet1"}

    def position(attributes, current, limit):
        index = attributes.get(ns + "Index")
        if index is None:
            return current
        if not index.isdigit() or not current <= int(index) - 1 < limit:
            raise _error("XML工作表行列位置无效，文件未接纳")
        return int(index) - 1

    def merge(attributes, name):
        value = attributes.get(ns + name) or "0"
        return int(value) if value.isdigit() else 0

    def start(name, attributes):
        nonlocal grid
        if state["root"] is None:
            state["root"] = name
            if name != ns + "Workbook":
                raise _error("XML文件不是Excel工作簿，文件未接纳")
        if name == ns + "Style":
            state["style"] = attributes.get(ns + "ID")
        elif name == ns + "NumberFormat" and state["style"] is not None and attributes.get(ns + "Format"):
            styles[state["style"]] = attributes[ns + "Format"]
        elif name == ns + "Worksheet":
            state["name"] = attributes.get(ns + "Name") or "Sheet1"
            grid = _Grid(budget)
        elif grid is None:
            return
        elif name == ns + "Row":
            grid.end_row()
            target = position(attributes, len(grid.rows), MAX_RECORDS)
            while len(grid.rows) < target:
                grid.start_row()
                grid.end_row()
            grid.start_row()
        elif name == ns + "Cell":
            if grid.row is None:
                grid.start_row()
            grid.fill_to(position(attributes, len(grid.row), MAX_COLUMNS))
            state["cell"] = {"formula": attributes.get(ns + "Formula") is not None, "type": None,
                             "format": styles.get(attributes.get(ns + "StyleID"), "General"),
                             "across": merge(attributes, "MergeAcross"), "down": merge(attributes, "MergeDown")}
            state["text"] = []
        elif name == ns + "Data" and state["cell"] is not None:
            state["cell"]["type"] = attributes.get(ns + "Type", "String")
            state["data"] += 1
        elif state["data"]:
            state["data"] += 1  # Rich text inside Data still belongs to the cell.

    def end(name):
        if name == ns + "Style":
            state["style"] = None
        elif grid is None:
            return
        elif name == ns + "Worksheet":
            raise _Done()
        elif state["data"]:
            state["data"] -= 1
        elif name == ns + "Cell" and state["cell"] is not None:
            cell = state["cell"]
            grid.cell(_spreadsheet_value(cell, "".join(state["text"])), cell["across"] + 1, cell["down"] + 1)
            state["cell"] = None
        elif name == ns + "Row":
            grid.end_row()

    def data(text):
        if state["data"]:
            state["text"].append(text)

    _parse_xml(raw, start, end, data)
    if grid is None:
        raise _error("XML工作簿没有工作表，文件未接纳")
    return [_sheet(raw, 1, state["name"], grid.close(), "spreadsheetml")]


def is_docx(raw):
    import io
    import zipfile
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            return "word/document.xml" in package.namelist()
    except (zipfile.BadZipFile, OSError, ValueError, RuntimeError):
        return False


def read_docx(raw):
    """Read a table of a Word document; nothing else in it is run or read."""
    import io
    import zipfile
    from .table_import import MAX_COLUMNS, TableImportError
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as package:
            info = package.getinfo("word/document.xml")
            if info.flag_bits & 1:
                raise _error("Word文档已加密，需要密码；请解除密码后重新上传")
            if not 0 <= info.file_size <= MAX_MARKUP_BYTES:
                raise _too_large()
            with package.open(info) as stream:
                document = stream.read(MAX_MARKUP_BYTES + 1)
            if len(document) > MAX_MARKUP_BYTES:
                raise _too_large()
    except TableImportError:
        raise
    except (zipfile.BadZipFile, KeyError, OSError, RuntimeError, ValueError, EOFError):
        raise _error("Word文档结构损坏，文件未接纳") from None
    w = _WORD_NS + " "
    budget, tables, stack = _Budget(), [], []
    state = {"text": None, "count": 0}

    def start(name, attributes):
        if name == w + "tbl":
            state["count"] += 1
            stack.append({"position": state["count"], "grid": _Grid(budget), "cell": None})
            state["text"] = None
            return
        if not stack:
            return
        table, cell = stack[-1], stack[-1]["cell"]
        if name == w + "tr":
            table["grid"].start_row()
        elif name == w + "tc":
            table["cell"] = {"span": 1, "continued": False, "paragraphs": []}
        elif cell is not None and name == w + "gridSpan":
            value = attributes.get(w + "val", "1")
            cell["span"] = min(max(int(value), 1), MAX_COLUMNS) if value.isdigit() else 1
        elif cell is not None and name == w + "vMerge":
            # A vertically merged continuation shows nothing of its own.
            cell["continued"] = attributes.get(w + "val") != "restart"
        elif cell is not None and name == w + "p":
            cell["paragraphs"].append([])
        elif cell is not None and name == w + "t":
            if not cell["paragraphs"]:
                cell["paragraphs"].append([])
            state["text"] = cell["paragraphs"][-1]

    def end(name):
        if not stack:
            return
        table = stack[-1]
        if name == w + "tbl":
            stack.pop()
            tables.append((table["position"], table["grid"].close(), False))
        elif name == w + "t":
            state["text"] = None
        elif name == w + "tc" and table["cell"] is not None:
            cell = table["cell"]
            text = " ".join("".join(parts) for parts in cell["paragraphs"])
            value = None if cell["continued"] else _SPACE.sub(" ", text.replace("\xa0", " ")).strip() or None
            table["grid"].cell(value, cell["span"])
            table["cell"] = None
        elif name == w + "tr":
            table["grid"].end_row()

    def data(text):
        if state["text"] is not None:
            state["text"].append(text)

    _parse_xml(document, start, end, data)
    return _choose(sorted(tables), raw, "docx", "Word文档中没有带表头的表格，文件未接纳")
