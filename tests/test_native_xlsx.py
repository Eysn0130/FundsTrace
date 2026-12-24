"""The Rust worksheet reader gives the cells openpyxl gives, or leaves the sheet to it."""
from collections import Counter
from contextlib import nullcontext, suppress
from datetime import date, datetime, time, timedelta
import gc
import importlib.util
import io
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import weakref
import zipfile

from openpyxl import Workbook
from openpyxl.styles import Font
import pytest

from app import import_staging, native, table_import, xlsx_cells
import xls_fixtures

try:
    from app import _native as rust
except ImportError:
    if os.environ.get(native.SETTING) == "1":
        raise
    rust = None
pytestmark = pytest.mark.skipif(rust is None, reason="run scripts/build_native.py first")

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT = "application/vnd.openxmlformats-officedocument.spreadsheetml"
FORMATS = ("General", "0.00", "yyyy-mm-dd", "yyyy-mm-dd hh:mm:ss", "[h]:mm:ss", "hh:mm", "@", "#,##0.00_);[Red]\\(#,##0.00\\)")
PLAIN, AMOUNT, DAY, MOMENT, SPAN, CLOCK, AS_TEXT, SIGNED = range(8)
STRINGS = ('<si><t>合成户名</t></si><si><t xml:space="preserve"> 甲 </t></si><si/><si><t/></si>'
           '<si><r><t>富</t></r><r><rPr><b/></rPr><t>文本</t></r><rPh sb="0" eb="1"><t>注音</t></rPh></si>'
           '<si><t>_x005F_x000D_</t></si>')


def table(entries):
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<sst xmlns="{MAIN}">{entries}</sst>'


def sheet(rows, before="", after="", root=f'xmlns="{MAIN}"'):
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<worksheet {root}>{before}'
            f'<sheetData>{rows}</sheetData>{after}</worksheet>')


def workbook(*sheets, strings=table(STRINGS), epoch=""):
    """An XLSX package around these parts, written as they are."""
    numbers = range(1, len(sheets) + 1)
    overrides = "".join(f'<Override PartName="/xl/{name}" ContentType="{CONTENT}.{kind}+xml"/>' for name, kind in (
        ("workbook.xml", "sheet.main"), ("styles.xml", "styles"), ("sharedStrings.xml", "sharedStrings"),
        *((f"worksheets/sheet{number}.xml", "worksheet") for number in numbers)))
    formats = "".join(f'<numFmt numFmtId="{164 + at}" formatCode="{code}"/>' for at, code in enumerate(FORMATS))
    parts = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                               f'<Default Extension="xml" ContentType="application/xml"/>{overrides}</Types>',
        "_rels/.rels": f'<Relationships xmlns="{PACKAGE}"><Relationship Id="rId1" Type="{OFFICE}/officeDocument" '
                       'Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<workbook xmlns="{MAIN}" xmlns:r="{OFFICE}"><workbookPr{epoch}/><sheets>' + "".join(
            f'<sheet name="S{number}" sheetId="{number}" r:id="rId{number}"/>' for number in numbers) + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{PACKAGE}">' + "".join(
            f'<Relationship Id="rId{number}" Type="{OFFICE}/worksheet" Target="worksheets/sheet{number}.xml"/>'
            for number in numbers) + f'<Relationship Id="rId99" Type="{OFFICE}/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": f'<styleSheet xmlns="{MAIN}"><numFmts>{formats}</numFmts><fonts><font/></fonts><fills><fill><patternFill/></fill></fills>'
                         '<borders><border/></borders><cellStyleXfs><xf/></cellStyleXfs><cellXfs>'
                         + "".join(f'<xf numFmtId="{164 + at}"/>' for at in range(len(FORMATS))) + "</cellXfs></styleSheet>",
        "xl/sharedStrings.xml": strings,
        **{f"xl/worksheets/sheet{number}.xml": part for number, part in zip(numbers, sheets)}}
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        for name, part in parts.items():
            archive.writestr(name, part if isinstance(part, bytes) else part.encode("utf-8", "surrogatepass"))
    return packed.getvalue()


def one(content, attributes=""):
    """A sheet whose first cell is under test; the ones beside it show that reading went on."""
    return sheet(f'<row r="1"><c r="A1"{attributes}>{content}</c><c r="C1"><v>7</v></c></row><row r="2"><c r="B2"><v>8</v></c></row>')


def exactly(value):
    if isinstance(value, table_import._WorkbookValue):
        return "workbook value", [exactly(getattr(value, name)) for name in value.__slots__]
    if hasattr(value, "t") and hasattr(value, "ref"):
        return type(value), sorted(vars(value).items())
    return type(value), repr(value)


