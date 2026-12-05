"""Spreadsheet and archive formats are identified by their leading bytes, not the name.

Each synthetic form carries the same three rows; the expected count and total
come from those literal rows.
"""
import io
from decimal import Decimal
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from app import rar_archive, table_archive
from test_folder_evidence import complete
from test_intake_resilience import (HEADER, committed_total, csv_bytes, directory, failures, rows, upload, xlsx_bytes,
                                    zipped)
from xls_fixtures import workbook

TOTAL = {"CNY": "60.00"}
needs_decoder = pytest.mark.skipif(sys.platform not in {"darwin", "win32"},
                                   reason="The vendored 7-Zip decoder currently targets macOS and Windows x64")


def html_table(encoding="utf-8", prefix="A"):
    cells = lambda row, tag: "".join(f"<{tag}>{value}</{tag}>" for value in row)
    body = "".join(f"<tr>{cells(row, 'td')}</tr>" for row in rows(prefix, ("10.00", "20.00", "30.00")))
    banner = "<table><tr><td>账户交易明细</td></tr><tr><td>查询日期：2026-02-01</td></tr></table>"
    page = (f'<html><head><meta http-equiv="Content-Type" content="text/html; charset={encoding}"></head><body>'
            f'{banner}<table border="1"><tr>{cells(HEADER, "th")}</tr>{body}</table>'
            f'<table><tr><td>合计</td><td>60.00</td></tr></table></body></html>')
    return page.encode(encoding)


def spreadsheetml(extra_sheet=False, prefix="A"):
    def row(values, types):
        return "<Row>" + "".join(f'<Cell><Data ss:Type="{kind}">{value}</Data></Cell>' for value, kind in zip(values, types)) + "</Row>"
    data = [row(HEADER, ["String"] * 6)]
    for when, own, peer, amount, side, currency in rows(prefix, ("10", "20", "30")):
        data.append(row([when.replace(" ", "T") + ".000", own, peer, amount, side, currency],
                        ["DateTime", "String", "String", "Number", "String", "String"]))
    other = ('<Worksheet ss:Name="说明"><Table>' + row(HEADER, ["String"] * 6)
             + row(["2026-03-01T10:00:00.000", "A-OWN", "X", "999", "出", "CNY"],
                   ["DateTime", "String", "String", "Number", "String", "String"]) + "</Table></Worksheet>") if extra_sheet else ""
    return ('<?xml version="1.0"?>\n<?mso-application progid="Excel.Sheet"?>\n'
            '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:o="urn:schemas-microsoft-com:office:office" '
            'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">'
            '<Styles><Style ss:ID="Default"/></Styles>'
            f'<Worksheet ss:Name="交易明细"><Table>{"".join(data)}</Table></Worksheet>{other}</Workbook>').encode("utf-8")


