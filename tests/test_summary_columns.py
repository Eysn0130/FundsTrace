"""Every summary-like column of a row reaches its summary, whichever way the import is confirmed.

Maintainer list F54 (2026-12-04): with 摘要 and 备注 both present, the preview
and a commit carrying the layout revision (as the workspace sends it) left
the summary empty, while a commit without the revision joined them. 摘要,
备注, 附言, 用途, 交易说明 and 备注1/备注2 are joined with "；" in their column
order; each source column stays traceable, and the preview shows the value
the commit books. The revision locks the layout, not where fields go.
"""
import io
import json
import time

import pytest
from openpyxl import Workbook


def _case(client, name):
    response = client.post("/api/v1/cases", json={"name": name})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _workbook(rows):
    book = Workbook()
    book.active.title = "交易明细"
    for row in rows:
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def _import(client, cid, rows, *, with_revision):
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("statement.xlsx", _workbook(rows))})
    assert response.status_code == 200, response.text
    view = response.json()
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    ready = view.get("ready_evidence") or view.get("layout_review")
    if with_revision:
        assert ready, view
        body["ready_revision"] = ready["revision"]
    assert client.post(base + "/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", job
    return view, job


def _summaries(client, cid):
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]
    return {item["trade_no"] or item["trade_time"]: item["summary"] for item in items}


DEBIT_CREDIT = [  # 摘要 and 备注 beside a debit/credit statement
    ["账号", "交易时间", "借方发生额", "贷方发生额", "余额", "对方户名", "对方账号", "对方开户机构", "记账日期", "摘要", "备注", "币种"],
    ["SYN-OWN-01", "2031-06-03 08:14:30", "0.00", "87.31", "287.31", "虚构乙户", "SYN-PEER-02", "虚构乙行", "2031-06-03",
     "虚构收入", "演示", "人民币"],
    ["SYN-OWN-01", "2031-06-04 14:55:13", "46.12", "0.00", "241.19", "虚构乙户", "SYN-PEER-02", "虚构乙行", "2031-06-04",
     "虚构支出", "演示", "人民币"]]


def _split(first, second):
    return [
        ["本方账号", "交易日期", "收入金额", "支出金额", "交易流水号", first, second, "账户余额", "对方账户", "对方账户名称"],
        ["SYN-OWN-01", "2031-06-03", "87.31", None, "SYN-P1", "合成用途甲", "合成附注甲", "287.31", "SYN-PEER-02", "虚构乙户"],
        ["SYN-OWN-01", "2031-06-04", None, "46.12", "SYN-P2", "合成用途乙", "合成附注乙", "241.19", "SYN-PEER-02", "虚构乙户"]]


@pytest.mark.parametrize("with_revision", [True, False])
@pytest.mark.parametrize("rows,expected", [
    (DEBIT_CREDIT, {"2031-06-03 08:14:30": "虚构收入；演示", "2031-06-04 14:55:13": "虚构支出；演示"}),
    (_split("摘要", "备注"), {"SYN-P1": "合成用途甲；合成附注甲", "SYN-P2": "合成用途乙；合成附注乙"}),
    (_split("备注1", "备注2"), {"SYN-P1": "合成用途甲；合成附注甲", "SYN-P2": "合成用途乙；合成附注乙"}),
    (_split("用途", "附言"), {"SYN-P1": "合成用途甲；合成附注甲", "SYN-P2": "合成用途乙；合成附注乙"}),
    (_split("交易说明", "备注"), {"SYN-P1": "合成用途甲；合成附注甲", "SYN-P2": "合成用途乙；合成附注乙"}),
], ids=["debit-credit", "summary-remark", "remark1-remark2", "purpose-postscript", "description-remark"])
def test_summary_columns_are_joined_in_preview_and_either_commit(client, rows, expected, with_revision):
    cid = _case(client, f"Synthetic summary columns {rows[0][5]} {with_revision}")
    view, job = _import(client, cid, rows, with_revision=with_revision)
    assert sorted(row["summary"] for row in view["preview"]) == sorted(expected.values())
    assert _summaries(client, cid) == expected
    # Each source column of the summary stays traceable on the record.
    if with_revision:
        [document] = job["result"]["table_summary"]["documents"]
        records = client.get(f"/api/v1/cases/{cid}/imports/{job['import_id']}/records",
                             params={"member_path": document["member_path"], "page_size": 10}).json()["items"]
        columns = [index + 1 for index, heading in enumerate(rows[0])
                   if heading in {"摘要", "备注", "备注1", "备注2", "用途", "附言", "交易说明"}]
        for record in records:
            bindings = json.loads(record["details"]["source_text_bindings"])
            assert bindings["fields"]["summary"] == [[column, "rule"] for column in columns]


def test_a_blank_or_repeated_summary_cell_adds_nothing(client):
    rows = _split("摘要", "备注")
    rows[1][6] = ""
    rows[2][6] = "合成用途乙"
    cid = _case(client, "Synthetic blank or repeated summary")
    view, _ = _import(client, cid, rows, with_revision=True)
    assert _summaries(client, cid) == {"SYN-P1": "合成用途甲", "SYN-P2": "合成用途乙"}
    assert sorted(row["summary"] for row in view["preview"]) == ["合成用途乙", "合成用途甲"]


def test_a_ready_saved_before_the_summary_join_asks_for_a_new_preview(client):
    from app import db, table_import
    cid = _case(client, "Synthetic former summary ready")
    response = client.post(f"/api/v1/cases/{cid}/imports/preview",
                           files={"file": ("statement.xlsx", _workbook(_split("摘要", "备注")))})
    view = response.json()
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    assert request[table_import.CELL_READING_KEY] == table_import.CELL_READING_VERSION >= 5
    request[table_import.CELL_READING_KEY] = 4  # its preview held the two columns as a conflict
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
            "ready_revision": (view.get("ready_evidence") or view.get("layout_review"))["revision"]}
    assert client.post(base + "/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert (job["stage"], job["error_code"]) == ("error", "cell_reading_repreview"), job
    assert _summaries(client, cid) == {}
