"""Closed, standalone CSV sources register physical evidence without claiming ownership."""
import csv
import io
import json

import pytest

from app import import_preview_cache, table_import
from test_feedback_package import _archive, _members, _mutate
from test_automatic_table_import import preview
from test_feedback_import_api import complete
from test_public_csv_support import reopen

PROFILE = "funds-trace-table-source-auxiliary-v1"
OLD = "funds-trace-table-v69"
HEADERS = [
    ("account", "账户开户名称 开户人证件号码 交易卡号 交易账号 账号开户时间 账户余额 可用余额 币种 开户网点代码 开户网点 账户状态 "
                "钞汇标志名称 开户人证件类型 销户日期 账户类型 开户联系方式 通信地址 联系电话 代理人 代理人电话 备注 开户省份 开户城市 "
                "账号开户银行 客户代码 法人代表 客户工商执照号码 法人代表证件号码 住宅地址 邮政编码 代办人证件号码 邮箱地址 关联资金账户 "
                "地税纳税号 单位电话 代办人证件类型 住宅电话 法人代表证件类型 国税纳税号 单位地址 工作单位 销户网点 最后交易时间 账户销户银行 任务流水号"),
    ("client", "客户名称 证照类型 证照号码 单位地址 联系电话 联系手机 单位电话 住宅电话 工作单位 邮箱地址 代办人姓名 代办人证件类型 "
               "代办人证件号码 国税纳税号 地税纳税号 法人代表 法人代表证件类型 法人代表证件号码 出生日期 户籍地址 客户工商执照号码"),
    ("subaccount", "银行名称 开户账号 子账户账号 余额 可用余额 子账户类别 子账户序号 币种 钞汇标识 账户状态 账户人姓名 账户序号 备注"),
    ("client", "开户名称 证照类型 证照号码 住宅地址 住宅电话"),
    ("client", "开户名称 证照类型 证照号码 联系电话"),
    ("manifest", "任务流水号 银行名称 主体类别 证账号码 账卡号 发送时间 反馈时间 反馈结果 反馈非明细结果 反馈明细结果 入库时间 入库状态 请求单号 查询结果"),
]
VALUES = {"交易账号": "00001234567890123456", "开户账号": "00001234567890123456", "交易卡号": "00000100200",
          "子账户账号": "000009100", "证照号码": "0000045678901234567X", "开户人证件号码": "0000045678901234567X",
          "联系电话": "  00123456  ", "住宅电话": "00009876", "账户余额": "90071992547409.93",
          "余额": "90071992547409.93", "可用余额": "3.10", "币种": "CNY", "备注": '合成,"原格"', "开户网点代码": ""}


def csv_bytes(rows, delimiter=",", encoding="gb18030"):
    stream = io.StringIO(newline="")
    csv.writer(stream, delimiter=delimiter).writerows(rows)
    return stream.getvalue().encode(encoding)


@pytest.mark.parametrize("role,head", HEADERS, ids=[f"{role}-{len(head.split())}" for role, head in HEADERS])
def test_single_auxiliary_lifetime(client, database, make_case, role, head):
    case = make_case("Synthetic auxiliary statement")
    headers = head.split()
    rows = [[VALUES.get(name, f"合成{number}-{index}") for index, name in enumerate(headers)]
            for number in range(18 if len(headers) > 20 else 17)]
    content = csv_bytes([headers, *rows])
    view = preview(client, case, content)
    summary = view["table_summary"]
    assert (summary["profile"], summary["reason_counts"]) == (PROFILE, {"auxiliary_table": len(rows)})
    assert (summary["record_total"], summary["accepted"], summary["currency_totals"]) == (len(rows), 0, {})
    assert view["automatic"] and not view["mapping"] and not view["self_accounts_in_file"]
    [document] = summary["documents"]
    assert document["columns"] == headers and document["header_rows"] == [1]
    assert document["source_rows"] == len(rows) + 1
    source = view["import_id"]
    root = f"/api/v1/cases/{case}"
    base = f"{root}/imports/{source}"
    again = client.post(base + "/preview", json={"mode": "B", "mapping": {}})
    assert again.status_code == 200 and again.json()["table_summary"] == summary
    assert client.post(base + "/commit", json={"mode": "B", "mapping": {}, "mark_accounts": ["00001234567890123456"]}).status_code == 422
    import_preview_cache.discard()
    job = complete(client, case, again.json())
    assert job["stage"] == "done" and job["result"]["ok"] == 0, job
    reopen(database)
    from app.services import upgrade_reread
    [registration] = database.q_raw("select readings_json from import_sources where case_id=? and source_id=?",
                                    [case, source])
    readings = json.loads(registration["readings_json"])
    assert set(readings) == {"posting_identity"}
    assert upgrade_reread.current_readings(PROFILE) == readings
    assert upgrade_reread._candidates(case) == ([], [])
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert upgrade_reread.read_otherwise({}, PROFILE)
    assert upgrade_reread.read_otherwise({"posting_identity": "obsolete"}, PROFILE)
    [leaf] = client.get(base + "/intake").json()["items"]
    assert (leaf["role"], leaf["status"], leaf["auxiliary"]) == (role, "registered", len(rows))
    report = client.get(base + "/review", params={"member_path": "table.csv"}).json()
    assert report["original_error"] is None
    assert [record["source_row"] for record in report["items"]] == list(range(2, len(rows) + 2))
    assert [[cell["value"] for cell in record["original"]] for record in report["items"]] == rows
    assert all(record["flow_id"] is None and record["details"]["source_role"] == role
               and record["details"]["financial_effect"] == "not_a_flow"
               and "resolution_evidence" not in record["details"] for record in report["items"])
    assert client.get(f"{root}/sources/{source}/file").content == content
    assert client.get(root + "/flows").json()["total"] == 0
    assert not client.get(root + "/resolution").json()["entities"]
    other = make_case("Synthetic unrelated case")
    assert client.get(f"/api/v1/cases/{other}/imports/{source}/review", params={"member_path": "table.csv"}).status_code == 404
    batch = job["result"]["batch_id"]
    assert client.delete(f"/api/batches/{batch}", params={"case_id": case}).status_code == 200
    metadata = client.get(f"{root}/sources/{source}/metadata").json()
    assert metadata["withdrawn"] and metadata["active_batch_id"] is None
    assert client.get(f"{root}/sources/{source}/file").content == content


