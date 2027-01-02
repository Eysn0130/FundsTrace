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

from app import db, table_import, table_structure_reading
from package_formats import uncelled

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
        time.sleep(.05)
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
    assert request["_readings"]["cell_reading"] == table_import.CELL_READING_VERSION >= 4
    request["_readings"]["cell_reading"] = 3
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    job = _commit(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", "cell_reading_repreview"), job
    assert _flows(client, cid) == {}


@pytest.mark.parametrize("stored", [None, 3, 6])
def test_each_committed_source_records_its_cell_reading_through_a_package(client, stored):
    """Review of 6a27b30 (medium 5): the cell reading a session was prepared
    under is recorded with the committed source, in the receipt and in
    import_sources.readings_json, and survives the session and a package."""
    rows = [HEAD, ["SYN-1", "2024-01-05 09:00:00", "SYN-A", "SYN-B", "120.00", "1000.00"]]
    cid = _case(client, f"Synthetic reading receipt {stored}")
    view = _preview(client, cid, _workbook(rows))
    if stored is not None:
        # A ready from before this file needed any newer reading.
        [session] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
        request = json.loads(session["request_json"])
        request["_readings"]["cell_reading"] = stored
        db.x("update import_sessions set request_json=? where import_id=?",
             [json.dumps(request, ensure_ascii=False), view["import_id"]])
    job = _commit(client, cid, view)
    if stored is not None:
        # An interim build's reading (1-6) is never committed: preview again.
        assert (job["stage"], job["error_code"]) == ("error", "cell_reading_repreview"), job
        return
    # The structure, amount-sign and duplicate (S1) readings record themselves beside it in the same layer,
    # and so does the long-number reading every workbook source records (F12; ruling of 2026-12-04 22:43Z,
    # low 1).
    from app.services import import_posting_overlap
    expected = {"cell_reading": f"cell-reading-v{table_import.CELL_READING_VERSION}",
                "table_structure": table_structure_reading.POLICY, "amount_sign": "amount-sign-reading-v35",
                "xlsx_long_numbers": "xlsx-long-number-reading-v1",
                # The 交易余额 column was read by the balance reading (T3).
                "balance_reading": "balance-reading-v1",
                # Every table source read by the unit-statement reading (R1) records it.
                "unit_statement": "unit-statement-reading-v11",
                "return_interval": "return-interval-v6",
                "posting_identity": import_posting_overlap.POSTING_IDENTITY_READING}
    assert job["stage"] == "done" and job["result"]["readings"] == expected, job
    records = f"/api/v1/cases/{cid}/imports/{view['import_id']}/records"
    assert client.get(records).json()["readings"] == expected
    # The session expiring leaves the source's own record.
    db.x("delete from import_sessions where import_id=?", [view["import_id"]])
    assert client.get(records).json()["readings"] == expected
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200, package.text
    with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
        meta = json.loads(archive.read("meta.json"))
        assert uncelled(meta) == (10, ["readings"])
    restored = client.post("/api/cases/import", files={"file": ("reading.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    [source] = db.q_raw("select source_id, readings_json from import_sources where case_id=?", [restored.json()["case_id"]])
    assert json.loads(source["readings_json"]) == expected
    page = client.get(f"/api/v1/cases/{restored.json()['case_id']}/imports/{source['source_id']}/records").json()
    assert page["readings"] == expected and page["total"] == 1


def test_a_package_with_an_unknown_source_reading_is_refused(client, tmp_path):
    from test_feedback_package import _archive, _members, _mutate
    rows = [HEAD, ["SYN-1", "2024-01-05 09:00:00", "SYN-A", "SYN-B", "120.00", "1000.00"]]
    cid = _case(client, "Synthetic unknown reading")
    assert _commit(client, cid, _preview(client, cid, _workbook(rows)))["stage"] == "done"
    members = _members(client.get(f"/api/cases/{cid}/export").content)
    _mutate(members, "import_sources", """update entries set readings_json='{"cell_reading":"cell-reading-v6"}'""", tmp_path)
    response = client.post("/api/cases/import", files={"file": ("reading.fundcase", _archive(members))})
    assert response.status_code == 400, response.text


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


def _carrier(kind, rows, formula, cached):
    """The same rows as an XLSX or an XLS workbook; ``formula`` marks the one formula cell and its stored result."""
    row_no, column, text = formula
    if kind == "xlsx":
        letter = "ABCDEFGHIJ"[column]
        cells = [list(row) for row in rows]
        cells[row_no][column] = "=" + text
        stored = ("", cached) if isinstance(cached, (int, float)) else ("str", cached)
        return "carrier.xlsx", _workbook(cells, {f"{letter}{row_no + 1}": stored})
    import xlwt
    from test_table_xls_reader import formula_workbook
    from xls_fixtures import workbook
    cells = [list(row) for row in rows]
    cells[row_no][column] = xlwt.Formula(text)
    kind_of = "number" if isinstance(cached, (int, float)) else "string"
    return "carrier.xls", formula_workbook(workbook([("Carrier", cells)]), cache_kind=kind_of, cached=cached)


def _directory_outcome(client, name, blob):
    from app import evidence_resolution
    from test_folder_evidence import complete, preview
    cid = _case(client, f"Synthetic carrier {name} {len(blob)}")
    view = preview(client, cid, [(name, blob)], scope_bank=None)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
    amounts = sorted(item["amount"] for item in client.get(f"/api/v1/cases/{cid}/flows").json()["items"])
    return ([(record["source_row"], record["disposition"], record["reason_code"],
              evidence_resolution.DETAIL_FIELD in record["details"]) for record in records], amounts)


CARRIER_CASES = {
    # A transaction field: the stored result is read.
    "transaction": ([["date", "payer_account", "payee_account", "amount", "currency"],
                     ["2026-04-03", "SYN-A", "SYN-B", "", "CNY"]], (1, 3, "100+20"), 120),
    # Account identity data: a formula is not trusted.
    "identity": ([["交易账号", "交易卡号", "账号开户银行", "账户开户名称"],
                  ["", "SYN-CARD", "Synthetic bank", "Synthetic owner"]], (1, 0, '"SYN-A"'), "SYN-A"),
    # A header: a formula is not trusted, so no amount column is declared.
    "header": ([["date", "payer_account", "payee_account", "", "currency"],
                ["2026-04-03", "SYN-A", "SYN-B", "1.23", "CNY"]], (0, 3, '"amount"'), "amount"),
}
# (source row, disposition, reason, identity evidence recorded), booked amounts.
CARRIER_EXPECTED = {
    "transaction": ([(2, "imported", "transaction_valid", True)], ["120.00"]),
    "identity": ([(2, "unresolved", "formula_value", False)], []),
    # The heading is known, without an amount, and is no waiting row (test_heading_without_money).
    "header": ([(2, "unresolved", "unknown_table", False)], []),
}


@pytest.mark.parametrize("case", CARRIER_CASES)
def test_xlsx_and_xls_trust_a_stored_formula_result_in_the_same_fields_only(client, case):
    rows, formula, cached = CARRIER_CASES[case]
    outcomes = {kind: _directory_outcome(client, *_carrier(kind, rows, formula, cached)) for kind in ("xlsx", "xls")}
    assert outcomes["xlsx"] == outcomes["xls"] == CARRIER_EXPECTED[case], outcomes


ACCOUNT_ROWS = [["date", "payer_account", "payee_account", "amount", "currency", "辅助列"],
                ["2026-04-03", None, "SYN-PEER", "10", "CNY", "SYN-A"],
                ["2026-04-04", None, "SYN-PEER", "20", "CNY", "SYN-B"]]
ACCOUNT_FORMULA = 'INDIRECT("F"&ROW())'


def _account_carrier(kind):
    """Both payer accounts are the same formula text; Excel stored SYN-A and SYN-B."""
    cells = [list(row) for row in ACCOUNT_ROWS]
    if kind == "xlsx":
        cells[1][1] = cells[2][1] = "=" + ACCOUNT_FORMULA
        return "accounts.xlsx", _workbook(cells, {"B2": ("str", "SYN-A"), "B3": ("str", "SYN-B")})
    import xlwt
    from test_table_xls_reader import formula_workbook
    from xls_fixtures import workbook
    cells[1][1] = cells[2][1] = xlwt.Formula(ACCOUNT_FORMULA)
    return "accounts.xls", formula_workbook(workbook([("Accounts", cells)]), cache_kind="string",
                                            cached=["SYN-A", "SYN-B"])


def _account_outcome(client, name, blob):
    """Identity evidence and entities of one source given as a directory member."""
    from app import evidence_resolution
    from test_folder_evidence import complete, preview
    cid = _case(client, f"Synthetic formula accounts {name} {len(blob)}")
    view = preview(client, cid, [(name, blob)], scope_bank=None)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
    assert [(record["source_row"], record["disposition"]) for record in records] == [(2, "imported"), (3, "imported")]
    evidence = [json.loads(record["details"][evidence_resolution.DETAIL_FIELD]) for record in records]
    entities = client.get(f"/api/v1/cases/{cid}/resolution").json()["entities"]
    # Flows name each resolved endpoint by its entity.
    numbers = {item["entity_id"]: item["account_number"] for item in entities}
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]
    flows = sorted((numbers.get(flow["payer_account"], flow["payer_account"]), flow["amount"]) for flow in items)
    return evidence, sorted((item["account_number"], item["display_account"]) for item in entities), flows


def test_a_formula_account_is_evidenced_by_its_stored_result_in_xlsx_and_xls_alike(client):
    """Review of 6a27b30 (high 2): XLSX gave the formula text to identity evidence,
    so one formula written in two rows made one entity of two accounts."""
    outcomes = {kind: _account_outcome(client, *_account_carrier(kind)) for kind in ("xlsx", "xls")}
    for evidence, entities, flows in outcomes.values():
        assert flows == [("SYN-A", "10.00"), ("SYN-B", "20.00")]
        assert [row["endpoints"]["payer"]["account"] for row in evidence] == ["SYN-A", "SYN-B"]
        assert entities == [("SYN-A", "SYN-A"), ("SYN-B", "SYN-B"), ("SYN-PEER", "SYN-PEER")]
    assert outcomes["xlsx"] == outcomes["xls"]


def test_a_single_workbook_never_registers_formula_text_as_an_account(client):
    """One source only: the identity register must not key an entity by the formula."""
    rows = [["date", "payer_account", "payee_account", "amount", "currency"],
            ["2026-04-03", '="SYN-"&"A"', "SYN-PEER", "10", "CNY"],
            ["2026-04-04", "SYN-A", "SYN-PEER", "20", "CNY"]]
    evidence, entities, flows = _account_outcome(client, "single.xlsx", _workbook(rows, {"B2": ("str", "SYN-A")}))
    assert flows == [("SYN-A", "10.00"), ("SYN-A", "20.00")]
    assert [row["endpoints"]["payer"]["account"] for row in evidence] == ["SYN-A", "SYN-A"]
    assert entities == [("SYN-A", "SYN-A"), ("SYN-PEER", "SYN-PEER")]


def test_an_xls_formula_row_shows_its_stored_result_in_the_source_review(client):
    """Review of 6a27b30 (medium 1): a BIFF8 formula row made the whole page
    unreadable. The cell shows its stored result, marked as a formula, and no
    formula text; other rows display as before."""
    import xlwt
    from test_table_xls_reader import formula_workbook
    from xls_fixtures import workbook

    cid = _case(client, "Synthetic XLS formula review")
    raw = workbook([("Formulas", [XLS_HEADERS,
                                  ["2026-04-03", "SYN-A", "SYN-B", xlwt.Formula("100+20"), "CNY"],
                                  ["2026-04-04", "SYN-A", "SYN-C", "7.5", "CNY"]])])
    response = client.post(f"/api/v1/cases/{cid}/imports/preview",
                           files={"file": ("formulas.xls", formula_workbook(raw, cache_kind="number", cached=120.0))})
    assert response.status_code == 200, response.text
    view = response.json()
    job = _commit(client, cid, view)
    assert job["stage"] == "done", job
    [document] = job["result"]["table_summary"]["documents"]
    review = client.get(f"/api/v1/cases/{cid}/imports/{job['import_id']}/review",
                        params={"member_path": document["member_path"]})
    assert review.status_code == 200, review.text
    page = review.json()
    assert not page.get("original_error"), page
    cells = {item["source_row"]: [(cell["value"], cell["kind"]) for cell in item["original"]] for item in page["items"]}
    assert cells[2][3] == ("120", "formula")
    assert cells[3][3] == ("7.5", "text")
    assert "=" not in json.dumps(cells, ensure_ascii=False)


@pytest.mark.parametrize("route", ["directory", "upload"])
def test_a_fixed_feedback_layout_never_reads_a_stored_formula_result(client, route):
    """Review of 6a27b30 (medium 4): a fixed feedback layout (here the 28
    feedback columns as XLSX) holds a formula as formula_value even when the
    workbook stored a valid result, through the closed adapter or not."""
    from app import feedback_import
    from test_folder_evidence import complete, preview, transaction

    cid = _case(client, f"Synthetic fixed feedback formula {route}")
    source = transaction()
    rows = [list(feedback_import.COLUMNS), [source.get(column, "") for column in feedback_import.COLUMNS]]
    column = feedback_import.COLUMNS.index("交易金额")
    rows[1][column] = "=10+0.25"
    letter = chr(ord("A") + column) if column < 26 else "A" + chr(ord("A") + column - 26)
    blob = _workbook(rows, {f"{letter}2": ("", "10.25")})
    if route == "directory":
        view = preview(client, cid, [("feedback.xlsx", blob)], scope_bank=None)
        job = complete(client, cid, view)
    else:
        view = _preview(client, cid, blob)
        job = _commit(client, cid, view)
    assert job["stage"] == "done", job
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
    assert [(record["source_row"], record["disposition"], record["reason_code"]) for record in records] == [
        (2, "unresolved", "formula_value")]
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["items"] == []


@pytest.mark.parametrize("note", ["本表金额以分计", "本表交易金额单位为万元"])
def test_another_reason_keeps_the_formula_basis_beside_it(client, note):
    """Review of 6a27b30 (low 5): a later reason replaced the formula basis on
    a row that had read a formula's stored result (here a scale note the
    row cannot bind holds it after it was read); both are recorded now."""
    cid = _case(client, f"Synthetic formula basis beside {note}")
    rows = [HEAD, ["SYN-1", "2024-01-05 09:00:00", "SYN-A", "SYN-B", "=100+20", "1000.00"],
            ["SYN-2", "2024-01-05 10:00:00", "SYN-A", "SYN-B", "5", "1005.00"], [note]]
    view = _preview(client, cid, _workbook(rows, {"E2": ("", "120")}))
    job = _commit(client, cid, view)
    assert job["stage"] == "done", job
    records = _records(client, cid, job)
    unit_reason = "R4C1 的计量声明未能绑定到本行及其原金额列"
    assert records[2]["details"]["reason"] == f"{unit_reason}。原表第 5 列为公式，按工作簿保存的计算结果读；公式原文见原格。"
    assert records[3]["details"]["reason"] == unit_reason


def test_a_note_that_says_plain_yuan_holds_no_row(client):
    cid = _case(client, "Synthetic formula beside a note in yuan")
    rows = [HEAD, ["SYN-1", "2024-01-05 09:00:00", "SYN-A", "SYN-B", "=100+20", "1000.00"],
            ["SYN-2", "2024-01-05 10:00:00", "SYN-A", "SYN-B", "5", "1005.00"], ["本表交易金额单位为元"]]
    job = _commit(client, cid, _preview(client, cid, _workbook(rows, {"E2": ("", "120")})))
    assert job["stage"] == "done", job
    assert [float(row["amount"]) for row in db.q_raw("select amount from flows where case_id=? order by amount", [cid])] == [5, 120]


def _fixed_layout(kind, column, formula, cached):
    """The 28 feedback columns as XLSX or XLS, one formula in ``column`` of the transaction row."""
    from app import feedback_import
    from test_folder_evidence import transaction
    source = transaction(**{"摘要说明": "合成摘要"})
    rows = [list(feedback_import.COLUMNS), [source.get(name, "") for name in feedback_import.COLUMNS]]
    index = feedback_import.COLUMNS.index(column)
    if kind == "xlsx":
        rows[1][index] = "=" + formula
        letter = chr(ord("A") + index) if index < 26 else "A" + chr(ord("A") + index - 26)
        stored = {} if cached is None else {f"{letter}2": ("", cached) if isinstance(cached, (int, float)) else ("str", cached)}
        return "fixed.xlsx", _workbook(rows, stored)
    import xlwt
    from test_table_xls_reader import formula_workbook
    from xls_fixtures import workbook
    rows[1][index] = xlwt.Formula(formula)
    raw = workbook([("Fixed", rows)])
    if cached is None:
        return "fixed.xls", formula_workbook(raw, cache_kind="empty", cached=None)
    kind_of = "number" if isinstance(cached, (int, float)) else "string"
    return "fixed.xls", formula_workbook(raw, cache_kind=kind_of, cached=cached)


def _fixed_outcome(client, name, blob):
    from test_folder_evidence import complete, preview
    import uuid
    cid = _case(client, f"Synthetic fixed layout {name} {uuid.uuid4().hex[:8]}")
    view = preview(client, cid, [(name, blob)], scope_bank=None)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    return view["table_summary"]["profile"], records, flows


@pytest.mark.parametrize("kind", ["xlsx", "xls"])
def test_a_fixed_feedback_layout_reads_a_text_formula_like_an_ordinary_table(client, kind):
    """Review of fa3ce0e (medium): a formula in the summary of the fixed 28
    feedback columns emptied the summary silently. Text columns read as in an
    ordinary table (the stored result); a transaction field stays pending."""
    profile, records, flows = _fixed_outcome(client, *_fixed_layout(kind, "摘要说明", '"合成"&"文字"', "合成文字"))
    assert profile.startswith("funds-trace-table-archive-v")
    assert [(record["disposition"], record["reason_code"]) for record in records] == [("imported", "transaction_valid")]
    assert [(flow["summary"], flow["amount"]) for flow in flows] == [("合成文字", "10.25")]
    # A formula without a stored result is not read, and the record says so.
    _, records, flows = _fixed_outcome(client, *_fixed_layout(kind, "摘要说明", '"合成"&"文字"', None))
    assert [(flow["summary"], flow["amount"]) for flow in flows] == [("", "10.25")]
    column = __import__("app.feedback_import", fromlist=["COLUMNS"]).COLUMNS.index("摘要说明") + 1
    assert f"原表第 {column} 列为公式，没有可用的计算结果，未读。" in records[0]["details"]["reason"]
    # The amount is a transaction field of the fixed layout: pending.
    _, records, flows = _fixed_outcome(client, *_fixed_layout(kind, "交易金额", "10+0.25", 10.25))
    assert [(record["disposition"], record["reason_code"]) for record in records] == [("unresolved", "formula_value")]
    assert flows == []


def test_the_closed_feedback_adapter_reads_a_text_formula_by_its_stored_result(client, monkeypatch):
    """The closed 28-column adapter (archive-v7, XLS) reads a summary formula
    by its stored result as well; a formula amount stays pending."""
    from app import table_archive
    from test_folder_evidence import complete, preview
    outcomes = []
    for column, formula, cached in (("摘要说明", '"合成"&"文字"', "合成文字"), ("交易金额", "10+0.25", 10.25)):
        cid = _case(client, f"Synthetic closed adapter {column}")
        with monkeypatch.context() as selection:
            selection.setattr(table_archive, "evidence_profile", lambda _: table_archive.XLS_EVIDENCE_PROFILE)
            view = preview(client, cid, [_fixed_layout("xls", column, formula, cached)], scope_bank=None)
            assert view["table_summary"]["profile"] == table_archive.XLS_EVIDENCE_PROFILE
            job = complete(client, cid, view)
        assert job["stage"] == "done", job
        records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
        flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
        outcomes.append(([(r["disposition"], r["reason_code"]) for r in records], [f["summary"] for f in flows]))
    assert outcomes == [([("imported", "transaction_valid")], ["合成文字"]), ([("unresolved", "formula_value")], [])]


def _directory_import(client, cid, name, blob):
    from test_folder_evidence import complete, preview
    view = preview(client, cid, [(name, blob)], scope_bank=None)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    return view, job


def _summary_formula_workbook(variant):
    if variant == "feedback28":
        return _fixed_layout("xlsx", "摘要说明", '"合成"&"摘要"', "合成摘要")
    head = ["交易流水号", "交易时间", "付款账号", "收款账号", "交易金额", "摘要"]
    row = ["SYN-F1", "2024-01-05 09:00:00", "SYN-A", "SYN-B", "12.30", '="合成"&"摘要"']
    if variant == "no_trade_no":
        head, row = head[1:], row[1:]
    letter = "ABCDEF"[head.index("摘要")]
    return "summary.xlsx", _workbook([head, row], {f"{letter}2": ("str", "合成摘要")})


@pytest.mark.parametrize("variant", ["trade_no", "no_trade_no", "feedback28"])
def test_a_row_read_differently_after_an_upgrade_is_held_not_booked_twice(client, variant):
    """Review of 9874ead (high): the former reading stored a summary formula's
    text, this one its stored result; importing the same workbook again through
    a directory booked the row a second time. The same physical row with an
    active flow and other facts is held as conflicting_field instead."""
    name, blob = _summary_formula_workbook(variant)
    cid = _case(client, f"Synthetic former summary reading {variant}")
    _, first = _directory_import(client, cid, name, blob)
    [flow] = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert flow["summary"] == "合成摘要"
    # As the former reading stored it: the formula text.
    db.x("update flows set summary=? where case_id=?", ['="合成"&"摘要"', int(cid)])
    view, job = _directory_import(client, cid, name, blob)
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert len(flows) == 1 and flows[0]["amount"] in ("12.30", "10.25")
    records = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/records").json()["items"]
    if variant == "feedback28":
        # Ruling of 2026-12-24: one physical row that moves the same money of the same own account is the posting it
        # was registered as, whatever its summary was read as. The other two tables name no own account.
        assert (job["result"]["ok"], job["result"]["rows_dup"]) == (0, 1)
        return
    held = [record for record in records if record["reason_code"] == "conflicting_field"]
    assert [(record["disposition"], record["details"]["validation_issues"]) for record in held] == [("unresolved", "conflicting_field")]
    assert job["result"]["ok"] == 0


@pytest.mark.parametrize("variant", ["trade_no", "no_trade_no", "feedback28"])
def test_the_same_reading_imported_again_is_still_a_duplicate(client, variant):
    name, blob = _summary_formula_workbook(variant)
    cid = _case(client, f"Synthetic repeated summary reading {variant}")
    _directory_import(client, cid, name, blob)
    _, job = _directory_import(client, cid, name, blob)
    assert (job["result"]["ok"], job["result"]["rows_dup"]) == (0, 1)
    assert len(client.get(f"/api/v1/cases/{cid}/flows").json()["items"]) == 1


@pytest.mark.parametrize("kind", ["xlsx", "xls"])
def test_the_record_cites_only_formula_columns_it_adopted_in_plain_words(client, kind):
    """Review of 9874ead (lows 1 and 2): an error result is "no usable
    result", not "no stored result", and joined reasons carry no stray
    space; a formula in a column no field adopts (备注 of the 28 feedback
    columns) is not cited."""
    from app import feedback_import
    _, records, flows = _fixed_outcome(client, *_fixed_layout(kind, "备注", '"合成"&"备注"', "合成备注"))
    assert [(flow["summary"], flow["amount"]) for flow in flows] == [("合成摘要", "10.25")]
    assert "公式" not in records[0]["details"]["reason"]
    column = feedback_import.COLUMNS.index("摘要说明") + 1
    error = ("e", "#DIV/0!") if kind == "xlsx" else None
    if kind == "xlsx":
        rows = [list(feedback_import.COLUMNS), [""] * len(feedback_import.COLUMNS)]
        name, blob = _fixed_layout(kind, "摘要说明", "1/0", None)
        name, blob = "fixed.xlsx", _workbook_with_error(blob, column)
    else:
        import xlwt
        from test_folder_evidence import transaction
        from test_table_xls_reader import formula_workbook
        from xls_fixtures import workbook
        source = transaction()
        cells = [list(feedback_import.COLUMNS), [source.get(name, "") for name in feedback_import.COLUMNS]]
        cells[1][column - 1] = xlwt.Formula("1/0")
        name, blob = "fixed.xls", formula_workbook(workbook([("Fixed", cells)]), cache_kind="error", cached=7)
    _, records, flows = _fixed_outcome(client, name, blob)
    assert [flow["summary"] for flow in flows] == [""]
    assert records[0]["details"]["reason"] == f"原表第 {column} 列为公式，没有可用的计算结果，未读。"
    assert " " not in records[0]["details"]["reason"].replace("原表第 ", "").replace(" 列", "")


def _workbook_with_error(blob, column):
    """``blob`` with the formula cell of row 2, ``column``, storing #DIV/0!."""
    letter = chr(ord("A") + column - 1) if column <= 26 else "A" + chr(ord("A") + column - 27)
    with zipfile.ZipFile(io.BytesIO(blob)) as source:
        members = {info.filename: source.read(info.filename) for info in source.infolist()}
    xml = members["xl/worksheets/sheet1.xml"].decode()
    xml, count = re.subn(rf'<c r="{letter}2"([^>]*)><f>(.*?)</f><v ?/>',
                         lambda match: f'<c r="{letter}2"{match[1]} t="e"><f>{match[2]}</f><v>#DIV/0!</v>', xml)
    assert count == 1
    members["xl/worksheets/sheet1.xml"] = xml.encode()
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as target:
        for path, payload in members.items():
            target.writestr(path, payload)
    return result.getvalue()


def _payment_workbook(kind, sheet, formula):
    """One payment, SYN-1 12.30, its amount written as =12+0.3 (stored 12.3) or as the literal 12.30."""
    head = ["交易流水号", "交易时间", "付款账号", "收款账号", "交易金额", "摘要"]
    row = ["SYN-1", "2024-01-05 09:05:03", "SYN-A", "SYN-B", "12.30", "合成摘要"]
    if kind == "xlsx":
        if formula:
            row[4] = "=12+0.3"
        blob = _workbook([head, row], {"E2": ("", "12.3")} if formula else None)
        with zipfile.ZipFile(io.BytesIO(blob)) as source:
            members = {info.filename: source.read(info.filename) for info in source.infolist()}
        members["xl/workbook.xml"] = re.sub(rb'name="[^"]*"', f'name="{sheet}"'.encode(), members["xl/workbook.xml"], count=1)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
            for path, payload in members.items():
                target.writestr(path, payload)
        return out.getvalue()
    import xlwt
    from test_table_xls_reader import formula_workbook
    from xls_fixtures import workbook
    if formula:
        row[4] = xlwt.Formula("12+0.3")
        return formula_workbook(workbook([(sheet, [head, row])]), cache_kind="number", cached=12.3)
    return workbook([(sheet, [head, row])])


@pytest.mark.parametrize("route", ["directory", "together", "upload"])
@pytest.mark.parametrize("formulas", [(True, True), (False, True), (True, False)], ids=["formula-formula", "literal-formula", "formula-literal"])
@pytest.mark.parametrize("kind", ["xlsx", "xls"])
def test_the_same_payment_in_two_workbooks_books_once_with_a_formula_amount(client, kind, formulas, route):
    """Review of dcd789e (blocking): the overlap check re-read the original
    cells and took any formula as unreadable, so the same payment in two
    files, one amount written as a formula with a stored result, was booked
    twice. A formula the row adopts reads by its stored result there too."""
    from test_folder_evidence import complete, preview
    cid = _case(client, f"Synthetic two workbooks {kind} {formulas} {route}")
    files = [(f"{name}.{kind}", _payment_workbook(kind, sheet, formula))
             for name, sheet, formula in (("a", "甲", formulas[0]), ("b", "乙", formulas[1]))]
    if route == "together":
        assert complete(client, cid, preview(client, cid, files, scope_bank=None))["stage"] == "done"
    for name, blob in files if route != "together" else ():
        if route == "directory":
            job = complete(client, cid, preview(client, cid, [(name, blob)], scope_bank=None))
        else:
            job = _commit(client, cid, _preview_named(client, cid, name, blob))
        assert job["stage"] == "done", job
    amounts = [flow["amount"] for flow in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]]
    assert amounts == ["12.30"]


def _preview_named(client, cid, name, blob):
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, blob)})
    assert response.status_code == 200, response.text
    return response.json()


