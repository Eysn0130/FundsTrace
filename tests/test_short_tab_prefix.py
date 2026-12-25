"""Only intact records of an ordinary TAB ledger can survive a shortened last record.

This is the reading of table-structure-reading-v10 and before, which its sources keep.
From v11 on such a file is read as the table it was cut from (F84,
test_cut_tails_and_twin_headings.py, which runs the same cases).
"""
import csv
import io

import pytest

from app import table_import as table
from app import import_preview_cache, table_structure_reading
from test_api_v1 import poll
from test_automatic_table_import import preview
from test_retained_csv_tail import optional_metadata_source

PROFILE = "funds-trace-table-short-tab-prefix-v1"


def encoded(rows, delimiter="\t"):
    stream = io.StringIO(newline="")
    csv.writer(stream, delimiter=delimiter).writerows(rows)
    return stream.getvalue().encode()


def split_clock():
    header = "交易流水号 交易日期 交易时间 本方账号 本方户名 收付标志 交易金额 交易余额 币种 对方账号 对方户名 摘要 交易网点名称 日志号 交易IP地址 MAC地址".split()
    data = [[f"SYN-{i:03}", "20420203", clock, "0000010", "合成甲", side, amount, balance, "CNY",
             f"000002{i}", "合成乙", "转账", "合成网点", f"SYN-T{i:03}", "", ""]
            for i, (clock, side, amount, balance) in enumerate([
                ("09:00:01", "进", "20.00", "100.00"), ("10:00:02", "出", "0.01", "99.99"),
                ("11:00:03", "进", "4.03", "104.02"), ("11:59:00", "出", "99.99", "4.03")], 1)]
    data[-1] = data[-1][:-2]
    return [header, *data]


@pytest.fixture(autouse=True)
def before_cut_tails(monkeypatch):
    monkeypatch.setattr(table_structure_reading, "cut_tails_and_twin_headings", lambda: False)


@pytest.mark.parametrize("suffix", [".csv", ".txt", ".tsv"])
def test_intact_prefix_requires_confirmation_and_retains_physical_short_row(
        client, database, make_case, suffix):
    cid = make_case("SYN original short record")
    rows = split_clock()
    raw = encoded(rows)
    ready = preview(client, cid, raw, "SYN-short" + suffix)
    assert ready["table_summary"]["profile"] == PROFILE
    assert ready["automatic"] is False
    assert ready["table_summary"]["reason_counts"] == {"transaction_valid": 3, "csv_tail_incomplete_record": 1}
    base = f"/api/v1/cases/{cid}"
    job = base + f"/imports/{ready['import_id']}"
    body = {"mode": ready["mode"], "mapping": ready["mapping"], "mark_accounts": []}
    assert client.post(job + "/commit", json=body).status_code == 409
    assert client.get(base + "/flows").json()["total"] == 0
    body["ready_revision"] = (ready.get("ready_evidence") or ready["layout_review"])["revision"]
    recheck = {key: body[key] for key in ("mode", "mapping", "ready_revision")}
    wrong = client.post(job + "/preview", json={**recheck, "mapping": {"amount": "交易余额"}})
    assert wrong.status_code == 422 and wrong.json()["error"]["code"] == "invalid_mapping"
    response = client.post(job + "/preview", json=recheck)
    assert response.status_code == 200, response.text
    again = response.json()
    assert again["automatic"] is False and again["mapping"] == ready["mapping"]
    assert again["table_summary"]["reason_counts"] == ready["table_summary"]["reason_counts"]
    body["ready_revision"] = (again.get("ready_evidence") or again["layout_review"])["revision"]
    assert client.post(job + "/commit", json={**body, "ready_revision": "0" * 32}).status_code == 409
    import_preview_cache.discard(ready["import_id"])
    assert client.post(job + "/commit", json=body).status_code == 200
    result = poll(client, cid, ready["import_id"])
    assert result["stage"] == "done" and result["result"]["ok"] == 3, result
    with database._lock:
        database._con.close()
        database._con = None
    items = client.get(job + "/review", params={"member_path": "table.csv", "view": "all"}).raise_for_status().json()["items"]
    assert [[cell["value"] for cell in item["original"]] for item in items] == rows[1:]
    assert [row["source_row"] for row in items] == [2, 3, 4, 5]
    assert [bool(row["flow_id"]) for row in items] == [True, True, True, False]
    assert items[-1]["reason_code"] == "csv_tail_incomplete_record"
    assert database.q_raw("""select source_row,column_index,literal from source_number_cells
        where case_id=? and source_id=? and heading='日志号' order by source_row""",
        [cid, ready["import_id"]]) == [
        {"source_row": i + 1, "column_index": 14, "literal": f"SYN-T{i:03}"} for i in range(1, 4)]
    active = client.get(base + "/flows", params={"granularity": "observations"}).raise_for_status().json()["items"]
    assert sorted(row["trade_no"] for row in active) == ["SYN-001", "SYN-002", "SYN-003"]
    assert {(row["trade_time"], row["raw_payer_account"], row["raw_payee_account"], row["amount"], row["balance"])
            for row in active} == {
        ("2042-02-03 09:00:01", "0000021", "0000010", "20.00", "100.00"),
        ("2042-02-03 10:00:02", "0000010", "0000022", "0.01", "99.99"),
        ("2042-02-03 11:00:03", "0000023", "0000010", "4.03", "104.02")}
    pack = client.get(f"/api/cases/{cid}/export").raise_for_status().content
    restored = client.post("/api/cases/import", files={"file": ("SYN.fundcase", pack)}).raise_for_status().json()["case_id"]
    assert client.get(f"/api/v1/cases/{restored}/flows").json()["total"] == 3
    source = f"{base}/sources/{ready['import_id']}"
    assert client.delete(source + "/operation", params={"expected_batch_id": result["result"]["batch_id"]}).status_code == 200
    assert client.get(base + "/flows").json()["total"] == 0
    assert client.get(source + "/file").content == raw


