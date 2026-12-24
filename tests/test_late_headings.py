"""Headings read only where nothing else of the table names the item (F83). Synthetic rows."""
import csv
import io

import pytest

from app import table_import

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