@pytest.mark.parametrize("delimiter,encoding", [(",", "gb18030"), ("\t", "utf-8-sig"), (";", "utf-16"), ("|", "gb18030")])
def test_only_wrong_width_rows_remain_unresolved(client, make_case, delimiter, encoding):
    case = make_case()
    header = ["联系电话", "证照类型", "证照号码", "开户名称"]
    full = ["00123456", "合成,证件", "0000000000123", "合成\r\n名称"]
    rows = [full, full[:-1], [*full, ""], [*full, "多余原格"], full]
    view = preview(client, case, csv_bytes([header, *rows], delimiter, encoding))
    summary = view["table_summary"]
    assert summary["profile"] == PROFILE
    assert summary["reason_counts"] == {"auxiliary_table": 2, "column_count_mismatch": 3}
    assert complete(client, case, view)["stage"] == "done"
    base = f"/api/v1/cases/{case}/imports/{view['import_id']}"
    items = client.get(base + "/review", params={"member_path": "table.csv"}).json()["items"]
    assert [(row["source_row"], row["disposition"]) for row in items] == [
        (2, "auxiliary"), (3, "unresolved"), (4, "unresolved"), (5, "unresolved"), (6, "auxiliary")]
    assert [[cell["value"] for cell in record["original"]] for record in items] == rows
    assert all(record["details"]["financial_effect"] == "undetermined" for record in items[1:4])


@pytest.mark.parametrize("header", [HEADERS[4][1].split(), HEADERS[2][1].split()])
def test_later_transaction_region_still_goes_to_ordinary_reader(client, make_case, header):
    case = make_case()
    transaction = ["交易时间", "付款账号", "收款账号", "交易金额"]
    values = ["2042-01-01 11:30:00", "SYN-A", "SYN-B", "12.34"]
    if "币种" in header:
        transaction.append("交易币种")
        values.append("CNY")
    raw = csv_bytes([header, [VALUES.get(name, "合成") for name in header], transaction, values])
    view = preview(client, case, raw)
    assert view["table_summary"]["profile"] == OLD
    assert view["table_summary"]["currency_totals"] == {"CNY": "12.34"}
    assert complete(client, case, view)["stage"] == "done"
    report = client.get(f"/api/v1/cases/{case}/sources/{view['import_id']}/report").json()
    assert [r["source_row"] for r in report["items"]] == [1, 2, 4]
    assert report["items"][-1]["disposition"] == "imported"
    [flow] = client.get(f"/api/v1/cases/{case}/flows").json()["items"]
    assert (flow["payer_account"], flow["payee_account"], flow["amount"]) == ("SYN-A", "SYN-B", "12.34")


@pytest.mark.parametrize("head", ["开户名称 证照类型 证照号码", "开户名称 证照类型 证照号码 联系电话 联系电话",
                                  "开户名称 证照类型 证照号码 联系电话 其他"])
def test_non_unique_or_incomplete_signature_never_grants_a_role(client, make_case, head):
    header = head.split()
    view = preview(client, make_case(), csv_bytes([header, ["合成"] * len(header)]))
    assert view["table_summary"]["profile"] == OLD
    assert view["table_summary"]["reason_counts"] == {"unknown_table": 2}


