"""Standalone HTML, DOCX tables and DAT text are read only when their reading is certain.

Each synthetic form carries the same three rows (total 60.00).
"""
from decimal import Decimal
import io
import zipfile

import pytest

from test_folder_evidence import complete
from test_intake_formats import html_table
from test_intake_resilience import HEADER, committed_total, csv_bytes, directory, failures, rows, upload, zipped

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx_table(prefix="A"):
    def cell(text, span=None):
        properties = f'<w:tcPr><w:gridSpan w:val="{span}"/></w:tcPr>' if span else ""
        return f"<w:tc>{properties}<w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"
    title = f'<w:tbl><w:tr>{cell("协查结果说明", 2)}</w:tr></w:tbl><w:p><w:r><w:t>明细如下：</w:t></w:r></w:p>'
    body = "".join("<w:tr>" + "".join(cell(value) for value in row) + "</w:tr>"
                   for row in [HEADER, *rows(prefix, ("10.00", "20.00", "30.00"))])
    document = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W}"><w:body>'
                f'{title}<w:tbl>{body}</w:tbl></w:body></w:document>')
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                         '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        package.writestr("word/document.xml", document)
    return stream.getvalue()


def dat_text(prefix="A"):
    return ("﻿" + "\r\n".join("\t".join(row) for row in [HEADER, *rows(prefix, ("10.00", "20.00", "30.00"))]) + "\r\n").encode()


@pytest.mark.parametrize("name", ["网银.html", "网银.htm", "协查.docx", "协查.dat"])
def test_standalone_document_is_read_when_its_reading_is_certain(client, make_case, name):
    raw = {".html": html_table(), ".htm": html_table(), ".docx": docx_table(), ".dat": dat_text()}[name[name.rindex("."):]]
    cid = make_case("SYN document format")
    response = upload(client, cid, name, raw)
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["filename"] == name
    assert view["table_summary"]["accepted"] == 3
    assert view["table_summary"]["currency_totals"] == {"CNY": "60.00"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 3, job
    assert committed_total(client, cid) == (3, Decimal("60.00"))
    assert client.get(f"/api/v1/cases/{cid}/sources/{job['result']['source_id']}/file").content == raw
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("document.fundcase", package.content)})
    assert restored.status_code == 200, restored.text


@pytest.mark.parametrize("name, raw", [
    ("混码.dat", b"\xef\xbb\xbf\xe4\xba\xa4\xe6\x98\x93\x80\xff\xfe\n2026\t1\n"),
    ("无表.docx", zipped([("word/document.xml", f'<w:document xmlns:w="{W}"><w:body><w:p/></w:body></w:document>')])),
    ("无表.html", b"<html><body><p>no statement</p></body></html>"),
], ids=["undecodable-dat", "docx-without-table", "html-without-table"])
def test_uncertain_document_is_a_classified_file_failure(client, make_case, name, raw):
    cid = make_case("SYN uncertain document")
    response = upload(client, cid, name, raw)
    assert response.status_code == 400, response.text
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"


@pytest.mark.parametrize("route", ["directory", "zip"])
def test_document_members_are_read_like_their_standalone_files(client, make_case, route):
    cid = make_case("SYN document members")
    members = [("a.csv", csv_bytes("C", ("1.00",))), ("网银.html", html_table(prefix="H")),
               ("协查.docx", docx_table("D")), ("协查.dat", dat_text("T"))]
    response = directory(client, cid, members) if route == "directory" else upload(client, cid, "docs.zip", zipped(members))
    assert response.status_code == 200, response.text
    view = response.json()
    assert failures(view) == {}
    assert view["table_summary"]["accepted"] == 10
    assert view["table_summary"]["currency_totals"] == {"CNY": "181.00"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 10, job
