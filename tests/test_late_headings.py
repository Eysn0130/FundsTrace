"""Headings read only where nothing else of the table names the item (F83, F86). Synthetic rows."""
import csv
import io

import pytest

from app import table_import
from app.services import imports

HEAD = ["交易日期", "本方账号", "本方户名", "对方账号", "对方户名", "借贷标志", "发生额", "结余", "摘要", "凭证号"]


def _rows(head, extra=lambda i: ()):
    balance = 100000
    lines = [head]
    for i in range(40):
        amount, side = 100 + i * 7, "贷" if i % 3 == 0 else "借"
        balance += amount if side == "贷" else -amount
        lines.append([f"2026-03-{i + 1:02d}" if i < 28 else f"2026-04-{i - 27:02d}", "SYN-A1", "合成甲", f"SYN-B{i % 5}", f"合成乙{i % 5}",
                      side, f"{amount}.00", f"{balance}.00", "货款", f"V{i:05d}", *extra(i)])
    return lines


def _read(head, extra=lambda i: (), version=True):
    text = io.StringIO()
    csv.writer(text).writerows(_rows(head, extra))
    return table_import.parse(io.BytesIO(text.getvalue().encode()), _structure_reading=version, _source_name="syn.csv",
                              suffix=".csv", _amount_sign=True)


def _head(*more, **renamed):
    return [*(renamed.get(name, name) for name in HEAD), *more]


@pytest.mark.parametrize("old, new", [
    *(("交易日期", name) for name in ("记账日", "入账日", "过账日期", "账务日期", "帐务日期", "工作日期", "发生日", "入帐时间")),
    *(("发生额", name) for name in ("本次发生额", "变动金额", "出入账金额", "实付金额", "本次发生额(元)"))])
def test_a_heading_that_means_the_same_books_the_table_as_the_known_one_does(old, new):
    known, late = _read(HEAD), _read(_head(**{old: new}))
    seen = [(row["trade_time"], row["amount"], row["balance"], row["payer_account"], row["payee_account"]) for row in late["rows"]]
    assert len(seen) == 40
    assert seen == [(row["trade_time"], row["amount"], row["balance"], row["payer_account"], row["payee_account"]) for row in known["rows"]]


def test_a_unit_beside_the_heading_is_read():
    assert _read(_head(发生额="本次发生额(万元)"))["rows"][0]["amount"] == 1000000


def test_the_short_name_of_the_other_party_is_its_name():
    rows = _read(_head(对方户名="往来单位简称"))["rows"]
    assert {name for row in rows for name in (row["payer_name"], row["payee_name"])} == {"合成甲", *(f"合成乙{i}" for i in range(5))}


@pytest.mark.parametrize("beside", ["记账日", "过账日期", "起息日", "创建时间"])
def test_it_yields_to_the_transaction_date_beside_it(beside):
    assert [str(row["trade_time"]) for row in _read(_head(beside), lambda i: ("2026-09-09",))["rows"]] == [
        str(row["trade_time"]) for row in _read(HEAD)["rows"]]


@pytest.mark.parametrize("beside", ["变动金额", "实付金额", "本次发生额"])
def test_it_yields_to_the_amount_beside_it(beside):
    assert [row["amount"] for row in _read(_head(beside), lambda i: ("9.00",))["rows"]] == [
        row["amount"] for row in _read(HEAD)["rows"]]


@pytest.mark.parametrize("head, value", [
    (_head("过账日期", 交易日期="记账日"), "2026-09-09"), (_head("变动金额", 发生额="本次发生额"), "9.00"),
    (_head("应付金额", 发生额="实付金额"), "9.00")])
def test_two_that_could_be_meant_choose_neither(head, value):
    assert not _read(head, lambda i: (value,))["rows"]


@pytest.mark.parametrize("name", ["起息日", "创建时间", "办理日期", "付款时间", "支付时间", "完成时间"])
def test_another_date_is_never_taken_for_the_transaction(name):
    assert not _read(_head(交易日期=name))["rows"]


def test_the_earlier_reading_leaves_them_alone():
    assert not _read(_head(交易日期="记账日"), version=9)["rows"]


# F86 (table-structure-reading-v13)

@pytest.mark.parametrize("old, new", [
    *(("交易日期", name) for name in ("业务日期时间", "本笔交易日期", "动账日期", "交易时点")),
    *(("发生额", name) for name in ("账面数额", "交易数额", "本次金额", "账面数额(元)"))])
