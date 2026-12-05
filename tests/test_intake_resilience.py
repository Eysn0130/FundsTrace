"""Intake resilience: one unreadable member never sinks a directory or ZIP batch.

Synthetic data only. Expected counts and totals come from the literal rows
written here, never from the reader under test.
"""
import io
import json
import struct
import zipfile
from decimal import Decimal

import openpyxl
import pytest

from app import import_preview_cache, table_archive
from test_folder_evidence import complete

HEADER = ["交易时间", "本方账号", "交易对手账卡号", "交易金额", "收付标志", "交易币种"]
APPLE_DOUBLE = b"\x00\x05\x16\x07\x00\x02\x00\x00" + b"Mac OS X        " + b"\x00" * 40
DS_STORE = b"\x00\x00\x00\x01Bud1" + b"\x00" * 64
THUMBS_DB = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64


def rows(prefix, amounts):
    return [[f"2026-01-0{n + 1} 10:00:00", f"{prefix}-OWN", f"{prefix}-PEER{n}", amount, "出", "CNY"]
            for n, amount in enumerate(amounts)]


def csv_bytes(prefix="A", amounts=("10.00", "20.00", "30.00")):
    lines = [",".join(HEADER), *(",".join(row) for row in rows(prefix, amounts))]
    return ("\n".join(lines) + "\n").encode()


def xlsx_bytes(prefix="B", amounts=("1.50", "2.50", "3.50")):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(HEADER)
    for row in rows(prefix, amounts):
        sheet.append(row)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def zipped(members):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as target:
        for name, content in members:
            target.writestr(name, content)
    return stream.getvalue()


def encrypted(raw):
    """Mark every local and central record encrypted; no decryption is attempted."""
    raw = bytearray(raw)
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        start = 0
        while (index := raw.find(signature, start)) >= 0:
            struct.pack_into("<H", raw, index + offset, raw[index + offset] | 1)
            start = index + 4
    return bytes(raw)


def directory(client, cid, members):
    return client.post(f"/api/v1/cases/{cid}/imports/directory/preview",
                       files=[("files", (name, content, "application/octet-stream")) for name, content in members])


def upload(client, cid, name, raw):
    return client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, raw)})


def failures(view):
    return {item["member_path"]: item["reason"] for item in view["table_summary"].get("member_failures", [])}


def committed_total(client, cid):
    flows = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations", "page_size": 200}).json()
    return flows["total"], sum((Decimal(item["amount"]) for item in flows["items"]), Decimal("0"))


# Neither BIFF, OOXML, HTML, XML nor delimited text: damaged workbook bytes.
GARBAGE_XLS = b"\x00\x01\x02synthetic damaged workbook bytes\xfe\xff\n" * 4


@pytest.mark.parametrize("bad_name, bad_bytes", [("b.xls", GARBAGE_XLS), ("c.csv", b""), ("d.xlsx", b"not a zip")],
                         ids=["damaged-xls", "empty-csv", "damaged-xlsx"])
def test_directory_imports_readable_members_and_lists_the_unreadable_one(client, make_case, bad_name, bad_bytes):
    cid = make_case("SYN directory with one bad member")
    response = directory(client, cid, [("folder/a.csv", csv_bytes()), (f"folder/{bad_name}", bad_bytes)])
    assert response.status_code == 200, response.text
    view = response.json()
    summary = view["table_summary"]
    assert summary["accepted"] == 3
    assert summary["currency_totals"] == {"CNY": "60.00"}
    assert list(failures(view)) == [f"folder/{bad_name}"]
    assert failures(view)[f"folder/{bad_name}"]
    assert view["automatic"] is True
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 3, job
    assert committed_total(client, cid) == (3, Decimal("60.00"))
    assert list(failures(job["result"])) == [f"folder/{bad_name}"]


def test_empty_member_names_the_empty_file(client, make_case):
    cid = make_case("SYN empty member")
    view = directory(client, cid, [("a.csv", csv_bytes()), ("c.csv", b"")]).json()
    assert failures(view) == {"c.csv": "空文件"}


def test_zip_reads_xlsx_member_like_a_directory(client, make_case):
    cid = make_case("SYN zip with xlsx")
    response = upload(client, cid, "batch.zip", zipped([("a.csv", csv_bytes()), ("b.xlsx", xlsx_bytes())]))
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["table_summary"]["accepted"] == 6
    assert view["table_summary"]["currency_totals"] == {"CNY": "67.50"}
    assert failures(view) == {}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 6, job
    assert committed_total(client, cid) == (6, Decimal("67.50"))


@pytest.mark.parametrize("extra", ["txt", "tsv"])
def test_zip_reads_text_members_like_a_directory(client, make_case, extra):
    cid = make_case("SYN zip with text member")
    text = csv_bytes("B", ("4.00",)).replace(b",", b"\t") if extra == "tsv" else csv_bytes("B", ("4.00",))
    response = upload(client, cid, "batch.zip", zipped([("a.csv", csv_bytes()), (f"b.{extra}", text)]))
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["table_summary"]["accepted"] == 4
    assert view["table_summary"]["currency_totals"] == {"CNY": "64.00"}


