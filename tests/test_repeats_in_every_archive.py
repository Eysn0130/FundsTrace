"""The same rows count the same whatever file they arrive in: a table, a workbook, a ZIP, a RAR or a 7z.

The repeat check knew tables and ZIPs only. Every row of a RAR or a 7z was counted without it, silently: a table that
prints each of its rows twice, balance and number included, counted twice. The expected counts are those of the literal
rows below. The archives are read by the program's own path; only the decoder is replaced, because the vendored 7-Zip
targets macOS and Windows (the last test uses it where it is there).
"""
import io
import json
import zipfile
from contextlib import contextmanager
from decimal import Decimal

import openpyxl
import pytest

from app import feedback_import, import_originals, rar_archive
from app.services import import_posting_overlap, imports, upgrade_reread
from test_folder_evidence import archive, complete, table, transaction
from test_intake_formats import needs_decoder, seven_zip
from test_intake_resilience import upload

A, B = "6222000000000018", "6222000000000034"
MAGIC = {".zip": b"", ".rar": b"Rar!\x1a\x07\x00", ".7z": rar_archive.SEVEN_ZIP_MAGIC}
CARRIERS = [".csv", ".xlsx", ".zip", ".rar", ".7z"]


class Unpacked:
    """A stored archive behind another format's signature, read as that format's reader is."""

    def __init__(self, source, decoded_limit=None):
        self.archive = zipfile.ZipFile(source)
        self.infolist, self.read = self.archive.infolist, self.archive.read

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.archive.close()

    def _decode_all(self):
        assert self.archive.testzip() is None

    @contextmanager
    def open(self, member):
        with self.archive.open(member) as stream:
            yield stream


@pytest.fixture
def decoders(monkeypatch):
    monkeypatch.setattr(rar_archive, "_RarArchive", Unpacked)
    monkeypatch.setattr(rar_archive, "_SevenZipArchive", Unpacked)


def rows(first=1, last=6, **changed):
    """One account pays 1, 2, 3 … yuan, each payment with its own number and the balance after it."""
    return [transaction(**{
        "交易账号": A, "交易卡号": A, "交易时间": f"2026-01-{n:02d} 10:00:07", "交易金额": f"{n}.00", "收付标志": "出",
        "交易余额": f"{1000 - n * (n + 1) // 2}.00", "交易对手账卡号": B, "对手户名": "合成乙",
        "交易流水号": f"2026010100000000000{n:06d}", **changed}) for n in range(first, last + 1)]


def packed(suffix, *members):
    return MAGIC[suffix] + archive(members)


def carried(suffix, found, name="流水"):
    if suffix == ".csv":
        return table("transaction", found)
    if suffix == ".xlsx":
        book = openpyxl.Workbook()
        book.active.append(list(feedback_import.SCHEMAS["transaction"]))
        for row in found:
            book.active.append([row.get(column, "") for column in feedback_import.SCHEMAS["transaction"]])
        book.save(output := io.BytesIO())
        return output.getvalue()
    return packed(suffix, (f"{name}.csv", table("transaction", found)))


def bring(client, cid, suffix, raw, name="流水"):
    response = upload(client, cid, name + suffix, raw)
    assert response.status_code == 200, response.text
    job = complete(client, cid, response.json())
    assert job["stage"] == "done", job
    return job["result"]


def outcome(client, database, cid):
    """What counts, what waits for an answer, and what became of the rows."""
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    records = database.q_raw("""select disposition, coalesce(reason_code,'') reason, count(*) n from import_records
        where case_id=? and disposition<>'header' group by all order by all""", [cid])
    return ({"flows": stats["flows"], "total": Decimal(stats["amount_total"] or 0), "questions": len(stats["undecided_groups"])},
            [(row["disposition"], row["reason"], row["n"]) for row in records if row["reason"] != "header"])


def each_twice(found):
    return [row for row in found for _ in range(2)]


# Six payments, 21 yuan. Without a balance nothing proves two prints of one row to be one posting.
SHAPES = {
    "each_row_twice": (lambda: each_twice(rows()), {"flows": 6, "total": Decimal(21), "questions": 0}),
    "whole_table_twice": (lambda: rows() + rows(), {"flows": 6, "total": Decimal(21), "questions": 0}),
    "each_row_once": (rows, {"flows": 6, "total": Decimal(21), "questions": 0}),
    "twice_without_a_balance_or_number": (lambda: each_twice(rows(交易余额="", 交易流水号="")), None),
}


@pytest.mark.parametrize("shape", SHAPES)
def test_a_table_counts_the_same_in_every_carrier(client, database, make_case, decoders, shape):
    make, expected = SHAPES[shape]
    found = {}
    for suffix in CARRIERS:
        cid = make_case(f"SYN {shape} {suffix}")
        bring(client, cid, suffix, carried(suffix, make()))
        found[suffix] = outcome(client, database, cid)
    counts = [counted for counted, _ in found.values()]
    assert counts == [expected or counts[0]] * len(CARRIERS), found
    assert found[".rar"] == found[".zip"] == found[".7z"], found


