"""One registered posting across a physical export and an excerpt of its last row."""
import hashlib

import pytest

from app import import_originals, import_preview_cache, table_archive
from app.services import import_posting_overlap as overlap
from test_automatic_table_import import preview
from test_cross_source_support import cold_reopen
from test_folder_evidence import archive, complete
from test_intake_formats import needs_decoder, seven_zip
from test_rar_intake import FIXTURES
from test_reread_reading_members import table as unnumbered_export
from test_same_side_pending import _numbered
from test_source_ledger import add_source
from test_table_contract_lifecycle import source_records


FORMATS = ["zip", pytest.param("rar", marks=needs_decoder), pytest.param("7z", marks=needs_decoder)]


def _exports(tmp_path, kind):
    raw = (FIXTURES / "native-small.csv").read_bytes()
    lines = raw.splitlines()
    excerpt = b"\n".join([lines[0], lines[-1]]) + b"\n"
    if kind == "7z":
        whole = seven_zip(tmp_path, [("native-small.csv", raw)])
    else:
        whole = (FIXTURES / ("native-rar3.rar" if kind == "rar" else "native-small.zip")).read_bytes()
    return [(f"complete.{kind}", whole, raw, 5), ("part.zip", archive([("selection.csv", excerpt)]), excerpt, 2)]


def _check_posting(client, base, flow_id, sources):
    stats = client.get(base + "/stats").raise_for_status().json()
    assert stats["import_coverage"]["unresolved_records"] == 0
    assert [row["amount"] for row in stats["amount_totals"] if row["currency"] == "EUR"] == ["3.45"]
    assert [row["upper"] for row in stats["funds"]["totals"] if row["currency"] == "EUR"] == ["3.45"]
    for granularity in ("events", "observations"):
        page = client.get(base + "/flows", params={"granularity": granularity}).raise_for_status().json()
        assert [(f["id"], f["amount"]) for f in page["items"] if f["currency"] == "EUR"] == [(flow_id, "3.45")]
    rows = client.get(f"{base}/flows/{flow_id}/sources").raise_for_status().json()["items"]
    assert sorted((row["source_id"], row["member_row"], row["observation_flow_id"], row["source_available"])
                  for row in rows) == sorted((sid, number, flow_id, True) for sid, _, number in sources)


@pytest.mark.parametrize("kind", FORMATS)
@pytest.mark.parametrize("excerpt_first", [False, True])
@pytest.mark.parametrize("remove_first", [False, True])
def test_archive_excerpt_survives_either_withdrawal(
        client, database, make_case, tmp_path, kind, excerpt_first, remove_first):
    case = make_case()
    base = f"/api/v1/cases/{case}"
    exports = _exports(tmp_path, kind)
    if excerpt_first:
        exports.reverse()
    sources = []
    for name, payload, leaf, number in exports:
        view, job = add_source(client, case, payload, name, timeout=90)
        result = job["result"]
        sid = result["source_id"]
        assert sid == view["import_id"]
        assert (result["ok"], result["rows_dup"]) == ((3 if number == 5 else 1) - len(sources), len(sources))
        sources.append((sid, result["batch_id"], number))
        for summary in (view["table_summary"], result["table_summary"]):
            assert summary["currency_totals"]["EUR"] == "3.45"
            assert summary["unresolved"] == 0
            assert summary["accepted"] == (3 if number == 5 else 1)
            assert [member["sha256"] for member in summary["members"]] == [hashlib.sha256(leaf).hexdigest()]
        assert client.get(f"{base}/sources/{sid}/file").raise_for_status().content == payload
    cold_reopen(database)
    records = [next(r for r in source_records(client, case, sid) if r["source_row"] == number)
               for sid, _, number in sources]
    assert [(r["disposition"], r["reason_code"]) for r in records] == [
        ("imported", "transaction_valid"), ("duplicate", "transaction_valid")]
    flow_id = records[0]["flow_id"]
    assert flow_id and records[1]["flow_id"] == flow_id
    assert {(r["source_id"], r["member_path"]) for r in database.q_raw(
        "select source_id,member_path from source_number_members where case_id=?", [case])
    } == {(source[0], record["member_path"]) for source, record in zip(sources, records)}
    for (sid, _, number), record in zip(sources, records):
        report = client.get(f"{base}/imports/{sid}/review", params={"member_path": record["member_path"]}).raise_for_status().json()
        assert report["original_error"] is None
        [row] = [item for item in report["items"] if item["source_row"] == number]
        cells = {cell["column"]: cell["value"] for cell in row["original"]}
        assert (cells[4], cells[13], cells[21], cells[24]) == ("3.45", "EUR", "SYN-EUR", "SYN-VOUCHER-3")
    _check_posting(client, base, flow_id, sources)
    for index in (0 if remove_first else -1, 0):
        sid, batch, _ = sources.pop(index)
        client.delete(f"{base}/sources/{sid}/operation", params={"expected_batch_id": batch}).raise_for_status()
        cold_reopen(database)
        if sources:
            _check_posting(client, base, flow_id, sources)
    assert client.get(base + "/stats").raise_for_status().json()["flows"] == 0
    assert client.get(base + "/flows").raise_for_status().json()["items"] == []


