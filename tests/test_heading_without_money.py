"""A table that names a time and an account but no money stays unread, and the preview shows its headings."""
import io

import openpyxl
import pytest

from app import table_import, table_structure_reading
from test_automatic_table_import import preview
from test_feedback_import_api import complete

HEAD = "交易时间,本方账号,本方户名,收付标志,对方账号,对方户名,摘要"
ROW = "2026-01-0{} 10:00:00,6222000000000000011,合成甲,出,6222000000000000029,合成乙,合成"


def _view(client, case, head, *above):
    rows = [*above, head, *(ROW.format(i) for i in range(1, 4))]
    return preview(client, case, "\n".join(rows).encode())


@pytest.mark.parametrize("above", [(), ("合成导出表,,,,,,",)])
def test_the_headings_are_shown_and_nothing_is_read_by_them(client, make_case, above):
    view = _view(client, make_case(), HEAD, *above)
    [document] = view["table_summary"]["documents"]
    assert document["heading_without_money"] == {"row": 1 + len(above), "columns": HEAD.split(",")}
    assert document["header_row"] is None and document["columns"] == [] and view["mapping"] == {} and view["columns"] == []
    assert view["stats"]["accepted"] == 0 and set(view["stats"]["reason_counts"]) == {"unknown_table"}


@pytest.mark.parametrize("head", [HEAD.replace("摘要", "交易金额"), HEAD.replace("交易时间", "开户日期"), HEAD.replace("摘要", "合同编号"),
                                  "甲,乙,丙,丁,戊,己,庚"])
def test_another_table_says_nothing_about_a_missing_amount(client, make_case, head):
    documents = _view(client, make_case(), head)["table_summary"]["documents"]
    assert not any("heading_without_money" in document for document in documents)


@pytest.mark.parametrize("head", [[HEAD.replace("摘要", "借,贷")], [HEAD.replace("摘要", "情况,"), ",,,,,,借方金额,贷方金额"]])
def test_money_no_rule_reads_is_not_called_missing(client, make_case, head):
    rows = [*head, *(ROW.format(i).replace("合成乙,合成", "合成乙,100.00,") for i in range(1, 4))]
    documents = preview(client, make_case(), "\n".join(rows).encode())["table_summary"]["documents"]
    assert not any("heading_without_money" in document for document in documents)


def test_a_worksheet_without_money_is_not_said_to_lack_a_heading(client, make_case):
    from test_intake_resilience import xlsx_bytes
    book = openpyxl.load_workbook(io.BytesIO(xlsx_bytes("A", ("10.00",))))
    sheet = book.create_sheet("无金额")
    for row in (HEAD.split(","), *(ROW.format(i).split(",") for i in range(1, 4))):
        sheet.append(row)
    stream = io.BytesIO()
    book.save(stream)
    summary = preview(client, make_case(), stream.getvalue(), "网银.xlsx")["table_summary"]
    assert [failure["reason"] for failure in summary["member_failures"]] == ["网银.xlsx 第2张表（无金额）：未识别到交易金额列"]
    assert summary["accepted"] == 1


@pytest.mark.parametrize("above", [(), ("合成导出表,,,,,,",)])
def test_the_heading_is_not_counted_as_a_record(client, make_case, database, above):
    """Win92: five rows and a heading said 已保存 6 条记录 and 待核对 6 行."""
    case_id = make_case()
    view = preview(client, case_id, "\n".join([*above, HEAD, *(ROW.format(i) for i in range(1, 6))]).encode())
    job = complete(client, case_id, view)
    assert job["stage"] == "done", job
    waiting = 5 + len(above)
    for summary in (view["table_summary"], job["result"]["table_summary"]):
        assert (summary["record_total"], summary["unresolved"], summary["reason_counts"]) == (waiting, waiting, {"unknown_table": waiting})
        [document] = summary["documents"]
        assert (document["heading_without_money"]["row"], document["row_count"]) == (1 + len(above), waiting)
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert [row["source_row"] for row in records] == [*range(1, len(above) + 1), *range(len(above) + 2, len(above) + 7)]
    assert database.q_raw("select count(*) n from flows where case_id=?", [case_id])[0]["n"] == 0


@pytest.mark.parametrize("line", ["交易日期,,账号,6222000000000000011,户名,合成甲,", "交易日期,对方账号,6222000000000000029,出,100.00,,"])
def test_a_line_that_writes_more_than_headings_stays_a_record(client, make_case, line):
    summary = preview(client, make_case(), "\n".join([line, *(ROW.format(i) for i in range(1, 4))]).encode())["table_summary"]
    assert (summary["record_total"], summary["documents"][0]["row_count"]) == (4, 4)


def test_an_earlier_reading_keeps_the_heading_as_a_record():
    raw = "\n".join([HEAD, *(ROW.format(i) for i in range(1, 6))]).encode()
    for version, rows in ((20, [1, 2, 3, 4, 5, 6]), (True, [2, 3, 4, 5, 6])):
        plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE, _structure_reading=version)
        assert [record["source_row"] for record in plan["records"]] == rows


@pytest.mark.parametrize("currency", [None, "840", "美元", "CNY"])
def test_the_counted_tables_of_the_file_keep_their_rows(client, database, make_case, monkeypatch, currency):
    """Also what the heading says of the currency of the unread rows still holds for a table that states none."""
    from test_intake_resilience import xlsx_bytes
    book = openpyxl.load_workbook(io.BytesIO(xlsx_bytes("A", ("10.00", "20.00"))))
    counted = book.active
    if currency:
        [column] = [cell.column for cell in counted[1] if "币种" in str(cell.value)]
        counted.delete_cols(column)
    sheet = book.create_sheet("无金额", 0)
    for row in (HEAD, *(ROW.format(i) for i in range(1, 4))):
        *cells, last = row.split(",")
        sheet.append([*cells, last if not currency else "币种" if row == HEAD else currency])
    stream = io.BytesIO()
    book.save(stream)

    def read(name):
        case_id = make_case(name)
        assert complete(client, case_id, preview(client, case_id, stream.getvalue(), "网银.xlsx"))["stage"] == "done"
        records = database.q_raw("""select member_path,source_row,record_key,disposition,reason_code,details_json from import_records
            where case_id=? order by record_no""", [case_id])
        flows = database.q_raw("select trade_time,payer_account,payee_account,amount,currency from flows where case_id=? order by id", [case_id])
        return records, flows

    records, flows = read("Synthetic one")
    monkeypatch.setattr(table_structure_reading, "known_heading_is_no_record", lambda: False)
    before, flows_before = read("Synthetic two")
    assert (before[0]["source_row"], before[0]["reason_code"]) == (1, "unknown_table")
    assert records == before[1:] and flows == flows_before and len(flows) == 2


def test_a_package_of_such_a_file_opens_with_the_same_rows(client, database, make_case):
    from test_mirror_pending_groups import export_import
    case_id = make_case()
    view = preview(client, case_id, "\n".join([HEAD, *(ROW.format(i) for i in range(1, 6))]).encode())
    assert complete(client, case_id, view)["stage"] == "done"
    restored = export_import(client, case_id)[1]
    shown = [[row["source_row"] for row in database.q_raw("select source_row from import_records where case_id=? order by record_no", [case])]
             for case in (case_id, restored)]
    assert shown == [[2, 3, 4, 5, 6]] * 2
