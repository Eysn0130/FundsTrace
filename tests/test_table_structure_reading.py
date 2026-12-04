"""Ordinary statement layouts that state their meaning are read by rule.

F2: a trailing blank cell beyond the header, or a closing note line, does not
turn a whole CSV into a source-only file.
All data is synthetic; expected values are computed by hand from the rows.
"""
import json

from app import table_import, table_structure_reading
from test_automatic_table_import import preview
from test_feedback_import_api import complete


HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "余额", "摘要"]
ROWS = [["2024-01-05 09:00:00", "SYN-0001", "张三", "SYN-0002", "李四", "收", "100.00", "CNY", "1100.00", "转账"],
        ["2024-01-06 09:00:00", "SYN-0001", "张三", "SYN-0003", "王五", "付", "20.00", "CNY", "1080.00", "转账"]]


def lines(*rows):
    return ("\n".join(",".join(row) for row in rows) + "\n").encode()


def committed(client, case, view):
    job = complete(client, case, view)
    assert job["stage"] == "done", job
    base = f"/api/v1/cases/{case}"
    flows = client.get(base + "/flows?granularity=observations").json()["items"]
    stats = client.get(base + "/stats").json()
    return job, flows, stats


def records(client, case, view):
    """The committed import journal, in source order."""
    response = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/records")
    assert response.status_code == 200, response.text
    return sorted(response.json()["items"], key=lambda record: record["source_row"])


def basis(record):
    return json.loads(record["details"][table_structure_reading.DETAIL_FIELD])


def assert_two_flows(flows, stats, own="SYN-0001"):
    by_amount = {row["amount"]: row for row in flows}
    assert set(by_amount) == {"100.00", "20.00"}
    assert by_amount["100.00"]["payee_account"] == own and by_amount["20.00"]["payer_account"] == own
    assert stats["flows"] == 2
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "120.00"}]
    assert stats["import_coverage"]["unresolved_records"] == 0


# F2 ---------------------------------------------------------------------

def test_trailing_blank_cell_beyond_the_header_is_ignored(client, make_case):
    case = make_case()
    view = preview(client, case, lines(HEAD, *(row + [""] for row in ROWS)))
    summary = view["table_summary"]
    assert summary["profile"] == table_import.VOUCHER_REFERENCE_PROFILE
    assert (summary["accepted"], summary["unresolved"]) == (2, 0)
    assert summary["reason_counts"] == {"transaction_valid": 2}
    assert summary["currency_totals"] == {"CNY": "120.00"}
    assert view["mapping"]["amount"] == "交易金额"
    _job, flows, stats = committed(client, case, view)
    assert_two_flows(flows, stats)
    assert [basis(record)["trailing_blank_cells"] for record in records(client, case, view)] == [1, 1]


def test_a_closing_print_time_line_is_a_footer_note(client, make_case):
    for width in (1, 10):
        case = make_case(f"closing line of {width} cells")
        closing = ["打印时间：2024-02-01 10:00:00"] + [""] * (width - 1)
        view = preview(client, case, lines(HEAD, *ROWS, closing))
        summary = view["table_summary"]
        assert summary["profile"] == table_import.VOUCHER_REFERENCE_PROFILE
        assert (summary["accepted"], summary["unresolved"], summary["non_transaction"]) == (2, 0, 1)
        assert summary["reason_counts"] == {"transaction_valid": 2, table_structure_reading.FOOTER_REASON: 1}
        assert summary["currency_totals"] == {"CNY": "120.00"}
        _job, flows, stats = committed(client, case, view)
        assert_two_flows(flows, stats)
        footer = records(client, case, view)[-1]
        assert (footer["source_row"], footer["disposition"], footer["reason_code"]) == (
            4, "non_transaction", table_structure_reading.FOOTER_REASON)
        assert basis(footer)["footer"] == "note"


def test_a_nonblank_extra_cell_keeps_the_existing_width_rule(client, make_case):
    case = make_case()
    rows = [ROWS[0] + ["SYN-extra"], ROWS[1]]
    summary = preview(client, case, lines(HEAD, *rows))["table_summary"]
    assert summary["accepted"] == 0 and summary["reason_counts"] == {table_import.CSV_PHYSICAL_SOURCE_REASON: 2}


def test_a_short_line_between_transactions_keeps_the_existing_width_rule(client, make_case):
    case = make_case()
    summary = preview(client, case, lines(HEAD, ROWS[0], ["以下空白"], ROWS[1]))["table_summary"]
    assert summary["accepted"] == 0
    assert set(summary["reason_counts"]) == {table_import.CSV_PHYSICAL_SOURCE_REASON}


def test_a_ready_session_from_before_the_structure_reading_needs_a_new_preview(client, database, make_case):
    case = make_case()
    view = preview(client, case, lines(HEAD, *ROWS, ["打印时间：2024-02-01 10:00:00"] + [""] * 9))
    stored = json.loads(database.q("select request_json from import_sessions where import_id=?",
                                   [view["import_id"]])[0]["request_json"])
    assert stored.pop(table_structure_reading.SESSION_KEY) == table_structure_reading.VERSION
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])
    job = complete(client, case, view)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", table_structure_reading.REPREVIEW, True), job
    assert client.get(f"/api/v1/cases/{case}/flows").json()["total"] == 0