def read(raw):
    """Everything ``_excel`` returns, both ways it is called, or why it refuses."""
    found = []
    for mark_errors in (False, True):
        try:
            found.append([([[exactly(value) for value in row] for row in one["rows"]],
                           [exactly(value) for name, value in one.items() if name != "rows"])
                          for one in table_import._excel(raw, ".xlsx", mark_errors=mark_errors)])
        except table_import.TableImportError as error:
            found.append(str(error))
    return found


@pytest.fixture
def same(monkeypatch):
    """Read a workbook with and without the Rust module; tells how many sheets the module read to the end, and the result."""
    whole, by_rust = Counter(), xlsx_cells._rows

    def counted(*arguments):
        yield from by_rust(*arguments)
        whole["sheets"] += 1

    monkeypatch.setattr(xlsx_cells, "_rows", counted)
    monkeypatch.setattr(xlsx_cells, "_native", None)
    assert read(workbook(one("<v>7</v>")))[0][0][0][0][0] == exactly(table_import._WorkbookValue(7, "General"))

    def compare(raw):
        monkeypatch.setattr(xlsx_cells, "_native", None)
        expected = read(raw)
        monkeypatch.setattr(xlsx_cells, "_native", rust)
        whole.clear()
        assert read(raw) == expected
        return whole["sheets"] / 2, expected[0]
    return compare


NUMBERS = ("0", "-0", "-0.0", "7", "007", "1.", ".5", "0.1", "0.30000000000000004", "1e5", "1.0E+22", "1E-7", "1e999", "123456789012345.67",
           "6222020200012345678", "9223372036854775807", "9223372036854775808", "1234567890123456789012", "60", "59.5", "43831",
           "43831.99999999", "2958466", " 5 ", "+5", "1_000", "1,000", "１２", "&#49;2", "nan", "inf", "abc", "1e", "1 2", "--1")
BODIES = ("", "<v/>", "<v></v>", "<v>0</v>", "<v>1</v>", "<v>4</v>", "<v>6</v>", "<v>-1</v>", "<v>#N/A</v>", "<v>true</v>",
          "<v>2020-01-02T03:04:05</v>", "<v>2020-01-02</v>", "<v>03:04:05</v>", "<v>a&amp;b&lt;&quot;&#x4e2d;&#x1F600;</v>",
          "<v>&#0;</v>", "<v>&#xD800;</v>", "<v>&bad;</v>", "<v>a]]>b</v>", "<v>\x01</v>", "<v>\ufffe</v>", "<v>\x7f\x85\u2028</v>",
          "<is><t> a\r\nb\rc&#13;&#10;d </t></is>", "<is><t/></is>", "<is/>", "<is><t>a</t><t>b</t></is>",
          "<is><r><t>a</t></r><r><rPr><b/></rPr><t>b</t></r></is>", "<v>1</v><v>2</v>", "<is><t>x</t></is><v>1</v>",
          "<f>A1+1</f><v>3</v>", "<f/>", '<f t="shared" ref="A1:A3" si="0">B1+1</f><v>3</v>', '<f t="array" ref="A1">SUM(B1)</f>',
          '<f t="dataTable" ref="A1"/>', "text<v>1</v>tail", "<x>1</x>", "<!-- --><v>1</v>", "<v><![CDATA[1]]></v>", "<?x?><v>1</v>",
          "<v><b/>1</v>", "<v>1</w>", "<v>1</v><extLst/>")


@pytest.mark.parametrize("epoch", ["", ' date1904="1"'])
@pytest.mark.parametrize("style", ["", *(f' s="{at}"' for at in range(len(FORMATS))), ' s="99"'])
def test_numbers_read_alike_under_every_format(same, style, epoch):
    for number in NUMBERS:
        whole, found = same(workbook(one(f"<v>{number}</v>", style), epoch=epoch))
        assert whole == (not isinstance(found, str))
        assert whole or style == ' s="99"' or not re.fullmatch(r"-?\d+(\.\d*)?(e\d)?", number)


@pytest.mark.parametrize("kind", ["", *(f' t="{name}"' for name in ("n", "s", "str", "inlineStr", "b", "e", "d", "z"))])
def test_cell_contents_read_alike_for_every_type(same, kind):
    for body in BODIES:
        for style in ("", f' s="{MOMENT}"'):
            whole, found = same(workbook(one(body, kind + style)))
            # Python reads the sheet where a cell holds more than values, formulas and text.
            assert whole == (not isinstance(found, str) and re.search("<x|<b/>1|<!|<[?]|<extLst", body) is None)


