"""Core trace review item 9: a registered historical CSV row on the canvas review.

The repository's legacy-v4 fixture (tests/test_import_integrity.py) recreates a
ready table-v4 session whose source rows are registered as ``csv_record`` with
a physical CSV row number, but without the later member and per-record index.
Logical CSV record 2 (the header is record 1) is SYN-A -> SYN-B, CNY 12.34.

The public flow-source reader reports that row and its downloadable original.
Opening the same flow from the canvas trace review must keep that known
location and the verified original download instead of reporting no location.
"""
from dataclasses import replace

import pytest

from app import analysis_snapshot
from app.services import imports, trace_review
from original_fixtures import overwrite
from test_import_integrity import complete, flows, sources, upload_for_profile

CONTENT = ("交易流水号,交易时间,付款方账号,收款方账号,金额\n"
           "SYN-R9-1,2026-01-02 10:00:00,SYN-A,SYN-B,12.34\n"
           "SYN-R9-2,2026-01-02 11:00:00,SYN-A,SYN-C,5.00\n")


def open_review(client, cid, flow_id):
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": [flow_id]}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    edge, = graph["edges"]
    opened = client.post("/api/context/edge", json={
        "case_id": cid, "source": edge["source"], "target": edge["target"],
        "forward_ids": [str(value) for value in edge["ids"]], "reverse_ids": [],
        "analysis_revision": graph["analysis_revision"], "membership_digest": graph["membership_digest"]})
    assert opened.status_code == 200, opened.text
    return opened.json()["review"]["token"]


def read_original(client, cid, flow_id, token):
    return client.get(f"/api/context/0/record/{flow_id}", params={"case_id": cid},
                      headers={"X-FundsTrace-Review": token})


def reviewed_original(client, cid, flow_id):
    response = read_original(client, cid, flow_id, open_review(client, cid, flow_id))
    assert response.status_code == 200, response.text
    return response.json()


def test_registered_legacy_csv_row_keeps_its_location_in_canvas_review(client, make_case, monkeypatch):
    cid = make_case("Synthetic review 9 legacy CSV row")
    preview = upload_for_profile(client, cid, CONTENT, "legacy-v4", monkeypatch)
    complete(client, cid, preview)
    flow = next(row for row in flows(client, cid) if row["trade_no"] == "SYN-R9-1")
    assert flow["amount"] == "12.34"
    # Precondition through the public source reader: registered row 2, original available.
    registered, = sources(client, cid, flow["id"])
    assert (registered["row_kind"], registered["source_row"], registered["source_available"]) == ("csv_record", 2, True)
    original = client.get(f"/api/v1/cases/{cid}/sources/{registered['source_id']}/file")
    assert original.status_code == 200 and original.content == CONTENT.encode()

    result = reviewed_original(client, cid, flow["id"])
    assert result.get("message") != "这条流水没有已登记的原行位置。"
    located, = result["originals"]
    assert located["source_row"] == 2
    assert located["download_url"] == f"/api/v1/cases/{cid}/sources/{registered['source_id']}/file"
    # Cells may be omitted when the old layout cannot be restored reliably; any
    # cells shown must be the registered row's own values.
    cells = {cell["header"]: cell["value"] for cell in located.get("cells") or []}
    assert not cells or (cells["交易流水号"], cells["金额"]) == ("SYN-R9-1", "12.34")


def located_row(client, cid, monkeypatch, content, trade_no, filename="synthetic.csv"):
    preview = upload_for_profile(client, cid, content, "legacy-v4", monkeypatch, filename)
    complete(client, cid, preview)
    flow = next(row for row in flows(client, cid) if row["trade_no"] == trade_no)
    registered, = sources(client, cid, flow["id"])
    assert registered["row_kind"] == "csv_record"
    result = reviewed_original(client, cid, flow["id"])
    located, = result["originals"]
    return registered, located, result


def test_registered_legacy_csv_row_shows_its_own_cells(client, make_case, monkeypatch):
    cid = make_case("Synthetic review 9 own cells")
    registered, located, result = located_row(client, cid, monkeypatch, CONTENT, "SYN-R9-2")
    assert (registered["source_row"], located["source_row"], result["message"]) == (3, 3, "")
    assert [(cell["column"], cell["header"], cell["value"]) for cell in located["cells"]] == [
        (1, "交易流水号", "SYN-R9-2"), (2, "交易时间", "2026-01-02 11:00:00"), (3, "付款方账号", "SYN-A"),
        (4, "收款方账号", "SYN-C"), (5, "金额", "5.00")]


