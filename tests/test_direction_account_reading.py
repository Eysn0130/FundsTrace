"""The direction drawer receives original scalars and verified account spellings separately."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from threading import Event
from zipfile import ZipFile

from openpyxl import Workbook

from app import import_originals
from test_cross_source_support import cold_reopen
from test_flag_inverted_dots import HEADING, _dots, _graph, _graph_edges, _import, _lines, archive
from test_table_xls_reader import workbook_bytes


def _book(*, duplicate=False, biff=False):
    headers = HEADING.strip().split(",") + ["交易对方账号" if duplicate else "备用列"]
    rows = [headers]
    for line_no, line in enumerate(_lines(), 2):
        row = line.split(",")
        row[4] = (123, "0000000")
        row[5] = (500 + line_no, "00000000")
        if not duplicate:
            if line_no == 12:
                row[5] = 512
            if line_no == 13:
                row[5] = ("0000513", "00000000")
        # Even an identical scalar with a mask in another column is not the account.
        row.append((999 if duplicate and line_no == 13 else 500 + line_no, "00000000"))
        rows.append(row)
    if biff:
        return workbook_bytes(rows)
    book = Workbook()
    for n, row in enumerate(rows, 1):
        for i, entry in enumerate(row, 1):
            if isinstance(entry, tuple):
                value, fmt = entry
                book.active.cell(n, i, value).number_format = fmt
            else:
                book.active.cell(n, i, entry)
    stream = BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


def _review(client, case, source, member="worksheets/0001"):
    page = client.get(f"/api/v1/cases/{case}/imports/{source}/review",
                      params={"member_path": member}).raise_for_status().json()
    assert not page["original_error"]
    return {record["source_row"]: record for record in page["items"]}


def _readings(row):
    return {cell["column"]: cell["account_reading"] for cell in row["original"] if "account_reading" in cell}


OWN = {"field": "self_account", "number_format": "0000000", "value": "0000123"}
PEER = {"field": "counter_account", "number_format": "00000000", "value": "00000502"}


def test_review_and_graph_locate_only_the_number_cell_that_supplied_the_endpoint(client, make_case, database, monkeypatch):
    case = make_case()
    preview, job = _import(client, case, "padded.xlsx", _book())
    assert job["result"]["ok"] == 23
    source = preview["import_id"]
    _graph_edges(client, case)
    cold_reopen(database)
    rows = _review(client, case, source)
    assert {n for n, row in rows.items() if _readings(row)} == {2, 12, 13}
    assert _readings(rows[2]) == {5: OWN, 6: PEER}
    assert _readings(rows[12]) == _readings(rows[13]) == {5: OWN}
    assert [rows[n]["original"][5]["value"] for n in (2, 12, 13)] == ["502", "512", "0000513"]
    assert rows[13]["original"][5]["kind"] == "text"
    dots = _dots(_graph(client, case))
    for pair, n in [(("0000123", "00000502"), 2), (("0000123", "512"), 12), (("0000513", "0000123"), 13)]:
        [locator] = dots[pair]["records"]
        [item] = client.get(locator["review_url"]).raise_for_status().json()["items"]
        assert item == rows[n] and item["flow_id"] is None
        cell = item["original"][4]
        assert (cell["column"], cell["header_row"], cell["kind"], cell["value"]) == (5, 1, "number", "123")
    foreign = make_case("SYN-other")
    assert client.get(locator["review_url"].replace(f"/cases/{case}/", f"/cases/{foreign}/")).status_code == 404
    entered, release = Event(), Event()
    original = import_originals.read_cells

    def pause_after_read(*args, **kwargs):
        cells = original(*args, **kwargs)
        entered.set()
        assert release.wait(20)
        return cells

    with ThreadPoolExecutor(1) as pool, monkeypatch.context() as patch:
        patch.setattr(import_originals, "read_cells", pause_after_read)
        pending = pool.submit(_review, client, case, source)
        try:
            assert entered.wait(10)
            client.delete(f"/api/v1/cases/{case}/sources/{source}/operation",
                          params={"expected_batch_id": job["result"]["batch_id"]}).raise_for_status()
        finally:
            release.set()
        assert not _readings(pending.result()[2])
    withdrawn = _review(client, case, source)[2]
    assert withdrawn["original"][4]["value"] == "123" and not _readings(withdrawn)


def test_archive_and_biff_replay_the_member_format_at_physical_coordinates(client, make_case):
    for filename, content, path in [
        ("nested.zip", archive([("before.csv", (HEADING + _lines("SYN-B")[1] + "\n").encode()),
                                ("member.xlsx", _book())]), "member.xlsx/worksheets/0001"),
        ("padded.xls", _book(biff=True), "worksheets/0001"),
    ]:
        case = make_case(filename)
        preview, _ = _import(client, case, filename, content)
        row = _review(client, case, preview["import_id"], path)[2]
        assert row["member_path"] == path and row["flow_id"] is None
        assert _readings(row) == {5: OWN, 6: PEER}
        assert [cell["value"] for cell in row["original"][4:6]] == ["123", "502"]


def test_duplicate_identity_cells_and_conflict(client, make_case):
    case = make_case()
    preview, _ = _import(client, case, "duplicate.xlsx", _book(duplicate=True))
    rows = _review(client, case, preview["import_id"])
    assert _readings(rows[2]) == {5: OWN, 6: PEER, 7: PEER}
    assert rows[13]["disposition"] == "unresolved" and not _readings(rows[13])
    assert [c["value"] for c in rows[13]["original"][5:7]] == ["513", "999"]


def test_xml_scalar_must_itself_be_integral_even_when_the_workbook_reader_rounded_it(client, make_case):
    # These spellings produce the same parsed number. Only one is an
    # integer in the retained XML and can prove the formatted account.
    out = BytesIO()
    with ZipFile(BytesIO(_book())) as source, ZipFile(out, "w") as changed:
        for part in source.infolist():
            data = source.read(part)
            if part.filename == "xl/worksheets/sheet1.xml":
                data = data.replace(b"<v>123</v>", b"<v>123.000000000000001</v>", 1)
                data = data.replace(b"<v>502</v>", b"<v>502.00</v>", 1)
            changed.writestr(part, data)
    case = make_case()
    preview, _ = _import(client, case, "scalars.xlsx", out.getvalue())
    row = _review(client, case, preview["import_id"])[2]
    assert json.loads(row["details"]["source_ledger_evidence"])["row"]["self_account"] == "0000123"
    assert [cell["value"] for cell in row["original"][4:6]] == ["123.000000000000001", "502.00"]
    assert _readings(row) == {6: PEER}


def test_mismatched_or_missing_registration_keeps_raw_cells_only(client, make_case, database):
    case = make_case()
    preview, _ = _import(client, case, "frozen.xlsx", _book())
    source = preview["import_id"]
    [request] = database.q_raw("select request_json,result_json from import_sessions where import_id=?", [source])
    assert _readings(_review(client, case, source)[2]) == {5: OWN, 6: PEER}
    # Simulate a v8 journal. The numeric-account rule and physical
    # workbook reader are unchanged; the old receipt remains unchanged.
    previous = json.loads(request["request_json"])
    previous["_readings"]["amount_sign"] = 8
    receipt = json.loads(request["result_json"])
    receipt["readings"]["amount_sign"] = "amount-sign-reading-v8"
    database.x("update import_sessions set request_json=?,result_json=? where import_id=?",
               [json.dumps(previous), json.dumps(receipt), source])
    database.x("update import_sources set readings_json=? where source_id=?", [json.dumps(receipt["readings"]), source])
    cold_reopen(database)
    assert _readings(_review(client, case, source)[2]) == {5: OWN, 6: PEER}
    # A different physical column with the same raw number cannot take over.
    database.x("update import_identity_cells set account_column=7 where source_id=? and record_no=1 and side='counter'", [source])
    assert _readings(_review(client, case, source)[2]) == {5: OWN}
    previous.pop("_reading")
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(previous), source])
    old = _review(client, case, source)[2]
    assert not _readings(old) and old["original"][4]["value"] == "123"