def test_the_module_settles_ordinary_cells_itself(same, monkeypatch):
    """Long digits stay as written, numbers keep their type and format, and Python is not asked."""
    settled = sheet(
        '<row r="1" spans="1:4" ht="15" hidden="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="D1" t="s"><v>5</v></c></row>'
        f'<row r="3"><c r="A3" t="str"><v>0062220202000123456789</v></c><c r="B3" s="{AMOUNT}"><v>-0.1</v></c><c r="C3" s="{SIGNED}"/>'
        f'<c r="D3" s="{AS_TEXT}" t="inlineStr"><is><t xml:space="preserve"> 6222 </t></is></c></row>'
        '<row r="4"><c r="C4"><v>6222020200012345678</v></c></row>',
        before='<sheetPr filterMode="1"/><dimension ref="B2:C3"/><cols><col min="2" max="2" width="0" hidden="1"/></cols>',
        after='<mergeCells count="1"><mergeCell ref="A1:B1"/></mergeCells>')
    monkeypatch.setattr(xlsx_cells, "ReadOnlyCell", lambda sheet, row, column, value, *rest, **style: pytest.fail("asked Python")
                        if value is not None else REAL_CELL(sheet, row, column, value, *rest, **style))
    whole, sheets = same(workbook(settled))
    assert whole == 1
    [(rows, _)] = sheets
    number = table_import._WorkbookValue
    assert rows == [[exactly(value) for value in row] for row in (
        ["合成户名", " 甲 ", None, "_x000D_"], [None] * 4, ["0062220202000123456789", number(-0.1, "0.00"), None, " 6222 "],
        [None, None, number(6222020200012345678, "General"), None])]


REAL_CELL = xlsx_cells.ReadOnlyCell