def test_existing_optional_tail_and_physical_receipts_keep_their_own_readings(client, make_case):
    raw, _ = optional_metadata_source()
    ready = preview(client, make_case(), raw)
    assert ready["table_summary"]["profile"] == PROFILE
    assert ready["table_summary"]["reason_counts"] == {"transaction_valid": 2, "csv_tail_incomplete_record": 1}
    assert ready["automatic"] is False
    legacy = table.parse(raw, suffix=".csv", profile=table.CSV_TAIL_METADATA_PROFILE)
    assert len(legacy["rows"]) == 3
    frozen = table.parse(raw, suffix=".csv", profile=table.CSV_REPORTED_DIRECTION_ROWS_PROFILE)
    assert not frozen["rows"] and frozen["profile"] == table.CSV_REPORTED_DIRECTION_ROWS_PROFILE
    with pytest.raises(table.TableImportError):
        table.parse(raw, suffix=".tsv", profile=table.CSV_TAIL_METADATA_PROFILE)
    with pytest.raises(table.TableImportError):
        table.parse(raw, suffix=".csv", profile=PROFILE, _ordinary_source_posting=True, mapping={"amount": "币种"})


@pytest.mark.parametrize("zipped", [True, False])
def test_no_short_tab_profile_inside_archive_or_directory(client, make_case, zipped):
    from test_folder_evidence import preview as folder_preview

    cid = make_case("SYN directory")
    value = folder_preview(client, cid, [("SYN-raw.csv", encoded(split_clock()))], zipped=zipped, scope_bank=None)
    assert value["table_summary"]["profile"].startswith("funds-trace-table-archive-")
    assert value["table_summary"]["accepted"] == 0
    assert "csv_tail_incomplete_record" not in value["table_summary"]["reason_counts"]


@pytest.mark.parametrize("number,column,text", [
    (number, column, text) for number in (2, -1) for column in (11, 12) for text in (
        "本表收付标志为对方视角", "本表交易金额单位为万元", "所有金额均以分列示", "本表交易仅为银行受理回执，不作为转账到账依据",
        "付款账号仅供查询", "负数表示收入", "已冲正", "192.0.2.2", "123", "")] + [(-1, -1, "192.0.2.2"), (-1, -1, "")])
def test_what_a_transaction_notes_changes_no_complete_row(number, column, text):
    """The three complete rows count alike whatever a note, a branch or the unread last row holds."""
    rows = split_clock()
    rows[number][column] = text
    plan = table.parse(encoded(rows), suffix=".csv", _auto_event_profile=True, _retain_physical_csv=True,
                       _ordinary_source_posting=True, _structure_reading=True)
    assert plan["profile"] == PROFILE
    assert [(str(row["amount"]), row["payer_account"], row["payee_account"]) for row in plan["rows"]] == [
        ("20.00", "0000021", "0000010"), ("0.01", "0000010", "0000022"), ("4.03", "0000023", "0000010")]


CASES = [
    "amount_unit", "two_amounts", "two_times", "query_account",
    "nonblank_suffix", "interior_gap", "second_header", "misaligned_tail", "wrong_currency",
    "wrong_direction", "lost_metadata", "competing_columns", "other_delimiter",
    "wrong_account", "double_direction", "omitted_clock", "wrong_status",
    "swapped_clock", "shifted_name", "alternative", "query_name", "rival_account", "foreign_currency",
]


