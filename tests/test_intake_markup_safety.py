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
    assert request["_reading"] == reading
