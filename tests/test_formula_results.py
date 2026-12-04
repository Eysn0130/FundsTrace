"""Workbook formula cells are read by the result Excel stored, through the public import flow.

Maintainer list F24 (2026-12-04): an amount, time, account or balance cell
written as a formula was held as formula_value even when the workbook keeps
the result Excel computed. A stored result of a legal type is read; the
formula text stays the citation in the original cell. A formula with no
stored result (a workbook a program wrote and Excel never opened), or an
error or boolean result, stays pending as formula_value.
"""
import io
import json
import re
import time
import zipfile

import pytest
from openpyxl import Workbook

from app import db, table_import

HEAD = ["交易流水号", "交易时间", "付款账号", "收款账号", "交易金额", "交易余额"]


def _case(client, name):
    response = client.post("/api/v1/cases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _preview(client, cid, blob):
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("formulas.xlsx", blob)})
    assert response.status_code == 200, response.text
    return response.json()


def _commit(client, cid, view):
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    assert client.post(base + "/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    return job


def _flows(client, cid):
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]
    return {item["trade_no"]: item for item in items}


def _records(client, cid, job):
    base = f"/api/v1/cases/{cid}/imports/{job['import_id']}"
    [document] = job["result"]["table_summary"]["documents"]
    items = client.get(base + "/records", params={"member_path": document["member_path"], "include_preview": False,
                                                  "page_size": 100}).json()["items"]
    return {item["source_row"]: item for item in items}


def _workbook(rows, results=None, formats=None):
    """A workbook whose formula cells carry the results Excel stores.

    ``results`` maps a coordinate to (cell type, stored text): type "" for a
    number, "str" for text, "e" for an error, "b" for a boolean; a formula
    left out keeps no stored result, as a program writing the file leaves it.
    """
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    for coordinate, number_format in (formats or {}).items():
        sheet[coordinate].number_format = number_format
    stream = io.BytesIO()
    book.save(stream)
    with zipfile.ZipFile(stream) as source:
        members = {info.filename: source.read(info.filename) for info in source.infolist()}
    xml = members["xl/worksheets/sheet1.xml"].decode()
    for coordinate, (kind, text) in (results or {}).items():
        kind_attribute = f' t="{kind}"' if kind else ""
        xml, count = re.subn(rf'<c r="{coordinate}"([^>]*)><f>(.*?)</f><v ?/>',
                             lambda match: f'<c r="{coordinate}"{match[1]}{kind_attribute}><f>{match[2]}</f><v>{text}</v>',
                             xml)
        assert count == 1, coordinate
    members["xl/worksheets/sheet1.xml"] = xml.encode()
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as target:
        for name, payload in members.items():
            target.writestr(name, payload)
    return result.getvalue()


def test_formula_cells_with_stored_results_are_read_by_those_results(client):
    cid = _case(client, "Synthetic formula results")
    rows = [HEAD,
            ["SYN-1", "2024-01-05 09:00:00", "SYN-A", "SYN-B", "=100+20", "=1000+120"],
            ["SYN-2", "=DATE(2024,1,5)+0.5", '="SYN-"&"C"', "SYN-D", "=2.5*2", "1125.00"]]
    blob = _workbook(rows, {"E2": ("", "120"), "F2": ("", "1120"), "B3": ("", "45296.5"), "C3": ("str", "SYN-C"),
                            "E3": ("", "5")}, formats={"B3": "yyyy-mm-dd hh:mm:ss"})
    view = _preview(client, cid, blob)
    assert view["stats"]["reason_counts"] == {"transaction_valid": 2}, view["stats"]
    assert view["stats"]["currency_totals"] == {"CNY": "125.00"}
    job = _commit(client, cid, view)
    assert job["stage"] == "done", job
    flows = _flows(client, cid)
    assert [(flows[key]["trade_time"], flows[key]["payer_account"], flows[key]["amount"], flows[key]["balance"])
            for key in ("SYN-1", "SYN-2")] == [("2024-01-05 09:00:00", "SYN-A", "120.00", "1120.00"),
                                               ("2024-01-05 12:00:00", "SYN-C", "5.00", "1125.00")]
    # The record cites each formula cell it read by its stored result.
    records = _records(client, cid, job)
    assert records[2]["details"]["reason"] == "原表第 5、6 列为公式，按工作簿保存的计算结果读；公式原文见原格。"
    assert records[3]["details"]["reason"] == "原表第 2、3、5 列为公式，按工作簿保存的计算结果读；公式原文见原格。"
    # The original cell still shows the formula.
    [document] = job["result"]["table_summary"]["documents"]
    review = client.get(f"/api/v1/cases/{cid}/imports/{job['import_id']}/review",
                        params={"member_path": document["member_path"]})
    assert review.status_code == 200, review.text
    assert "=100+20" in json.dumps(review.json(), ensure_ascii=False)