def test_legacy_csv_rows_are_counted_as_logical_records(client, make_case, monkeypatch):
    # A title record, an empty record and a quoted multiline value precede the row.
    content = ("合成报表标题\n"
               "交易流水号,交易时间,付款方账号,收款方账号,金额,摘要\n"
               "SYN-L9-1,2026-02-02 10:00:00,SYN-A,SYN-B,7.01,\"第一行\n第二行\"\n"
               "\n"
               "SYN-L9-2,2026-02-02 11:00:00,SYN-A,SYN-C,8.02,NA\n")
    cid = make_case("Synthetic review 9 logical records")
    registered, located, _ = located_row(client, cid, monkeypatch, content, "SYN-L9-2")
    # Title 1, header 2, multiline record 3, empty record 4: the row is record 5.
    assert (registered["source_row"], located["source_row"]) == (5, 5)
    cells = {cell["header"]: cell["value"] for cell in located["cells"]}
    assert cells == {"交易流水号": "SYN-L9-2", "交易时间": "2026-02-02 11:00:00", "付款方账号": "SYN-A",
                     "收款方账号": "SYN-C", "金额": "8.02", "摘要": "NA"}


def test_legacy_csv_row_with_an_unrestorable_header_keeps_its_position_and_original(client, make_case, monkeypatch):
    # A repeated column name was renamed by the old reader; cells are not guessed.
    content = ("交易流水号,交易时间,付款方账号,收款方账号,金额,备注,备注\n"
               "SYN-U9-1,2026-03-02 10:00:00,SYN-A,SYN-B,9.03,甲,乙\n")
    cid = make_case("Synthetic review 9 unrestorable header")
    registered, located, result = located_row(client, cid, monkeypatch, content, "SYN-U9-1")
    assert (located["source_row"], located["cells"]) == (2, [])
    assert located["download_url"] == f"/api/v1/cases/{cid}/sources/{registered['source_id']}/file"
    assert "未复原原始单元格" in result["message"]


def test_legacy_csv_row_without_its_original_keeps_only_the_position(client, make_case, monkeypatch):
    cid = make_case("Synthetic review 9 missing original")
    preview = upload_for_profile(client, cid, CONTENT, "legacy-v4", monkeypatch)
    complete(client, cid, preview)
    flow = next(row for row in flows(client, cid) if row["trade_no"] == "SYN-R9-1")
    overwrite(imports._path(preview["import_id"], ".csv"), CONTENT.encode().replace(b"12.34", b"99.99"))
    result = reviewed_original(client, cid, flow["id"])
    located, = result["originals"]
    assert (located["source_row"], located["cells"], located["download_url"]) == (2, [], None)
    assert result["message"] == "原行位置仍可核对，原件字节当前不可用。"


def legacy_flow(client, cid, monkeypatch, trade_no="SYN-R9-1"):
    complete(client, cid, upload_for_profile(client, cid, CONTENT, "legacy-v4", monkeypatch))
    return next(row for row in flows(client, cid) if row["trade_no"] == trade_no)


def test_legacy_csv_row_is_refused_when_the_review_changes_while_the_original_is_read(client, make_case, monkeypatch):
    cid = make_case("Synthetic review 9 changed during read")
    flow = legacy_flow(client, cid, monkeypatch)
    token = open_review(client, cid, flow["id"])
    read_cells = trace_review._legacy_csv_cells

    def changed_meanwhile(stream, locator):
        cells = read_cells(stream, locator)
        assert cells
        analysis_snapshot.invalidate(cid)
        return cells

    monkeypatch.setattr(trace_review, "_legacy_csv_cells", changed_meanwhile)
    response = read_original(client, cid, flow["id"], token)
    assert response.status_code == 409, response.text
    assert "originals" not in response.json()


def test_legacy_csv_row_carries_the_limited_principal_note_in_product_mode(client, make_case, monkeypatch):
    cid = make_case("Synthetic review 9 limited principal")
    flow = legacy_flow(client, cid, monkeypatch)
    token = open_review(client, cid, flow["id"])
    note = "该原行可以回查已记录的往来。先后顺序不足以确定本金归属，本次未核定资金份额。"
    monkeypatch.setitem(trace_review._reviews, token, replace(
        trace_review._reviews[token], limited_principal_targets=frozenset({int(flow["id"])})))
    assert note not in read_original(client, cid, flow["id"], token).json()["message"]
    monkeypatch.setattr(client.app.state, "desktop_model_trial", (None,), raising=False)
    result = read_original(client, cid, flow["id"], token).json()
    assert result["message"] == note and result["originals"][0]["cells"]