def test_more_words_for_this_postings_date_and_amount_book_it_too(old, new):
    known, near = _read(HEAD), _read(_head(**{old: new}))
    assert [(str(row["trade_time"]), row["amount"], row["balance"]) for row in near["rows"]] == [
        (str(row["trade_time"]), row["amount"], row["balance"]) for row in known["rows"]]
    assert not _read(_head(**{old: new}), version=11)["rows"]


@pytest.mark.parametrize("beside, value", [("本次金额", "9.00"), ("账面数额", "9.00"), ("业务日期时间", "2026-09-09")])
def test_none_of_them_competes_with_a_registered_heading(beside, value):
    assert [(str(row["trade_time"]), row["amount"]) for row in _read(_head(beside), lambda i: (value,))["rows"]] == [
        (str(row["trade_time"]), row["amount"]) for row in _read(HEAD)["rows"]]


def _split(income, expense, *more):
    lines = _rows(HEAD, lambda i: more)
    lines[0] = [*HEAD[:5], income, expense, *HEAD[7:], *("本次金额" for _ in more)]
    for line in lines[1:]:
        line[5:7] = ["", line[6]] if line[5] == "借" else [line[6], ""]
    text = io.StringIO()
    csv.writer(text).writerows(lines)
    return table_import.parse(io.BytesIO(text.getvalue().encode()), _structure_reading=True, _source_name="syn.csv",
                              suffix=".csv", _amount_sign=True)


def test_an_income_and_an_expense_heading_are_read_as_a_pair_only():
    known = [(row["amount"], row["payer_account"]) for row in _read(HEAD)["rows"]]
    for pair in (("存入数额", "取出数额"), ("存入数额", "支出金额"), ("收入金额", "出账数额")):
        assert [(row["amount"], row["payer_account"]) for row in _split(*pair)["rows"]] == known
    alone = _split("存入数额", "其他一栏")
    assert not alone["rows"]
    # Beside a third column that could be the amount, neither reading is chosen.
    assert not _split("存入数额", "取出数额", "9.00")["rows"]


def _held(plan):
    return plan["documents"][0]["header_rows"], plan["stats"]["reason_counts"]


@pytest.mark.parametrize("head, lacking", [
    (_head(发生额="钱数"), "missing_amount"), (_head(发生额="原币金额"), "missing_amount"), (_head(交易日期="办理日期"), "missing_time")])
def test_a_table_that_lacks_one_of_the_two_is_opened_and_held_for_that_column(head, lacking):
    plan = _read(head)
    assert not plan["rows"] and _held(plan) == ([1], {lacking: 40})
    # Its known columns are read as in any table, and an earlier reading still knows no table here.
    assert {"direction", "summary", "self_account"} <= {entry["field"] for entry in plan["mapping_evidence"]}
    assert _held(_read(head, version=11)) == ([], {"unknown_table": 41})


@pytest.mark.parametrize("head", [
    _head(交易日期="开户日期"), _head(发生额="积分"), _head(交易日期="办理日期", 发生额="钱数"),
    # Neither side's account is named: an approval list or a contract, no ledger.
    _head(发生额="钱数", 本方账号="经办编号", 对方账号="合同编号"), _head(交易日期="审批日期")])
def test_a_table_that_may_be_no_ledger_stays_unread(head):
    assert _held(_read(head)) == ([], {"unknown_table": 41})


def test_a_column_that_cannot_hold_the_item_opens_nothing():
    lines = _rows(_head(发生额="钱数"))
    lines[7][6] = "见附件"
    text = io.StringIO()
    csv.writer(text).writerows(lines)
    plan = table_import.parse(io.BytesIO(text.getvalue().encode()), _structure_reading=True, suffix=".csv", _amount_sign=True)
    assert _held(plan) == ([], {"unknown_table": 41})


def _plan(lines, version=True):
    text = io.StringIO()
    csv.writer(text).writerows(lines)
    return table_import.parse(io.BytesIO(text.getvalue().encode()), _structure_reading=version, _source_name="syn.csv",
                              suffix=".csv", _amount_sign=True)


def _booked(plan):
    return [(str(row["trade_time"]), row["amount"], row["currency"], row["payer_account"]) for row in plan["rows"]]


@pytest.mark.parametrize("head, beside", [
    (_head("转入额", 发生额="本次发生额"), "9.00"), (_head("转入额", 发生额="变动金额"), "9.00"),
    (_head("记账金额", 发生额="变动金额"), "9.00"), (_head("动账时间", 交易日期="记账日"), "2026-09-09 10:00:00"),
    (_head("动账日期", 交易日期="记账日"), "2026-09-09")])
