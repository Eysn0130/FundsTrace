"""Markup workbooks stay bounded: spans, entities and document size cannot amplify a small file.

Each hostile file is a few hundred bytes to a few dozen KiB; it must be refused
as a file failure quickly and without large allocations.
"""
import io
import time
import tracemalloc
import zipfile
from decimal import Decimal

import pytest

from test_folder_evidence import complete
from test_intake_documents import W, docx_table
from test_intake_formats import html_table, spreadsheetml
from test_intake_resilience import HEADER, committed_total, rows, upload


def refused_within_bounds(client, cid, name, raw, *, seconds=20, megabytes=256):
    tracemalloc.start()
    started = time.monotonic()
    try:
        response = upload(client, cid, name, raw)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert response.status_code == 400, response.text[:300]
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
    assert time.monotonic() - started < seconds
    assert peak < megabytes * 1024 * 1024, peak
    return response


def test_html_spans_cover_only_existing_rows(client, make_case):
    cid = make_case("SYN html span bomb")
    raw = b'<html><table><tr><td rowspan="1000000" colspan="256">x</td></tr><tr><td>y</td></tr></table></html>'
    assert len(raw) < 140
    refused_within_bounds(client, cid, "span.xls", raw)


def test_spreadsheetml_merges_cover_only_existing_rows(client, make_case):
    cid = make_case("SYN xml merge bomb")
    raw = ('<?xml version="1.0"?><Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
           'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="a"><Table>'
           '<Row><Cell ss:MergeDown="1000000" ss:MergeAcross="255"><Data ss:Type="String">x</Data></Cell></Row>'
           '<Row ss:Index="900000"><Cell><Data ss:Type="String">y</Data></Cell></Row>'
           '</Table></Worksheet></Workbook>').encode()
    refused_within_bounds(client, cid, "merge.xls", raw)


def entity_xml(root):
    laughs = "".join(f'<!ENTITY l{n} "{"&l%d;" % (n - 1) * 10 if n else "lol" * 10}">' for n in range(8))
    return f'<?xml version="1.0"?><!DOCTYPE {root} [{laughs}]>'


@pytest.mark.parametrize("variant", ["plain", "utf16", "padded"])
def test_spreadsheetml_entity_declarations_are_refused_at_the_parser(client, make_case, variant):
    cid = make_case("SYN xml entities")
    body = ('<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">'
            '<Worksheet ss:Name="a"><Table><Row><Cell><Data ss:Type="String">&l7;</Data></Cell></Row></Table></Worksheet></Workbook>')
    head = '<?xml version="1.0"?><!-- urn:schemas-microsoft-com:office:spreadsheet -->'
    padding = " " * (70 * 1024) if variant == "padded" else ""
    text = head + padding + entity_xml("Workbook")[len('<?xml version="1.0"?>'):] + body
    raw = text.replace('<?xml version="1.0"?>', '<?xml version="1.0" encoding="UTF-16"?>').encode("utf-16") if variant == "utf16" else text.encode()
    refused_within_bounds(client, cid, "entities.xls", raw)


def docx_with(document):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("word/document.xml", document)
    return stream.getvalue()


@pytest.mark.parametrize("variant", ["plain", "utf16", "padded"])
def test_docx_entity_declarations_are_refused_at_the_parser(client, make_case, variant):
    cid = make_case("SYN docx entities")
    body = (f'<w:document xmlns:w="{W}"><w:body><w:tbl><w:tr><w:tc><w:p><w:r><w:t>&l7;</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>b</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>')
    padding = " " * (70 * 1024) if variant == "padded" else ""
    text = '<?xml version="1.0"?>' + padding + entity_xml("w:document")[len('<?xml version="1.0"?>'):] + body
    document = text.replace('<?xml version="1.0"?>', '<?xml version="1.0" encoding="UTF-16"?>').encode("utf-16") if variant == "utf16" else text.encode()
    refused_within_bounds(client, cid, "entities.docx", docx_with(document))


