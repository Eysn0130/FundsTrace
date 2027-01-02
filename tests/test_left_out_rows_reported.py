"""A row rightly left out of the funds is counted as left out, with its reason, on the case page, in the workbook and in the report.

All values are synthetic.
"""
import io

import openpyxl
import pytest

import test_reversal_active_support as active_support
import test_shared_reversal_support as shared_support
from test_cross_source_support import register, withdraw

HEAD = "交易时间,本方账号,对方账号,对方户名,借贷标志,交易金额,余额,币种,交易流水号,摘要,交易是否成功"
OWN, OTHER, SHOP = "6222000000000018", "6222000000000026", "6222000000000034"


def table(*rows):
    return "\n".join((HEAD, *rows, "")).encode()


def line(stamp, other, flag, amount, balance, number, summary="转账", done="成功"):
    return f"{stamp},{OWN},{other},合成乙,{flag},{amount},{balance},CNY,{number},{summary},{done}"


PAID = line("2026-02-02 11:00:00", SHOP, "借", "300.00", "700.00", "AX83920257")
BACK = line("2026-02-02 11:05:00", SHOP, "贷", "300.00", "1000.00", "AX83920391", "冲正")
FIRST = line("2026-02-01 10:00:00", OTHER, "贷", "1000.00", "1000.00", "AX83920114")
FAILED = line("2026-02-03 09:00:00", SHOP, "借", "50.00", "1000.00", "AX83920448", done="失败")
LAST = line("2026-02-04 09:00:00", OTHER, "借", "200.00", "800.00", "AX83920563")


def reported(client, case):
    coverage = client.get(f"/api/v1/cases/{case}/stats").json()["import_coverage"]
    listed = client.get(f"/api/v1/cases/{case}/flows", params={"page_size": 100}).json()["items"]
    client.post("/api/track", json={"case_id": case, "flow_ids": [row["id"] for row in listed]}).raise_for_status()
    book = openpyxl.load_workbook(io.BytesIO(client.get("/api/export/tracked.xlsx", params={"case_id": case}).raise_for_status().content))
    notes = dict(book["统计口径"].iter_rows(min_row=2, values_only=True))
    report = client.post("/api/analysis/report", json={"case_id": case, "params": {"algorithms": ["cycles"]}}).raise_for_status().text
    assert coverage["cancelled_records"] == 0  # Only a cancellation reference gives these.
    back, failed = coverage.get("reversed_records", 0), coverage.get("failed_records", 0)
    assert (notes["已匹配冲正撤销记录数"], notes["来源标记未成功的记录数"]) == (back, failed)
    assert f"已匹配冲正／撤销记录 {back} 条，来源标记未成功 {failed} 条" in report
    assert notes["保留原始流水中退出分析的笔数"] == coverage["excluded_flows"]
    return back, failed, coverage["excluded_flows"]


def test_a_reversal_pair_and_a_failed_payment_of_one_file_are_reported(client, make_case):
    case = make_case("SYN left out")
    register(client, case, ("a.csv", table(FIRST, PAID, BACK, FAILED, LAST)))
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 2
    assert reported(client, case) == (2, 1, 0)
    # Printed once more, each row is still one. Of a withdrawn file nothing is left out of the case.
    again = register(client, case, ("b.csv", table(FIRST, PAID, BACK, FAILED, LAST)))
    assert reported(client, case) == (2, 1, 0)
    register(client, case, ("c.csv", table(line("2026-03-01 08:00:00", OTHER, "贷", "5.00", "805.00", "AX83921777"))))
    withdraw(client, case, again)
    assert reported(client, case) == (2, 1, 0)


@pytest.mark.parametrize("paid_first", [True, False])
def test_a_pair_of_two_files_is_reported_while_it_stands(client, make_case, paid_first):
    case = make_case("SYN left out of two files")
    files = [("paid.csv", table(FIRST, PAID)), ("back.csv", table(BACK, LAST))]
    sources = {name: register(client, case, (name, raw)) for name, raw in (files if paid_first else files[::-1])}
    assert reported(client, case) == (2, 0, 2)
    withdraw(client, case, sources["back.csv"])
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 2
    assert reported(client, case) == (0, 0, 0)


def test_a_second_upload_that_is_withdrawn_leaves_the_pair_reported(client, make_case):
    case = make_case("SYN left out, uploaded twice")
    register(client, case, ("paid.csv", table(FIRST, PAID)))
    register(client, case, ("back.csv", table(BACK, LAST)))
    withdraw(client, case, register(client, case, ("paid.csv", table(FIRST, PAID))))
    assert reported(client, case) == (2, 0, 2)


def test_a_pair_another_file_opens_again_is_not_reported(client, make_case):
    case, rows = make_case("SYN pair opened again"), shared_support.ledger()
    shared_support.upload(client, case, rows, "SR")
    assert client.get(f"/api/v1/cases/{case}/stats").json()["import_coverage"]["reversed_records"] == 2
    withdraw(client, case, shared_support.upload(client, case, rows, "SR"))
    shared_support.upload(client, case, rows, "PR")
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 3
    assert reported(client, case) == (0, 0, 0)


def test_a_reversal_that_names_a_payment_of_another_file_reports_that_pair(client, make_case):
    case, rows = make_case("SYN pair given to another payment"), active_support.entries(numbered=True)
    rows["S"][0], rows["R"][8] = "2026-08-12 09:10:01", rows["P"][8]
    active_support.upload(client, case, rows, "SR")
    active_support.upload(client, case, rows, "P")
    assert client.get(f"/api/v1/cases/{case}/stats").json()["flows"] == 1
    assert reported(client, case)[0] == 2