@pytest.mark.parametrize("result", [None, ("e", "#DIV/0!"), ("b", "1"), ("str", "")])
def test_a_formula_without_a_legal_stored_result_stays_pending(client, result):
    cid = _case(client, f"Synthetic formula without result {result}")
    rows = [HEAD, ["SYN-1", "2024-01-05 09:00:00", "SYN-A", "SYN-B", "=100/0", "1000.00"]]
    view = _preview(client, cid, _workbook(rows, {"E2": result} if result else None))
    assert view["stats"]["accepted"] == 0
    assert view["stats"]["reason_counts"] == {"formula_value": 1}, view["stats"]


def test_a_ready_saved_before_formula_results_were_read_asks_for_a_new_preview(client):
    cid = _case(client, "Synthetic former formula ready")
    rows = [HEAD, ["SYN-1", "2024-01-05 09:00:00", "SYN-A", "SYN-B", "=100+20", "1000.00"]]
    view = _preview(client, cid, _workbook(rows, {"E2": ("", "120")}))
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    assert request[table_import.CELL_READING_KEY] == table_import.CELL_READING_VERSION >= 4
    request[table_import.CELL_READING_KEY] = 3
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    job = _commit(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", "cell_reading_repreview"), job
    assert _flows(client, cid) == {}


XLS_HEADERS = ["date", "payer_account", "payee_account", "amount", "currency"]


@pytest.mark.parametrize("range_kind", [None, "shared"], ids=["ordinary", "shared"])
def test_xls_formula_cells_with_stored_results_are_read_by_those_results(client, range_kind):
    import xlwt
    from test_table_xls_reader import formula_workbook
    from xls_fixtures import workbook

    cid = _case(client, f"Synthetic XLS formula results {range_kind}")
    raw = workbook([("Formulas", [XLS_HEADERS,
                                  ["2026-04-03", "SYN-A", "SYN-B", xlwt.Formula("100+20"), "CNY"],
                                  ["2026-04-04", "SYN-A", "SYN-C", xlwt.Formula("100+20"), "CNY"]])])
    blob = formula_workbook(raw, cache_kind="number", cached=120.0, range_kind=range_kind)
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("formulas.xls", blob)})
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["stats"]["reason_counts"] == {"transaction_valid": 2}, view["stats"]
    assert view["stats"]["currency_totals"] == {"CNY": "240.00"}
    job = _commit(client, cid, view)
    assert job["stage"] == "done", job
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 10}).json()["items"]
    assert sorted((flow["payee_account"], flow["amount"]) for flow in items) == [("SYN-B", "120.00"), ("SYN-C", "120.00")]
    # BIFF8 keeps no readable formula text: the record names the formula column only.
    record = _records(client, cid, job)[2]
    assert record["details"]["reason"] == "原表第 4 列为公式，按工作簿保存的计算结果读。"


@pytest.mark.parametrize("cache_kind,cached", [("boolean", True), ("error", 7), ("empty", None)])
def test_an_xls_formula_without_a_legal_stored_result_stays_pending(client, cache_kind, cached):
    import xlwt
    from test_table_xls_reader import formula_workbook
    from xls_fixtures import workbook

    cid = _case(client, f"Synthetic XLS formula {cache_kind}")
    raw = workbook([("Formulas", [XLS_HEADERS, ["2026-04-03", "SYN-A", "SYN-B", xlwt.Formula("1+2"), "CNY"]])])
    response = client.post(f"/api/v1/cases/{cid}/imports/preview",
                           files={"file": ("formulas.xls", formula_workbook(raw, cache_kind=cache_kind, cached=cached))})
    assert response.status_code == 200, response.text
    assert response.json()["stats"]["reason_counts"] == {"formula_value": 1}