def test_a_small_docx_cannot_expand_into_a_large_document(client, make_case):
    cid = make_case("SYN docx expansion")
    padding = " " * (40 * 1024 * 1024)
    raw = docx_with(f'<w:document xmlns:w="{W}"><w:body><w:p><w:r><w:t>{padding}</w:t></w:r></w:p></w:body></w:document>')
    del padding
    assert len(raw) < 64 * 1024
    refused_within_bounds(client, cid, "big.docx", raw)


def test_html_reads_the_transaction_table_below_an_information_table(client, make_case):
    cid = make_case("SYN html info table")
    info = "<table><tr><td>账号</td><td>A-OWN</td></tr><tr><td>户名</td><td>合成甲</td></tr><tr><td>币种</td><td>人民币</td></tr></table>"
    page = html_table().decode().replace("<body>", "<body>" + info, 1).encode()
    view = upload(client, cid, "info.xls", page).json()
    assert view["table_summary"]["accepted"] == 3 and view["table_summary"]["currency_totals"] == {"CNY": "60.00"}


def test_spreadsheetml_numbers_keep_their_decimal_text(client, make_case):
    cid = make_case("SYN xml decimals")
    # 18 significant digits: a binary float cannot hold the cents of the first.
    amounts = ["1234567890123456.78", "0.10", "0.20"]
    def row(values, types):
        return "<Row>" + "".join(f'<Cell><Data ss:Type="{kind}">{value}</Data></Cell>' for value, kind in zip(values, types)) + "</Row>"
    body = [row(HEADER, ["String"] * 6)] + [
        row([when.replace(" ", "T"), own, peer, amount, side, currency], ["DateTime", "String", "String", "Number", "String", "String"])
        for (when, own, peer, _, side, currency), amount in zip(rows("A", amounts), amounts)]
    raw = ('<?xml version="1.0"?><Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
           'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="a"><Table>'
           + "".join(body) + "</Table></Worksheet></Workbook>").encode()
    view = upload(client, cid, "decimals.xls", raw).json()
    assert view["table_summary"]["currency_totals"] == {"CNY": "1234567890123457.08"}
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    assert committed_total(client, cid) == (3, Decimal("1234567890123457.08"))


@pytest.mark.parametrize("name, raw, reading", [
    ("a.xls", None, "html"), ("b.xls", None, "spreadsheetml"), ("c.docx", None, "docx")])
def test_the_reading_kind_is_recorded(client, database, make_case, name, raw, reading):
    import json
    raw = {"html": html_table, "spreadsheetml": spreadsheetml, "docx": docx_table}[reading]()
    cid = make_case("SYN reading kind")
    view = upload(client, cid, name, raw).json()
    request = json.loads(database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]["request_json"])
    # Review L5: the markup readers now read every table: version 2.
    assert request["_reading"] == f"{reading}-v2"
    job = complete(client, cid, view)
    assert job["result"]["reading"] == f"{reading}-v2"


def page(*tables):
    cells = lambda row, tag: "".join(f"<{tag}>{value}</{tag}>" for value in row)
    body = "".join("<table>" + "".join(f"<tr>{cells(row, 'th' if index == 0 and header else 'td')}</tr>"
                                       for index, row in enumerate(table)) + "</table>" for header, table in tables)
    return f'<html><head><meta charset="utf-8"></head><body>{body}</body></html>'.encode()


def test_every_table_of_a_paged_html_export_is_read(client, make_case):
    # Review N4: the second page of a paged export was dropped silently.
    cid = make_case("SYN paged html")
    raw = page((True, [HEADER, *rows("A", ("10.00", "20.00", "30.00"))]), (True, [HEADER, *rows("B", ("1.00", "2.00", "3.00"))]))
    view = upload(client, cid, "paged.xls", raw).json()
    assert view["table_summary"]["accepted"] == 6 and view["table_summary"]["currency_totals"] == {"CNY": "66.00"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and committed_total(client, cid) == (6, Decimal("66.00"))


def test_every_table_of_a_word_document_is_read(client, make_case):
    from test_intake_documents import docx_table
    import io as stdio
    raw = docx_table("A")
    with zipfile.ZipFile(stdio.BytesIO(raw)) as package:
        document = package.read("word/document.xml").decode()
    body = "".join("<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{value}</w:t></w:r></w:p></w:tc>" for value in row) + "</w:tr>"
                   for row in [HEADER, *rows("B", ("1.00", "2.00", "3.00"))])
    raw = docx_with(document.replace("</w:body>", f"<w:tbl>{body}</w:tbl></w:body>"))
    cid = make_case("SYN two word tables")
    view = upload(client, cid, "two.docx", raw).json()
    assert view["table_summary"]["accepted"] == 6 and view["table_summary"]["currency_totals"] == {"CNY": "66.00"}