ROW = '<row r="1"><c r="A1"><v>1</v></c></row>'
ROWS = {
    "none": "", "empty": '<row r="1"/><row r="2"></row><row r="4"><c r="C4"/></row>', "unnumbered": "<row><c><v>1</v></c><c><v>2</v></c></row><row/>",
    "partly numbered": '<row r="3"><c r="C3"><v>1</v></c><c><v>2</v></c></row><row><c><v>3</v></c></row>',
    "row repeated": ROW + ROW, "row before": '<row r="5"><c r="A5"><v>1</v></c></row>' + ROW,
    "cell repeated": '<row r="1"><c r="B1"><v>1</v></c><c r="B1"><v>2</v></c></row>',
    "cell before": '<row r="1"><c r="C1"><v>1</v></c><c r="A1"><v>2</v></c></row>', "row zero": '<row r="0"><c r="A1"><v>1</v></c></row>',
    "reference of another row": '<row r="1"><c r="B9"><v>1</v></c></row>', "last column": '<row r="1"><c r="XFD1"><v>1</v></c></row>',
    "no such column": '<row r="1"><c r="AAAA1"><v>1</v></c></row>', "small letter": '<row r="1"><c r="a1"><v>1</v></c></row>',
    "blanks between": f"\n {ROW}\n ", "apostrophes": "<row r='1'><c r='A1' t='str'><v>'\"</v></c></row>",
    "signs in attributes": '<row r="1" x="a>b"><c r="A1" y="/>"><v>1</v></c></row>', "attribute repeated": '<row r="1" r="1"/>',
    "attribute unquoted": "<row r=1/>", "attributes joined": '<row r="1"spans="1:1"/>', "prefix undeclared": '<row r="1" q:x="1"/>',
    "namespace within": f'<row xmlns="{MAIN}" r="1"/>', "namespace changed": '<row r="1" xmlns="urn:x"><c r="A1"><v>1</v></c></row>',
    "other element": '<row r="1"><d/><c r="A1"><v>1</v></c></row>', "row within a row": f'<row r="1">{ROW}</row>',
    "shared formulas": '<row r="1"><c r="A1"><f t="shared" ref="A1:B3" si="0">C1+D$1</f><v>3</v></c><c r="C1"><v>1</v></c></row>'
                       '<row r="2"><c r="A2"><f t="shared" si="0"/><v>4</v></c></row><row r="3"><c r="B3"><f t="shared" si="0"/></c></row>',
    "late comment": "".join(f'<row r="{row}"><c r="A{row}" t="s"><v>{row % 5}</v></c><c r="B{row}" s="{MOMENT}"><v>{43831 + row / 7}</v></c></row>'
                            for row in range(1, 2500)) + "<!-- --><row/>",
}
DOCUMENTS = {
    "bad column width": sheet(ROW, before='<cols><col max="2"/></cols>'), "bad dimension": sheet(ROW, before='<dimension ref="A1C9"/>'),
    "bad merge": sheet(ROW, after='<mergeCells><mergeCell ref="zz:1"/></mergeCells>'), "bad margins": sheet(ROW, after='<pageMargins left="x"/>'),
    "rows after": sheet(ROW, after='<x><row r="9"><c r="A9"><v>5</v></c></row></x>'), "rows before": sheet(ROW, before=f"<x>{ROW}</x>"),
    "data twice": sheet(ROW, after=f"<sheetData>{ROW}</sheetData>"), "comment before": sheet(ROW, before="<!-- <sheetData> -->"),
    "comment after": sheet(ROW, after="<!-- -->"), "more after the end": sheet(ROW) + "x", "blanks after the end": sheet(ROW) + "\n ",
    "no rows element": f'<worksheet xmlns="{MAIN}"></worksheet>', "empty rows element": f'<worksheet xmlns="{MAIN}"><sheetData/></worksheet>',
    "empty root": f'<worksheet xmlns="{MAIN}"/>', "no namespace": sheet(ROW, root=""), "strict namespace": sheet(ROW, root='xmlns="http://purl.oclc.org/ooxml/spreadsheetml/main"'),
    "prefixed": f'<x:worksheet xmlns:x="{MAIN}"><x:sheetData><x:row r="1"><x:c r="A1" t="inlineStr"><x:is><x:t>甲</x:t></x:is></x:c>'
                '<x:c r="B1"><x:f>A1</x:f><x:v>1</x:v></x:c></x:row></x:sheetData></x:worksheet>',
    "prefix left out": f'<x:worksheet xmlns:x="{MAIN}"><x:sheetData>{ROW}</x:sheetData></x:worksheet>',
    "extensions": sheet('<row r="1" y:dy="0.25"><c r="A1"><f>B1</f><v>1</v></c></row>', root=f'xmlns="{MAIN}" xmlns:y="urn:y" xmlns:z="urn:z" z:Ignorable="y"'),
    "byte order mark": b"\xef\xbb\xbf" + sheet(ROW).encode(), "UTF-16": sheet(ROW).replace("UTF-8", "UTF-16").encode("utf-16"),
    "GBK": one("<v>户名</v>", ' t="str"').replace("UTF-8", "GBK").encode("gbk"), "broken UTF-8": one("<v>?</v>", ' t="str"').encode().replace(b"?", b"\xc3"),
    "no declaration": sheet(ROW).split("\n", 1)[1], "unknown version": sheet(ROW).replace("1.0", "9.x"), "entity": "<!DOCTYPE x [<!ENTITY a 'b'>]>" + sheet(ROW).split("\n", 1)[1],
    "no content": "", "no XML": "hello", "cut off": sheet(ROW)[:-20],
}
TABLES = {
    "none used": "", "few": "<si><t>x</t></si>", "extension": STRINGS + "<extLst/>", "other element": "<x/>" + STRINGS, "comment": STRINGS + "<!-- -->",
    "two texts": "<si><t>a</t><t>b</t></si>" + STRINGS, "attribute": '<si x="1"><t>a</t></si>' + STRINGS, "control character": "<si><t>\x02</t></si>" + STRINGS,
    "line ends": "<si><t>a\r\nb&#13;</t></si>" + STRINGS, "unclosed": STRINGS + "<si>",
    **{f"declaration {text}": table(STRINGS).replace('version="1.0" encoding="UTF-8" standalone="yes"', text) for text in (
        "foo", 'version="1.0" standalone="maybe"', 'encoding="UTF-8"', 'version="1.0" encoding="UTF-8" encoding="UTF-8"')},
    **{f"root {name}": table("<si><t>甲</t></si>" * 6).replace("<sst ", f"<sst {text} ") for name, text in {
        "control character": 'x="\x01"', "no character": 'x="\ufffe"', "lone surrogate": 'x="\ud800"', "extension": 'xmlns:a="urn:a" a:x="1"',
        "reserved prefix": 'xmlns:a="http://www.w3.org/XML/1998/namespace"', "reserved name": 'xmlns:a="http://www.w3.org/2000/xmlns/"'}.items()},
}


