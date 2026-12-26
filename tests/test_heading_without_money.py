"""A table that names a time and an account but no money stays unread, and the preview shows its headings."""
import io

import openpyxl
import pytest

from test_automatic_table_import import preview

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