def test_a_table_without_a_recognisable_header_is_listed_not_dropped(client, make_case):
    cid = make_case("SYN headerless table")
    notes = [["合成附注甲", "说明文字一"], ["合成附注乙", "说明文字二"], ["合成附注丙", "说明文字三"]]
    view = upload(client, cid, "mixed.xls", page((True, [HEADER, *rows("A", ("10.00", "20.00", "30.00"))]), (False, notes))).json()
    assert view["table_summary"]["accepted"] == 3
    # Review L3: the workbook and the sheet's place, never the internal path; counted in rows.
    assert [(failure["member_path"], failure["reason"], failure["rows"]) for failure in view["table_summary"]["member_failures"]] == [
        ("worksheets/0002", "mixed.xls 第2张表：未识别表头", 3)]


def test_a_large_html_table_is_read_or_refused_with_the_limit_it_hits(client, make_case):
    # Review N5: 33 MiB and 900,000 rows; past the cell budget, the message names that budget.
    line = "<tr><td>2026-01-01 10:00:00</td><td>A-OWN</td><td>A-PEER</td><td>1.00</td><td>出</td><td>CNY</td></tr>"
    count = 900_000
    head = "<html><body><table><tr>" + "".join(f"<th>{value}</th>" for value in HEADER) + "</tr>"
    raw = (head + line * count + "</table></body></html>").encode()
    assert len(raw) > 33 * 1024 * 1024 and len(raw) < 128 * 1024 * 1024
    cid = make_case("SYN large html")
    response = upload(client, cid, "large.xls", raw)
    if response.status_code == 200:
        assert response.json()["table_summary"]["accepted"] == count
    else:
        message = response.json()["error"]["message"]
        assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
        assert "单元格数" in message and "4,000,000" in message, message


@pytest.mark.parametrize("opening", ["<!--", "<![CDATA[", "<script>", "<style>", "<td title=\""])
def test_an_unclosed_construct_cannot_make_the_page_parse_in_square_time(client, make_case, opening):
    # Review M1: an unclosed comment (or CDATA, script, style, tag) after a
    # small table made every chunk re-join and re-search the whole buffer.
    from app import table_markup
    from app.table_import import TableImportError
    table = page((True, [HEADER, *rows("A", ("10.00", "20.00", "30.00"))]))
    raw = table.replace(b"</body>", opening.encode() + b"x" * (16 * 1024 * 1024) + b"</body>")
    tracemalloc.start()
    started = time.monotonic()
    try:
        with pytest.raises(TableImportError, match="未闭合"):
            table_markup.read_html(raw)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    # The reader alone: the page text and at most the bounded unfinished buffer.
    assert time.monotonic() - started < 5 and peak < 96 * 1024 * 1024, peak
    response = upload(client, make_case("SYN unclosed construct"), "unclosed.xls", raw)
    assert response.status_code == 400 and "未闭合" in response.json()["error"]["message"]
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"


def test_a_headerless_worksheet_names_its_workbook_and_sheet_inside_an_archive(client, make_case):
    from test_intake_resilience import xlsx_bytes, zipped
    import openpyxl
    book = openpyxl.load_workbook(io.BytesIO(xlsx_bytes("A", ("10.00",))))
    notes = book.create_sheet("说明")
    for row in (["合成附注甲", "说明文字一"], ["合成附注乙", "说明文字二"]):
        notes.append(row)
    stream = io.BytesIO()
    book.save(stream)
    view = upload(client, make_case("SYN headerless sheet"), "bundle.zip", zipped([("dir/网银.xlsx", stream.getvalue())])).json()
    assert [(failure["reason"], failure["rows"]) for failure in view["table_summary"]["member_failures"]] == [
        ("网银.xlsx 第2张表（说明）：未识别表头", 2)]


