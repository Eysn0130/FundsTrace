"""Literal TAB expressions in unnamed slots never supply financial data."""
import builtins
import csv
import io
import json

import pytest

from app import import_preview_cache, table_import, table_structure_reading
from test_api_v1 import poll
from test_automatic_table_import import preview
from test_cases import exported, import_package


def _rows():
    header = ["交易时间", "本方账号", "", "对方账号", "收付标志", "交易金额", "余额", "", "备注", ""]
    records = [[f"2042-02-03 08:10:0{n}", "SYN-A", '_SYN.MAP(SYN_LOOKUP(A1:B2,2),"SYN,原文","")',
                f"SYN-B{n}", "出", "1.37", "100.00", '_SYN.LABEL("SYN 说明",1)', "  SYN 文本  ", ""]
               for n in range(1, 4)]
    records[-1] = records[-1][:-2]
    return [header, *records]


def _raw(rows):
    return ("\r\n".join("\t".join(row) for row in rows) + "\r\n").encode()


@pytest.mark.parametrize("short", [2, 1, 0])
def test_a_call_under_no_heading_keeps_no_row_out(client, make_case, short):
    rows = _rows()
    rows[-1] = (rows[-1] + ["  SYN 文本  ", ""])[:10 - short]
    case = make_case(f"SYN calls {short}")
    ready = preview(client, case, _raw(rows), "SYN-text.csv")
    assert ready["automatic"] is True and ready["table_summary"]["accepted"] == 3
    base = f"/api/v1/cases/{case}"
    body = {"mode": ready["mode"], "mapping": ready["mapping"], "mark_accounts": []}
    if review := ready.get("ready_evidence") or ready.get("layout_review"):
        body["ready_revision"] = review["revision"]
    client.post(f"{base}/imports/{ready['import_id']}/commit", json=body).raise_for_status()
    assert poll(client, case, ready["import_id"])["result"]["ok"] == 3
    flows = client.get(base + "/flows").raise_for_status().json()["items"]
    assert [flow["amount"] for flow in flows] == ["1.37"] * 3 and not any("_SYN" in json.dumps(
        {name: value for name, value in flow.items() if name != "raw"}, ensure_ascii=False) for flow in flows)


@pytest.mark.parametrize("column,cell", [(8, '_SYN.LABEL("a")'), (2, '"SYN'), (2, 'SYN "x"')])
def test_a_quote_anywhere_else_still_damages_the_table(column, cell):
    rows = _rows()
    rows[1][column] = cell
    with pytest.raises(table_import.TableImportError):
        table_import.parse(_raw(rows), suffix=".csv", _structure_reading=True)


