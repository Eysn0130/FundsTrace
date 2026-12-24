"""scripts/reconcile_import.py：独立读法对照逐张写明的预期，并能指出登记值的每一种错。

预期由原表逐张读出，不取自产品。只有写法普通、各版本都应照常入账的表才经产品导入核对；
产品目前读错的表只核对账工具自己的读法和它对错误登记的反应，不把产品的错写成预期。
"""
import ast
import datetime as dt
import io
import os
import subprocess
import sys
import warnings
from collections import Counter
from decimal import Decimal
from pathlib import Path
import zipfile

import openpyxl
import pytest

from scripts import reconcile_import as tool

ROOT = Path(__file__).resolve().parents[1]
PLAIN = "交易时间,本方账号,对方账号,收付标志,交易金额,账户余额"


def table(*lines):
    return ("\n".join(lines) + "\n").encode()


def posted(header, *rows):
    head = "交易时间,本方账号,对方账号,收付标志,交易金额,交易币种,交易流水号," + header
    return table(head, *(f"2026-01-05 10:0{index}:00,SYN-M,SYN-N,出,7,EUR,SYN-FX-{index},{row}" for index, row in enumerate(rows)))


ORDINARY = {
    "balance_in_fen": (table(PLAIN + "（分）", "2026-01-01 10:00:00,SYN-A,SYN-B,出,43.02,5698",
                             "2026-01-01 11:00:00,SYN-A,SYN-C,进,10.00,6698"), "CNY 53.02"),
    "debit_credit": (table("交易日期,交易时间,本方账号,对方账号,借方发生额,贷方发生额,余额",
                           "2026-01-01,10:00:00,SYN-A,SYN-B,100.00,,900.00",
                           "2026-01-01,11:00:00,SYN-A,SYN-C,,50.00,950.00"), "CNY 150.00"),
    "date_only": (table(PLAIN, "2026-01-01,SYN-A,SYN-B,出,3.00,97.00", "2026-01-01,SYN-A,SYN-B,出,3.00,94.00",
                        "2026-01-02,SYN-A,SYN-C,进,6.00,100.00"), "CNY 12.00"),
    "reversal": (table(PLAIN + ",摘要", "2026-01-01 10:00:00,SYN-A,SYN-B,出,20.00,80.00,转账",
                       "2026-01-01 10:05:00,SYN-A,SYN-B,进,20.00,100.00,冲正",
                       "2026-01-01 11:00:00,SYN-A,SYN-C,出,3.00,97.00,转账"), "CNY 43.00"),
    "total_line": (table(PLAIN + ",摘要", "2026-01-01 10:00:00,SYN-A,SYN-B,出,20.00,80.00,转账",
                         "2026-01-01 11:00:00,SYN-A,SYN-C,出,3.00,77.00,转账", "合计,,,,23.00,,"), "CNY 23.00"),
    "unit_column": (table(PLAIN + ",交易金额单位", "2026-01-01 10:00:00,SYN-A,SYN-B,出,2000,80.00,分",
                          "2026-01-01 11:00:00,SYN-A,SYN-C,出,300,77.00,分"), "CNY 23.00"),
    "same_minute": (table(PLAIN, *(f"2026-01-01 10:00,SYN-A,SYN-B,出,5.00,{left}.00" for left in (95, 90, 85))), "CNY 15.00"),
    "extra_columns": (table(PLAIN + ",交易币种,IP地址,MAC地址", "2026-01-02 10:00:00,SYN-A,SYN-B,出,10.00,90.00,USD,10.0.0.8,AA-BB-CC-00-11-22",
                            "2026-01-02 11:00:00,SYN-A,SYN-C,进,5.00,95.00,USD,10.0.0.9,AA-BB-CC-00-11-23"), "USD 15.00"),
}
# 单位、币种或口径写得特别的表：只核本工具的读法
SPECIAL = {
    "posted_in_cents": (posted("入账金额,入账币种,入账金额单位（元/美分）", "100,USD,美分"), "USD 1.00"),
    "posted_unit_in_title": (posted("入账金额（美分）,入账币种", "100,USD"), "USD 1.00"),
    "posted_account_currency": (posted("入账金额,入账账户币种,入账金额单位（元/分）", "100,USD,分"), "USD 1.00"),
    "posted_two_currencies": (posted("入账金额,入账币种,入账金额单位（元/美分）,记账币种", "100,USD,美分,HKD", "100,USD,美分,USD"), "USD 1.00"),
    "posted_own_and_peer": (posted("入账金额,入账币种,入账金额单位（元/美分）,对方账户的入账金额（美分）", "100,USD,美分,200", "100,USD,美分,100"), "USD 2.00"),
    "posted_either_side": (posted("入账金额,入账币种,入账金额单位（元/美分）,本方或对方账户的入账金额（美分）", "100,USD,美分,200", "100,USD,美分,100"), "USD 1.00"),
    "posted_peer_only": (posted("入账币种,入账金额单位（元/美分）,对方账户的入账金额（美分）", "USD,美分,200"), ""),
    "unit_by_row": (table(PLAIN + ",交易币种,交易金额单位（元/美分）", "2041-03-02 10:00:00,SYN-A,SYN-B,借,5698,5698,USD,美分",
                          "2041-03-02 10:01:00,SYN-A,SYN-B,借,301,5698,USD,元"), "USD 357.98"),
    "unit_missing": (table(PLAIN + ",交易金额单位", "2026-01-01 10:00:00,SYN-A,SYN-B,出,20,80.00,",
                           "2026-01-01 11:00:00,SYN-A,SYN-B,出,3,77.00,元"), "CNY 3.00"),
    "currency_in_cell": (table(PLAIN + ",交易币种", "2026-01-01 10:00:00,SYN-A,SYN-B,出,RMB20,80.00,USD",
                               "2026-01-01 11:00:00,SYN-A,SYN-B,出,3,77.00,USD"), "USD 3.00"),
    "unit_against_balance": (table(PLAIN + ",交易金额单位", *(f"2026-01-01 10:0{i}:00,SYN-A,SYN-B,出,10.00,{90 - 10 * i}.00,分" for i in range(5))), ""),
    "posted_without_currency": (posted("入账金额", "100.00"), "CNY 100.00"),
    "posted_account_currency_above": (table("账户币种：港币", *posted("入账金额", "100.00").decode().split()), "HKD 100.00"),
    "split_by_posted_and_paid_out": (table("交易时间,本方账号,对方账号,入账金额,出账金额,余额", "2026-01-01 10:00:00,SYN-A,SYN-B,0.00,20.00,80.00",
                                           "2026-01-01 11:00:00,SYN-A,SYN-C,5.00,0.00,85.00"), "CNY 25.00"),
    "foreign_currency_above": (table("币种：美元", PLAIN, "2026-01-01 10:00:00,SYN-A,SYN-B,出,20.00,80.00"), ""),
    "failed_rows": (table(PLAIN + ",交易状态", *(f"2026-01-01 1{index}:00:00,SYN-A,SYN-B,出,{amount},,{state}" for index, (amount, state) in enumerate(
        (("1.00", "交易成功"), ("2.00", "交易关闭"), ("4.00", "已撤销"), ("8.00", "未支付"), ("16.00", "支付失败"))))), "CNY 1.00"),
    "account_state_is_not_a_trade_state": (table(PLAIN + ",账户状态", "2026-01-01 10:00:00,SYN-A,SYN-B,出,20.00,80.00,已注销关闭"), "CNY 20.00"),
    "peer_amount_beside_own": (table(PLAIN + ",对方入账金额,账户币种", "2026-01-01 10:00:00,SYN-A,SYN-B,出,20.00,80.00,19.00,人民币"), "CNY 20.00"),
    "note_that_says_total": (table(PLAIN + ",摘要", "2026-01-01 10:00:00,SYN-A,SYN-B,出,20.00,80.00,合计",
                                   "2026-01-01 11:00:00,SYN-A,,,20.00,,本页合计"), "CNY 20.00"),
    "too_many_digits": (table(PLAIN, "2026-01-01 10:00:00,SYN-A,SYN-B,出," + "9" * 40 + ",1.00"), ""),
    "balance_unit_only": (table(PLAIN + ",单位（余额）（元/分）", "2026-01-01 10:00:00,SYN-A,SYN-B,出,20,8000,分"), "CNY 20.00"),
}


def tables(name, data):
    unread = {}
    found = list(tool.read_original(name, data, unread))
    assert not unread
    return found


def read_total(data):
    total = Counter()
    for item in tables("a.csv", data):
        for region in tool.regions(item):
            for number in region.numbers():
                if not region.total(number):
                    out = region.read(number)
                    if not out.hold and out.amount is not None and out.currency:
                        total[out.currency] += out.amount
    return " + ".join(f"{code} {value}" for code, value in sorted(total.items()))


def test_checks_never_use_the_product():
    """只有启动隔离产品的 main 引用 app，核对部分不引用。"""
    tree = ast.parse((ROOT / "scripts/reconcile_import.py").read_text(encoding="utf-8"))
    users = set()
    for item in tree.body:
        for node in ast.walk(item):
            names = [node.module or ""] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
            if any(name.split(".")[0] == "app" for name in names):
                users.add(getattr(item, "name", "module"))
    assert users == {"_run"}


@pytest.mark.parametrize("name", [*ORDINARY, *SPECIAL])
def test_own_reading_matches_the_written_expectation(name):
    data, expected = (ORDINARY | SPECIAL)[name]
    assert read_total(data) == expected


@pytest.mark.parametrize("name", ORDINARY)
def test_ordinary_tables_reconcile_through_the_product(client, name):
    from app import db

    report = tool.check_file(tool._Product(client, db.q_raw), f"{name}.csv", ORDINARY[name][0])
    assert not report.wrong and not report.review and not report.unverified
    assert report.info["currency_totals_equal"] == 1
    assert report.info["rows_kept_whole"] == report.info["rows_registered"] == ORDINARY[name][0].count(b"\n") - 1


def test_workbook_and_archive_members_are_located_and_read(client):
    from app import db

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["SYN 流水"])
    sheet.append([*PLAIN.split(","), "IP地址"])
    sheet.append([dt.datetime(2026, 1, 2, 10, 0, 1), "6222000000000018", "6222000000000026", "出", 10.1, 89.9, "10.0.0.8"])
    sheet.append([])
    sheet.append([dt.datetime(2026, 1, 3, 10, 0, 2), "6222000000000018", "6222000000000026", "进", "1,000.10", 1090, "10.0.0.8"])
    stream = io.BytesIO()
    book.save(stream)
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as target:
        target.writestr("表/一.xlsx", stream.getvalue())
        target.writestr("二.csv", ORDINARY["reversal"][0])
    product = tool._Product(client, db.q_raw)
    for name, data, rows in (("a.xlsx", stream.getvalue(), 2), ("b.zip", archive.getvalue(), 5)):
        report = tool.check_file(product, name, data)
        assert not report.wrong and not report.unverified, (name, report.wrong, report.unverified)
        assert report.info["rows_imported"] == rows


# 登记值被改错时必须报出 ---------------------------------------------------

def registered(data, name="a.csv", **changes):
    """按本工具的读法造一份正确登记，再按 changes 改动第一条。"""
    [item] = tables(name, data)
    [region] = tool.regions(item)
    records = []
    for number in region.numbers():
        out = region.read(number)
        if region.total(number):
            records.append(dict.fromkeys(records[0]) | {"record_no": number, "member_path": item.member, "source_row": number,
                                                        "disposition": "ignored", "reason_code": "total_line"})
            continue
        own, peer = out.own[0].text, (out.peer or out.own)[0].text
        stored = dt.datetime.combine(out.moment.day, dt.time(*(part or 0 for part in out.moment.clock or (0, 0, 0, 0))))
        records.append({
            "record_no": number, "member_path": item.member, "source_row": number, "disposition": "imported",
            "reason_code": "transaction_valid", "flow_id": number, "trade_time": stored, "trade_time_offset": None,
            "payer_account": own if out.direction == "out" else peer, "payee_account": peer if out.direction == "out" else own,
            "self_account": own, "amount": out.amount, "balance": out.balance, "currency": out.currency})
    records[0].update(changes)
    totals = Counter()
    for record in records:
        if record["disposition"] == "imported":
            totals[record["currency"]] += record["amount"]
    return item, tool.Source(records, [], {code: str(value) for code, value in totals.items()}, [])


BOOK = table(PLAIN, "2026-01-02 10:00:00,SYN-A1,SYN-B1,出,10.00,90.00", "2026-01-02 11:00:00,SYN-A1,SYN-C1,出,20.00,70.00",
             "2026-01-02 12:00:00,SYN-A1,SYN-D1,进,5.00,75.00")


def codes(item, source):
    return set(tool.reconcile([item], {}, source).wrong)


def test_a_correct_registration_has_no_finding():
    assert codes(*registered(BOOK)) == set()


@pytest.mark.parametrize("changes, code", [
    ({"amount": Decimal("1000.00")}, "amount"),
    ({"currency": "USD"}, "currency"),
    ({"trade_time": dt.datetime(2026, 2, 1, 10)}, "time"),
    ({"trade_time": dt.datetime(2026, 1, 2)}, "time"),
    ({"balance": Decimal("9000.00")}, "balance"),
    ({"payer_account": "SYN-B1", "payee_account": "SYN-A1"}, "direction"),
    ({"self_account": "SYN-B1", "payer_account": "SYN-B1", "payee_account": "SYN-A1"}, "own_account_is_peer"),
    ({"payee_account": "SYN-X9"}, "peer_account"),
    ({"payee_account": ""}, "peer_account_dropped"),
    ({"payee_account": "SYN-A1"}, "both_ends_same_account"),
    ({"flow_id": None}, "flow_missing"),
    ({"flow_id": 3}, "merged_distinct"),
    ({"disposition": "duplicate", "flow_id": 3}, "merged_distinct"),
    ({"trade_time_offset": "+08:00", "trade_time": None}, "time"),
    ({"self_account": "SYN-X9", "payer_account": "SYN-X9"}, "own_account"),
    ({"self_account": ""}, "own_account_dropped"),
    ({"source_row": 3}, "row_registered_twice"),
    ({"source_row": 9}, "row_not_registered"),
])
def test_every_kind_of_wrong_registration_is_reported(changes, code):
    assert code in codes(*registered(BOOK, **changes))