def cut_case(case):
    """(rows, delimiter) of a table whose last record is two cells short, varied by ``case``."""
    rows = split_clock()
    delimiter = "\t"
    if case == "amount_unit":
        rows[0][6] = "交易金额(分)"
    elif case == "two_amounts":
        rows[0][12] = "发生金额"
    elif case == "two_times":
        rows[0][12] = "交易时刻"
    elif case == "query_account":
        rows[0][3] = "查询账号"
    elif case == "nonblank_suffix":
        rows[1][-1] = "00:aa:bb:cc:dd:ee"
    elif case == "interior_gap":
        rows[2].pop()
    elif case == "second_header":
        rows[2] = rows[0].copy()
    elif case == "misaligned_tail":
        rows[-1].pop(5)
        rows[-1].append("SYN-T")
    elif case == "wrong_currency":
        rows[2][8] = "SYN-UNKNOWN1"
    elif case == "wrong_direction":
        rows[2][5] = "未知"
    elif case == "lost_metadata":
        rows[0][-1] = "金额单位"
    elif case == "competing_columns":
        rows[0][12] = "对方账号2"
    elif case == "other_delimiter":
        delimiter = ","
    elif case == "wrong_account":
        rows[2][9] = "暂无"
    elif case == "double_direction":
        rows[0][12] = "收支方向"
    elif case == "omitted_clock":
        rows[-1][2] = ""
    elif case == "wrong_status":
        rows[0][12] = "交易状态"
    elif case == "swapped_clock":
        rows[2][1], rows[2][2] = rows[2][2], rows[2][1]
    elif case == "shifted_name":
        rows[2][9], rows[2][10] = rows[2][10], rows[2][9]
    elif case == "alternative":
        rows[0][12] = "入/出"
    elif case == "query_name":
        rows[0][12] = "查询对象名称"
    elif case == "rival_account":
        rows[0][12] = "原账户2"
    elif case == "foreign_currency":
        rows[0][12] = "second_currency"
    return rows, delimiter


@pytest.mark.parametrize("case", CASES)
def test_scope_conflict_or_unproved_cells_never_use_the_prefix_profile(case):
    rows, delimiter = cut_case(case)
    raw = encoded(rows, delimiter)
    with pytest.raises(table.TableImportError):
        table.parse(raw, suffix=".csv", profile=PROFILE, _ordinary_source_posting=True)
    plan = table.parse(raw, suffix=".csv", _auto_event_profile=True, _retain_physical_csv=True,
                       _ordinary_source_posting=True, _structure_reading=True)
    assert plan["profile"] != PROFILE
    assert not plan["rows"]


def test_short_tab_package_cannot_relocate_or_relabel_the_missing_record(
        client, database, make_case, tmp_path):
    from test_cases import archive_of, exported, import_package, members, rewrite_parquet
    from test_folder_evidence import complete

    cid = make_case("SYN short TAB package")
    ready = preview(client, cid, encoded(split_clock()), "SYN-original.tsv")
    assert complete(client, cid, ready, ready=True)["result"]["ok"] == 3
    bundle = exported(client, cid)
    before = database.q_raw("select id,name from cases order by id")
    for name, command in (
        ("source_number_cells", "update rows set source_row=5 where source_row=4"),
        ("source_number_cells", "update rows set header_row=2 where source_row=4"),
        ("source_number_cells", "update rows set column_index=header_width where source_row=4"),
        ("source_number_cells", "update rows set header_width=header_width+1 where source_row=4"),
        ("import_sources", "update rows set mode='A'"),
        ("import_sources", "update rows set mapping_json='{}'"),
        ("import_sources", "update rows set filename='changed.xlsx',sheet='workbook'"),
        ("import_records", "update rows set reason_code='row_width' where record_no=4"),
        ("import_records", "update rows set source_row=1 where record_no=4"),
        ("import_records", """update rows set details_json=json_merge_patch(details_json,'{"source_row":"3"}')
            where record_no=4"""),
        ("import_records", """update rows set details_json=json_merge_patch(details_json,'{"financial_effect":"counted"}')
            where record_no=4"""),
    ):
        entries = members(bundle)
        rewrite_parquet(entries, name, command, tmp_path)
        response = import_package(client, archive_of(entries))
        assert response.status_code == 400, (command, response.text)
        assert database.q_raw("select id,name from cases order by id") == before


@pytest.mark.parametrize("heading,value", [
    ("unit", "万元"), ("units", "分"), ("计量尺度", "万元"), ("计价尺度", "角"),
    ("计量口径", "万元"), ("币别依原表", "USD"), ("SYN-unknown", "other"),
])
def test_unknown_metadata_cannot_hide_a_scale_or_another_currency(client, make_case, heading, value):
    rows = split_clock()
    rows[0][12] = heading
    for row in rows[1:]:
        row[12] = value
    view = preview(client, make_case(), encoded(rows), "SYN-meta.tsv")
    assert view["table_summary"]["profile"] != PROFILE
    assert view["table_summary"]["accepted"] == 0


@pytest.mark.parametrize("column", [6, 7])
def test_currency_decoration_on_a_numeric_column_stops_prefix_admission(client, make_case, column):
    rows = split_clock()
    for row in rows[1:]:
        row[8] = "USD"
    rows[1][column] = "￥" + rows[1][column]
    view = preview(client, make_case(), encoded(rows), "SYN-decoration.tsv")
    assert view["table_summary"]["profile"] != PROFILE
    assert view["table_summary"]["accepted"] == 0
