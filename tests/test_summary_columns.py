"""Every summary-like column of a row reaches its summary, whichever way the import is confirmed.

Maintainer list F54 (2026-12-04): with 摘要 and 备注 both present, the preview
and a commit carrying the layout revision (as the workspace sends it) left
the summary empty, while a commit without the revision joined them. Both
routes now join the summary columns (摘要, 备注, 附言, 用途 ...) with "；" in
their column order, as the route without the revision always did; each
source column stays traceable and the preview shows the value the commit
books. The revision locks the layout, not where fields go.

Ruling (2026-12-04): the summary is also a duplicate and pairing input.
Numbered headings 备注1 and 备注2 stay outside the summary
(their text stays in the original row) until a display-only summary is
stored apart from the identity one (F59). 交易说明 is read as a summary by the
table structure reading, and 摘要描述 from structure reading v5 onward.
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


def test_literal_summary_description_is_traceable_without_taking_qualified_columns(client):
    rows = _split("摘要描述", "摘要描述编号")
    rows[0].extend(["摘要描述（元）", "摘要描述1", "冲正摘要描述"])
    for row in rows[1:]:
        row.extend(["1234", "合成排除项", "冲正"])
    cid = _case(client, "Synthetic statement description")
    view, job = _import(client, cid, rows, with_revision=True)
    assert view["mapping"].get("summary") == "摘要描述"
    assert _summaries(client, cid) == {"SYN-P1": "合成用途甲", "SYN-P2": "合成用途乙"}
    [document] = job["result"]["table_summary"]["documents"]
    review = client.get(f"/api/v1/cases/{cid}/imports/{job['import_id']}/review",
                        params={"member_path": document["member_path"]}).raise_for_status().json()
    assert len(review["items"]) == 2
    for row in review["items"]:
        assert [cell["column"] for cell in row["original"] if "summary" in cell["fields"]] == [6]


@pytest.mark.parametrize("with_revision", [True, False])
@pytest.mark.parametrize("rows,expected", [
    (DEBIT_CREDIT, {"2031-06-03 08:14:30": "虚构收入；演示", "2031-06-04 14:55:13": "虚构支出；演示"}),
    (_split("摘要", "备注"), {"SYN-P1": "合成用途甲；合成附注甲", "SYN-P2": "合成用途乙；合成附注乙"}),
    (_split("用途", "附言"), {"SYN-P1": "合成用途甲；合成附注甲", "SYN-P2": "合成用途乙；合成附注乙"}),
    # Not summary headings (F59 brings them back): no summary.
    (_split("备注1", "备注2"), {"SYN-P1": "", "SYN-P2": ""}),
    # 交易说明 is a summary heading of the table structure reading (main,
    # READING_SYNONYMS), so it joins 备注 like any summary column.
    (_split("交易说明", "备注"), {"SYN-P1": "合成用途甲；合成附注甲", "SYN-P2": "合成用途乙；合成附注乙"}),
    (_split("摘要", "摘要描述"), {"SYN-P1": "合成用途甲；合成附注甲", "SYN-P2": "合成用途乙；合成附注乙"}),
], ids=["debit-credit", "summary-remark", "purpose-postscript", "remark1-remark2", "description-remark",
        "summary-description"])
def test_summary_columns_are_joined_in_preview_and_either_commit(client, rows, expected, with_revision):
    cid = _case(client, f"Synthetic summary columns {rows[0][5]} {with_revision}")
    view, job = _import(client, cid, rows, with_revision=with_revision)
    assert sorted(row["summary"] for row in view["preview"]) == sorted(expected.values())
    assert _summaries(client, cid) == expected
    # Each source column of a joined summary stays traceable on the record.
    columns = [index + 1 for index, heading in enumerate(rows[0])
               if heading in {"摘要", "备注", "用途", "附言", "交易说明", "摘要描述"}]
    if with_revision and len(columns) > 1:
        [document] = job["result"]["table_summary"]["documents"]
        records = client.get(f"/api/v1/cases/{cid}/imports/{job['import_id']}/records",
                             params={"member_path": document["member_path"], "page_size": 10}).json()["items"]
        for record in records:
            bindings = json.loads(record["details"]["source_text_bindings"])
            # The first column is adopted; each further text is joined after it.
            assert bindings["fields"]["summary"] == [[columns[0], "rule"], *([column, "joined"] for column in columns[1:])]
            assert bindings["separator"] == "；"


def test_a_blank_or_repeated_summary_cell_adds_nothing(client):
    rows = _split("摘要", "备注")
    rows[1][6] = ""
    rows[2][6] = "合成用途乙"
    cid = _case(client, "Synthetic blank or repeated summary")
    view, _ = _import(client, cid, rows, with_revision=True)
    assert _summaries(client, cid) == {"SYN-P1": "合成用途甲", "SYN-P2": "合成用途乙"}
    assert sorted(row["summary"] for row in view["preview"]) == ["合成用途乙", "合成用途甲"]


def test_new_summary_heading_preserves_the_source_when_another_column_is_blank_or_repeats(client):
    rows = _split("摘要", "摘要描述")
    rows[1][5] = "   "
    rows[2][6] = "合成用途乙"
    cid = _case(client, "Synthetic description source cells")
    view, job = _import(client, cid, rows, with_revision=True)
    assert _summaries(client, cid) == {"SYN-P1": "合成附注甲", "SYN-P2": "合成用途乙"}
    [document] = job["result"]["table_summary"]["documents"]
    review = client.get(f"/api/v1/cases/{cid}/imports/{view['import_id']}/review",
                        params={"member_path": document["member_path"]}).raise_for_status().json()
    assert [json.loads(row["details"]["source_text_bindings"])["fields"]["summary"] for row in review["items"]] == [
        [[6, "retained"], [7, "rule"]], [[6, "rule"], [7, "corroborating"]]]


def test_a_ready_saved_before_the_summary_join_asks_for_a_new_preview(client):
    from app import db, table_import
    cid = _case(client, "Synthetic former summary ready")
    response = client.post(f"/api/v1/cases/{cid}/imports/preview",
                           files={"file": ("statement.xlsx", _workbook(_split("摘要", "备注")))})
    view = response.json()
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    assert request["_readings"]["cell_reading"] == table_import.CELL_READING_VERSION >= 5
    request["_readings"]["cell_reading"] = 4  # an interim build's reading: always previewed again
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


DEDUP_ROWS = [("SYN-1", "2026-01-02 10:00:00", "12.30", "合成摘要甲", "合成附注甲"),
              ("SYN-2", "2026-01-02 11:00:00", "4.50", "合成摘要乙", "合成附注乙")]


def _commit_text(client, cid, name, text):
    view = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, text.encode())}).json()
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": [],
            "ready_revision": (view.get("ready_evidence") or view.get("layout_review"))["revision"]}
    assert client.post(base + "/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", job
    return job["result"]


@pytest.mark.parametrize("with_trade_no", [True, False])
@pytest.mark.parametrize("extra", ["备注", "备注1"])
def test_an_extra_remark_column_keeps_the_duplicate_outcome_of_the_former_reading(client, with_trade_no, extra):
    """The same two transactions, then again with an extra remark column: the
    outcome measured on the former reading (99d0198) is kept. Under 备注 the
    summary of the second file reads otherwise: with a transaction number its
    rows are held beside the first's; without one the two tables, alike in
    all but the text, state one payment by rule (ruling of 2026-12-24: a
    summary tells no two payments apart), counted once and not asked. 备注1 is no
    summary heading, so they are duplicates."""
    cid = _case(client, f"Synthetic remark dedup {with_trade_no} {extra}")
    head = ("交易流水号," if with_trade_no else "") + "交易时间,付款账号,收款账号,交易金额,摘要"
    rows = lambda remark: "".join((f"{number}," if with_trade_no else "") + f"{clock},SYN-A,SYN-B,{amount},{summary}"
                                  + (f",{note}" if remark else "") + "\n"
                                  for number, clock, amount, summary, note in DEDUP_ROWS)
    first = _commit_text(client, cid, "first.csv", f"{head}\n{rows(False)}")
    second = _commit_text(client, cid, "second.csv", f"{head},{extra}\n{rows(True)}")
    assert (first["ok"], first["rows_dup"]) == (2, 0)
    if extra == "备注" and not with_trade_no:
        from app import same_side_pairs
        assert (second["ok"], second["rows_dup"], same_side_pairs.undecided_count(cid)) == (2, 0, 0)
        assert client.get(f"/api/v1/cases/{cid}/stats").json()["flows"] == 2
    elif extra == "备注":
        assert (second["ok"], second["rows_dup"]) == (0, 0)
        assert second["table_summary"]["reason_counts"] == {"conflicting_field": 2}
    else:
        assert (second["ok"], second["rows_dup"]) == (0, 2)
        assert second["table_summary"]["reason_counts"] == {"transaction_valid": 2}
    flows = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 10}).json()
    folded = extra == "备注" and not with_trade_no    # Both rows of each payment stay listed, one of them counts.
    assert flows["total"] == (4 if folded else 2)
    assert {item["summary"][:5] for item in flows["items"]} == {"合成摘要乙", "合成摘要甲"}
    assert client.get(f"/api/v1/cases/{cid}/stats").json()["amount_totals"] == [{"currency": "CNY", "amount": "16.80"}]


def test_text_outside_the_summary_stays_visible_in_the_original_row(client):
    cid = _case(client, "Synthetic numbered remarks")
    view, job = _import(client, cid, _split("备注1", "备注2"), with_revision=True)
    assert _summaries(client, cid) == {"SYN-P1": "", "SYN-P2": ""}
    [document] = job["result"]["table_summary"]["documents"]
    review = client.get(f"/api/v1/cases/{cid}/imports/{job['import_id']}/review",
                        params={"member_path": document["member_path"]})
    assert review.status_code == 200, review.text
    text = json.dumps(review.json(), ensure_ascii=False)
    assert "合成用途甲" in text and "合成附注甲" in text


@pytest.mark.parametrize("second", ["合成附注", "合成用途"], ids=["different", "same"])
def test_a_joined_summary_survives_the_package_round_trip_and_the_source_review(client, second):
    """H1: every joined column is bound to the record; package import and the
    original review validate that binding (the first column 'rule', the
    others 'joined' in join order with the separator)."""
    rows = _split("摘要", "备注")
    rows[1][6] = second + "甲"
    rows[2][6] = second + "乙"
    cid = _case(client, f"Synthetic joined package {second}")
    view, job = _import(client, cid, rows, with_revision=True)
    expected = ({"SYN-P1": "合成用途甲；合成附注甲", "SYN-P2": "合成用途乙；合成附注乙"} if second == "合成附注"
                else {"SYN-P1": "合成用途甲", "SYN-P2": "合成用途乙"})
    assert _summaries(client, cid) == expected
    [document] = job["result"]["table_summary"]["documents"]
    review = client.get(f"/api/v1/cases/{cid}/imports/{job['import_id']}/review",
                        params={"member_path": document["member_path"]})
    assert review.status_code == 200, review.text
    page = review.json()
    assert not page.get("original_error"), page.get("original_error")
    adopted = [entry for item in page["items"] for entry in json.loads(item["details"]["source_field_evidence"])
               if entry.get("role") == "summary"]
    assert [(entry["column_index"], entry["selection"]) for entry in adopted][:2] == (
        [(6, "rule"), (7, "joined")] if second == "合成附注" else [(6, "rule"), (7, "corroborating")])
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("joined.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert _summaries(client, restored.json()["case_id"]) == expected


@pytest.mark.parametrize("with_revision", [True, False])
def test_both_commit_routes_read_formula_text_cells_and_two_channel_columns_alike(client, with_revision):
    """Review of 6a27b30 (low 1): a summary formula with a stored result read by
    that result, a formula without one or an Excel error adding no text, and
    two channel columns joined like the summary, whichever route commits."""
    from test_formula_results import _workbook as formula_workbook

    rows = [["本方账号", "交易日期", "收入金额", "支出金额", "交易流水号", "摘要", "备注", "交易渠道", "交易方式",
             "账户余额", "对方账户", "对方账户名称"],
            ["SYN-OWN-01", "2031-06-03", "87.31", None, "SYN-P1", '="合成"&"用途甲"', "合成附注甲", "合成网银", "合成转账",
             "287.31", "SYN-PEER-02", "虚构乙户"],
            ["SYN-OWN-01", "2031-06-04", None, "46.12", "SYN-P2", '="合成"&"用途乙"', "合成附注乙", "合成柜面", "合成柜面",
             "241.19", "SYN-PEER-02", "虚构乙户"],
            ["SYN-OWN-01", "2031-06-05", None, "1.00", "SYN-P3", "=1/0", "合成附注丙", "合成网银", "合成转账",
             "240.19", "SYN-PEER-02", "虚构乙户"]]
    blob = formula_workbook(rows, {"F2": ("str", "合成用途甲"), "F4": ("e", "#DIV/0!")})
    cid = _case(client, f"Synthetic formula summary {with_revision}")
    response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": ("statement.xlsx", blob)})
    assert response.status_code == 200, response.text
    view = response.json()
    base = f"/api/v1/cases/{cid}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if with_revision:
        body["ready_revision"] = (view.get("ready_evidence") or view["layout_review"])["revision"]
    assert client.post(base + "/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", job
    items = client.get(f"/api/v1/cases/{cid}/flows", params={"page_size": 100}).json()["items"]
    expected = {"SYN-P1": ("合成用途甲；合成附注甲", "合成网银；合成转账"),
                "SYN-P2": ("合成附注乙", "合成柜面"),  # no stored result: the formula adds nothing
                "SYN-P3": ("合成附注丙", "合成网银；合成转账")}
    assert {item["trade_no"]: (item["summary"], item["channel"]) for item in items} == expected
    assert sorted((row["summary"], row["channel"]) for row in view["preview"]) == sorted(expected.values())
    assert "=" not in json.dumps([item["summary"] for item in items])


@pytest.mark.parametrize("tamper", ["older_reading", "no_reading"])
def test_a_joined_binding_needs_the_cell_reading_that_writes_it(client, tmp_path, tamper):
    """Review of 9874ead (low 2): a joined summary binding is written only by
    cell reading v7; a package whose source records an older reading, or
    none, with such a binding is refused."""
    from test_feedback_package import _archive, _members, _mutate
    cid = _case(client, f"Synthetic joined binding reading {tamper}")
    _import(client, cid, _split("摘要", "备注"), with_revision=True)
    members = _members(client.get(f"/api/cases/{cid}/export").content)
    sql = ("update entries set readings_json=replace(readings_json,'cell-reading-v7','cell-reading-v3')"
           if tamper == "older_reading" else "update entries set readings_json=null")
    _mutate(members, "import_sources", sql, tmp_path)
    response = client.post("/api/cases/import", files={"file": ("joined.fundcase", _archive(members))})
    assert response.status_code == 400, response.text
    if tamper == "no_reading":
        assert "拼接的说明原列依据须由单元格读法 v7 或更高写入" in response.text
