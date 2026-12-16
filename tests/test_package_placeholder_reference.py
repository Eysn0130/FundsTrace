"""A placeholder transaction number in a cancellation-checked archive survives a case package."""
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
    assert notes[-1]["basis"] == "none" and notes[-1]["reference"]
    package, _ = case_packages.export_package(cid)
    restored = case_packages.import_package(package)["case_id"]
    count = "select count(*) n from effective_flows where case_id=?"
    assert database.q_raw(count, [restored]) == database.q_raw(count, [cid]) == [{"n": 2}]