def test_reported_currency_total_is_recomputed():
    item, source = registered(BOOK)
    source.totals["CNY"] = "36.00"
    assert codes(item, source) == {"reported_total"}


def test_an_amount_the_original_cannot_settle_may_not_be_counted():
    data = SPECIAL["currency_in_cell"][0]
    [item] = tables("a.csv", data)
    source = tool.Source([{
        "record_no": 1, "member_path": "table.csv", "source_row": 2, "disposition": "imported", "reason_code": "", "flow_id": 1,
        "trade_time": dt.datetime(2026, 1, 1, 10), "trade_time_offset": None, "payer_account": "SYN-A", "payee_account": "SYN-B",
        "self_account": "SYN-A", "amount": Decimal("20.00"), "balance": Decimal("80.00"), "currency": "USD"}], [], {"USD": "20.00"}, [])
    assert "hold:currency_conflict" in codes(item, source)


def test_balance_chain_finds_a_direction_read_the_wrong_way():
    """收付标志认不出时，前后都闭合的余额仍能指出中间一行方向反了。"""
    data = table(PLAIN, *(f"2026-01-02 1{i}:00:00,SYN-A1,SYN-B1,{flag},{amount},{left}" for i, (flag, amount, left) in enumerate(
        (("出", "10.00", "90.00"), ("出", "20.00", "70.00"), ("Q7", "5.00", "65.00"), ("进", "9.00", "74.00")))))
    [item] = tables("a.csv", data)
    records = []
    for number, side, amount, left in ((2, "out", "10", "90"), (3, "out", "20", "70"), (4, "in", "5", "65"), (5, "in", "9", "74")):
        own, peer = "SYN-A1", "SYN-B1"
        records.append({"record_no": number, "member_path": "table.csv", "source_row": number, "disposition": "imported", "reason_code": "",
                        "flow_id": number, "trade_time": dt.datetime(2026, 1, 2, 8 + number), "trade_time_offset": None,
                        "payer_account": own if side == "out" else peer, "payee_account": peer if side == "out" else own,
                        "self_account": own, "amount": Decimal(amount), "balance": Decimal(left), "currency": "CNY"})
    assert codes(item, tool.Source(records, [], {"CNY": "44.00"}, [])) == {"balance_contradicts"}


def test_kept_cells_must_equal_the_original_in_every_column():
    [item] = tables("a.csv", ORDINARY["extra_columns"][0])
    shown = [{"source_row": 2, "original": [{"column": index, "value": cell.text} for index, cell in enumerate(item.rows[2], 1)]}]
    report = tool.Report()
    tool.compare_kept_cells(report, item, shown)
    assert not report.wrong and report.info["rows_kept_whole"] == 1
    shown[0]["original"][7]["value"] = "10.0.0.80"
    del shown[0]["original"][8]
    tool.compare_kept_cells(report, item, shown)
    assert report.wrong == {"kept:cell_differs": 1, "kept:cell_missing": 1}


@pytest.mark.parametrize("text, order, expected", [
    ("20260102100000", None, dt.datetime(2026, 1, 2, 10)), ("20260102 100500", None, dt.datetime(2026, 1, 2, 10, 5)),
    ("2026/1/2 9:05", None, dt.datetime(2026, 1, 2, 9, 5)), ("2026年1月2日 10时00分03秒", None, dt.datetime(2026, 1, 2, 10, 0, 3)),
    ("02/01/2026 10:00:00", "dmy", dt.datetime(2026, 1, 2, 10)), ("2026-01-02T10:00:00+08:00", None, dt.datetime(2026, 1, 2, 10)),
    ("2026-01-02 10:00:00.123", None, dt.datetime(2026, 1, 2, 10, 0, 0, 123000)), ("2026-01-02", None, dt.datetime(2026, 1, 2)),
])
def test_time_spellings(text, order, expected):
    assert tool.read_moment(tool.Cell(text, text), order).agrees(expected)
    assert not tool.read_moment(tool.Cell(text, text), order).agrees(expected + dt.timedelta(seconds=1))


def test_day_and_month_that_cannot_be_told_apart_are_not_guessed():
    with pytest.raises(LookupError):
        tool.read_moment(tool.Cell("02/01/2026", "02/01/2026"))
    with pytest.raises(ValueError):
        tool.read_moment(tool.Cell("2026-02-30", "2026-02-30"))


def test_output_carries_counts_only(tmp_path, client):
    """结论和定位清单都不含原值。"""
    from app import db

    data = SPECIAL["posted_in_cents"][0].replace(b"SYN-M", b"SYN-OWNERSECRET")
    report = tool.check_file(tool._Product(client, db.q_raw), "secret-name.csv", data)
    written = repr((report.wrong, report.review, report.unverified, report.info, report.places))
    assert "SECRET" not in written and "secret-name" not in written


def flagged(*rows, latest_first=False):
    """(标志, 金额, 余额) 逐行 -> 各行 (方向, 依据, 扣留理由)。"""
    lines = (f"2026-01-02 1{i}:00:00,SYN-A1,SYN-B1,{flag},{amount},{left}" for i, (flag, amount, left) in
             (reversed(list(enumerate(rows[::-1]))) if latest_first else enumerate(rows)))
    [region] = tool.regions(tables("a.csv", table(PLAIN, *lines))[0])
    region._settle()
    return [(out.direction, out.settled, out.hold) for out in map(region.read, region.numbers())], region.opposed


def test_a_flag_with_a_negative_amount_is_settled_by_the_balance():
    known = [("出", "10.00", "90.00"), ("出", "20.00", "70.00")]
    assert flagged(*known, ("出", "-5.00", "75.00"))[0][2] == ("in", "balance", "")
    assert flagged(*known, ("出", "-5.00", "65.00"))[0][2] == ("out", "balance", "")
    assert flagged(*known, ("收入", "-5.00", "65.00"))[0][2] == ("out", "balance", "")
    assert flagged(*known, ("贷", "-5.00", "65.00"))[0][2] == ("out", "balance", "")
    # 倒排的账单按倒排读
    assert flagged(("出", "-5.00", "75.00"), *known[::-1], ("出", "1.00", "100.00"), latest_first=True)[0][0] == ("in", "balance", "")


def test_the_same_kind_of_row_in_the_table_settles_the_rest_only_when_unanimous():
    known = [("出", "10.00", "90.00"), ("出", "20.00", "70.00"), ("出", "-5.00", "75.00")]
    assert flagged(*known, ("出", "-3.00", ""))[0][3] == ("in", "table", "")
    assert flagged(*known, ("出", "-5.00", "70.00"), ("出", "-3.00", ""))[0][4] == (None, "", "minus_undecided")
    assert flagged(*known, ("进", "-3.00", ""))[0][3] == (None, "", "minus_undecided")
    assert flagged(("出", "10.00", ""), ("出", "-3.00", ""))[0][1] == (None, "", "minus_undecided")
    # 付出行一律写负号、没有余额可证：不认定方向，也不断言计入有错
    assert flagged(("出", "-3.00", ""), ("出", "-4.00", ""))[0] == [(None, "", "")] * 2


def test_a_plain_flag_the_balance_opposes_is_listed():
    rows = [("出", "10.00", "90.00"), ("出", "20.00", "70.00"), ("出", "5.00", "75.00"), ("出", "1.00", "74.00")]
    assert flagged(*rows) == ([("out", "", "")] * 4, {4})


def test_available_balance_does_not_support_an_unnamed_flag():
    def hold(flag, balance):
        head = f"交易时间,本方账号,对方账号,{flag},交易金额,{balance}"
        [region] = tool.regions(tables("a.csv", table(head, ROW))[0])
        return region.read(2).hold

    assert hold("标记", "可用余额") == hold("标记", "余额【可用】") == "flag_unclear"
    assert hold("标记", "余额") == hold("收付标志", "可用余额") == ""


def test_two_sided_tables_compare_each_account_column():
    data = table("交易时间,付款账号,收款账号,交易金额", "2026-01-02 10:00:00,SYN-A1,SYN-B1,10.00")
    [item] = tables("a.csv", data)
    record = {"record_no": 1, "member_path": "table.csv", "source_row": 2, "disposition": "imported", "reason_code": "", "flow_id": 1,
              "trade_time": dt.datetime(2026, 1, 2, 10), "trade_time_offset": None, "payer_account": "SYN-A1", "payee_account": "SYN-B1",
              "self_account": "", "amount": Decimal("10.00"), "balance": None, "currency": "CNY"}

    def found(**changes):
        report = tool.reconcile([item], {}, tool.Source([record | changes], [], {"CNY": "10.00"}, []))
        assert not report.unverified
        return set(report.wrong)

    assert found() == set()
    assert found(payer_account="SYN-B1", payee_account="SYN-A1") == {"payer_account", "payee_account"}
    assert found(payee_account="") == {"payee_account_dropped"}


def test_a_peer_number_left_blank_is_wrong_unless_the_record_says_why():
    item, source = registered(BOOK, payee_account="", counterparty_basis="来源未提供对手账号；保留为空")
    assert codes(item, source) == {"peer_account_dropped"}
    item, source = registered(BOOK, payee_account="", counterparty_basis="原行对手端点未核准")
    report = tool.reconcile([item], {}, source)
    assert not report.wrong and report.review == {"peer_account_not_adopted": 1}


def turn(record):
    record["payer_account"], record["payee_account"] = record["payee_account"], record["payer_account"]


def report_of(data, columns=(), fields=None, name="a.csv", **changes):
    item, source = registered(data, name, **changes)
    if columns:
        source.documents.append({"member_path": item.member, "header_row": 1, "columns": list(columns), "fields": fields})
    return tool.reconcile([item], {}, source)


ROW = "2026-01-02 10:00:00,SYN-A1,SYN-B1,出,10.00,90.00"


def test_readable_rows_left_out_are_listed_by_reason():
    left_out = {"disposition": "unresolved", "reason_code": "row_width", "flow_id": None}
    report = report_of(BOOK, **left_out)
    assert report.wrong == {"dropped:unresolved:row_width": 1} and not report.review     # 金额、方向、本方账号都写明
    for unclear in (ROW.replace("SYN-A1", ""), ROW.replace("SYN-A1", "NULL")):
        _item, source = registered(BOOK, **left_out)
        report = tool.reconcile(tables("a.csv", table(PLAIN, unclear)), {}, source)
        assert not any(code.startswith("dropped") for code in report.wrong) and report.review["held:unresolved:row_width"] == 1
    for peer in ("", "NULL", "0", "支付平台/张", "SYN***1"):                               # 对方写法不影响这一笔该不该计入
        assert report_of(table(PLAIN, ROW.replace("SYN-B1", peer)), **left_out).wrong["dropped:unresolved:row_width"] == 1
    for code in ("matched_cancellation", "reversal_pair"):
        report = report_of(BOOK, disposition="non_transaction", reason_code=code, flow_id=None)
        assert not report.review and report.info["left_out_cancelled_pair"] == 1


@pytest.mark.parametrize("first, second, head, proved", [
    (("出", "10.00", "转开"), ("进", "10.00", "转开"), "摘要", False), (("出", "10.00", "转账"), ("进", "10.00", "退汇"), "交易类型", True),
    (("出", "10.00", "转账"), ("进", "10.00", "冲正"), "摘要", True), (("出", "10.00", "转账"), ("出", "-10.00", "转账"), "摘要", True),
    (("出", "10.00", "否"), ("进", "10.00", "是"), "是否冲正", True), (("出", "10.00", "否"), ("进", "10.00", "否"), "是否冲正", False),
    (("出", "10.00", "退休公司"), ("进", "10.00", "退休公司"), "对方名称", False),
    *(((("出", "10.00", "转账"), ("进", "10.00", word), "摘要", False)) for word in ("退休金", "退款", "退回", "不可撤销", "未冲正", "撤销委托")),
    *(((("出", "10.00", "转账"), ("进", "10.00", word), "摘要", True)) for word in ("沖正", "撤銷", "退匯", "退货撤销")),
    *(((("出", "10.00", "转账"), ("进", "10.00", "冲正"), name, True)) for name in ("交易名称", "业务种类", "冲正标志")),
    (("出", "10.00", "未冲正"), ("进", "10.00", "已冲正"), "冲正状态", True), (("出", "10.00", "未冲正"), ("进", "10.00", "未冲正"), "冲正状态", False),
    (("出", "-10.00", "转账"), ("进", "10.00", "转账"), "摘要", False)])
def test_a_cancelled_pair_needs_a_word_or_a_minus(first, second, head, proved):
    rows = [f"2026-01-02 10:00:00,SYN-A1,SYN-B1,{flag},{amount},{left},{note},SYN-7" for (flag, amount, note), left in ((first, "90.00"), (second, "300.00"))]
    changes = {"disposition": "non_transaction", "reason_code": "reversal_pair", "flow_id": None}
    item, source = registered(table(f"{PLAIN},{head},交易流水号", *rows))
    for record in source.records:
        record.update(changes)
    report = tool.reconcile([item], {}, source)
    assert report.wrong["pair_without_evidence"] == (0 if proved else 2)