@pytest.mark.parametrize("first", CARRIERS)
def test_a_second_export_in_another_carrier_adds_only_its_own_rows(client, database, make_case, decoders, first):
    """Payments 1 to 6 and an export of 3 to 8 are eight payments, 36 yuan, in every pair of carriers and either order."""
    for second in CARRIERS:
        for earlier, later in ((rows(1, 6), rows(3, 8)), (rows(3, 8), rows(1, 6))):
            cid = make_case(f"SYN {first} then {second} from {earlier[0]['交易流水号'][-1]}")
            bring(client, cid, first, carried(first, earlier))
            bring(client, cid, second, carried(second, later, "另一份"), "另一份")
            counted, _ = outcome(client, database, cid)
            assert counted == {"flows": 8, "total": Decimal(36), "questions": 0}, (first, second)


@pytest.mark.parametrize("suffix", MAGIC)
def test_two_members_and_nested_archives_meet_as_files_do(client, database, make_case, decoders, suffix):
    for inner in MAGIC:
        cid = make_case(f"SYN {inner} in {suffix}")
        nested = packed(inner, ("里.csv", table("transaction", each_twice(rows(3, 8)))))
        bring(client, cid, suffix, packed(suffix, ("外.csv", table("transaction", each_twice(rows(1, 6)))), ("内" + inner, nested)))
        assert outcome(client, database, cid)[0] == {"flows": 8, "total": Decimal(36), "questions": 0}, inner
        bring(client, cid, ".csv", carried(".csv", rows(5, 10)), "后来")
        assert outcome(client, database, cid)[0] == {"flows": 10, "total": Decimal(55), "questions": 0}, inner


@pytest.mark.parametrize("suffix", [".rar", ".7z"])
def test_a_case_that_counted_an_archive_twice_is_read_again(client, database, make_case, decoders, monkeypatch, suffix):
    cid = make_case("SYN counted twice before")
    with monkeypatch.context() as before:
        before.setattr(import_posting_overlap, "held_rows", lambda *_, **__: set())
        before.setattr(upgrade_reread, "REREAD_GENERATION", 74)
        bring(client, cid, suffix, carried(suffix, each_twice(rows())))
        assert outcome(client, database, cid)[0]["flows"] == 12
    upgrade_reread.run_pending()
    assert outcome(client, database, cid)[0] == {"flows": 6, "total": Decimal(21), "questions": 0}


def test_every_imported_format_is_compared_for_repeats():
    """A format added to the imports needs its reader in the repeat check too."""
    assert imports._extensions <= import_posting_overlap.SUFFIXES
    assert rar_archive.ARCHIVE_SUFFIXES <= imports._extensions


@pytest.mark.parametrize("suffix", [".csv", ".7z"])
def test_a_format_the_check_cannot_read_waits_and_says_so(client, database, make_case, decoders, monkeypatch, suffix):
    monkeypatch.setattr(import_posting_overlap, "SUFFIXES", import_posting_overlap.SUFFIXES - {suffix})
    cid = make_case("SYN unchecked format")
    response = upload(client, cid, "流水" + suffix, carried(suffix, rows()))
    assert response.status_code == 200, response.text
    summary = response.json()["table_summary"]
    assert summary["accepted"] == 0
    assert "repeat_check_unavailable" in json.dumps(summary), summary


def test_an_archive_is_opened_once_for_all_its_members(decoders, monkeypatch):
    opened = []
    real = rar_archive.open_archive
    monkeypatch.setattr(rar_archive, "open_archive", lambda source, **kwargs: opened.append(1) or real(source, **kwargs))
    raw = packed(".7z", ("一.csv", b"1"), ("内.rar", packed(".rar", ("二.csv", b"2"), ("三.csv", b"3"))))
    with import_originals.ArchiveMembers(io.BytesIO(raw)) as members:
        for path, content in (("一.csv", b"1"), ("内.rar/二.csv", b"2"), ("内.rar/三.csv", b"3"), ("一.csv", b"1")):
            with members.open(path) as payload:
                assert payload.read() == content
        assert len(opened) == 2
        for path in ("四.csv", "一.csv/二.csv", "内.rar/四.csv"):
            with pytest.raises(ValueError):
                members.open(path)


@needs_decoder
def test_a_real_seven_zip_counts_a_repeated_table_once(client, database, make_case, tmp_path):
    cid = make_case("SYN real 7z")
    bring(client, cid, ".7z", seven_zip(tmp_path, [("流水.csv", table("transaction", each_twice(rows())))]))
    assert outcome(client, database, cid)[0] == {"flows": 6, "total": Decimal(21), "questions": 0}