def test_ready_old_session_and_old_package_keep_every_original_disposition(client, database, make_case, monkeypatch):
    case = make_case()
    raw = csv_bytes([HEADERS[4][1].split(), ["合成", "证", "000001", "0012345"]])
    # Simulate a ready preview before the standalone source reader was available.
    with monkeypatch.context() as previous:
        previous.setattr(table_import, "standalone_source_auxiliary", lambda *_: None)
        old = preview(client, case, raw)
    assert old["table_summary"]["profile"] == OLD
    assert old["table_summary"]["reason_counts"] == {"unknown_table": 2}
    base = f"/api/v1/cases/{case}/imports/{old['import_id']}"
    again = client.post(base + "/preview", json={"mode": old["mode"], "mapping": old["mapping"]})
    assert again.status_code == 200 and again.json()["table_summary"] == old["table_summary"]
    import_preview_cache.discard()
    job = complete(client, case, again.json())
    assert job["stage"] == "done" and job["result"]["table_summary"]["profile"] == OLD
    new = preview(client, case, raw)
    assert new["table_summary"]["profile"] == PROFILE
    assert complete(client, case, new)["stage"] == "done"
    assert client.get(base).json()["result"] == job["result"]
    package = client.get(f"/api/cases/{case}/export")
    result = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)})
    assert result.status_code == 200, result.text
    restored = result.json()["case_id"]
    assert database.q_raw("""select parser_version,source_row,reason_code from import_sources
        join import_records using(case_id,source_id) where case_id=? order by parser_version,source_row""", [restored]) == [
        {"parser_version": PROFILE, "source_row": 2, "reason_code": "auxiliary_table"},
        {"parser_version": OLD, "source_row": 1, "reason_code": "unknown_table"},
        {"parser_version": OLD, "source_row": 2, "reason_code": "unknown_table"}]
    assert client.get(f"/api/v1/cases/{restored}/flows").json()["total"] == 0


def test_single_auxiliary_package_keeps_failed_width_and_rejects_other_roles(client, database, make_case, tmp_path):
    case = make_case()
    body = ["合成", "证", "000001", "0012345"]
    raw = csv_bytes([HEADERS[4][1].split(), body, body[:-1]])
    view = preview(client, case, raw)
    assert complete(client, case, view)["stage"] == "done"
    package = client.get(f"/api/cases/{case}/export")
    result = client.post("/api/cases/import", files={"file": ("synthetic.fundcase", package.content)})
    assert result.status_code == 200, result.text
    restored = result.json()["case_id"]
    assert database.q_raw("""select source_row,reason_code from import_records where case_id=? order by record_no""",
                          [restored]) == [{"source_row": 2, "reason_code": "auxiliary_table"},
                                         {"source_row": 3, "reason_code": "column_count_mismatch"}]
    before = database.q_raw("select id from cases order by id")
    for table, sql in [
        ("import_sources", "update entries set mode='A'"),
        ("import_members", "update entries set role='table'"),
        ("import_records", """update entries set details_json=json_merge_patch(details_json,'{"source_role":"account"}')
                            where record_no=2"""),
        ("import_records", "update entries set reason_code='row_width' where record_no=2"),
    ]:
        parts = _members(package.content)
        _mutate(parts, table, sql, tmp_path)
        refused = client.post("/api/cases/import", files={"file": ("tampered.fundcase", _archive(parts))})
        assert refused.status_code == 400, (table, sql, refused.text)
    assert database.q_raw("select id from cases order by id") == before


def test_prior_auxiliary_receipt_is_compared_once_and_kept(client, database, make_case, monkeypatch):
    from app.services import upgrade_reread

    cid = make_case("SYN retained metadata")
    head = HEADERS[-2][1].split()
    raw = csv_bytes([head, *[[VALUES.get(k, f"SYN-{j}") for k in head] for j in range(2)]])
    with monkeypatch.context() as prior:
        prior.setattr(upgrade_reread, "REREAD_GENERATION", 15)
        view = preview(client, cid, raw)
        assert view["table_summary"]["profile"] == PROFILE
        assert complete(client, cid, view)["stage"] == "done"
    source = view["import_id"]
    query = "select result_json from import_sessions where case_id=? and import_id=?"
    before = database.q_raw(query, [cid, source])
    assert len(before) == 1 and before[0]["result_json"]
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    reopen(database)
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    assert database.q_raw(query, [cid, source]) == before
    assert client.get(f"/api/v1/cases/{cid}/sources/{source}/file").content == raw
    assert not database.q_raw("select 1 from flows where case_id=?", [cid])
