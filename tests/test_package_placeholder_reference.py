"""A placeholder transaction number in a cancellation-checked archive survives a case package."""
from fastapi import HTTPException
import pytest

from app import case_packages
from test_automatic_table_import import preview
from test_feedback_import_api import complete
from test_table_cancellations import round_trip, source, transaction


def test_placeholder_transaction_number_round_trips_through_a_case_package(client, database, make_case):
    cid = make_case("Synthetic placeholder reference")
    # The pair marks its member; the later row states "-" as its transaction number.
    rows = [*round_trip(), transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "5.00",
                                          "交易余额": "95.00", "交易流水号": "-"})]
    view = preview(client, cid, source(rows)[1], "synthetic.zip")
    assert complete(client, cid, view)["stage"] == "done"
    notes = database.q_raw("""select json_extract_string(details_json,'$.trade_no_basis') basis,
            json_extract_string(details_json,'$.cancellation_reference_sha256') reference
        from import_records where case_id=? and disposition='imported' order by record_no""", [cid])
    # Generation 22 reads a placeholder as no reference at all.
    assert notes[-1]["basis"] == "none" and notes[-1]["reference"] == ""
    package, _ = case_packages.export_package(cid)
    restored = case_packages.import_package(package)["case_id"]
    count = "select count(*) n from effective_flows where case_id=?"
    assert database.q_raw(count, [restored]) == database.q_raw(count, [cid]) == [{"n": 2}]


def test_an_earlier_export_with_the_placeholder_digest_still_restores(client, database, make_case, tmp_path):
    """A source frozen under the earlier reading kept the digest of "-" (generation 21 and before)."""
    from app import table_cancellations
    from test_feedback_package import _archive, _members, _mutate

    cid = make_case("Synthetic earlier placeholder digest")
    rows = [*round_trip(), transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "5.00",
                                          "交易余额": "95.00", "交易流水号": "-"})]
    view = preview(client, cid, source(rows)[1], "synthetic.zip")
    assert complete(client, cid, view)["stage"] == "done"
    package, _ = case_packages.export_package(cid)
    members = _members(package)
    earlier = table_cancellations.hash_value("-")
    _mutate(members, "import_records", f"""update entries set details_json=json_merge_patch(details_json,
        '{{"cancellation_reference_sha256":"{earlier}"}}') where record_no=4""", tmp_path)
    restored = case_packages.import_package(_archive(members))["case_id"]
    count = "select count(*) n from effective_flows where case_id=?"
    assert database.q_raw(count, [restored]) == [{"n": 2}]


def _two_sources(client, make_case):
    cid = make_case("Synthetic windowed journals")
    for minute, account in ((0, "SYN-OWN"), (5, "SYN-OWN-2")):
        rows = [transaction(**{"交易账号": account, "交易时间": f"2026-01-01 10:{minute + step:02d}:00",
                               "交易金额": f"{step + 1}.00", "交易余额": f"{100 - step}.00",
                               "交易流水号": f"SYN-{account}-{step}"}) for step in range(5)]
        view = preview(client, cid, source(rows, path=f"{account}.csv")[1], f"{account}.zip")
        assert complete(client, cid, view)["stage"] == "done"
    return cid


def test_records_checked_across_many_windows_restore_every_row(client, database, make_case, monkeypatch):
    monkeypatch.setattr(case_packages, "ORDER_WINDOW", 2)
    cid = _two_sources(client, make_case)
    assert database.q_raw("select count(distinct source_id) n from import_records where case_id=?", [cid]) == [{"n": 2}]
    package, _ = case_packages.export_package(cid)
    restored = case_packages.import_package(package)["case_id"]
    journal = "select record_no,record_key,disposition from import_records where case_id=? order by all"
    assert database.q_raw(journal, [restored]) == database.q_raw(journal, [cid])


@pytest.mark.parametrize("change", ["missing", "repeated"])
def test_window_boundary_gap_or_repeat_is_rejected(client, database, make_case, monkeypatch, tmp_path, change):
    from test_feedback_package import _archive, _members, _mutate

    monkeypatch.setattr(case_packages, "ORDER_WINDOW", 2)
    cid = _two_sources(client, make_case)
    package, _ = case_packages.export_package(cid)
    members = _members(package)
    # Record 3 opens the second window of a source.
    _mutate(members, "import_records", {
        "missing": "delete from entries where record_no=3 and source_id=(select min(source_id) from entries)",
        "repeated": "insert into entries select * from entries where record_no=3 and source_id=(select min(source_id) from entries)",
    }[change], tmp_path)
    before = database.q_raw("select * from cases order by id")
    with pytest.raises(HTTPException) as failure:
        case_packages.import_package(_archive(members))
    assert failure.value.status_code == 400
    assert database.q_raw("select * from cases order by id") == before