def pairs_reported(head, *rows):
    item, source = registered(table(head, *rows))
    for record in source.records:
        record.update(disposition="non_transaction", reason_code="reversal_pair", flow_id=None)
    return tool.reconcile([item], {}, source).wrong["pair_without_evidence"]


def test_a_minus_that_only_writes_the_direction_is_no_evidence():
    single, split = "交易时间,本方账号,对方账号,交易金额,账户余额,交易流水号", "交易时间,本方账号,对方账号,收入金额,支出金额,账户余额,交易流水号"
    start = "2026-01-02 10:00:00,SYN-A1,SYN-B1"
    assert pairs_reported(single, f"{start},-10.00,90.00,7", f"{start},10.00,300.00,7") == 2
    assert pairs_reported(split, f"{start},,-10.00,90.00,7", f"{start},10.00,,300.00,7") == 2
    assert pairs_reported(split, f"{start},,10.00,90.00,7", f"{start},,-10.00,300.00,7") == 0
    # 付出多数写负、夹一行写正：负号仍是方向
    assert pairs_reported(split, f"{start},,-10.00,90.00,7", f"{start},10.00,,120.00,7", f"{start},,-20.00,80.00,8", f"{start},,5.00,75.00,9") >= 2
    # 另一栏填的 0.00 不算正数
    assert pairs_reported(split, f"{start},0.00,-10.00,90.00,7", f"{start},10.00,0.00,120.00,7") == 2
    flagged = PLAIN + ",交易流水号"
    assert pairs_reported(flagged, f"{start},出,-10.00,90.00,7", f"{start},进,10.00,120.00,7", f"{start},出,-20.00,80.00,8", f"{start},出,5.00,75.00,9") >= 2


def test_a_plain_amount_in_a_column_written_mostly_negative_is_not_read_as_paid():
    head = "交易时间,本方账号,对方账号,收入金额,支出金额,账户余额"
    [region] = tool.regions(tables("a.csv", table(head, *(f"2026-01-0{day} 10:00:00,SYN-A1,SYN-B1,,{amount},{left}" for day, amount, left in
                                                            ((2, "-10.00", "90.00"), (3, "-20.00", "70.00"), (4, "5.00", "75.00")))))[0])
    assert region.read(4).direction is None and "direction" in region.read(4).unknown


@pytest.mark.parametrize("blank", ["0000", "-", ""])
def test_a_placeholder_serial_makes_no_pair(blank):
    lines = [f"2026-01-02 {hour:02}:00:00,SYN-A1,SYN-B1,{flag},10.00,,{note},{serial}" for hour, flag, note, serial in
             ((8, "出", "转账", "71230"), (9, "进", "冲正", blank), (10, "出", "转账", "71234"), (11, "进", "冲正", blank))]
    assert pairs_reported(PLAIN + ",摘要,交易流水号", *lines) == 0


def pair_codes(*rows):
    item, source = registered(table(PLAIN + ",摘要,交易流水号", *rows))
    for record in source.records:
        if record["source_row"] in (3, 4):
            record.update(disposition="non_transaction", reason_code="reversal_pair", flow_id=None)
    report = tool.reconcile([item], {}, source)
    return {code for code in (*report.wrong, *report.review) if code.startswith("pair")}


OWN, OUT, BACK = "SYN-A1,SYN-B1", "出,10.00,90.00", "进,10.00,100.00"


@pytest.mark.parametrize("first, second, found", [
    (f"02 10:00:00,{OWN},{OUT},,1234", f"02 10:00:01,{OWN},{BACK},,1234", set()),
    (f"02 10:00:00,{OWN},{OUT},,1", f"02 10:01:00,{OWN},{BACK},,2", {"pair_without_evidence"}),               # 对方相同、两分钟内不够
    (f"02 10:00:00,{OWN},{OUT},,1", f"02 10:05:00,{OWN},{BACK},,2", {"pair_without_evidence"}),
    (f"02 10:00:00,{OWN},{OUT},,1", f"02 10:01:00,SYN-A1,SYN-B2,{BACK},,2", {"pair_without_evidence"}),
    (f"02 10:00:01,{OWN},{OUT},,1234", f"02 10:00:00,{OWN},{BACK},,1234", {"pair_without_evidence"}),         # 到账后转出
    (f"02 10:00:00,{OWN},{OUT},,1234", f"02 10:00:00,{OWN},{BACK},,1234", set()),                             # 同刻，看邻行
    (f"02 10:00:00,{OWN},{OUT},,1234", f"02 10:00:01,{OWN},进,10.00,500.00,,1234", {"pair_without_evidence"}),  # 活期、定期各有余额
    (f"02 10:00:00,{OWN},{OUT},,1234", f"20 10:00:00,{OWN},{BACK},,1234", {"pair_by_short_serial"}),
    (f"02 10:00:00,{OWN},{OUT},,20260102123456", f"20 10:00:00,{OWN},{BACK},,20260102123456", set()),
    (f"02 10:00:00,{OWN},{OUT},,1234", f"20 10:00:00,{OWN},进,10.00,500.00,冲正,1234", {"pair_by_remark_only"}),
    (f"02 10:00:00,{OWN},{OUT},,20260102123456", f"20 10:00:00,{OWN},进,10.00,500.00,冲正,20260102123456", set()),
    (f"02 10:00:00,{OWN},{OUT},,1234", f"05 10:00:00,{OWN},{BACK},冲正,1234", set()),                           # 写明冲正，余额也退回
    (f"02 10:00:00,{OWN},{OUT},,1234", f"03 10:00:00,{OWN},进,10.00,500.00,冲正,1234", {"pair_by_remark_only"}),
    (f"02 10:00:00,{OWN},{OUT},,1234", f"03 10:00:00,{OWN},进,10.00,500.00,,1234", {"pair_without_evidence"}),
    (f"02 10:00:00,{OWN},{OUT},,1234", f"05 10:00:00,{OWN},进,10.00,500.00,冲正 原流水号1234,5678", {"pair_by_remark_only"}),          # 摘要自己写的原流水号不作证
    (f"02 10:00:00,{OWN},{OUT},,1234", f"02 10:00:01,SYN-A1,SYN-B2,{BACK},,1234", {"pair_without_evidence"}),       # 对方不同
    (f"02 23:59:45,{OWN},{OUT},,1", f"03 00:00:15,{OWN},{BACK},,2", {"pair_without_evidence"})])
def test_a_pair_without_words_needs_money_paid_and_then_returned(first, second, found):
    before = f"2026-01-01 10:00:00,{OWN},进,1.00,100.00,,9"
    assert pair_codes(before, f"2026-01-{first}", f"2026-01-{second}") == found


def test_a_remark_alone_is_no_ground_for_leaving_two_rows_out():
    """摘要、备注多由往来人员自填（用户 2026-12-24）：须有状态或类型栏、负数、余额或长流水号佐证。"""
    def found(head, paid, back, serial="1234"):
        rows = [f"2026-01-02 10:00:0{second},{OWN},{row},{serial}" for second, row in enumerate((paid, back))]
        item, source = registered(table(f"{PLAIN},{head},交易流水号", *rows))
        for record in source.records:
            record.update(disposition="non_transaction", reason_code="reversal_pair", flow_id=None)
        return {code for code in tool.reconcile([item], {}, source).wrong if code.startswith("pair")}

    paid, back = "出,10.00,90.00,转账", "进,10.00,500.00,冲正"
    for head in ("摘要", "摘要说明", "备注", "附言", "用途"):
        assert found(head, paid, back) == {"pair_by_remark_only"}
    for head in ("交易类型", "冲正状态", "交易名称"):
        assert found(head, paid, back) == set()
    assert found("摘要", paid, back, "20260102123456") == set()
    assert found("摘要", paid, "进,10.00,100.00,冲正") == set()
    assert found("摘要", paid, "出,-10.00,500.00,冲正") == set()
    for head in ("交易描述", "商品名称", "交易备注类型"):
        assert found(head, paid, back) == {"pair_by_remark_only"}
    assert found("冲正状态说明", paid, back) == set()
    for head in ("交易结果", "处理结果"):
        assert found(head, paid, back.replace("冲正", "已冲正")) == set()
    assert (found("摘要", paid, back, "12345678"), found("摘要", paid, back, "123456789")) == ({"pair_by_remark_only"}, set())


def test_remarks_do_not_vouch_for_groups_days_or_other_orders():
    def found(*rows, head="摘要"):
        lines = [f"2026-01-{day}:00,SYN-A1,{peer},{flag},10.00,{left},{note},{serial}" for day, peer, flag, left, note, serial in rows]
        item, source = registered(table(f"{PLAIN},{head},交易流水号", *lines))
        for record in source.records:
            record.update(disposition="non_transaction", reason_code="reversal_pair", flow_id=None)
        report = tool.reconcile([item], {}, source)
        return {code: count for code, count in (*report.wrong.items(), *report.review.items()) if code.startswith("pair")}

    paid, back = ("02 08:00", "SYN-B1", "出", "", "转账", 1), ("02 09:00", "SYN-B1", "进", "", "冲正", 2)
    again = ("02 10:00", "SYN-B1", "出", "", "转账", 3), ("02 11:00", "SYN-B1", "进", "", "冲正", 4)
    assert found(paid, back, *again) == {"pair_by_remark_only": 2}
    assert found(paid, back, again[1]) == {"pair_by_remark_only": 2}
    assert found(back) == {"pair_by_remark_only": 1}
    assert found(paid, back, *again, head="交易类型") == {}
    assert found(("02 08:00", "SYN-B1", "出", "90.00", "转账", 1), ("02 09:00", "SYN-B1", "进", "100.00", "冲正", 2), *again) == {"pair_by_remark_only": 1}
    flags = [(*row[:4], f"{flag},{row[4]}", row[5]) for flag, row in zip("是是否否", (paid, (*back[:4], "转账", 2), *again))]
    assert found(*flags, head="冲正标志,摘要") == {"pair_by_remark_only": 1}       # 写明的一对不替别的行作保
    assert found(*flags[:2], flags[3], head="冲正标志,摘要") == {"pair_by_remark_only": 1}
    early = ("02 07:00", "SYN-B1", "进", "100.00", "冲正", 9)
    assert found(early, ("02 08:00", "SYN-B1", "出", "90.00", "转账", 1), ("02 09:00", "SYN-B1", "进", "100.00", "冲正", 2)) == {"pair_by_remark_only": 1}
    long = [("02 08:00", "SYN-B1", "出", "", "转账", 123456789), ("02 09:00", "SYN-Z9", "进", "", "冲正", 123456789)]
    assert found(*long) == {"pair_by_remark_only": 1}
    income = ("02 08:00", "SYN-B1", "进", "100.00", "转账", 1), ("02 08:05", "SYN-B1", "出", "90.00", "冲正", 2)
    assert found(*income) == {"pair_income_then_payment": 1}
    assert found(("02 08:00", "SYN-B1", "出", "90.00", "转账", 1), ("20 08:00", "SYN-Z9", "进", "100.00", "冲正", 2)) == {"pair_by_remark_only": 1}


def test_parties_are_compared_by_name_or_by_the_two_ends():
    def found(head, *rows):
        return pairs_reported(head + ",交易流水号", *(f"2026-01-02 10:00:{second},{row}" for second, row in zip(("00", "30"), rows)))
    named = "交易时间,本方账号,对方户名,收付标志,交易金额,账户余额"
    assert found(named, "SYN-A1,甲公司,出,10.00,90.00,1", "SYN-A1,甲公司,进,10.00,100.00,1") == 0
    assert found(named, "SYN-A1,甲公司,出,10.00,90.00,1", "SYN-A1,乙公司,进,10.00,100.00,1") == 2
    both = "交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,账户余额"
    for first, second, wrong in (("6200000000001234,甲", "6200000000009999,甲", 2), ("6200000000001234,甲", "620000******1234,甲", 0),
                                 ("6200000000001234,甲", "1234,", 0), ("6200000000001234,甲", "1234,乙", 2), ("6200000000001234,甲", "9999,甲", 2),
                                 ("6200000000001234,甲", ",甲", 0), ("6200000000001234,甲", ",", 0)):
        assert found(both, f"SYN-A1,{first},出,10.00,90.00,1", f"SYN-A1,{second},进,10.00,100.00,1") == wrong
    assert found(both, "SYN-A1,6200000000000000,甲,出,10.00,90.00,1", "SYN-A1,0000,甲,进,10.00,100.00,1") == 0      # 占位账号等于没写，比户名
    assert found(both, "SYN-A1,6200000000001111,甲,出,10.00,90.00,1", "SYN-A1,1111,甲,进,10.00,100.00,1") == 2      # 全是同一数字的尾号不作证
    banks = "交易时间,本方账号,对方户名,对方开户行名称,收付标志,交易金额,账户余额"
    assert found(banks, "SYN-A1,甲公司,某银行,出,10.00,90.00,1", "SYN-A1,乙公司,某银行,进,10.00,100.00,1") == 2
    assert found(banks, "SYN-A1,-,某银行,出,10.00,90.00,1", "SYN-A1,-,某银行,进,10.00,100.00,1") == 0      # 占位的户名没有可比的
    ends = "交易时间,付款账号,收款账号,收付标志,交易金额,账户余额"
    for other, same in (("SYN-B1", True), ("SYN-B2", False)):
        [region] = tool.regions(tables("a.csv", table(ends, "2026-01-02 10:00:00,SYN-A1,SYN-B1,出,10.00,90.00", f"2026-01-02 10:00:30,{other},SYN-A1,进,10.00,100.00"))[0])
        assert tool._same_party((2, region), (3, region)) is same
    ends = "交易时间,本方账号,付款账号,收款账号,交易金额,账户余额"
    assert found(ends, "SYN-A1,SYN-A1,SYN-B1,10.00,90.00,1", "SYN-A1,SYN-B1,SYN-A1,10.00,100.00,1") == 0