def test_literal_tab_is_only_a_physical_source(client, database, make_case, tmp_path, monkeypatch):
    # Before v14.
    monkeypatch.setattr(table_import, "_quotes_in_calls_only", lambda *_: False)
    rows = _rows()
    sentinel = tmp_path / "SYN-must-not-be-created"
    monkeypatch.setattr(table_import, "_SYN", builtins, raising=False)
    for row in rows[1:]:
        row[7] = f'_SYN.open("{sentinel.as_posix()}","x")'
    raw = _raw(rows)
    cid = make_case("SYN literal TAB")
    ready = preview(client, cid, raw, "SYN-text.csv")
    assert ready["automatic"] is False and ready["mapping"] == {}
    summary = ready["table_summary"]
    assert summary["profile"] == "funds-trace-table-v165"
    assert summary["accepted"] == 0 and summary["reason_counts"] == {"csv_physical_source_only": 3}
    base = f"/api/v1/cases/{cid}"
    iid = ready["import_id"]
    job = f"{base}/imports/{iid}"
    layout = ready["layout_review"]
    page = client.post(job + "/layout-review", json={"revision": layout["revision"], "member_path": "table.csv",
                       "row_start": 1, "column_start": 1}).raise_for_status().json()
    assert [[cell["value"] for cell in row["cells"]] for row in page["rows"]] == rows
    foreign = make_case("SYN foreign")
    assert client.get(f"/api/v1/cases/{foreign}/imports/{iid}").status_code == 404

    request = {"mode": "B", "mapping": {}, "ready_revision": layout["revision"]}
    for extra in ({"mapping": {"amount": "交易金额"}}, {"mark_accounts": ["SYN-A"]},
                  {"self_accounts": ["SYN-A"]}, {"mode": "A"}):
        rejected = client.post(job + "/commit", json={**request, **extra})
        assert rejected.status_code == 422 and rejected.json()["error"]["code"] == "csv_physical_source_only"
    assert client.post(job + "/preview", json={**request, "mapping": {"self_account": "本方账号"}}).status_code == 422
    apply = {"revision": layout["revision"], "confirmed": True, "regions": [{
        "member_path": "table.csv", "header_row": 1, "last_row": 4, "mode": "B",
        "mapping": {"trade_time": 1, "self_account": 2, "direction": 5, "amount": 6}}]}
    assert client.post(job + "/layout-review/apply", json=apply).status_code == 422
    repeated = client.post(job + "/preview", json=request).raise_for_status().json()
    assert repeated["table_summary"] == summary and repeated["automatic"] is False
    request["ready_revision"] = repeated["layout_review"]["revision"]
    assert client.post(job + "/commit", json={**request, "ready_revision": "0" * 32}).status_code == 409
    import_preview_cache.discard(iid)
    assert client.post(job + "/commit", json=request).raise_for_status().json()["started"] is True
    end = poll(client, cid, iid)
    assert end["stage"] == "done" and end["result"]["ok"] == 0, end
    assert client.post(job + "/commit", json=request).raise_for_status().json()["started"] is False
    with database._lock:
        database._con.close()
        database._con = None
    review = client.get(job + "/review", params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()
    items = review["items"]
    assert [item["source_row"] for item in items] == [2, 3, 4]
    for item, expected in zip(items, rows[1:], strict=True):
        assert item["disposition"] == "unresolved" and item["flow_id"] is None
        assert [(cell["column"], cell["value"]) for cell in item["original"]] == list(enumerate(expected, 1))
        assert all(not cell["fields"] and cell["kind"] == "text" for cell in item["original"])
    assert client.get(base + "/flows").raise_for_status().json()["total"] == 0
    restored = import_package(client, exported(client, cid)).raise_for_status().json()["case_id"]
    assert client.get(f"/api/v1/cases/{restored}/flows").raise_for_status().json()["total"] == 0
    assert database.q_raw("""select source_row from import_records where case_id=? and disposition='unresolved'
                             order by source_row""", [restored]) == [{"source_row": n} for n in (2, 3, 4)]
    [restored_op] = database.q_raw("select source_id, batch_id from import_source_operations where case_id=? and active",
                                   [restored])
    restored_source = f"/api/v1/cases/{restored}/sources/{restored_op['source_id']}"
    assert client.get(restored_source + "/file").status_code == 404
    # Packages retain the batch and source log, never the local upload or its operation endpoint.
    assert client.delete(restored_source + "/operation",
                         params={"expected_batch_id": str(restored_op["batch_id"])}).status_code == 404
    assert client.delete(f"/api/batches/{restored_op['batch_id']}", params={"case_id": restored}).status_code == 200
    assert not database.q_raw("select 1 from import_source_operations where case_id=? and active", [restored])
    source = f"{base}/sources/{iid}"
    assert client.delete(source + "/operation", params={"expected_batch_id": end["result"]["batch_id"]}).status_code == 200
    assert client.get(source + "/file").content == raw
    assert not sentinel.exists()


@pytest.mark.parametrize("change", ["unclosed", "bad_quote", "named", "changed", "separator", "formula", "broken_call",
                                     "non_call", "shift", "second_header", "headerless", "middle_short", "full",
                                     "overlong", "too_many", "multiline", "page_too_large"])
def test_literal_tab_does_not_rescue_unsafe_or_unproved_input(change):
    rows = _rows()
    if change == "unclosed":
        rows[2][2] = '_SYN.MAP("bad)'
    elif change == "bad_quote":
        rows[2][8] = 'bad"text'
    elif change == "named":
        rows[0][2] = "SYN 说明"
    elif change == "changed":
        rows[2][2] = '_SYN.OTHER("SYN")'
    elif change == "separator":
        rows[0][8] = "SYN,other"
    elif change in {"formula", "broken_call", "non_call"}:
        for row in rows[1:]:
            row[2] = {"formula": '=_SYN.RUN("SYN")', "broken_call": '_SYN.RUN("a"))(', "non_call": 'x"y"'}[change]
    elif change == "shift":
        rows[-1].pop(1)
    elif change == "second_header":
        rows[2] = rows[0].copy()
    elif change == "headerless":
        rows[0] = rows[1].copy()
    elif change == "middle_short":
        rows[1].pop()
    elif change == "full":
        rows[-1].extend(["SYN", ""])
    elif change == "overlong":
        rows[1][8] = "SYN" * 5500
    elif change == "too_many":
        rows = [rows[0], *([rows[1]] * 255), rows[-1]]
    elif change == "page_too_large":
        rows[1][8] = "合" * 16000
        rows = [rows[0], *([rows[1]] * 45), rows[-1]]
    elif change == "multiline":
        for row in rows[1:]:
            row[2] = '_SYN.CALL("SYN\ncontinued")'
    raw = _raw(rows)
    options = {"suffix": ".csv", "_auto_event_profile": True, "_retain_physical_csv": True, "_ordinary_source_posting": True}
    if change in {"changed", "separator", "second_header", "middle_short", "full", "overlong", "too_many", "page_too_large"}:
        # Every quote still stands in a call under no heading: from v14 on an ordinary table, not a source kept beside.
        plan = table_import.parse(raw, **options, _structure_reading=True)
        assert plan["rows"] and {(str(row["amount"]), row["payer_account"]) for row in plan["rows"]} == {("1.37", "SYN-A")}
        with table_structure_reading.reading(12):
            assert not table_import._quotes_in_calls_only(raw.decode(), table_import.VOUCHER_REFERENCE_PROFILE)
    else:
        with pytest.raises(table_import.TableImportError):
            table_import.parse(raw, **options, _structure_reading=True)
    with pytest.raises(table_import.TableImportError):
        table_import.parse(raw, suffix=".csv", profile=table_import.CSV_PHYSICAL_SOURCE_PROFILE)


@pytest.mark.parametrize("name", ["SYN", "SYN.CALL", "_SYN..CALL", "_SYN.CALL.EXTRA", "_SYN.1CALL", "=_SYN.CALL"])
def test_a_different_expression_does_not_define_a_literal_tab(name):
    rows = _rows()
    for row in rows[1:]:
        row[7] = f'{name}("SYN")'
    with pytest.raises(table_import.TableImportError):
        table_import.parse(_raw(rows), suffix=".tsv", _auto_event_profile=True, _retain_physical_csv=True,
                           _ordinary_source_posting=True, _structure_reading=True)


def test_headerless_rectangular_alternatives_stay_rejected(client, make_case):
    raw = _raw([[f"SYN-{i}", "出", "8.00", f"2042-01-0{i} 09:00:00", "SYN,a,b", "SYN"] for i in (1, 2, 3)])
    cid = make_case("SYN ambiguous")
    result = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("SYN.csv", raw)})
    assert result.status_code == 400 and result.json()["error"]["code"] == "invalid_table_file"
    assert "分隔符存在歧义" in result.text


