"""An old duplicate needs a complete correspondence to the original posting."""
import pytest

from app.services import import_posting_overlap as overlap, imports
import test_cross_source_support as carriers
from test_cross_source_support import CNY_USD, base_rows, cold_reopen, csv_carrier, funds, register, withdraw
from test_folder_evidence import archive
from test_posting_citation_scope import _links, _row


@pytest.fixture
def previous_reader(monkeypatch):
    """Write the actual v12 links and receipts before reopening with today's rules."""
    def load(client, cid, *files):
        read = overlap.held_rows
        with monkeypatch.context() as previous:
            previous.setattr(overlap, "POSTING_IDENTITY_VERSION", 12)
            previous.setattr(overlap, "POSTING_IDENTITY_READING", "posting-identity-v12+unmapped-source-reference-v5")
            previous.setattr(overlap, "held_rows", lambda *a, **kw: read(*a, legacy_citations=True, **kw))
            return [register(client, cid, file) for file in files]
    return load


def _file(name, rows, kind="zip"):
    data = csv_carrier(rows)[1]
    if kind == "csv":
        return name + ".csv", data
    return name + ".zip", archive([(name + ".csv", data)])


def _check(client, cid, first, number, *support):
    fid = first["rows"][number]["flow_id"]
    assert _links(client, cid, fid) == sorted((s["source_id"], number, fid) for s in (first, *support))


@pytest.mark.parametrize("kind,variant", [
    ("csv", "cited"), ("zip", "cited"), ("csv", "partial"), ("zip", "clean"), ("zip", "swapped"),
])
def test_legacy_group_requires_all_rows_on_both_sides(
        client, database, make_case, previous_reader, kind, variant):
    cid = make_case()
    rows = base_rows()
    rows[0]["交易流水号"] = rows[1]["交易流水号"]
    if variant == "cited":
        rows[3]["备注"] = "第2行流水号仅用于查询上一笔"
    offset = int(variant == "partial")
    full, part = previous_reader(client, cid, _file("all", rows, kind), _file("part", rows[offset:2], kind))
    for n in range(2 + offset, 4):
        assert part["rows"][n - offset]["flow_id"] == full["rows"][n]["flow_id"]
    sid = part["source_id"]
    if variant == "swapped":
        # Same group, same count, different physical postings. Leave both journals intact.
        a, b = (full["rows"][n]["flow_id"] for n in (2, 3))
        database.x("""update flow_sources set flow_id=case when flow_id=? then ? else ? end
                      where case_id=? and source_id=?""", [a, b, a, cid, sid])
    url = f"/api/v1/cases/{cid}/imports/{sid}"
    receipt = client.get(url).raise_for_status().json()["result"]
    for _ in range(2):
        cold_reopen(database)
        assert funds(client, cid) == (4, CNY_USD)
        for n in (2, 3):
            if variant == "clean":
                _check(client, cid, full, n, part)
            else:
                _check(client, cid, full, n)
                if n >= 2 + offset:
                    assert _row(client, cid, part, n - offset) == ("unresolved", "conflicting_field", None)
        assert client.get(url).raise_for_status().json()["result"] == receipt
    assert withdraw(client, cid, part) == 200
    cold_reopen(database)
    assert funds(client, cid) == (4, CNY_USD)
    for n in (2, 3):
        _check(client, cid, full, n)


@pytest.mark.parametrize("copy_original", [False, True])
def test_legacy_copy_depends_on_the_row_it_replays(client, database, make_case, previous_reader, copy_original):
    cid = make_case()
    rows = base_rows()
    rows[2]["备注"] = "PUBLIC-3仅用于查询前笔，不是本笔流水号"
    full, part = _file("all", rows), _file("part", rows[:2])
    original, excerpt, copy = previous_reader(client, cid, full, part, ("copy.zip", (full if copy_original else part)[1]))
    _check(client, cid, original, 3, excerpt, copy)
    cold_reopen(database)
    _check(client, cid, original, 2, excerpt, copy)
    _check(client, cid, original, 3, *([copy] if copy_original else []))
    assert _row(client, cid, excerpt, 3) == ("unresolved", "conflicting_field", None)
    if not copy_original:
        assert _row(client, cid, copy, 3) == ("unresolved", "conflicting_field", None)
    assert withdraw(client, cid, copy) == 200
    cold_reopen(database)
    _check(client, cid, original, 3)
    _check(client, cid, original, 2, excerpt)
    assert funds(client, cid) == (4, CNY_USD)


@pytest.mark.parametrize("kind,reverse", [("csv", False), ("zip", True)])
def test_no_support_note_on_narrow_table_does_not_waive_citations(
        client, database, make_case, previous_reader, monkeypatch, kind, reverse):
    cid = make_case()
    monkeypatch.setattr(carriers, "CSV_HEADERS", [h for h in carriers.CSV_HEADERS if h != "交易摘要"])
    rows = base_rows()
    rows[2]["备注"] = "PUBLIC-3仅用于查询前笔，不是本笔流水号"
    files = [_file("all", rows, kind), _file("part", rows[:2], kind)]
    first, later = previous_reader(client, cid, *(files[::-1] if reverse else files))
    _check(client, cid, first, 3, later)
    cold_reopen(database)
    _check(client, cid, first, 2, later)
    _check(client, cid, first, 3)
    assert _row(client, cid, later, 3) == ("unresolved", "conflicting_field", None)
    assert funds(client, cid) == (4, CNY_USD)


def test_missing_legacy_csv_cannot_authorize_the_excerpt(client, database, make_case, previous_reader, tmp_path):
    cid = make_case()
    rows = base_rows()
    rows[2]["备注"] = "PUBLIC-3仅用于查询前笔，不是本笔流水号"
    full, part = previous_reader(client, cid, _file("all", rows, "csv"), _file("part", rows[:2], "csv"))
    path = imports._path(full["source_id"], ".csv")
    moved = path.rename(tmp_path / "moved.csv")
    try:
        for _ in range(2):
            cold_reopen(database)
            for n in (2, 3):
                _check(client, cid, full, n)
                assert _row(client, cid, part, n) == ("unresolved", "registered_original_unreadable", None)
            assert funds(client, cid) == (4, CNY_USD)
    finally:
        moved.rename(path)
    cold_reopen(database)
    # Restoration alone never reinstates either link. Only a replacement can do so.
    for n in (2, 3):
        _check(client, cid, full, n)
    assert _row(client, cid, part, 3) == ("unresolved", "conflicting_field", None)
    assert funds(client, cid) == (4, CNY_USD)


def test_legacy_duplicate_accepts_the_registered_offset_time_separator(
        client, database, make_case, previous_reader):
    cid = make_case()
    rows = base_rows()
    for row in rows:
        row["交易时间"] += "+08:00"
    original = _file("all", rows, "csv")
    rows[1]["交易时间"] = rows[1]["交易时间"].replace(" ", "T")
    full, part = previous_reader(client, cid, original, _file("part", rows[:2], "csv"))
    _check(client, cid, full, 3, part)
    cold_reopen(database)
    _check(client, cid, full, 3, part)
    assert funds(client, cid) == (4, CNY_USD)