def test_two_pairs_of_one_amount_are_told_apart():
    def rows(last):
        return [f"2026-01-{day} 10:00:{clock},SYN-A1,SYN-B1,{flag},10.00,{left},{serial}" for day, clock, flag, left, serial in
                (("02", "00", "出", "90.00", 1), ("02", "30", "进", "100.00", 1), ("03", "00", "出", "90.00", 1), ("03", "30", "进", "100.00", last))]
    assert pairs_reported(PLAIN + ",交易流水号", *rows(1)) == 0
    assert pairs_reported(PLAIN + ",交易流水号", *rows(2)) == 2


def test_a_pair_at_one_moment_with_no_neighbour_is_listed():
    rows = f"2026-01-02 10:00:00,{OWN},{OUT},,1234", f"2026-01-02 10:00:00,{OWN},{BACK},,1234"
    assert pair_codes(f"2026-01-01 10:00:00,{OWN},进,1.00,,,9", *rows) == {"pair_order_unclear"}
    assert pair_codes(f"2026-01-01 10:00:00,{OWN},进,1.00,90.00,,9", *rows) == {"pair_without_evidence"}


def test_one_proved_pair_does_not_vouch_for_another_of_the_same_amount():
    rows = [("出", "已冲正", 7), ("进", "冲正", 7), ("出", "转账", 8), ("进", "转账", 8)]
    lines = [f"2026-01-02 10:00:00,SYN-A1,SYN-B1,{flag},10.00,,{note},{serial}" for flag, note, serial in rows]
    assert pairs_reported(PLAIN + ",摘要,交易流水号", *lines) == 2
    assert pairs_reported(PLAIN + ",摘要,交易流水号", *lines[:2]) == 0


def given_back(*rows, head=PLAIN + ",摘要"):
    [region] = tool.regions(tables("a.csv", table(head, *rows))[0])
    region._settle()
    return region.returned


@pytest.mark.parametrize("amount", ["10.00", "-10.00"])
def test_a_debit_given_back_is_counted_on_neither_side(amount):
    rows = day_by_day(("出", "5.00", "100.00", ""), ("出", "10.00", "90.00", "转账"), ("出", amount, "100.00", "转账退汇"), ("出", "7.00", "93.00", ""), ("进", "1.00", "94.00", ""))
    for lines in (rows, rows[::-1]):
        item, source = registered(table(PLAIN + ",摘要", *lines))
        pair = [record for record, line in zip(source.records, lines) if line in rows[1:3]]
        assert tool.reconcile([item], {}, source).wrong["hold:rebound"] == 2
        turn(pair[-1])      # 登记成一出一进也不算
        assert tool.reconcile([item], {}, source).wrong["hold:rebound"] == 2
        for record in pair:
            record.update(disposition="non_transaction", reason_code="reversal_pair", flow_id=None)
        source.totals["CNY"] = str(sum(record["amount"] for record in source.records if record["disposition"] == "imported"))
        assert not tool.reconcile([item], {}, source).wrong


def test_rows_of_one_moment_written_out_of_order_are_no_give_back():
    fees = [f"2026-01-02 10:00:00,SYN-A1,SYN-B1,出,5.00,{left}.00,手续费" for left in (995, 990, 985, 975, 980)]
    assert given_back("2026-01-01 10:00:00,SYN-A1,SYN-B1,进,1.00,1000.00,", *fees, "2026-01-03 10:00:00,SYN-A1,SYN-B1,进,1.00,976.00,") == {}
    paid = [f"2026-01-02 10:00:00,SYN-A1,SYN-B1,出,5.00,{left}.00," for left in (995, 1000)]
    ends = "2026-01-01 10:00:00,SYN-A1,SYN-B1,进,1.00,1000.00,", "2026-01-03 10:00:00,SYN-A1,SYN-B1,进,1.00,1001.00,", "2026-01-04 10:00:00,SYN-A1,SYN-B1,进,1.00,1002.00,"
    assert given_back(ends[0], *paid, *ends[1:]) == {3: "rebound", 4: "rebound"}
    assert given_back(ends[0], paid[0], paid[1].replace("SYN-B1", "SYN-B2"), *ends[1:]) == {4: "rebound_unproven"}


def test_a_debit_may_be_given_back_a_few_rows_later_to_the_same_party():
    rows = [("出", "5.00", "100.00", ""), ("出", "10.00", "90.00", ""), ("出", "7.00", "83.00", ""), ("出", "10.00", "93.00", ""), ("进", "1.00", "94.00", "")]
    lines = day_by_day(*rows)
    assert given_back(*lines) == {5: "rebound_unproven"}       # 隔了一天又没有别的依据
    lines[3] += "退汇"
    assert given_back(*lines) == {3: "rebound", 5: "rebound"}
    assert given_back(*lines[:3], lines[3].replace("SYN-B1", "SYN-B2"), lines[4]) == {}
    assert given_back(*lines[:4], lines[4].replace("94.00", "84.00")) == {}


@pytest.mark.parametrize("day,clock,serial,why", [("20", "10:00:00", "99", "rebound_unproven"), ("20", "10:00:00", "88", "rebound_unproven"), ("03", "11:00:00", "88", "rebound"), ("03", "10:01:30", "99", "rebound")])
@pytest.mark.parametrize("party", ["对方户名", "对方账号"])
def test_a_later_give_back_needs_the_serial_or_two_minutes(party, day, clock, serial, why):
    head = f"交易时间,本方账号,{party},收付标志,交易金额,账户余额,交易流水号"
    lines = ["2026-01-02 10:00:00,SYN-A1,甲公司,出,5.00,100.00,1", "2026-01-03 10:00:00,SYN-A1,甲公司,出,10.00,90.00,88", "2026-01-03 10:00:30,SYN-A1,乙公司,出,7.00,83.00,2",
             f"2026-01-{day} {clock},SYN-A1,甲公司,出,10.00,93.00,{serial}", "2026-01-21 10:00:00,SYN-A1,甲公司,进,1.00,94.00,3"]
    assert given_back(*lines, head=head)[5] == why


def test_a_break_between_the_two_rows_proves_no_give_back():
    head = PLAIN + ",摘要,交易流水号"
    lines = ["2026-01-02 09:00:00,SYN-A1,SYN-B1,进,5.00,100.00,,1", "2026-01-02 10:00:00,SYN-A1,SYN-B1,出,10.00,90.00,,2", "2026-01-02 10:00:20,SYN-A1,SYN-B2,出,7.00,83.00,,3",
             "2026-01-02 10:01:00,SYN-A1,SYN-B1,出,10.00,93.00,,4", "2026-01-02 11:00:00,SYN-A1,SYN-B2,进,1.00,94.00,,5"]
    assert given_back(*lines, head=head) == {3: "rebound", 5: "rebound"}
    broken = [lines[0], lines[1], lines[2].replace("83.00", "40.00"), lines[3].replace("93.00", "50.00"), lines[4].replace("94.00", "51.00")]
    assert given_back(*broken, "2026-01-02 12:00:00,SYN-A1,SYN-B2,进,1.00,52.00,,6", head=head) == {5: "rebound_unproven"}


def test_a_book_of_payments_only_proves_no_give_back():
    def rows(note):
        return ("出", "5.00", "100.00", ""), ("出", "10.00", "90.00", ""), ("出", "10.00", "100.00", note), ("出", "7.00", "93.00", ""), ("出", "3.00", "90.00", "")
    into = "进", "1.00", "91.00", ""
    assert given_back(*day_by_day(*rows("退汇"))) == {4: "rebound_unproven"}
    assert given_back(*day_by_day(*rows("退汇"), into)) == {3: "rebound", 4: "rebound"}
    assert given_back(*day_by_day(*rows(""), into)) == {4: "rebound_unproven"}      # 隔了一天，也可能是中间漏了一笔两倍金额的收入


def test_what_the_balances_cannot_settle_is_no_give_back():
    assert given_back(*day_by_day(("出", "5.00", "100.00", ""), ("出", "10.00", "90.00", ""), ("出", "10.00", "80.00", ""))) == {}
    assert given_back(*day_by_day(("出", "5.00", "100.00", ""), ("出", "10.00", "90.00", ""), ("进", "10.00", "100.00", ""))) == {}
    # 被冲那笔前面断了一处：不能认定，也不能计入
    assert given_back(*day_by_day(("出", "5.00", "300.00", ""), ("出", "10.00", "90.00", ""), ("出", "10.00", "100.00", ""), ("出", "7.00", "93.00", ""),
                                  ("进", "1.00", "94.00", ""), ("进", "2.00", "96.00", ""))) == {4: "rebound_unproven"}


def test_rows_left_out_without_anything_counted():
    report = report_of(table(PLAIN, ROW), disposition="unresolved", reason_code="x", flow_id=None)
    assert report.wrong == {"dropped:unresolved:x": 1} and report.review == {"nothing_counted": 1}


def test_a_second_copy_of_a_counted_row_may_be_left_out():
    item, source = registered(table(PLAIN, ROW, ROW))
    source.records[1].update(disposition="unresolved", reason_code="x", flow_id=None)
    report = tool.reconcile([item], {}, source)
    assert not {code for code in report.wrong if code.startswith("dropped")} and report.review["held:unresolved:x"] == 1


def test_rows_merged_inside_one_table():
    same = table(PLAIN + ",序号,交易流水号", ROW + ",1,SYN-1", ROW + ",2,SYN-1")
    report = report_of(same, disposition="duplicate", flow_id=3)
    assert not report.wrong and report.review["merged_identical"] == 1
    assert "merged_distinct" in report_of(same.replace(b"2,SYN-1", b"2,SYN-2"), disposition="duplicate", flow_id=3).wrong


def test_merged_rows_that_differ_only_in_wording_or_blanks_are_listed():
    def found(*notes):
        rows = [ROW + ",SYN-1," + note for note in notes]
        report = report_of(table(PLAIN + ",交易流水号,摘要", *rows), disposition="duplicate", flow_id=3)
        return set(report.wrong), {code for code in report.review if code.startswith("merged")}

    for title in ("交易单号", "业务编号", "交易流水", "SERIAL_NO", "对方户名", "编号", "终端号"):
        rows = (ROW + ",甲1", ROW + ",甲2")
        assert "merged_distinct" in report_of(table(f"{PLAIN},{title}", *rows), disposition="duplicate", flow_id=3).wrong
    assert "merged_with_blank_cells" in report_of(table(PLAIN, ROW, ROW + ",多出"), disposition="duplicate", flow_id=3).review
    branch = report_of(table(PLAIN + ",交易网点名称", ROW + ",甲支行", ROW + ",乙分理处"), disposition="duplicate", flow_id=3)
    assert not branch.wrong and branch.review["merged_with_other_text"] == 1
    assert found("转账", "转账（续页）") == (set(), {"merged_with_other_text"})
    assert found("转账", "") == (set(), {"merged_with_blank_cells"})


def test_one_ledger_exported_under_two_card_numbers_is_listed():
    head = "交易时间,交易卡号,交易账号,交易对手账卡号,收付标志,交易金额,交易余额,交易流水号,交易网点名称"
    row = "2026-01-02 10:00:00,{},{},SYN-B1,出,10.00,{},{},{}"
    def found(two, one=("SYN-C1", "SYN-A1", "90.00", "SYN-1", "甲支行")):
        report = report_of(table(head, row.format(*one), row.format(*two)), disposition="duplicate", flow_id=3)
        return set(report.wrong) & {"merged_distinct"}, {code for code in report.review if code.startswith("merged")}

    assert found(("SYN-C2", "SYN-A1", "90.00", "SYN-1", "乙支行")) == (set(), {"merged_under_two_cards"})
    for other in (("SYN-C2", "SYN-A2", "90.00", "SYN-1", "乙支行"), ("SYN-C2", "SYN-A1", "80.00", "SYN-1", "乙支行"),
                  ("SYN-C2", "SYN-A1", "90.00", "SYN-2", "乙支行")):
        assert found(other)[0] == {"merged_distinct"}
    whole = ["SYN-C1", "SYN-A1", "90.00", "SYN-1", "甲支行"], ["SYN-C2", "SYN-A1", "90.00", "SYN-1", "乙支行"]
    for blank in range(1, 4):   # 账号、余额、流水号缺一样或只写占位符，就不能证明是同一本账；哪一行缺都一样
        for lines in ((0,), (1,), (0, 1)):
            for nothing in ("", "-", "无"):
                one, two = ([nothing if index == blank and line in lines else text for index, text in enumerate(row)]
                            for line, row in enumerate(whole))
                assert found(two, one) == ({"merged_distinct"}, set())


def test_a_total_that_adds_duplicates_is_listed():
    item, source = registered(table(PLAIN, ROW, ROW), disposition="duplicate", flow_id=3)
    source.totals["CNY"] = "20.00"
    report = tool.reconcile([item], {}, source)
    assert not report.wrong and report.review["reported_total_includes_duplicates"] == 1


def test_a_duplicate_may_only_differ_in_seconds_the_original_leaves_out():
    def found(clock, second):
        return set(report_of(table(PLAIN, ROW.replace("10:00:00", clock)), disposition="duplicate",
                             trade_time=dt.datetime(2026, 1, 2, 10, 0, second)).wrong)

    assert "time" not in found("10:00", 7)
    assert "time" in found("10:00:00", 7)


