"""Members are read by their leading bytes, and every kind survives a case package round trip."""
import io
import json
import zipfile
from decimal import Decimal

import pytest

from pdf_forms import Page, document
from test_folder_evidence import complete
from test_intake_documents import dat_text, docx_table
from test_intake_formats import biff_bytes, html_table, spreadsheetml, xlsm_bytes
from test_intake_resilience import committed_total, csv_bytes, directory, encrypted, failures, upload, xlsx_bytes, zipped


def docx_with_paragraph():
    stream = io.BytesIO()
    body = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            '<w:p><w:r><w:t>合成说明函：本函不含表格。</w:t></w:r></w:p></w:body></w:document>')
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        package.writestr("word/document.xml", body)
    return stream.getvalue()


LETTER = document([Page().text(100, 100, "合成说明函：本函不含表格。")])


def round_trip(client, cid, total):
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("members.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert committed_total(client, restored.json()["case_id"]) == total


def damaged_crc(raw):
    data = bytearray(raw)
    start = data.index(b"PK\x03\x04")
    name_length, extra_length = (int.from_bytes(data[start + 26:start + 28], "little"),
                                 int.from_bytes(data[start + 28:start + 30], "little"))
    data[start + 30 + name_length + extra_length + 2] ^= 0xFF
    return bytes(data)


def stored(members):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_STORED) as target:
        for name, content in members:
            target.writestr(name, content)
    return stream.getvalue()


READABLE = [("a.csv", lambda: csv_bytes("C", ("1.00",))), ("wps.et", lambda: biff_bytes("E")), ("宏.xlsm", lambda: xlsm_bytes("M")),
            ("网银.html", lambda: html_table(prefix="H")), ("网银.htm", lambda: html_table(prefix="G")),
            ("协查.docx", lambda: docx_table("D")), ("协查.dat", lambda: dat_text("T")),
            ("网页.xls", lambda: html_table(prefix="P")), ("x2003.xls", lambda: spreadsheetml(False, prefix="X")),
            ("旧表改名.xlsx", lambda: biff_bytes("B")), ("网页改名.xlsx", lambda: html_table(prefix="Q"))]


@pytest.mark.parametrize("route", ["directory", "zip"])
def test_every_readable_member_kind_is_read_by_its_bytes_and_survives_a_package(client, database, make_case, route):
    cid = make_case("SYN readable member kinds")
    members = [(name, make()) for name, make in READABLE]
    response = directory(client, cid, members) if route == "directory" else upload(client, cid, "kinds.zip", zipped(members))
    assert response.status_code == 200, response.text
    view = response.json()
    assert failures(view) == {}
    # One CSV row of 1.00 and ten three-row tables of 60.00.
    assert view["table_summary"]["accepted"] == 31
    assert view["table_summary"]["currency_totals"] == {"CNY": "601.00"}
    request = json.loads(database.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])[0]["request_json"])
    readings = {path.rsplit("/", 1)[-1]: kind for path, kind in request["_member_readings"].items()}
    # Review L5: versioned labels, also in the receipt.
    assert readings["旧表改名.xlsx"] == "biff-v1" and readings["网页改名.xlsx"] == "html-v2" and readings["协查.docx"] == "docx-v2"
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 31, job
    assert job["result"]["member_readings"] == request["_member_readings"]
    assert committed_total(client, cid) == (31, Decimal("601.00"))
    round_trip(client, cid, (31, Decimal("601.00")))


UNREADABLE = ["b.csv", "c.xls", "d.xlsx", "wps.et", "宏.xlsm", "网银.html", "网银.htm", "协查.docx", "协查.dat", "inner.zip"]


def test_every_unreadable_member_kind_survives_a_package(client, make_case):
    cid = make_case("SYN unreadable member kinds")
    damaged = b"\x00\x01\x02synthetic damaged bytes\xfe\xff"
    members = [("a.csv", csv_bytes()), *[(name, damaged) for name in UNREADABLE]]
    view = directory(client, cid, members).json()
    assert sorted(failures(view)) == sorted(UNREADABLE)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 3, job
    round_trip(client, cid, (3, Decimal("60.00")))


