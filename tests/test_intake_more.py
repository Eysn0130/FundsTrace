"""Corrupted nested archives, text saved under a workbook name, and progress of a re-read archive."""
import io
import uuid
import zipfile
from decimal import Decimal

import pytest

from app import import_progress
from test_folder_evidence import complete
from test_intake_formats import html_table
from test_intake_resilience import (HEADER, committed_total, csv_bytes, directory, encrypted, failures, rows, upload,
                                    xlsx_bytes, zipped)


def damaged_crc(raw):
    """A complete ZIP whose single member fails its CRC check."""
    data = bytearray(raw)
    start = data.index(b"PK\x03\x04")
    name_length, extra_length = int.from_bytes(data[start + 26:start + 28], "little"), int.from_bytes(data[start + 28:start + 30], "little")
    body = start + 30 + name_length + extra_length
    data[body + 2] ^= 0xFF
    return bytes(data)


def stored(members):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_STORED) as target:
        for name, content in members:
            target.writestr(name, content)
    return stream.getvalue()


@pytest.mark.parametrize("broken", [b"PK\x03\x04synthetic truncated archive", damaged_crc(stored([("x.csv", csv_bytes("X"))]))],
                         ids=["truncated", "bad-crc"])
@pytest.mark.parametrize("route", ["zip", "directory"])
def test_a_corrupted_nested_archive_is_listed_and_the_rest_imports(client, make_case, broken, route):
    cid = make_case("SYN corrupted nested archive")
    members = [("a.csv", csv_bytes()), ("inner.zip", broken), ("b.xlsx", xlsx_bytes())]
    response = upload(client, cid, "outer.zip", zipped(members)) if route == "zip" else directory(client, cid, members)
    assert response.status_code == 200, response.text
    view = response.json()
    assert list(failures(view)) == ["inner.zip"]
    assert view["table_summary"]["accepted"] == 6
    assert view["table_summary"]["currency_totals"] == {"CNY": "67.50"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 6, job
    assert committed_total(client, cid) == (6, Decimal("67.50"))
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("nested.fundcase", package.content)})
    assert restored.status_code == 200, restored.text


def test_nested_safety_rules_still_refuse_the_whole_upload(client, database, make_case):
    cid = make_case("SYN unsafe nested archive")
    inner = zipped([("two.zip", zipped([("three.zip", zipped([("x.csv", csv_bytes("X"))]))]))])
    response = upload(client, cid, "outer.zip", zipped([("a.csv", csv_bytes()), ("inner.zip", inner)]))
    assert response.status_code == 400, response.text
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


def test_an_encrypted_nested_archive_is_listed_as_needing_a_password(client, make_case):
    # Review M1: a locked nested archive is listed with its reason; the rest imports.
    cid = make_case("SYN locked nested archive")
    inner = encrypted(zipped([("x.csv", csv_bytes("X"))]))
    view = upload(client, cid, "outer.zip", zipped([("a.csv", csv_bytes()), ("inner.zip", inner)])).json()
    assert list(failures(view)) == ["inner.zip"] and "需要密码" in failures(view)["inner.zip"]
    assert view["table_summary"]["accepted"] == 3


@pytest.mark.parametrize("name", ["wps.et", "页面.html", "协查.docx", "旧.xlsm"])
def test_unreadable_members_of_every_read_kind_survive_a_case_package(client, make_case, name):
    cid = make_case("SYN unreadable member kinds")
    view = directory(client, cid, [("a.csv", csv_bytes()), (name, b"\x00\x01synthetic unreadable bytes")]).json()
    assert list(failures(view)) == [name]
    assert complete(client, cid, view)["stage"] == "done"
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("kinds.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert committed_total(client, restored.json()["case_id"]) == (3, Decimal("60.00"))


def text_table(delimiter="\t", encoding="utf-8-sig", prefix="A"):
    return ("\r\n".join(delimiter.join(row) for row in [HEADER, *rows(prefix, ("10.00", "20.00", "30.00"))]) + "\r\n").encode(encoding)


@pytest.mark.parametrize("raw", [text_table("\t"), text_table(",", "gb18030"), text_table("\t", "utf-16")],
                         ids=["utf8-tab", "gb18030-comma", "utf16-tab"])
def test_a_text_table_named_xls_is_read_as_text(client, make_case, raw):
    cid = make_case("SYN text named xls")
    response = upload(client, cid, "网银导出.xls", raw)
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["filename"] == "网银导出.xls"
    assert view["table_summary"]["accepted"] == 3 and view["table_summary"]["currency_totals"] == {"CNY": "60.00"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 3, job
    assert client.get(f"/api/v1/cases/{cid}/sources/{job['result']['source_id']}/file").content == raw
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("text-xls.fundcase", package.content)})
    assert restored.status_code == 200, restored.text


def test_a_text_table_named_xls_inside_a_folder_is_read_as_text(client, make_case):
    cid = make_case("SYN text xls member")
    view = directory(client, cid, [("a.csv", csv_bytes("C", ("1.00",))), ("网银.xls", text_table("\t", prefix="T")),
                                   ("页面.xls", html_table(prefix="H"))]).json()
    assert failures(view) == {}
    assert view["table_summary"]["accepted"] == 7 and view["table_summary"]["currency_totals"] == {"CNY": "121.00"}


@pytest.mark.parametrize("raw", [
    "交易时间,本方账号\t交易对手账卡号,交易金额\t收付标志\r\n2026-01-01 10:00:00,A\tB,1.00\t出\r\n".encode(),
    b"plain words without any column separator\r\nsecond line\r\n",
], ids=["two-delimiters", "no-delimiter"])
def test_text_named_xls_without_a_unique_delimiter_stays_refused(client, make_case, raw):
    cid = make_case("SYN uncertain text xls")
    response = upload(client, cid, "uncertain.xls", raw)
    assert response.status_code == 400, response.text
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"


def test_progress_does_not_double_count_an_archive_read_twice(client, make_case, monkeypatch):
    # A member stating a foreign currency makes the archive be read a second time.
    ledger = ["交易时间,本方账号,对方账号,借贷标志,交易金额,余额"] + [
        f"2026-01-02 10:{n // 60:02d}:{n % 60:02d},SYN-OWN-0001,SYN-OTHER-{n:04d},借,1.00,{1000 - n}.00" for n in range(50)]
    raw = zipped([("说明.csv", "本账户为英镑账户\n".encode()), ("交易明细.csv", ("\n".join(ledger) + "\n").encode())])
    sinks, install = [], import_progress.reporting

    def capture(sink):
        sinks.append(sink)
        return install(sink)

    monkeypatch.setattr(import_progress, "reporting", capture)
    passes = []
    from app import table_archive
    parse = table_archive._parse

    def counted(*args, **options):
        passes.append(1)
        return parse(*args, **options)

    monkeypatch.setattr(table_archive, "_parse", counted)
    cid = make_case("SYN progress re-read")
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("bundle.zip", raw)},
                           headers={"X-FundsTrace-Preview-Id": uuid.uuid4().hex})
    assert response.status_code == 200, response.text
    assert len(passes) == 2
    # 说明.csv has one physical line and 交易明细.csv has 51.
    assert [sink.total for sink in sinks] == [52]