def _summary_payment_workbook(sheet, summary):
    """One payment, SYN-1 12.30, its summary a formula without a stored
    result, a formula whose stored result is an error, or left empty."""
    head = ["交易流水号", "交易时间", "付款账号", "收款账号", "交易金额", "摘要"]
    row = ["SYN-1", "2024-01-05 09:05:03", "SYN-A", "SYN-B", "12.30",
           {"unstored": '="合成"&"摘要"', "error": "=1/0", "empty": None}[summary]]
    blob = _workbook([head, row], {"F2": ("e", "#DIV/0!")} if summary == "error" else None)
    with zipfile.ZipFile(io.BytesIO(blob)) as source:
        members = {info.filename: source.read(info.filename) for info in source.infolist()}
    members["xl/workbook.xml"] = re.sub(rb'name="[^"]*"', f'name="{sheet}"'.encode(), members["xl/workbook.xml"], count=1)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for path, payload in members.items():
            target.writestr(path, payload)
    return out.getvalue()


@pytest.mark.parametrize("route", ["directory", "together", "upload"])
@pytest.mark.parametrize("first", ["formula", "empty"])
@pytest.mark.parametrize("summary", ["unstored", "error"])
def test_a_summary_formula_without_a_result_still_finds_the_same_payment(client, summary, first, route):
    """Review of 0f2fd7e (high 1): the import reads a summary formula without
    a usable result as no text and books the row, but the overlap check took
    the row as incomparable, so the same payment in a second file with an
    empty summary was booked again. A text column reads there as on import."""
    from test_folder_evidence import complete, preview
    cid = _case(client, f"Synthetic summary formula {summary} {first} {route}")
    files = [("a.xlsx", _summary_payment_workbook("甲", summary)), ("b.xlsx", _summary_payment_workbook("乙", "empty"))]
    if first == "empty":
        files.reverse()
    if route == "together":
        assert complete(client, cid, preview(client, cid, files, scope_bank=None))["stage"] == "done"
    for name, blob in files if route != "together" else ():
        if route == "directory":
            job = complete(client, cid, preview(client, cid, [(name, blob)], scope_bank=None))
        else:
            job = _commit(client, cid, _preview_named(client, cid, name, blob))
        assert job["stage"] == "done", job
    amounts = [flow["amount"] for flow in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]]
    assert amounts == ["12.30"]