@pytest.mark.parametrize("path", ["dir/登记表.csv", "登记表.txt", "table.csv"])
def test_a_headerless_text_table_of_an_archive_is_listed_as_not_imported(client, make_case, path):
    """The good table is imported and the other named, in the preview and in the receipt the list of imports shows."""
    from test_intake_resilience import zipped
    good = "\n".join(",".join(map(str, row)) for row in [HEADER, *rows("A", ("10.00", "20.00"))]).encode("utf-8-sig")
    notes = "甲,乙,丙\n合成一,1,2\n合成二,3,4\n".encode("utf-8-sig")
    blob, cid = zipped([("good.csv", good), (path, notes)]), make_case("SYN headerless text")
    listed = [{"member_path": path, "reason": "未识别表头", "rows": 3}]
    view = upload(client, cid, "bundle.zip", blob).json()
    assert view["table_summary"]["accepted"] == 2 and view["table_summary"]["member_failures"] == listed
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [], "ready_revision": view["ready_evidence"]["revision"]}
    assert client.post(f"/api/v1/cases/{cid}/imports/{view['import_id']}/commit", json=body).status_code == 200
    deadline = time.monotonic() + 60
    while (item := client.get(f"/api/v1/cases/{cid}/imports").json()["items"][0])["stage"] != "done" and time.monotonic() < deadline:
        time.sleep(.05)
    assert item["result"]["ok"] == 2 and item["result"]["table_summary"]["member_failures"] == listed


def test_a_headerless_text_file_uploaded_alone_is_no_refused_part(client, make_case):
    view = upload(client, make_case("SYN headerless file"), "登记表.csv", "甲,乙,丙\n合成一,1,2\n".encode("utf-8-sig")).json()
    assert view["table_summary"]["accepted"] == 0 and "member_failures" not in view["table_summary"]


@pytest.mark.parametrize("large", [
    '<img src="data:image/png;base64,' + "A" * (9 * 1024 * 1024) + '">',
    "<script>var synthetic = '" + "x" * (9 * 1024 * 1024) + "';</script>",
], ids=["data-uri-image", "inline-script"])
def test_a_single_tag_or_script_over_the_bound_is_named_as_such(client, make_case, large):
    # A closed but very large construct is refused for its size, not reported as unclosed.
    table = page((True, [HEADER, *rows("A", ("10.00", "20.00", "30.00"))]))
    raw = table.replace(b"</body>", large.encode() + b"</body>")
    response = upload(client, make_case("SYN large single tag"), "large-tag.xls", raw)
    assert response.status_code == 400
    message = response.json()["error"]["message"]
    assert "单个标签或脚本超过 8 MiB" in message and "未闭合" not in message, message


BOUND_PAGES = {
    "data-uri-image": ('<img src="data:image/png;base64,' + "A" * (9 * 1024 * 1024) + '">', "单个标签或脚本超过 8 MiB"),
    "inline-script": ("<script>var synthetic = '" + "x" * (9 * 1024 * 1024) + "';</script>", "单个标签或脚本超过 8 MiB"),
    "quoted-gt-tag": ('<td title="a>b ' + "y" * (9 * 1024 * 1024) + '">', "单个标签或脚本超过 8 MiB"),
    "unclosed-comment": ("<!--" + "x" * (9 * 1024 * 1024), "未闭合"),
    "unclosed-tag": ('<td title="' + "x" * (9 * 1024 * 1024), "未闭合"),
    "unclosed-script": ("<script>" + "x" * (9 * 1024 * 1024), "未闭合"),
}