@pytest.mark.parametrize("broken, reason", [
    (b"PK\x03\x04synthetic truncated archive", "压缩包损坏或不完整"),
    (damaged_crc(stored([("x.csv", csv_bytes("X"))])), "压缩包损坏或不完整"),
    (encrypted(zipped([("x.csv", csv_bytes("X"))])), "需要密码"),
], ids=["truncated", "bad-crc", "encrypted"])
@pytest.mark.parametrize("route", ["zip", "directory"])
def test_a_damaged_or_locked_nested_archive_is_listed_and_the_rest_imports(client, make_case, broken, reason, route):
    cid = make_case("SYN nested archive")
    members = [("a.csv", csv_bytes()), ("inner.zip", broken), ("b.xlsx", xlsx_bytes())]
    response = upload(client, cid, "outer.zip", zipped(members)) if route == "zip" else directory(client, cid, members)
    assert response.status_code == 200, response.text
    view = response.json()
    assert list(failures(view)) == ["inner.zip"] and reason in failures(view)["inner.zip"]
    assert view["table_summary"]["accepted"] == 6 and view["table_summary"]["currency_totals"] == {"CNY": "67.50"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 6, job
    round_trip(client, cid, (6, Decimal("67.50")))


@pytest.mark.parametrize("nested", ["too-deep", "traversal"])
def test_nested_safety_rules_still_refuse_the_whole_upload(client, database, make_case, nested):
    cid = make_case("SYN unsafe nested archive")
    inner = (zipped([("two.zip", zipped([("three.zip", zipped([("x.csv", csv_bytes("X"))]))]))]) if nested == "too-deep"
             else zipped([("../x.csv", csv_bytes("X"))]))
    response = upload(client, cid, "outer.zip", zipped([("a.csv", csv_bytes()), ("inner.zip", inner)]))
    assert response.status_code == 400, response.text
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


@pytest.mark.parametrize("members", [
    [("c.csv", b""), (".DS_Store", b"\x00\x00\x00\x01Bud1")],
    [("c.csv", b""), ("inner.zip", b"PK\x03\x04synthetic truncated archive")],
], ids=["only-empty-and-metadata", "only-empty-and-damaged"])
def test_an_upload_with_nothing_to_keep_is_a_file_failure(client, database, make_case, members):
    # Review L-e: rejected only when every file is damaged, locked or empty.
    cid = make_case("SYN nothing to keep")
    response = upload(client, cid, "nothing.zip", zipped(members))
    assert response.status_code == 400, response.text
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
    assert members[0][0] in response.json()["error"]["message"]
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


@pytest.mark.parametrize("members", [
    [("INN32011588ZM_999999999999901", b"S22 99999991 000000001234\r\n")],
    [("statement.pdf", LETTER)],
    [("letter.docx", docx_with_paragraph())],
    [("statement.pdf", LETTER), ("c.csv", b""), (".DS_Store", b"\x00\x00\x00\x01Bud1")],
], ids=["only-unsupported", "only-pdf", "only-word-letter", "pdf-with-empty-and-metadata"])
@pytest.mark.parametrize("route", ["zip", "directory"])
def test_an_upload_of_documents_not_yet_readable_is_kept(client, make_case, members, route):
    # Review L-e: valid documents that are not yet read as transactions are
    # kept as attachments, never refused.
    cid = make_case("SYN documents kept")
    response = upload(client, cid, "documents.zip", zipped(members)) if route == "zip" else directory(client, cid, members)
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    assert view["table_summary"]["accepted"] == 0 and view["table_summary"]["documents_kept"] == 1
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 0, job
    assert committed_total(client, cid) == (0, Decimal("0"))


PLAIN = {
    "damaged.xls": (b"this is neither BIFF nor HTML nor XML, only synthetic damaged bytes\n" * 4, "文件损坏、加密或不是能识别的表格"),
    "quoted.csv": (b'date,amount\n"unterminated', "文件损坏或不完整，无法读取"),
    "mixed.csv": ("交易时间,本方账号\t交易对手账卡号,交易金额\t收付标志\r\n2026-01-01 10:00:00,A\tB,1.00\t出\r\n".encode(),
                  "无法确定各列的分隔方式"),
    "encoding.csv": (b"\xd5\xe2,b\n\x81\x20,\x81\x20\n", "文字编码无法识别"),
}


@pytest.mark.parametrize("name", sorted(PLAIN))
def test_member_failures_read_plainly_and_keep_the_reader_detail(client, make_case, name):
    # Review L5: the list shows plain wording; the reader's own message stays as detail.
    raw, plain = PLAIN[name]
    cid = make_case("SYN plain member failure")
    view = directory(client, cid, [("a.csv", csv_bytes()), (name, raw)]).json()
    [failure] = view["table_summary"]["member_failures"]
    assert failure["member_path"] == name
    assert failure["reason"] == plain, failure
    assert failure["detail"] and failure["detail"] != plain
    job = complete(client, cid, view)
    assert job["result"]["table_summary"]["member_failures"] == [failure]


def test_plain_member_reasons_stay_as_they_are(client, make_case):
    cid = make_case("SYN plain reasons")
    view = directory(client, cid, [("a.csv", csv_bytes()), ("c.csv", b""), ("x.bin", b"\x00synthetic")]).json()
    assert {failure["member_path"]: (failure["reason"], failure.get("detail")) for failure in view["table_summary"]["member_failures"]} == {
        "c.csv": ("空文件", None), "x.bin": ("格式尚未适配，原件已保留", None)}


def test_a_member_whose_reader_failed_never_counts_as_already_imported(client, database, make_case, monkeypatch):
    # Review L6: unreadable, empty and system-metadata members are registered
    # with a SHA-256 but carry no transaction fact. When the same bytes are
    # read later (here: a reader that failed the first time), their rows are
    # new rows, neither duplicates nor history conflicts.
    from app import table_import, table_markup
    monkeypatch.setenv("FUNDS_TRACE_READERS", "0")  # The failing reader below exists in this process only.
    page, metadata = html_table(prefix="H"), b"\x00\x00\x00\x01Bud1" + b"\x00" * 64
    cid = make_case("SYN unreadable then read")
    read = table_markup.read_html

    def failing(raw):
        raise table_import.TableImportError("无法读取表格文件")

    monkeypatch.setattr(table_markup, "read_html", failing)
    first = directory(client, cid, [("a.csv", csv_bytes()), ("网银.html", page), ("c.csv", b""), (".DS_Store", metadata)]).json()
    assert sorted(failures(first)) == ["c.csv", "网银.html"]
    assert complete(client, cid, first)["result"]["ok"] == 3
    monkeypatch.setattr(table_markup, "read_html", read)
    second = directory(client, cid, [("网银.html", page), ("c.csv", b""), (".DS_Store", metadata)]).json()
    assert failures(second) == {"c.csv": "空文件"}
    assert second["table_summary"]["accepted"] == 3 and second["table_summary"]["unresolved"] == 1
    job = complete(client, cid, second)
    assert job["stage"] == "done" and job["result"]["ok"] == 3 and job["result"]["rows_dup"] == 0, job
    assert committed_total(client, cid) == (6, Decimal("120.00"))


def test_an_unreadable_member_never_counts_as_already_imported(client, database, make_case):
    # Review L6: unreadable, empty and system-metadata members are registered
    # with a SHA-256 but carry no transaction fact. When the same bytes are
    # read later (here: a page first named as a file of no known kind), their rows are
    # new rows, neither duplicates nor history conflicts.
    page, metadata = html_table(prefix="H"), b"\x00\x00\x00\x01Bud1" + b"\x00" * 64
    cid = make_case("SYN unreadable then read")
    first = directory(client, cid, [("a.csv", csv_bytes()), ("网银.bin", page), ("c.csv", b""), (".DS_Store", metadata)]).json()
    assert sorted(failures(first)) == ["c.csv", "网银.bin"]
    assert complete(client, cid, first)["result"]["ok"] == 3
    second = directory(client, cid, [("网银.html", page), ("c.csv", b""), (".DS_Store", metadata)]).json()
    assert failures(second) == {"c.csv": "空文件"}
    assert second["table_summary"]["accepted"] == 3 and second["table_summary"]["unresolved"] == 1
    job = complete(client, cid, second)
    assert job["stage"] == "done" and job["result"]["ok"] == 3 and job["result"]["rows_dup"] == 0, job
    assert committed_total(client, cid) == (6, Decimal("120.00"))


@pytest.mark.skipif(__import__("sys").platform not in {"darwin", "win32"}, reason="The vendored 7-Zip decoder targets macOS and Windows x64")
def test_a_nested_seven_zip_over_a_limit_is_refused_not_listed_as_damaged(client, database, make_case, monkeypatch, tmp_path):
    # Review L-a: a limit is not damage; the upload is refused with the limit's own message.
    from app import rar_archive
    from test_intake_formats import seven_zip
    inner = seven_zip(tmp_path, [(f"m{n}.csv", csv_bytes(f"M{n}", ("1.00",))) for n in range(4)])
    monkeypatch.setattr(rar_archive, "MAX_MEMBERS", 3)
    cid = make_case("SYN nested 7z limit")
    response = upload(client, cid, "outer.zip", zipped([("a.csv", csv_bytes()), ("inner.7z", inner)]))
    assert response.status_code == 400, response.text
    assert "成员数超出安全处理范围" in response.json()["error"]["message"]
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


@pytest.mark.skipif(__import__("sys").platform not in {"darwin", "win32"}, reason="The vendored 7-Zip decoder targets macOS and Windows x64")
def test_a_nested_seven_zip_is_decoded_once_per_reading(client, make_case, monkeypatch, tmp_path):
    # Review L-a: the completeness check and the reading share one decode.
    from app import rar_archive
    from test_intake_formats import _count_decoder_runs, seven_zip
    inner = seven_zip(tmp_path, [("x.csv", csv_bytes("X"))])
    cid = make_case("SYN nested 7z once")
    with monkeypatch.context() as patch:
        runs = _count_decoder_runs(patch)
        response = upload(client, cid, "outer.zip", zipped([("a.csv", csv_bytes()), ("inner.7z", inner)]))
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    assert view["table_summary"]["accepted"] == 6 and failures(view) == {}
    # Listing chooses the reading; the reading decodes the nested 7z once.
    assert runs.count("x") == 1, runs


def test_a_nested_archive_over_the_member_budget_is_refused_before_any_buffer(client, database, make_case, monkeypatch):
    # Review L2: every entry got a buffer before the member count was checked.
    from app import rar_archive, table_archive
    monkeypatch.setattr(table_archive, "EVIDENCE_MAX_MEMBERS", 40)
    monkeypatch.setattr(table_archive, "MAX_MEMBERS", 40)
    buffers = []
    spool = rar_archive._spool

    def counted(*args):
        buffers.append(1)
        return spool(*args)

    monkeypatch.setattr(rar_archive, "_spool", counted)
    inner = zipped([(f"e{n}.csv", b"") for n in range(200)])
    cid = make_case("SYN nested entry flood")
    response = upload(client, cid, "outer.zip", zipped([("a.csv", csv_bytes()), ("inner.zip", inner)]))
    assert response.status_code == 400, response.text[:300]
    assert buffers == []


def test_an_upload_whose_only_member_cannot_be_decoded_is_a_file_failure(client, database, make_case):
    # Text in an encoding that cannot be told is unreadable, not a document to keep.
    cid = make_case("SYN undecodable only")
    raw = "交易时间,本方账号,交易对手账卡号,交易金额,收付标志,交易币种\n".encode("utf-8") + b"\xff\xfe\x81\x20\n"
    response = directory(client, cid, [("only.csv", raw)])
    assert response.status_code == 400, response.text[:300]
    message = response.json()["error"]["message"]
    assert "only.csv" in message and "损坏、加密、为空或文字编码无法识别" in message, message
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0
