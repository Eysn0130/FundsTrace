"""The reading gate compares results, through the public import flow.

Review of dcd789e: a ready saved before a session-level reading was refused
whenever the newer reading was used, even where it read the rows alike. The
commit now reads the source once more without each reading the session
predates and compares every record's disposition and every written fact; it
is refused only when a reading changes them. One changed reading gives its
own code, several give reading_repreview naming them.
"""
import io
import json
import time

from app import db

from test_amount_spellings import _case, _commit, _preview


def _saved_readings(view, readings):
    """The session as if prepared under ``readings`` (name: version)."""
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    request["_readings"] = readings
    # The keys sessions saved before the readings dictionary carried, alike.
    for name, key in (("cell_reading", "_cell_reading_interpretation"), ("table_structure", "_table_structure_reading")):
        if name in readings:
            request[key] = readings[name]
        else:
            request.pop(key, None)
    db.x("update import_sessions set request_json=? where import_id=?",
         [json.dumps(request, ensure_ascii=False), view["import_id"]])


def test_a_newer_reading_that_reads_the_rows_alike_commits(client):
    """An XLS summary formula: the historical reading took the result BIFF8 shows,
    the cell reading takes the stored result; the rows read alike."""
    import xlwt
    from test_table_xls_reader import formula_workbook
    from xls_fixtures import workbook
    cid = _case(client, "Synthetic reading alike")
    rows = [["date", "payer_account", "payee_account", "amount", "currency", "摘要"],
            ["2026-04-03", "SYN-A", "SYN-B", "12.30", "CNY", xlwt.Formula('"合成"&"摘要"')]]
    blob = formula_workbook(workbook([("Formulas", rows)]), cache_kind="string", cached="合成摘要")
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("alike.xls", blob)})
    assert response.status_code == 200, response.text
    view = response.json()
    _saved_readings(view, {"cell_reading": 3, "table_structure": 1})
    job = _commit(client, cid, view)
    assert job["stage"] == "done", job
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert [(flow["summary"], flow["amount"]) for flow in flows] == [("合成摘要", "12.30")]


def test_two_changed_readings_give_one_code_naming_both(client):
    """交易说明 is a summary heading of the structure reading and RMB100.00 an
    amount spelling of the cell reading: a session saved before both is
    refused once, as reading_repreview, naming the two readings."""
    cid = _case(client, "Synthetic two readings")
    view = _preview(client, cid, "交易流水号,交易时间,付款账号,收款账号,交易金额,交易说明\n"
                                 "SYN-1,2024-01-05 09:00:00,SYN-A,SYN-B,RMB100.00,合成说明\n")
    _saved_readings(view, {})
    job = _commit(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", "reading_repreview"), job
    assert "单元格读法" in job["error"] and "表格结构读法" in job["error"]
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0


def test_one_changed_reading_keeps_its_own_code(client):
    cid = _case(client, "Synthetic one reading")
    view = _preview(client, cid, "交易流水号,交易时间,付款账号,收款账号,交易金额\n"
                                 "SYN-1,2024-01-05 09:00:00,SYN-A,SYN-B,RMB100.00\n")
    _saved_readings(view, {"table_structure": 1})
    job = _commit(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", "cell_reading_repreview"), job


def test_the_historical_cell_reading_reads_cells_as_before():
    """The switch the gate compares against: off, every cell reading of lists
    F8/F9/F10/F24 falls back to the historical reading."""
    from app import table_import
    from test_formula_results import HEAD, _workbook
    text = ("交易流水号,交易时间,付款账号,收款账号,交易金额,币种\n"
            "SYN-1,2024-01-05 09:00:00,SYN-A,SYN-B,RMB100.00,CNY\n"
            "SYN-2,2024年01月05日 09时05分03秒,SYN-A,SYN-B,1.00,CNY\n"
            "SYN-3,2024-01-05 09:10:00,SYN-A,SYN-B,2.00,CNH\n").encode()
    blob = _workbook([HEAD, ["SYN-4", "2024-01-05 09:00:00", "SYN-A", "SYN-B", "=100+20", "1000.00"]], {"E2": ("", "120")})
    outcomes = {}
    for off in (False, True):
        with table_import.historical_cell_reading(off):
            plans = (table_import.parse(io.BytesIO(text), suffix=".csv"),
                     table_import.parse(io.BytesIO(blob), suffix=".xlsx", profile=table_import.PROFILE))
        outcomes[off] = [(record["disposition"], record["reason_code"]) for plan in plans for record in plan["records"]]
    assert outcomes[False] == [("accepted", "transaction_valid")] * 4
    assert outcomes[True] == [("unresolved", "invalid_amount"), ("unresolved", "invalid_time"),
                              ("unresolved", "invalid_currency"), ("unresolved", "formula_value")]