def test_numbered_row_relabelled_as_unnumbered_is_rejected(client, database, make_case, tmp_path):
    from test_feedback_package import _archive, _members, _mutate

    cid = make_case("Synthetic relabelled reference")
    rows = [*round_trip(), transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "5.00",
                                          "交易余额": "95.00", "交易流水号": "SYN-NUMBERED1"})]
    view = preview(client, cid, source(rows)[1], "synthetic.zip")
    assert complete(client, cid, view)["stage"] == "done"
    package, _ = case_packages.export_package(cid)
    members = _members(package)
    _mutate(members, "import_records", """update entries set details_json=json_merge_patch(details_json,'{"trade_no_basis":"none"}')
        where record_no=(select max(record_no) from entries where disposition='imported')""", tmp_path)
    with pytest.raises(HTTPException) as failure:
        case_packages.import_package(_archive(members))
    assert failure.value.status_code == 400


def test_placeholder_number_beside_a_voucher_round_trips(client, database, make_case):
    cid = make_case("Synthetic placeholder with voucher")
    rows = [*round_trip(), transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "5.00", "交易余额": "95.00",
                                          "交易流水号": "-", "凭证号": "SYN-VOUCHER1"})]
    view = preview(client, cid, source(rows)[1], "synthetic.zip")
    assert complete(client, cid, view)["stage"] == "done"
    basis = database.q_raw("""select json_extract_string(details_json,'$.trade_no_basis') b from import_records
        where case_id=? and disposition='imported' order by record_no desc limit 1""", [cid])[0]["b"]
    assert basis == "legacy_voucher_fallback"
    package, _ = case_packages.export_package(cid)
    restored = case_packages.import_package(package)["case_id"]
    count = "select count(*) n from effective_flows where case_id=?"
    assert database.q_raw(count, [restored]) == database.q_raw(count, [cid])


def test_a_restore_short_of_memory_while_writing_reports_it_and_leaves_no_case(client, database, make_case, monkeypatch):
    import duckdb

    from app import event_resolution

    cid = make_case("Synthetic restore short of memory")
    package, _ = case_packages.export_package(cid)
    before = database.q_raw("select * from cases order by id")

    def short(*args, **kwargs):
        raise duckdb.OutOfMemoryException("Out of Memory Error: synthetic")

    monkeypatch.setattr(event_resolution, "rebuild", short)
    response = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package)})
    assert response.status_code == 507 and "内存不足" in response.json()["detail"]
    assert database.q_raw("select * from cases order by id") == before


@pytest.mark.parametrize("placeholder", ["-", "--", "/", "无", "空", "暂无", "N/A", "n/a", "null", "None", "nan", " NaN ", "NIL", "No.", "nana", "SYN-nan"])
def test_each_placeholder_spelling_reads_alike_everywhere_and_round_trips(client, database, make_case, placeholder):
    cid = make_case("Synthetic placeholder spellings")
    rows = [*round_trip(), transaction(**{"交易时间": "2026-01-01 10:03:00", "交易金额": "5.00",
                                          "交易余额": "95.00", "交易流水号": placeholder})]
    view = preview(client, cid, source(rows)[1], "synthetic.zip")
    assert complete(client, cid, view)["stage"] == "done"
    [row] = database.q_raw("""select f.trade_no, json_extract_string(r.details_json,'$.trade_no_basis') basis,
            json_extract_string(r.details_json,'$.cancellation_reference_sha256') reference
        from import_records r join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id and s.source_row=r.record_no
        join flows f on f.case_id=s.case_id and f.id=s.flow_id
        where r.case_id=? and r.record_no=(select max(record_no) from import_records where case_id=?)""", [cid, cid])
    # One test decides (import_posting_overlap.is_placeholder), so every reading agrees.
    from app import table_cancellations
    from app.services.import_posting_overlap import is_placeholder
    expected = (("", "none", "") if is_placeholder(placeholder)
                else (placeholder, "source_transaction_id", table_cancellations.hash_value(placeholder)))
    assert (row["trade_no"] or "", row["basis"], row["reference"]) == expected
    package, _ = case_packages.export_package(cid)
    restored = case_packages.import_package(package)["case_id"]
    count = "select count(*) n from effective_flows where case_id=?"
    assert database.q_raw(count, [restored]) == database.q_raw(count, [cid]) == [{"n": 2}]