def test_what_the_earlier_reading_booked_is_booked_alike(head, beside):
    earlier, now = _read(head, lambda i: (beside,), version=11), _read(head, lambda i: (beside,))
    assert len(earlier["rows"]) == 40 and _booked(now) == _booked(earlier) and now["mapping"] == earlier["mapping"]


@pytest.mark.parametrize("head, more", [
    # The sum booked on the account, which reads beside a transaction amount as its own currency's.
    (_head("币种", 发生额="记账金额"), ("USD",)),
    # Which of two sums the currency names is not told.
    (_head("外币金额", "币种", 发生额="本次金额"), ("50.00", "USD")), (_head("折人民币", "币种", 发生额="账面数额"), ("50.00", "USD"))])
def test_an_amount_whose_currency_is_not_told_waits(head, more):
    plan = _read(head, lambda i: more)
    assert not plan["rows"] and _held(plan) == ([1], {"missing_amount": 40})


def test_a_booked_amount_taken_for_the_only_amount_keeps_the_currency_of_its_row():
    text = io.StringIO()
    csv.writer(text).writerows(_rows(_head("币种", 发生额="记账金额"), lambda i: ("USD",)))
    parsed = imports._parse(io.BytesIO(text.getvalue().encode()), suffix=".csv", table_profile=imports.TABLE_PROFILE,
                            model_columns={("table.csv", 1): {"amount": (7, table_import.ADMITTED_COLUMN)}})
    rows = parsed[0].attrs["table_plan"]["rows"]
    assert {row["currency"] for row in rows} == {"USD"} and len(rows) == 40


@pytest.mark.parametrize("day, money, more", [
    ("签订日期", "交易金额", "合同名称"), ("合同日期", "交易金额", "备注"), ("订单时间", "交易金额", "商品"), ("开票日期", "交易金额", "备注"),
    ("发放日期", "交易金额", "姓名"), ("计划付款日期", "交易金额", "备注"), ("最近交易日期", "交易金额", "交易笔数"), ("经办日", "交易金额", "交易笔数"),
    ("交易日期", "冻结金额", "备注"), ("交易日期", "可用金额", "备注"), ("交易日期", "授信金额", "备注"), ("交易日期", "保证金", "备注"),
    ("交易日期", "日均存款", "备注"), ("交易日期", "持仓市值", "备注"), ("交易日期", "办理结果", "备注")])
def test_a_list_that_names_an_account_beside_another_date_or_sum_is_no_ledger(day, money, more):
    lines = [["对方账号", "对方户名", day, money, more]] + [
        [f"SYN-B{i:03d}", f"合成乙{i}", f"2026-03-{i + 1:02d}", f"{100 + i}.00", str(i + 1)] for i in range(20)]
    assert _held(_plan(lines)) == ([], {"unknown_table": 21})


def test_the_total_below_does_not_hide_the_column_that_is_open():
    lines = _rows(_head(交易日期="办理日期"))
    lines.append(["合计", *[""] * 5, "9999.00", *[""] * 3])
    assert _held(_plan(lines))[0] == [1]


def test_an_opened_list_does_not_speak_for_a_ledger_beside_it():
    from openpyxl import Workbook
    book = Workbook()
    names = book.active
    names.append(["对方账号", "对方户名", "交易金额", "经办日"])
    for i in range(12):
        names.append([f"SYN-B{i}", f"合成乙{i}", "5.00", "2026-03-01"])
    ledger = book.create_sheet("明细")
    ledger.append(["交易日期", "付款账号", "收款账号", "交易金额"])
    for i in range(12):
        ledger.append([f"2026-03-{i + 1:02d}", "SYN-A1", f"SYN-B{i}", f"{10 + i}.00"])
    raw = io.BytesIO()
    book.save(raw)

    def read(version):
        return table_import.parse(io.BytesIO(raw.getvalue()), _structure_reading=version, _source_name="syn.xlsx",
                                  suffix=".xlsx", _amount_sign=True)
    now, earlier = read(True), read(11)
    assert [document["header_row"] for document in now["documents"]] == [1, 1]
    assert (now["mode"], now["mapping"], now["columns"]) == (earlier["mode"], earlier["mapping"], earlier["columns"])
    assert _booked(now) == _booked(earlier) and len(now["rows"]) == 12
