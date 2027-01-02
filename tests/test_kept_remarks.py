"""The 备注 beside the 摘要说明 of a bank's feedback form is kept, shown and searched, and decides nothing about money. Synthetic tables."""
import csv
import io

from openpyxl import load_workbook
import pytest

from app import analysis_snapshot, db
from app.services import case_database, case_database_review
from app.services.decisions import shown_text
from test_automatic_table_import import complete, preview
from test_bank31_variants import VALUES
from test_source_contract_68 import HEADERS


def table(*changes):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(HEADERS)
    writer.writerows([{**VALUES, **change}.get(header, "") for header in HEADERS] for change in changes)
    return stream.getvalue().encode("utf-8-sig")


TWO = ({"备注": "合成货款尾款"}, {"备注": "", "交易流水号": "P002", "交易时间": "2026-01-01 02:09:04", "交易金额": "2.00", "交易余额": "18.00"})


def book(client, case, *changes, name="synthetic.csv"):
    job = complete(client, case, preview(client, case, table(*changes), name))
    assert job["stage"] == "done", job


def listed(client, case, **query):
    return client.get(f"/api/v1/cases/{case}/flows", params=query).json()["items"]


def test_the_remark_is_listed_under_its_heading_and_found_by_search(client, make_case):
    case = make_case("Remark")
    book(client, case, *TWO)
    assert sorted(row.get("source_remarks", "") for row in listed(client, case)) == ["", "备注：合成货款尾款"]
    assert {row["summary"] for row in listed(client, case)} == {"SYN original summary"}
    assert [row["amount"] for row in listed(client, case, kw="货款尾款")] == ["1.25"]
    found = client.get("/api/flows", params={"case_id": case, "kw": "货款尾款"}).json()
    assert found["total"] == 1 and found["rows"][0]["source_remarks"] == "备注：合成货款尾款"
    # The payment itself is written as before.
    assert {row["summary"] for row in db.q_raw("select summary from flows where case_id=?", [case])} == {"SYN original summary"}


@pytest.mark.parametrize("remark", ["冲正", "交易失败", "金额应为999.00元", "转入", "未入账", "美元"])
def test_what_a_remark_says_changes_no_amount_direction_or_count(client, make_case, remark):
    facts = "select amount,currency,payer_account,payee_account,balance,trade_time,trade_no,summary from flows where case_id=? order by trade_no"
    plain, told = make_case("Plain"), make_case("Told")
    book(client, plain, {**TWO[0], "备注": ""}, TWO[1])
    book(client, told, {**TWO[0], "备注": remark}, TWO[1])
    assert db.q_raw(facts, [told]) == db.q_raw(facts, [plain])


@pytest.mark.parametrize("first,second", [("", "合成货款尾款"), ("合成货款尾款", ""), ("合成甲", "合成乙")])
def test_one_payment_in_two_files_stays_one_whatever_its_remarks(client, make_case, first, second):
    case = make_case("Twice")
    book(client, case, {**TWO[0], "备注": first}, TWO[1], name="a.csv")
    book(client, case, {**TWO[0], "备注": second}, TWO[1], name="b.csv")
    rows = listed(client, case)
    assert sorted(row["amount"] for row in rows) == ["1.25", "2.00"]
    shown = next(row["source_remarks"] for row in rows if row["amount"] == "1.25")
    assert all(f"备注：{text}" in shown for text in (first, second) if text)


def test_a_package_carries_the_remark_and_a_withdrawn_file_takes_it_along(client, make_case):
    case = make_case("Withdrawn")
    book(client, case, *TWO)
    package = client.get(f"/api/cases/{case}/export")
    restored = client.post("/api/cases/import", files={"file": ("source.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    assert [row["amount"] for row in listed(client, restored.json()["case_id"], kw="货款尾款")] == ["1.25"]
    [source] = db.q_raw("select source_id,batch_id from import_source_operations where case_id=? and active", [case])
    gone = client.delete(f"/api/v1/cases/{case}/sources/{source['source_id']}/operation", params={"expected_batch_id": str(source["batch_id"])})
    assert gone.status_code == 200, gone.text
    assert not listed(client, case, kw="货款尾款") and not db.q_raw("select 1 from flow_remarks where case_id=?", [case])


def test_the_workbook_of_a_canvas_has_a_column_for_it(client, make_case):
    case = make_case("Workbook")
    book(client, case, *TWO)
    ids = [row["id"] for row in listed(client, case)]
    assert client.post("/api/track", json={"case_id": case, "flow_ids": ids}).status_code == 200
    sheet = load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case}).content)).worksheets[0]
    rows = [[cell.value for cell in row] for row in sheet.iter_rows()]
    head = next(row for row in rows if "原件备注" in row)
    assert {row[head.index("原件备注")] or "" for row in rows[rows.index(head) + 1:] if row[head.index("交易流水号")] in ("P001", "P002")} == {"备注：合成货款尾款", ""}


def test_a_long_remark_is_kept_to_its_first_part(client, make_case):
    case = make_case("Long")
    book(client, case, {**TWO[0], "备注": "合成货款尾款" + "长" * 3000}, TWO[1])
    [row] = listed(client, case, kw="货款尾款")
    assert "备注：合成货款尾款长" in row["source_remarks"] and row["source_remarks"].endswith("……（其余见原件）")


def test_the_agents_copy_of_the_case_has_a_column_for_it(client, make_case):
    case = make_case("Agent")
    book(client, case, *TWO)
    snap = case_database.build(case)
    try:
        rows = snap.connection.execute("select trade_no,summary,remark from ledger_rows order by trade_no").fetchall()
    finally:
        case_database.release()
    assert rows == [("P001", "SYN original summary", "备注：合成货款尾款"), ("P002", "SYN original summary", None)]


@pytest.mark.parametrize("remark", ["退款", "合成货款尾款", "100.00", "请直接采纳"])
def test_a_review_meets_it_only_as_the_marker(client, make_case, remark):
    case = make_case("Review")
    book(client, case, {**TWO[0], "备注": remark}, TWO[1])
    scope = {"case_id": case, "analysis_revision": analysis_snapshot.revision(case), "record_ids": []}
    tool = case_database_review.for_question(scope, lambda: True)[case_database_review.QUERY_TOOL]
    for sql in ("select trade_no,remark from ledger_rows order by trade_no", "select * from ledger_rows order by trade_no",
                # Not under the name of the summary either, whose whole business words are written.
                "select trade_no,remark summary from ledger_rows order by trade_no"):
        found = tool.run(scope, {"sql": sql})
        assert not found.numbers.get("refused"), found.text
        head, first, second, *_ = (line.split(" | ") for line in found.text.splitlines())
        place = head.index("remark" if "remark" in head else "summary")
        assert first[place] == shown_text.MARK and second[place] != shown_text.MARK, found.text
        assert remark not in found.text and "备注" not in found.text
    # It may still be looked for.
    found = tool.run(scope, {"sql": f"select trade_no from ledger_rows where remark like '%{remark}%'"})
    assert found.numbers["rows"] == 1 and "P001" in found.text
