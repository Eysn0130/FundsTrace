"""scripts/reconcile_import.py：独立读法对照逐张写明的预期，并能指出登记值的每一种错。

预期由原表逐张读出，不取自产品。只有写法普通、各版本都应照常入账的表才经产品导入核对；
产品目前读错的表只核对账工具自己的读法和它对错误登记的反应，不把产品的错写成预期。
"""
import ast
import datetime as dt
import io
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
        own, peer = out.own[0].text, out.peer[0].text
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


def test_a_lone_negative_payment_is_left_to_the_balance_chain():
    """付出行都写负号时负号只是重复方向；只有个别写负号时可能是冲正，不由标志认定。"""
    def direction(*amounts):
        rows = (f"2026-01-02 1{i}:00:00,SYN-A1,SYN-B1,出,{amount}," for i, amount in enumerate(amounts))
        [item] = tables("a.csv", table(PLAIN, *rows))
        [region] = tool.regions(item)
        return [region.read(number).direction for number in region.numbers()]

    assert direction("-3.00", "-4.00") == ["out", "out"]
    assert direction("3.00", "-3.00") == ["out", None]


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


def report_of(data, columns=(), fields=None, name="a.csv", **changes):
    item, source = registered(data, name, **changes)
    if columns:
        source.documents.append({"member_path": item.member, "header_row": 1, "columns": list(columns), "fields": fields})
    return tool.reconcile([item], {}, source)


ROW = "2026-01-02 10:00:00,SYN-A1,SYN-B1,出,10.00,90.00"


def test_readable_rows_left_out_are_listed_by_reason():
    report = report_of(BOOK, disposition="unresolved", reason_code="row_width", flow_id=None)
    assert not report.wrong and report.review == {"held:unresolved:row_width": 1}
    for code in ("matched_cancellation", "reversal_pair"):
        report = report_of(BOOK, disposition="non_transaction", reason_code=code, flow_id=None)
        assert not report.review and report.info["left_out_cancelled_pair"] == 1
    report = report_of(table(PLAIN, ROW), disposition="unresolved", reason_code="x", flow_id=None)
    assert report.review == {"held:unresolved:x": 1, "nothing_counted": 1}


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

    assert found("转账", "转账（续页）") == (set(), {"merged_with_other_text"})
    assert found("转账", "") == (set(), {"merged_with_blank_cells"})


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
    assert not report.wrong and report.review == {"balance_contradicts_original": 1}
    assert found("出", "-5.00").wrong == {"balance_contradicts": 1}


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


def test_total_lines_are_not_trades_and_must_add_up():
    data = table(PLAIN, ROW, "合计,,,,{},")
    assert report_of(data.replace(b"{}", b"10.00")).info["totals_equal"] == 1
    report = report_of(data.replace(b"{}", b"11.00"))
    assert not report.wrong and report.review == {"total_differs": 1}
    item, source = registered(data.replace(b"{}", b"10.00"))
    source.records[1] = source.records[0] | {"record_no": 3, "source_row": 3, "flow_id": 9}
    assert "total_imported" in codes(item, source)


def test_a_total_that_needs_the_rows_left_out_is_listed():
    data = table(PLAIN, ROW, "2026-01-02 11:00:00,SYN-A1,SYN-B1,出,20.00,", "合计,,,,30.00,")
    report = report_of(data, disposition="unresolved", reason_code="x", flow_id=None)
    assert report.review == {"held:unresolved:x": 1, "total_equals_only_with_held_rows": 1}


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
