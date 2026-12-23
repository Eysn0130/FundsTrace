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
                if not tool.is_total(item.rows[number]):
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
    assert users == {"main"}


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

def registered(data, **changes):
    """按本工具的读法造一份正确登记，再按 changes 改动第一条。"""
    [item] = tables("a.csv", data)
    [region] = tool.regions(item)
    records = []
    for number in region.numbers():
        out = region.read(number)
        own, peer = out.own[0].text, out.peer[0].text
        stored = dt.datetime.combine(out.moment.day, dt.time(*(part or 0 for part in out.moment.clock or (0, 0, 0, 0))))
        records.append({
            "record_no": number, "member_path": "table.csv", "source_row": number, "disposition": "imported",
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