def test_quote_aware_csv_and_other_readers_keep_their_rules(monkeypatch):
    rows = _rows()
    with pytest.raises(table_import.TableImportError):
        table_import.parse(_raw(rows), suffix=".csv", _auto_event_profile=True)
    with pytest.raises(table_import.TableImportError):
        table_import.parse(_raw(rows), suffix=".csv", profile=table_import.CSV_SOURCE_COLUMN_PROFILE)
    # The frozen quote-aware physical reader treats these tabs as one field.
    rows[1][8] = "SYN" + "\t" * (table_import.MAX_COLUMNS + 1)
    stream = io.StringIO(newline="")
    csv.writer(stream, delimiter="\t").writerows(rows)
    saved = table_import.parse(stream.getvalue().encode(), suffix=".csv", profile=table_import.CSV_PHYSICAL_SOURCE_PROFILE)
    assert not saved["rows"] and len(saved["records"]) == 3
    ordinary = {"suffix": ".csv", "_auto_event_profile": True, "_retain_physical_csv": True,
                "_ordinary_source_posting": True, "_structure_reading": True}
    plan = table_import.parse(stream.getvalue().encode(), **ordinary)
    # The last record, short of a column that is written above, counts with its question: the balances do not go on (F84).
    assert len(plan["rows"]) == 3
    assert [json.loads(record["details"]["cut_tail_question"])["doubts"] for record in plan["records"]
            if record["source_row"] == 4] == [["balance"]]
    monkeypatch.setattr(table_structure_reading, "cut_tails_and_twin_headings", lambda: False)
    plan = table_import.parse(stream.getvalue().encode(), **ordinary)
    assert plan["profile"] == table_import.CSV_REPORTED_DIRECTION_ROWS_PROFILE and not plan["rows"]