@needs_decoder
@pytest.mark.parametrize("missing", [False, True])
@pytest.mark.parametrize("excerpt_kind", ["zip", "csv"])
def test_equal_payments_require_all_competing_number_cells(
        client, database, make_case, tmp_path, monkeypatch, missing, excerpt_kind):
    # Same accounts, amount and second. A and B differ only at C6. A copy of A
    # can pick that payment only after B's independent number has been checked.
    case = make_case()
    base = f"/api/v1/cases/{case}"
    a, b, excerpt = (_numbered([n]) for n in ("SYN-P1", "SYN-P2", "SYN_P1"))
    payload = seven_zip(tmp_path, [("one/a.csv", a), ("two/b.csv", b)])
    first, job = add_source(client, case, payload, "two.7z")
    sid = first["import_id"]
    assert (job["result"]["ok"], job["result"]["rows_dup"]) == (2, 0)
    assert database.q_raw("""select member_path,source_row,column_index,literal from source_number_cells
        where case_id=? and source_id=? order by member_path""", [case, sid]) == [
        {"member_path": path, "source_row": 2, "column_index": 6, "literal": value}
        for path, value in (("one/a.csv", "SYN-P1"), ("two/b.csv", "SYN-P2"))]
    ids = {r["member_path"]: r["flow_id"] for r in source_records(client, case, sid)}
    assert len(set(ids.values())) == 2
    # A retained older source may have no saved cells. Exercise the real
    # member reread, including a missing competing sheet, after reopening.
    for name in ("source_number_cells", "source_number_members", "source_number_unnamed"):
        database.x(f"delete from {name} where case_id=? and source_id=?", [case, sid])
    cold_reopen(database)
    if missing:
        read = overlap._decode_table
        monkeypatch.setattr(overlap, "_decode_table", lambda raw, *args: [] if raw == b else read(raw, *args))
    payload = archive([("copy.csv", excerpt)]) if excerpt_kind == "zip" else excerpt
    view, done = add_source(client, case, payload, "copy." + excerpt_kind)
    [record] = source_records(client, case, view["import_id"])
    for summary in (view["table_summary"], done["result"]["table_summary"]):
        assert summary["reason_counts"] == ({"registered_original_unreadable": 1} if missing else {"transaction_valid": 1})
    assert (record["disposition"], record["flow_id"]) == (
        ("unresolved", None) if missing else ("duplicate", ids["one/a.csv"]))
    assert client.get(base + "/stats").raise_for_status().json()["amount_totals"] == [{"currency": "CNY", "amount": "200.00"}]
    for path, fid in ids.items():
        rows = client.get(f"{base}/flows/{fid}/sources").raise_for_status().json()["items"]
        expected = {sid, view["import_id"]} if not missing and path == "one/a.csv" else {sid}
        assert {row["source_id"] for row in rows} == expected


@pytest.mark.parametrize("kind", FORMATS)
@pytest.mark.parametrize("fault", ["decode", "short", "limit"])
def test_incomplete_number_capture_rolls_back(
        client, database, make_case, tmp_path, monkeypatch, kind, fault):
    case = make_case()
    (name, payload, raw, _), _ = _exports(tmp_path, kind)
    view = preview(client, case, payload, name)
    reader = overlap._decode_table

    def incomplete(data, *args):
        assert data == raw
        if fault == "decode":
            raise ValueError("synthetic member decode failure")
        sheets = reader(data, *args)
        sheets[0]["rows"].pop()
        return sheets

    with monkeypatch.context() as patch:
        if fault == "limit":
            # Keep the intake parser's budget. The second, bounded read of
            # the accepted leaf must still enforce its own member limit.
            open_reader = import_originals.member_reader

            def bounded(*args):
                patch.setattr(table_archive, "MAX_MEMBER_BYTES", len(raw) - 1)
                return open_reader(*args)

            patch.setattr(import_originals, "member_reader", bounded)
        else:
            patch.setattr(overlap, "_decode_table", incomplete)
        job = complete(client, case, view)
    assert job["stage"] == "error" and job["error_code"] == "import_integrity_failed"
    cold_reopen(database)
    for table in ("flows", "flow_sources", "import_sources", "source_number_members", "source_number_cells"):
        assert not database.q_raw(f"select 1 from {table} where case_id=?", [case])
    import_preview_cache.discard(view["import_id"])
    retry = complete(client, case, view)
    assert retry["stage"] == "done"
    assert (retry["result"]["ok"], retry["result"]["rows_dup"]) == (3, 0)


@needs_decoder
def test_numberless_header_cannot_mark_a_failed_collision_read_complete(
        client, database, make_case, tmp_path, monkeypatch):
    case = make_case()
    first = archive([("first.csv", unnumbered_export(1, "plain", False))])
    add_source(client, case, first, "first.zip")
    raw = unnumbered_export(3, "plain", False)
    payload = seven_zip(tmp_path, [("second.csv", raw)])
    view = preview(client, case, payload, "second.7z")
    read = overlap._decode_table

    def broken(data, *args):
        if data == raw:
            raise OSError("synthetic unreadable member")
        return read(data, *args)

    monkeypatch.setattr(overlap, "_decode_table", broken)
    job = complete(client, case, view)
    assert (job["stage"], job["error_code"]) == ("error", "import_integrity_failed")
    assert not database.q_raw("select 1 from source_number_members where case_id=? and source_id=?",
                              [case, view["import_id"]])
    stats = client.get(f"/api/v1/cases/{case}/stats").raise_for_status().json()
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "10.00"}]