@pytest.mark.parametrize("title, field, code", [
    ("可用余额", "balance", "column_use:balance"), ("交易手续费", "amount", "column_use:amount"), ("对方入账金额", "amount", "column_use:amount"),
    ("打印日期", "trade_time", "column_use:trade_time"), ("绑定账号", "self_account", "column_use:self_account")])
def test_a_column_that_says_it_is_something_else_may_not_be_used(title, field, code):
    columns = [*PLAIN.split(","), title]
    report = report_of(table(",".join(columns), ROW + ",1.00"), columns, {field: 6})
    assert report.wrong == {code: 1}


def test_a_column_nobody_can_name_is_borrowed_but_not_checked():
    columns = PLAIN.replace("交易金额", "Q7").split(",")
    report = tool.reconcile(*borrowed(columns, {"amount": 4}))
    assert not report.wrong and report.unverified == {"borrowed:amount": 1, "currency_total": 1}
    assert not report.info["currency_totals_equal"]


def borrowed(columns, fields):
    _item, source = registered(table(PLAIN, ROW))
    [item] = tables("a.csv", table(",".join(columns), ROW))
    source.documents.append({"member_path": "table.csv", "header_row": 1, "columns": columns, "fields": fields})
    return [item], {}, source


def test_balances_lost_or_made_up():
    assert report_of(BOOK, balance=None).review["balance_not_stored"] == 1
    plain = PLAIN.removesuffix(",账户余额")
    assert report_of(table(plain, ROW.removesuffix(",90.00")), balance=Decimal("1.00")).wrong == {"balance_invented": 1}
    assert report_of(table(PLAIN, ROW.removesuffix("90.00")), balance=Decimal("1.00")).wrong == {"balance_invented": 1}


def test_a_broken_balance_chain_is_located():
    report = tool.reconcile([(pair := registered(BOOK.replace(b"70.00", b"71.00")))[0]], {}, pair[1])
    assert not report.wrong and [place[1:] for place in report.places] == [("balance_break", "table.csv", 3), ("balance_break", "table.csv", 4)]


def test_an_original_that_contradicts_its_own_balance_is_listed_not_blamed():
    """方向和金额原件都写得明确而余额相反：是原件矛盾；付出行写负数、余额却增加：是登记的方向错。"""
    def found(flag, amount):
        rows = [ROW, f"2026-01-02 11:00:00,SYN-A1,SYN-B1,{flag},{amount},95.00", "2026-01-02 12:00:00,SYN-A1,SYN-B1,出,1.00,94.00",
                "2026-01-02 13:00:00,SYN-A1,SYN-B1,出,1.00,93.00"]
        item, source = registered(table(PLAIN, ROW.replace("10:00:00", "09:00:00").replace("90.00", "100.00"), *(
            row if "95.00" not in row else row.replace(f"{flag},{amount}", "出,5.00") for row in rows)))
        [item] = tables("a.csv", table(PLAIN, ROW.replace("10:00:00", "09:00:00").replace("90.00", "100.00"), *rows))
        return tool.reconcile([item], {}, source)

    report = found("出", "5.00")
    assert not report.wrong and report.review == {"balance_opposes_flag": 1, "balance_break": 1}
    report = found("出", "-5.00")
    assert report.wrong == {"minus_direction": 1} and report.info["minus_by_balance"] == 1


def test_a_limit_change_counts_only_when_the_balance_moved():
    data = table(PLAIN + ",摘要", ROW + ",转账", "2026-01-02 11:00:00,SYN-A1,SYN-B1,出,20.00,{},冻结")
    assert report_of(data.replace(b"{}", b"70.00")).wrong == {}
    assert report_of(data.replace(b"{}", b"90.00")).wrong == {"hold:limit_change": 1}


def test_failed_trades_may_not_be_counted_and_unclear_states_are_not_passed():
    data = table(PLAIN + ",交易状态", ROW + ",{}")
    item, source = registered(data.replace(b"{}", "成功".encode()))
    for word, wrong, unverified in (("交易关闭", {"hold:status_failed"}, set()), ("处理中", set(), {"status:word"}), ("已受理", set(), {"status:word"})):
        [other] = tables("a.csv", data.replace(b"{}", word.encode()))
        report = tool.reconcile([other], {}, source)
        assert set(report.wrong) - {"currency_total"} == wrong and set(report.unverified) == unverified
    assert not tool.reconcile([item], {}, source).wrong
    chained = table(PLAIN + ",交易状态", ROW + ",成功", "2026-01-02 11:00:00,SYN-A1,SYN-B1,出,20.00,70.00,处理中")
    assert not report_of(chained).unverified


def test_accounts_made_up_for_a_two_sided_table():
    data = table("交易时间,付款账号,收款账号,交易金额", "2026-01-02 10:00:00,,SYN-B1,10.00")
    [item] = tables("a.csv", data)
    record = {"record_no": 1, "member_path": "table.csv", "source_row": 2, "disposition": "imported", "reason_code": "", "flow_id": 1,
              "trade_time": dt.datetime(2026, 1, 2, 10), "trade_time_offset": None, "payer_account": "SYN-A1", "payee_account": "SYN-B1",
              "self_account": "", "amount": Decimal("10.00"), "balance": None, "currency": "CNY"}
    source = tool.Source([record], [], {"CNY": "10.00"}, [])
    assert codes(item, source) == {"payer_account_invented"}
    record["self_account"] = "SYN-A1"
    assert codes(item, source) == {"payer_account_invented", "own_account_unsourced"}
    item.context = "SYN-A1 流水"
    assert codes(item, source) == set()
    item.context = "SYN-A12 流水"
    assert "own_account_unsourced" in codes(item, source)


def test_a_peer_the_original_leaves_blank_may_not_be_filled():
    assert set(report_of(table(PLAIN, ROW)).wrong) == set()
    item, source = registered(table(PLAIN, ROW))
    [item] = tables("a.csv", table(PLAIN, ROW.replace("SYN-B1", "")))
    assert codes(item, source) == {"peer_account_invented"}


def test_a_trade_taken_for_a_heading_is_found():
    item, source = registered(BOOK)
    source.records.pop(1)
    source.totals["CNY"] = "15.00"
    source.documents.append({"member_path": "table.csv", "header_row": 3, "columns": [cell.text for cell in item.rows[3]], "fields": {}})
    assert "data_row_as_header" in codes(item, source)


def test_rows_and_tables_the_registration_makes_up_or_misses():
    item, source = registered(BOOK)
    report = tool.reconcile([item], {}, tool.Source(
        [source.records[0] | {"record_no": 0, "source_row": 0, "disposition": "ignored", "flow_id": None}, *source.records], [], source.totals, []))
    assert report.wrong == {"row_not_in_original": 1}
    other = tool.Table("二.csv", "", item.rows)
    assert codes(item, source) == set()
    assert tool.reconcile([item, other], {}, source).wrong == {"table_not_registered": 1}
    heading = tool.Table("二.csv", "", {1: item.rows[1]})
    assert not tool.reconcile([item, heading], {}, source).wrong


def test_total_lines_are_not_trades_and_must_add_up():
    data = table(PLAIN, ROW, "合计,,,,{},")
    assert report_of(data.replace(b"{}", b"10.00")).info["totals_equal"] == 1
    report = report_of(data.replace(b"{}", b"11.00"))
    assert not report.wrong and report.review == {"total_differs": 1}
    item, source = registered(data.replace(b"{}", b"10.00"))
    source.records[1] = source.records[0] | {"record_no": 3, "source_row": 3, "flow_id": 9}
    assert "total_imported" in codes(item, source)


def test_the_currency_total_is_recomputed_from_the_original():
    item, source = registered(BOOK, amount=Decimal("11.00"))
    assert codes(item, source) == {"amount", "currency_total"}
    assert not tool.reconcile(*(lambda pair: ([pair[0]], {}, pair[1]))(registered(BOOK))).wrong


def test_a_total_that_needs_the_rows_left_out_is_listed():
    data = table(PLAIN, ROW, "2026-01-02 11:00:00,SYN-A1,SYN-B1,出,20.00,", "合计,,,,30.00,")
    report = report_of(data, disposition="unresolved", reason_code="x", flow_id=None)
    assert report.wrong == {"dropped:unresolved:x": 1} and report.review == {"total_equals_only_with_held_rows": 1}


def test_a_side_column_is_compared_with_its_own_side():
    data = table("交易时间,本方账号,对方账号,支出金额,收入金额,余额", "2026-01-02 10:00:00,SYN-A1,SYN-B1,10.00,,90.00",
                 "2026-01-02 11:00:00,SYN-A1,SYN-B1,,5.00,95.00", "合计,,,5.00,5.00,")
    assert report_of(data).review == {"total_differs": 1}
    assert report_of(data.replace("合计,,,5.00".encode(), "合计,,,10.00".encode())).review == {}


def test_the_time_zone_written_in_the_original_is_kept():
    data = table(PLAIN, ROW.replace("2026-01-02 10:00:00", "2026-01-02T10:00:00+08:00"))
    assert report_of(data).wrong == {"time_offset": 1}
    assert report_of(data, trade_time_offset="+08:00").wrong == {}


def test_a_booking_date_does_not_stand_in_for_an_unknown_trade_time():
    data = table("记账日期,交易发生时点,本方账号,对方账号,收付标志,交易金额", "2026-01-03,2026-01-02 10:00,SYN-A1,SYN-B1,出,10.00")
    [item] = tables("a.csv", data)
    assert tool.regions(item)[0].read(2).unknown["time"] == "other_column"


@pytest.mark.parametrize("word, side", [("存", "in"), ("取", "out"), ("汇入", "in"), ("汇出", "out"), ("借(支出)", "out"), ("借（收入）", None)])
def test_direction_words(word, side):
    [item] = tables("a.csv", table(PLAIN, ROW.replace("出", word)))
    assert tool.regions(item)[0].read(2).direction == side


@pytest.mark.parametrize("fmt, foreign", [
    ("[$€-407]#,##0.00", True), ('"US$"#,##0.00', True), ("£#,##0.00", True), ("[$¥-411]#,##0", True), ("[$USD] 0.00", True),
    ("[$¥-804]#,##0.00", False), ('"$"#,##0.00_);("$"#,##0.00)', False), ('#,##0.00"元"', False), ("[Red]0.00", False), ("yyyy-mm-dd", False)])
def test_currency_written_in_the_number_format(fmt, foreign):
    assert tool.foreign_format(fmt) is foreign
    rows = {1: [tool.Cell(name, name) for name in PLAIN.split(",")], 2: [tool.Cell(text, text) for text in ROW.split(",")]}
    rows[2][4] = tool.Cell("10", 10, fmt)
    assert (tool.regions(tool.Table("t", "", rows))[0].read(2).hold == "currency_format") is foreign


def test_kept_rows_are_compared_strictly_inside_the_table():
    rows = {1: [tool.Cell("甲", "甲"), tool.EMPTY, tool.Cell("乙", "乙")], 2: [tool.Cell("9007199254740991", 9007199254740991), tool.Cell("0.1", 0.1)]}
    item = tool.Table("t", "", rows)

    def found(number, values, outside=()):
        report = tool.Report()
        shown = [{"column": column, "value": value} for column, value in enumerate(values, 1)]
        tool.compare_kept_cells(report, item, [{"source_row": number, "original": shown}], outside)
        return set(report.wrong)

    assert found(1, ["甲", "", "乙"]) == set()
    assert found(1, ["甲", "乙"]) == {"kept:cell_invented", "kept:cell_missing"}
    assert found(1, ["甲", "乙"], {1}) == set()
    assert found(2, ["9007199254740991", "0.1"]) == set()
    assert found(2, ["9007199254740990", "0.1"]) == {"kept:cell_differs"}
    assert found(2, ["9007199254740991", "0.10000000000001"]) == {"kept:cell_differs"}


def test_the_case_holds_exactly_the_registered_flows():
    _item, source = registered(BOOK)
    flows = [{"id": record["flow_id"], "currency": record["currency"], "amount": record["amount"]} for record in source.records]
    for changed, wrong in ((flows, {}), (flows[1:], {"case_flows": 1}), (flows + [flows[0] | {"id": 99}], {"case_flows": 1})):
        report = tool.Report()
        tool.compare_case(report, source, changed)
        assert report.wrong == wrong


def test_old_workbooks_are_read_at_their_physical_rows(client):
    import xlwt

    from app import db

    book = xlwt.Workbook()
    sheet = book.add_sheet("SYN")
    moment = xlwt.easyxf(num_format_str="yyyy-mm-dd hh:mm:ss")
    for column, name in enumerate([*PLAIN.split(","), "MAC地址"]):
        sheet.write(2, column, name)
    for row, (hour, flag, amount, left) in enumerate(((10, "出", 10.1, 89.9), (11, "进", 1000.1, 1090)), 3):
        sheet.write(row, 0, dt.datetime(2026, 1, 2, hour), moment)
        for column, value in enumerate(("6222000000000018", "6222000000000026", flag, amount, left, "AA-BB-CC-00-11-22"), 1):
            sheet.write(row, column, value)
    stream = io.BytesIO()
    book.save(stream)
    [item] = tables("a.xls", stream.getvalue())
    [region] = tool.regions(item)
    assert region.header == 3 and [region.read(number).amount for number in region.numbers()] == [Decimal("10.10"), Decimal("1000.10")]
    report = tool.check_file(tool._Product(client, db.q_raw), "a.xls", stream.getvalue())
    assert not report.wrong and not report.unverified and report.info["rows_imported"] == 2