# What openpyxl refuses, and what the module leaves to it. The module reads every other case itself.
REFUSED = {
    "last column", "no such column", "attribute repeated", "attribute unquoted", "attributes joined", "prefix undeclared",
    "bad column width", "bad dimension", "bad merge", "bad margins", "more after the end", "GBK", "broken UTF-8", "no content",
    "no XML", "cut off", "none used", "few", "attribute", "control character", "unclosed", *(name for name in TABLES if name.startswith(
        ("declaration", "root")) and name != "root extension")}
LEFT = {
    "row repeated", "row before", "cell repeated", "cell before", "row zero", "small letter", "namespace within", "namespace changed",
    "other element", "row within a row", "late comment", "rows after", "rows before", "data twice", "comment before",
    "no rows element", "empty root", "no namespace", "strict namespace", "prefix left out", "UTF-16", "entity", "extension", "comment"}


def outcome(whole, found):
    return "refused" if isinstance(found, str) else "read" if whole else "left"


def expected(name):
    return "refused" if name in REFUSED else "left" if name in LEFT else "read"


@pytest.mark.parametrize("name", ROWS)
def test_rows_read_alike(same, name):
    assert outcome(*same(workbook(sheet(ROWS[name])))) == expected(name)


@pytest.mark.parametrize("name", DOCUMENTS)
def test_unusual_and_damaged_sheets_read_or_fail_alike(same, name):
    # Whether an unknown XML version is an error differs between releases of the parser in Python.
    assert outcome(*same(workbook(DOCUMENTS[name]))) == expected(name) or name == "unknown version"
    same(workbook(sheet(ROW), DOCUMENTS[name]))


@pytest.mark.parametrize("name", TABLES)
def test_shared_strings_read_alike(same, monkeypatch, name):
    used = sheet('<row r="1">' + "".join(f'<c r="{column}1" t="s"><v>{at}</v></c>' for at, column in enumerate("ABCDEF")) + "</row>")
    raw = workbook(used, strings=TABLES[name] if "<sst" in TABLES[name] else table(TABLES[name]))
    _, found = same(raw)
    left = []
    monkeypatch.setattr(xlsx_cells.ExcelReader, "read_strings", lambda reader: left.append(1))
    with pytest.raises(Exception) if (refused := isinstance(found, str)) else nullcontext():
        xlsx_cells.load(raw)
        assert not refused
    assert ("refused" if refused else "left" if left else "read") == expected(name)


def test_a_sheet_given_back_late_repeats_and_loses_no_row(same):
    whole, sheets = same(workbook(sheet(ROWS["late comment"])))
    assert whole == 0
    [(rows, _)] = sheets
    assert len(rows) == 2500


def test_workbooks_written_by_openpyxl_read_alike(same):
    book = Workbook()
    statement = book.active
    statement.append(["交易时间", "金额", "余额", "对方账号", "备注", "用时"])
    for number in range(1, 400):
        statement.append([datetime(2026, 1, 1) + timedelta(minutes=number * 37), number * -1.1, None if number % 3 else number / 7,
                          f"62220202{number:011d}", f" 合成 {number}\n第二行 " if number % 5 else True, timedelta(hours=number)])
    statement.merge_cells("A3:B4")
    statement.row_dimensions[5].hidden = statement.column_dimensions["C"].hidden = True
    statement["A6"].font = Font(bold=True)
    other = book.create_sheet("另一张")
    other["D9"], other["B2"], other["A1"], other["A2"] = date(2026, 2, 3), time(4, 5), "=SUM(B1:B2)", "#N/A"
    book.create_sheet("空表").sheet_state = "hidden"
    packed = io.BytesIO()
    book.save(packed)
    whole, sheets = same(packed.getvalue())
    assert whole == len(sheets) == 3


PIECES = ("<c>", "</c>", "<v>", "</v>", "<row>", "</row>", "<v/>", "&amp;", "&#49;", "&", "<", ">", '"', "'", "<!--", "-->", "<![CDATA[", "]]>",
          "<?x?>", " ", "\r\n", "1", ".", "e", "-", ' t="s"', ' t="e"', ' s="2"', ' s="99"', ' r="C1"', ' r="3"', "<f>A1</f>", "<is><t>x</t></is>",
          ' xmlns=""', ' q:a="1"', "</sheetData>", "<sheetData>", "</worksheet>", "中", "\x01", "\u2028", "😀")