def xlsm_bytes(prefix="A"):
    """A macro-enabled workbook: the macro part is retained in the original and never run."""
    source = zipfile.ZipFile(io.BytesIO(xlsx_bytes(prefix, ("10.00", "20.00", "30.00"))))
    target_stream = io.BytesIO()
    with zipfile.ZipFile(target_stream, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "[Content_Types].xml":
                data = data.replace(b"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
                                    b"application/vnd.ms-excel.sheet.macroEnabled.main+xml")
                data = data.replace(b"</Types>", b'<Default Extension="bin" ContentType="application/vnd.ms-office.vbaProject"/></Types>')
            target.writestr(info, data)
        target.writestr("xl/vbaProject.bin", b"\xd0\xcf\x11\xe0synthetic macro storage that must never execute")
    return target_stream.getvalue()


def biff_bytes(prefix="A"):
    return workbook([("交易明细", [HEADER, *rows(prefix, ("10.00", "20.00", "30.00"))])])


def seven_zip(tmp_path, members, *, password=None, encrypt_headers=False):
    source = tmp_path / "seven-source"
    source.mkdir()
    for name, content in members:
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    output = tmp_path / "synthetic.7z"
    command = [str(rar_archive._decoder()), "a", "-t7z", "-bd", "-bb0", "-y"]
    if password:
        command += [f"-p{password}"] + (["-mhe=on"] if encrypt_headers else [])
    subprocess.run(command + ["--", str(output), *(name for name, _ in members)], cwd=source, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return output.read_bytes()


@pytest.mark.parametrize("name, raw", [
    ("网银导出.xls", None), ("excel2003.xls", None), ("宏.xlsm", None), ("wps.et", None), ("改名.xls", None),
    ("旧表改名.xlsx", None),
], ids=["html-xls", "spreadsheetml-xls", "xlsm", "biff-et", "xlsx-named-xls", "biff-named-xlsx"])
def test_single_file_is_read_by_its_leading_bytes(client, make_case, name, raw):
    raw = {"网银导出.xls": html_table(), "excel2003.xls": spreadsheetml(), "宏.xlsm": xlsm_bytes(),
           "wps.et": biff_bytes(), "改名.xls": xlsx_bytes("A", ("10.00", "20.00", "30.00")), "旧表改名.xlsx": biff_bytes()}[name]
    cid = make_case("SYN single format")
    response = upload(client, cid, name, raw)
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["filename"] == name
    assert view["table_summary"]["accepted"] == 3
    assert view["table_summary"]["currency_totals"] == TOTAL
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 3, job
    assert committed_total(client, cid) == (3, Decimal("60.00"))
    assert client.get(f"/api/v1/cases/{cid}/sources/{job['result']['source_id']}/file").content == raw
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("single.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert committed_total(client, restored.json()["case_id"]) == (3, Decimal("60.00"))


@pytest.mark.parametrize("name, raw", [("网银导出.xls", None), ("excel2003.xls", None)], ids=["html-xls", "spreadsheetml-xls"])
def test_original_cells_of_a_markup_workbook_can_be_read_back(client, make_case, name, raw):
    raw = html_table() if name.startswith("网银") else spreadsheetml()
    cid = make_case("SYN markup review")
    view = upload(client, cid, name, raw).json()
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    member = view["table_summary"]["members"][0]["member_path"]
    review = client.get(f"/api/v1/cases/{cid}/imports/{job['result']['source_id']}/review", params={"member_path": member})
    assert review.status_code == 200, review.text
    page = review.json()
    assert page["original_error"] is None
    originals = {cell["header"]: cell["value"] for cell in page["items"][1]["original"]}
    assert originals["交易对手账卡号"] == "A-PEER1" and originals["交易金额"] in {"20.00", "20"}


def test_gbk_html_table_uses_its_declared_charset(client, make_case):
    cid = make_case("SYN gbk html")
    view = upload(client, cid, "gbk.xls", html_table("gbk")).json()
    assert view["table_summary"]["accepted"] == 3 and view["table_summary"]["currency_totals"] == TOTAL


def test_spreadsheetml_reads_every_worksheet(client, make_case):
    # Review N4 (supersedes "first worksheet only"): read as the same workbook saved as .xlsx is.
    cid = make_case("SYN xml every sheet")
    view = upload(client, cid, "two.xls", spreadsheetml(extra_sheet=True)).json()
    assert view["table_summary"]["accepted"] == 4 and view["table_summary"]["currency_totals"] == {"CNY": "1059.00"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and committed_total(client, cid) == (4, Decimal("1059.00"))


def test_html_without_any_header_table_is_a_classified_file_failure(client, make_case):
    cid = make_case("SYN html without table")
    response = upload(client, cid, "empty.xls", b"<html><body><p>no statement here</p></body></html>")
    assert response.status_code == 400
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"


def test_xml_with_entity_declarations_is_refused(client, make_case):
    cid = make_case("SYN xml entity")
    raw = spreadsheetml().replace(b'<?mso-application progid="Excel.Sheet"?>',
                                  b'<!DOCTYPE Workbook [<!ENTITY x "expanded">]>')
    response = upload(client, cid, "entity.xls", raw)
    assert response.status_code == 400
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"


@pytest.mark.parametrize("route", ["directory", "zip"])
def test_folder_and_zip_members_are_read_by_their_leading_bytes(client, make_case, route):
    cid = make_case("SYN member formats")
    members = [("a.csv", csv_bytes("C", ("1.00",))), ("网银.xls", html_table(prefix="H")),
               ("x2003.xls", spreadsheetml(False, prefix="X")), ("宏.xlsm", xlsm_bytes("M")), ("wps.et", biff_bytes("E"))]
    response = directory(client, cid, members) if route == "directory" else upload(client, cid, "formats.zip", zipped(members))
    assert response.status_code == 200, response.text
    view = response.json()
    assert failures(view) == {}
    assert view["table_summary"]["accepted"] == 13
    assert view["table_summary"]["currency_totals"] == {"CNY": "241.00"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 13, job
    assert committed_total(client, cid) == (13, Decimal("241.00"))
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("formats.fundcase", package.content)})
    assert restored.status_code == 200, restored.text


def test_et_that_is_not_a_biff_workbook_is_listed_as_not_imported(client, make_case):
    cid = make_case("SYN unreadable et")
    view = directory(client, cid, [("a.csv", csv_bytes()), ("wps.et", b"\x00\x01synthetic proprietary spreadsheet")]).json()
    assert view["table_summary"]["accepted"] == 3
    assert list(failures(view)) == ["wps.et"]
    response = upload(client, cid, "wps.et", b"\x00\x01synthetic proprietary spreadsheet")
    assert response.status_code == 400 and response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"


@needs_decoder
def test_seven_zip_is_read_like_a_zip(client, make_case, tmp_path):
    cid = make_case("SYN 7z")
    raw = seven_zip(tmp_path, [("a.csv", csv_bytes()), ("sub/b.xlsx", xlsx_bytes()), ("c.csv", b"")])
    response = upload(client, cid, "statements.7z", raw)
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["table_summary"]["accepted"] == 6
    assert view["table_summary"]["currency_totals"] == {"CNY": "67.50"}
    assert failures(view) == {"c.csv": "空文件"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 6, job
    assert client.get(f"/api/v1/cases/{cid}/sources/{job['result']['source_id']}/file").content == raw
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("seven.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert committed_total(client, restored.json()["case_id"]) == (6, Decimal("67.50"))


@needs_decoder
def test_seven_zip_inside_a_directory_is_read(client, make_case, tmp_path):
    cid = make_case("SYN nested 7z")
    raw = seven_zip(tmp_path, [("b.xlsx", xlsx_bytes())])
    view = directory(client, cid, [("a.csv", csv_bytes()), ("inner.7z", raw)]).json()
    assert view["table_summary"]["accepted"] == 6 and failures(view) == {}


@needs_decoder
@pytest.mark.parametrize("encrypt_headers", [False, True], ids=["encrypted-members", "encrypted-headers"])
def test_encrypted_seven_zip_asks_for_the_password(client, database, make_case, tmp_path, encrypt_headers):
    cid = make_case("SYN encrypted 7z")
    raw = seven_zip(tmp_path, [("a.csv", csv_bytes())], password="synthetic", encrypt_headers=encrypt_headers)
    response = upload(client, cid, "locked.7z", raw)
    assert response.status_code == 400
    assert "密码" in response.json()["error"]["message"]
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


@needs_decoder
@pytest.mark.parametrize("limit", ["member_count", "member_size", "expanded"])
def test_seven_zip_keeps_the_archive_safety_limits(client, database, make_case, monkeypatch, tmp_path, limit):
    cid = make_case("SYN bounded 7z")
    raw = seven_zip(tmp_path, [("a.csv", csv_bytes()), ("b.xlsx", xlsx_bytes())])
    if limit == "member_count":
        # Over one reading's member budget a 7z is batched (review N3); the
        # listing cap of the decoder itself still refuses the whole archive.
        monkeypatch.setattr(rar_archive, "MAX_MEMBERS", 1)
    elif limit == "member_size":
        monkeypatch.setattr(table_archive, "MAX_MEMBER_BYTES", 64)
    else:
        monkeypatch.setattr(table_archive, "EVIDENCE_MAX_EXPANDED_BYTES", 64)
    response = upload(client, cid, "bounded.7z", raw)
    assert response.status_code == 400, response.text
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


def _count_decoder_runs(monkeypatch):
    runs = []
    start = rar_archive.subprocess.Popen

    def counted(command, *args, **options):
        runs.append(command[1])
        return start(command, *args, **options)

    monkeypatch.setattr(rar_archive.subprocess, "Popen", counted)
    return runs


@needs_decoder
def test_a_solid_seven_zip_is_decoded_once_however_many_members_it_has(client, make_case, monkeypatch, tmp_path):
    # Review M3: one decoder run per member made a solid archive quadratic.
    def members(count):
        return [(f"m{n:03d}.csv", csv_bytes(f"M{n:03d}", ("1.00",))) for n in range(count)]

    decodes = {}
    for count in (3, 60):
        folder = tmp_path / str(count)
        folder.mkdir()
        raw = seven_zip(folder, members(count))
        cid = make_case(f"SYN solid 7z {count}")
        with monkeypatch.context() as patch:
            runs = _count_decoder_runs(patch)
            view = upload(client, cid, "solid.7z", raw).json()
            assert view["table_summary"]["accepted"] == count and failures(view) == {}
            assert view["table_summary"]["currency_totals"] == {"CNY": f"{count}.00"}
            job = complete(client, cid, view)
        assert job["stage"] == "done" and job["result"]["ok"] == count, job
        assert committed_total(client, cid) == (count, Decimal(count))
        decodes[count] = runs.count("x")
    assert decodes[60] == decodes[3], decodes


@needs_decoder
def test_seven_zip_listing_stops_at_the_member_limit(client, database, make_case, monkeypatch, tmp_path):
    # Review L3: the listing is refused as soon as it passes the limit.
    raw = seven_zip(tmp_path, [(f"m{n}.csv", csv_bytes(f"M{n}", ("1.00",))) for n in range(8)])
    monkeypatch.setattr(rar_archive, "MAX_MEMBERS", 3)
    read = []
    members = rar_archive._SevenZipArchive._members

    def parsed(text):
        read.append(text.count("Path = "))
        return members(text)

    monkeypatch.setattr(rar_archive._SevenZipArchive, "_members", staticmethod(parsed))
    cid = make_case("SYN 7z member limit")
    response = upload(client, cid, "many.7z", raw)
    assert response.status_code == 400, response.text
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
    assert read == []
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


@needs_decoder
def test_a_seven_zip_with_a_damaged_member_is_refused_whole(client, make_case, tmp_path):
    raw = bytearray(seven_zip(tmp_path, [("a.csv", csv_bytes()), ("b.csv", csv_bytes("B"))]))
    # Corrupt the packed stream right after the 32-byte signature header.
    raw[40] ^= 0xFF
    cid = make_case("SYN damaged 7z member")
    response = upload(client, cid, "damaged.7z", bytes(raw))
    assert response.status_code == 400, response.text
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file", response.text


@needs_decoder
def test_a_small_seven_zip_cannot_hold_its_expansion_in_memory(tmp_path):
    # Review N2: members under the per-file spill size piled up in memory.
    import tracemalloc
    members = [(f"m{n:03d}.csv", b"0" * (1024 * 1024)) for n in range(200)]
    raw = seven_zip(tmp_path, members)
    assert len(raw) < 1024 * 1024
    tracemalloc.start()
    try:
        with rar_archive.open_archive(io.BytesIO(raw)) as archive:
            first = next(info for info in archive.infolist() if not info.is_dir())
            with archive.open(first) as leaf:
                assert leaf.read(4) == b"0000"
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 96 * 1024 * 1024, peak


@needs_decoder
def test_a_seven_zip_over_the_callers_budget_is_refused_before_decoding(monkeypatch, tmp_path):
    raw = seven_zip(tmp_path, [("a.csv", csv_bytes()), ("b.csv", csv_bytes("B"))])
    with monkeypatch.context() as patch:
        runs = _count_decoder_runs(patch)
        with rar_archive.open_archive(io.BytesIO(raw), decoded_limit=16) as archive:
            with pytest.raises(rar_archive.ArchiveLimitError):
                archive.read(archive.infolist()[0])
        assert "x" not in runs


@needs_decoder
def test_damaged_seven_zip_is_a_classified_file_failure(client, make_case):
    cid = make_case("SYN damaged 7z")
    response = upload(client, cid, "damaged.7z", b"7z\xbc\xaf\x27\x1c" + b"\x00" * 64)
    assert response.status_code == 400
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