def test_archive_members_keep_the_path_written_in_the_archive(client):
    """没有 UTF-8 标记的中文成员名，登记沿用压缩包里的原始写法。"""
    from app import db

    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("XXXX.csv", ORDINARY["reversal"][0])
    raw = data.getvalue().replace(b"XXXX", "流水".encode("gb18030"))
    report = tool.check_file(tool._Product(client, db.q_raw), "a.zip", raw)
    assert not report.wrong and not report.unverified and report.info["rows_imported"] == 3


class Refusing:
    def __init__(self, result=(None, None, "preview:x")):
        self.result = result

    def import_file(self, name, data):
        return self.result


def test_a_refused_file_is_never_a_pass():
    report = tool.check_file(Refusing(), "a.csv", BOOK)
    assert report.unverified == {"refused:preview:x": 1} and report.review == {"refused_but_readable": 1}
    assert report.info["refused_readable_rows"] == 3


class Altered:
    """登记正确而原件被换掉、只抽看一部分原行的产品。"""
    def __init__(self, item, source):
        self.item, self.source, self.client = item, source, self

    def import_file(self, name, data):
        return 1, "s", {}

    def query(self, sql, params):
        if "import_records" in sql:
            return [record | {"counterparty_basis": None} for record in self.source.records]
        return [{"id": record["flow_id"], "currency": record["currency"], "amount": record["amount"]} for record in self.source.records]

    def kept_pages(self, case_id, source_id, member, budget):
        yield [{"source_row": 2, "original": [{"column": column, "value": cell.text} for column, cell in enumerate(self.item.rows[2], 1)]}]

    def get(self, url):
        return type("Answer", (), {"status_code": 200, "content": b"changed"})


def test_a_changed_original_and_unseen_rows_are_reported():
    item, source = registered(BOOK)
    report = tool.check_file(Altered(item, source), "a.csv", BOOK)
    assert report.wrong == {"original_changed": 1, "reported_total": 1}
    assert report.unverified == {"kept:rows_not_checked": 2}


def test_kept_rows_that_cannot_be_fetched_are_unverified():
    product = Altered(*registered(BOOK))
    product.kept_pages = lambda *_: iter([None])
    assert tool.check_file(product, "a.csv", BOOK).unverified == {"kept:page": 1, "kept:rows_not_checked": 3}


def test_one_failing_file_does_not_hide_the_rest_or_pass(tmp_path, capsys, monkeypatch):
    import contextlib
    import os

    import fastapi.testclient

    for name in ("FUND_DATA_DIR", "MPLCONFIGDIR", "FUNDS_TRACE_LICENSE_SECRET"):    # main 会改写，测试后复原
        monkeypatch.setenv(name, os.environ.get(name, str(tmp_path)))
    monkeypatch.setattr(tool.sys, "path", list(tool.sys.path))
    monkeypatch.setattr(fastapi.testclient, "TestClient", lambda *_, **__: contextlib.nullcontext())

    def check(_product, _name, data):
        if data == b"bad":
            raise ValueError("SYN-SECRET")
        return tool.Report()

    monkeypatch.setattr(tool, "check_file", check)
    (tmp_path / "a.csv").write_bytes(b"bad")
    (tmp_path / "b.csv").write_bytes(b"longer")
    assert tool.main([str(tmp_path)]) == 3
    printed = capsys.readouterr().out
    assert "'tool_error:ValueError': 1" in printed and '"files_fully_checked": 1' in printed and "SECRET" not in printed


def test_exit_codes_and_failures_carry_no_names(tmp_path, capsys):
    secret = tmp_path / "secret-name"
    secret.mkdir()
    assert tool.main([str(secret)]) == 3
    with pytest.raises(SystemExit):
        tool.main([str(secret), "--output", str(tmp_path / "none" / "a.json")])
    capsys.readouterr()
    assert tool.main([str(secret / "missing.csv") + "\0"]) == 3
    printed = capsys.readouterr()
    assert "secret-name" not in printed.out + printed.err


@pytest.mark.parametrize("data, reason", [
    (SPECIAL["posted_either_side"][0], "amount_conflict"), (SPECIAL["posted_peer_only"][0], "peer_amount_only"),
    (table(PLAIN + ",发生额", ROW + ",11.00"), "amount_conflict"), (table(PLAIN, ROW.replace("10.00", "10.005")), "precision"),
    (table(PLAIN, ROW.replace("2026-01-02", "02/01/2026")), "day_month"), (SPECIAL["unit_missing"][0], "unit_missing"),
    (SPECIAL["foreign_currency_above"][0], "currency_stated_above")])
def test_why_a_row_cannot_be_settled_is_named(data, reason):
    [region] = tool.regions(tables("a.csv", data)[0])
    assert region.read(region.first).hold == reason


def held(*rows):
    return [{"record_no": number, "member_path": "table.csv", "source_row": number, "disposition": "unresolved", "reason_code": "x",
             "flow_id": None, "amount": None, "currency": None} for number in rows]


def test_rows_neither_side_can_read_are_not_a_pass():
    for lines, rows in ((("甲,乙,丙", "2026-01-02 10:00:00,张,10.00"), (1, 2)), ((PLAIN, ROW.replace("10.00", "十元")), (2,)),
                        ((ROW, PLAIN, ROW), (1, 3))):
        [item] = tables("a.csv", table(*lines))
        report = tool.reconcile([item], {}, tool.Source(held(*rows), [], {}, []))
        assert report.unverified["left_out_unread:unresolved:x"] == 1 and report.review["nothing_counted"] == 1, lines


def test_every_registered_heading_row_is_checked():
    item, source = registered(BOOK)
    source.records.pop(0)
    source.totals["CNY"] = "25.00"
    source.documents.append({"member_path": "table.csv", "header_row": 1, "header_rows": [1, 2], "columns": PLAIN.split(","), "fields": {}})
    assert codes(item, source) == {"data_row_as_header"}


def test_currency_written_in_the_row_outranks_the_note_above_only_for_posted_amounts():
    data = table("账户币种：港币", *posted("入账金额,入账币种", "71.00,人民币").decode().split())
    assert read_total(data) == "CNY 71.00"


def test_an_account_written_once_above_repeated_headings():
    head = "交易时间,对方账号,收付标志,交易金额"
    data = table("账号：SYN-A1", head, "2026-01-02 10:00:00,SYN-B1,出,1.00", head, "2026-01-02 11:00:00,SYN-B1,出,2.00")
    [_first, second] = tool.regions(tables("a.csv", data)[0])
    assert second.states_account("SYN-A1") and not second.states_account("SYN-A")


def test_a_type_column_that_only_says_which_side_is_the_flag():
    [region] = tool.regions(tables("a.csv", table(PLAIN.replace("收付标志", "交易类型"), ROW.replace("出", "支出")))[0])
    assert region.read(2).direction == "out"


def test_state_words_that_deny_a_cancellation_and_limit_changes_in_the_state_column():
    data = table(PLAIN + ",交易状态", ROW + ",成功", "2026-01-02 11:00:00,SYN-A1,SYN-B1,出,20.00,90.00,{}")
    source = registered(data.replace(b"{}", "成功".encode()))[1]
    for word, wrong in (("未撤销", set()), ("撤销失败", set()), ("未关闭", set()), ("冻结", {"hold:limit_change"}), ("已撤销", {"hold:status_failed"})):
        [item] = tables("a.csv", data.replace(b"{}", word.encode()))
        assert codes(item, source) - {"currency_total"} == wrong, word


def test_a_single_account_trade_noted_as_total():
    data = table("交易时间,对方账号,收付标志,交易金额,摘要", "2026-01-02 10:00:00,SYN-B1,出,10.00,合计")
    [region] = tool.regions(tables("a.csv", data)[0])
    assert not region.total(2)


def test_a_borrowed_amount_is_not_the_originals_own_word():
    columns = PLAIN.replace("交易金额", "Q7").split(",")
    rows = [ROW, *(f"2026-01-02 1{hour}:00:00,SYN-A1,SYN-B1,出,{amount},{left}" for hour, amount, left in
                   ((1, "10.00", "80.00"), (2, "5.00", "85.00"), (3, "1.00", "84.00")))]
    _item, source = registered(table(PLAIN, *rows))
    [item] = tables("a.csv", table(",".join(columns), *rows))
    source.documents.append({"member_path": "table.csv", "header_row": 1, "columns": columns, "fields": {"amount": 4}})
    assert codes(item, source) == {"balance_contradicts"}


def test_merging_across_files_with_different_serial_numbers_is_listed():
    head = PLAIN + ",交易流水号"
    one, source = registered(table(head, ROW + ",SYN-1"))
    [two] = tables("a.csv", table(head, ROW + ",SYN-2"))
    two.member = "二.csv"
    source.records.append(source.records[0] | {"member_path": "二.csv", "record_no": 9, "disposition": "duplicate"})
    report = tool.reconcile([one, two], {}, source)
    assert not report.wrong and report.review["merged_across_files_serial_differs"] == 1


def test_a_missing_path_is_a_failure_and_library_warnings_stay_silent(tmp_path, capsys, client):
    from app import db

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append([*PLAIN.split(","), "备用"])
    sheet.append([dt.datetime(2026, 1, 2, 10), "SYN-A1", "SYN-B1", "出", 10.5, 90, 6222000099])
    sheet["G2"].number_format = "yyyy-mm-dd"
    stream = io.BytesIO()
    book.save(stream)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        report = tool.check_file(tool._Product(client, db.q_raw), "a.xlsx", stream.getvalue())
    assert not report.wrong and report.unverified["kept:cell_unreadable"] == 1
    path = tmp_path / "a.xlsx"
    path.write_bytes(stream.getvalue())
    env = os.environ | {"TMPDIR": str(tmp_path), "PYTHONPATH": str(ROOT)}
    ran = subprocess.run([sys.executable, "scripts/reconcile_import.py", str(path), str(tmp_path / "none.csv")], cwd=ROOT, env=env,
                         capture_output=True, text=True)
    assert ran.returncode == 3 and '"files": 2' in ran.stdout and "6222000099" not in ran.stdout + ran.stderr


def test_an_amount_the_balance_scales_differently_is_listed():
    rows = [ROW, *(f"2026-01-02 1{hour}:00:00,SYN-A1,SYN-B1,出,{amount},{left}" for hour, amount, left in
                   ((1, "10.00", "80.00"), (2, "1000.00", "70.00"), (3, "1.00", "69.00")))]
    report = report_of(table(PLAIN, *rows))
    assert not report.wrong and report.review == {"balance_contradicts_original": 1}


@pytest.mark.parametrize("header, row, changes, code", [
    (PLAIN, ROW.replace("出", "Q7"), {}, "direction:word"),
    (PLAIN, ROW.replace("出", "Q7"), {"payer_account": "SYN-A1", "payee_account": "SYN-A1"}, "peer_account:side"),
    (PLAIN.replace("对方账号", "Q7"), ROW, {}, "peer_account:no_column"),
    (PLAIN.replace("本方账号", "收款人账号").replace("对方账号", "Q7"), ROW, {"self_account": ""}, "payer_account:no_column")])
def test_what_the_original_gives_no_column_or_word_for_is_unverified(header, row, changes, code):
    _item, source = registered(table(PLAIN, ROW), **changes)
    if code.startswith("payer"):
        source.records[0].update(payer_account="SYN-X1", payee_account="SYN-A1")
    [item] = tables("a.csv", table(header, row))
    assert code in tool.reconcile([item], {}, source).unverified


def test_a_total_nobody_can_read_and_a_row_outside_any_table_are_unverified():
    data = table(PLAIN, ROW, "合计,,,,约十元,")
    assert report_of(data).unverified == {"total:cell": 1}
    _item, source = registered(table(PLAIN, ROW))
    [item] = tables("a.csv", table("甲,乙,丙", "2026-01-02 10:00:00,张,10.00"))
    report = tool.reconcile([item], {}, source)
    assert report.unverified["row:no_header"] == 1 and report.unverified["currency_total"] == 1


def test_members_and_rows_that_cannot_be_shown_are_unverified():
    item, source = registered(BOOK)
    unread = {}
    assert not list(tool.read_original("a.rar", b"Rar!\x1a\x07", unread))
    assert tool.reconcile([item], unread, source).unverified == {"file:container": 1}
    report = tool.Report()
    tool.compare_kept_cells(report, item, [{"source_row": 2, "original": None}])
    assert report.unverified == {"kept:not_shown": 1}


@pytest.mark.parametrize("notes, kind", [(("甲", "取款", "手续费", "代发工资"), "asset"), (("消费", "还款", "手续费退回", "消费"), "liability"),
                                         (("甲", "乙", "丙", "丁"), "unclear"),
                                         (("甲", "取款", "丙", "丁"), "unclear")])
def test_a_whole_book_whose_flags_run_against_the_balance(notes, kind):
    """同一秒内次序打乱也要按时间排；整本相反只报一次，不逐行报。"""
    moves = [("出", "5.00", "105.00"), ("进", "20.00", "85.00"), ("进", "3.00", "82.00"), ("出", "50.00", "132.00")]
    rows = [f"2026-01-0{day} 10:00:00,SYN-A1,SYN-B1,{flag},{amount},{left},{note}" for day, ((flag, amount, left), note) in enumerate(zip(moves, notes), 2)]
    data = table(PLAIN + ",摘要", "2026-01-01 10:00:00,SYN-A1,SYN-B1,出,1.00,100.00,", *(rows[index] for index in (2, 0, 3, 1)))
    item, source = registered(data)
    if kind == "asset":     # 照标志登记
        for record in source.records:
            turn(record)
    report = tool.reconcile([item], {}, source)
    assert report.review[f"book_reversed:{kind}"] == 1
    wrong = {"asset": {"book_direction": 5}, "liability": {}, "unclear": {"hold:book_unclear": 5, "currency_total": 1}}[kind]
    assert report.wrong == wrong
    assert report.info[f"rows_in_reversed_books:{kind}"] == 5