@pytest.mark.parametrize("seed", range(4))
def test_randomly_damaged_sheets_read_or_fail_alike(same, seed):
    pick, whole = random.Random(seed), 0
    kinds = (("", ("7", "-3.50", "6222020200012345678", "43831.25", "1E+20")), (' t="s"', "01235"), (' t="str"', ("a&amp;b", " 空 ", "")),
             (' t="b"', "01"), (' t="e"', ("#N/A",)), (' t="d"', ("2020-01-02",)))
    for _ in range(120):
        rows = ""
        for number in sorted(pick.sample(range(1, 9), 4)):
            cells = "".join(f'<c r="{column}{number}" s="{pick.randrange(8)}"{kind}><v>{pick.choice(values)}</v></c>'
                            for column in "ABDF" for kind, values in [pick.choice(kinds)])
            rows += f'<row r="{number}">{cells}</row>'
        text = sheet(rows, before='<dimension ref="A1:F9"/>', after='<mergeCells><mergeCell ref="A1:B2"/></mergeCells>')
        for _ in range(pick.randrange(3)):
            at = pick.randrange(len(text))
            text = text[:at] + pick.choice((pick.choice(PIECES), text[at + pick.randrange(1, 30):][:pick.randrange(60)])) + text[at + pick.randrange(6):]
        whole += same(workbook(text))[0]
    assert whole > 30


def test_a_format_nobody_defined_matters_only_to_the_numbers_shown_with_it(same):
    def styled(cells):
        raw, packed = workbook(sheet(f'<row r="1">{cells}</row>')), io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(packed, "w") as target:
            for name in source.namelist():
                part = source.read(name)
                target.writestr(name, part.replace(b"</cellXfs>", b'<xf numFmtId="999"/></cellXfs>') if name.endswith("styles.xml") else part)
        return packed.getvalue()

    undefined = len(FORMATS)
    assert outcome(*same(styled('<c r="A1"><v>1</v></c>'))) == "read"
    assert outcome(*same(styled(f'<c r="A1" t="s" s="{undefined}"><v>0</v></c><c r="B1" s="{undefined}"/>'))) == "read"
    assert outcome(*same(styled(f'<c r="A1" s="{undefined}"><v>1</v></c>'))) == "refused"


OVERSIZED = {
    "row": lambda: sheet(f'<row r="1"><c r="A1"><v>1</v></c>{" " * (16 << 20)}</row>'),
    "after the rows": lambda: sheet(ROW, after=" " * (16 << 20)),
    "attributes": lambda: sheet('<row r="1" ' + " ".join(f'a{number}="1"' for number in range(64)) + "/>"),
    "root": lambda: sheet(ROW, root=f'xmlns="{MAIN}" x="{"a" * 8200}"'),
    "declaration": lambda: sheet(ROW).replace("?>", " " * 8200 + "?>"),
    "depth before the rows": lambda: sheet(ROW, before="<x>" * 65 + "</x>" * 65),
    "depth in a cell": lambda: one("<is><r>" + "<rPr>" * 65 + "</rPr>" * 65 + "<t>a</t></r></is>", ' t="inlineStr"'),
}


@pytest.mark.parametrize("name", OVERSIZED)
def test_oversized_sheets_are_left_to_openpyxl(same, name):
    whole, found = same(workbook(OVERSIZED[name]()))
    assert whole == 0 and (not isinstance(found, str) or name == "depth in a cell")


def test_an_oversized_string_table_is_left_to_openpyxl():
    def read_strings(size):
        part = io.BytesIO(table(f"<si><t>{'a' * size}</t></si>").encode())
        return rust.shared_strings(part.read, bytes, bytes)

    assert len(read_strings(15 << 20)[0]) == 15 << 20
    with pytest.raises(rust.Declined):
        read_strings(17 << 20)


@pytest.mark.parametrize("error, seen", [(KeyboardInterrupt, KeyboardInterrupt), (OSError, None)])
def test_an_interruption_is_not_taken_for_a_damaged_file(error, seen):
    def read(_size):
        raise error

    for call in (lambda: rust.shared_strings(read, bytes, bytes), lambda: rust.Worksheet(read, [], [], float, float)):
        with pytest.raises(seen or rust.Declined):
            call()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="limits the address space")