def _buffering(monkeypatch, buffering):
    """Make the HTML parser buffer differently: other chunk sizes, or never keep anything between feeds."""
    from html.parser import HTMLParser
    from app import table_markup
    if buffering == "small-chunks":
        monkeypatch.setattr(table_markup, "_CHUNK", 4096)
    elif buffering == "whole-page":
        monkeypatch.setattr(table_markup, "_CHUNK", 1 << 30)
    elif buffering == "cleared":
        def feed(parser, data):
            HTMLParser.feed(parser, data)
            parser.rawdata = ""
        monkeypatch.setattr(table_markup._Tables, "feed", feed)


BUFFERINGS = ["chunked", "small-chunks", "whole-page", "cleared"]


@pytest.mark.parametrize("buffering", BUFFERINGS)
@pytest.mark.parametrize("name", list(BOUND_PAGES))
def test_the_markup_bound_does_not_depend_on_how_the_parser_buffers(monkeypatch, name, buffering):
    # CI review: the decision read HTMLParser's buffer, which a Python patch
    # release stopped growing. Whatever the parser keeps between feeds
    # (nothing, with "cleared"), the page is decided alike.
    from app import table_markup
    from app.table_import import TableImportError
    _buffering(monkeypatch, buffering)
    large, message = BOUND_PAGES[name]
    raw = page((True, [HEADER, *rows("A", ("10.00", "20.00", "30.00"))])).replace(b"</body>", large.encode() + b"</body>")
    with pytest.raises(TableImportError, match=message) as refused:
        table_markup.read_html(raw)
    assert ("未闭合" in str(refused.value)) == (message == "未闭合")


def test_a_page_of_many_small_constructs_over_the_bound_is_read(client, make_case):
    # Only one construct is bounded: a page whose many small tags, comments
    # and quoted values add up to more than 8 MiB is read as usual.
    from app import table_markup
    filler = '<p class="note" title="a>b">合成说明</p><!-- synthetic --><!DOCTYPE x><script>var s = "<b>";</script>'
    raw = page((True, [HEADER, *rows("A", ("10.00", "20.00", "30.00"))])).replace(
        b"</body>", (filler * (table_markup.MAX_PENDING_MARKUP // len(filler) + 1000)).encode() + b"</body>")
    assert len(raw) > table_markup.MAX_PENDING_MARKUP
    cid = make_case("SYN many small constructs")
    view = upload(client, cid, "many.xls", raw).json()
    assert view["table_summary"]["accepted"] == 3 and view["table_summary"]["currency_totals"] == {"CNY": "60.00"}


RAW_STARTS = ["<script src=a/>", "<script/>", '<SCRIPT src="a"/>']


@pytest.mark.parametrize("closed", [True, False], ids=["closed", "unclosed"])
@pytest.mark.parametrize("start", RAW_STARTS)
def test_a_raw_text_start_written_as_self_closing_still_opens_raw_text(monkeypatch, start, closed):
    # Review M1 of 01c7122: "/>" does not end a script, as in browsers; its
    # body is bounded up to its end tag, or refused as unclosed without one.
    from app import table_markup
    from app.table_import import TableImportError
    body = start + "var synthetic = '" + "x" * (9 * 1024 * 1024) + "';" + ("</script>" if closed else "")
    raw = page((True, [HEADER, *rows("A", ("10.00", "20.00", "30.00"))])).replace(b"</body>", body.encode() + b"</body>")
    for buffering in BUFFERINGS:
        with monkeypatch.context() as patch:
            _buffering(patch, buffering)
            with pytest.raises(TableImportError, match="单个标签或脚本超过 8 MiB" if closed else "未闭合"):
                table_markup.read_html(raw)


@pytest.mark.parametrize("tag", ["<br/>", "<img src=a/>", '<IMG SRC="a"/>'])
def test_an_ordinary_self_closing_tag_before_long_text_is_read(tag):
    from app import table_markup
    raw = page((True, [HEADER, *rows("A", ("10.00", "20.00", "30.00"))])).replace(
        b"</body>", (tag + "合成说明" * (3 * 1024 * 1024)).encode() + b"</body>")
    assert len(raw) > table_markup.MAX_PENDING_MARKUP
    [sheet] = table_markup.read_html(raw)
    assert [row[3] for row in sheet["rows"][1:]] == ["10.00", "20.00", "30.00"]