def test_a_debt_book_is_checked_as_debt_without_a_break_on_every_row():
    rows = day_by_day(("出", "100.00", "100.00", "消费"), ("出", "50.00", "150.00", "消费"), ("进", "150.00", "0.00", "还款"), ("出", "20.00", "20.00", "消费"))
    report = report_of(table(PLAIN + ",摘要", *rows))
    assert not report.wrong and report.review == {"book_reversed:liability": 1} and report.info["balance_links_closed"] == 3


def test_a_reversed_savings_book_is_right_once_read_by_the_balance():
    rows = [f"2026-01-0{day} 10:00:00,SYN-A1,SYN-B1,{flag},{amount},{left},{note}" for day, (flag, amount, left, note) in enumerate(
        (("出", "1.00", "100.00", ""), ("进", "20.00", "80.00", "取款"), ("出", "5.00", "85.00", "代发"), ("进", "3.00", "82.00", "消费")), 1)]
    item, source = registered(table(PLAIN + ",摘要", *rows))
    assert codes(item, source) == set() and [record["payer_account"] for record in source.records] == ["SYN-B1", "SYN-A1", "SYN-B1", "SYN-A1"]
    turn(source.records[2])
    assert "book_direction" in codes(item, source)
    # 有一处与标志相同就不整本反读
    mixed = rows + ["2026-01-05 10:00:00,SYN-A1,SYN-B1,出,2.00,80.00,消费", "2026-01-06 10:00:00,SYN-A1,SYN-B1,进,2.00,78.00,消费"]
    [region] = tool.regions(tables("a.csv", table(PLAIN + ",摘要", *mixed))[0])
    assert region.read(2).direction == "out" and region.reversed_books[0][2] == "mixed"


@pytest.mark.parametrize("interest, kind", [("1.00", "asset"), ("9.00", "unclear")])
def test_deposit_interest_tells_a_savings_book_from_a_loan(interest, kind):
    """每季结息：年息不到百分之一的是存款。"""
    lines = [f"2026-{3 * index:02}-21 10:00:00,SYN-A1,SYN-B1,出,{interest},{1000 + index * Decimal(interest)},结息" for index in (1, 2, 3, 4)]
    assert books_of(*lines) == [(4, kind)]


def books_of(*lines, before=(), head=PLAIN + ",摘要"):
    region = tool.regions(tables("a.csv", table(*before, head, *lines))[0])[-1]
    region._settle()
    return [item[1:] for item in region.reversed_books]


def day_by_day(*rows):
    return [f"2026-01-{day:02} 10:00:00,SYN-A1,SYN-B1,{','.join(row)}" for day, row in enumerate(rows, 1)]


@pytest.mark.parametrize("rows, before, kind", [
    ([("借", "10000.00", "10000.00", "放款"), ("借", "8.00", "10008.00", "结息"), ("借", "500.00", "10508.00", "放款")], (), "unclear"),
    ([("借", "100000.00", "100000.00", "放款"), ("借", "175.00", "100175.00", "结息"), ("借", "175.31", "100350.31", "结息")], (), "unclear"),
    ([("出", "1.00", "1000.00", ""), ("进", "100.00", "900.00", "代发工资"), ("进", "50.00", "850.00", "代发工资")], (), "unclear"),
    ([("出", "1.00", "1000.00", ""), ("进", "100.00", "900.00", "转存定期存款"), ("出", "50.00", "950.00", "个人消费贷款放款")], (), "unclear"),
    ([("借", "100.00", "100.00", "甲店"), ("借", "50.00", "150.00", "乙店"), ("贷", "150.00", "0.00", "丙")], ("信用卡对账单",), "liability"),
    ([("出", "1.00", "1000.00", ""), ("进", "100.00", "900.00", "甲"), ("进", "50.00", "850.00", "乙")], ("活期账户明细",), "asset"),
    ([("出", "1.00", "1000.00", ""), ("进", "100.00", "900.00", "取款"), ("进", "50.00", "850.00", "取款"), ("出", "60.00", "910.00", "消费")], (), "unclear"),
    ([("出", "1.00", "1000.00", ""), ("出", "100.00", "1100.00", "零售交易"), ("进", "100.00", "1000.00", "还款")], (), "liability"),
    ([("出", "1.00", "1000.00", ""), ("出", "100.00", "1100.00", "零售交易"), ("进", "100.00", "1000.00", "转账")], (), "unclear"),   # 也可能是商户的存款账写反了
    ([("出", "1.00", "1000.00", ""), ("出", "100.00", "1100.00", "消费 往返机票"), ("出", "50.00", "1150.00", "消费 冲印店")], (), "liability"),
    ([("出", "1.00", "1000.00", ""), ("出", "100.00", "1100.00", "零售交易入账"), ("出", "50.00", "1150.00", "消费贷款收回")], (), "unclear"),
    ([("出", "1.00", "1000.00", ""), ("出", "100.00", "1100.00", "消费贷到账"), ("出", "50.00", "1150.00", "消费贷到账")], (), "unclear"),
    ([("出", "1.00", "1000.00", ""), ("进", "100.00", "900.00", "取款"), ("进", "50.00", "850.00", "取款"), ("出", "60.00", "910.00", "消费退货")],
     (), "asset")])
def test_savings_and_debt_are_told_apart_only_on_sufficient_grounds(rows, before, kind):
    assert books_of(*day_by_day(*rows), before=before) == [(len(rows), kind)]


def test_one_chance_agreement_does_not_hide_a_reversed_book():
    rows, left = [("出", "1.00", "1000.00", "")], 1000
    for step in range(1, 61):
        left += step if step != 30 else -step
        rows.append(("出", f"{step}.00", f"{left}.00", "消费" if step % 5 else "取款"))
    lines = [f"2026-01-02 {10 + place // 60}:{place % 60:02}:00,SYN-A1,SYN-B1,{','.join(row)}" for place, row in enumerate(rows)]
    assert books_of(*lines, before=("信用卡对账单",)) == [(61, "liability")]


def test_words_of_two_columns_are_not_read_as_one():
    head = "交易时间,本方账号,对方账号,金额,余额,摘要,"
    rows = [("1.00", "1000.00", "", "贷"), ("100.00", "900.00", "消费", "贷"), ("50.00", "850.00", "消费", "贷")]
    for name, last in (("交易类型", None), ("备注", "已入账")):
        lines = [f"2026-01-{day:02d} 10:00:00,SYN-A1,SYN-B1,{'' if last is None else '贷,'}{amount},{left},{note},{last or flag}" for day, (amount, left, note, flag) in enumerate(rows, 1)]
        [region] = tool.regions(tables("a.csv", table((head if last is None else head.replace("金额", "借贷标志,金额")) + name, *lines))[0])
        region._settle()
        assert [kind for _number, _rows, kind in region.reversed_books] == ["asset"], name


def test_a_failed_purchase_does_not_make_a_card_book_unclear():
    rows, left = [("出", "1.00", "1000.00", "")], 1000
    for step in range(1, 61):
        left += step if step != 30 else -step
        rows.append(("出", f"{step}.00", f"{left}.00", "消费"))
    lines = [f"2026-01-02 {10 + place // 60}:{place % 60:02}:00,SYN-A1,SYN-B1,{','.join(row)}" for place, row in enumerate(rows)]
    assert books_of(*lines) == [(61, "liability")]


def test_a_normal_book_of_equal_amounts_is_not_reversed():
    """同额的几笔倒过来读正好处处相反；时间写明了先后，或有一种排法说得通，就是正常账。"""
    assert books_of(*day_by_day(("出", "5.00", "95.00", ""), ("出", "5.00", "90.00", ""), ("出", "5.00", "85.00", ""), ("进", "-5.00", "80.00", ""))[::-1]) == []
    assert books_of(*day_by_day(("出", "5.00", "90.00", ""), ("出", "5.00", "85.00", ""), ("进", "5.00", "80.00", ""))) == []
    same = [line.replace(line[:19], "2026-01-01") for line in day_by_day(*(("出", "5.00", f"{left}.00", "") for left in (95, 90, 85, 80)))]
    assert books_of(*same) == books_of(*same[::-1]) == []


def test_two_opposed_moves_and_four_fifths_are_the_least_that_count():
    one = day_by_day(("出", "1.00", "1000.00", ""), ("进", "100.00", "900.00", ""))
    assert books_of(*one) == []
    loose = day_by_day(("出", "1.00", "1000.00", ""), ("进", "100.00", "900.00", ""), ("进", "50.00", "850.00", ""), ("进", "7.00", "500.00", ""))
    assert books_of(*loose) == [] and books_of(*loose[:3]) == [(3, "unclear")]


@pytest.mark.parametrize("between", [",,,,", "第1页 共2页,,,,", "本页小计,,,30.00,"])
def test_page_marks_do_not_start_another_book(between):
    head = "交易时间,对方账号,收付标志,交易金额,账户余额"
    rows = ["2026-01-02 09:00:00,SYN-B1,出,10.00,90.00", "2026-01-02 10:00:00,SYN-B1,出,20.00,70.00"]

    def last(between, amount="-5.00", left="75.00"):
        data = table("账号：SYN-A1,,,,", head, *rows, between, head, f"2026-01-02 11:00:00,SYN-B1,出,{amount},{left}")
        out = tool.regions(tables("a.csv", data)[0])[-1].read(7)
        return out.direction, out.settled, out.hold

    assert last(between) == ("in", "balance", "")
    assert last(between, left="") == (None, "", "minus_undecided")      # 前一页有正数的付出行，不是一律写负号
    assert last("账号：SYN-A2,,,,", left="") == (None, "", "")            # 另一个账号，自成一本


def test_a_normal_book_in_any_order_is_not_called_reversed():
    lines = BOOK.decode().splitlines()
    for order in ((1, 2, 3), (3, 2, 1), (2, 1, 3)):
        [region] = tool.regions(tables("a.csv", table(lines[0], *(lines[index] for index in order)))[0])
        region._settle()
        assert not region.reversed_books and not region.opposed


def test_the_balance_settles_minus_rows_even_without_a_plain_row_to_compare():
    assert flagged(("进", "-10.00", "90.00"), ("进", "-20.00", "70.00"), ("进", "-5.00", "65.00"))[0][1:] == [("out", "balance", "")] * 2
    assert flagged(("出", "10.00", "90.00"), ("出", "-5.00", "85.00"))[0][1] == ("out", "balance", "")
    # 一律写「出、负数」而余额逐笔增加
    assert flagged(("出", "-10.00", "90.00"), ("出", "-20.00", "110.00"), ("出", "-5.00", "115.00"))[0][1:] == [("in", "balance", "")] * 2


def test_a_reprinted_heading_does_not_start_another_book():
    data = table(PLAIN, ROW, PLAIN, "2026-01-02 11:00:00,SYN-A1,SYN-B1,出,-5.00,95.00")
    [_first, second] = tool.regions(tables("a.csv", data)[0])
    assert (second.read(4).direction, second.read(4).settled) == ("in", "balance")


def test_an_undecided_minus_row_is_not_registered_the_other_way():
    data = table(PLAIN, ROW.replace("10.00,90.00", "-10.00,"), ROW.replace("10.00,90.00", "-20.00,").replace("10:00", "11:00"))
    sides = {"payer_account": "SYN-A1", "payee_account": "SYN-B1"}
    item, source = registered(data, **sides)
    source.records[1].update(sides)
    report = tool.reconcile([item], {}, source)
    assert not report.wrong and report.unverified["direction:minus_undecided"] == 2
    source.records[1].update(payer_account="SYN-B1", payee_account="SYN-A1")
    assert codes(item, source) == {"minus_direction"}


def test_a_minus_income_is_never_excused_and_accounts_do_not_vouch_for_each_other():
    assert flagged(("出", "-3.00", ""), ("进", "-4.00", ""))[0][1] == (None, "", "minus_undecided")
    lines = [ROW, "2026-01-02 11:00:00,SYN-A1,SYN-B1,出,-5.00,95.00", "2026-01-02 12:00:00,SYN-A2,SYN-B1,出,-5.00,"]
    [region] = tool.regions(tables("a.csv", table(PLAIN, *lines))[0])
    assert [region.read(number).direction for number in (3, 4)] == ["in", None]


def test_an_order_that_cannot_be_told_proves_nothing():
    """只有日期、同一天两行：顺排倒排都说得通而方向相反。"""
    rows = ["2026-01-02,SYN-A1,SYN-B1,出,10.00,90.00", "2026-01-02,SYN-A1,SYN-B1,进,-10.00,100.00"]
    [region] = tool.regions(tables("a.csv", table(PLAIN, *rows))[0])
    assert region.read(3).direction is None


@pytest.mark.parametrize("when, money", [("2026-01-02 10:00", "¥10.00"), ("2026-01-02", "10.00元"), ("2026-01-02", "(10.00)"), ("26/1/2", "1.5万"),
                                         ("上午10:00", "USD 10.00"), ("星期五", "10"), ("20260102", "1,000")])