def test_csv_only_zip_keeps_its_profile_and_isolates_a_broken_member(client, make_case):
    cid = make_case("SYN csv zip with broken member")
    response = upload(client, cid, "batch.zip", zipped([("a.csv", csv_bytes()), ("c.csv", b"")]))
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["table_summary"]["profile"] == table_archive.PROFILE
    assert view["table_summary"]["accepted"] == 3
    assert failures(view) == {"c.csv": "空文件"}
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 3, job


@pytest.mark.parametrize("route", ["zip", "directory"])
def test_operating_system_metadata_is_never_read_as_a_table_nor_a_failure(client, make_case, route):
    cid = make_case("SYN metadata members")
    members = [("a.csv", csv_bytes()), ("__MACOSX/._a.csv", APPLE_DOUBLE), ("__MACOSX/notes.csv", b"\xff\xfe\x00junk"),
               ("._b.csv", APPLE_DOUBLE), (".DS_Store", DS_STORE), ("sub/Thumbs.db", THUMBS_DB)]
    response = upload(client, cid, "mac.zip", zipped(members)) if route == "zip" else directory(client, cid, members)
    assert response.status_code == 200, response.text
    view = response.json()
    summary = view["table_summary"]
    assert summary["accepted"] == 3 and summary["currency_totals"] == {"CNY": "60.00"}
    assert failures(view) == {}
    assert summary["unresolved"] == 0
    roles = {member["member_path"]: member["role"] for member in summary["members"]}
    assert roles == {"a.csv": "table", **{name: "attachment" for name, _ in members[1:]}}
    assert summary["non_business_attachments"] == 5
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 3, job
    package = client.get(f"/api/cases/{cid}/export")
    restored = client.post("/api/cases/import", files={"file": ("metadata.fundcase", package.content)})
    assert restored.status_code == 200, restored.text


def test_single_unreadable_xls_is_a_classified_file_failure(client, make_case):
    cid = make_case("SYN single damaged xls")
    response = upload(client, cid, "damaged.xls", GARBAGE_XLS)
    assert response.status_code == 400
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"


def test_encrypted_zip_is_refused_and_asks_for_the_password(client, database, make_case):
    cid = make_case("SYN encrypted zip")
    for members in ([("a.csv", csv_bytes())], [("a.csv", csv_bytes()), ("b.xlsx", xlsx_bytes())]):
        response = upload(client, cid, "locked.zip", encrypted(zipped(members)))
        assert response.status_code == 400
        assert "密码" in response.json()["error"]["message"]
        assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


@pytest.mark.parametrize("attack", ["traversal", "depth", "member_size", "nested_member_count"])
def test_archive_safety_limits_still_refuse_the_whole_upload(client, database, make_case, monkeypatch, attack):
    cid = make_case("SYN unsafe archive")
    good = ("a.csv", csv_bytes())
    if attack == "traversal":
        raw = zipped([good, ("../x.csv", csv_bytes("B"))])
    elif attack == "depth":
        raw = zipped([good, ("one.zip", zipped([("two.zip", zipped([("three.zip", zipped([("deep.csv", csv_bytes("B"))]))]))]))])
    elif attack == "member_size":
        monkeypatch.setattr(table_archive, "MAX_MEMBER_BYTES", 64)
        raw = zipped([good, ("b.xlsx", xlsx_bytes())])
    else:
        # Top-level members over the count are imported in batches; one nested
        # container over it cannot be split and still refuses the upload.
        monkeypatch.setattr(table_archive, "EVIDENCE_MAX_MEMBERS", 1)
        monkeypatch.setattr(table_archive, "MAX_MEMBERS", 1)
        raw = zipped([("inner.zip", zipped([good, ("b.xlsx", xlsx_bytes())]))])
    response = upload(client, cid, "unsafe.zip", raw)
    assert response.status_code == 400, response.text
    assert database.q_raw("select count(*) n from import_sessions where case_id=?", [cid])[0]["n"] == 0


def test_isolated_member_survives_case_package_round_trip(client, make_case):
    cid = make_case("SYN package with isolated member")
    view = directory(client, cid, [("a.csv", csv_bytes()), ("c.csv", b"")]).json()
    assert complete(client, cid, view)["stage"] == "done"
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("isolated.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert committed_total(client, restored.json()["case_id"]) == (3, Decimal("60.00"))


def test_session_without_member_isolation_keeps_its_frozen_interpretation(client, database, make_case):
    cid = make_case("SYN frozen directory session")
    view = directory(client, cid, [("a.csv", csv_bytes()), ("c.csv", b"")]).json()
    assert failures(view) == {"c.csv": "空文件"}
    # A session registered before member isolation carries no policy key; its
    # retained original must be read exactly as it was registered: then one
    # unreadable member still refused the whole operation.
    request = json.loads(database.q_raw("select request_json from import_sessions where import_id=?",
                                        [view["import_id"]])[0]["request_json"])
    assert request.pop("_member_isolation") == table_archive.MEMBER_ISOLATION_POLICY
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), view["import_id"]])
    import_preview_cache.discard(view["import_id"])
    job = complete(client, cid, view)
    assert job["stage"] == "error", job
    assert committed_total(client, cid) == (0, Decimal("0"))


