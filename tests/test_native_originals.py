"""Sparse evidence still reads the frozen delimiter, all validation and exact original positions."""
import csv
from io import BytesIO, StringIO
from random import Random

import pytest

from app import account_identity, db, import_originals as readers, native, table_import
from app.services import imports
from app.services.decisions import evidence_pair, unread_postings
from test_folder_evidence import accepted
from test_mirror_second_review import A, B, book, row

pytestmark = pytest.mark.skipif(native.core is None, reason="build the Rust original reader")


def _pick(text, wanted, delimiter, size, *, limit=2048, field=512, width=0):
    reader = native.core.OriginalCsv(sorted(wanted), delimiter, limit, field, width)
    saved = []
    for start in range(0, len(text) + size, size):
        block = text[start:start + size]
        result = reader.feed(block, not block)
        if result is None:
            return None
        complete, selected = result
        for n, value in selected:
            [fields] = csv.reader([value], delimiter=delimiter, strict=True)
            saved.append((n, fields))
        if complete:
            with pytest.raises(ValueError):
                reader.feed("", True)
            return saved
    raise AssertionError("did not close registered selection")


@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
def test_every_character_boundary_keeps_order_quotes_blank_rows_and_non_ascii(delimiter):
    rng = Random(417)
    values = ["黄", "", "田\n字", "\r", "🙂", "x\r\ny", 'a"b', '""', '1,23', delimiter, "１２３", "0", " \u2028 ", "\x00"]
    rows = [[rng.choice(values) for _ in range(rng.randrange(0, 12))] for _ in range(217)]
    target = StringIO(newline="")
    csv.writer(target, delimiter=delimiter, lineterminator="\r\n").writerows(rows)
    target.write('end' + delimiter + '"final"')
    rows.append(["end", "final"])
    wanted = {1, 2, 3, 4, *range(8, 218, 7), len(rows), len(rows) + 2}
    expected = [(i, cells) for i, cells in enumerate(rows, 1) if i in wanted]
    for size in (1, 2, 3, 17, 149, 2048, 16384):
        assert _pick(target.getvalue(), wanted, delimiter, size) == expected


def test_declines_ambiguous_quotation_incomplete_or_oversized_preceding_records():
    for text in ['a,"abc"broken\n1,2', 'a,he"llo\n1,2', 'a,"unfinished\n1,2']:
        assert _pick(text, {2}, ",", 1) is None
    assert _pick("12\r\n34", {1}, ",", 3, limit=3) is None
    assert _pick("12\r\n34", {1}, ",", 3, limit=4) == [(1, ["12"])]
    assert _pick("a,b,c\r\n1,2", {2}, ",", 4, width=2) is None
    assert _pick('"""a""",b\n1,2', {2}, ",", 2, field=2) is None
    assert _pick('"""a""",b\n1,2', {2}, ",", 2, field=3) == [(2, ["1", "2"])]
    assert _pick('v\rx\r\ry', {1, 2, 3, 4}, ",", 1) == [(1, ["v"]), (2, ["x"]), (3, []), (4, ["y"])]


@pytest.mark.parametrize("encoding", ["utf-8-sig", "gb18030", "utf-16"])
def test_logical_positions_and_first_invalid_record_match_the_full_reader(encoding, monkeypatch):
    profile = next(iter(table_import.PHYSICAL_CSV_SOURCE_PROFILES))
    document = {"csv_delimiter": ","}
    monkeypatch.setattr(readers, "_CSV_BLOCK", 19)
    lines = ["列一,列二", *[f'{i},"甲\r\n乙 {i}"' for i in range(2100)], '尾行,"单元格"']
    requested = {1, 1024, 2027, 2102}
    def parsed(data):
        return readers._csv_rows(BytesIO(data.encode(encoding)), encoding, document, requested, profile)
    raw = "\r\n".join(lines)
    with monkeypatch.context() as reference:
        reference.setattr(native, "core", None)
        expected = parsed(raw)
    assert parsed(raw) == expected and expected[1024] == ["1022", "甲\r\n乙 1022"]
    lines[1012] = '"open"x,1'
    for engine in (None, native.core):
        with monkeypatch.context() as use:
            use.setattr(native, "core", engine)
            with pytest.raises(csv.Error):
                parsed("\r\n".join(lines))


def test_one_verified_archive_per_read_and_fresh_original_on_the_next_question(client, make_case, monkeypatch):
    cid = make_case("SYN original group")
    documents = [book("a.csv", [row("01:02:03", A, B, "借", 92, 103, "SYN-A-00005")]),
                 book("b.csv", [row("01:02:04", B, A, "贷", 92, 212, "SYN-B-00007")])]
    view, _ = accepted(client, cid, documents, zipped=True, scope_bank=None)
    assert account_identity.wait_idle(60)
    keys = [r["id"] for r in db.q_raw("select id from flows where case_id=? order by id", [cid])]
    group = evidence_pair.load(cid, keys, neighbours=False)
    assert len(group.records) == 2
    streams, original = [], imports.get_source_file
    def read(case, source):
        value = original(case, source)
        streams.append(value[0])
        return value
    monkeypatch.setattr(imports, "get_source_file", read)
    found = evidence_pair.originals(cid, group.records)
    assert found and set(found) == set(keys)
    assert len(streams) == 1 and streams[0].closed
    assert {entry["member_path"] for entry, _, _ in found.values()} == {"a.csv", "b.csv"}
    assert {raw[9][2] for _, _, raw in found.values()} == {"SYN-A-00005", "SYN-B-00007"}
    assert evidence_pair.originals(cid, group.records) == found
    assert len(streams) == 2 and streams[1].closed
    target = imports._path(view["import_id"], ".zip")
    source = target.read_bytes()
    target.write_bytes(source[:3] + bytes([source[3] ^ 1]) + source[4:])
    assert evidence_pair.originals(cid, group.records) is None


def test_unread_originals_on_two_members_share_only_a_verified_source(client, make_case, monkeypatch):
    cid = make_case("SYN unread group")
    documents = []
    for own, peer, label in [(A, B, "a"), (B, A, "b")]:
        missing = row("01:02:03", own, peer, "借", 4, 100, f"SYN-{label}-001")
        missing[0] = "invalid"
        documents.append(book(label + ".csv", [row("01:02:04", own, peer, "借", 5, 95, f"SYN-{label}-002"), missing]))
    view, _ = accepted(client, cid, documents, zipped=True, scope_bank=None)
    assert account_identity.wait_idle(60)
    actual, calls = imports._source, []
    def verify(session, *, snapshot=False):
        calls.append(snapshot)
        return actual(session, snapshot=snapshot)
    monkeypatch.setattr(imports, "_source", verify)
    found = unread_postings.readings(cid)
    assert len(found) == 2 and calls == [True]
    assert unread_postings.readings(cid) == found and calls == [True, False]
    target = imports._path(view["import_id"], ".zip")
    source = target.read_bytes()
    target.write_bytes(source[:-1] + bytes([source[-1] ^ 1]))
    with pytest.raises(unread_postings.Unread):
        unread_postings.readings(cid)