@pytest.mark.parametrize("content", [
    CONTENT,
    # A blank registered column name ends the read before any record is opened.
    "交易流水号,交易时间,付款方账号,收款方账号,金额, \nSYN-R9-1,2026-01-02 10:00:00,SYN-A,SYN-B,12.34,合成备注\n",
], ids=["cells", "position-only"])
def test_legacy_csv_original_snapshot_is_closed_after_the_read(client, make_case, monkeypatch, content):
    cid = make_case("Synthetic review 9 closed snapshot")
    complete(client, cid, upload_for_profile(client, cid, content, "legacy-v4", monkeypatch))
    flow = next(row for row in flows(client, cid) if row["trade_no"] == "SYN-R9-1")
    token = open_review(client, cid, flow["id"])
    opened, get_source_file = [], imports.get_source_file

    def remember(case_id, source_id):
        stream, name = get_source_file(case_id, source_id)
        opened.append(stream)
        return stream, name

    monkeypatch.setattr(imports, "get_source_file", remember)
    assert read_original(client, cid, flow["id"], token).status_code == 200
    assert len(opened) == 1 and opened[0].closed


def test_legacy_csv_row_has_no_member_and_only_registered_fields(client, make_case, monkeypatch):
    cid = make_case("Synthetic review 9 member and fields")
    registered, located, _ = located_row(client, cid, monkeypatch, CONTENT, "SYN-R9-1")
    assert located["member_path"] is None and registered["member_path"] is None
    fields = {cell["header"]: cell["fields"] for cell in located["cells"]}
    assert fields["金额"] == ["amount"] and fields["交易流水号"] == ["trade_no"]
    assert not any(field.startswith("_") for values in fields.values() for field in values)


@pytest.mark.parametrize("encoding", ["gbk", "utf-8-sig"])
def test_legacy_csv_row_is_read_in_its_registered_encoding(client, make_case, monkeypatch, encoding):
    cid = make_case(f"Synthetic review 9 {encoding}")
    content = CONTENT.replace("SYN-A,SYN-B", "合成甲,合成乙").encode(encoding)
    registered, located, _ = located_row(client, cid, monkeypatch, content, "SYN-R9-1")
    assert (registered["source_row"], located["source_row"]) == (2, 2)
    assert [(cell["header"], cell["value"]) for cell in located["cells"]] == [
        ("交易流水号", "SYN-R9-1"), ("交易时间", "2026-01-02 10:00:00"), ("付款方账号", "合成甲"),
        ("收款方账号", "合成乙"), ("金额", "12.34")]


def test_legacy_csv_row_under_a_blank_column_name_keeps_its_position_and_original(client, make_case, monkeypatch):
    content = ("交易流水号,交易时间,付款方账号,收款方账号,金额, \n"
               "SYN-B9-1,2026-04-02 10:00:00,SYN-A,SYN-B,6.07,合成备注\n")
    cid = make_case("Synthetic review 9 blank column name")
    registered, located, result = located_row(client, cid, monkeypatch, content, "SYN-B9-1")
    assert (located["source_row"], located["cells"]) == (2, [])
    assert located["download_url"] == f"/api/v1/cases/{cid}/sources/{registered['source_id']}/file"
    assert "未复原原始单元格" in result["message"]


def test_legacy_csv_split_date_and_time_columns_both_carry_the_transaction_time(client, make_case, monkeypatch):
    content = ("交易流水号,交易日期,交易时间,付款方账号,收款方账号,金额\n"
               "SYN-T9-1,2026-05-02,10:11:12,SYN-A,SYN-B,3.21\n")
    cid = make_case("Synthetic review 9 split time")
    registered, located, _ = located_row(client, cid, monkeypatch, content, "SYN-T9-1")
    assert set(registered["mapping"].values()) >= {"交易日期", "交易时间"} and "_time2" in registered["mapping"]
    fields = {cell["header"]: cell["fields"] for cell in located["cells"]}
    assert fields["交易日期"] == ["trade_time"] and fields["交易时间"] == ["trade_time"]
    assert {cell["header"]: cell["value"] for cell in located["cells"]}["交易日期"] == "2026-05-02"


def test_legacy_csv_row_prefers_the_source_whose_original_is_still_retained(client, database, make_case, monkeypatch):
    cid = make_case("Synthetic review 9 retained original first")
    first = upload_for_profile(client, cid, CONTENT, "legacy-v4", monkeypatch)
    complete(client, cid, first)
    second = upload_for_profile(client, cid, CONTENT, "legacy-v4", monkeypatch)
    complete(client, cid, second)
    flow = next(row for row in flows(client, cid) if row["trade_no"] == "SYN-R9-1")
    assert {item["source_id"] for item in sources(client, cid, flow["id"])} == {first["import_id"], second["import_id"]}
    imports._path(first["import_id"], ".csv").unlink()
    database.x("update import_sessions set source_state='cleaned' where import_id=?", [first["import_id"]])
    located, = reviewed_original(client, cid, flow["id"])["originals"]
    assert located["download_url"] == f"/api/v1/cases/{cid}/sources/{second['import_id']}/file"
    assert located["cells"]