@pytest.mark.parametrize("shape", ["declaration", "string", "text in pieces", "cell", "after the rows", "before the rows"])
def test_refused_memory_never_ends_the_process(shape):
    code = """
import resource, sys
sys.path[:0] = ["", "tests"]
import app, test_native_xlsx as given
from app import table_import
big = "a" * (12 << 20)
raw = {"declaration": lambda: given.workbook(given.sheet(given.ROW), strings=given.table("").replace("?>", f" {big}?>")),
       "string": lambda: given.workbook(given.sheet(given.ROW), strings=given.table(f"<si><t>{big}&amp;x005F_</t></si>")),
       "text in pieces": lambda: given.workbook(given.sheet(given.ROW), strings=given.table(f"<si><r><t>{big}</t></r></si>")),
       "cell": lambda: given.workbook(given.one(f"<v>{big}</v>", ' t="e"')),
       "after the rows": lambda: given.workbook(given.sheet(given.ROW, after=f'<x y="{big}"/>')),
       "before the rows": lambda: given.workbook(given.sheet(given.ROW, before=f'<x y="{big}"/>'))}[sys.argv[1]]()
used = int(open("/proc/self/statm").read().split()[0]) * resource.getpagesize()
for spare in range(44, 4, -5):
    resource.setrlimit(resource.RLIMIT_AS, (used + (spare << 20), resource.RLIM_INFINITY))
    try:
        table_import._excel(raw, ".xlsx")
    except table_import.TableImportError:
        pass
"""
    result = subprocess.run([sys.executable, "-W", "ignore", "-c", code, shape], env={**os.environ, native.SETTING: "1"},
                            cwd=Path(__file__).parents[1], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


COMPARISON = Path(__file__).parents[1] / "scripts" / "compare_workbooks.py"


def test_the_comparison_on_real_files_tells_no_name_and_no_content(tmp_path):
    account, name = "6222020200012345678", "合成王五"
    folder = tmp_path / name
    folder.mkdir()
    # openpyxl warns with the number of a date cell that no date can show.
    statement = workbook(one(f"<v>{account}</v>", f' s="{DAY}"'))
    (folder / f"{name}{account}.xlsx").write_bytes(statement)
    with zipfile.ZipFile(folder / f"{name}.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{name}/{account}.xls", statement)
        archive.writestr(f"{account}.txt", name * 4000)
    packed = bytearray((folder / f"{name}.zip").read_bytes())
    packed[packed.rindex(f"{account}.txt".encode(), 0, packed.index(b"PK\1\2")) + len(account) + 4] ^= 0xFF
    (folder / f"{name}.zip").write_bytes(packed)
    (folder / f"{account}.xlsx").write_bytes(b"PK\3\4" + name.encode())
    result = subprocess.run([sys.executable, COMPARISON, folder], capture_output=True, text=True, timeout=60)
    assert result.returncode == 1 and result.stderr == ""
    assert "workbooks: 2\n" in result.stdout and "differences: 0\n" in result.stdout
    assert "archive members that cannot be read: 1\n" in result.stdout and "archives that cannot be read: 1\n" in result.stdout
    assert "sheets left to openpyxl by Rust: 0\nstring tables left to openpyxl by Rust: 0\n" in result.stdout
    assert account not in result.stdout and name not in result.stdout
    missing = subprocess.run([sys.executable, COMPARISON, folder / "没有"], capture_output=True, text=True, timeout=60)
    assert missing.returncode == 1 and "files that cannot be read: 1\n" in missing.stdout and "没有" not in missing.stdout + missing.stderr


def test_the_comparison_reports_a_difference_and_a_file_it_cannot_open(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("compare_workbooks", COMPARISON)
    comparison = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(comparison)
    passed_over = Counter()

    def walk(_path, onerror):
        onerror(PermissionError(13, "Permission denied", str(tmp_path / "合成王五")))
        return []

    with monkeypatch.context() as patch:
        patch.setattr(comparison.os, "walk", walk)
        assert comparison.files_below(tmp_path, passed_over) == [] and passed_over == {"folders that cannot be read": 1}
    counts, notes = comparison.compare((tmp_path / "合成王五.xlsx", ()))
    assert counts["workbooks not compared"] == 1 and notes == ["not compared, FileNotFoundError"]
    monkeypatch.setattr(xlsx_cells, "_native", rust)
    by_rust = xlsx_cells._rows
    monkeypatch.setattr(xlsx_cells, "_rows", lambda *arguments: ([str(value) for value in row] for row in by_rust(*arguments)))
    (tmp_path / "one.xlsx").write_bytes(workbook(sheet(ROW)))
    counts, notes = comparison.compare((tmp_path / "one.xlsx", ()))
    assert notes == ["sheet 1 row 1 column 1: _WorkbookValue(int) and str"]


LEDGER = [["交易时间", "交易户名", "交易账号", "交易对手户名", "交易对手账号", "收付标志", "交易金额", "交易余额", "币种"],
          ["2026-01-01 08:00:00", "合成甲", "6222000000000001", "合成乙", "6222000000000002", "出", 1.25, 98.75, "人民币"],
          ["2026-01-02 09:30:00", "合成甲", "6222000000000001", "合成丙", "6222000000000003", "进", 2.5, 101.25, "人民币"]]


def _cut_sheet(raw):
    """The workbook with its sheet broken off within a row."""
    packed = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as old, zipfile.ZipFile(packed, "w") as new:
        for name in old.namelist():
            part = old.read(name)
            new.writestr(name, part[:part.rindex(b"<c ")] if "worksheets/" in name else part)
    return packed.getvalue()


def _damaged_value(raw, rows):
    """A stored workbook of ``rows`` ledger rows without stated dimensions, one byte of an amount changed after packing.

    Python alone meets the checksum when it opens the workbook, Rust meets the amount first in a sheet read in parts."""
    packed, body = io.BytesIO(), b"".join(
        b'<row><c t="inlineStr"><is><t>SYN</t></is></c><c><v>1.25</v></c></row>' for _ in range(rows))
    with zipfile.ZipFile(io.BytesIO(raw)) as old, zipfile.ZipFile(packed, "w") as new:
        for name in old.namelist():
            part = old.read(name)
            if name.endswith("sheet1.xml"):
                part = re.sub(rb"<dimension[^>]*/>", b"", re.sub(rb"<sheetData>.*</sheetData>", lambda _: b"<sheetData>" + body + b"</sheetData>", part))
            new.writestr(name, part)
    return packed.getvalue().replace(b"<v>1.25</v>", b"<v>1x25</v>", 1)


def _files():
    book = Workbook()
    for row in LEDGER:
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    xlsx, xls = stream.getvalue(), xls_fixtures.workbook([("流水", LEDGER)])
    wrong = bytearray(xlsx)
    # A byte within the packed sheet: the archive opens, the part does not unpack or fails its checksum.
    with zipfile.ZipFile(io.BytesIO(xlsx)) as archive:
        sheet_at = archive.getinfo("xl/worksheets/sheet1.xml")
    wrong[sheet_at.header_offset + 30 + len(sheet_at.filename) + sheet_at.compress_size // 2] ^= 0xFF
    return {"whole.xlsx": xlsx, "whole.xls": xls, "cut.xlsx": xlsx[:len(xlsx) // 2], "half a sheet.xlsx": _cut_sheet(xlsx),
            "wrong byte.xlsx": bytes(wrong), "wrong amount.xlsx": _damaged_value(xlsx, 6000), "empty.xlsx": b"", "text.xlsx": "不是工作簿".encode(), "cut.xls": xls[:len(xls) // 2],
            "xls named.xlsx": xls, "xlsx named.xls": xlsx}


@pytest.mark.parametrize("name", _files())
def test_an_upload_is_read_or_refused_alike(client, database, make_case, monkeypatch, name):
    """Old and damaged workbooks through the public preview, with the module and with Python alone."""
    raw, answers = _files()[name], []
    for module in (None, rust):
        for user in (import_staging, xlsx_cells):
            monkeypatch.setattr(user, "_native", module)
        case_id = make_case(f"SYN read by {module and 'Rust'}")
        response = client.post("/api/import/preview", params={"case_id": case_id}, files={"file": (name, raw)})
        body = response.json()
        answers.append((response.status_code, response.headers.get("x-fundstrace-import-failure-kind"),
                        {key: value for key, value in body.items() if key != "import_id"}))
        assert database.q_raw("select id from flows where case_id=?", [case_id]) == []
    assert answers[0] == answers[1]
    assert (answers[0][0] == 200) == (name in {"whole.xlsx", "whole.xls"} or "named" in name), answers[0]


@pytest.mark.parametrize("module", [None, rust])
def test_a_failed_read_lets_go_of_the_rows_before_it(monkeypatch, module):
    class Row(list):
        """A list that can be watched."""

    monkeypatch.setattr(xlsx_cells, "_native", module)
    book = Workbook()
    for number in range(3):
        book.active.append([number, date(2026, 1, 1)])
    stream = io.BytesIO()
    book.save(stream)

    def value(row_no, index, cell):
        if row_no == 3 and index == 1:
            raise RuntimeError("synthetic")
        return cell.value

    def read():
        kept = Row()
        watched.append(weakref.ref(kept))
        for row in xlsx_cells.rows(xlsx_cells.load(stream.getvalue()).active, value, lambda number, _: number):
            kept.append(row)

    watched = []
    gc.collect()
    gc.disable()
    try:
        with suppress(RuntimeError):
            read()
        assert watched[0]() is None
    finally:
        gc.enable()