def test_what_looks_like_a_trade_without_a_heading(when, money):
    [item] = tables("a.csv", table(f"张,{when},{money}".replace("1,000", '"1,000"'), "说明,打印时间：2026-01-02,第1页"))
    report = tool.reconcile([item], {}, tool.Source(held(1, 2), [], {}, []))
    assert report.unverified["left_out_unread:unresolved:x"] == 1 and report.info["left_out_not_a_trade"] == 1
    document = {"member_path": "table.csv", "header_row": 1, "columns": [cell.text for cell in item.rows[1]], "fields": {}}
    found = tool.reconcile([item], {}, tool.Source(held(2), [document], {}, [])).wrong
    assert ("data_row_as_header" in found) is when.startswith("2026")


@pytest.mark.parametrize("text", ["10.0.0.8", "2012345678", "00:11:22:33:44:55"])
def test_addresses_and_numbers_are_not_dates(text):
    assert not tool._like_a_trade([tool.Cell(text, text), tool.Cell("5", "5")])


def test_an_unnamed_flag_needs_the_ledger_balance():
    def reading(balance):
        [region] = tool.regions(tables("a.csv", table(f"交易时间,本方账号,对方账号,标记,交易金额,{balance}", ROW))[0])
        out = region.read(2)
        return out.direction, out.hold, out.unknown.get("direction")

    assert reading("余额") == ("out", "", None)
    assert reading("可用余额") == (None, "flag_unclear", "flag_unclear")
    assert reading("冻结余额") == reading("备用") == (None, "", "flag_unclear")


def test_blank_rows_and_unordered_ties_do_not_hide_a_reversed_book():
    """空行没有时间，不妨碍按时间排；同一时刻的几笔排不出先后，只要没有一处相同，过半相反也算。"""
    rows, left = [], 1000
    for day in range(1, 13):
        left -= day
        rows.append(f"2026-01-{day:02} 10:00:00,SYN-A1,SYN-B1,进,{day}.00,{left}.00,取款")
    for amount in (100, 200, 300, 400):   # 同一时刻，余额按打乱前的次序写
        left -= amount
        rows.append(f"2026-01-20 10:00:00,SYN-A1,SYN-B1,进,{amount}.00,{left}.00,取款")
    rows = [rows[index] for index in (14, 5, 12, 0, 15, 3, 13, 1, 2, 4, 11, 6, 9, 7, 8, 10)]
    [region] = tool.regions(tables("a.csv", table(PLAIN + ",摘要", *rows[:6], ",,,,,,", *rows[6:]))[0])
    assert region.read(2).direction == "out" and [item[2] for item in region.reversed_books] == ["asset"]


def test_equal_amounts_that_read_either_way_prove_nothing():
    """同一天几笔同额：顺排倒排都说得通，负数行的方向却相反。"""
    rows = [f"2026-01-02,SYN-A1,SYN-B1,{flag},{amount},{left}" for flag, amount, left in
            (("出", "5.00", "95.00"), ("出", "-5.00", "100.00"), ("进", "5.00", "105.00"), ("进", "5.00", "110.00"))]
    [region] = tool.regions(tables("a.csv", table(PLAIN, *rows))[0])
    assert region.read(3).direction is None


def test_ten_opposed_moves_count_only_when_they_are_half_of_the_book():
    def book(loose):
        """前 11 笔处处相反，后面 loose 笔余额另有变动。"""
        rows, left = [], 10000
        for index in range(11 + loose):
            left -= index + 1 if index < 11 else 1000 + index
            rows.append(("进", f"{index + 1}.00", f"{left}.00", ""))
        return books_of(*day_by_day(*rows[:28]))

    assert book(9) == [(20, "unclear")] and book(12) == []


def test_a_shared_moment_does_not_hide_a_reversed_book_of_equal_amounts():
    rows = [f"2026-{month:02}-01 10:00:00,SYN-A1,SYN-B1,进,1000.00,{21000 - 1000 * month}.00,取款" for month in range(1, 13)]
    assert books_of(*rows) == [(12, "asset")]
    rows[5] = rows[5].replace("2026-06", "2026-05")
    assert books_of(*rows) == books_of(*rows[::-1]) == [(12, "asset")]


def test_a_small_normal_book_with_a_shared_moment_is_not_reversed():
    """倒过来读会多出一处符合，仍是正常账。"""
    assert books_of("2026-01-01 08:00:30,SYN-A1,SYN-B1,出,5.00,995.00,", "2026-01-01 08:00:30,SYN-A1,SYN-B1,出,5.00,990.00,",
                    "2026-01-01 08:01:30,SYN-A1,SYN-B1,进,-5.00,985.00,") == []


@pytest.mark.parametrize("first, later, same", [
    ("账号：SYN-A1 第1页,,,,", "账号：SYN-A1 第2页,,,,", True), ("账号：SYN-A1 户名：甲,,,,", "户名：甲 打印日期：2026-01-03,,,,", True),
    ("账号：SYN-A1,户名：甲第1页,,,", "账号,SYN-A1,户名,甲第2页,", True), ("户名：甲,,,,", "账号：SYN-A1 户名：甲,,,,", True),
    ("账号：SYN-A1234,,,,", "账号：SYN-**34,,,,", True), ("账号：SYN-**34,,,,", "账号：SYN-A1299,,,,", False),
    ("账号：SYN-A1 1/3,,,,", "账号：SYN-A1 2/3,,,,", True), ("账号：SYN-A1 CNY,,,,", "账号：SYN-A1,,,,", True),
    ("账号：SYN-A1 2026-01-01至2026-01-31,,,,", "账号：SYN-A1 2026-02-01至2026-02-28,,,,", True),
    ("账号：SYN-A1,,,,", "对方账号：SYN-B9,,,,", True), ("账号：SYN-A1 第1页,,,,", "账号：SYN-A2 第2页,,,,", False),
    ("账号：SYN-A1 户名：甲,,,,", "户名：乙,,,,", False)])
def test_pages_of_one_account_are_one_book(first, later, same):
    head = "交易时间,对方账号,收付标志,交易金额,账户余额"
    data = table(first, head, "2026-01-02 09:00:00,SYN-B1,出,10.00,90.00", "2026-01-02 10:00:00,SYN-B1,出,20.00,70.00",
                 later, head, "2026-01-02 11:00:00,SYN-B1,出,-5.00,75.00")
    out = tool.regions(tables("a.csv", data)[0])[-1].read(7)
    assert (out.direction, out.settled) == (("in", "balance") if same else (None, ""))


CARD = [("出", "100.00", "100.00", "消费"), ("出", "50.00", "150.00", "消费"), ("进", "150.00", "0.00", "还款"), ("出", "20.00", "20.00", "消费")]
SAVINGS = [("出", "1.00", "1000.00", ""), ("进", "100.00", "900.00", "取款"), ("进", "50.00", "850.00", "消费")]
SILENT = [row[:3] + ("甲",) for row in SAVINGS]


@pytest.mark.parametrize("rows, before, head, kind", [
    (CARD, ("自动扣款来源：活期账户",), "摘要", "liability"), (SAVINGS, ("办理信用卡请拨打客服",), "摘要", "asset"),
    (SAVINGS, (), "摘要,贷款账号", "asset"), (SAVINGS, ("信用卡对账单",), "摘要", "unclear"), (CARD, ("活期账户明细",), "摘要", "unclear"),
    (SILENT, ("账户类型：活期",), "摘要", "asset"), (SILENT, ("账户类型,信用卡",), "摘要", "liability"), (SILENT, ("账单日：5日",), "摘要", "liability"),
    (SILENT, ("信用卡对账单 2026年1月",), "摘要", "liability"), (SILENT, ("信用卡交易明细 币种：人民币",), "摘要", "liability"),
    (SILENT, ("信用卡对账单 第1页",), "摘要", "liability"), (SILENT, ("贷款分户账",), "摘要", "liability"), (SILENT, ("个人信用卡账户",), "摘要", "liability"),
    (SILENT, ("办理信用卡请拨打客服",), "摘要", "unclear"), (SILENT, ("活期账户明细", "账户类型：贷款"), "摘要", "unclear")])
def test_only_titles_and_account_types_name_the_kind(rows, before, head, kind):
    assert books_of(*day_by_day(*rows), before=before, head=f"{PLAIN},{head}") == [(len(rows), kind)]


def test_one_low_interest_is_not_enough():
    lines = [f"2026-{3 * index:02}-21 10:00:00,SYN-A1,SYN-B1,出,1.0{index},{1000 + index}.{index * (index + 1) // 2:02},结息" for index in (1, 2, 3, 4)]
    assert books_of(*lines) == [(4, "asset")]
    assert books_of(*lines[:2], "2026-07-01 10:00:00,SYN-A1,SYN-B1,出,7.00,1009.03,甲") == [(3, "unclear")]


def test_a_reversed_book_with_missing_rows_is_at_least_listed():
    rows = day_by_day(("出", "1.00", "1000.00", ""), ("进", "100.00", "900.00", ""), ("进", "50.00", "850.00", ""), ("进", "7.00", "500.00", ""),
                      ("进", "9.00", "300.00", ""))
    assert not books_of(*rows) and report_of(table(PLAIN + ",摘要", *rows)).review["balance_break"]


def test_a_minus_row_in_a_debt_book_is_settled_by_the_debt():
    rows = day_by_day(*CARD, ("进", "-15.00", "5.00", "还款"), ("出", "-2.00", "7.00", "消费"))
    [region] = tool.regions(tables("a.csv", table("信用卡对账单", PLAIN + ",摘要", *rows))[0])
    region._settle()
    assert [region.read(number).direction for number in region.numbers()] == ["out", "out", "in", "out", "in", "out"]
    assert region.read(7).settled == region.read(8).settled == "balance"
    few = day_by_day(CARD[0], CARD[1], ("进", "-150.00", "0.00", "还款"))
    [region] = tool.regions(tables("a.csv", table("信用卡对账单", PLAIN + ",摘要", *few))[0])
    assert (region.read(5).direction, region.read(5).settled) == ("in", "balance")


@pytest.mark.parametrize("tail", [" 2026-01-01至2026-01-31", " 1/3", " CNY", " 2026年1月", " Page 1"])
def test_what_follows_the_account_is_not_part_of_it(tail):
    head = "交易时间,对方账号,收付标志,交易金额,账户余额"
    [region] = tool.regions(tables("a.csv", table(f"账号：SYN-A1{tail},,,,", head, "2026-01-02 09:00:00,SYN-B1,出,10.00,90.00"))[0])
    assert region.named_account() == {"账号": "SYN-A1"} and region.states_account("SYN-A1") and not region.states_account("SYN-A")


def read_card(*rows, title="信用卡对账单"):
    [region] = tool.regions(tables("a.csv", table(title, PLAIN + ",摘要", *day_by_day(*rows)))[0])
    return [region.read(number).direction for number in region.numbers()]


def test_a_debt_book_written_wholly_in_minus_is_read_as_debt():
    rows = [("出", "-100.00", "100.00", "消费"), ("出", "-50.00", "150.00", "消费"), ("进", "-150.00", "0.00", "还款")]
    assert read_card(*rows) == ["out", "out", "in"]
    # 摘要说不出余额是欠款还是额度，或与标题相反时，余额不作证
    assert read_card(*(row[:3] + ("甲店",) for row in rows))[2] is None
    assert read_card(("出", "-100.00", "900.00", "消费"), ("出", "-50.00", "850.00", "消费"), ("进", "-150.00", "1000.00", "还款"))[2] is None


def test_a_label_ending_in_account_is_not_a_title():
    """「自动还款活期账户」后面另有一格写着账号，是标签，不是账单标题。"""
    label = "自动还款活期账户,SYN-Z9"
    assert books_of(*day_by_day(*CARD), before=("信用卡对账单", label)) == [(4, "liability")]
    assert books_of(*day_by_day(*SILENT), before=("个人活期账户",)) == [(3, "asset")]
    rows = [("出", "-100.00", "100.00", "消费"), ("出", "-50.00", "150.00", "消费"), ("进", "-150.00", "0.00", "还款")]
    # 标题里两类都有，摘要佐证是欠款的仍按欠款读
    [region] = tool.regions(tables("a.csv", table("信用卡对账单", "活期账户明细", PLAIN + ",摘要", *day_by_day(*rows)))[0])
    assert [region.read(number).direction for number in region.numbers()] == ["out", "out", "in"]


@pytest.mark.parametrize("written, account", [("6222 0000 0000 0018-1", "6222000000000018-1"), ("6222 0000 0000 0018 CNY", "6222000000000018"),
                                              ("GB29 NWBK 6016 1331", "GB29NWBK60161331"), ("6222 0000 0000 0018 2026-01-01", "6222000000000018")])
def test_an_account_written_in_groups_stays_whole(written, account):
    head = "交易时间,对方账号,收付标志,交易金额,账户余额"
    [region] = tool.regions(tables("a.csv", table(f"账号：{written},,,,", head, "2026-01-02 09:00:00,SYN-B1,出,10.00,90.00"))[0])
    assert region.named_account() == {"账号": account} and region.states_account(account)


def test_pages_of_two_accounts_in_turn_and_a_masked_first_page():
    head = "交易时间,对方账号,收付标志,交易金额,账户余额"
    def last(*accounts):
        rows = ["2026-01-02 09:00:00,SYN-B1,出,10.00,90.00", "2026-01-02 10:00:00,SYN-B1,出,7.00,500.00", "2026-01-02 11:00:00,SYN-B1,出,-5.00,95.00"]
        lines = [line for account, row in zip(accounts, rows) for line in (f"账号：{account},,,,", head, row)]
        out = tool.regions(tables("a.csv", table(*lines))[0])[-1].read(9)
        return out.direction, out.settled

    assert last("SYN-A1", "SYN-A2", "SYN-A1") == ("in", "balance")
    assert last("SYN-**34", "SYN-A1234", "SYN-A9934") == (None, "")