# A synthetic fixed-width settlement line (no file suffix) of a kind not yet read.
FIXED_WIDTH = ("S22 99999991    99999992    000001 0115100100 9999990000000000000 000000001234 5999 08\r\n"
               "S30 99999991    99999992    000002 0115100200 9999990000000000000 000000000234 5999 08\r\n").encode("ascii")


SUFFIXLESS_OUT = (b"203201151001000099991,01,99999991,999999999999901,SYNUP0001,0115100100,20320115 10:01:00,+000000001234\r\n"
                  b"203201151002000099992,04,99999991,999999999999901,SYNUP0002,0115100200,20320115 10:02:00,-000000000234\r\n")


@pytest.mark.parametrize("name, raw, table", [
    ("INN32011588ZM_999999999999901", FIXED_WIDTH, False),
    ("README", b"Synthetic notes about this folder.\nNothing tabular here.\n", False),
    ("README.prose", None, False),
    (".localized", b"", None),
    ("99999991_999999999999901_out", SUFFIXLESS_OUT, True),
], ids=["fixed-width", "readme", "readme-with-commas", "localized-empty", "comma-delimited"])
@pytest.mark.parametrize("route", ["zip", "directory"])
def test_a_member_without_suffix_reads_as_the_same_file_alone(client, make_case, name, raw, table, route):
    # Review L-b, ft-u1b L1/L-c/L-d: with a table's structure (two or more lines,
    # the same number of fields on each) it is read as CSV, as alone; without
    # one it is kept as an original in a container and refused alone; an empty
    # one is an empty file in both.
    if raw is None:
        # Prose with commas: the lines split into different numbers of fields.
        name, raw = "README", b"Synthetic notes, written as prose.\nThis line has no comma\nAnd this, one more, with two.\n"
    cid = make_case("SYN suffixless member")
    members = [("a.csv", csv_bytes()), (name, raw)]
    response = upload(client, cid, "settlement.zip", zipped(members)) if route == "zip" else directory(client, cid, members)
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["table_summary"]["accepted"] == 3
    alone = upload(client, make_case("SYN suffixless alone"), name, raw)
    if table is None:
        assert failures(view) == {name: "空文件"}
        assert alone.status_code == 400 and alone.json()["error"]["message"] == "空文件"
    elif table:
        assert failures(view) == {} and alone.status_code == 200
        assert view["table_summary"]["unresolved"] == alone.json()["table_summary"]["unresolved"]
    else:
        assert failures(view) == {name: "未识别为表格，原件已保留"}
        assert view["table_summary"]["unresolved"] == 1  # the kept original only, no rows read from it
        assert alone.status_code == 400 and "不是可读取的表格" in alone.json()["error"]["message"]
        assert alone.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 3, job


def test_zip_whose_only_member_is_broken_is_a_file_failure_naming_it(client, make_case):
    # Review L1: nothing readable at all is a file failure, as for a standalone file.
    cid = make_case("SYN only broken member")
    response = upload(client, cid, "broken.zip", zipped([("c.csv", b"")]))
    assert response.status_code == 400, response.text
    assert response.headers["X-FundsTrace-Import-Failure-Kind"] == "file"
    assert "c.csv（空文件）" in response.json()["error"]["message"]


def _export(variant):
    lines = [",".join(HEADER), *(",".join(row) for row in rows("A", ("10.00", "20.00", "30.00")))]
    if variant == "title":
        lines = ["交易明细", *lines]
    elif variant == "account":
        lines = ["户名：合成甲,账号：A-OWN", *lines]
    else:
        lines = [line + "," for line in lines]
    return ("\n".join(lines) + "\n").encode()


@pytest.mark.parametrize("variant", ["title", "account", "trailing-comma"])
@pytest.mark.parametrize("name", ["export", "export.csv", "export.txt"])
@pytest.mark.parametrize("route", ["single", "directory", "zip"])
def test_a_bank_export_reads_alike_whatever_its_name_or_carrier(client, make_case, variant, name, route):
    # U1b M1: a title line, an account line or a trailing comma around a table
    # is left to the ordinary rules; the name and the carrier change nothing.
    raw, cid = _export(variant), make_case("SYN export alike")
    response = (upload(client, cid, name, raw) if route == "single"
                else directory(client, cid, [(name, raw)]) if route == "directory"
                else upload(client, cid, "export.zip", zipped([(name, raw)])))
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    assert view["table_summary"]["accepted"] == 3 and failures(view) == {}, view["table_summary"]["reason_counts"]
    assert view["table_summary"]["currency_totals"] == {"CNY": "60.00"}
